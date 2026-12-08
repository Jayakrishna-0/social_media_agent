import { useEffect, useState } from "react";
import { api } from "../api.js";
import { useToast } from "../components/Toast.jsx";
import { useConfirm } from "../components/Dialog.jsx";
import { EmptyState, MediaImage } from "../components/Badges.jsx";
import { PlatformBadge } from "../components/Logos.jsx";
import { useSession } from "../session.jsx";
import { TZ, dayLabel } from "../lib/format.js";

const timeFmt = new Intl.DateTimeFormat("en-IN", { timeZone: TZ, hour: "numeric", minute: "2-digit" });

function QueueRow({ q, onChanged }) {
  const toast = useToast();
  const confirm = useConfirm();
  const { refreshStatus } = useSession();
  const [busy, setBusy] = useState(false);
  const id = encodeURIComponent(q.execution_id || "");

  const postNow = async () => {
    if (!(await confirm({ title: "Post this now?", text: "It goes out immediately instead of at its planned time.", confirmLabel: "Post now" }))) return;
    setBusy(true);
    try {
      const r = await api(`/api/agent/queue/${id}/post-now`, { method: "POST" });
      toast(r.status === "COMPLETED" ? "Posted" : "Posted, with problems: see Posts");
      onChanged();
    } catch (err) { toast(err.message, "error"); setBusy(false); }
  };
  const back = async () => {
    setBusy(true);
    try {
      await api(`/api/agent/queue/${id}/unqueue`, { method: "POST" });
      toast("Moved back to your feed");
      refreshStatus();
      onChanged();
    } catch (err) { toast(err.message, "error"); setBusy(false); }
  };

  return (
    <div className="queue-row">
      <span className="queue-time">{timeFmt.format(new Date(q.when))}</span>
      {q.image_path ? <MediaImage className="queue-thumb" path={q.image_path} alt="" /> : <span className="queue-thumb" aria-hidden="true" />}
      <div className="queue-main">
        <strong>{q.title}</strong>
        <span className="mini-badges">
          {q.platforms.map((p) => <PlatformBadge key={p} platform={p} />)}
          <span className={`badge ${q.kind === "agent" ? "badge-info" : "badge-muted"}`}>{q.kind === "agent" ? "Scheduled post" : "Repeating"}</span>
        </span>
      </div>
      <div className="queue-actions">
        {q.kind === "agent" ? (
          <>
            <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={postNow}>Post now</button>
            <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={back}>Back to feed</button>
          </>
        ) : <a className="btn btn-ghost btn-sm" href="#schedules?tab=post">Schedule</a>}
      </div>
    </div>
  );
}

export default function BrandSchedules() {
  const [items, setItems] = useState(null); // null = loading
  const [error, setError] = useState("");

  const load = async () => {
    setItems(null);
    setError("");
    try { setItems(await api("/api/agent/queue?days=7")); } catch (err) { setError(err.message); setItems([]); }
  };
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const days = new Map();
  for (const item of items || []) {
    const label = dayLabel(item.when);
    if (!days.has(label)) days.set(label, []);
    days.get(label).push(item);
  }

  return (
    <>
      <div className="sched-panel-head">
        <p className="muted">Everything this brand has going out in the next 7 days: posts you scheduled from your feed.</p>
        <button className="btn btn-ghost btn-sm" id="queue-refresh" type="button" onClick={load}>Refresh</button>
      </div>
      <div id="queue-list">
        {items === null ? <p className="muted">Loading…</p>
          : error ? <EmptyState title="Could not load the queue" text={error} />
          : !items.length ? (
            <EmptyState title="Nothing queued" text="Posts you schedule from the feed, and your repeating schedules, show up here."
              action={<a className="btn btn-primary btn-sm" href="#feed">Open my feed</a>} />
          ) : [...days].map(([label, rows]) => (
            <section className="queue-day" key={label}>
              <h2>{label}</h2>
              {rows.map((q, i) => <QueueRow key={`${q.execution_id || q.schedule_id || ""}:${q.when}:${i}`} q={q} onChanged={load} />)}
            </section>
          ))}
      </div>
    </>
  );
}
