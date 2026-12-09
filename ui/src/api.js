// Thin client for the gateway (M1). The API URL comes from window.APP_CONFIG at runtime.
const base = () => (window.APP_CONFIG && window.APP_CONFIG.apiUrl) || "";

let token = typeof localStorage !== "undefined" ? localStorage.getItem("token") : null;

export function setToken(t) {
  token = t;
  if (t) localStorage.setItem("token", t);
  else localStorage.removeItem("token");
}
export const getToken = () => token;

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export async function api(path, { method = "GET", body } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(base() + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    if (res.status === 401 && token) setToken(null);
    throw new ApiError(res.status, detail || `request failed (${res.status})`);
  }
  return data;
}

// Live run events over SSE. Returns a function that closes the stream.
export function streamEvents(runId, { onEvent, onPause, onDone, onError }) {
  const es = new EventSource(`${base()}/api/runs/${runId}/events?token=${encodeURIComponent(token || "")}`);
  es.onmessage = (m) => onEvent && onEvent(JSON.parse(m.data));
  es.addEventListener("waiting", (m) => {
    es.close();
    onPause && onPause(JSON.parse(m.data));
  });
  es.addEventListener("done", (m) => {
    es.close();
    onDone && onDone(JSON.parse(m.data));
  });
  es.onerror = () => {
    if (es.readyState === EventSource.CLOSED) onError && onError();
  };
  return () => es.close();
}
