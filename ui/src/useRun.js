import { useCallback, useEffect, useRef, useState } from "react";
import { api, streamEvents } from "./api.js";

// Drives one orchestrator run: live events, clarifying questions, approval, final result.
export default function useRun() {
  const [run, setRun] = useState(null);
  const [events, setEvents] = useState([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const closeRef = useRef(null);

  const refresh = useCallback(async (runId) => {
    const r = await api(`/api/runs/${runId}`);
    setRun(r);
    return r;
  }, []);

  const follow = useCallback(
    (runId) => {
      if (closeRef.current) closeRef.current();
      closeRef.current = streamEvents(runId, {
        onEvent: (e) => {
          console.log(`[run] ${e.agent}: ${e.message}`, e); // step trace for debugging (not shown on the page)
          setEvents((xs) => (xs.some((x) => x.seq === e.seq) ? xs : [...xs, e]));
        },
        onPause: () => refresh(runId),
        onDone: () => refresh(runId),
        onError: () => refresh(runId).catch(() => setError("lost connection to the server")),
      });
    },
    [refresh],
  );

  useEffect(() => () => closeRef.current && closeRef.current(), []);

  const start = useCallback(
    async (path, body) => {
      setError("");
      setEvents([]);
      setRun(null);
      setBusy(true);
      try {
        const r = await api(path, { method: "POST", body });
        setRun(r);
        if (r.state !== "DONE") follow(r.run_id);
        return r;
      } catch (e) {
        setError(e.message);
        return null;
      } finally {
        setBusy(false);
      }
    },
    [follow],
  );

  const act = useCallback(
    async (path, body) => {
      if (!run) return;
      setBusy(true);
      try {
        const r = await api(`/api/runs/${run.run_id}/${path}`, { method: "POST", body });
        setRun(r);
        if (r.state !== "DONE" && r.state !== "FAILED") follow(r.run_id);
      } catch (e) {
        setError(e.message);
      } finally {
        setBusy(false);
      }
    },
    [run, follow],
  );

  return {
    run,
    events,
    error,
    busy,
    start,
    answer: (answers) => act("answer", { answers }),
    approve: (approved) => act("approve", { approved }),
  };
}
