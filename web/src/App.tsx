import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AudioLines, ClipboardCheck, Gauge, GraduationCap, LayoutDashboard, Lightbulb, Menu, PhoneCall, Repeat, Search, Settings as SettingsIcon, ShieldAlert, Sparkles, UserRound, Users, X } from "lucide-react";
import { api } from "./api";
import { AuthGate, useAccess, UserMenu } from "./auth";
import { useJobEvents } from "./events";
import AgentsPage, { AgentDetailPage } from "./pages/Agents";
import CallsPage from "./pages/Calls";
import CallDetailPage from "./pages/CallDetail";
import CasesPage, { CaseDetailPage } from "./pages/Cases";
import CoachingPage, { CoachingSessionPage } from "./pages/Coaching";
import MomentsPage from "./pages/Moments";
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
  // Only things waiting on this person get a number; nothing is shown when nothing is waiting.
  const counts = useQuery({ queryKey: ["nav-counts"], queryFn: api.navCounts, refetchInterval: 60000 }).data ?? {};

  return (
    <div className={`shell ${open ? "nav-open" : ""}`}>
      <aside className="sidebar" aria-label="Main navigation">
        <div className="brand">
          <span className="brand-mark" aria-hidden><AudioLines size={16} strokeWidth={2.4} /></span>
          <span className="brand-text">
            <span className="brand-name">Call Intelligence</span>
            <span className="brand-org">Quality &amp; insights</span>
          </span>
          <button className="icon-btn nav-close" onClick={() => setOpen(false)} aria-label="Close menu"><X size={18} /></button>
        </div>
        <nav className="nav" aria-label="Workspace">
          {manage && <NavLink to="/overview"><LayoutDashboard size={17} /> Overview</NavLink>}
          <NavLink to="/" end className={({ isActive }) => (isActive || loc.pathname.startsWith("/calls") ? "active" : "")}>
            <PhoneCall size={17} /> {agent ? "My calls" : "Calls"}
          </NavLink>
          {agent && user.agent_name && <NavLink to={myReport}><UserRound size={17} /> My report</NavLink>}
          {agent && <NavLink to="/coaching"><GraduationCap size={17} /> My coaching<Count n={counts.sessions} /></NavLink>}
          {manage && <NavLink to="/review"><ShieldAlert size={17} /> Review queue<Count n={counts.disputes} /></NavLink>}
          <NavLink to="/search"><Search size={17} /> Search</NavLink>
        </nav>
        {manage && (
          <nav className="nav" aria-label="Quality">
            <span className="nav-label">Quality</span>
            <NavLink to="/agents"><Users size={17} /> Agents</NavLink>
            <NavLink to="/coaching"><GraduationCap size={17} /> Coaching</NavLink>
            <NavLink to="/scorecards"><ClipboardCheck size={17} /> Scorecards</NavLink>
          </nav>
        )}
        {manage && (
          <nav className="nav" aria-label="Insights">
            <span className="nav-label">Insights</span>
            <NavLink to="/reports"><Gauge size={17} /> Reports</NavLink>
            <NavLink to="/insights"><Lightbulb size={17} /> Themes</NavLink>
            <NavLink to="/moments"><Sparkles size={17} /> Moments</NavLink>
            <NavLink to="/cases"><Repeat size={17} /> Repeat contacts</NavLink>
          </nav>
        )}
        {!manage && (
          <nav className="nav" aria-label="Quality">
            <NavLink to="/scorecards"><ClipboardCheck size={17} /> Scorecards</NavLink>
          </nav>
        )}
        <nav className="nav nav-bottom">
          {admin && <NavLink to="/settings"><SettingsIcon size={17} /> Settings</NavLink>}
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
            <Route path="/coaching" element={<CoachingPage />} />
            <Route path="/coaching/:id" element={<CoachingSessionPage />} />
            <Route path="/moments" element={manage ? <MomentsPage /> : <Navigate to="/" replace />} />
            <Route path="/cases" element={manage ? <CasesPage /> : <Navigate to="/" replace />} />
            <Route path="/cases/:id" element={manage ? <CaseDetailPage /> : <Navigate to="/" replace />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}

function Count({ n }: { n?: number }) {
  return n ? <span className="nav-count" aria-label={`${n} waiting`}>{n}</span> : null;
}
