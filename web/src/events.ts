import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { Job } from "./api";

/** Listens to job progress from the server and refreshes affected queries. */
export function useJobEvents() {
  const qc = useQueryClient();
  useEffect(() => {
    const es = new EventSource("/api/events");
    es.addEventListener("job", (ev) => {
      const job: Job = JSON.parse((ev as MessageEvent).data);
      qc.invalidateQueries({ queryKey: ["calls"] });
      qc.invalidateQueries({ queryKey: ["call", job.call_id] });
    });
    return () => es.close();
  }, [qc]);
}
