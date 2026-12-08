import { useEffect, useReducer, useRef, useState } from "react";
import { api, mediaUrl } from "../../api.js";
import { useToast } from "../../components/Toast.jsx";
import { MediaImage } from "../../components/Badges.jsx";
import { PLATFORMS, PlatformBadge } from "../../components/Logos.jsx";
import { useSession } from "../../session.jsx";
import { RECURRENCES, pillarOf, toIstInput, whenLabel } from "../../lib/format.js";

const TEXT_LIMITS = { linkedin: [3000, 3000], instagram: [2200, 2200], twitter: [280, 280], whatsapp: [4096, 1024] };
const SUGGESTIONS = ["Make it shorter", "More casual", "More professional", "Stronger call to action", "Add a question at the end", "Fewer emojis"];
const WHEN_MODES = [["once", "Post once"], ["repeat", "Repeat on a schedule"]];

const Spin = () => <span className="spinner" aria-hidden="true" />;

function DraftVideo({ path }) {
  const [src, setSrc] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    mediaUrl(path).then((url) => { if (!alive) return; if (url) setSrc(url); else setFailed(true); });
    return () => { alive = false; };
  }, [path]);
  if (failed) return <p className="muted">Video could not be loaded.</p>;
  return <video controls playsInline src={src || undefined} />;
}

/* One draft in the feed. `onReplace(fresh)` swaps in a regenerated record, `onLeave(id)` removes the card. */
export default function DraftCard({ record: r, onReplace, onLeave }) {
  const { brandOf, refreshStatus } = useSession();
  const toast = useToast();
  const brand = brandOf(r);
  const id = encodeURIComponent(r.execution_id);
  const payloads = r.pending_payloads || {};
  const platforms = Object.keys(PLATFORMS).filter((p) => payloads[p]?.text);

  const textsRef = useRef(Object.fromEntries(platforms.map((p) => [p, payloads[p].text])));
  const savedRef = useRef({ ...textsRef.current });
  const [, redraw] = useReducer((x) => x + 1, 0);
  const [active, setActive] = useState(platforms[0] || null);
  const [suggestion, setSuggestion] = useState("");
  const [working, setWorking] = useState(null); // "text" | "image" | "schedule" | "post" | "skip" | "gone"
  const [error, setError] = useState("");
  const [leaving, setLeaving] = useState(false);
  const plannedAhead = r.planned_for && new Date(r.planned_for) > new Date(Date.now() + 60000);
  const [mode, setMode] = useState("once");
  const [recurrence, setRecurrence] = useState("daily");
  const [start, setStart] = useState(plannedAhead ? toIstInput(new Date(r.planned_for)) : "");
  const [end, setEnd] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const leaveTimer = useRef(null);
  useEffect(() => () => clearTimeout(leaveTimer.current), []);

  const head = (
    <div className="draft-head">
      <div><span className="mention-inline">@{brand ? brand.name : "brand"}</span> <span className="feed-topic">{`· ${pillarOf(r)}`}</span></div>
      <span className="when">{r.planned_for ? <>Planned for <strong>{whenLabel(r.planned_for)}</strong></> : null}</span>
      <span className="mini-badges">{(r.platforms || []).map((p) => <PlatformBadge key={p} platform={p} />)}</span>
    </div>
  );

  if (r.status !== "AWAITING_APPROVAL") {
    return (
      <div className="card draft" data-id={r.execution_id}>
        {head}
        <div className="feed-making"><Spin /><span>{`Writing a post about “${pillarOf(r)}”…`}</span></div>
      </div>
    );
  }

  const texts = textsRef.current;
  const saved = savedRef.current;
  const busy = working !== null;
  const limitFor = (p) => TEXT_LIMITS[p][payloads[p]?.image_path || payloads[p]?.video_path ? 1 : 0];
  const value = active ? texts[active] : "";
  const max = active ? limitFor(active) : 0;

  const saveEdits = async () => {
    for (const p of platforms) {
      if (texts[p] === saved[p]) continue;
      await api(`/api/agent/feed/${id}/text`, { method: "PUT", json: { platform: p, text: texts[p] } });
      saved[p] = texts[p];
    }
    redraw();
  };

  const addSuggestion = (s) => setSuggestion((v) => (v ? `${v.replace(/[.\s]+$/, "")}. ${s}` : s));

  const regenerate = async (what) => {
    if (what === "text" && platforms.some((p) => texts[p] !== saved[p]) && !window.confirm("Regenerating replaces your edits to the text. Continue?")) return;
    setError("");
    setWorking(what);
    try {
      if (what === "image") await saveEdits(); // the new image keeps the text as it is now
      const fresh = await api(`/api/agent/feed/${id}/regenerate-${what}`, { method: "POST", json: { suggestion: suggestion.trim() || null } });
      toast(what === "text" ? "New text ready" : "New image ready");
      onReplace(fresh);
    } catch (err) {
      setError(err.message);
      setWorking(null);
    }
  };

  const leave = (message) => {
    toast(message);
    setLeaving(true);
    leaveTimer.current = setTimeout(() => onLeave(r.execution_id), 220);
    refreshStatus();
  };

  const often = RECURRENCES.find(([v]) => v === recurrence)[1].toLowerCase();
  const send = async (now) => {
    if (!now && !start) return setError("Pick a time to schedule it, or use Post now.");
    if (now && !window.confirm(mode === "once" ? `Post this for @${brand?.name || "this brand"} now?`
      : `Post this for @${brand?.name || "this brand"} now, then a fresh post ${often}?`)) return;
    setWorking(now ? "post" : "schedule");
    try {
      await saveEdits();
      let result;
      if (mode === "once" && now) {
        result = await api(`/api/agent/feed/${id}/post-now`, { method: "POST" });
      } else {
        // repeat + Post now: no start, so the server posts this draft now and repeats from now
        const json = mode === "once" ? { when: start } : { when: now ? null : start, end: end || null, repeat: recurrence };
        result = await api(`/api/agent/feed/${id}/schedule`, { method: "POST", json });
      }
      const repeats = mode === "repeat" ? `, then repeats ${often}` : "";
      if (now || result.status !== "AWAITING_APPROVAL") {
        leave((result.status === "COMPLETED" ? "Posted" : "Posted, with problems: see Posts") + repeats);
      } else {
        leave(`Scheduled for ${whenLabel(result.planned_for)}${repeats}`);
      }
    } catch (err) { setError(err.message); setWorking(null); }
  };

  const skip = async () => {
    if (!window.confirm("Skip this draft? Nothing will be posted.")) return;
    setWorking("skip");
    try {
      await api(`/api/agent/feed/${id}/skip`, { method: "POST" });
      leave("Skipped");
    } catch (err) { setError(err.message); setWorking(null); }
  };

  const skipped = Object.entries(payloads.rejected || {});
  const labels = mode === "once" ? ["Schedule", "Post now"] : ["Schedule posts", "Post now and repeat"];

  return (
    <div className={`card draft${busy ? " busy" : ""}${leaving ? " leaving" : ""}`} data-id={r.execution_id}>
      {head}
      <div className="draft-media-col">
        <div className="draft-media">
          {r.video_path ? <DraftVideo path={r.video_path} /> : null}
          {r.image_path ? <MediaImage path={r.image_path} alt="Post image" /> : null}
          {!r.video_path && !r.image_path ? <div className="no-media">Text-only post. “Regenerate image” adds a picture.</div> : null}
        </div>
      </div>
      <div className="draft-text">
        <p className="section-title">Text</p>
        {r.content_headline ? <h3>{r.content_headline}</h3> : null}
        <div className="preview-tabs" role="tablist">
          {platforms.map((p) => (
            <button key={p} type="button" role="tab" data-p={p} aria-selected={String(p === active)} onClick={() => setActive(p)}>{PLATFORMS[p].label}</button>
          ))}
        </div>
        <textarea aria-label="Post text" value={value}
          onChange={(e) => { texts[active] = e.target.value; redraw(); }}
          onBlur={() => { saveEdits().catch((err) => setError(err.message)); }} />
        <div className={`draft-count${active && value.length > max ? " over" : ""}`}>
          {active ? <><span>{saved[active] !== value ? "Unsaved changes" : "Saved"}</span><span>{`${value.length} / ${max}`}</span></> : null}
        </div>
        {skipped.length ? (
          <p className="hint">{`Won’t be posted: ${skipped.map(([p, why]) => `${PLATFORMS[p]?.label || p} (${why})`).join("; ")}`}</p>
        ) : null}
        <div className="suggest">
          <label className="field-label">Suggestions for the AI <em className="muted">(optional)</em></label>
          <div className="suggest-chips">
            {SUGGESTIONS.map((s) => <button key={s} type="button" onClick={() => addSuggestion(s)}>{s}</button>)}
          </div>
          <textarea placeholder="e.g. mention our free trial, use a blue background, sound more playful" maxLength={600}
            value={suggestion} onChange={(e) => setSuggestion(e.target.value)} />
          <div className="suggest-actions">
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => regenerate("text")}>
              {working === "text" ? <><Spin />Rewriting…</> : "↻ Regenerate text"}
            </button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => regenerate("image")}>
              {working === "image" ? <><Spin />Drawing…</> : "↻ Regenerate image"}
            </button>
          </div>
        </div>
      </div>
      <div className="draft-foot">
        <div className="form-error" role="alert" hidden={!error}>{error}</div>
        <div className="draft-when">
          <p className="section-title">When?</p>
          <div className="segmented" role="tablist" aria-label="Timing">
            {WHEN_MODES.map(([m, label]) => (
              <button key={m} type="button" role="tab" aria-selected={String(m === mode)} data-mode={m} onClick={() => setMode(m)}>{label}</button>
            ))}
          </div>
          <div className="pills" role="radiogroup" aria-label="How often" hidden={mode !== "repeat"}>
            {RECURRENCES.map(([v, label]) => (
              <label key={v} className="pill">
                <input type="radio" name={`recurrence-${id}`} value={v} checked={recurrence === v} onChange={() => setRecurrence(v)} />
                <span>{label}</span>
              </label>
            ))}
          </div>
          <div className="row-2">
            <label className="field">
              <span>{mode === "once" ? "When " : "Start "}<em>(India time)</em></span>
              <input type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} />
              <small>{mode === "once" ? "Pick a time and press Schedule, or press Post now to post it right away."
                : "The first post goes out at this time. Post now sends it right away and repeats from now."}</small>
            </label>
            <label className="field" hidden={mode !== "repeat"}>
              <span>End <em>(optional)</em></span>
              <input type="datetime-local" value={end} onChange={(e) => setEnd(e.target.value)} />
              <small>Leave empty to keep posting.</small>
            </label>
          </div>
          <p className="hint" hidden={mode !== "repeat"}>This post goes out first. Every run after it researches and writes a fresh post, never a repeat.</p>
        </div>
        <label className="review-row">
          <input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />I’ve reviewed this post and it’s ready to go
        </label>
        <div className="publish-row">
          <button type="button" className="btn btn-primary" disabled={!reviewed} onClick={() => send(false)}>
            {working === "schedule" ? <><Spin />Scheduling…</> : labels[0]}
          </button>
          <button type="button" className="btn btn-ghost" disabled={!reviewed} onClick={() => send(true)}>
            {working === "post" ? <><Spin />Posting…</> : labels[1]}
          </button>
          <span className="spacer" />
          <button type="button" className="btn btn-danger btn-sm" onClick={skip}>Skip</button>
        </div>
      </div>
    </div>
  );
}
