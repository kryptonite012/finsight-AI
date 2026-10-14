import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Tip } from "./overlay";
import { Info } from "lucide-react";

export function PageHeader({ title, description, actions, badges }: { title: string; description?: ReactNode; actions?: ReactNode; badges?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-xl font-semibold tracking-tight md:text-2xl">{title}</h1>
          {badges}
        </div>
        {description && <p className="mt-1 max-w-3xl text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Stat({ label, value, sub, tone, help, className, icon }: {
  label: string; value: ReactNode; sub?: ReactNode; tone?: "positive" | "negative" | "neutral"; help?: ReactNode; className?: string; icon?: ReactNode;
}) {
  return (
    <div className={cn("rounded-lg border bg-card p-4 shadow-card", className)}>
      <div className="flex items-center justify-between gap-2">
        <p className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
          {icon && <span className="text-primary [&_svg]:size-3.5">{icon}</span>}
          {label}
          {help && <Tip content={help}><button type="button" aria-label={`About ${label}`}><Info className="size-3 opacity-60" /></button></Tip>}
        </p>
      </div>
      <p className={cn("num mt-2 text-xl font-semibold tracking-tight md:text-2xl", tone === "positive" && "text-positive", tone === "negative" && "text-negative")}>{value}</p>
      {sub && <p className="mt-1 text-xs text-muted-foreground">{sub}</p>}
    </div>
  );
}

export function KV({ items, cols = 2 }: { items: [ReactNode, ReactNode][]; cols?: number }) {
  return (
    <dl className={cn("grid gap-x-6 gap-y-2 text-sm", cols === 3 ? "sm:grid-cols-3" : cols === 1 ? "" : "sm:grid-cols-2")}>
      {items.map(([k, v], i) => (
        <div key={i} className="flex items-baseline justify-between gap-3 border-b border-dashed border-border/60 py-1">
          <dt className="text-xs text-muted-foreground">{k}</dt>
          <dd className="num truncate text-right text-sm">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
