// Shared constants and formatters (ported from the classic app.js).
export const TZ = "Asia/Kolkata";

export const STEPS = [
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

export const FREQUENCY = {
  hourly: "Every hour",
  every_6_hours: "Every 6 hours",
  every_12_hours: "Every 12 hours",
  daily: "Daily",
  weekly: "Weekly",
  custom: "Custom days",
};

// Same choices as the Create page's "Repeat on a schedule"
export const RECURRENCES = [["hourly", "Every hour"], ["every_6_hours", "Every 6 hours"], ["every_12_hours", "Every 12 hours"], ["daily", "Daily"]];
export const RUNNING = new Set(["PENDING", "RUNNING"]);
export const MAX_BRANDS = 3; // keep in step with MAX_BRANDS in app/storage/brand_store.py

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const dateFmt = new Intl.DateTimeFormat("en-IN", { timeZone: TZ, day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
export function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : `${dateFmt.format(d)} IST`;
}

// Server messages can end with an operator hint ("Run `python connect_apps.py x`"); users don't need it.
export function cleanMessage(text) {
  return String(text || "").replace(/\s*Run `?python connect_apps\.py[^`.]*`?\.?/gi, "").trim();
}

const timeFmt = new Intl.DateTimeFormat("en-IN", { timeZone: TZ, hour: "numeric", minute: "2-digit" });
const dayKeyFmt = new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" });
const dayNameFmt = new Intl.DateTimeFormat("en-IN", { timeZone: TZ, weekday: "long", day: "numeric", month: "short" });

export function dayLabel(iso) {
  const key = dayKeyFmt.format(new Date(iso));
  if (key === dayKeyFmt.format(new Date())) return "Today";
  if (key === dayKeyFmt.format(new Date(Date.now() + 86400000))) return "Tomorrow";
  return dayNameFmt.format(new Date(iso));
}
export const whenLabel = (iso) => `${dayLabel(iso)}, ${timeFmt.format(new Date(iso))}`;
export const pillarOf = (r) => (r.original_topic || r.request_snapshot?.topic || "").replace(/^[^:]+:\s*/, "");
export const pad2 = (n) => String(n).padStart(2, "0");
// <input type="datetime-local"> works in the browser's local time
export const toLocalInput = (date) => `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
// ...except the "When?" fields (Create page, Feed), which are India time like the server's schedules
const istParts = new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
export const toIstInput = (date) => {
  const p = Object.fromEntries(istParts.formatToParts(date).map((x) => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
};
export const typeLabel = (type) => ({ SCHEDULED: "Scheduled run", AGENT: "Feed post" }[type] || "One-time");
export const splitLines = (text) => text.split("\n").map((s) => s.trim()).filter(Boolean);
