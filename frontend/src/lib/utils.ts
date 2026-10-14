import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/**
 * Categorical palette (validated with the dataviz validator for both themes: lightness band, chroma floor,
 * CVD separation >= 8 dE, normal-vision floor >= 15 dE). Light mode has 3 slots below 3:1 contrast on white,
 * so every multi-series chart also ships a legend and a table view.
 */
const LIGHT = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];
const DARK = ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767"];

/** Color follows the entity, never its rank: each strategy owns a fixed slot. */
const SLOT: Record<string, number> = {
  ppo_credibility: 0,
  ppo_no_gate: 1,
  rule_based: 2,
  price_only: 3,
  ppo_unfiltered: 4,
  dqn_credibility: 5,
  equal_weight: 6,
  buy_and_hold: 7,
};

export function seriesColor(key: string, theme: "dark" | "light", fallbackIndex = 0) {
  const pal = theme === "dark" ? DARK : LIGHT;
  if (key === "__benchmark__") return theme === "dark" ? "#8b93a7" : "#6b7280";
  const base = key.replace(/_placebo$/, "");
  const slot = SLOT[base] ?? fallbackIndex % pal.length;
  return pal[slot];
}

/** Placebo runs share their parent's hue and are drawn dashed (secondary encoding). */
export const isDashed = (key: string) => key.endsWith("_placebo") || key === "__benchmark__";

export function paletteAt(i: number, theme: "dark" | "light") {
  const pal = theme === "dark" ? DARK : LIGHT;
  return pal[i % pal.length];
}
