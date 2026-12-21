// A small client for the FastAPI backend. Same origin: the login cookie goes along automatically.
export class ApiError extends Error {
  constructor(status, message, body = null) { super(message); this.status = status; this.body = body; }
}

/* Small storage helper: sessionStorage first, optionally remembered in localStorage. */
export const store = {
  get(key) {
    try { return sessionStorage.getItem(key) || localStorage.getItem(key); } catch { return null; }
  },
  set(key, value, remember) {
    try {
      sessionStorage.setItem(key, value);
      if (remember) localStorage.setItem(key, value); else localStorage.removeItem(key);
    } catch { /* storage unavailable: keep it in memory only */ }
  },
  clear(key) {
    try { sessionStorage.removeItem(key); localStorage.removeItem(key); } catch { /* ignore */ }
  },
};

export const KEY_NAME = "sps_api_key";
let apiKey = store.get(KEY_NAME); // admin (owner) login only
let currentBrand = null;
let onUnauthorized = () => {};
let onBrandMissing = () => {};
export const getApiKey = () => apiKey;
export const setApiKey = (value) => { apiKey = value || null; if (!value) store.clear(KEY_NAME); };
export const setBrand = (id) => { currentBrand = id; };
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn; };
export const setBrandMissingHandler = (fn) => { onBrandMissing = fn; };

function formatDetail(detail) {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail) && detail.message) return detail.message; // {code, message}
  if (Array.isArray(detail)) {
    return detail.map((d) => {
      const field = (d.loc || []).filter((x) => x !== "body").join(" › ");
      return field ? `${field}: ${d.msg}` : d.msg;
    }).join("\n");
  }
  return "Something went wrong";
}

/* api(path, { method, json, form, raw, timeout }) -> parsed JSON (or the Response when raw). Throws ApiError. */
export async function api(path, { method = "GET", json, form, raw = false, timeout = 0 } = {}) {
  // X-Requested-With guards the cookie against cross-site requests; X-API-Key is only sent by the admin login.
  const headers = { "X-Requested-With": "fetch" };
  if (apiKey) headers["X-API-Key"] = apiKey;
  if (currentBrand && !path.startsWith("/api/auth/")) headers["X-Brand-Id"] = currentBrand;
  let body;
  if (form) body = form;
  else if (json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  const controller = timeout ? new AbortController() : null;
  const timer = timeout ? setTimeout(() => controller.abort(), timeout) : 0;
  let res;
  try {
    res = await fetch(path, { method, headers, body, signal: controller?.signal });
  } catch (err) {
    throw new ApiError(0, err?.name === "AbortError"
      ? "This is taking longer than expected. Your post is unchanged; the server may still be finishing, so wait a moment and try again."
      : "Cannot reach the server. Is it running?");
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    let errorBody = null;
    try { errorBody = await res.json(); message = formatDetail(errorBody.detail); } catch { /* not JSON */ }
    if (res.status === 404 && message === "Brand not found" && headers["X-Brand-Id"]) onBrandMissing(); // deleted elsewhere
    if (res.status === 401 && !path.startsWith("/api/auth/")) onUnauthorized();
    throw new ApiError(res.status, message, errorBody);
  }
  if (raw) return res;
  return res.status === 204 ? null : res.json();
}

/* The server's {code, ...} answer for a known problem, e.g. errorCode(err) === "website_blocked". */
export const errorCode = (err) => {
  const detail = err?.body?.detail;
  return detail && typeof detail === "object" && !Array.isArray(detail) ? detail.code || null : null;
};

/* "generated_images/x.png" -> blob: URL fetched through /api/media (cached). Resolves to "" when it cannot be loaded. */
const mediaCache = new Map();
export const clearMediaCache = () => mediaCache.clear();
export async function mediaUrl(path) {
  const [folder, file] = String(path || "").replace(/\\/g, "/").split("/").slice(-2);
  if (!folder || !file) return "";
  if (!mediaCache.has(path)) {
    try {
      const res = await api(`/api/media/${encodeURIComponent(folder)}/${encodeURIComponent(file)}`, { raw: true });
      mediaCache.set(path, URL.createObjectURL(await res.blob()));
    } catch { return ""; }
  }
  return mediaCache.get(path);
}
