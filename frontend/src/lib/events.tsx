/**
 * Server-Sent Events over fetch (so the Authorization header can be sent). Events are genuine progress written
 * by the worker; the UI never fabricates progress. Reconnects with exponential backoff and resumes via Last-Event-ID.
 * On serverless hosts the server answers each poll and closes on purpose: the client then waits the server's
 * `retry:` delay (and while the tab is hidden) and reconnects without showing a connection problem.
 */
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { API_BASE, getAccessToken, refreshSession } from "./api";
import { useAuth } from "./auth";

export type StreamState = "connecting" | "live" | "reconnecting" | "offline";
export interface JobEvent {
  id: number;
  type: string;
  status: string;
  progress: number;
  stage: string;
  title: string;
  resource_ref: string;
  error: string | null;
}

const Ctx = createContext<{ state: StreamState; jobs: Record<number, JobEvent> }>({ state: "offline", jobs: {} });

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Resolves once the page is visible (immediately if it already is). */
export function whenVisible(): Promise<void> {
  if (typeof document === "undefined" || !document.hidden) return Promise.resolve();
  return new Promise((resolve) => {
    const onChange = () => {
      if (!document.hidden) {
        document.removeEventListener("visibilitychange", onChange);
        resolve();
      }
    };
    document.addEventListener("visibilitychange", onChange);
  });
}

export function EventStreamProvider({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const qc = useQueryClient();
  const [state, setState] = useState<StreamState>("offline");
  const [jobs, setJobs] = useState<Record<number, JobEvent>>({});
  const lastId = useRef<string | null>(null);

  useEffect(() => {
    if (status !== "authenticated") {
      setState("offline");
      return;
    }
    let stopped = false;
    let attempt = 0;
    let controller: AbortController | null = null;

    const handle = (event: string, data: any) => {
      if (event === "job") {
        const j = data as JobEvent;
        setJobs((prev) => ({ ...prev, [j.id]: j }));
        if (["succeeded", "failed", "cancelled"].includes(j.status)) {
          qc.invalidateQueries({ queryKey: ["jobs"] });
          const [kind] = (j.resource_ref || "").split(":");
          const map: Record<string, string[]> = {
            backtest: ["backtests", "backtest", "decisions", "experiments"],
            training: ["training", "models"],
            cleaning: ["cleaning", "datasets"],
            source: ["sources", "market", "news"],
          };
          (map[kind] ?? []).forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
          if (j.type === "load_demo" || j.type === "reprocess_news") qc.invalidateQueries();
          if (j.status === "succeeded") toast.success(`${j.title} completed`);
          else if (j.status === "failed") toast.error(`${j.title} failed`, { description: j.error ?? undefined });
        }
      } else if (event === "notification") {
        qc.invalidateQueries({ queryKey: ["notifications"] });
        if (data?.kind !== "job") toast(data?.title ?? "Notification", { description: data?.body });
      }
    };

    let live = false;
    const connect = async () => {
      while (!stopped) {
        controller = new AbortController();
        if (!live) setState(attempt === 0 ? "connecting" : "reconnecting");
        let retryMs: number | null = null;
        let ended = false;
        try {
          const headers: Record<string, string> = { Accept: "text/event-stream" };
          const tok = getAccessToken();
          if (tok) headers.Authorization = `Bearer ${tok}`;
          if (lastId.current) headers["Last-Event-ID"] = lastId.current;
          const res = await fetch(`${API_BASE}/events/stream`, { headers, signal: controller.signal });
          if (res.status === 401) {
            await refreshSession();
            throw new Error("unauthorized");
          }
          if (!res.ok || !res.body) throw new Error(`stream ${res.status}`);
          live = true;
          setState("live");
          attempt = 0;
          const reader = res.body.getReader();
          const decoder = new TextDecoder();
          let buf = "";
          while (!stopped) {
            const { value, done } = await reader.read();
            if (done) {
              ended = true;
              break;
            }
            buf += decoder.decode(value, { stream: true });
            let idx;
            while ((idx = buf.indexOf("\n\n")) >= 0) {
              const raw = buf.slice(0, idx);
              buf = buf.slice(idx + 2);
              let ev = "message";
              let data = "";
              for (const line of raw.split("\n")) {
                if (line.startsWith("event:")) ev = line.slice(6).trim();
                else if (line.startsWith("data:")) data += line.slice(5).trim();
                else if (line.startsWith("id:")) lastId.current = line.slice(3).trim();
                else if (line.startsWith("retry:")) {
                  const ms = Number(line.slice(6).trim());
                  if (Number.isFinite(ms) && ms > 0) retryMs = ms;
                }
              }
              if (data) {
                try {
                  handle(ev, JSON.parse(data));
                } catch {
                  /* ignore malformed */
                }
              }
            }
          }
        } catch (e) {
          if ((e as Error).name === "AbortError" && stopped) return;
        }
        if (stopped) return;
        if (ended && retryMs !== null) {
          // a planned close (one poll answered): reconnect quietly, and not while nobody is looking
          await sleep(retryMs);
          await whenVisible();
          continue;
        }
        live = false;
        attempt += 1;
        setState("reconnecting");
        await sleep(Math.min(30000, 1000 * 2 ** Math.min(attempt, 5)));
      }
    };
    connect();
    return () => {
      stopped = true;
      controller?.abort();
      setState("offline");
    };
  }, [status, qc]);

  return <Ctx.Provider value={{ state, jobs }}>{children}</Ctx.Provider>;
}

export function useEventStream() {
  return useContext(Ctx);
}

/** Live progress for a specific job id (falls back to the polled job value). */
export function useLiveJob(jobId?: number | null) {
  const { jobs } = useEventStream();
  return jobId ? jobs[jobId] : undefined;
}
