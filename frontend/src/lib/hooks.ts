import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, errorMessage } from "./api";
import type { Preferences } from "./types";
import { useAuth } from "./auth";
import { createContext, useContext } from "react";

export function useSystemStatus() {
  return useQuery({ queryKey: ["system-status"], queryFn: () => api("/system/status"), staleTime: 30_000 });
}

export function usePreferences() {
  const { status } = useAuth();
  return useQuery<Preferences>({ queryKey: ["preferences"], queryFn: () => api("/auth/preferences"), enabled: status === "authenticated", staleTime: 60_000 });
}

export function useSavePreferences() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (patch: Partial<Preferences>) => api<Preferences>("/auth/preferences", { method: "PATCH", body: patch }),
    onSuccess: (p) => {
      qc.setQueryData(["preferences"], p);
      toast.success("Settings saved");
    },
    onError: (e) => toast.error("Could not save settings", { description: errorMessage(e) }),
  });
}

export function useActiveJobs() {
  const { status } = useAuth();
  return useQuery({
    queryKey: ["jobs", "active"],
    queryFn: () => api("/jobs", { query: { active: true, page_size: 20 } }),
    enabled: status === "authenticated",
    refetchInterval: 15_000,
  });
}

export function useNotifications() {
  const { status } = useAuth();
  return useQuery({
    queryKey: ["notifications"],
    queryFn: () => api("/notifications", { query: { page_size: 20 } }),
    enabled: status === "authenticated",
    refetchInterval: 60_000,
  });
}

/** Mutation helper with consistent toasts. */
export function useAction<TVars = void, TRes = any>(fn: (v: TVars) => Promise<TRes>, opts: { success?: string | ((r: TRes) => string); invalidate?: string[][]; onSuccess?: (r: TRes) => void } = {}) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (r) => {
      if (opts.success) toast.success(typeof opts.success === "function" ? opts.success(r) : opts.success);
      opts.invalidate?.forEach((k) => qc.invalidateQueries({ queryKey: k }));
      opts.onSuccess?.(r);
    },
    onError: (e) => toast.error("Action failed", { description: errorMessage(e) }),
  });
}

export interface DateRange { start: string; end: string; preset: string }
export const DateRangeContext = createContext<{ range: DateRange; setRange: (r: DateRange) => void }>({
  range: { start: "", end: "", preset: "2y" },
  setRange: () => undefined,
});
export const useDateRange = () => useContext(DateRangeContext);
