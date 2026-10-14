import * as DialogPrimitive from "@radix-ui/react-dialog";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import * as PopoverPrimitive from "@radix-ui/react-popover";
import * as DropdownPrimitive from "@radix-ui/react-dropdown-menu";
import * as SwitchPrimitive from "@radix-ui/react-switch";
import { X } from "lucide-react";
import { useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Button } from "./button";
import { Input } from "./form";

// ------------------------------------------------------------------ dialog / sheet
export function Dialog({ open, onOpenChange, title, description, children, footer, wide, side }: {
  open: boolean; onOpenChange: (o: boolean) => void; title: ReactNode; description?: ReactNode; children: ReactNode;
  footer?: ReactNode; wide?: boolean; side?: boolean;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/60 backdrop-blur-[2px] data-[state=open]:animate-fade-in" />
        <DialogPrimitive.Content
          className={cn(
            "fixed z-50 flex flex-col border bg-card shadow-2xl focus:outline-none",
            side
              ? "inset-y-0 right-0 h-full w-full max-w-2xl rounded-none border-l data-[state=open]:animate-fade-in"
              : cn("left-1/2 top-1/2 max-h-[90vh] w-[calc(100%-2rem)] -translate-x-1/2 -translate-y-1/2 rounded-lg data-[state=open]:animate-dialog-in",
                wide ? "max-w-4xl" : "max-w-lg"),
          )}
        >
          <div className="flex items-start justify-between gap-4 border-b px-5 py-4">
            <div>
              <DialogPrimitive.Title className="text-base font-semibold">{title}</DialogPrimitive.Title>
              {description ? <DialogPrimitive.Description className="mt-1 text-sm text-muted-foreground">{description}</DialogPrimitive.Description>
                : <DialogPrimitive.Description className="sr-only">Dialog</DialogPrimitive.Description>}
            </div>
            <DialogPrimitive.Close asChild>
              <Button variant="ghost" size="icon-sm" aria-label="Close"><X /></Button>
            </DialogPrimitive.Close>
          </div>
          <div className="flex-1 overflow-y-auto px-5 py-4">{children}</div>
          {footer && <div className="flex justify-end gap-2 border-t px-5 py-3">{footer}</div>}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

/** Confirmation dialog; with ``typed`` the user must type the word to enable the action (destructive resets). */
export function ConfirmDialog({ open, onOpenChange, title, description, confirmLabel = "Confirm", onConfirm, destructive, typed, loading }: {
  open: boolean; onOpenChange: (o: boolean) => void; title: string; description: ReactNode; confirmLabel?: string;
  onConfirm: () => void; destructive?: boolean; typed?: string; loading?: boolean;
}) {
  const [text, setText] = useState("");
  return (
    <Dialog open={open} onOpenChange={(o) => { setText(""); onOpenChange(o); }} title={title} description={description}
      footer={<>
        <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
        <Button variant={destructive ? "destructive" : "default"} disabled={!!typed && text !== typed} loading={loading} onClick={onConfirm}>
          {confirmLabel}
        </Button>
      </>}>
      {typed ? (
        <div className="space-y-2">
          <p className="text-sm">Type <span className="num rounded bg-muted px-1.5 py-0.5 font-semibold">{typed}</span> to confirm.</p>
          <Input aria-label="Confirmation text" value={text} onChange={(e) => setText(e.target.value)} autoFocus />
        </div>
      ) : <p className="text-sm text-muted-foreground">This action is recorded in your audit log.</p>}
    </Dialog>
  );
}

// ------------------------------------------------------------------ tabs
export const Tabs = TabsPrimitive.Root;
export function TabsList({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <TabsPrimitive.List className={cn("inline-flex h-9 max-w-full items-center gap-1 overflow-x-auto rounded-md border bg-muted/40 p-1", className)}>
      {children}
    </TabsPrimitive.List>
  );
}
export function TabsTrigger({ value, children }: { value: string; children: ReactNode }) {
  return (
    <TabsPrimitive.Trigger value={value}
      className="whitespace-nowrap rounded px-3 py-1 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground data-[state=active]:bg-card data-[state=active]:text-foreground data-[state=active]:shadow-sm">
      {children}
    </TabsPrimitive.Trigger>
  );
}
export const TabsContent = ({ value, children, className }: { value: string; children: ReactNode; className?: string }) => (
  <TabsPrimitive.Content value={value} className={cn("mt-4 focus-visible:outline-none", className)}>{children}</TabsPrimitive.Content>
);

// ------------------------------------------------------------------ tooltip
export function Tip({ content, children, side = "top" }: { content: ReactNode; children: ReactNode; side?: "top" | "bottom" | "left" | "right" }) {
  return (
    <TooltipPrimitive.Root delayDuration={200}>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content side={side} sideOffset={6}
          className="z-[60] max-w-xs rounded-md border bg-elevated px-2.5 py-1.5 text-xs text-foreground shadow-lg data-[state=delayed-open]:animate-fade-in">
          {content}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}
export const TooltipProvider = TooltipPrimitive.Provider;

// ------------------------------------------------------------------ popover
export function Popover({ trigger, children, align = "end", className }: { trigger: ReactNode; children: ReactNode; align?: "start" | "end" | "center"; className?: string }) {
  return (
    <PopoverPrimitive.Root>
      <PopoverPrimitive.Trigger asChild>{trigger}</PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content align={align} sideOffset={8}
          className={cn("z-50 w-80 rounded-lg border bg-card p-0 shadow-2xl data-[state=open]:animate-fade-in", className)}>
          {children}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}

// ------------------------------------------------------------------ dropdown
export function Menu({ trigger, items }: { trigger: ReactNode; items: ({ label: ReactNode; onSelect: () => void; danger?: boolean; icon?: ReactNode } | "sep")[] }) {
  return (
    <DropdownPrimitive.Root>
      <DropdownPrimitive.Trigger asChild>{trigger}</DropdownPrimitive.Trigger>
      <DropdownPrimitive.Portal>
        <DropdownPrimitive.Content align="end" sideOffset={6} className="z-50 min-w-48 rounded-lg border bg-card p-1 shadow-2xl data-[state=open]:animate-fade-in">
          {items.map((it, i) => it === "sep" ? <DropdownPrimitive.Separator key={i} className="my-1 h-px bg-border" /> : (
            <DropdownPrimitive.Item key={i} onSelect={it.onSelect}
              className={cn("flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-2 text-sm outline-none data-[highlighted]:bg-muted [&_svg]:size-4",
                it.danger && "text-negative")}>
              {it.icon}{it.label}
            </DropdownPrimitive.Item>
          ))}
        </DropdownPrimitive.Content>
      </DropdownPrimitive.Portal>
    </DropdownPrimitive.Root>
  );
}

// ------------------------------------------------------------------ switch
export function Switch({ checked, onCheckedChange, label, id, disabled }: { checked: boolean; onCheckedChange: (v: boolean) => void; label?: ReactNode; id?: string; disabled?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2">
      <SwitchPrimitive.Root id={id} checked={checked} onCheckedChange={onCheckedChange} disabled={disabled} aria-label={typeof label === "string" ? label : undefined}
        className="relative h-5 w-9 shrink-0 cursor-pointer rounded-full border border-input bg-muted transition-colors data-[state=checked]:border-primary data-[state=checked]:bg-primary disabled:opacity-50">
        <SwitchPrimitive.Thumb className="block h-4 w-4 translate-x-0.5 rounded-full bg-foreground/80 shadow transition-transform data-[state=checked]:translate-x-4 data-[state=checked]:bg-primary-foreground" />
      </SwitchPrimitive.Root>
      {label && <label htmlFor={id} className="cursor-pointer text-sm">{label}</label>}
    </span>
  );
}
