/** @type {import('tailwindcss').Config} */
const c = (v) => `hsl(var(--${v}) / <alpha-value>)`;
export default {
  darkMode: ["class"],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
        mono: ["'JetBrains Mono'", "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
      colors: {
        background: c("background"),
        foreground: c("foreground"),
        card: { DEFAULT: c("card"), foreground: c("card-foreground") },
        elevated: c("elevated"),
        muted: { DEFAULT: c("muted"), foreground: c("muted-foreground") },
        border: c("border"),
        input: c("input"),
        ring: c("ring"),
        primary: { DEFAULT: c("primary"), foreground: c("primary-foreground") },
        accent: { DEFAULT: c("accent"), foreground: c("accent-foreground") },
        positive: c("positive"),
        negative: c("negative"),
        warning: c("warning"),
        info: c("info"),
        demo: c("demo"),
      },
      borderRadius: { lg: "0.75rem", md: "0.55rem", sm: "0.4rem" },
      boxShadow: {
        card: "0 1px 0 0 hsl(var(--border) / 0.6), 0 8px 24px -12px hsl(var(--shadow) / 0.45)",
        glow: "0 0 0 1px hsl(var(--primary) / 0.35), 0 8px 30px -10px hsl(var(--primary) / 0.45)",
      },
      keyframes: {
        "fade-in": { from: { opacity: 0, transform: "translateY(4px)" }, to: { opacity: 1, transform: "none" } },
        // centred dialogs are positioned with translate(-50%, -50%); the animation must keep that transform
        "dialog-in": { from: { opacity: 0, transform: "translate(-50%, -48%)" }, to: { opacity: 1, transform: "translate(-50%, -50%)" } },
        shimmer: { "100%": { transform: "translateX(100%)" } },
      },
      animation: { "fade-in": "fade-in .25s ease-out both", "dialog-in": "dialog-in .2s ease-out both" },
    },
  },
  plugins: [],
};
