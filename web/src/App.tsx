import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AudioLines, ClipboardCheck, Gauge, LayoutDashboard, Lightbulb, Menu, PhoneCall, Search, Settings as SettingsIcon, ShieldAlert, UserRound, Users, X } from "lucide-react";
import { api } from "./api";
import { AuthGate, useAccess, UserMenu } from "./auth";
import { useJobEvents } from "./events";
import AgentsPage, { AgentDetailPage } from "./pages/Agents";
import CallsPage from "./pages/Calls";
import CallDetailPage from "./pages/CallDetail";
import InsightsPage from "./pages/Insights";
import OverviewPage from "./pages/Overview";
import ReportsPage from "./pages/Reports";
import ReviewPage from "./pages/Review";
import ScorecardsPage from "./pages/Scorecards";
import SearchPage from "./pages/Search";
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
      <aside className="sidebar" aria-label="Main navigation">
        <div className="brand">
          <span className="brand-mark" aria-hidden><AudioLines size={15} strokeWidth={2.4} /></span>
          <span className="brand-name">Call Intelligence</span>
          <button className="icon-btn nav-close" onClick={() => setOpen(false)} aria-label="Close menu"><X size={18} /></button>
        </div>
        <nav className="nav">
          {manage && <NavLink to="/overview"><LayoutDashboard size={16} /> Overview</NavLink>}
          <NavLink to="/" end className={({ isActive }) => (isActive || loc.pathname.startsWith("/calls") ? "active" : "")}>
            <PhoneCall size={16} /> {agent ? "My calls" : "Calls"}
          </NavLink>
          {agent && user.agent_name && <NavLink to={myReport}><UserRound size={16} /> My report</NavLink>}
          {manage && <NavLink to="/review"><ShieldAlert size={16} /> Review</NavLink>}
          {manage && <NavLink to="/agents"><Users size={16} /> Agents</NavLink>}
          {manage && <NavLink to="/reports"><Gauge size={16} /> Reports</NavLink>}
          {manage && <NavLink to="/insights"><Lightbulb size={16} /> Insights</NavLink>}
          <NavLink to="/search"><Search size={16} /> Search</NavLink>
          <NavLink to="/scorecards"><ClipboardCheck size={16} /> Scorecards</NavLink>
        </nav>
        <nav className="nav nav-bottom">
          {admin && <NavLink to="/settings"><SettingsIcon size={16} /> Settings</NavLink>}
        </nav>
        <div className="sidebar-foot">
          <UserMenu />
        </div>
      </aside>
      <div className="scrim" onClick={() => setOpen(false)} aria-hidden />

      <div className="main-col">
        <header className="mobile-bar">
          <button className="icon-btn" onClick={() => setOpen(true)} aria-label="Open menu"><Menu size={20} /></button>
          <span className="brand-mark" aria-hidden><AudioLines size={14} strokeWidth={2.4} /></span>
          <span className="brand-name">Call Intelligence</span>
        </header>
        {workerDown && manage && <div className="app-banner error">The processing worker isn't running. New recordings will wait in the queue until it restarts.</div>}
        {sys.isError && <div className="app-banner error">Can't reach the server. Check that <code>callintel serve</code> is running.</div>}
        {agent && !user.agent_name && <div className="app-banner">Your account isn't linked to an agent name yet, so no calls are shown. Ask an admin to set it.</div>}
        <main>
          <Routes>
            <Route path="/" element={<CallsPage />} />
            <Route path="/overview" element={manage ? <OverviewPage /> : <Navigate to="/" replace />} />
            <Route path="/calls/:id" element={<CallDetailPage />} />
            <Route path="/review" element={manage ? <ReviewPage /> : <Navigate to="/" replace />} />
            <Route path="/reports" element={manage ? <ReportsPage /> : <Navigate to="/" replace />} />
            <Route path="/search" element={<SearchPage />} />
            <Route path="/agents" element={manage ? <AgentsPage /> : <Navigate to={myReport} replace />} />
            <Route path="/agents/:name" element={<AgentDetailPage />} />
            <Route path="/insights" element={manage ? <InsightsPage /> : <Navigate to="/" replace />} />
            <Route path="/insights/:runId" element={manage ? <InsightsPage /> : <Navigate to="/" replace />} />
            <Route path="/settings" element={admin ? <Navigate to="/settings/sources" replace /> : <Navigate to="/" replace />} />
            <Route path="/settings/:tab" element={admin ? <SettingsPage /> : <Navigate to="/" replace />} />
            <Route path="/scorecards" element={<ScorecardsPage />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}
