import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AudioLines, ClipboardCheck, Lightbulb, Menu, PhoneCall, Settings as SettingsIcon, UserRound, Users } from "lucide-react";
import { api } from "./api";
import { AuthGate, useAccess, UserMenu } from "./auth";
import { useJobEvents } from "./events";
import AgentsPage, { AgentDetailPage } from "./pages/Agents";
import CallsPage from "./pages/Calls";
import CallDetailPage from "./pages/CallDetail";
import InsightsPage from "./pages/Insights";
import ScorecardsPage from "./pages/Scorecards";
import SettingsPage from "./pages/Settings";

export default function App() {
  return <AuthGate><Shell /></AuthGate>;
}

function Shell() {
  useJobEvents();
  const { manage, admin, agent, user } = useAccess();
  const sys = useQuery({ queryKey: ["system"], queryFn: api.system, refetchInterval: 15000 });
  const workerDown = sys.data && sys.data.worker.managed && !sys.data.worker.running;
  const [open, setOpen] = useState(false);
  const loc = useLocation();
  useEffect(() => setOpen(false), [loc.pathname]);
  const myReport = user.agent_name ? `/agents/${encodeURIComponent(user.agent_name)}` : "/";

  return (
    <div className={`shell ${open ? "nav-open" : ""}`}>
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden><AudioLines size={15} strokeWidth={2.4} /></span>
          <span className="brand-name">Call Intelligence</span>
        </div>
        <nav className="nav" aria-label="Main navigation">
          <NavLink to="/" end className={({ isActive }) => (isActive || loc.pathname.startsWith("/calls") ? "active" : "")}>
            <PhoneCall size={15} /> {agent ? "My calls" : "Calls"}
          </NavLink>
          {agent && user.agent_name && <NavLink to={myReport}><UserRound size={15} /> My report</NavLink>}
          {manage && <NavLink to="/agents"><Users size={15} /> Agents</NavLink>}
          {manage && <NavLink to="/insights"><Lightbulb size={15} /> Insights</NavLink>}
          <NavLink to="/scorecards"><ClipboardCheck size={15} /> Scorecards</NavLink>
          {admin && <NavLink to="/settings"><SettingsIcon size={15} /> Settings</NavLink>}
        </nav>
        <div className="topbar-right">
          <div className="worker-line">
            <span className={`status-dot ${!sys.data ? "" : workerDown ? "bad" : "ok"}`} aria-hidden />
            <span className="worker-text">{!sys.data ? "Connecting…" : workerDown ? "Processing stopped" : "Processing running"}</span>
            {sys.data && <span className="version">v{sys.data.version}</span>}
          </div>
          <UserMenu />
          <button className="icon-btn nav-toggle" onClick={() => setOpen(!open)} aria-label="Menu" aria-expanded={open}><Menu size={18} /></button>
        </div>
      </header>
      <div className="scrim" onClick={() => setOpen(false)} aria-hidden />

      <div className="main-col">
        {workerDown && manage && <div className="app-banner error">The processing worker isn't running. New recordings will wait in the queue until it restarts.</div>}
        {sys.isError && <div className="app-banner error">Can't reach the server. Check that <code>callintel serve</code> is running.</div>}
        {agent && !user.agent_name && <div className="app-banner">Your account isn't linked to an agent name yet, so no calls are shown. Ask an admin to set it.</div>}
        <main>
          <Routes>
            <Route path="/" element={<CallsPage />} />
            <Route path="/calls/:id" element={<CallDetailPage />} />
            <Route path="/agents" element={manage ? <AgentsPage /> : <Navigate to={myReport} replace />} />
            <Route path="/agents/:name" element={<AgentDetailPage />} />
            <Route path="/insights" element={manage ? <InsightsPage /> : <Navigate to="/" replace />} />
            <Route path="/insights/:runId" element={manage ? <InsightsPage /> : <Navigate to="/" replace />} />
            <Route path="/settings" element={admin ? <Navigate to="/settings/sources" replace /> : <Navigate to="/" replace />} />
            <Route path="/settings/scorecards" element={<Navigate to="/scorecards" replace />} />
            <Route path="/settings/:tab" element={admin ? <SettingsPage /> : <Navigate to="/" replace />} />
            <Route path="/scorecards" element={<ScorecardsPage />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}
