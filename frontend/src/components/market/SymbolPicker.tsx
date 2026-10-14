import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronsUpDown, Search } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/feedback";
import { exchangesOf } from "@/lib/market";

export interface SymbolLite {
  id: number;
  ticker: string;
  name: string;
  exchange: string;
  asset_type: string;
  is_demo: boolean;
  listed_on?: string[];
}

/**
 * Search-as-you-type symbol selector. Scales to the full ~5,000-company universe (server-side search, 15 results),
 * unlike a <select> that would have to load every symbol.
 */
export function SymbolPicker({ value, onChange, mode = "all", assetType, withData, placeholder = "Search company or ticker…", id, className }: {
  value: SymbolLite | null | undefined;
  onChange: (s: SymbolLite) => void;
  mode?: "all" | "demo" | "real" | "user";
  assetType?: "equity" | "index";
  withData?: boolean;
  placeholder?: string;
  id?: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [active, setActive] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 200);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => {
    const fn = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", fn);
    return () => document.removeEventListener("mousedown", fn);
  }, []);
  const { data, isFetching } = useQuery({
    queryKey: ["symbol-picker", mode, assetType, withData, debounced],
    queryFn: () => api("/market/symbols", { query: { q: debounced, mode, asset_type: assetType, with_data: withData, page_size: 15 } }),
    enabled: open,
    staleTime: 60_000,
  });
  const items: SymbolLite[] = data?.items ?? [];
  useEffect(() => setActive(0), [debounced]);
  const choose = (s: SymbolLite) => {
    onChange(s);
    setOpen(false);
    setQ("");
  };
  return (
    <div ref={box} className={cn("relative", className)}>
      {open ? (
        <div className="flex h-9 items-center gap-2 rounded-md border border-input bg-background/60 px-3 ring-2 ring-ring">
          <Search className="size-4 shrink-0 text-muted-foreground" />
          <input id={id} autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder={placeholder} aria-label="Search symbols"
            role="combobox" aria-expanded="true" aria-controls={`${id ?? "sp"}-list`}
            className="h-full w-full bg-transparent text-sm outline-none placeholder:text-muted-foreground/70"
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, items.length - 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
              else if (e.key === "Enter" && items[active]) { e.preventDefault(); choose(items[active]); }
              else if (e.key === "Escape") setOpen(false);
            }} />
        </div>
      ) : (
        <button id={id} type="button" onClick={() => setOpen(true)}
          className="flex h-9 w-full items-center justify-between gap-2 rounded-md border border-input bg-background/60 px-3 text-left text-sm shadow-sm hover:border-primary/40">
          {value ? (
            <span className="min-w-0 truncate"><span className="num font-semibold">{value.ticker}</span> <span className="text-muted-foreground">{value.name}</span></span>
          ) : <span className="text-muted-foreground/70">{placeholder}</span>}
          <ChevronsUpDown className="size-4 shrink-0 opacity-50" />
        </button>
      )}
      {open && (
        <ul id={`${id ?? "sp"}-list`} role="listbox"
          className="absolute z-50 mt-1 max-h-80 w-full min-w-[280px] overflow-y-auto rounded-md border bg-elevated p-1 shadow-xl">
          {isFetching && !data && <li className="px-3 py-2 text-sm text-muted-foreground">Searching…</li>}
          {items.map((s, i) => (
            <li key={s.id} role="option" aria-selected={i === active}>
              <button type="button" onMouseEnter={() => setActive(i)} onClick={() => choose(s)}
                className={cn("flex w-full items-center justify-between gap-3 rounded px-3 py-2 text-left", i === active && "bg-muted")}>
                <span className="min-w-0">
                  <span className="num text-sm font-semibold">{s.ticker}</span>
                  <span className="ml-2 truncate text-xs text-muted-foreground">{s.name}</span>
                </span>
                <span className="flex shrink-0 gap-1">
                  {s.asset_type === "index" && <Badge>index</Badge>}
                  {s.is_demo ? <Badge tone="demo">demo</Badge> : <Badge tone="info">{exchangesOf(s).join(" · ")}</Badge>}
                </span>
              </button>
            </li>
          ))}
          {data && items.length === 0 && <li className="px-3 py-2 text-sm text-muted-foreground">No matches.</li>}
        </ul>
      )}
    </div>
  );
}
