import { useState } from "react";
import { Link } from "react-router-dom";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, UserPlus } from "lucide-react";
import { api, type AppUser, type AuditEntry, type UserRole } from "../api";
import { ROLE_HELP, ROLE_NAME, useUser } from "../auth";
import { ErrorText } from "../components";
import { dateTime } from "../format";

const ROLES: UserRole[] = ["admin", "manager", "agent"];

export function UsersSection() {
  const qc = useQueryClient();
  const me = useUser();
  const users = useQuery({ queryKey: ["users"], queryFn: api.users });
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["users"] });

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>Users</h2>
          <p>Who can sign in, and what they can do. Agents only ever see calls recorded under their agent name.</p>
        </div>
        {!adding && <button onClick={() => setAdding(true)}><UserPlus size={15} /> Add user</button>}
      </div>
      <div className="card-body">
        <ul className="role-help">
          {ROLES.map((r) => <li key={r}><strong>{ROLE_NAME[r]}</strong> <span className="muted">{ROLE_HELP[r]}</span></li>)}
        </ul>
      </div>
      {adding && <div className="card-body bordered"><UserForm onDone={() => { setAdding(false); refresh(); }} /></div>}
      <ErrorText error={users.error} />
      <div className="table-wrap">
        <table className="data-table users-table">
          <thead><tr><th>Person</th><th>Role</th><th>Last signed in</th><th aria-label="Actions" /></tr></thead>
          <tbody>
            {users.data?.map((u) => (
              editing === u.id ? (
                <tr key={u.id}><td colSpan={4}><UserForm user={u} onDone={() => { setEditing(null); refresh(); }} /></td></tr>
              ) : (
                <tr key={u.id} className={u.active ? "" : "inactive"}>
                  <td>
                    <div className="user-cell">
                      <span className="avatar" aria-hidden>{u.display_name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase()}</span>
                      <div><strong>{u.display_name}</strong>{u.id === me.id && <span className="tag">you</span>}<div className="muted">{u.username}</div></div>
                    </div>
                  </td>
                  <td>
                    {ROLE_NAME[u.role]}{!u.active && <span className="badge muted ml-6">Deactivated</span>}
                    {u.role === "agent" && <div className="muted small">Calls as <Link to={`/agents/${encodeURIComponent(u.agent_name ?? "")}`}>{u.agent_name}</Link></div>}
                  </td>
                  <td className="muted small">{u.last_login_at ? dateTime(u.last_login_at) : "Never"}</td>
                  <td className="actions"><button className="quiet sm" onClick={() => setEditing(u.id)}>Edit</button></td>
                </tr>
              )
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function UserForm({ user, onDone }: { user?: AppUser; onDone: () => void }) {
  const me = useUser();
  const names = useQuery({ queryKey: ["agent-names"], queryFn: api.agentNames, staleTime: 30_000 });
  const [name, setName] = useState(user?.display_name ?? "");
  const [username, setUsername] = useState(user?.username ?? "");
  const [role, setRole] = useState<UserRole>(user?.role ?? "manager");
  const [agentName, setAgentName] = useState(user?.agent_name ?? "");
  const [password, setPassword] = useState("");
  const save = useMutation({
    mutationFn: async () => {
      if (!user) return api.createUser({ username, display_name: name, role, agent_name: role === "agent" ? agentName : null, password });
      const u = await api.updateUser(user.id, { display_name: name, role, agent_name: role === "agent" ? agentName : null });
      if (password) await api.resetPassword(user.id, password);
      return u;
    },
    onSuccess: onDone,
  });
  const toggle = useMutation({ mutationFn: () => api.updateUser(user!.id, { active: !user!.active }), onSuccess: onDone });
  const self = user?.id === me.id;

  return (
    <form className="user-form" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <div className="grid2">
        <label>Name<input value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} autoFocus /></label>
        <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} required disabled={!!user} autoComplete="off" />
          {!user && <span className="hint">Used to sign in. Letters, numbers, dots or dashes.</span>}</label>
      </div>
      <div className="grid2">
        <label>Role
          <select value={role} onChange={(e) => setRole(e.target.value as UserRole)}>
            {ROLES.map((r) => <option key={r} value={r}>{ROLE_NAME[r]}</option>)}
          </select>
          <span className="hint">{ROLE_HELP[role]}</span>
        </label>
        {role === "agent" && (
          <label>Agent name
            <input list="user-agent-names" value={agentName} onChange={(e) => setAgentName(e.target.value)} required placeholder="As it appears on their calls" />
            <datalist id="user-agent-names">{names.data?.agents.map((n) => <option key={n} value={n} />)}</datalist>
            <span className="hint">They'll see the calls whose agent is exactly this name.</span>
          </label>
        )}
      </div>
      <label>{user ? "New password" : "Password"}{user && <span className="muted small"> (leave empty to keep the current one)</span>}
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={8} required={!user} autoComplete="new-password" />
        <span className="hint">At least 8 characters. Tell them in person; they can change it after signing in.</span>
      </label>
      {user && (role !== user.role || password) && <span className="hint warn">Saving signs {self ? "you" : "them"} out of other browsers.</span>}
      <ErrorText error={save.error || toggle.error} />
      <div className="row">
        <button type="submit" disabled={save.isPending}>{user ? "Save" : <><Plus size={14} /> Add user</>}</button>
        <button type="button" className="quiet" onClick={onDone}>Cancel</button>
        {user && !self && (
          <button type="button" className={`quiet ml-auto ${user.active ? "danger" : ""}`} onClick={() => toggle.mutate()} disabled={toggle.isPending}>
            {user.active ? "Deactivate" : "Reactivate"}
          </button>
        )}
      </div>
    </form>
  );
}

// --- Activity log ------------------------------------------------------------------------------------

const ACTION_TEXT: Record<string, string> = {
  setup: "Created the admin account", login: "Signed in", login_failed: "Failed sign-in", logout: "Signed out",
  password_changed: "Changed their password", password_reset: "Set a new password", user_created: "Added a user",
  user_updated: "Changed a user", settings_changed: "Changed processing settings", source_added: "Added an audio source",
  source_changed: "Changed an audio source", source_removed: "Removed an audio source", scorecard_created: "Created a scorecard",
  scorecard_changed: "Changed a scorecard", scorecard_removed: "Removed a scorecard", score_overridden: "Overrode an AI score",
  override_removed: "Restored an AI score", call_viewed: "Opened a call", recording_played: "Played a recording",
  calls_uploaded: "Uploaded recordings", call_reprocessed: "Processed a call again", call_agent_set: "Set a call's agent",
  calls_agent_set: "Set the agent on several calls", access_denied: "Tried to open a call they can't see",
};
const FILTERS = [
  { v: "", l: "All activity" }, { v: "login", l: "Sign-ins" }, { v: "login_failed", l: "Failed sign-ins" },
  { v: "call_viewed", l: "Calls opened" }, { v: "recording_played", l: "Recordings played" },
  { v: "access_denied", l: "Blocked access" }, { v: "score_overridden", l: "Score overrides" }, { v: "user_updated", l: "User changes" }, { v: "settings_changed", l: "Settings changes" },
];

function targetLink(t: string | null) {
  if (!t) return null;
  const [kind, id] = t.split(":");
  if (kind === "call") return <Link to={`/calls/${id}`}>Call #{id}</Link>;
  if (kind === "user") return <span>User {id}</span>;
  if (kind === "scorecard") return <Link to="/scorecards">Scorecard #{id}</Link>;
  if (kind === "source") return <Link to="/settings/sources">Source #{id}</Link>;
  return <span>{t}</span>;
}

function detailText(e: AuditEntry) {
  const d = { ...e.detail };
  delete d.config;
  const parts = Object.entries(d).map(([k, v]) => `${k.replace(/_/g, " ")}: ${Array.isArray(v) ? v.join(", ") : String(v)}`);
  return parts.join(" · ");
}

export function ActivitySection() {
  const [action, setAction] = useState("");
  const [who, setWho] = useState("");
  const log = useInfiniteQuery({
    queryKey: ["audit", action, who],
    queryFn: ({ pageParam }) => api.audit({ before_id: pageParam, action, username: who }),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last) => (last.length >= 100 ? last[last.length - 1].id : undefined),
  });
  const rows = log.data?.pages.flat() ?? [];
  return (
    <section className="card table-card">
      <div className="card-head">
        <div>
          <h2>Activity</h2>
          <p>Sign-ins, who opened which calls and recordings, and every change to users, settings and scores. Entries can't be edited or deleted.</p>
        </div>
      </div>
      <div className="toolbar">
        <select value={action} onChange={(e) => setAction(e.target.value)} aria-label="Kind of activity">
          {FILTERS.map((f) => <option key={f.v} value={f.v}>{f.l}</option>)}
        </select>
        <input value={who} onChange={(e) => setWho(e.target.value)} placeholder="Filter by username" aria-label="Username" className="filter-input" />
      </div>
      <ErrorText error={log.error} />
      <div className="table-wrap">
        <table className="data-table audit-table">
          <thead><tr><th>When</th><th>Who</th><th>What</th><th>On</th><th className="hide-sm">From</th></tr></thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.id}>
                <td className="nowrap muted">{dateTime(e.at)}</td>
                <td>{e.username ?? <span className="muted">–</span>}</td>
                <td>
                  <span className={e.action === "login_failed" || e.action === "access_denied" ? "warn-text" : ""}>{ACTION_TEXT[e.action] ?? e.action}</span>
                  {detailText(e) && <div className="audit-detail">{detailText(e)}</div>}
                </td>
                <td>{targetLink(e.target)}</td>
                <td className="muted small mono hide-sm">{e.ip ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length === 0 && log.isSuccess && <div className="empty-state"><strong>Nothing recorded yet</strong></div>}
      {log.hasNextPage && (
        <div className="load-more"><button className="quiet" onClick={() => log.fetchNextPage()} disabled={log.isFetchingNextPage}>Show older</button></div>
      )}
    </section>
  );
}
