// API client for /api/v1. Handles JWT, one-at-a-time token refresh, and the error envelope
// {"error": {"code", "message", "details"}} that every backend failure uses.
import { API_BASE } from "./config.js";

export class ApiError extends Error {
  constructor(status, code, message, details = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

const KEYS = { access: "dispensary.access", refresh: "dispensary.refresh" };
const memory = { access: null, refresh: null };

function load(key) {
  try {
    return sessionStorage.getItem(KEYS[key]);
  } catch {
    return null;
  }
}
function save(key, value) {
  memory[key] = value;
  try {
    value ? sessionStorage.setItem(KEYS[key], value) : sessionStorage.removeItem(KEYS[key]);
  } catch {
    /* storage blocked: tokens live in memory for this tab only */
  }
}
memory.access = load("access");
memory.refresh = load("refresh");

export const hasSession = () => Boolean(memory.access || memory.refresh);

export function endSession(reason) {
  save("access", null);
  save("refresh", null);
  window.dispatchEvent(new CustomEvent("session-ended", { detail: { reason } }));
}

let refreshing = null;
function refreshTokens() {
  // Refresh tokens rotate, so two parallel refreshes would invalidate each other: share one.
  refreshing ??= fetch(`${API_BASE}/auth/refresh/`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ refresh: memory.refresh }),
  })
    .then(async (res) => {
      if (!res.ok) throw new ApiError(401, "session_expired", "Your session ended.");
      const data = await res.json();
      save("access", data.access);
      if (data.refresh) save("refresh", data.refresh);
    })
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

/** Low-level call. Resolves to {status, data, headers}; rejects with ApiError. */
export async function call(method, path, { params, body, headers = {}, auth = true, retried = false } = {}) {
  const url = new URL(API_BASE + path, window.location.origin);
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== "" && value != null) url.searchParams.set(key, value);
  }
  const init = { method, headers: { Accept: "application/json", ...headers } };
  if (auth && memory.access) init.headers.Authorization = `Bearer ${memory.access}`;
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }

  let res;
  try {
    res = await fetch(url, init);
  } catch {
    throw new ApiError(0, "network", "Can't reach the server. Check the connection and try again.");
  }

  if (res.status === 401 && auth && !retried && memory.refresh) {
    try {
      await refreshTokens();
    } catch {
      endSession("expired");
      throw new ApiError(401, "session_expired", "Your session ended. Sign in again.");
    }
    return call(method, path, { params, body, headers, auth, retried: true });
  }

  const text = res.status === 204 ? "" : await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    /* non-JSON body (e.g. a proxy error page) */
  }

  if (!res.ok) {
    const err = data?.error;
    if (res.status === 401 && auth) endSession("expired");
    throw new ApiError(res.status, err?.code ?? "error", err?.message ?? `The server answered ${res.status}.`, err?.details ?? {});
  }
  return { status: res.status, data, headers: res.headers };
}

export const api = {
  async login(username, password) {
    const { data } = await call("POST", "/auth/login/", { body: { username, password }, auth: false });
    save("access", data.access);
    save("refresh", data.refresh);
    return data.user;
  },
  async logout() {
    const refresh = memory.refresh;
    try {
      if (refresh) await call("POST", "/auth/logout/", { body: { refresh } });
    } catch {
      /* already invalid: nothing to revoke */
    }
    endSession("signed-out");
  },
  me: async () => (await call("GET", "/auth/me/")).data,
  get: async (path, params) => (await call("GET", path, { params })).data,
  post: async (path, body, opts = {}) => (await call("POST", path, { body, ...opts })).data,
  patch: async (path, body) => (await call("PATCH", path, { body })).data,
  del: async (path) => (await call("DELETE", path)).data,

  /** Follow pagination until done (or maxPages), for pickers that need the whole set. */
  async listAll(path, params = {}, maxPages = 20) {
    const rows = [];
    for (let page = 1; page <= maxPages; page++) {
      const data = await api.get(path, { ...params, page_size: 100, page });
      rows.push(...data.results);
      if (!data.next) break;
    }
    return rows;
  },
};
