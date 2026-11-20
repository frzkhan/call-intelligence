import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AudioLines, Lightbulb, Menu, PhoneCall, Settings as SettingsIcon, X } from "lucide-react";
import { api } from "./api";
import { useJobEvents } from "./events";
import CallsPage from "./pages/Calls";
import CallDetailPage from "./pages/CallDetail";
import InsightsPage from "./pages/Insights";
import SettingsPage from "./pages/Settings";

export default function App() {
  useJobEvents();
  const sys = useQuery({ queryKey: ["system"], queryFn: api.system, refetchInterval: 15000 });
  const workerDown = sys.data && sys.data.worker.managed && !sys.data.worker.running;
  const [open, setOpen] = useState(false);
  const loc = useLocation();
  useEffect(() => setOpen(false), [loc.pathname]);

  return (
    <div className={`shell ${open ? "nav-open" : ""}`}>
      <aside className="sidebar" aria-label="Main navigation">
        <div className="brand">
          <span className="brand-mark" aria-hidden><AudioLines size={16} strokeWidth={2.4} /></span>
          <span className="brand-name">Call Intelligence</span>
          <button className="icon-btn nav-close" onClick={() => setOpen(false)} aria-label="Close menu"><X size={18} /></button>
        </div>
        <nav className="nav">
          <NavLink to="/" end className={({ isActive }) => (isActive || loc.pathname.startsWith("/calls") ? "active" : "")}>
            <PhoneCall size={16} /> Calls
          </NavLink>
          <NavLink to="/insights"><Lightbulb size={16} /> Insights</NavLink>
        </nav>
        <nav className="nav nav-bottom">
          <NavLink to="/settings"><SettingsIcon size={16} /> Settings</NavLink>
        </nav>
        <div className="sidebar-foot">
          <span className={`status-dot ${!sys.data ? "" : workerDown ? "bad" : "ok"}`} aria-hidden />
          <span>{!sys.data ? "Connecting…" : workerDown ? "Worker offline" : "Worker running"}</span>
          {sys.data && <span className="version">v{sys.data.version}</span>}
        </div>
      </aside>
      <div className="scrim" onClick={() => setOpen(false)} aria-hidden />

      <div className="main-col">
        <header className="mobile-bar">
          <button className="icon-btn" onClick={() => setOpen(true)} aria-label="Open menu"><Menu size={20} /></button>
          <span className="brand-mark" aria-hidden><AudioLines size={14} strokeWidth={2.4} /></span>
          <span className="brand-name">Call Intelligence</span>
        </header>
        {workerDown && <div className="app-banner error">The processing worker isn't running. New recordings will wait in the queue until it restarts.</div>}
        {sys.isError && <div className="app-banner error">Can't reach the server. Check that <code>callintel serve</code> is running.</div>}
        <main>
          <Routes>
            <Route path="/" element={<CallsPage />} />
            <Route path="/calls/:id" element={<CallDetailPage />} />
            <Route path="/insights" element={<InsightsPage />} />
            <Route path="/insights/:runId" element={<InsightsPage />} />
            <Route path="/settings" element={<Navigate to="/settings/sources" replace />} />
            <Route path="/settings/:tab" element={<SettingsPage />} />
            <Route path="/scorecards" element={<Navigate to="/settings/scorecards" replace />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}
