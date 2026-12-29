import { useEffect, useReducer, useRef, useState } from "react";
import { api } from "../../api.js";
import { useToast } from "../../components/Toast.jsx";
import { ChannelPreview } from "../../components/Preview.jsx";
import { VideoSection } from "../../components/Result.jsx";
import { videoRequest } from "../../lib/video.js";
import { PREVIEW_ORDER } from "../../lib/imageFormats.js";
import { PLATFORMS } from "../../components/Logos.jsx";
import { useSession } from "../../session.jsx";
import { RECURRENCES, pillarOf, toIstInput, whenLabel } from "../../lib/format.js";

const TEXT_LIMITS = {
  linkedin: [3000, 3000], instagram: [2200, 2200], twitter: [280, 280], whatsapp: [4096, 1024], facebook: [5000, 5000], slack: [4000, 4000],
};

// [emoji shown on the chip, text added to the suggestion box]
const SUGGESTIONS = [
  ["✂️", "Make it shorter"], ["😊", "More casual"], ["💼", "More professional"], ["📣", "Stronger call to action"],
  ["❓", "Add a question at the end"], ["🙂", "Fewer emojis"],
];
const WHEN_MODES = [["once", "Post once"], ["repeat", "Repeat on a schedule"]];

const Spin = () => <span className="spinner" aria-hidden="true" />;

/* Whether a draft can be shown under a "Make" choice: Post needs a picture, Video a video, Post + video both;
   every draft can go out as Text only. */
export function draftHas(r, media) {
  const kind = draftKind(r);
  if (media === "text") return true;
  if (media === "image") return kind === "image" || kind === "image_video";
  if (media === "video") return kind === "video" || kind === "image_video";
  return kind === "image_video";
}

/* What a draft makes, as in the Feed's "Make" choice: "image" (Post), "video", "image_video" (Post + video) or "text".
   Read from what was asked for, so drafts still being made are sorted too. */
export function draftKind(r) {
  const prefs = r.preferences || {};
  const payloads = Object.values(r.pending_payloads || {});
  const video = Boolean(r.video_path || payloads.some((p) => p?.video_path)) || (prefs.video_mode || "none") !== "none";
  const image = Boolean(r.image_path || payloads.some((p) => p?.image_path)) || (prefs.image_mode || "auto") !== "none";
  if (video) return image && prefs.media_mix !== "video_only" ? "image_video" : "video";
  return image ? "image" : "text";
}

/* One draft in the feed. `onReplace(fresh)` swaps in a regenerated record, `onLeave(id)` removes the card. */
/* `view` is the Feed's "Make" choice: the card shows, and Schedule / Post now send, only that part of the draft. */
export default function DraftCard({ record: r, channels = [], view = null, onReplace, onLeave }) {
  const { brandOf, refreshStatus } = useSession();
  const toast = useToast();
  const brand = brandOf(r);
  const id = encodeURIComponent(r.execution_id);
  const payloads = r.pending_payloads || {};
  const rejectedMap = payloads.rejected || {};
  const made = (p) => Boolean(payloads[p]?.text);
  const platforms = PREVIEW_ORDER.filter((p) => made(p)); // channels this draft was made for (their texts can be edited)
  // the preview follows the "Post to" choice above; with nothing chosen it shows the draft's own channels
  const shown = channels.length ? PREVIEW_ORDER.filter((p) => channels.includes(p)) : platforms;

  const textsRef = useRef(Object.fromEntries(platforms.filter((p) => payloads[p]?.text).map((p) => [p, payloads[p].text])));
  const savedRef = useRef({ ...textsRef.current });
  const [, redraw] = useReducer((x) => x + 1, 0);
  const [activeRaw, setActive] = useState(null);
  const active = shown.includes(activeRaw) ? activeRaw : shown[0] || null;
  const [suggestion, setSuggestion] = useState("");
  const [working, setWorking] = useState(null); // "text" | "image" | "video" | "schedule" | "post" | "skip" | "gone"
  const [error, setError] = useState("");
  const [leaving, setLeaving] = useState(false);
  // Every draft, as on Create: the post / video (or both, side by side) on top, then the text box, then the suggestions
  const kind = view || draftKind(r);
  const hasImage = kind === "image" || kind === "image_video";
  const showsVideo = kind === "video" || kind === "image_video";
  const videoRunning = r.video_status === "RUNNING";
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
  const main = platforms[0] || null; // one description for every channel: the first channel's text
  const value = main ? texts[main] ?? "" : "";
  const max = main ? limitFor(main) : 0;

  const saveEdits = async () => {
    for (const p of platforms) {
      if (!made(p) || texts[p] === saved[p]) continue;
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

  // a new video with the same settings; the video section below shows its progress and swaps it in when it is ready
  const remakeVideo = async () => {
    setError("");
    setWorking("video");
    try {
      await saveEdits();
      await api(`/api/posts/${id}/video`, { method: "POST", json: videoRequest(r) });
      toast("Making a new video: 3 to 6 minutes");
      onReplace({ ...r, video_status: "RUNNING" });
    } catch (err) {
      setError(err.message);
      setWorking(null);
    }
  };

  const leave = (message) => {
    toast(message);
    setLeaving(true);
    leaveTimer.current = setTimeout(() => onLeave(r.execution_id), 130);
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
        result = await api(`/api/agent/feed/${id}/post-now`, { method: "POST", json: { media: kind } });
      } else {
        // repeat + Post now: no start, so the server posts this draft now and repeats from now
        const json = mode === "once" ? { when: start, media: kind }
          : { when: now ? null : start, end: end || null, repeat: recurrence, media: kind };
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

  const countNode = (
    <div className={`draft-count${main && value.length > max ? " over" : ""}`}>
      {main ? <><span>{saved[main] !== value ? "Unsaved changes" : "Saved"}</span><span>{`${value.length} / ${max}`}</span></> : null}
    </div>
  );
  const textBox = (
    <textarea aria-label="Post text" value={value} disabled={!main}
      onChange={(e) => { texts[main] = e.target.value; redraw(); }}
      onBlur={() => { saveEdits().catch((err) => setError(err.message)); }} />
  );
  const chips = (
    <div className="suggest-chips">
      {SUGGESTIONS.map(([emoji, s]) => <button key={s} type="button" onClick={() => addSuggestion(s)}><span aria-hidden="true">{emoji}</span> {s}</button>)}
    </div>
  );
  const ideaBox = (
    <textarea placeholder="e.g. mention our free trial, use a blue background, sound more playful" maxLength={600}
      value={suggestion} onChange={(e) => setSuggestion(e.target.value)} />
  );

  return (
    <div className={`card draft draft-pair draft-kind-${kind}${busy ? " busy" : ""}${leaving ? " leaving" : ""}`} data-id={r.execution_id}>
      {head}
      <div className="draft-media-col">
        <ChannelPreview record={r} platforms={shown} fallback={platforms[0]} texts={texts} rejected={rejectedMap} active={active} onActive={setActive} show={kind} />
      </div>
      {/* the text box (full row), then the suggestions with the buttons */}
      <div className="draft-pair-boxes">
        <div className="draft-text">
          <div className="draft-text-head">
            <p className="section-title">Edit your content here</p>
            {countNode}
          </div>
          {r.content_headline ? <h3 className="draft-pair-title" title={r.content_headline}>{r.content_headline}</h3> : null}
          {textBox}
        </div>
        <div className="suggest">
          <div className="draft-text-head"><p className="section-title">Suggestions for the AI <em className="muted">(optional)</em></p></div>
          {chips}
          {ideaBox}
          <div className="pv-actions draft-pair-actions" role="group" aria-label="Change this post">
            {hasImage ? (
              <button type="button" className="btn btn-sm pv-act pv-act-image" disabled={busy} onClick={() => regenerate("image")}>
                {working === "image" ? <><Spin />Designing…</> : "Regenerate image"}
              </button>
            ) : null}
            <button type="button" className="btn btn-sm pv-act pv-act-text" disabled={busy} onClick={() => regenerate("text")}>
              {working === "text" ? <><Spin />Writing…</> : "Regenerate content"}
            </button>
            {showsVideo ? (
              <button type="button" className="btn btn-sm pv-act pv-act-video" disabled={busy || videoRunning} onClick={remakeVideo}>
                {working === "video" ? <><Spin />Starting…</> : videoRunning ? <><Spin />Making video…</> : "Regenerate video"}
              </button>
            ) : null}
          </div>
        </div>
      </div>
      <div className="draft-foot">
        {kind === "video" || kind === "image_video" ? <VideoSection record={r} player={false} onRecord={onReplace} /> : null}
        {skipped.length ? (
          <p className="hint">{`Won’t be posted: ${skipped.map(([p, why]) => `${PLATFORMS[p]?.label || p} (${why})`).join("; ")}`}</p>
        ) : null}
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
