import { useEffect, useReducer, useRef, useState } from "react";
import { api } from "../../api.js";
import { useToast } from "../../components/Toast.jsx";
import { ChannelPreview } from "../../components/Preview.jsx";
import { PREVIEW_ORDER } from "../../lib/imageFormats.js";
import { PLATFORMS } from "../../components/Logos.jsx";
import { useSession } from "../../session.jsx";
import { RECURRENCES, pillarOf, toIstInput, whenLabel } from "../../lib/format.js";

const TEXT_LIMITS = { linkedin: [3000, 3000], instagram: [2200, 2200], twitter: [280, 280], whatsapp: [4096, 1024] };
const SUGGESTIONS = ["Make it shorter", "More casual", "More professional", "Stronger call to action", "Add a question at the end", "Fewer emojis"];
const WHEN_MODES = [["once", "Post once"], ["repeat", "Repeat on a schedule"]];

const Spin = () => <span className="spinner" aria-hidden="true" />;

/* One draft in the feed. `onReplace(fresh)` swaps in a regenerated record, `onLeave(id)` removes the card. */
export default function DraftCard({ record: r, channels = [], onReplace, onLeave }) {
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
  const [working, setWorking] = useState(null); // "text" | "image" | "schedule" | "post" | "skip" | "gone"
  const [error, setError] = useState("");
  const [leaving, setLeaving] = useState(false);
  const plannedAhead = r.planned_for && new Date(r.planned_for) > new Date(Date.now() + 60000);
  // The right column mirrors the preview card on the left: the text box gets the exact size of the post text, the
  // suggestion box the exact size of the picture/video, with the card's inner spacing. Measured, because every post's
  // text length and picture shape differ.
  const cardRef = useRef(null);
  useEffect(() => {
    const el = cardRef.current;
    if (!el || typeof ResizeObserver === "undefined") return undefined;
    const VARS = ["--left-shift", "--right-pad", "--ta-h", "--sg-h"];
    const GAP = 12; // space between the text box and the suggestion box
    const measure = () => {
      const card = el.querySelector(".draft-media-col .pv-card");
      const media = card?.querySelector(".pv-media");
      const right = el.querySelector(".draft-text");
      const box = right?.querySelector(":scope > textarea");
      if (!card || !media || !right || !box || window.matchMedia("(max-width: 860px)").matches) {
        VARS.forEach((v) => el.style.removeProperty(v));
        el.classList.remove("mirrored");
        return;
      }
      const c = card.getBoundingClientRect(), m = media.getBoundingClientRect();
      const r = right.getBoundingClientRect(), b = box.getBoundingClientRect();
      const px = (n) => `${Math.max(0, n).toFixed(2)}px`;
      const num = (v) => parseFloat(el.style.getPropertyValue(v)) || 0;
      // The label and headline sit above the text box; the text box starts level with the left
      // card's top edge. Whichever side is shorter above its box gets pushed down to match.
      // Whole pixels and a 1px dead band, so the push can't feed back into itself.
      const shift = num("--left-shift"), pad = num("--right-pad");
      const need = b.top - r.top - pad;        // space the label + headline take on the right
      const have = c.top - shift - r.top;      // space above the left card without any push
      let newShift = Math.max(0, Math.ceil(need - have));
      let newPad = Math.max(0, Math.ceil(have - need));
      if (Math.abs(newShift - shift) < 1) newShift = shift;
      if (Math.abs(newPad - pad) < 1) newPad = pad;
      el.style.setProperty("--left-shift", px(newShift));
      el.style.setProperty("--right-pad", px(newPad));
      // Text box: card top down to the video; suggestions: video top down to the card's bottom edge.
      el.style.setProperty("--ta-h", px(m.top - c.top - GAP));
      el.style.setProperty("--sg-h", px(c.bottom - m.top));
      el.classList.add("mirrored");
    };
    const sizes = new ResizeObserver(measure);
    sizes.observe(el);
    const col = el.querySelector(".draft-media-col");
    const swaps = new MutationObserver(() => { const m = col?.querySelector(".pv-media"); if (m) sizes.observe(m); measure(); });
    if (col) swaps.observe(col, { childList: true, subtree: true });
    measure();
    return () => { sizes.disconnect(); swaps.disconnect(); };
  }, []);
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
    <div ref={cardRef} className={`card draft${busy ? " busy" : ""}${leaving ? " leaving" : ""}`} data-id={r.execution_id}>
      {head}
      <div className="draft-media-col">
        <ChannelPreview record={r} platforms={shown} fallback={platforms[0]} texts={texts} rejected={rejectedMap} active={active} onActive={setActive} />
      </div>
      <div className="draft-text">
        {/* row 1, level with the channel logos: the title and the save state / character count */}
        <div className="draft-text-head">
          <p className="section-title">Edit your content here</p>
          <div className={`draft-count${main && value.length > max ? " over" : ""}`}>
            {main ? <><span>{saved[main] !== value ? "Unsaved changes" : "Saved"}</span><span>{`${value.length} / ${max}`}</span></> : null}
          </div>
        </div>
        {/* level with the card's channel name, then the text box (same size as the post text on the left) */}
        <div className="draft-text-top">{r.content_headline ? <h3 title={r.content_headline}>{r.content_headline}</h3> : null}</div>
        <textarea aria-label="Post text" value={value} disabled={!main}
                    onChange={(e) => { texts[main] = e.target.value; redraw(); }}
          onBlur={() => { saveEdits().catch((err) => setError(err.message)); }} />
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
