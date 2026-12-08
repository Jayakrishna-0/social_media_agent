import { useEffect, useState } from "react";
import { api } from "../api.js";
import { FREQUENCY, fmtDate } from "../lib/format.js";
import { useToast } from "../components/Toast.jsx";
import { useConfirm } from "../components/Dialog.jsx";
import { EmptyState } from "../components/Badges.jsx";
import { PlatformBadge } from "../components/Logos.jsx";
import BrandSchedules from "./BrandSchedules.jsx";

const STATUS_BADGE = { ACTIVE: ["badge-ok", "Active"], PAUSED: ["badge-warn", "Paused"], COMPLETED: ["badge-muted", "Finished"] };

function frequencyLabel(s) {
  const base = FREQUENCY[s.frequency] || s.frequency;
  const times = (s.slots || []).map((x) => x.time).join(", ");
  if (s.frequency === "daily") return `Daily at ${times}`;
  if (s.frequency === "weekly" || s.frequency === "custom") return `${(s.weekdays || []).map((d) => d[0].toUpperCase() + d.slice(1)).join(", ")} at ${times}`;
  return base;
}

function Field({ label, value, muted = false }) {
  return (
    <div className="sched-field">
      <span className="sched-label">{label}</span>
      <span className={`sched-value${muted ? " is-muted" : ""}`}>{value}</span>
    </div>
  );
}

function ScheduleRow({ s, act }) {
  const confirm = useConfirm();
  const [cls, label] = STATUS_BADGE[s.status] || ["badge-muted", s.status];
  const id = encodeURIComponent(s.schedule_id);
  const next = s.next_execution || s.upcoming_runs?.[0];
  const ends = s.end_at || s.end_date;
  const nextText = s.status === "ACTIVE" ? (next ? fmtDate(next) : "—") : s.status === "PAUSED" ? "Paused" : "Ended";
  const remove = async () => {
    if (await confirm({ title: "Delete this schedule?", text: `“${s.original_topic}”: published posts stay online.`, confirmLabel: "Delete schedule" })) {
      act(() => api(`/api/schedules/${id}`, { method: "DELETE" }), "Schedule deleted");
    }
  };
  return (
    <div className="sched-row">
      <div className="sched-top">
        <div className="sched-title">
          <h3>{s.original_topic}</h3>
          {s.preferences?.video_mode === "generate" ? <span className="badge badge-info sched-video">With a video each run</span> : null}
          <span className={`badge ${cls}`}>{label}</span>
        </div>
        <div className="sched-actions">
          {s.status === "ACTIVE" ? <button type="button" className="btn btn-ghost btn-sm" onClick={() => act(() => api(`/api/schedules/${id}/pause`, { method: "POST" }), "Schedule paused", "info")}>Pause</button> : null}
          {s.status === "PAUSED" ? <button type="button" className="btn btn-ghost btn-sm" onClick={() => act(() => api(`/api/schedules/${id}/resume`, { method: "POST" }), "Schedule resumed", "info")}>Resume</button> : null}
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => { window.location.hash = `#posts?schedule=${id}`; }}>View posts</button>
          <button type="button" className="btn btn-danger btn-sm" onClick={remove}>Delete</button>
        </div>
      </div>
      <div className="sched-grid">
        <Field label="Frequency" value={frequencyLabel(s)} />
        <Field label="Next run" value={nextText} muted={s.status !== "ACTIVE"} />
        <Field label="Posts so far" value={`${s.execution_count} post${s.execution_count === 1 ? "" : "s"}`} />
        <Field label="End date" value={ends ? fmtDate(s.end_at || `${s.end_date}T23:59:00+05:30`) : "No end date"} muted={!ends} />
        <div className="sched-field"><span className="sched-label">Platforms</span>
          <span className="mini-badges">{(s.platforms || []).map((p) => <PlatformBadge key={p} platform={p} />)}</span></div>
      </div>
    </div>
  );
}

function PostSchedules() {
  const toast = useToast();
  const [schedules, setSchedules] = useState(null);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);
  const reload = () => setTick((t) => t + 1);

  useEffect(() => {
    let alive = true;
    setSchedules(null); setError("");
    api("/api/schedules")
      .then((r) => { if (alive) setSchedules(r); })
      .catch((err) => { if (alive) setError(err.message); });
    return () => { alive = false; };
  }, [tick]);

  const act = async (fn, okMessage, kind = "success") => {
    try { await fn(); toast(okMessage, kind); reload(); } catch (err) { toast(err.message, "error"); }
  };

  let list;
  if (error) list = <EmptyState title="Could not load schedules" text={error} />;
  else if (!schedules) list = <p className="muted">Loading…</p>;
  else if (!schedules.length) list = <EmptyState title="No schedules" text="Recurring post schedules you create will appear here." action={<a className="btn btn-primary" href="#create">Create a post</a>} />;
  else list = schedules.map((s) => <ScheduleRow key={s.schedule_id} s={s} act={act} />);
  const count = schedules?.length || 0;

  return (
    <div className="card posts-card sched-card">
      <div className="posts-toolbar sched-toolbar">
        <div className="sched-toolbar-title"><h2>Recurring post schedules</h2><span className="badge badge-muted" id="schedules-count" hidden={!count}>{`${count} schedule${count === 1 ? "" : "s"}`}</span></div>
        <button className="btn btn-ghost btn-sm posts-refresh" id="schedules-refresh" type="button" onClick={reload}><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M20 12a8 8 0 1 1-2.3-5.7M20 4v4h-4" /></svg>Refresh</button>
      </div>
      <div id="schedules-list" className="list">{list}</div>
    </div>
  );
}

const readTab = () => (/[?&]tab=post/.test(window.location.hash) ? "post" : "brand");

/* One place for everything that goes out on a timer: the brand's scheduled posts and the recurring post schedules. */
export default function Schedules() {
  const [tab, setTab] = useState(readTab);
  useEffect(() => {
    const onChange = () => setTab(readTab());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  const pick = (t) => { setTab(t); window.history.replaceState(null, "", `#schedules?tab=${t}`); };

  return (
    <section className="view" id="view-schedules">
      <div className="hero hero-row">
        <div><h1>Schedulings</h1><p>Everything going out on a timer, in India time (IST).</p></div>
      </div>
      <div className="segmented" role="tablist" aria-label="Scheduling type">
        <button type="button" role="tab" aria-selected={tab === "brand"} onClick={() => pick("brand")}>Brand schedulings</button>
        <button type="button" role="tab" aria-selected={tab === "post"} onClick={() => pick("post")}>Post schedulings</button>
      </div>
      {tab === "brand" ? <BrandSchedules /> : <PostSchedules />}
    </section>
  );
}
