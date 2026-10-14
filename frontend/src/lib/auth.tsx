import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, refreshSession, sessionUser, setAccessToken, setAuthLostHandler } from "./api";
import type { User } from "./types";

type Status = "loading" | "authenticated" | "anonymous";

interface AuthState {
  user: User | null;
  status: Status;
  login: (email: string, password: string) => Promise<User>;
  register: (email: string, password: string, fullName: string) => Promise<User>;
  logout: () => Promise<void>;
  setUser: (u: User) => void;
}

const Ctx = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<Status>("loading");
  const qc = useQueryClient();

  useEffect(() => {
    let alive = true;
    setAuthLostHandler(() => {
      setUser(null);
      setStatus("anonymous");
      qc.clear();
    });
    refreshSession().then((ok) => {
      if (!alive) return;
      if (ok) {
        setUser(sessionUser as User);
        setStatus("authenticated");
      } else setStatus("anonymous");
    });
    return () => {
      alive = false;
    };
  }, [qc]);

  const handleTokens = useCallback((data: { access_token: string; user: User }) => {
    setAccessToken(data.access_token);
    setUser(data.user);
    setStatus("authenticated");
    return data.user;
  }, []);

  const login = useCallback(
    async (email: string, password: string) => handleTokens(await api("/auth/login", { method: "POST", body: { email, password } })),
    [handleTokens],
  );
  const register = useCallback(
    async (email: string, password: string, full_name: string) =>
      handleTokens(await api("/auth/register", { method: "POST", body: { email, password, full_name } })),
    [handleTokens],
  );
  const logout = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST", csrf: true });
    } finally {
      setAccessToken(null);
      setUser(null);
      setStatus("anonymous");
      qc.clear();
    }
  }, [qc]);

  const value = useMemo(() => ({ user, status, login, register, logout, setUser }), [user, status, login, register, logout]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth must be used inside AuthProvider");
  return v;
}
