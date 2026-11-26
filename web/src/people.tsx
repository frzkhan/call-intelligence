import { useId, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type People } from "./api";
import { ErrorText } from "./components";

/** Agent and team inputs, suggesting names already in use so the same person isn't spelled two ways. */
export function PeopleForm({ initial, onSave, onCancel, saving, error, submitLabel = "Save", note }: {
  initial?: People; onSave: (p: People) => void; onCancel: () => void; saving?: boolean; error?: unknown;
  submitLabel?: string; note?: string;
}) {
  const names = useQuery({ queryKey: ["agent-names"], queryFn: api.agentNames, staleTime: 30_000 });
  const [agent, setAgent] = useState(initial?.agent_ref ?? "");
  const [team, setTeam] = useState(initial?.team_ref ?? "");
  const id = useId();
  return (
    <form className="people-form" onSubmit={(e) => { e.preventDefault(); onSave({ agent_ref: agent.trim() || null, team_ref: team.trim() || null }); }}>
      <label>
        Agent
        <input list={`${id}-agents`} value={agent} onChange={(e) => setAgent(e.target.value)} placeholder="e.g. Ayesha" autoFocus maxLength={200} />
      </label>
      <label>
        <span>Team <span className="muted small">(optional)</span></span>
        <input list={`${id}-teams`} value={team} onChange={(e) => setTeam(e.target.value)} placeholder="e.g. Support" maxLength={200} />
      </label>
      <datalist id={`${id}-agents`}>{names.data?.agents.map((n) => <option key={n} value={n} />)}</datalist>
      <datalist id={`${id}-teams`}>{names.data?.teams.map((n) => <option key={n} value={n} />)}</datalist>
      <div className="row">
        <button type="submit" disabled={saving}>{saving ? "Saving…" : submitLabel}</button>
        <button type="button" className="quiet" onClick={onCancel}>Cancel</button>
      </div>
      {note && <span className="hint">{note}</span>}
      <ErrorText error={error} />
    </form>
  );
}
