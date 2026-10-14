import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, ChevronsUpDown } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Button } from "./button";
import { EmptyState, LoadingBlock } from "./feedback";

export interface Column<T> {
  key: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  sortValue?: (row: T) => number | string | null | undefined;
  align?: "left" | "right" | "center";
  className?: string;
  hideOnMobile?: boolean;
}

/** Responsive table with client-side sorting. For server pagination pass ``page`` props. */
export function DataTable<T>({ columns, rows, rowKey, onRowClick, loading, empty, dense, page, selectedKey, maxHeight }: {
  columns: Column<T>[];
  rows: T[] | undefined;
  rowKey: (r: T) => string | number;
  onRowClick?: (r: T) => void;
  loading?: boolean;
  empty?: ReactNode;
  dense?: boolean;
  selectedKey?: string | number | null;
  maxHeight?: string;
  page?: { page: number; pages: number; total: number; onPage: (p: number) => void };
}) {
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 } | null>(null);
  const sorted = useMemo(() => {
    if (!rows || !sort) return rows ?? [];
    const col = columns.find((c) => c.key === sort.key);
    if (!col?.sortValue) return rows;
    return [...rows].sort((a, b) => {
      const va = col.sortValue!(a), vb = col.sortValue!(b);
      if (va == null) return 1;
      if (vb == null) return -1;
      return (va > vb ? 1 : va < vb ? -1 : 0) * sort.dir;
    });
  }, [rows, sort, columns]);

  if (loading && !rows) return <LoadingBlock rows={5} />;
  return (
    <div>
      <div className="overflow-auto" style={maxHeight ? { maxHeight } : undefined}>
        <table className="w-full border-collapse text-sm">
          <thead className="sticky top-0 z-10 bg-card">
            <tr className="border-b">
              {columns.map((c) => (
                <th key={c.key} scope="col"
                  className={cn("whitespace-nowrap px-3 py-2 text-[11px] font-medium uppercase tracking-wide text-muted-foreground",
                    c.align === "right" ? "text-right" : c.align === "center" ? "text-center" : "text-left", c.hideOnMobile && "hidden md:table-cell", c.className)}>
                  {c.sortValue ? (
                    <button type="button" className="inline-flex items-center gap-1 hover:text-foreground"
                      onClick={() => setSort((s) => (s?.key === c.key ? (s.dir === 1 ? { key: c.key, dir: -1 } : null) : { key: c.key, dir: 1 }))}
                      aria-label={`Sort by ${typeof c.header === "string" ? c.header : c.key}`}>
                      {c.header}
                      {sort?.key === c.key ? (sort.dir === 1 ? <ArrowUp className="size-3" /> : <ArrowDown className="size-3" />) : <ChevronsUpDown className="size-3 opacity-40" />}
                    </button>
                  ) : c.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sorted.map((r) => {
              const k = rowKey(r);
              return (
                <tr key={k} onClick={onRowClick ? () => onRowClick(r) : undefined}
                  onKeyDown={onRowClick ? (e) => { if (e.key === "Enter") onRowClick(r); } : undefined}
                  tabIndex={onRowClick ? 0 : undefined}
                  className={cn("border-b border-border/60 transition-colors last:border-0", onRowClick && "cursor-pointer hover:bg-muted/40 focus-visible:bg-muted/50",
                    selectedKey === k && "bg-primary/5")}>
                  {columns.map((c) => (
                    <td key={c.key} className={cn(dense ? "px-3 py-1.5" : "px-3 py-2.5", c.align === "right" ? "text-right" : c.align === "center" ? "text-center" : "",
                      c.hideOnMobile && "hidden md:table-cell", c.className)}>
                      {c.cell(r)}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
        {!loading && sorted.length === 0 && (empty ?? <EmptyState title="No records" description="Nothing matches the current filters." />)}
      </div>
      {page && page.pages > 1 && (
        <div className="flex items-center justify-between border-t px-3 py-2 text-xs text-muted-foreground">
          <span className="num">{page.total.toLocaleString("en-IN")} records · page {page.page} of {page.pages}</span>
          <div className="flex gap-1">
            <Button size="icon-sm" variant="ghost" aria-label="Previous page" disabled={page.page <= 1} onClick={() => page.onPage(page.page - 1)}><ChevronLeft /></Button>
            <Button size="icon-sm" variant="ghost" aria-label="Next page" disabled={page.page >= page.pages} onClick={() => page.onPage(page.page + 1)}><ChevronRight /></Button>
          </div>
        </div>
      )}
    </div>
  );
}
