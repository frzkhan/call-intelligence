import { createContext, type FormEvent, type ReactNode, useContext, useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AudioLines, KeyRound, LogOut } from "lucide-react";
import { api, type AppUser, SIGNED_OUT_EVENT } from "./api";
import { ErrorText } from "./components";

export const ROLE_NAME: Record<AppUser["role"], string> = { admin: "Admin", manager: "Manager", agent: "Agent" };
export const ROLE_HELP: Record<AppUser["role"], string> = {
  admin: "Everything, including users, settings, audio sources and scorecards.",
  manager: "Reviews calls: speaker roles, score overrides, agents, insights. No settings.",
  agent: "Sees only their own calls and their own report. Can't change anything.",
};

const UserContext = createContext<AppUser | null>(null);

export function useUser(): AppUser {
  const u = useContext(UserContext);
  if (!u) throw new Error("useUser outside a signed-in page");
  return u;
}

/** What the signed-in person may do. The server checks the same rules; this only hides what wouldn't work. */
export function useAccess() {
  const u = useUser();
  return { manage: u.role !== "agent", admin: u.role === "admin", agent: u.role === "agent", user: u };
}

/** Shows the sign-in (or first-run setup) screen until someone is signed in. */
export function AuthGate({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const state = useQuery({ queryKey: ["auth"], queryFn: api.authState, staleTime: Infinity, retry: 1 });
  useEffect(() => {
    const onOut = () => qc.invalidateQueries({ queryKey: ["auth"] });
    window.addEventListener(SIGNED_OUT_EVENT, onOut);
    return () => window.removeEventListener(SIGNED_OUT_EVENT, onOut);
  }, [qc]);

  if (state.isLoading) return <div className="auth-screen"><span className="spinner" /></div>;
  if (state.isError) {
    return (
      <AuthCard title="Can't reach the server">
        <p className="muted">Check that <code>callintel serve</code> is running on this computer, then reload.</p>
        <button onClick={() => state.refetch()}>Try again</button>
      </AuthCard>
    );
  }
  if (state.data?.setup_required) return <SetupScreen />;
  if (!state.data?.user) return <LoginScreen />;
  return <UserContext.Provider value={state.data.user}>{children}</UserContext.Provider>;
}

function AuthCard({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <div className="auth-screen">
      <div className="auth-card card">
        <div className="auth-brand"><span className="brand-mark" aria-hidden><AudioLines size={16} strokeWidth={2.4} /></span>Call Intelligence</div>
        <h1>{title}</h1>
        {subtitle && <p className="muted">{subtitle}</p>}
        {children}
      </div>
    </div>
  );
}

type QC = ReturnType<typeof useQueryClient>;

/** Drop everything cached for the previous person (they may see different calls), but keep the auth
 *  query itself: the sign-in gate is subscribed to it, and removing it would leave the gate stale. */
function forgetData(qc: QC) {
  qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "auth" });
}

function signedIn(qc: QC, user: AppUser) {
  forgetData(qc);
  qc.setQueryData(["auth"], { setup_required: false, user });
}

function LoginScreen() {
  const qc = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const login = useMutation({ mutationFn: () => api.login(username, password), onSuccess: (r) => signedIn(qc, r.user) });
  return (
    <AuthCard title="Sign in" subtitle="Use the account your administrator gave you.">
      <form onSubmit={(e) => { e.preventDefault(); login.mutate(); }}>
        <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus required /></label>
        <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required /></label>
        <ErrorText error={login.error} />
        <button type="submit" disabled={login.isPending}>{login.isPending ? "Signing in…" : "Sign in"}</button>
        <span className="hint">Forgot your password? Ask an admin to set a new one.</span>
      </form>
    </AuthCard>
  );
}

function SetupScreen() {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const mismatch = repeat.length > 0 && repeat !== password;
  const setup = useMutation({ mutationFn: () => api.setup({ username, display_name: name, password }), onSuccess: (r) => signedIn(qc, r.user) });
  return (
    <AuthCard title="Create the admin account" subtitle="This is the first time the app has been opened. The admin adds everyone else and controls the settings.">
      <form onSubmit={(e: FormEvent) => { e.preventDefault(); if (!mismatch) setup.mutate(); }}>
        <label>Your name<input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Faisal Khan" autoFocus required /></label>
        <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="e.g. faisal" autoComplete="username" required />
          <span className="hint">Used to sign in. Letters, numbers, dots or dashes.</span></label>
        <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" minLength={8} required />
          <span className="hint">At least 8 characters.</span></label>
        <label>Repeat password<input type="password" value={repeat} onChange={(e) => setRepeat(e.target.value)} autoComplete="new-password" required /></label>
        {mismatch && <span className="error-text small">The two passwords don't match.</span>}
        <ErrorText error={setup.error} />
        <button type="submit" disabled={setup.isPending || mismatch}>{setup.isPending ? "Creating…" : "Create admin and sign in"}</button>
      </form>
    </AuthCard>
  );
}

/** Sidebar footer: who is signed in, change password, sign out. */
export function UserMenu() {
  const u = useUser();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [changing, setChanging] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const logout = useMutation({ mutationFn: api.logout, onSettled: () => { forgetData(qc); qc.setQueryData(["auth"], { setup_required: false, user: null }); } });
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  const initials = u.display_name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  return (
    <div className="user-menu" ref={box}>
      <button className="user-btn" onClick={() => setOpen(!open)} aria-expanded={open} aria-haspopup="menu">
        <span className="avatar" aria-hidden>{initials}</span>
        <span className="user-text"><strong>{u.display_name}</strong><span>{ROLE_NAME[u.role]}{u.agent_name && u.role === "agent" ? ` · ${u.agent_name}` : ""}</span></span>
      </button>
      {open && (
        <div className="user-pop card" role="menu">
          <button role="menuitem" className="quiet" onClick={() => { setChanging(true); setOpen(false); }}><KeyRound size={14} /> Change password</button>
          <button role="menuitem" className="quiet" onClick={() => logout.mutate()} disabled={logout.isPending}><LogOut size={14} /> Sign out</button>
        </div>
      )}
      {changing && <ChangePassword onClose={() => setChanging(false)} />}
    </div>
  );
}

function ChangePassword({ onClose }: { onClose: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const save = useMutation({ mutationFn: () => api.changePassword(current, next) });
  return (
    <div className="modal-scrim" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal card" role="dialog" aria-modal aria-label="Change password">
        <h2>Change password</h2>
        {save.isSuccess ? (
          <>
            <p>Password changed. Other browsers you were signed in on have been signed out.</p>
            <div className="row"><button onClick={onClose}>Done</button></div>
          </>
        ) : (
          <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
            <label>Current password<input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" autoFocus required /></label>
            <label>New password<input type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" minLength={8} required />
              <span className="hint">At least 8 characters.</span></label>
            <ErrorText error={save.error} />
            <div className="row">
              <button type="submit" disabled={save.isPending}>Change password</button>
              <button type="button" className="quiet" onClick={onClose}>Cancel</button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
