const LOCAL_API_BASE = "http://127.0.0.1:8000";
const CONFIGURED_API_BASE = import.meta.env.VITE_API_BASE;

function resolveApiBase() {
  if (!CONFIGURED_API_BASE) return LOCAL_API_BASE;
  try {
    const configured = new URL(CONFIGURED_API_BASE);
    return ["127.0.0.1", "localhost", "::1", "[::1]"].includes(configured.hostname)
      ? configured.origin
      : LOCAL_API_BASE;
  } catch {
    return LOCAL_API_BASE;
  }
}

const API_BASE = resolveApiBase();
const DEFAULT_TIMEOUT_MS = 20000;

function errorMessage(payload, status) {
  const detail = payload?.detail ?? payload?.message ?? payload?.error;
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  if (Array.isArray(detail)) {
    const messages = detail.map((item) => item?.msg ?? item?.message ?? String(item)).filter(Boolean);
    if (messages.length) return messages.join(" · ");
  }
  if (detail && typeof detail === "object") {
    const message = detail.message ?? detail.msg;
    if (message) return String(message);
  }
  return `La solicitud fallo (HTTP ${status}).`;
}

async function request(path, options = {}) {
  const {
    timeoutMs = DEFAULT_TIMEOUT_MS,
    headers: optionHeaders = {},
    signal: externalSignal,
    ...fetchOptions
  } = options;
  const controller = new AbortController();
  let timedOut = false;
  const timeoutId = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const abortFromExternal = () => controller.abort();
  if (externalSignal?.aborted) controller.abort();
  else externalSignal?.addEventListener("abort", abortFromExternal, { once: true });

  const hasJsonBody = typeof fetchOptions.body === "string";
  const headers = {
    Accept: "application/json",
    ...(hasJsonBody ? { "Content-Type": "application/json" } : {}),
    ...optionHeaders,
  };

  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...fetchOptions,
      headers,
      signal: controller.signal,
    });
    const text = response.status === 204 ? "" : await response.text();
    let payload = null;
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch {
        payload = text;
      }
    }
    if (!response.ok) {
      if (typeof payload === "string" && payload.trim() && !payload.trim().startsWith("<")) throw new Error(payload.trim());
      throw new Error(errorMessage(payload, response.status));
    }
    return response.status === 204 ? null : payload;
  } catch (err) {
    if (timedOut) throw new Error("La solicitud tardo demasiado. Revisa la conexion y volve a intentarlo.");
    if (err?.name === "AbortError") throw err;
    if (err instanceof TypeError) throw new Error(`No se pudo conectar con el backend en ${API_BASE}.`);
    throw err;
  } finally {
    window.clearTimeout(timeoutId);
    externalSignal?.removeEventListener?.("abort", abortFromExternal);
  }
}

function queryString(values = {}) {
  const query = new URLSearchParams();
  Object.entries(values).forEach(([key, value]) => {
    if (value === "" || value === null || value === undefined || value === false) return;
    query.set(key, value === true ? "true" : String(value));
  });
  const encoded = query.toString();
  return encoded ? `?${encoded}` : "";
}

function articleListArgs(filters, searchOrOptions, maybeOptions) {
  if (typeof filters === "string") {
    return {
      filters: { status: filters, search: typeof searchOrOptions === "string" ? searchOrOptions : "", limit: 300 },
      options: typeof searchOrOptions === "object" ? searchOrOptions : maybeOptions ?? {},
    };
  }
  return { filters: filters ?? {}, options: searchOrOptions ?? {} };
}

export const api = {
  baseUrl: API_BASE,
  health: () => request("/api/health"),
  stats: () => request("/api/stats"),
  config: () => request("/api/config"),
  saveAiConfig: (payload) =>
    request("/api/config/ai", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  testAiConfig: (payload) =>
    request("/api/config/ai/test", {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 65000,
    }),
  base: () => request("/api/data"),
  articles: (filters, searchOrOptions = {}, maybeOptions = {}) => {
    const args = articleListArgs(filters, searchOrOptions, maybeOptions);
    return request(`/api/articles${queryString(args.filters)}`, args.options);
  },
  article: (id) => request(`/api/articles/${id}`),
  patchArticle: (id, payload) =>
    request(`/api/articles/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  patchEntityDetail: (id, payload) =>
    request(`/api/entity-details/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  decide: (id, payload) =>
    request(`/api/articles/${id}/decision`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  bulkDecision: (payload) =>
    request("/api/articles/bulk-decision", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  confirmStoryGroup: (id, payload = {}) =>
    request(`/api/story-groups/${id}/confirm`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  update: (payload) =>
    request("/api/update", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  job: (id) => request(`/api/jobs/${id}`),
  jobs: (filters = {}, options = {}) => request(`/api/jobs${queryString(filters)}`, options),
  sources: () => request("/api/sources"),
  createSource: (payload) =>
    request("/api/sources", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateSource: (id, payload) =>
    request(`/api/sources/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  sourceMetrics: (id, options = {}) => request(`/api/sources/${id}/metrics`, options),
  rules: () => request("/api/rules"),
  learning: () => request("/api/learning"),
  trainLearning: () =>
    request("/api/learning/train", {
      method: "POST",
      timeoutMs: 65000,
    }),
  learningModelUrl: `${API_BASE}/api/learning/model.json`,
  exportUrl: `${API_BASE}/api/export.xlsx`,
};
