import { zodResolver } from "@hookform/resolvers/zod";
import { ArrowLeft, FlaskConical, KeyRound } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { z } from "zod";
import { api, errorMessage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/form";
import { Notice } from "@/components/ui/feedback";

function AuthLayout({ title, subtitle, children }: { title: string; subtitle: ReactNode; children: ReactNode }) {
  return (
    <div className="grid min-h-full lg:grid-cols-2">
      <div className="relative hidden overflow-hidden border-r bg-card lg:block">
        <div className="bg-grid absolute inset-0 opacity-70" />
        <div className="absolute inset-0 bg-gradient-to-br from-primary/10 via-transparent to-accent/10" />
        <div className="relative flex h-full flex-col justify-between p-10">
          <Link to="/" className="flex items-center gap-2.5"><img src="/favicon.svg" alt="" className="h-9 w-9 rounded-lg" /><span className="font-semibold">FinSight <span className="text-primary">AI</span></span></Link>
          <div>
            <p className="text-3xl font-semibold leading-tight tracking-tight">Credibility-aware research,<br />from raw tick to traced decision.</p>
            <p className="mt-3 max-w-md text-sm text-muted-foreground">Clean data, verify news against primary sources, and evaluate RL portfolios with realistic Indian transaction costs — all simulated, all auditable.</p>
          </div>
          <p className="text-xs text-muted-foreground">Research & education only · no live trading · no investment advice</p>
        </div>
      </div>
      <div className="flex items-center justify-center p-6">
        <div className="w-full max-w-sm">
          <Link to="/" className="mb-8 inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"><ArrowLeft className="size-3" /> Back to home</Link>
          <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
          <p className="mb-6 mt-1 text-sm text-muted-foreground">{subtitle}</p>
          {children}
        </div>
      </div>
    </div>
  );
}

const loginSchema = z.object({ email: z.string().email("Enter a valid email"), password: z.string().min(1, "Password is required") });

export function LoginPage() {
  const { login } = useAuth();
  const nav = useNavigate();
  const [sp] = useSearchParams();
  const [err, setErr] = useState<string | null>(null);
  const form = useForm<z.infer<typeof loginSchema>>({
    resolver: zodResolver(loginSchema),
    defaultValues: sp.get("demo") ? { email: "demo@finsight.example", password: "DemoPass123!" } : { email: "", password: "" },
  });
  const onSubmit = form.handleSubmit(async (v) => {
    setErr(null);
    try {
      const u = await login(v.email, v.password);
      toast.success(`Welcome back${u.full_name ? `, ${u.full_name}` : ""}`);
      const next = sp.get("next");
      nav(next && next.startsWith("/app") ? next : "/app", { replace: true });
    } catch (e) {
      setErr(errorMessage(e));
    }
  });
  return (
    <AuthLayout title="Sign in" subtitle={<>No account? <Link className="text-primary hover:underline" to="/register">Create one</Link></>}>
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <Field label="Email" htmlFor="email" error={form.formState.errors.email?.message}>
          <Input id="email" type="email" autoComplete="email" {...form.register("email")} />
        </Field>
        <Field label="Password" htmlFor="password" error={form.formState.errors.password?.message}>
          <Input id="password" type="password" autoComplete="current-password" {...form.register("password")} />
        </Field>
        {err && <p role="alert" className="rounded-md border border-negative/30 bg-negative/10 px-3 py-2 text-sm text-negative">{err}</p>}
        <Button type="submit" className="w-full" loading={form.formState.isSubmitting}>Sign in</Button>
        <div className="flex justify-between text-xs">
          <Link to="/reset-password" className="text-muted-foreground hover:text-foreground">Forgot password?</Link>
          <button type="button" className="inline-flex items-center gap-1 text-demo hover:underline"
            onClick={() => { form.setValue("email", "demo@finsight.example"); form.setValue("password", "DemoPass123!"); }}>
            <FlaskConical className="size-3" /> Use demo account
          </button>
        </div>
      </form>
    </AuthLayout>
  );
}

const registerSchema = z.object({
  full_name: z.string().max(200).optional(),
  email: z.string().email("Enter a valid email"),
  password: z.string().min(10, "At least 10 characters").regex(/[A-Za-z]/, "Include a letter").regex(/\d/, "Include a digit"),
  confirm: z.string(),
  accept: z.literal(true, { errorMap: () => ({ message: "Please acknowledge the research-only terms" }) }),
}).refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords do not match" });

export function RegisterPage() {
  const { register: signup } = useAuth();
  const nav = useNavigate();
  const [err, setErr] = useState<string | null>(null);
  const form = useForm<z.infer<typeof registerSchema>>({ resolver: zodResolver(registerSchema), defaultValues: { full_name: "", email: "", password: "", confirm: "" } as any });
  const onSubmit = form.handleSubmit(async (v) => {
    setErr(null);
    try {
      await signup(v.email, v.password, v.full_name ?? "");
      toast.success("Account created");
      nav("/app", { replace: true });
    } catch (e) {
      setErr(errorMessage(e));
    }
  });
  const e = form.formState.errors;
  return (
    <AuthLayout title="Create your account" subtitle={<>Already registered? <Link className="text-primary hover:underline" to="/login">Sign in</Link></>}>
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <Field label="Full name (optional)" htmlFor="full_name"><Input id="full_name" autoComplete="name" {...form.register("full_name")} /></Field>
        <Field label="Email" htmlFor="remail" error={e.email?.message}><Input id="remail" type="email" autoComplete="email" {...form.register("email")} /></Field>
        <Field label="Password" htmlFor="rpw" error={e.password?.message} hint="10+ characters with letters and digits">
          <Input id="rpw" type="password" autoComplete="new-password" {...form.register("password")} />
        </Field>
        <Field label="Confirm password" htmlFor="rpw2" error={e.confirm?.message}><Input id="rpw2" type="password" autoComplete="new-password" {...form.register("confirm")} /></Field>
        <label className="flex items-start gap-2 text-xs text-muted-foreground">
          <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[hsl(var(--primary))]" {...form.register("accept")} />
          I understand FinSight AI is a research and education platform with simulated portfolios only, and that nothing here is investment advice.
        </label>
        {e.accept && <p className="text-xs text-negative">{e.accept.message}</p>}
        {err && <p role="alert" className="rounded-md border border-negative/30 bg-negative/10 px-3 py-2 text-sm text-negative">{err}</p>}
        <Button type="submit" className="w-full" loading={form.formState.isSubmitting}>Create account</Button>
      </form>
    </AuthLayout>
  );
}

export function ResetPage() {
  const [email, setEmail] = useState("");
  const [token, setToken] = useState("");
  const [pw, setPw] = useState("");
  const [info, setInfo] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const nav = useNavigate();
  const request = async () => {
    setBusy(true);
    try {
      const r = await api("/auth/password-reset/request", { method: "POST", body: { email } });
      setInfo(r);
      if (r.dev_reset_token) setToken(r.dev_reset_token);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  const confirm = async () => {
    setBusy(true);
    try {
      await api("/auth/password-reset/confirm", { method: "POST", body: { token, new_password: pw } });
      toast.success("Password updated — please sign in");
      nav("/login");
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <AuthLayout title="Reset password" subtitle="Request a reset token, then choose a new password.">
      <div className="space-y-4">
        <Field label="Account email" htmlFor="re"><Input id="re" type="email" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Button variant="secondary" className="w-full" onClick={request} loading={busy} disabled={!email}><KeyRound /> Request reset token</Button>
        {info && (
          <Notice tone={info.dev_reset_token ? "warning" : "info"} title={info.development_mode ? "Development-mode workflow" : "Request received"}>
            {info.note ?? info.message}
          </Notice>
        )}
        <Field label="Reset token" htmlFor="rt"><Input id="rt" value={token} onChange={(e) => setToken(e.target.value)} className="num text-xs" /></Field>
        <Field label="New password" htmlFor="np" hint="10+ characters with letters and digits"><Input id="np" type="password" value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
        <Button className="w-full" onClick={confirm} loading={busy} disabled={!token || pw.length < 10}>Set new password</Button>
      </div>
    </AuthLayout>
  );
}
