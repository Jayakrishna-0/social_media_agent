/* Social Post Studio: a small dependency-free client for the FastAPI backend.
 * Everything from the server (AI captions, website content, errors) is inserted as text
 * via h()/textContent, never as HTML.
 */
"use strict";

const TZ = "Asia/Kolkata";
const KEY_NAME = "sps_api_key";
const PLATFORMS = {
  linkedin: { label: "LinkedIn", badge: "in" },
  whatsapp: { label: "WhatsApp", badge: "W" },
  instagram: { label: "Instagram", badge: "IG" },
  twitter: { label: "X (Twitter)", badge: "X" },
};
const STEPS = [
  ["analysis", "Understanding your input"],
  ["topic_selection", "Choosing a fresh angle"],
  ["research", "Researching the web"],
  ["content", "Writing the post"],
  ["image", "Creating the image"],
  ["video", "Making the video"],
  ["captions", "Adapting for each platform"],
  ["formatting", "Checking platform limits"],
  ["publishing", "Publishing"],
];
const FREQUENCY = {
  hourly: "Every hour",
  every_6_hours: "Every 6 hours",
  every_12_hours: "Every 12 hours",
  daily: "Daily",
  weekly: "Weekly",
  custom: "Custom days",
};
const RUNNING = new Set(["PENDING", "RUNNING"]);

/* ---------------------------------------------------------------- utilities */
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : String(child));
  }
  return el;
}
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const store = {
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

const dateFmt = new Intl.DateTimeFormat("en-IN", { timeZone: TZ, day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : `${dateFmt.format(d)} IST`;
}
// Server messages can end with an operator hint ("Run `python connect_apps.py x`"); users don't need it.
function cleanMessage(text) {
  return String(text || "").replace(/\s*Run `?python connect_apps\.py[^`.]*`?\.?/gi, "").trim();
}

/* A toast: a round icon, the message and a close button. kind: "success" (default) | "info" | "error". */
const TOAST_ICONS = {
  success: "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20zm-1.2-6.2 6-6-1.4-1.4-4.6 4.6-2-2-1.4 1.4 3.4 3.4z",
  info: "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20zM9.5 8v8h2V8h-2zm3 0v8h2V8h-2z",
  error: "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20zm-1-14v6h2V8h-2zm0 8v2h2v-2h-2z",
};
function toast(message, kind = "success") {
  const el = $("#toast");
  const svg = (path, size) => {
    const ns = "http://www.w3.org/2000/svg";
    const node = document.createElementNS(ns, "svg");
    node.setAttribute("viewBox", "0 0 24 24"); node.setAttribute("width", size); node.setAttribute("height", size); node.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(ns, "path");
    p.setAttribute("d", path); p.setAttribute("fill", "currentColor");
    node.append(p);
    return node;
  };
  const close = h("button", { type: "button", class: "toast-close", "aria-label": "Dismiss", onclick: () => { el.hidden = true; } });
  const x = svg("M18.3 5.7 12 12l6.3 6.3-1.4 1.4L10.6 13.4 4.3 19.7 2.9 18.3 9.2 12 2.9 5.7l1.4-1.4 6.3 6.3 6.3-6.3z", "14");
  close.append(x);
  const icon = h("span", { class: `toast-icon toast-${kind}` });
  icon.append(svg(TOAST_ICONS[kind] || TOAST_ICONS.success, "18"));
  el.replaceChildren(icon, h("span", { class: "toast-text" }, message), close);
  el.hidden = false;
  el.classList.remove("toast-enter"); void el.offsetWidth; el.classList.add("toast-enter");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, kind === "error" ? 6000 : 3500);
}

/* Confirmation pop-up in the app's own style: resolves true on the confirm button, false on Cancel / Esc / backdrop. */
function askConfirm({ title, text = "", confirmLabel = "Confirm" }) {
  const dialog = $("#confirm-dialog");
  const body = $("#confirm-text");
  $("#confirm-title").textContent = title;
  body.textContent = text;
  body.hidden = !text;
  $("#confirm-ok").textContent = confirmLabel;
  return new Promise((resolve) => {
    let answer = false;
    const ok = () => { answer = true; dialog.close(); };
    const cancel = () => dialog.close();
    const backdrop = (event) => { if (event.target === dialog) dialog.close(); };
    const done = () => {
      $("#confirm-ok").removeEventListener("click", ok);
      $("#confirm-cancel").removeEventListener("click", cancel);
      dialog.removeEventListener("click", backdrop);
      dialog.removeEventListener("close", done);
      resolve(answer);
    };
    $("#confirm-ok").addEventListener("click", ok);
    $("#confirm-cancel").addEventListener("click", cancel);
    dialog.addEventListener("click", backdrop);
    dialog.addEventListener("close", done);
    dialog.showModal();
    $("#confirm-cancel").focus();  // the safe choice is the default
  });
}

// The networks' own logos (inline SVG: the page's security policy allows no outside images or fonts).
const PLATFORM_LOGOS = {
  linkedin: ["#0a66c2", "M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 4.267 5.455v6.286zM5.337 7.433a2.062 2.062 0 0 1-2.063-2.065 2.064 2.064 0 1 1 2.063 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z"],
  whatsapp: ["#25d366", "M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413z"],
  instagram: ["#e4405f", "M12 0C8.74 0 8.333.015 7.053.072 5.775.132 4.905.333 4.14.63c-.789.306-1.459.717-2.126 1.384S.935 3.35.63 4.14C.333 4.905.131 5.775.072 7.053.012 8.333 0 8.74 0 12s.015 3.667.072 4.947c.06 1.277.261 2.148.558 2.913.306.788.717 1.459 1.384 2.126.667.666 1.336 1.079 2.126 1.384.766.296 1.636.499 2.913.558C8.333 23.988 8.74 24 12 24s3.667-.015 4.947-.072c1.277-.06 2.148-.262 2.913-.558.788-.306 1.459-.718 2.126-1.384.666-.667 1.079-1.335 1.384-2.126.296-.765.499-1.636.558-2.913.06-1.28.072-1.687.072-4.947s-.015-3.667-.072-4.947c-.06-1.277-.262-2.149-.558-2.913-.306-.789-.718-1.459-1.384-2.126C21.319 1.347 20.651.935 19.86.63c-.765-.297-1.636-.499-2.913-.558C15.667.012 15.26 0 12 0zm0 2.16c3.203 0 3.585.016 4.85.071 1.17.055 1.805.249 2.227.415.562.217.96.477 1.382.896.419.42.679.819.896 1.381.164.422.36 1.057.413 2.227.057 1.266.07 1.646.07 4.85s-.015 3.585-.074 4.85c-.061 1.17-.256 1.805-.421 2.227-.224.562-.479.96-.899 1.382-.419.419-.824.679-1.38.896-.42.164-1.065.36-2.235.413-1.274.057-1.649.07-4.859.07-3.211 0-3.586-.015-4.859-.074-1.171-.061-1.816-.256-2.236-.421-.569-.224-.96-.479-1.379-.899-.421-.419-.69-.824-.9-1.38-.165-.42-.359-1.065-.42-2.235-.045-1.26-.061-1.649-.061-4.844 0-3.196.016-3.586.061-4.861.061-1.17.255-1.814.42-2.234.21-.57.479-.96.9-1.381.419-.419.81-.689 1.379-.898.42-.166 1.051-.361 2.221-.421 1.275-.045 1.65-.06 4.859-.06l.045.03zm0 3.678c-3.405 0-6.162 2.76-6.162 6.162 0 3.405 2.76 6.162 6.162 6.162 3.405 0 6.162-2.76 6.162-6.162 0-3.405-2.76-6.162-6.162-6.162zM12 16c-2.21 0-4-1.79-4-4s1.79-4 4-4 4 1.79 4 4-1.79 4-4 4zm7.846-10.405c0 .795-.646 1.44-1.44 1.44-.795 0-1.44-.646-1.44-1.44 0-.794.646-1.439 1.44-1.439.793-.001 1.44.645 1.44 1.439z"],
  twitter: ["#000", "M18.901 1.153h3.68l-8.04 9.19L24 22.846h-7.406l-5.8-7.584-6.638 7.584H.474l8.6-9.83L0 1.154h7.594l5.243 6.932ZM17.61 20.644h2.039L6.486 3.24H4.298Z"],
};

function platformLogo(platform) {
  const logo = PLATFORM_LOGOS[platform];
  if (!logo) return null;
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", logo[1]);
  path.setAttribute("fill", logo[0]);
  svg.append(path);
  return svg;
}

function platformBadge(platform, extraClass = "") {
  const p = PLATFORMS[platform] || { badge: "?", label: platform };
  return h("span", { class: `platform-badge pf-${platform} ${extraClass}`.trim(), title: p.label, "data-name": p.label.replace(" (Twitter)", ""), "aria-label": p.label }, platformLogo(platform) || p.badge);
}

// Badges and channel chips written directly in index.html get the same logos.
function upgradeLogos() {
  for (const el of document.querySelectorAll(".platform-badge")) {
    const key = Object.keys(PLATFORM_LOGOS).find((k) => el.classList.contains(`pf-${k}`));
    if (key && !el.querySelector("svg")) el.replaceChildren(platformLogo(key));
  }
  for (const chip of document.querySelectorAll("#ag-platforms .chip")) {
    const key = chip.querySelector("input")?.value;
    if (PLATFORM_LOGOS[key] && !chip.querySelector(".chip-logo")) {
      const logo = h("span", { class: "chip-logo", "aria-hidden": "true" }, platformLogo(key));
      chip.querySelector("input").after(logo);
    }
  }
}

function execBadge(status) {
  const map = {
    COMPLETED: ["badge-ok", "Published"],
    PARTIALLY_COMPLETED: ["badge-warn", "Partly published"],
    AWAITING_APPROVAL: ["badge-warn", "Needs approval"],
    FAILED: ["badge-bad", "Failed"],
    CANCELLED: ["badge-muted", "Cancelled"],
    RUNNING: ["badge-info", "In progress"],
    PENDING: ["badge-info", "Waiting"],
    SCHEDULED: ["badge-info", "Scheduled"],
  };
  const [cls, label] = map[status] || ["badge-muted", status];
  return h("span", { class: `badge ${cls}` }, label);
}

function destBadge(status) {
  const map = {
    PUBLISHED: ["badge-ok", "Published"],
    FAILED: ["badge-bad", "Failed"],
    UNSUPPORTED: ["badge-muted", "Not supported"],
    SKIPPED: ["badge-muted", "Skipped"],
    PENDING: ["badge-info", "Sending"],
  };
  const [cls, label] = map[status] || ["badge-muted", status];
  return h("span", { class: `badge ${cls}` }, label);
}

function emptyState(title, text, action) {
  return h("div", { class: "empty-state" }, h("strong", {}, title), h("span", {}, text), action ? h("div", { class: "preview-tools" }, action) : null);
}

/* ----------------------------------------------------------------------- API */
let apiKey = store.get(KEY_NAME);

class ApiError extends Error {
  constructor(status, message, body = null) { super(message); this.status = status; this.body = body; }
}

function formatDetail(detail) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => {
      const field = (d.loc || []).filter((x) => x !== "body").join(" › ");
      return field ? `${field}: ${d.msg}` : d.msg;
    }).join("\n");
  }
  return "Something went wrong";
}

async function api(path, { method = "GET", json, form, raw = false, timeout = 0 } = {}) {
  // The login cookie is sent automatically (same origin). X-Requested-With guards it against
  // cross-site requests; X-API-Key is only sent by the admin (owner) login.
  const headers = { "X-Requested-With": "fetch" };
  if (apiKey) headers["X-API-Key"] = apiKey;
  if (brandsState.current && !path.startsWith("/api/auth/")) headers["X-Brand-Id"] = brandsState.current;
  let body;
  if (form) body = form;
  else if (json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  let res;
  const controller = timeout ? new AbortController() : null;
  const timer = timeout ? setTimeout(() => controller.abort(), timeout) : 0;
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
    if (res.status === 404 && message === "Brand not found" && headers["X-Brand-Id"]) {
      brandsState.current = null;  // deleted elsewhere: fall back to the first brand
      store.clear(brandKey());
      loadBrands();
    }
    if (res.status === 401 && !path.startsWith("/api/auth/")) {
      if (apiKey) { apiKey = null; store.clear(KEY_NAME); }
      showLoggedOut("Please log in again.");
    }
    throw new ApiError(res.status, message, errorBody);
  }
  if (raw) return res;
  return res.status === 204 ? null : res.json();
}

const imageCache = new Map();
async function loadImage(imgEl, imagePath) {
  // "generated_images/x.png" -> /api/media/generated_images/x.png, fetched with the API key.
  const [folder, file] = String(imagePath || "").replace(/\\/g, "/").split("/").slice(-2);
  if (!folder || !file) { imgEl.remove(); return; }
  try {
    if (!imageCache.has(imagePath)) {
      const res = await api(`/api/media/${encodeURIComponent(folder)}/${encodeURIComponent(file)}`, { raw: true });
      imageCache.set(imagePath, URL.createObjectURL(await res.blob()));
    }
    imgEl.src = imageCache.get(imagePath);
  } catch {
    imgEl.replaceWith(h("p", { class: "muted" }, "Image could not be loaded."));
  }
}

/* ------------------------------------------------------------ login / account */
let me = null;  // { user_id, email, is_owner } once logged in
let signupMode = false;

function showLoggedIn(user) {
  me = user;
  $("#account").hidden = false;
  $("#account-email").textContent = user.is_owner ? "Admin (API key)" : user.email;
  $("#logout-button").title = `Logged in as ${user.is_owner ? "admin (API key)" : user.email}`;
  if ($("#key-dialog").open) $("#key-dialog").close();
  $("#auth-page").hidden = true;
  document.body.classList.remove("logged-out");
  loadImageFormats().then(() => { renderFormatPicker(); });  // picture formats + whether the image model can edit
}

function showLoggedOut(message) {
  me = null;
  brandsState.list = [];
  brandsState.current = null;
  imageCache.clear();
  $("#account").hidden = true;
  openLoginDialog(message);
}

function setLoginMode(signup) {
  signupMode = signup;
  if (signup) accentTitle($("#login-title"), "Create ", "your account"); else accentTitle($("#login-title"), "Welcome ", "back");
  $("#login-intro").textContent = signup
    ? "Set up your workspace to start publishing across channels."
    : "Sign in to manage your research, drafts, and scheduled posts.";
  $("#signup-note").hidden = !signup;
  $("#login-email-hint").textContent = signup ? "We'll send your 6-digit confirmation code here." : "Use your work or team workspace email.";
  $("#login-password").placeholder = signup ? "At least 8 characters" : "Enter your password";
  $("#login-password").removeAttribute("aria-invalid");
  $("#login-password-hint").hidden = !signup;
  $("#login-submit").textContent = signup ? "Create account" : "Log in";
  $("#login-switch-text").textContent = signup ? "Already have an account?" : "New here?";
  $("#login-switch").textContent = signup ? "Log in" : "Create an account";
  $("#login-password").autocomplete = signup ? "new-password" : "current-password";
  $("#login-forgot").hidden = signup;
  $("#login-error").hidden = true;
}

// The login page replaces the whole app while nobody is logged in.
function openLoginDialog(message) {
  if (!verifyEmail) showAuthCard("login");
  $("#login-error").hidden = !message;
  $("#login-error").textContent = message || "";
  if ($("#key-dialog").open) $("#key-dialog").close();
  document.body.classList.add("logged-out");
  $("#auth-page").hidden = false;
  if (!verifyEmail) $("#login-email").focus();
}

async function checkSession() {
  try {
    showLoggedIn(await api("/api/auth/me"));
    return true;
  } catch {
    if (apiKey) { apiKey = null; store.clear(KEY_NAME); }
    showLoggedOut();
    return false;
  }
}

function setupLogin() {
  $("#login-switch").addEventListener("click", () => setLoginMode(!signupMode));
  $("#login-use-key").addEventListener("click", () => openKeyDialog());
  $("#login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const email = $("#login-email").value.trim();
    const password = $("#login-password").value;
    const error = $("#login-error");
    if (!email || !password) { error.hidden = false; error.textContent = "Enter your email and password."; return; }
    if (signupMode && password.length < 8) { error.hidden = false; error.textContent = "Use at least 8 characters for the password."; return; }
    const button = $("#login-submit");
    button.disabled = true;
    try {
      const result = await api(signupMode ? "/api/auth/signup" : "/api/auth/login", { method: "POST", json: { email, password } });
      $("#login-password").value = "";
      if (result && result.verification_required) { showVerify(result.email, result.detail); return; }
      await finishLogin(signupMode ? "Account created" : "Logged in");
    } catch (err) {
      if (err.body && err.body.verification_required) {  // right password, email not verified yet
        $("#login-password").value = "";
        showVerify(err.body.email, err.message);
        return;
      }
      error.hidden = false;
      error.textContent = err.message;
      if (!signupMode && err.status === 401) $("#login-password").setAttribute("aria-invalid", "true");
    } finally {
      button.disabled = false;
    }
  });
  $("#login-password").addEventListener("input", () => $("#login-password").removeAttribute("aria-invalid"));
  upgradeLogos();
  setupVerify();
  setupReset();
  setupShowPassword();
  setupSidebar();
  // Log out asks first: a misclick should not end the session.
  const logoutDialog = $("#logout-dialog");
  $("#logout-button").addEventListener("click", () => {
    $("#logout-text").textContent = me && me.is_owner
      ? "You'll need the API key to log in as admin again."
      : `You'll be signed out of ${me ? me.email : "your account"} on every device.`;
    logoutDialog.showModal();
    $("#logout-cancel").focus();  // the safe choice is the default
  });
  $("#logout-cancel").addEventListener("click", () => logoutDialog.close());
  logoutDialog.addEventListener("click", (event) => { if (event.target === logoutDialog) logoutDialog.close(); });
  $("#logout-confirm").addEventListener("click", async () => {
    const button = $("#logout-confirm");
    button.disabled = true;
    try { if (!apiKey) await api("/api/auth/logout", { method: "POST" }); } catch { /* logged out anyway */ }
    button.disabled = false;
    logoutDialog.close();
    apiKey = null;
    store.clear(KEY_NAME);
    hidePasswords();
    setLoginMode(false);
    showLoggedOut();
  });
}

async function finishLogin(message) {
  apiKey = null;
  store.clear(KEY_NAME);
  showLoggedIn(await api("/api/auth/me"));
  toast(message);
  await onboardIfNeeded();
  route();
  refreshAgentStatus();
}

let verifyEmail = null;

/* The 6 code boxes (used by "verify email" and "forgot password"): typing moves forward, Backspace
   moves back, arrows move, and pasting (or the phone's "fill code") spreads the digits over the boxes. */
const otpBoxes = (group) => $$(".otp-box", group);
const otpValue = (group) => otpBoxes(group).map((b) => b.value).join("");

function setOtp(group, digits, from = 0) {
  const boxes = otpBoxes(group);
  if (from === 0) boxes.forEach((b) => { b.value = ""; });
  [...digits].slice(0, boxes.length - from).forEach((d, i) => { boxes[from + i].value = d; });
  boxes.forEach((b) => b.classList.toggle("filled", b.value !== ""));
  group.classList.remove("invalid");
}

function otpInvalid(group) {
  group.classList.remove("invalid");
  void group.offsetWidth;  // restart the shake animation
  group.classList.add("invalid");
}

function setupOtpBoxes(group, onComplete) {
  const boxes = otpBoxes(group);
  boxes.forEach((box, i) => {
    box.addEventListener("focus", () => box.select());
    box.addEventListener("input", () => {
      const digits = box.value.replace(/\D/g, "");
      if (digits.length > 1) {  // autofill or pasted into one box: spread the digits
        setOtp(group, digits, digits.length >= boxes.length ? 0 : i);
        boxes[Math.min(otpValue(group).length, boxes.length - 1)].focus();
      } else {
        box.value = digits;
        box.classList.toggle("filled", digits !== "");
        group.classList.remove("invalid");
        if (digits && i < boxes.length - 1) boxes[i + 1].focus();
      }
      if (otpValue(group).length === boxes.length) onComplete();
    });
    box.addEventListener("keydown", (event) => {
      if (event.key === "Backspace" && !box.value && i > 0) {
        event.preventDefault();
        boxes[i - 1].value = "";
        boxes[i - 1].classList.remove("filled");
        boxes[i - 1].focus();
      } else if (event.key === "ArrowLeft" && i > 0) {
        event.preventDefault();
        boxes[i - 1].focus();
      } else if (event.key === "ArrowRight" && i < boxes.length - 1) {
        event.preventDefault();
        boxes[i + 1].focus();
      }
    });
    box.addEventListener("paste", (event) => {
      const digits = (event.clipboardData?.getData("text") || "").replace(/\D/g, "");
      if (!digits) return;
      event.preventDefault();
      setOtp(group, digits, digits.length >= boxes.length ? 0 : i);
      const filled = otpValue(group).length;
      boxes[Math.min(filled, boxes.length - 1)].focus();
      if (filled === boxes.length) onComplete();
    });
  });
}

/* "send a new code (60s)" countdown, one timer per button */
const cooldownTimers = new Map();
function startResendCooldown(button, seconds) {
  clearInterval(cooldownTimers.get(button));
  let left = seconds;
  const tick = () => {
    button.disabled = left > 0;
    button.textContent = left > 0 ? `send a new code (${left}s)` : "send a new code";
    left -= 1;
    if (left < -1) clearInterval(cooldownTimers.get(button));
  };
  tick();
  cooldownTimers.set(button, setInterval(tick, 1000));
}

/* Show password tick boxes: data-for lists the password field ids they reveal. */
function setupShowPassword() {
  for (const box of $$(".show-pass")) {
    box.addEventListener("change", () => {
      for (const id of box.dataset.for.split(" ")) $(`#${id}`).type = box.checked ? "text" : "password";
    });
  }
}

function hidePasswords() {
  for (const box of $$(".show-pass")) {
    box.checked = false;
    for (const id of box.dataset.for.split(" ")) $(`#${id}`).type = "password";
  }
}

/* Which card the login page shows: "login" | "verify" | "reset" */
function showAuthCard(name) {
  $("#login-form").hidden = name !== "login";
  $("#verify-form").hidden = name !== "verify";
  $("#reset-form").hidden = name !== "reset";
  document.body.classList.add("logged-out");
  $("#auth-page").hidden = false;
}

/* ------------------------------------------------------ email verification (OTP) */
function showVerify(email, message) {
  verifyEmail = email;
  showAuthCard("verify");
  const text = $("#verify-text");
  if (message) text.textContent = message;
  else text.replaceChildren("We sent a 6-digit code to ", Object.assign(document.createElement("strong"), { textContent: email }));
  $("#verify-error").hidden = true;
  setOtp($("#otp-boxes"), "");
  startResendCooldown($("#verify-resend"), 60);
  otpBoxes($("#otp-boxes"))[0].focus();
}

function hideVerify() {
  verifyEmail = null;
  clearInterval(cooldownTimers.get($("#verify-resend")));
  showAuthCard("login");
}

function setupVerify() {
  const group = $("#otp-boxes");
  setupOtpBoxes(group, () => $("#verify-form").requestSubmit());
  $("#verify-back").addEventListener("click", () => { hideVerify(); setLoginMode(false); $("#login-email").focus(); });
  $("#verify-resend").addEventListener("click", async () => {
    const error = $("#verify-error");
    try {
      await api("/api/auth/resend", { method: "POST", json: { email: verifyEmail } });
      error.hidden = true;
      setOtp(group, "");
      otpBoxes(group)[0].focus();
      toast("A new code is on its way");
      startResendCooldown($("#verify-resend"), 60);
    } catch (err) {
      error.hidden = false;
      error.textContent = err.message;
      const wait = /Wait (\d+) seconds/.exec(err.message);
      if (wait) startResendCooldown($("#verify-resend"), +wait[1]);
    }
  });
  let busy = false;
  $("#verify-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const error = $("#verify-error");
    const code = otpValue(group);
    if (code.length !== 6) {
      error.hidden = false;
      error.textContent = "Enter all 6 digits from the email.";
      otpBoxes(group)[code.length].focus();
      return;
    }
    const button = $("#verify-submit");
    busy = true;
    button.disabled = true;
    button.textContent = "Verifying…";
    try {
      await api("/api/auth/verify", { method: "POST", json: { email: verifyEmail, code } });
      hideVerify();
      await finishLogin("Email verified. Welcome!");
    } catch (err) {
      error.hidden = false;
      error.textContent = err.message;
      otpInvalid(group);
      setOtp(group, "");
      otpBoxes(group)[0].focus();
    } finally {
      busy = false;
      button.disabled = false;
      button.textContent = "Verify email";
    }
  });
}

/* ------------------------------------------------------------ forgot password */
let resetEmail = null;  // set once the code was sent: step 2 (code + new password)

const accentTitle = (el, plain, accent) => el.replaceChildren(plain, Object.assign(document.createElement("em"), { textContent: accent }));

function showReset(email) {
  resetEmail = null;
  showAuthCard("reset");
  accentTitle($("#reset-title"), "Reset ", "your password");
  $("#reset-text").textContent = "Enter your workspace email and we'll send a 6-digit code to reset your password.";
  $("#reset-step-email").hidden = false;
  $("#reset-step-code").hidden = true;
  $("#reset-resend-row").hidden = true;
  $("#reset-submit").textContent = "Send code";
  $("#reset-error").hidden = true;
  $("#reset-email").value = email || "";
  $("#reset-email").focus();
}

function showResetCode(email) {
  resetEmail = email;
  accentTitle($("#reset-title"), "Choose ", "a new password");
  $("#reset-text").textContent = `If ${email} has an account, we sent it a 6-digit code. Enter it and your new password.`;
  $("#reset-step-email").hidden = true;
  $("#reset-step-code").hidden = false;
  $("#reset-resend-row").hidden = false;
  $("#reset-submit").textContent = "Save new password";
  $("#reset-error").hidden = true;
  $("#reset-password").value = "";
  $("#reset-password2").value = "";
  setOtp($("#reset-otp"), "");
  startResendCooldown($("#reset-resend"), 60);
  otpBoxes($("#reset-otp"))[0].focus();
}

function setupReset() {
  const group = $("#reset-otp");
  const error = $("#reset-error");
  const fail = (message) => { error.hidden = false; error.textContent = message; };
  // a full code moves on to the password field rather than submitting half a form
  setupOtpBoxes(group, () => $("#reset-password").focus());
  $("#login-forgot").addEventListener("click", () => showReset($("#login-email").value.trim()));
  $("#reset-back").addEventListener("click", () => {
    clearInterval(cooldownTimers.get($("#reset-resend")));
    resetEmail = null;
    hidePasswords();
    showAuthCard("login");
    setLoginMode(false);
    $("#login-email").focus();
  });
  $("#reset-resend").addEventListener("click", async () => {
    try {
      await api("/api/auth/forgot", { method: "POST", json: { email: resetEmail } });
      error.hidden = true;
      setOtp(group, "");
      otpBoxes(group)[0].focus();
      toast("A new code is on its way");
      startResendCooldown($("#reset-resend"), 60);
    } catch (err) {
      fail(err.message);
      const wait = /Wait (\d+) seconds/.exec(err.message);
      if (wait) startResendCooldown($("#reset-resend"), +wait[1]);
    }
  });
  let busy = false;
  $("#reset-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const button = $("#reset-submit");
    if (!resetEmail) {  // step 1: send the code
      const email = $("#reset-email").value.trim();
      if (!email || !email.includes("@")) { fail("Enter the email you signed up with."); return; }
      busy = true;
      button.disabled = true;
      try {
        await api("/api/auth/forgot", { method: "POST", json: { email } });
        showResetCode(email);
      } catch (err) {
        fail(err.message);
      } finally {
        busy = false;
        button.disabled = false;
      }
      return;
    }
    // step 2: code + new password
    const code = otpValue(group);
    const password = $("#reset-password").value;
    if (code.length !== 6) { fail("Enter all 6 digits from the email."); otpBoxes(group)[code.length].focus(); return; }
    if (password.length < 8) { fail("Use at least 8 characters for the new password."); $("#reset-password").focus(); return; }
    if (password !== $("#reset-password2").value) { fail("The two passwords don't match."); $("#reset-password2").focus(); return; }
    busy = true;
    button.disabled = true;
    button.textContent = "Saving…";
    try {
      await api("/api/auth/reset", { method: "POST", json: { email: resetEmail, code, password } });
      clearInterval(cooldownTimers.get($("#reset-resend")));
      resetEmail = null;
      hidePasswords();
      showAuthCard("login");
      await finishLogin("Password changed. You're logged in.");
    } catch (err) {
      fail(err.message);
      if (err.status === 400) {  // the code was wrong or expired
        otpInvalid(group);
        setOtp(group, "");
        otpBoxes(group)[0].focus();
      }
    } finally {
      busy = false;
      button.disabled = false;
      if (resetEmail) button.textContent = "Save new password";
    }
  });
}

/* ------------------------------------------------------- API key (admin login) */
function openKeyDialog(message) {
  const dialog = $("#key-dialog");
  $("#key-error").hidden = !message;
  $("#key-error").textContent = message || "";
  $("#key-input").toggleAttribute("aria-invalid", Boolean(message));
  $("#key-input").value = "";
  if (!dialog.open) dialog.showModal();
  $("#key-input").focus();
}

function setupKeyDialog() {
  $("#key-dialog").addEventListener("cancel", () => { if (!me) openLoginDialog(); });
  $("#key-back").addEventListener("click", () => { $("#key-dialog").close(); if (!me) openLoginDialog(); });
  $("#key-close").addEventListener("click", () => $("#key-back").click());
  $("#key-input").addEventListener("input", () => { $("#key-input").removeAttribute("aria-invalid"); $("#key-error").hidden = true; });
  $("#key-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const value = $("#key-input").value.trim();
    if (!value) return;
    apiKey = value;
    let user;
    try {
      user = await api("/api/auth/me");
    } catch (err) {
      apiKey = null;
      $("#key-error").hidden = false;
      $("#key-error").textContent = err.status === 401 ? "That key was not accepted." : err.message;
      $("#key-input").setAttribute("aria-invalid", "true");
      return;
    }
    store.set(KEY_NAME, value, $("#key-remember").checked);
    showLoggedIn(user);
    toast("Logged in as admin");
    route();
  });
}

/* --------------------------------------------------------------------- router */
const loaders = { feed: loadFeed, queue: loadQueue, create: loadCreate, posts: loadPosts, schedules: loadSchedules,
  brand: loadBrand, connections: loadConnections };

function route() {
  const name = (location.hash.replace("#", "") || "feed").split("?")[0];
  const view = loaders[name] ? name : "feed";
  for (const section of $$(".view")) section.hidden = section.id !== `view-${view}`;
  for (const link of $$("[data-nav]")) link.classList.toggle("active", link.dataset.nav === view);
  if (!me) { openLoginDialog(); return; }
  loaders[view]();
}

/* ===================================================================== CREATE */
const createState = { source: "topic", when: "once", busy: false, formats: {}, imageModel: "", idea: null };

function setupCreate() {
  const form = $("#create-form");

  setupSourceDropdown();
  for (const tab of $$("[data-when]")) {
    tab.addEventListener("click", () => {
      createState.when = tab.dataset.when;
      for (const t of $$("[data-when]")) t.setAttribute("aria-selected", String(t === tab));
      $("#repeat-panel").hidden = createState.when !== "repeat";
      updateSubmitLabel();
    });
  }
  for (const box of $$('input[name="platforms"]')) {
    box.addEventListener("change", () => {
      const wa = $('input[name="platforms"][value="whatsapp"]').checked;
      $("#whatsapp-groups").hidden = !wa;
      if (wa) loadGroupChoices();
      renderFormatPicker();
    });
  }
  renderFormatPicker();
  for (const radio of $$('input[name="image_choice"]')) {
    radio.addEventListener("change", syncImageChoice);
  }
  for (const radio of $$('input[name="video_choice"]')) {
    radio.addEventListener("change", () => { $("#video-box").hidden = videoChoice() !== "generate"; updateMediaMix(); });
  }
  for (const radio of $$('input[name="image_choice"]')) radio.addEventListener("change", updateMediaMix);
  updateMediaMix();
  setupDraftPreview(form);
  $("#image-input").addEventListener("change", (event) => {
    const file = event.target.files[0];
    const preview = $("#upload-preview");
    if (!file) { preview.hidden = true; $("#upload-label").textContent = "Click to choose an image"; return; }
    preview.src = URL.createObjectURL(file);
    preview.hidden = false;
    $("#upload-label").textContent = `${file.name} · click to change`;
  });
  $('input[name="start_date"]').addEventListener("input", updateSubmitLabel);
  form.addEventListener("submit", submitCreate);
  $("#ideas-suggest").addEventListener("click", () => fetchIdeas("first"));
  // a website or text is understood as soon as it is entered; a topic gets the button
  $('input[name="website"]').addEventListener("change", () => sourceChanged($('input[name="website"]').value.trim() !== ""));
  $('textarea[name="text"]').addEventListener("change", () => sourceChanged($('textarea[name="text"]').value.trim().length >= 40));
  $('input[name="topic"]').addEventListener("change", () => sourceChanged(false));
  syncIdeasBlock();
  syncImageChoice();
  $("#reset-button").addEventListener("click", resetCreateForm);
  $("#new-post-button").addEventListener("click", () => { resetCreateForm(); window.scrollTo({ top: 0, behavior: "smooth" }); $('input[name="topic"]').focus(); });
}

function resetCreateForm() {
  const form = $("#create-form");
  form.reset();
  resetIdeas();
  createState.formats = {};
  $("#upload-preview").hidden = true;
  $("#upload-label").textContent = "Click to choose an image";
  for (const el of $$("#create-form input, #create-form select, #create-form textarea")) el.dispatchEvent(new Event("change", { bubbles: true }));
  syncIdeasBlock(); syncImageChoice(); updateSubmitLabel(); refreshDraft();
  $("#form-error").hidden = true;
}

function loadCreate() { refreshDraft(); }

/* The sidebar folds to icons only (the choice is remembered). */
function setupSidebar() {
  const button = $("#sidebar-toggle");
  const apply = (collapsed) => {
    document.body.classList.toggle("sidebar-collapsed", collapsed);
    button.setAttribute("aria-expanded", String(!collapsed));
    button.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
  };
  apply(store.get("sidebar") === "collapsed");
  button.addEventListener("click", () => {
    const collapsed = !document.body.classList.contains("sidebar-collapsed");
    apply(collapsed);
    store.set("sidebar", collapsed ? "collapsed" : "open", true);
  });
}

/* Image format per chosen platform: the recommended one is preselected; others (square, story, status) on request. */
function renderFormatPicker() {
  const host = $("#format-picker");
  if (!host) return;
  host.hidden = true;  // sizes are not shown: every channel uses its default picture size
  host.replaceChildren();
  createState.formats = {};
  refreshDraft();
  return;
  // eslint-disable-next-line no-unreachable
  const platforms = PREVIEW_ORDER.filter((p) => $$('input[name="platforms"]:checked').some((b) => b.value === p));
  host.hidden = !platforms.length;
  host.replaceChildren(...(platforms.length ? [h("p", { class: "subpanel-title" }, "Image format"),
    ...platforms.map((p) => {
      const select = h("select", { "aria-label": `${PLATFORMS[p].label} image format` },
        ...Object.entries(IMAGE_FORMATS[p]).map(([name, f]) => h("option", { value: name, selected: (createState.formats[p] || "default") === name },
          `${f.label} · ${f.ratio} · ${dims(f)}${name === "default" ? " (recommended)" : ""}`)));
      select.addEventListener("change", () => { createState.formats[p] = select.value; refreshDraft(); });
      return h("label", { class: "format-row" }, platformBadge(p), h("span", {}, PLATFORMS[p].label), select);
    })] : []));
  refreshDraft();
}

/* ---------------------------------------------------------------- Step 3: AI suggests ideas */
const ideaState = { ideas: [], selected: null, busy: "", error: "", own: "" };
const IDEA_HINTS = {
  website: "We read this website first to understand the product, then suggest 3 ideas for it here.",
  text: "We read your text first, then suggest 3 ideas based on it here.",
  topic: "Not sure how to angle this topic? Let AI suggest 3 ideas, or just create the post.",
};

// The ideas are not a source of their own: they appear under the topic, website or text the user gave.
function resetIdeas() {
  ideaState.ideas = []; ideaState.selected = null; ideaState.error = ""; ideaState.noted = ""; createState.idea = null;
}

// The picked idea is added to the writer's note, where the user can describe it further. Picking another replaces it.
function addIdeaToNote(idea) {
  const field = createState.source === "website" ? $('textarea[name="website_notes"]') : null;
  if (!field) return;
  const line = `${idea.title}: ${idea.description}`;
  const old = ideaState.noted;
  field.value = old && field.value.includes(old) ? field.value.replace(old, line) : [field.value.trim(), line].filter(Boolean).join("\n\n");
  ideaState.noted = line;
  refreshDraft();
}

function syncIdeasBlock() {
  const hint = IDEA_HINTS[createState.source];
  $("#ideas-block").hidden = true;  // idea suggestions are not offered in the form
  if (hint) $("#ideas-hint").textContent = hint;
  updateSubmitLabel();
  renderIdeas();
}

// A new website or text is understood automatically; the old ideas no longer fit it.
function sourceChanged(auto) {
  resetIdeas();
  syncIdeasBlock();
  refreshDraft();
  void auto;
}

async function ideaRequest(extra = {}) {
  const form = $("#create-form");
  const val = (name) => (form.elements[name]?.value || "").trim();
  const platforms = $$('input[name="platforms"]:checked').map((b) => b.value);
  if (!platforms.length) throw new Error("Choose at least one channel in step 2: the ideas are written for them.");
  const body = { platforms, count: 3, avoid: ideaState.ideas.map((i) => i.title), ...extra };
  const source = createState.source;
  if (source === "website") {
    if (!val("website")) throw new Error("Enter the website link or name first: the ideas are based on it.");
    body.website = val("website");
    if (val("website_notes")) body.notes = val("website_notes");
  } else if (source === "text") {
    if (!val("text")) throw new Error("Paste your text first: the ideas are based on it.");
    body.text = val("text");
  } else if (val("topic")) {
    body.product = val("topic");
  }
  if (val("audience")) body.audience = val("audience");
  if (val("offer")) body.notes = [body.notes, `Offer: ${val("offer")}`].filter(Boolean).join(". ");
  if (val("tone")) body.tone = val("tone");
  if (val("language")) body.language = val("language");
  const result = await api("/api/posts/ideas", { method: "POST", json: body, timeout: 120000 });
  return result.ideas;
}

async function fetchIdeas(kind, extra = {}) {
  if (ideaState.busy) return;
  ideaState.busy = kind; ideaState.error = "";
  renderIdeas();
  try {
    const fresh = await ideaRequest(extra);
    ideaState.ideas = [...fresh, ...ideaState.ideas];  // the newest set first; earlier ideas stay selectable
    if (kind === "own") { ideaState.selected = fresh[0]; ideaState.own = ""; }
  } catch (err) {
    ideaState.error = err.message || "The ideas could not be made. Try again.";
  } finally {
    ideaState.busy = "";
    renderIdeas();
  }
}

function renderIdeas() {
  const host = $("#ideas-area");
  if (!host) return;
  const busy = ideaState.busy;
  const first = !ideaState.ideas.length;
  host.hidden = first && !busy && !ideaState.error;
  const suggest = $("#ideas-suggest");
  suggest.hidden = !first;
  suggest.disabled = Boolean(busy);
  suggest.replaceChildren(...(busy === "first" ? [h("span", { class: "spinner", "aria-hidden": "true" }), "Reading and thinking…"] : ["Suggest 3 ideas"]));
  if (createState.idea) {  // confirmed: show it, with a way back
    host.replaceChildren(h("div", { class: "idea-confirmed", role: "status" },
      h("div", {}, h("small", {}, "Using this idea"), h("strong", {}, createState.idea.title),
        h("span", {}, createState.idea.description)),
      h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => { createState.idea = null; updateSubmitLabel(); renderIdeas(); refreshDraft(); } }, "Change idea")),
      h("p", { class: "hint" }, "Next: press “Write the content”. You review the text first; the image is made after you approve it."));
    host.hidden = false;
    return;
  }
  const card = (idea) => {
    const on = ideaState.selected === idea;
    return h("button", {
      type: "button", role: "radio", class: `idea-card${on ? " on" : ""}`, "aria-checked": String(on), disabled: Boolean(busy),
      onclick: () => { ideaState.selected = idea; ideaState.error = ""; addIdeaToNote(idea); renderIdeas(); },
    },
      h("span", { class: "idea-top" }, h("strong", {}, idea.title), on ? h("span", { class: "idea-check" }, "✓ Selected") : null),
      h("span", { class: "idea-desc" }, idea.description),
      h("span", { class: "idea-meta" }, h("em", {}, "Angle: "), idea.angle),
      h("span", { class: "idea-meta" }, h("em", {}, "Audience: "), idea.audience),
      h("span", { class: "idea-meta" }, h("span", { class: "idea-format" }, idea.format)),
      h("span", { class: "idea-why" }, h("em", {}, "Why it could work: "), idea.why_it_works));
  };
  host.replaceChildren(...[
    ideaState.ideas.length ? h("div", { class: "idea-list", role: "radiogroup", "aria-label": "Suggested ideas" }, ...ideaState.ideas.map(card)) : null,
    busy === "first" ? h("p", { class: "hint" }, "Understanding your product and thinking of ideas…") : null,
    ideaState.error ? h("div", { class: "form-error", role: "alert" }, ideaState.error) : null,
    h("div", { class: "idea-footer" },
      h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: Boolean(busy) || first, onclick: () => fetchIdeas("more") },
        ...(busy === "more" ? [h("span", { class: "spinner", "aria-hidden": "true" }), "Thinking…"] : ["Generate more ideas"])),
      h("button", { type: "button", class: "btn btn-primary btn-sm", id: "ideas-continue", disabled: !ideaState.selected || Boolean(busy), onclick: () => {
        createState.idea = ideaState.selected;
        updateSubmitLabel(); renderIdeas(); refreshDraft();
        $("#submit-button").focus();
      } }, "Continue")),
    h("p", { class: "hint" }, ideaState.selected ? "Selected. Press Continue, or pick another idea." : "Pick the idea you like, then press Continue.")].filter(Boolean));
}

/* The preview beside the form: the chosen channels, each in its own picture shape, before anything is made. */
const draftState = { active: null, uploadFile: null, uploadUrl: null, aspectTouched: false, timer: 0 };
const VIDEO_ASPECT_FOR = { linkedin: "16x9", twitter: "16x9", instagram: "9x16", whatsapp: "1x1" };

function setupDraftPreview(form) {
  const schedule = () => { clearTimeout(draftState.timer); draftState.timer = setTimeout(refreshDraft, 150); };
  form.addEventListener("input", schedule);
  form.addEventListener("change", schedule);
  form.elements.video_aspect?.addEventListener("change", (event) => { if (event.isTrusted) draftState.aspectTouched = true; });
  refreshDraft();
}

function draftText() {
  const form = $("#create-form");
  const val = (name) => (form.elements[name]?.value || "").trim();
  const source = createState.source;
  if (source === "topic") return val("topic");
  if (createState.idea) return `${createState.idea.title}\n\n${createState.idea.description}`;
  if (source === "website") return [val("website") && `A post about ${val("website")}`, val("website_notes")].filter(Boolean).join("\n\n");
  return val(source).slice(0, 600);
}

function refreshDraft() {
  const host = $("#draft-preview");
  if (!host) return;
  const form = $("#create-form");
  const platforms = PREVIEW_ORDER.filter((p) => $$('input[name="platforms"]:checked').some((b) => b.value === p));
  const video = videoChoice() === "generate";
  if (video && !draftState.aspectTouched && platforms.length && form.elements.video_aspect) {
    const ratio = formatOf(platforms[0], createState.formats).ratio;  // the first channel's natural video shape
    form.elements.video_aspect.value = { "9:16": "9x16", "1:1": "1x1", "16:9": "16x9" }[ratio] || VIDEO_ASPECT_FOR[platforms[0]];
  }
  const file = imageChoice() === "upload" ? $("#image-input").files[0] || null : null;
  if (file !== draftState.uploadFile) {
    if (draftState.uploadUrl) URL.revokeObjectURL(draftState.uploadUrl);
    draftState.uploadFile = file;
    draftState.uploadUrl = file ? URL.createObjectURL(file) : null;
  }
  const preview = draftPreview({
    platforms,
    formats: createState.formats,
    text: draftText(),
    upload: draftState.uploadUrl,
    imageKind: createState.idea ? "image (made after the text is approved)"
      : { poster: "ad creative", illustration: "illustration", infographic: "infographic", carousel: "carousel", none: "none", upload: "image" }[imageChoice()] || "image",
    videoAspect: video ? form.elements.video_aspect?.value || "16x9" : null,
    link: createState.source === "website" ? ($('input[name="website"]').value || "").trim() : "",
    active: draftState.active,
    onActive: (p) => { draftState.active = p; },
  });
  host.replaceChildren(...(preview ? [preview] : []));
}

function setupSourceDropdown() {
  const toggle = $("#source-toggle");
  const menu = $("#source-menu");
  const options = $$('#source-menu [role="option"]');

  const open = () => {
    menu.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    (options.find((o) => o.getAttribute("aria-selected") === "true") || options[0]).focus();
  };
  const close = (refocus = true) => {
    menu.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    if (refocus) toggle.focus();
  };
  const choose = (option) => {
    createState.source = option.dataset.source;
    for (const o of options) o.setAttribute("aria-selected", String(o === option));
    $("#source-icon").textContent = $(".option-icon", option).textContent;
    $("#source-title").textContent = $("strong", option).textContent;
    $("#source-desc").textContent = $("small", option).textContent;
    for (const panel of $$(".source-panel")) panel.hidden = panel.dataset.panel !== createState.source;
    resetIdeas();
    syncIdeasBlock();
    refreshDraft();
    close(false);
    $(`.source-panel[data-panel="${createState.source}"] input, .source-panel[data-panel="${createState.source}"] textarea`)?.focus();
  };

  toggle.addEventListener("click", () => (menu.hidden ? open() : close()));
  toggle.addEventListener("keydown", (event) => {
    if (["ArrowDown", "ArrowUp"].includes(event.key)) { event.preventDefault(); open(); }
  });
  for (const option of options) {
    option.addEventListener("click", () => choose(option));
    option.addEventListener("keydown", (event) => {
      const i = options.indexOf(option);
      if (event.key === "ArrowDown") { event.preventDefault(); options[(i + 1) % options.length].focus(); }
      else if (event.key === "ArrowUp") { event.preventDefault(); options[(i - 1 + options.length) % options.length].focus(); }
      else if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(option); }
      else if (event.key === "Escape" || event.key === "Tab") close(event.key === "Escape");
    });
  }
  document.addEventListener("click", (event) => {
    if (!menu.hidden && !$("#source-dropdown").contains(event.target)) close(false);
  });
}

// Only the settings that belong to the chosen kind of image are shown.
function syncImageChoice() {
  const choice = imageChoice();
  $("#upload-box").hidden = choice !== "upload";
  $("#ad-settings").hidden = choice !== "poster";
  $("#image-settings").hidden = choice === "upload" || choice === "none";
}

function imageChoice() { return $('input[name="image_choice"]:checked').value; }

const VIDEO_STYLES = [
  ["social", "Social clip: Claude picks the format"],
  ["capability_drop", "Capability drop (~24 s, “X can now…”)"],
  ["use_case", "Use-case story (~25 s)"],
  ["micro_loop", "Micro-loop (8 s, square, loops, no voice)"],
  ["launch", "Launch film (headline scenes)"],
];
const VIDEO_VOICES = [
  ["Charon", "Charon: informative, calm"],
  ["Kore", "Kore: firm, confident"],
  ["Puck", "Puck: upbeat"],
  ["Aoede", "Aoede: breezy, friendly"],
  ["Fenrir", "Fenrir: excitable, energetic"],
  ["Leda", "Leda: youthful"],
  ["Zephyr", "Zephyr: bright"],
  ["Orus", "Orus: firm, steady"],
  ["none", "No voice-over (sound effects only)"],
];
function videoChoice() { return $('input[name="video_choice"]:checked')?.value || "none"; }

// "With an image too" only matters when both an image and a video are made.
function updateMediaMix() {
  $("#media-mix").hidden = !(videoChoice() === "generate" && imageChoice() !== "none");
}

function updateSubmitLabel() {
  const later = createState.when === "repeat" && $('input[name="start_date"]').value;
  const ideas = Boolean(createState.idea);
  $("#submit-button").textContent = createState.when === "once" ? (ideas ? "Write the content" : "Create post") : later ? "Schedule posts" : "Post now and repeat";
  $("#submit-button").disabled = createState.busy;
  $("#image-card").hidden = ideas;  // with a chosen idea the image is made after the text is approved
}

async function loadGroupChoices() {
  const list = $("#group-list");
  list.replaceChildren(h("span", { class: "empty" }, "Loading groups…"));
  try {
    const groups = (await api("/api/whatsapp/groups/selected")).filter((g) => g.enabled);
    if (!groups.length) {
      list.replaceChildren(h("span", { class: "empty" }, "No groups selected yet. ", h("a", { href: "#connections" }, "Choose groups in Connections"), "."));
      return;
    }
    list.replaceChildren(...groups.map((g) =>
      h("label", { class: "chip-check" }, h("input", { type: "checkbox", name: "group", value: g.group_id, checked: true }), g.name)));
  } catch (err) {
    list.replaceChildren(h("span", { class: "empty" }, `Could not load groups: ${err.message}`));
  }
}

function buildRequest() {
  const form = $("#create-form");
  const val = (name) => (form.elements[name]?.value || "").trim();
  const data = new FormData();
  const source = createState.source;

  if (source === "topic") {
    if (!val("topic")) throw new Error("Enter a topic.");
    data.append("topic", createState.idea ? createState.idea.title : val("topic"));
  } else if (source === "website") {
    if (!val("website")) throw new Error("Enter a website link or name.");
    data.append("website", val("website"));
    if (val("website_notes")) data.append("text", val("website_notes"));
  } else if (source === "text") {
    if (!val("text")) throw new Error("Paste the text the post should be based on.");
    data.append("text", val("text"));
  } else {
    if (!val("script")) throw new Error("Paste your script.");
    data.append("script", val("script"));
  }

  const platforms = $$('input[name="platforms"]:checked').map((b) => b.value);
  if (!platforms.length) throw new Error("Choose at least one platform.");
  platforms.forEach((p) => data.append("platforms", p));
  if (platforms.includes("whatsapp")) {
    $$('input[name="group"]:checked').forEach((g) => data.append("whatsapp_group_ids", g.value));
  }

  const picked = Boolean(createState.idea);
  const choice = picked ? "none" : imageChoice();  // a chosen idea: text first, the image is made in the next step
  if (choice === "none" && platforms.includes("instagram") && !picked) {
    throw new Error("Instagram posts need an image. Choose Ad creative, Illustration or upload one.");
  }
  const prefs = {
    tone: val("tone") || "professional",
    language: val("language") || "English",
    max_words: Number(val("max_words")) || 220,
    emoji_level: val("emoji_level") || "minimal",
    include_hashtags: form.elements.include_hashtags.checked,
    image_mode: choice === "none" ? "none" : choice === "upload" ? "reuse_uploaded" : "generate",
    image_style: { illustration: "illustration", infographic: "infographic", carousel: "carousel" }[choice] || "poster",
    use_script_verbatim: source === "script" && form.elements.verbatim.checked,
  };
  if (videoChoice() === "generate") {
    prefs.video_mode = "generate";
    if (choice !== "none") prefs.media_mix = $('input[name="media_mix"]:checked')?.value || "both";
    prefs.video_aspect = val("video_aspect") || "16x9";
    prefs.video_max_seconds = Math.min(60, Math.max(5, Math.round(Number(val("video_max_seconds")) || 5)));
    prefs.video_voice = val("video_voice") || "Charon";
    prefs.video_style = val("video_style") || "social";
    prefs.video_sfx = Boolean(form.elements.video_sfx?.checked);
  }
  const chosenFormats = Object.fromEntries(platforms.filter((p) => createState.formats[p] && createState.formats[p] !== "default")
    .map((p) => [p, createState.formats[p]]));
  if (Object.keys(chosenFormats).length) prefs.image_formats = chosenFormats;
  if (picked) {
    prefs.idea = createState.idea;
    prefs.stage_images = true;
    prefs.audience = val("audience") || createState.idea.audience.slice(0, 200);
  }

  prefs.post_style = val("post_style") || "promotional";
  if (val("offer")) prefs.offer = val("offer");
  if (val("audience")) prefs.audience = val("audience");
  if (val("call_to_action")) prefs.call_to_action = val("call_to_action");
  data.append("preferences", JSON.stringify(prefs));

  if (choice === "upload") {
    const file = $("#image-input").files[0];
    if (!file) throw new Error("Choose an image to upload, or pick another image option.");
    data.append("image", file);
  }

  if (form.elements.review.checked) data.append("review", "true");
  if (createState.when === "repeat") {
    data.append("recurrence", $('input[name="recurrence"]:checked').value);
    if (val("start_date")) data.append("start_date", val("start_date"));
    if (val("end_date")) data.append("end_date", val("end_date"));
  }
  return { data, platforms };
}

async function submitCreate(event) {
  event.preventDefault();
  if (createState.busy) return;
  const errorBox = $("#form-error");
  errorBox.hidden = true;
  let request;
  try {
    request = buildRequest();
  } catch (err) {
    errorBox.textContent = err.message;
    errorBox.hidden = false;
    return;
  }

  setBusy(true);
  try {
    const res = await api("/api/posts/create?wait=false", { method: "POST", form: request.data, raw: true });
    const body = await res.json();
    if (body.status === "SCHEDULED") {
      renderScheduledOnly(body);
      return;
    }
    const record = await followExecution(body.execution_id);
    if (record.status === "AWAITING_APPROVAL") {
      renderApproval($("#result-body"), record);
      toast("Your post is ready for review");
      return;
    }
    let schedule = null;
    if (createState.when === "repeat" && !RUNNING.has(record.status)) schedule = await findSchedule(record.execution_id);
    renderResult($("#result-body"), record, { schedule, expectSchedule: createState.when === "repeat" });
  } catch (err) {
    errorBox.textContent = err.message;
    errorBox.hidden = false;
    showResultEmpty();
  } finally {
    setBusy(false);
  }
}

function setBusy(busy) {
  createState.busy = busy;
  const button = $("#submit-button");
  button.disabled = busy;
  if (busy) button.replaceChildren(h("span", { class: "spinner", "aria-hidden": "true" }), "Working…");
  else updateSubmitLabel();
}

function showResultEmpty() {
  $("#result-empty").hidden = false;
  $("#result-body").hidden = true;
}

async function followExecution(executionId) {
  $("#result-empty").hidden = true;
  const body = $("#result-body");
  body.hidden = false;
  const stepList = h("ol", { class: "steps" });
  body.replaceChildren(h("div", { class: "card" },
    h("div", { class: "card-head progress-head" }, h("h2", {}, "Creating your post…"),
      h("span", { class: "progress-badge" }, h("span", { class: "progress-dot", "aria-hidden": "true" }), "In progress")),
    stepList,
    h("p", { class: "progress-note" },
      h("span", { class: "progress-i", "aria-hidden": "true" }, "i"),
      videoChoice() === "generate"
        ? "With a video this takes 3 to 6 minutes. You can leave this page; the post continues in the background."
        : "This usually takes under a minute. You can leave this page; the post continues in the background.")));
  for (;;) {
    let status;
    try {
      status = await api(`/api/posts/status/${encodeURIComponent(executionId)}`);
    } catch (err) {
      if (err.status === 0) { await sleep(3000); continue; }
      throw err;
    }
    renderSteps(stepList, status.steps || {}, status.errors || []);
    if (!RUNNING.has(status.status)) break;
    await sleep(1500);
  }
  return api(`/api/posts/${encodeURIComponent(executionId)}`);
}

function renderSteps(list, steps, errors = []) {
  const LABEL = { COMPLETED: "Done", RUNNING: "Running", FAILED: "Failed", SKIPPED: "Skipped", PENDING: "Pending" };
  list.replaceChildren(...STEPS.map(([key, label]) => {
    const state = steps[key] || "PENDING";
    const cls = { COMPLETED: "done", RUNNING: "running", FAILED: "failed", SKIPPED: "skipped" }[state] || "";
    const mark = { COMPLETED: "✓", FAILED: "×", SKIPPED: "–" }[state] || (state === "PENDING" ? h("span", { class: "dot-pending" }) : "");
    const note = state === "FAILED" && errors.length ? h("small", { class: "step-error" }, errors[errors.length - 1]) : null;
    return h("li", { class: cls },
      h("div", { class: "step-row" },
        h("span", { class: "dot", "aria-hidden": "true" }, state === "RUNNING" ? h("span", { class: "spinner" }) : mark),
        h("span", { class: "step-label" }, label),
        h("span", { class: "step-state" }, LABEL[state] || state)),
      note);
  }));
}

async function findSchedule(executionId) {
  // The schedule is created right after the first post is published.
  for (let i = 0; i < 6; i++) {
    const schedules = await api("/api/schedules");
    const match = schedules.find((s) => s.source_execution_id === executionId);
    if (match) return match;
    await sleep(1000);
  }
  return null;
}

function renderScheduledOnly(body) {
  $("#result-empty").hidden = true;
  const box = $("#result-body");
  box.hidden = false;
  const s = body.schedule;
  box.replaceChildren(h("div", { class: "card stack" },
    h("div", { class: "banner banner-ok" }, h("div", {}, h("strong", {}, "Schedule created"), h("span", {}, "Nothing was published yet."))),
    scheduleSummary(s),
    h("a", { class: "btn btn-ghost", href: "#schedules" }, "View all schedules")));
  toast("Schedule created");
}

/* ----------------------------------------------------------- result / detail */
const CAPTION_FIELDS = { linkedin: "caption", whatsapp: "whatsapp_message", instagram: "instagram_caption", twitter: "twitter_text" };

function summaryBanner(record) {
  const results = record.destination_results || [];
  const published = results.filter((r) => r.status === "PUBLISHED").length;
  const counts = `${published} of ${results.length} destination${results.length === 1 ? "" : "s"}`;
  if (record.status === "COMPLETED") return h("div", { class: "banner banner-ok" }, h("div", {}, h("strong", {}, "Published"), h("span", {}, `Live on ${counts}.`)));
  if (record.status === "PARTIALLY_COMPLETED") return h("div", { class: "banner banner-warn" }, h("div", {}, h("strong", {}, "Partly published"), h("span", {}, `Published to ${counts}. See the details below.`)));
  if (RUNNING.has(record.status)) return h("div", { class: "banner banner-info" }, h("div", {}, h("strong", {}, "Still working"), h("span", {}, "Refresh in a moment.")));
  const reason = cleanMessage((record.errors || []).find((e) => !e.startsWith("No destination")) || record.errors?.[0]) || "The post could not be published.";
  return h("div", { class: "banner banner-bad" }, h("div", {}, h("strong", {}, "Not published"), h("span", {}, reason)));
}

function destinationList(record) {
  const results = record.destination_results || [];
  if (!results.length) return null;
  return h("div", {}, h("p", { class: "section-title" }, "Destinations"),
    ...results.map((r) => h("div", { class: "dest" },
      platformBadge(r.platform),
      h("div", { class: "dest-main" },
        h("strong", {}, r.target_name || PLATFORMS[r.platform]?.label || r.platform),
        r.external_post_id ? h("small", {}, `Post id: ${r.external_post_id}`) : null,
        r.error ? h("small", {}, cleanMessage(r.error)) : null),
      destBadge(r.status))));
}

function captionPreview(record) {
  const platforms = (record.platforms || []).filter((p) => record[CAPTION_FIELDS[p]]);
  if (!platforms.length && !record.generated_content) return null;
  const textBox = h("div", { class: "preview-text" });
  const tabs = h("div", { class: "preview-tabs", role: "tablist" });
  const tags = (record.hashtags || []).join(" ");
  const show = (p) => {
    const text = p ? record[CAPTION_FIELDS[p]] : record.generated_content;
    textBox.textContent = tags && p !== "twitter" ? `${text}\n\n${tags}` : text;
    for (const b of tabs.children) b.setAttribute("aria-selected", String(b.dataset.p === (p || "")));
  };
  for (const p of platforms) tabs.append(h("button", { type: "button", role: "tab", "data-p": p, onclick: () => show(p) }, PLATFORMS[p].label));
  if (!platforms.length) tabs.append(h("button", { type: "button", role: "tab", "data-p": "", onclick: () => show(null) }, "Post"));
  show(platforms[0] || null);
  const copy = h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: async () => {
    try { await navigator.clipboard.writeText(textBox.textContent); toast("Copied"); } catch { toast("Copy is not available here", "error"); }
  } }, "Copy text");
  return h("div", {}, h("p", { class: "section-title" }, "Preview"), tabs, textBox, h("div", { class: "preview-tools" }, copy));
}

function detailsList(record) {
  const rows = [
    ["Topic", record.original_topic],
    ["Angle", record.content_angle],
    ["Website", record.website_url],
    ["Created", fmtDate(record.created_at)],
    ["Type", typeLabel(record.execution_type)],
    ["Execution id", record.execution_id],
  ].filter(([, v]) => v);
  return h("div", {}, h("p", { class: "section-title" }, "Details"),
    h("dl", { class: "kv" }, ...rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
}

function warningsList(record) {
  const warnings = [...new Set(record.warnings || [])];
  if (!warnings.length) return null;
  return h("details", {}, h("summary", { class: "muted" }, `${warnings.length} note${warnings.length === 1 ? "" : "s"}`),
    h("ul", { class: "note-list" }, ...warnings.map((w) => h("li", {}, w))));
}

function imageBlock(record) {
  if (!record.image_path) return null;
  const img = h("img", { class: "post-image", alt: "Post image" });
  loadImage(img, record.image_path);
  const idea = record.image_concept ? h("p", { class: "hint" }, `Idea: ${record.image_concept}`) : null;
  return h("div", {}, h("p", { class: "section-title" }, "Image"), img, idea);
}

/* --------------------------------------------------------------------- video */
async function loadVideo(videoEl, videoPath, link = null) {
  // Same as images: fetched with the API key, then played from a blob: URL.
  const file = String(videoPath || "").replace(/\\/g, "/").split("/").pop();
  if (!file) { videoEl.remove(); link?.remove(); return; }
  try {
    if (!imageCache.has(videoPath)) {
      const res = await api(`/api/media/generated_videos/${encodeURIComponent(file)}`, { raw: true });
      imageCache.set(videoPath, URL.createObjectURL(await res.blob()));
    }
    videoEl.src = imageCache.get(videoPath);
    if (link) { link.href = imageCache.get(videoPath); link.hidden = false; }
  } catch {
    videoEl.replaceWith(h("p", { class: "muted" }, "Video could not be loaded."));
    link?.remove();
  }
}

function videoInfo(record, withPlayer = true) {
  // the player, a download link, the video's summary and the claims to check
  const claims = record.video_claims_needing_check || [];
  const file = String(record.video_path).replace(/\\/g, "/").split("/").pop();
  const player = h("video", { class: "post-video", controls: "", playsinline: "", preload: "metadata" });
  const download = h("a", { class: "btn btn-ghost btn-sm", download: file, hidden: true }, "Download video");
  loadVideo(player, record.video_path, download);
  return h("div", {}, h("p", { class: "section-title" }, "Video"), withPlayer ? player : null,
    record.video_summary ? h("p", { class: "hint" }, record.video_summary) : null,
    h("div", { class: "preview-tools" }, download),
    claims.length ? h("div", { class: "banner banner-warn video-check" }, h("div", {}, h("strong", {}, "Check these claims"),
      h("ul", { class: "note-list" }, ...claims.map((c) => h("li", {}, c))))) : null);
}

function durationInput(value = 5) {
  return h("label", { class: "duration-field" },
    h("input", { type: "number", min: "5", max: "60", step: "1", value: String(value), inputmode: "numeric", "aria-label": "Video duration in seconds" }),
    h("span", {}, "seconds"));
}

function readDuration(input) {
  const n = Math.round(Number(input.value));
  return Number.isFinite(n) && n > 0 ? Math.min(60, Math.max(5, n)) : 5;
}

/* "Generate video": the only part of the app that uses Claude Code (text and images use OpenAI). */
function videoSection(record, { player = true } = {}) {
  const slot = h("div", { class: "video-section" });
  slot.__player = player;  // false when the platform preview above already plays the video
  fillVideoSection(slot, record);
  return slot;
}

function fillVideoSection(slot, record) {
  const id = record.execution_id;
  if (record.video_status === "RUNNING") {
    slot.replaceChildren(h("div", {}, h("p", { class: "section-title" }, "Video"),
      h("div", { class: "banner banner-info" }, h("span", { class: "spinner", "aria-hidden": "true" }),
        h("div", {}, h("strong", {}, "Claude Code is making the video"),
          h("span", {}, "Usually 3 to 6 minutes. You can leave this page; it keeps going in the background.")))));
    pollVideo(slot, id);
    return;
  }
  if (record.video_path) {
    const block = videoInfo(record, slot.__player !== false);
    const note = record.status === "AWAITING_APPROVAL"
      ? h("p", { class: "hint" }, "The video goes out with the post when you approve it: as a video post on LinkedIn and X, a Reel on Instagram and a video message on WhatsApp.")
      : null;
    slot.replaceChildren(...[block, note].filter(Boolean));
    return;
  }
  if (!record.generated_content || RUNNING.has(record.status) || record.status === "CANCELLED") {
    slot.replaceChildren();
    return;
  }
  const aspect = h("select", { "aria-label": "Video shape", hidden: true },
    h("option", { value: "16x9" }, "Landscape 16:9"),
    h("option", { value: "1x1" }, "Square 1:1"),
    h("option", { value: "9x16" }, "Vertical 9:16"));
  const length = durationInput(5);
  const sfxBox = h("input", { type: "checkbox", "aria-label": "Sound effects" });
  const sfx = h("label", { class: "check" }, sfxBox, " Sound effects");
  const style = h("select", { "aria-label": "Video style" },
    ...VIDEO_STYLES.map(([value, label], i) => h("option", { value, selected: i === 0 }, label)));
  const voice = h("select", { "aria-label": "Voice-over" },
    ...VIDEO_VOICES.map(([value, label], i) => h("option", { value, selected: i === 0 }, label)));
  const error = h("div", { class: "form-error", role: "alert", hidden: true });
  const button = h("button", { type: "button", class: "btn btn-ghost" }, "Generate video");
  button.addEventListener("click", async () => {
    button.disabled = true;
    button.replaceChildren(h("span", { class: "spinner", "aria-hidden": "true" }), "Starting…");
    try {
      const started = await api(`/api/posts/${encodeURIComponent(id)}/video`, {
        method: "POST", json: { aspect: aspect.value, max_seconds: readDuration($("input", length)), voice: voice.value, style: style.value, sfx: sfxBox.checked },
      });
      toast("Video started");
      fillVideoSection(slot, { ...record, ...started, video_status: "RUNNING" });
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
      button.disabled = false;
      button.textContent = "Generate video";
    }
  });
  const published = record.status !== "AWAITING_APPROVAL";
  slot.replaceChildren(h("div", { class: "video-offer" },
    h("div", { class: "video-offer-head" },
      h("span", { class: "video-offer-icon", "aria-hidden": "true" }, "▶"),
      h("div", {}, h("strong", {}, "Video clip (optional)"), h("small", {}, "Turn this post into a short social clip."))),
    h("p", { class: "hint" }, published
      ? "Make a motion-graphics video of this post with Claude Code. The post is no longer waiting for review, so the video is saved here, not posted."
      : "Make a motion-graphics video of this post with Claude Code. It is added to the post before you approve."),
    h("div", { class: "video-actions" }, style, aspect, length, voice, sfx, button),
    error));
}

async function pollVideo(slot, id) {
  while (slot.isConnected) {
    await sleep(5000);
    if (!slot.isConnected) return;
    let record;
    try { record = await api(`/api/posts/${encodeURIComponent(id)}`); } catch { continue; }
    if (record.video_status !== "RUNNING") {
      const view = slot.closest("[data-view]");
      if (record.video_status === "GENERATED" && view?.__rerender) view.__rerender(record);
      else fillVideoSection(slot, record);
      if (record.video_status === "GENERATED") toast("Video ready");
      else {
        const reason = (record.warnings || []).filter((w) => /video/i.test(w)).pop();
        slot.prepend(h("div", { class: "banner banner-warn" }, h("div", {}, h("strong", {}, "The video could not be made"),
          h("span", {}, reason || "See the post's notes for details."))));
      }
      return;
    }
  }
}

function renderResult(container, record, { schedule = null, expectSchedule = false, quiet = false } = {}) {
  const parts = [summaryBanner(record)];
  if (schedule) parts.push(h("div", { class: "banner banner-info" }, h("div", {}, h("strong", {}, "Repeating"), scheduleSummary(schedule))));
  else if (expectSchedule && ["COMPLETED", "PARTIALLY_COMPLETED"].includes(record.status)) {
    parts.push(h("div", { class: "banner banner-info" }, h("div", {}, h("strong", {}, "Schedule"), h("span", {}, "Being set up. Check the Schedules page in a moment."))));
  }
  parts.push(imageBlock(record), videoSection(record), destinationList(record), captionPreview(record), detailsList(record), warningsList(record));
  const card = h("div", { class: "card", "data-view": "" }, ...parts.filter(Boolean));
  card.__rerender = (fresh) => renderResult(container, fresh, { schedule, quiet: true });
  container.replaceChildren(card);
  container.hidden = false;
  if (!quiet) toast(record.status === "COMPLETED" ? "Post published" : record.status === "FAILED" ? "Post not published" : "Done");
}

/* ------------------------------------------------------------ review/approve */
function renderApproval(container, record, { onDone } = {}) {
  const payloads = record.pending_payloads || {};
  const skipped = Object.entries(payloads.rejected || {});
  const approve = h("button", { type: "button", class: "btn btn-primary" }, "Approve & post");
  const discard = h("button", { type: "button", class: "btn btn-danger" }, "Discard");
  const error = h("div", { class: "form-error", role: "alert", hidden: true });

  approve.addEventListener("click", async () => {
    approve.disabled = discard.disabled = true;
    approve.replaceChildren(h("span", { class: "spinner", "aria-hidden": "true" }), "Publishing…");
    try {
      const result = await api(`/api/posts/${encodeURIComponent(record.execution_id)}/approve`, { method: "POST" });
      const full = await api(`/api/posts/${encodeURIComponent(record.execution_id)}`);
      renderResult(container, full, { schedule: result.schedule });
      onDone?.();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
      approve.disabled = discard.disabled = false;
      approve.textContent = "Approve & post";
    }
  });
  discard.addEventListener("click", async () => {
    if (!(await askConfirm({ title: "Discard this post?", text: "Nothing will be published.", confirmLabel: "Discard post" }))) return;
    approve.disabled = discard.disabled = true;
    try {
      await api(`/api/posts/${encodeURIComponent(record.execution_id)}/discard`, { method: "POST" });
      container.replaceChildren(h("div", { class: "card" },
        h("div", { class: "banner banner-info" }, h("div", {}, h("strong", {}, "Post discarded"), h("span", {}, "Nothing was published.")))));
      toast("Post discarded");
      onDone?.();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
      approve.disabled = discard.disabled = false;
    }
  });

  const card = h("div", { class: "card", "data-view": "" },
    h("div", { class: "banner banner-warn", role: "status" }, h("div", {},
      h("strong", {}, "Ready for your review."), " ", h("span", {}, "Nothing has been posted yet."))),
    record.pending_schedule ? h("p", { class: "hint" }, "Approving also starts the repeating schedule.") : null,
    platformPreview(record, { editable: true }),
    videoSection(record, { player: false }),
    skipped.length ? h("div", { class: "skip-block" }, h("p", { class: "section-title" }, "Won’t be posted"),
      h("ul", { class: "skip-list" }, ...skipped.map(([p, reason]) => h("li", {},
        h("span", { class: "skip-who" }, platformBadge(p), h("strong", {}, PLATFORMS[p]?.label || p)),
        h("span", { class: "skip-reason" }, reason))))) : null,
    error,
    h("div", { class: "approve-actions" }, discard, approve));
  card.__rerender = (fresh) => renderApproval(container, fresh, { onDone });
  container.replaceChildren(card);
  container.hidden = false;
}

/* =============================================================== BRAND + AGENT */
const whenFmt = new Intl.DateTimeFormat("en-IN", { timeZone: TZ, weekday: "short", hour: "numeric", minute: "2-digit" });
const timeFmt = new Intl.DateTimeFormat("en-IN", { timeZone: TZ, hour: "numeric", minute: "2-digit" });
const dayKeyFmt = new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" });
const dayNameFmt = new Intl.DateTimeFormat("en-IN", { timeZone: TZ, weekday: "long", day: "numeric", month: "short" });

function dayLabel(iso) {
  const key = dayKeyFmt.format(new Date(iso));
  const today = dayKeyFmt.format(new Date());
  const tomorrow = dayKeyFmt.format(new Date(Date.now() + 86400000));
  if (key === today) return "Today";
  if (key === tomorrow) return "Tomorrow";
  return dayNameFmt.format(new Date(iso));
}
const whenLabel = (iso) => `${dayLabel(iso)}, ${timeFmt.format(new Date(iso))}`;
const pillarOf = (r) => (r.original_topic || r.request_snapshot?.topic || "").replace(/^[^:]+:\s*/, "");
const pad2 = (n) => String(n).padStart(2, "0");
// <input type="datetime-local"> works in the browser's local time
const toLocalInput = (date) => `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
// ...except the "When?" fields (Create page, Feed), which are India time like the server's schedules
const istParts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit",
  day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const toIstInput = (date) => {
  const p = Object.fromEntries(istParts.formatToParts(date).map((x) => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
};
// Same choices as the Create page's "Repeat on a schedule"
const RECURRENCES = [["hourly", "Every hour"], ["every_6_hours", "Every 6 hours"], ["every_12_hours", "Every 12 hours"], ["daily", "Daily"]];

function typeLabel(type) {
  return { SCHEDULED: "Scheduled run", AGENT: "Feed post" }[type] || "One-time";
}

/* ------------------------------------------------------------------ brands (switcher) */
const brandsState = { list: [], current: null };
const brandKey = () => `sps_brand_${me?.user_id || ""}`;
const brandById = (id) => brandsState.list.find((b) => b.brand_id === id) || null;
const defaultBrand = () => brandsState.list.find((b) => b.is_default) || brandsState.list[0] || null;
const brandOf = (record) => brandById(record.brand_id) || defaultBrand();
const mention = (brand) => h("span", { class: "mention-inline" }, `@${brand ? brand.name : "brand"}`);

async function loadBrands() {
  try { brandsState.list = await api("/api/brands"); } catch { brandsState.list = []; }
  const saved = store.get(brandKey());
  const current = brandById(brandsState.current) || brandById(saved) || defaultBrand();
  brandsState.current = current ? current.brand_id : null;
  renderBrandSwitch();
  return brandsState.list;
}

function renderBrandSwitch() {
  const select = $("#brand-switch");
  select.replaceChildren(...brandsState.list.map((b) => h("option", { value: b.brand_id }, `@${b.name}`)));
  if (brandsState.current) select.value = brandsState.current;
  $("#brand-switch-wrap").hidden = brandsState.list.length < 1;
}

function setCurrentBrand(id, { reload = true } = {}) {
  if (!brandById(id) || id === brandsState.current) { renderBrandSwitch(); return; }
  brandsState.current = id;
  store.set(brandKey(), id, true);
  renderBrandSwitch();
  if (reload) {
    feedSignature = "";
    route();
    refreshAgentStatus();
    toast(`Switched to @${brandById(id).name}`);
  }
}

function setupBrandSwitch() {
  $("#brand-switch").addEventListener("change", (e) => setCurrentBrand(e.target.value));
}

/* --- feed count in the navigation --- */
async function refreshAgentStatus() {
  try {
    const status = await api("/api/agent/status");
    $("#feed-count").textContent = status.feed_count;
    $("#feed-count").hidden = !status.feed_count;
    return status;
  } catch { return null; }
}

/* --- first login: add a brand once --- */
async function onboardIfNeeded() {
  const brands = await loadBrands();
  if (!brands.length && !store.get(`sps_onboarded_${me?.user_id || ""}`)) {
    store.set(`sps_onboarded_${me?.user_id || ""}`, "1", true);
    location.hash = "#brand";
  }
}

/* ------------------------------------------------------------------ brands page */
const MAX_BRANDS = 3;  // keep in step with MAX_BRANDS in app/storage/brand_store.py
const brandForm = { editing: null, analysis: null };  // editing: brand id, or null for a new brand
const splitLines = (text) => text.split("\n").map((s) => s.trim()).filter(Boolean);

function setupBrand() {
  $("#brand-analyze").addEventListener("click", analyzeBrand);
  $("#brand-website").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); analyzeBrand(); } });
  $("#brand-form").addEventListener("submit", saveBrand);
  $("#brand-delete").addEventListener("click", deleteBrand);
}

function renderBrandChips(justSaved = null) {
  const chips = brandsState.list.map((b) => {
    const chip = h("button", { type: "button", class: `mention${b.brand_id === brandForm.editing ? " active" : ""}${b.brand_id === justSaved ? " just-saved" : ""}`,
      title: b.is_default ? "Your first brand" : "" }, h("span", { class: "at" }, "@"), b.name);
    chip.addEventListener("click", () => editBrand(b.brand_id));
    return chip;
  });
  const full = brandsState.list.length >= MAX_BRANDS;
  const add = h("button", { type: "button", class: `mention add${brandForm.editing === null ? " active" : ""}`,
    title: full ? `You can have up to ${MAX_BRANDS} brands` : "" }, "+ New brand");
  add.disabled = full;
  add.addEventListener("click", newBrand);
  $("#brand-chips").replaceChildren(...chips, add);
}

async function loadBrand() {
  await loadBrands();
  if (!brandsState.list.length) { newBrand(); return; }
  editBrand(brandById(brandForm.editing) ? brandForm.editing : brandsState.current);
}

function newBrand() {
  brandForm.editing = null;
  brandForm.analysis = null;
  $("#brand-title").textContent = brandsState.list.length ? "Add a brand" : "Set up your first brand";
  $("#brand-website-label").textContent = "The new brand's website";
  $("#brand-analyze").textContent = "Read the website";
  $("#brand-website").value = "";
  fillBrandForm({ use_in_posts: true });
  $("#brand-form").hidden = false;  // can also be filled in by hand
  $("#brand-delete").hidden = true;
  $("#brand-analyze-error").hidden = true;
  $("#brand-error").hidden = true;
  renderBrandChips();
  $("#brand-website").focus();
}

function editBrand(id) {
  const b = brandById(id);
  if (!b) { newBrand(); return; }
  brandForm.editing = id;
  brandForm.analysis = null;
  $("#brand-title").textContent = "Your brands";
  $("#brand-website-label").textContent = `@${b.name}'s website`;
  $("#brand-analyze").textContent = "Read it again";
  $("#brand-website").value = b.website_url || "";
  fillBrandForm(b);
  $("#brand-form").hidden = false;
  $("#brand-delete").hidden = !!b.is_default;
  $("#brand-analyze-error").hidden = true;
  $("#brand-error").hidden = true;
  renderBrandChips();
}

function fillBrandForm(p) {
  $("#bf-name").value = p.name || "";
  $("#bf-website").value = p.website_url || "";
  $("#bf-product").value = p.product || "";
  $("#bf-audience").value = p.audience || "";
  $("#bf-voice").value = p.voice || "";
  $("#bf-facts").value = (p.key_facts || []).join("\n");
  $("#bf-pillars").value = (p.content_pillars || []).join("\n");
  $("#bf-competitors").value = (p.competitors || []).join(", ");
  $("#bf-avoid").value = p.avoid || "";
  $("#bf-use").checked = p.use_in_posts !== false;
}

function readBrandForm() {
  return {
    name: $("#bf-name").value.trim(),
    website_url: $("#bf-website").value.trim() || null,
    product: $("#bf-product").value.trim(),
    audience: $("#bf-audience").value.trim(),
    voice: $("#bf-voice").value.trim(),
    key_facts: splitLines($("#bf-facts").value),
    content_pillars: splitLines($("#bf-pillars").value),
    competitors: $("#bf-competitors").value.split(",").map((s) => s.trim()).filter(Boolean),
    avoid: $("#bf-avoid").value.trim(),
    use_in_posts: $("#bf-use").checked,
  };
}

async function analyzeBrand() {
  const website = $("#brand-website").value.trim();
  const error = $("#brand-analyze-error");
  const button = $("#brand-analyze");
  if (!website) { error.hidden = false; error.textContent = "Paste the website address first."; return; }
  error.hidden = true;
  button.disabled = true;
  const label = button.textContent;
  button.replaceChildren(h("span", { class: "spinner", "aria-hidden": "true" }), "Reading the website…");
  try {
    const result = await api("/api/brands/analyze", { method: "POST", json: { website } });
    brandForm.analysis = { theme_color: result.theme_color, logo_urls: result.logo_urls };
    const keep = brandForm.editing ? { use_in_posts: brandById(brandForm.editing)?.use_in_posts, avoid: $("#bf-avoid").value } : {};
    fillBrandForm({ ...result.draft, ...Object.fromEntries(Object.entries(keep).filter(([, v]) => v !== undefined)) });
    $("#brand-form").hidden = false;
    $("#brand-website").value = result.draft.website_url || website;
    toast("Done. Check the details, then save.");
    $("#brand-form").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    error.hidden = false;
    error.textContent = err.message;
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

async function saveBrand(event) {
  event.preventDefault();
  const body = readBrandForm();
  const error = $("#brand-error");
  if (!body.name) { error.hidden = false; error.textContent = "Give the brand a name."; return; }
  if (brandForm.analysis) Object.assign(body, brandForm.analysis);
  error.hidden = true;
  const button = $("#brand-save");
  button.disabled = true;
  const creating = brandForm.editing === null;
  const firstBrand = !brandsState.list.length;
  try {
    const saved = creating
      ? await api("/api/brands", { method: "POST", json: body })
      : await api(`/api/brands/${encodeURIComponent(brandForm.editing)}`, { method: "PUT", json: body });
    brandForm.analysis = null;
    brandForm.editing = saved.brand_id;
    await loadBrands();
    if (creating) setCurrentBrand(saved.brand_id, { reload: false });  // a new brand is usually the one to post for next
    editBrand(saved.brand_id);
    renderBrandChips(saved.brand_id);
    toast(`@${saved.name} saved`);
    if (firstBrand) location.hash = "#feed";
  } catch (err) {
    error.hidden = false;
    error.textContent = err.message;
  } finally {
    button.disabled = false;
  }
}

async function deleteBrand() {
  const b = brandById(brandForm.editing);
  if (!b || !confirm(`Delete @${b.name}? Its posts and schedules stay, but you can no longer switch to it.`)) return;
  try {
    await api(`/api/brands/${encodeURIComponent(b.brand_id)}`, { method: "DELETE" });
    if (brandsState.current === b.brand_id) brandsState.current = null;
    brandForm.editing = null;
    await loadBrands();
    toast(`@${b.name} deleted`);
    loadBrand();
  } catch (err) { toast(err.message); }
}

/* ------------------------------------------------------------------ feed: make posts */
const genState = { media: "image" };
let feedTimer = null;
let feedSignature = "";

function timeSlot(date) {
  const input = h("input", { type: "datetime-local", value: toLocalInput(date), "aria-label": "Posting time" });
  const remove = h("button", { type: "button", class: "icon-btn", "aria-label": "Remove this post", title: "Remove" }, "×");
  const slot = h("div", { class: "time-slot" }, input, remove);
  remove.addEventListener("click", () => { if ($$("#gen-times .time-slot").length > 1) slot.remove(); syncTimeButtons(); });
  return slot;
}

function syncTimeButtons() {
  const n = $$("#gen-times .time-slot").length;
  $("#gen-add-time").hidden = n >= 3;
  for (const b of $$("#gen-times .icon-btn")) b.hidden = n <= 1;
}

function resetTimes() {
  const tomorrow = new Date();
  tomorrow.setDate(tomorrow.getDate() + 1);
  tomorrow.setHours(10, 0, 0, 0);
  $("#gen-times").replaceChildren(timeSlot(tomorrow));
  syncTimeButtons();
}

function setupFeed() {
  for (const b of $$("#gen-media button")) {
    b.addEventListener("click", () => {
      genState.media = b.dataset.media;
      for (const x of $$("#gen-media button")) x.setAttribute("aria-selected", String(x === b));
      updateGenHint();
    });
  }
  $("#gen-add-time").addEventListener("click", () => {
    const slots = $$("#gen-times input");
    const last = slots.length ? new Date(slots[slots.length - 1].value) : new Date();
    $("#gen-times").append(timeSlot(new Date(last.getTime() + 4 * 3600000)));  // 4 hours after the last one
    syncTimeButtons();
  });
  $("#gen-brand").addEventListener("change", (e) => setCurrentBrand(e.target.value));
  for (const box of $$("#gen-platforms input")) box.addEventListener("change", updateGenHint);
  $("#gen-video-style").addEventListener("change", updateGenHint);
  $("#gen-form").addEventListener("submit", generatePosts);
  resetTimes();
}

let videoAvailable = true;
function updateGenHint() {
  const makesVideo = ["video", "image_video"].includes(genState.media);
  $("#gen-video-len").hidden = !makesVideo;
  $("#gen-video-opts").hidden = !makesVideo;
  // a micro-loop is a silent square loop: the voice-over choice does not apply
  $("#gen-video-voice").disabled = $("#gen-video-style").value === "micro_loop";
  const notes = [];
  const platforms = $$("#gen-platforms input:checked").map((i) => i.value);
  if (genState.media === "text" && platforms.includes("instagram")) notes.push("Instagram needs an image or a video.");
  if (genState.media !== "image" && genState.media !== "text") {
    notes.push(videoAvailable ? "Videos take a few minutes each to make." : "Video is turned off on this server.");
  }
  $("#gen-hint").textContent = notes.join(" ");
}

async function generatePosts(event) {
  event.preventDefault();
  const error = $("#gen-error");
  const fail = (m) => { error.hidden = false; error.textContent = m; };
  const brandId = $("#gen-brand").value;
  const platforms = $$("#gen-platforms input:checked").map((i) => i.value);
  const times = $$("#gen-times input").map((i) => i.value).filter(Boolean).map((v) => new Date(v));
  if (!brandId) return fail("Add a brand first.");
  if (!platforms.length) return fail("Pick at least one place to post.");
  if (!times.length) return fail("Pick when the post should go out.");
  if (times.some((t) => t < new Date(Date.now() + 60000))) return fail("Every time must be in the future.");
  error.hidden = true;
  const button = $("#gen-submit");
  button.disabled = true;
  button.replaceChildren(h("span", { class: "spinner", "aria-hidden": "true" }), "Starting…");
  try {
    const seconds = Math.min(60, Math.max(5, Math.round(Number($("#gen-video-seconds").value)) || 5));
    $("#gen-video-seconds").value = seconds;
    const made = await api("/api/agent/generate", { method: "POST", json: {
      brand_id: brandId, media: genState.media, video_seconds: seconds, platforms, post_times: times.map((t) => t.toISOString()),
      video_style: $("#gen-video-style").value, video_voice: $("#gen-video-voice").value, video_sfx: $("#gen-video-sfx").checked } });
    toast(`Making ${made.length} post${made.length === 1 ? "" : "s"} for @${brandById(brandId)?.name}. They appear below when ready.`);
    feedSignature = "";
    loadFeed();
  } catch (err) {
    fail(err.message);
  } finally {
    button.disabled = false;
    button.textContent = "Make posts";
  }
}

async function loadFeed() {
  clearTimeout(feedTimer);
  await loadBrands();
  const select = $("#gen-brand");
  select.replaceChildren(...brandsState.list.map((b) => h("option", { value: b.brand_id }, `@${b.name}`)));
  if (brandsState.current) select.value = brandsState.current;
  const list = $("#feed-list");
  if (!brandsState.list.length) {
    $("#gen-form").hidden = true;
    $("#feed-status").replaceChildren(h("div", { class: "banner banner-info feed-banner" }, h("div", {},
      h("strong", {}, "Add a brand first"), h("span", {}, "Paste its website once and the feed knows what to post about."),
      h("div", { class: "banner-action" }, h("a", { class: "btn btn-primary btn-sm", href: "#brand" }, "Add a brand")))));
    list.replaceChildren();
    return;
  }
  $("#gen-form").hidden = false;
  let status, items;
  try {
    [status, items] = await Promise.all([api("/api/agent/status"), api("/api/agent/feed")]);
  } catch (err) {
    list.replaceChildren(emptyState("Could not load your feed", err.message));
    return;
  }
  videoAvailable = status.video_available;
  updateGenHint();
  $("#feed-count").textContent = status.feed_count;
  $("#feed-count").hidden = !status.feed_count;
  $("#feed-status").replaceChildren(...(status.making_posts ? [h("div", { class: "banner banner-info feed-banner" }, h("div", {},
    h("strong", {}, "Making your posts…"), h("span", {}, "Each one takes a minute or two (videos longer). They appear below as they're ready.")))] : []));
  const signature = `${brandsState.current}|` + items.map((i) => `${i.execution_id}:${i.status}`).join("|");
  if (signature !== feedSignature || !list.children.length) {  // re-render only when something changed (keeps edits)
    feedSignature = signature;
    list.replaceChildren(...(items.length ? items.map(draftCard)
      : [emptyState(`No drafts for @${brandById(brandsState.current)?.name || "this brand"}`, "Choose what to make above and press “Make posts”.")]));
  }
  if (status.making_posts || items.some((i) => i.status !== "AWAITING_APPROVAL")) {
    feedTimer = setTimeout(() => { if (location.hash === "#feed" || location.hash === "") loadFeed(); }, 4000);
  }
}

/* ------------------------------------------------------------------ feed: one draft */
const TEXT_LIMITS = { linkedin: [3000, 3000], instagram: [2200, 2200], twitter: [280, 280], whatsapp: [4096, 1024] };
const SUGGESTIONS = ["Make it shorter", "More casual", "More professional", "Stronger call to action", "Add a question at the end", "Fewer emojis"];

function draftCard(r) {
  const brand = brandOf(r);
  const head = h("div", { class: "draft-head" },
    h("div", {}, mention(brand), " ", h("span", { class: "feed-topic" }, `· ${pillarOf(r)}`)),
    h("span", { class: "when" }, r.planned_for ? ["Planned for ", h("strong", {}, whenLabel(r.planned_for))] : null),
    h("span", { class: "mini-badges" }, ...(r.platforms || []).map((p) => platformBadge(p))));
  if (r.status !== "AWAITING_APPROVAL") {
    return h("div", { class: "card draft", "data-id": r.execution_id }, head,
      h("div", { class: "feed-making" }, h("span", { class: "spinner", "aria-hidden": "true" }),
        h("span", {}, `Writing a post about “${pillarOf(r)}”…`)));
  }
  const card = h("div", { class: "card draft", "data-id": r.execution_id });
  const id = encodeURIComponent(r.execution_id);
  const payloads = r.pending_payloads || {};
  const platforms = Object.keys(PLATFORMS).filter((p) => payloads[p]?.text);
  const texts = Object.fromEntries(platforms.map((p) => [p, payloads[p].text]));
  const saved = { ...texts };
  let active = null;  // set by show(); keeping it null first stops show() copying the empty box over the text
  const error = h("div", { class: "form-error", role: "alert", hidden: true });
  const fail = (m) => { error.hidden = false; error.textContent = m; };
  const busy = (on) => card.classList.toggle("busy", on);
  const rerender = (fresh) => { feedSignature = ""; card.replaceWith(draftCard(fresh)); };

  /* media */
  const media = h("div", { class: "draft-media" });
  if (r.video_path) {
    const video = h("video", { controls: true, playsinline: true });
    loadVideo(video, r.video_path);
    media.append(video);
  }
  if (r.image_path) {
    const img = h("img", { alt: "Post image" });
    loadImage(img, r.image_path);
    media.append(img);
  }
  if (!r.video_path && !r.image_path) media.append(h("div", { class: "no-media" }, "Text-only post. “Regenerate image” adds a picture."));

  /* editable text, one tab per platform */
  const textarea = h("textarea", { "aria-label": "Post text" });
  const counter = h("div", { class: "draft-count" });
  const tabs = h("div", { class: "preview-tabs", role: "tablist" });
  const limitFor = (p) => TEXT_LIMITS[p][payloads[p]?.image_path || payloads[p]?.video_path ? 1 : 0];
  const updateCount = () => {
    if (!active) return;
    const n = textarea.value.length, max = limitFor(active);
    counter.replaceChildren(h("span", {}, saved[active] !== textarea.value ? "Unsaved changes" : "Saved"), h("span", {}, `${n} / ${max}`));
    counter.classList.toggle("over", n > max);
  };
  const show = (p) => {
    if (active) texts[active] = textarea.value;
    active = p;
    textarea.value = texts[p];
    for (const b of tabs.children) b.setAttribute("aria-selected", String(b.dataset.p === p));
    updateCount();
  };
  for (const p of platforms) tabs.append(h("button", { type: "button", role: "tab", "data-p": p, onclick: () => show(p) }, PLATFORMS[p].label));
  textarea.addEventListener("input", () => { texts[active] = textarea.value; updateCount(); });
  const saveEdits = async () => {
    if (!active) return;
    texts[active] = textarea.value;
    for (const p of platforms) {
      if (texts[p] === saved[p]) continue;
      await api(`/api/agent/feed/${id}/text`, { method: "PUT", json: { platform: p, text: texts[p] } });
      saved[p] = texts[p];
    }
    updateCount();
  };
  textarea.addEventListener("blur", () => { saveEdits().catch((err) => fail(err.message)); });
  if (platforms.length) show(platforms[0]);

  /* suggestions + regenerate */
  const suggestion = h("textarea", { placeholder: "e.g. mention our free trial, use a blue background, sound more playful", maxlength: 600 });
  const chips = h("div", { class: "suggest-chips" }, ...SUGGESTIONS.map((s) => h("button", { type: "button", onclick: () => {
    suggestion.value = suggestion.value ? `${suggestion.value.replace(/[.\s]+$/, "")}. ${s}` : s;
    suggestion.focus();
  } }, s)));
  const regenText = h("button", { type: "button", class: "btn btn-ghost btn-sm" }, "↻ Regenerate text");
  const regenImage = h("button", { type: "button", class: "btn btn-ghost btn-sm" }, "↻ Regenerate image");
  const regenerate = async (what, button) => {
    if (what === "text" && platforms.some((p) => texts[p] !== saved[p]) && !confirm("Regenerating replaces your edits to the text. Continue?")) return;
    error.hidden = true;
    busy(true);
    const label = button.textContent;
    button.replaceChildren(h("span", { class: "spinner", "aria-hidden": "true" }), what === "text" ? "Rewriting…" : "Drawing…");
    try {
      if (what === "image") await saveEdits();  // the new image keeps the text as it is now
      const fresh = await api(`/api/agent/feed/${id}/regenerate-${what}`, { method: "POST", json: { suggestion: suggestion.value.trim() || null } });
      toast(what === "text" ? "New text ready" : "New image ready");
      rerender(fresh);
    } catch (err) {
      fail(err.message);
      busy(false);
      button.textContent = label;
    }
  };
  regenText.addEventListener("click", () => regenerate("text", regenText));
  regenImage.addEventListener("click", () => regenerate("image", regenImage));

  /* review, then "When?" exactly as on the Create page: post once, or repeat on a schedule (India time) */
  const reviewed = h("input", { type: "checkbox" });
  const plannedAhead = r.planned_for && new Date(r.planned_for) > new Date(Date.now() + 60000);
  const start = h("input", { type: "datetime-local", value: plannedAhead ? toIstInput(new Date(r.planned_for)) : "" });
  const end = h("input", { type: "datetime-local" });
  const startHint = h("small", {});
  const startLabel = h("span", {});
  const endField = h("label", { class: "field" }, h("span", {}, "End ", h("em", {}, "(optional)")), end, h("small", {}, "Leave empty to keep posting."));
  const pills = h("div", { class: "pills", role: "radiogroup", "aria-label": "How often" },
    ...RECURRENCES.map(([value, label]) => h("label", { class: "pill" },
      h("input", { type: "radio", name: `recurrence-${id}`, value, ...(value === "daily" ? { checked: "" } : {}) }), h("span", {}, label))));
  const repeatHint = h("p", { class: "hint" }, "This post goes out first. Every run after it researches and writes a fresh post, never a repeat.");
  const whenTabs = [["once", "Post once"], ["repeat", "Repeat on a schedule"]].map(([mode, label]) =>
    h("button", { type: "button", role: "tab", "aria-selected": String(mode === "once"), "data-mode": mode }, label));
  let mode = "once";
  // Schedule uses the time above; Post now publishes this draft right away, whatever the time says.
  const scheduleBtn = h("button", { type: "button", class: "btn btn-primary", disabled: true });
  const postNowBtn = h("button", { type: "button", class: "btn btn-ghost", disabled: true });
  const skipBtn = h("button", { type: "button", class: "btn btn-danger btn-sm" }, "Skip");
  const recurrence = () => pills.querySelector("input:checked")?.value || "daily";
  const labels = () => (mode === "once" ? ["Schedule", "Post now"] : ["Schedule posts", "Post now and repeat"]);
  const syncWhen = () => {
    for (const t of whenTabs) t.setAttribute("aria-selected", String(t.dataset.mode === mode));
    pills.hidden = repeatHint.hidden = endField.hidden = mode !== "repeat";
    startLabel.replaceChildren(mode === "once" ? "When " : "Start ", h("em", {}, "(India time)"));
    startHint.textContent = mode === "once" ? "Pick a time and press Schedule, or press Post now to post it right away."
      : "The first post goes out at this time. Post now sends it right away and repeats from now.";
    [scheduleBtn.textContent, postNowBtn.textContent] = labels();
  };
  for (const t of whenTabs) t.addEventListener("click", () => { mode = t.dataset.mode; syncWhen(); });
  syncWhen();
  const whenBox = h("div", { class: "draft-when" },
    h("p", { class: "section-title" }, "When?"),
    h("div", { class: "segmented", role: "tablist", "aria-label": "Timing" }, ...whenTabs),
    pills,
    h("div", { class: "row-2" }, h("label", { class: "field" }, startLabel, start, startHint), endField),
    repeatHint);
  reviewed.addEventListener("change", () => { scheduleBtn.disabled = postNowBtn.disabled = !reviewed.checked; });
  const leave = (message) => {
    toast(message);
    card.classList.add("leaving");
    setTimeout(() => { card.remove(); feedSignature = ""; if (!$("#feed-list").children.length) loadFeed(); }, 220);
    refreshAgentStatus();
  };
  const send = async (now, button) => {
    const often = RECURRENCES.find(([v]) => v === recurrence())[1].toLowerCase();
    if (!now && !start.value) return fail("Pick a time to schedule it, or use Post now.");
    if (now && !confirm(mode === "once" ? `Post this for @${brand?.name || "this brand"} now?`
      : `Post this for @${brand?.name || "this brand"} now, then a fresh post ${often}?`)) return;
    busy(true);
    const label = button.textContent;
    button.replaceChildren(h("span", { class: "spinner", "aria-hidden": "true" }), now ? "Posting…" : "Scheduling…");
    try {
      await saveEdits();
      let result;
      if (mode === "once" && now) {
        result = await api(`/api/agent/feed/${id}/post-now`, { method: "POST" });
      } else {
        // repeat + Post now: no start, so the server posts this draft now and repeats from now
        const json = mode === "once" ? { when: start.value }
          : { when: now ? null : start.value, end: end.value || null, repeat: recurrence() };
        result = await api(`/api/agent/feed/${id}/schedule`, { method: "POST", json });
      }
      const repeats = mode === "repeat" ? `, then repeats ${often}` : "";
      if (now || result.status !== "AWAITING_APPROVAL") {
        leave((result.status === "COMPLETED" ? "Posted" : "Posted, with problems: see Posts") + repeats);
      } else {
        leave(`Scheduled for ${whenLabel(result.planned_for)}${repeats}`);
      }
    } catch (err) { fail(err.message); busy(false); button.textContent = label; }
  };
  scheduleBtn.addEventListener("click", () => send(false, scheduleBtn));
  postNowBtn.addEventListener("click", () => send(true, postNowBtn));
  skipBtn.addEventListener("click", async () => {
    if (!confirm("Skip this draft? Nothing will be posted.")) return;
    busy(true);
    try {
      await api(`/api/agent/feed/${id}/skip`, { method: "POST" });
      leave("Skipped");
    } catch (err) { fail(err.message); busy(false); }
  });

  const skipped = Object.entries(payloads.rejected || {});
  card.append(...[
    head,
    h("div", { class: "draft-media-col" }, media),
    h("div", { class: "draft-text" },
      h("p", { class: "section-title" }, "Text"), r.content_headline ? h("h3", {}, r.content_headline) : null,
      tabs, textarea, counter,
      skipped.length ? h("p", { class: "hint" }, `Won’t be posted: ${skipped.map(([p, why]) => `${PLATFORMS[p]?.label || p} (${why})`).join("; ")}`) : null,
      h("div", { class: "suggest" },
        h("label", { class: "field-label" }, "Suggestions for the AI ", h("em", { class: "muted" }, "(optional)")),
        chips, suggestion,
        h("div", { class: "suggest-actions" }, regenText, regenImage))),
    h("div", { class: "draft-foot" },
      error,
      whenBox,
      h("label", { class: "review-row" }, reviewed, "I’ve reviewed this post and it’s ready to go"),
      h("div", { class: "publish-row" }, scheduleBtn, postNowBtn, h("span", { class: "spacer" }), skipBtn)),
  ].filter(Boolean));
  return card;
}

/* ------------------------------------------------------------------ queue */
function setupQueue() {
  $("#queue-refresh").addEventListener("click", loadQueue);
}

async function loadQueue() {
  const list = $("#queue-list");
  list.replaceChildren(h("p", { class: "muted" }, "Loading…"));
  let items;
  try { items = await api("/api/agent/queue?days=7"); } catch (err) {
    list.replaceChildren(emptyState("Could not load the queue", err.message));
    return;
  }
  if (!items.length) {
    list.replaceChildren(emptyState("Nothing queued", "Posts you schedule from the feed, and your repeating schedules, show up here.",
      h("a", { class: "btn btn-primary btn-sm", href: "#feed" }, "Open my feed")));
    return;
  }
  const days = new Map();
  for (const item of items) {
    const label = dayLabel(item.when);
    if (!days.has(label)) days.set(label, []);
    days.get(label).push(item);
  }
  list.replaceChildren(...[...days].map(([label, rows]) =>
    h("section", { class: "queue-day" }, h("h2", {}, label), ...rows.map(queueRow))));
}

function queueRow(q) {
  let thumb = h("span", { class: "queue-thumb", "aria-hidden": "true" });
  if (q.image_path) {
    thumb = h("img", { class: "queue-thumb", alt: "" });
    loadImage(thumb, q.image_path);
  }
  const actions = h("div", { class: "queue-actions" });
  if (q.kind === "agent") {
    const postNow = h("button", { type: "button", class: "btn btn-ghost btn-sm" }, "Post now");
    const back = h("button", { type: "button", class: "btn btn-ghost btn-sm" }, "Back to feed");
    postNow.addEventListener("click", async () => {
      if (!(await askConfirm({ title: "Post this now?", text: "It goes out immediately instead of at its planned time.", confirmLabel: "Post now" }))) return;
      postNow.disabled = back.disabled = true;
      try {
        const r = await api(`/api/agent/queue/${encodeURIComponent(q.execution_id)}/post-now`, { method: "POST" });
        toast(r.status === "COMPLETED" ? "Posted" : "Posted, with problems: see Posts");
        loadQueue();
      } catch (err) { toast(err.message, "error"); postNow.disabled = back.disabled = false; }
    });
    back.addEventListener("click", async () => {
      postNow.disabled = back.disabled = true;
      try {
        await api(`/api/agent/queue/${encodeURIComponent(q.execution_id)}/unqueue`, { method: "POST" });
        toast("Moved back to your feed");
        refreshAgentStatus();
        loadQueue();
      } catch (err) { toast(err.message, "error"); postNow.disabled = back.disabled = false; }
    });
    actions.append(postNow, back);
  } else {
    actions.append(h("a", { class: "btn btn-ghost btn-sm", href: "#schedules" }, "Schedule"));
  }
  return h("div", { class: "queue-row" },
    h("span", { class: "queue-time" }, timeFmt.format(new Date(q.when))),
    thumb,
    h("div", { class: "queue-main" },
      h("strong", {}, q.title),
      h("span", { class: "mini-badges" }, ...q.platforms.map((p) => platformBadge(p)),
        h("span", { class: `badge ${q.kind === "agent" ? "badge-info" : "badge-muted"}` }, q.kind === "agent" ? "Scheduled post" : "Repeating"))),
    actions);
}

/* ===================================================================== POSTS */
const postsState = { offset: 0, limit: 15, scheduleId: null };

function setupPosts() {
  $("#filter-platform").addEventListener("change", () => { postsState.offset = 0; loadPosts(); });
  $("#filter-status").addEventListener("change", () => { postsState.offset = 0; loadPosts(); });
  $("#posts-refresh").addEventListener("click", loadPosts);
}

async function loadPosts() {
  const list = $("#posts-list");
  const params = new URLSearchParams({ limit: postsState.limit, offset: postsState.offset });
  if ($("#filter-platform").value) params.set("platform", $("#filter-platform").value);
  if ($("#filter-status").value) params.set("status", $("#filter-status").value);
  if (postsState.scheduleId) params.set("schedule_id", postsState.scheduleId);
  list.replaceChildren(h("p", { class: "muted" }, "Loading…"));
  let page;
  try {
    page = await api(`/api/posts?${params}`);
  } catch (err) {
    list.replaceChildren(emptyState("Could not load posts", err.message));
    return;
  }
  const filterNote = postsState.scheduleId
    ? h("div", { class: "banner banner-info schedule-banner" }, h("div", {}, h("strong", {}, "Showing runs of one schedule")),
      h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => { postsState.scheduleId = null; postsState.offset = 0; loadPosts(); } }, "Show all posts"))
    : null;
  $("#posts-banner").replaceChildren(...[filterNote].filter(Boolean));
  if (!page.items.length) {
    list.replaceChildren(...[emptyState("No posts yet", "Posts you create will show up here.", h("a", { class: "btn btn-primary btn-sm", href: "#create" }, "Create a post"))].filter(Boolean));
    $("#posts-pager").replaceChildren();
    return;
  }
  list.replaceChildren(...page.items.map(postItem));
  renderPager(page);
}

function postItem(item) {
  return h("button", { type: "button", class: "item post-row", onclick: () => openPostDetail(item.execution_id) },
    h("span", { class: "post-topic" }, item.original_topic || "Untitled post"),
    h("span", { class: "post-date" }, fmtDate(item.created_at)),
    h("span", { class: "post-type" }, h("span", { class: `badge badge-plain ${item.execution_type === "SCHEDULED" ? "badge-info" : "badge-muted"}` }, typeLabel(item.execution_type))),
    h("span", { class: "mini-badges" }, ...item.posts.map((p) => platformBadge(p.platform, p.status === "PUBLISHED" ? "" : "is-failed"))),
    h("span", { class: "post-status" }, execBadge(item.status)));
}

function renderPager(page) {
  const pager = $("#posts-pager");
  const prev = h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: page.offset === 0,
    onclick: () => { postsState.offset = Math.max(0, page.offset - page.limit); loadPosts(); } }, "← Newer");
  const next = h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: page.offset + page.limit >= page.total,
    onclick: () => { postsState.offset = page.offset + page.limit; loadPosts(); } }, "Older →");
  pager.replaceChildren(...(page.total > page.limit ? [prev, h("span", { class: "muted" }, `${page.offset + 1}–${Math.min(page.total, page.offset + page.limit)} of ${page.total}`), next] : []));
}

async function openPostDetail(executionId) {
  const dialog = $("#detail-dialog");
  const body = $("#detail-body");
  $("#detail-title").textContent = "Post";
  body.replaceChildren(h("p", { class: "muted" }, "Loading…"));
  dialog.showModal();
  try {
    const record = await api(`/api/posts/${encodeURIComponent(executionId)}`);
    $("#detail-title").textContent = record.original_topic || "Post";
    if (record.status === "AWAITING_APPROVAL") {
      renderApproval(body, record, { onDone: loadPosts });
      return;
    }
    const show = (rec) => {
      const view = h("div", { class: "detail-grid", "data-view": "" },
        h("div", { class: "stack" }, summaryBanner(rec), destinationList(rec), captionPreview(rec), warningsList(rec)),
        h("div", { class: "stack" }, imageBlock(rec), videoSection(rec), detailsList(rec)));
      view.__rerender = show;  // re-render in place once a video is ready (never reopens a closed dialog)
      body.replaceChildren(view);
    };
    show(record);
  } catch (err) {
    body.replaceChildren(h("div", { class: "form-error" }, err.message));
  }
}

/* ================================================================= SCHEDULES */
function setupSchedules() {
  $("#schedules-refresh").addEventListener("click", loadSchedules);
}

function frequencyLabel(s) {
  const base = FREQUENCY[s.frequency] || s.frequency;
  const times = (s.slots || []).map((x) => x.time).join(", ");
  if (s.frequency === "daily") return `Daily at ${times}`;
  if (s.frequency === "weekly" || s.frequency === "custom") return `${(s.weekdays || []).map((d) => d[0].toUpperCase() + d.slice(1)).join(", ")} at ${times}`;
  return base;
}

function scheduleSummary(s) {
  const next = s.next_execution || s.upcoming_runs?.[0];
  return h("dl", { class: "kv" },
    h("dt", {}, "Topic"), h("dd", {}, s.original_topic),
    h("dt", {}, "Repeats"), h("dd", {}, frequencyLabel(s)),
    h("dt", {}, "Next post"), h("dd", {}, next ? fmtDate(next) : "—"),
    h("dt", {}, "Ends"), h("dd", {}, s.end_at || s.end_date ? fmtDate(s.end_at || `${s.end_date}T23:59:00+05:30`) : "No end date"),
    h("dt", {}, "Platforms"), h("dd", {}, (s.platforms || []).map((p) => PLATFORMS[p]?.label || p).join(", ")));
}

async function loadSchedules() {
  const list = $("#schedules-list");
  list.replaceChildren(h("p", { class: "muted" }, "Loading…"));
  let schedules;
  try {
    schedules = await api("/api/schedules");
  } catch (err) {
    list.replaceChildren(emptyState("Could not load schedules", err.message));
    return;
  }
  const count = $("#schedules-count");
  count.hidden = !schedules.length;
  count.textContent = `${schedules.length} schedule${schedules.length === 1 ? "" : "s"}`;
  if (!schedules.length) {
    list.replaceChildren(emptyState("No schedules", "Recurring post schedules you create will appear here.", h("a", { class: "btn btn-primary", href: "#create" }, "Create a post")));
    return;
  }
  list.replaceChildren(...schedules.map(scheduleItem));
}

function scheduleItem(s) {
  const statusBadge = {
    ACTIVE: h("span", { class: "badge badge-ok" }, "Active"),
    PAUSED: h("span", { class: "badge badge-warn" }, "Paused"),
    COMPLETED: h("span", { class: "badge badge-muted" }, "Finished"),
  }[s.status] || h("span", { class: "badge badge-muted" }, s.status);
  const act = async (fn, okMessage, kind = "success") => {
    try { await fn(); toast(okMessage, kind); loadSchedules(); } catch (err) { toast(err.message, "error"); }
  };
  const id = encodeURIComponent(s.schedule_id);
  const actions = [];
  if (s.status === "ACTIVE") actions.push(h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => act(() => api(`/api/schedules/${id}/pause`, { method: "POST" }), "Schedule paused", "info") }, "Pause"));
  if (s.status === "PAUSED") actions.push(h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => act(() => api(`/api/schedules/${id}/resume`, { method: "POST" }), "Schedule resumed", "info") }, "Resume"));
  actions.push(h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => { postsState.scheduleId = s.schedule_id; postsState.offset = 0; location.hash = "#posts"; } }, "View posts"));
  actions.push(h("button", { type: "button", class: "btn btn-danger btn-sm", onclick: async () => {
    if (await askConfirm({ title: "Delete this schedule?", text: `“${s.original_topic}”: published posts stay online.`, confirmLabel: "Delete schedule" })) {
      act(() => api(`/api/schedules/${id}`, { method: "DELETE" }), "Schedule deleted");
    }
  } }, "Delete"));
  const next = s.next_execution || s.upcoming_runs?.[0];
  const ends = s.end_at || s.end_date;
  const field = (label, value, muted = false) => h("div", { class: "sched-field" },
    h("span", { class: "sched-label" }, label), h("span", { class: `sched-value${muted ? " is-muted" : ""}` }, value));
  const nextText = s.status === "ACTIVE" ? (next ? fmtDate(next) : "—") : s.status === "PAUSED" ? "Paused" : "Ended";
  return h("div", { class: "sched-row" },
    h("div", { class: "sched-top" },
      h("div", { class: "sched-title" },
        h("h3", {}, s.original_topic),
        s.preferences?.video_mode === "generate" ? h("span", { class: "badge badge-info sched-video" }, "With a video each run") : null,
        statusBadge),
      h("div", { class: "sched-actions" }, ...actions)),
    h("div", { class: "sched-grid" },
      field("Frequency", frequencyLabel(s)),
      field("Next run", nextText, s.status !== "ACTIVE"),
      field("Posts so far", `${s.execution_count} post${s.execution_count === 1 ? "" : "s"}`),
      field("End date", ends ? fmtDate(s.end_at || `${s.end_date}T23:59:00+05:30`) : "No end date", !ends),
      h("div", { class: "sched-field" }, h("span", { class: "sched-label" }, "Platforms"),
        h("span", { class: "mini-badges" }, ...(s.platforms || []).map((p) => platformBadge(p))))));
}

/* =============================================================== CONNECTIONS */
function setupConnections() {
  $("#connections-refresh").addEventListener("click", () => loadConnections(true));
  $("#discover-groups").addEventListener("click", () => loadGroups(true));
}

// refresh=false may be answered from the server's short per-user cache (cheap page loads).
async function loadConnections(refresh = false) {
  const grid = $("#connections-list");
  grid.replaceChildren(h("p", { class: "muted" }, "Checking connections…"));
  loadGroups(false);
  let statuses;
  try {
    statuses = await api(`/api/connectors/status${refresh === true ? "?refresh=true" : ""}`);
  } catch (err) {
    grid.replaceChildren(emptyState("Could not check connections", err.message));
    return;
  }
  grid.replaceChildren(...statuses.map(connectionCard));
}

function replaceCard(status) {
  const old = $(`#connections-list [data-platform="${status.platform}"]`);
  if (old) old.replaceWith(connectionCard(status));
}

async function connectPlatform(platform, button) {
  const label = PLATFORMS[platform]?.label || platform;
  // Open the tab now, while the click still counts as a user gesture, so popup blockers allow it.
  const popup = window.open("", "_blank");
  button.disabled = true;
  button.textContent = "Connecting…";
  let result;
  try {
    result = await api(`/api/connectors/${platform}/connect`, {
      method: "POST", json: { callback_url: `${location.origin}${location.pathname}#connections` },
    });
  } catch (err) {
    popup?.close();
    toast(err.message, "error");
    button.disabled = false;
    button.textContent = "Connect";
    return;
  }
  if (!result.redirect_url) {  // test mode: connected immediately
    popup?.close();
    if (result.status) replaceCard(result.status);
    toast(`${label} connected`);
    return;
  }
  if (popup) popup.location.href = result.redirect_url;
  else window.open(result.redirect_url, "_blank");
  button.textContent = "Waiting for approval…";
  // Poll until the account shows up (up to 5 minutes), checking only this app, and only while this
  // tab is visible (the user is on the approval tab meanwhile; we check as soon as they come back).
  const deadline = Date.now() + 5 * 60 * 1000;
  while (Date.now() < deadline) {
    await sleep(5000);
    if (!button.isConnected || !me) return;  // the list was reloaded, or the user logged out
    if (document.hidden) continue;
    try {
      const statuses = await api(`/api/connectors/status?platform=${platform}&refresh=true`);
      const s = statuses.find((x) => x.platform === platform);
      if (s && s.state === "CONNECTED") {
        replaceCard(s);
        toast(`${label} connected`);
        if (platform === "whatsapp") loadGroups(false);
        return;
      }
    } catch { /* keep waiting */ }
  }
  button.disabled = false;
  button.textContent = "Connect";
  toast(`${label} was not connected. Try again.`);
}

async function disconnectPlatform(platform, button) {
  const label = PLATFORMS[platform]?.label || platform;
  const groupsNote = platform === "whatsapp" ? " Your saved WhatsApp groups will be cleared too." : "";
  if (!(await askConfirm({ title: `Disconnect ${label}?`, text: `Posts will not be published to ${label} until you connect it again.${groupsNote}`, confirmLabel: "Disconnect" }))) return;
  button.disabled = true;
  button.textContent = "Disconnecting…";
  try {
    replaceCard(await api(`/api/connectors/${platform}/disconnect`, { method: "POST" }));
    toast(`${label} disconnected`);
    if (platform === "whatsapp") loadGroups(false);
  } catch (err) {
    toast(err.message, "error");
    button.disabled = false;
    button.textContent = "Disconnect";
  }
}

function connectionCard(c) {
  const state = {
    CONNECTED: ["badge-ok", "Connected"],
    NOT_CONNECTED: ["badge-muted", "Not connected"],
    AUTH_FAILED: ["badge-bad", "Needs reconnecting"],
    NOT_CONFIGURED: ["badge-warn", "Not configured"],
    ERROR: ["badge-bad", "Error"],
  }[c.state] || ["badge-muted", c.state];
  const label = PLATFORMS[c.platform]?.label || c.platform;
  const help = c.mode === "mock" ? "Test mode: nothing is really posted."
    : {
      NOT_CONNECTED: `No ${label} account is connected yet.`,
      AUTH_FAILED: `The ${label} connection has expired. Reconnect the account.`,
      NOT_CONFIGURED: "Publishing is not set up on the server yet.",
      ERROR: "The connection could not be checked. Try again in a moment.",
    }[c.state] || null;
  let action = null;
  if (c.state === "CONNECTED") {
    action = h("button", { class: "btn btn-ghost btn-sm", type: "button" }, "Disconnect");
    action.addEventListener("click", () => disconnectPlatform(c.platform, action));
  } else if (c.state === "NOT_CONNECTED" || c.state === "AUTH_FAILED") {
    action = h("button", { class: "btn btn-primary btn-sm", type: "button" }, c.state === "AUTH_FAILED" ? "Reconnect" : "Connect");
    action.addEventListener("click", () => connectPlatform(c.platform, action));
  }
  return h("div", { class: "card conn", "data-platform": c.platform },
    h("div", { class: "conn-top" }, platformBadge(c.platform), h("strong", {}, label), h("span", { class: `badge ${state[0]}` }, state[1])),
    help ? h("p", {}, help) : null,
    action ? h("div", { class: "conn-actions" }, action) : null);
}

async function loadGroups(refresh) {
  const box = $("#groups-manage");
  const button = $("#discover-groups");
  box.replaceChildren(h("p", { class: "muted" }, refresh ? "Looking for groups…" : "Loading…"));
  button.disabled = true;
  try {
    const result = await api(`/api/whatsapp/groups?refresh=${refresh}`);
    if (!result.groups.length) {
      box.replaceChildren(h("p", { class: "muted" }, result.message || (result.supported
        ? "No groups found yet. Click “Find groups”."
        : "Your WhatsApp connection does not support groups.")));
      return;
    }
    box.replaceChildren(h("div", { class: "groups-table" }, ...result.groups.map(groupRow)));
  } catch (err) {
    box.replaceChildren(h("p", { class: "muted" }, err.message));
  } finally {
    button.disabled = false;
  }
}

function groupRow(g) {
  const box = h("input", { type: "checkbox", checked: g.selected, disabled: !g.available });
  box.addEventListener("change", async () => {
    box.disabled = true;
    try {
      if (box.checked) await api("/api/whatsapp/groups/select", { method: "POST", json: { group_ids: [g.group_id] } });
      else await api(`/api/whatsapp/groups/${encodeURIComponent(g.group_id)}`, { method: "DELETE" });
      toast(box.checked ? `“${g.name}” will receive posts` : `“${g.name}” removed`);
    } catch (err) {
      box.checked = !box.checked;
      toast(err.message, "error");
    } finally {
      box.disabled = !g.available;
    }
  });
  return h("label", { class: "group-row" }, box, h("span", {}, g.name, " ", h("small", {}, g.available ? "" : "(no longer found)")));
}

/* ====================================================================== boot */
function setupDialogs() {
  for (const btn of $$("[data-close]")) btn.addEventListener("click", () => btn.closest("dialog").close());
  const detail = $("#detail-dialog");
  detail.addEventListener("click", (event) => { if (event.target === detail) detail.close(); });
}

document.addEventListener("DOMContentLoaded", async () => {
  setupLogin();
  setupKeyDialog();
  setupDialogs();
  setupCreate();
  setupPosts();
  setupSchedules();
  setupConnections();
  updateSubmitLabel();
  window.addEventListener("hashchange", () => { if (me) route(); });
  setupBrand();
  setupBrandSwitch();
  setupFeed();
  setupQueue();
  if (await checkSession()) {
    await onboardIfNeeded();
    route();
    refreshAgentStatus();
  }
});
