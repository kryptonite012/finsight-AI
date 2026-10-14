import { AppWindow, ArrowRight, BrainCircuit, CheckCircle2, Database, Download, Smartphone, FlaskConical, Gauge, LifeBuoy, LineChart, Lock, Moon, Newspaper, ShieldCheck, Sun, TestTubeDiagonal } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/feedback";
import { useTheme } from "@/lib/theme";
import { useAuth } from "@/lib/auth";
import { isInstalledApp, useInstallPrompt } from "@/lib/install";

/** Installers are published by .github/workflows/build-apps.yml as assets of the latest GitHub release. */
const RELEASES = "https://github.com/kryptonite012/finsight-AI/releases/latest";
const DOWNLOADS = [
  { os: "Windows", file: "FinSight-AI-Setup.exe", note: "Windows 10 and 11, 64-bit", icon: <AppWindow key="w" /> },
  { os: "macOS", file: "FinSight-AI.dmg", note: "Apple silicon and Intel Macs", icon: <AppWindow key="m" /> },
  { os: "Android", file: "FinSight-AI.apk", note: "Android 7 and later", icon: <Smartphone key="a" /> },
];

function GetTheApp() {
  const { canInstall, install } = useInstallPrompt();
  if (isInstalledApp()) return null;
  return (
    <section id="apps" className="border-t bg-card/30">
      <div className="mx-auto max-w-6xl px-4 py-16">
        <h2 className="text-2xl font-semibold tracking-tight">Get the app</h2>
        <p className="mt-2 max-w-2xl text-sm text-muted-foreground">FinSight runs in its own window on Windows and Mac and as an app on Android. Your account, portfolios and alerts are the same everywhere.</p>
        <div className="mt-6 grid gap-3 sm:grid-cols-3">
          {DOWNLOADS.map((d) => (
            <a key={d.os} href={`${RELEASES}/download/${d.file}`} className="rounded-lg border bg-card p-4 shadow-card transition-colors hover:border-primary">
              <div className="mb-2 text-primary [&_svg]:size-5">{d.icon}</div>
              <p className="flex items-center gap-1.5 text-sm font-medium">Download for {d.os} <Download className="size-3.5" /></p>
              <p className="mt-1 text-xs text-muted-foreground">{d.note}</p>
            </a>
          ))}
        </div>
        <p className="mt-4 text-xs text-muted-foreground">
          {canInstall ? <Button size="sm" variant="outline" className="mr-2" onClick={install}><Download /> Install from this browser</Button> : null}
          Or install straight from the browser: Chrome/Edge menu → “Install FinSight AI”, or on iPhone Share → “Add to Home Screen”. All versions: <a className="text-primary underline" href={RELEASES}>release page</a>.
        </p>
      </div>
    </section>
  );
}

const LAYERS = [
  { icon: <Database />, title: "1 · Ingestion & provenance", body: "Market data, news and primary-source filings with first-seen timestamps, content hashes and provider health." },
  { icon: <TestTubeDiagonal />, title: "2 · Finance-aware cleaning", body: "Bad ticks vs genuine moves, missing sessions, corporate actions — with an audit trail that never overwrites raw data." },
  { icon: <ShieldCheck />, title: "3 · Credibility verification", body: "Claims are matched against announcements and filings. Supported, contradicted or insufficient evidence — never guessed." },
  { icon: <Newspaper />, title: "4 · Credibility-weighted sentiment", body: "Entity-level signal weighted by credibility, relevance, recency and syndication — reconstructable at any past date." },
  { icon: <BrainCircuit />, title: "5 · RL portfolio decisions", body: "PPO & DQN under long-only, cost-aware constraints with an external, auditable credibility exposure gate." },
  { icon: <LineChart />, title: "6 · Evaluation & explainability", body: "Walk-forward backtests, bootstrap CIs, Deflated Sharpe, placebo tests and decision traces back to the evidence." },
];

export default function Landing() {
  const { resolved, setTheme } = useTheme();
  const { status } = useAuth();
  return (
    <div className="min-h-full bg-background">
      <header className="sticky top-0 z-30 border-b bg-background/80 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4">
          <Link to="/" className="flex items-center gap-2.5">
            <img src="/favicon.svg" alt="" className="h-8 w-8 rounded-lg" />
            <span className="font-semibold tracking-tight">FinSight <span className="text-primary">AI</span></span>
          </Link>
          <nav className="flex items-center gap-2">
            <a href="#layers" className="hidden px-3 text-sm text-muted-foreground hover:text-foreground sm:block">Platform</a>
            <a href="#honesty" className="hidden px-3 text-sm text-muted-foreground hover:text-foreground sm:block">Research integrity</a>
            <Button variant="ghost" size="icon" aria-label="Toggle theme" onClick={() => setTheme(resolved === "dark" ? "light" : "dark")}>
              {resolved === "dark" ? <Sun /> : <Moon />}
            </Button>
            {status === "authenticated" ? (
              <Link to="/app"><Button>Open terminal <ArrowRight /></Button></Link>
            ) : (
              <>
                <Link to="/login"><Button variant="ghost">Sign in</Button></Link>
                <Link to="/register"><Button>Get started</Button></Link>
              </>
            )}
          </nav>
        </div>
      </header>

      <section className="relative overflow-hidden">
        <div className="bg-grid absolute inset-0 opacity-60 [mask-image:radial-gradient(ellipse_at_top,black,transparent_70%)]" />
        <div className="relative mx-auto max-w-6xl px-4 pb-20 pt-16 text-center md:pt-24">
          <Badge tone="primary" className="mb-6">Every NSE &amp; BSE stock · live markets · paper trading with virtual money</Badge>
          <h1 className="mx-auto max-w-4xl text-4xl font-semibold tracking-tight md:text-6xl">
            Trade on <span className="bg-gradient-to-r from-primary to-accent bg-clip-text text-transparent">verified</span> information — not on noise.
          </h1>
          <p className="mx-auto mt-5 max-w-2xl text-base text-muted-foreground md:text-lg">
            Follow NIFTY, SENSEX and 4,500+ listed Indian companies with live prices and company news that is checked for credibility.
            Practise with market, limit and stop-loss orders on real prices using virtual money, then go deeper with AI research tools.
          </p>
          <div className="mt-8 flex flex-wrap justify-center gap-3">
            <Link to="/register"><Button size="lg">Create free account <ArrowRight /></Button></Link>
            <Link to="/login?demo=1"><Button size="lg" variant="secondary"><FlaskConical /> Explore the demo</Button></Link>
          </div>
          <p className="mt-4 text-xs text-muted-foreground">Demo login: demo@finsight.example · DemoPass123! — shared demo account; create your own free account for private work</p>

          <div className="mx-auto mt-14 grid max-w-4xl gap-3 text-left sm:grid-cols-3">
            {[
              ["Whole market", "Every equity on NSE (main board + SME) and BSE, official closing prices, 19 indices."],
              ["News you can weigh", "Headlines for any company, scored for sentiment and credibility — tone is never mistaken for truth."],
              ["Risk-free practice", "Paper portfolios with real Indian charges (STT, stamp duty, GST) and live-price fills."],
            ].map(([t, b]) => (
              <div key={t} className="rounded-lg border bg-card/70 p-4 shadow-card backdrop-blur">
                <p className="flex items-center gap-2 text-sm font-medium"><CheckCircle2 className="size-4 text-primary" />{t}</p>
                <p className="mt-1 text-xs text-muted-foreground">{b}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section id="layers" className="border-t bg-card/30">
        <div className="mx-auto max-w-6xl px-4 py-20">
          <h2 className="text-center text-2xl font-semibold tracking-tight md:text-3xl">Six layers, one auditable pipeline</h2>
          <p className="mx-auto mt-3 max-w-2xl text-center text-muted-foreground">No unverified news-derived signal reaches the portfolio agent directly.</p>
          <div className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {LAYERS.map((l) => (
              <div key={l.title} className="group rounded-lg border bg-card p-5 shadow-card transition-all hover:-translate-y-0.5 hover:border-primary/40">
                <div className="mb-3 inline-flex rounded-md bg-primary/10 p-2 text-primary [&_svg]:size-5">{l.icon}</div>
                <h3 className="font-medium">{l.title}</h3>
                <p className="mt-1.5 text-sm text-muted-foreground">{l.body}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section id="honesty" className="border-t">
        <div className="mx-auto grid max-w-6xl gap-10 px-4 py-20 md:grid-cols-2">
          <div>
            <h2 className="text-2xl font-semibold tracking-tight">Built for research integrity</h2>
            <ul className="mt-6 space-y-3 text-sm">
              {[
                "Synthetic demo data is always labelled and never mixed with real data.",
                "A missing filing is “insufficient evidence”, never proof of falsity.",
                "Every trade shows STT, stamp duty, exchange, SEBI and GST charges from a versioned schedule.",
                "Bootstrap confidence intervals, Deflated Sharpe Ratio and placebo tests on every backtest.",
                "Pretrained models are never presented as fine-tuned; provenance is recorded for each model.",
              ].map((t) => <li key={t} className="flex gap-2"><CheckCircle2 className="mt-0.5 size-4 shrink-0 text-primary" />{t}</li>)}
            </ul>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            {[
              [<Lock key="l" />, "Secure by default", "Argon2 hashing, rotating HttpOnly sessions, CSRF protection, rate limits, audit logs."],
              [<Gauge key="g" />, "Live job progress", "Backtests and training run in background workers with real progress streaming."],
              [<Sun key="s" />, "Dark & light themes", "A focused terminal look by night, a bright, readable workspace by day."],
              [<LifeBuoy key="h" />, "Help when you need it", "Searchable help center, instant assistant and a support desk with tracked tickets."],
            ].map(([i, t, b]) => (
              <div key={t as string} className="rounded-lg border bg-card p-4 shadow-card">
                <div className="mb-2 text-primary [&_svg]:size-5">{i}</div>
                <p className="text-sm font-medium">{t}</p>
                <p className="mt-1 text-xs text-muted-foreground">{b}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <GetTheApp />

      <footer className="border-t">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-8 text-xs text-muted-foreground">
          <p>© {new Date().getFullYear()} FinSight AI — undergraduate research project.</p>
          <p className="max-w-xl">Educational and research use only. Portfolios and orders are simulated. Nothing on this platform is investment advice or a recommendation to buy or sell any security.</p>
        </div>
      </footer>
    </div>
  );
}
