import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { RUNNING, FREQUENCY, cleanMessage, fmtDate, sleep, typeLabel } from "../lib/format.js";
import { useToast } from "./Toast.jsx";
import { useConfirm } from "./Dialog.jsx";
import { DestBadge, MediaImage } from "./Badges.jsx";
import { PLATFORMS, PlatformBadge } from "./Logos.jsx";
import { PlatformPreview } from "./Preview.jsx";

// Facebook Page posts use the photo-style caption; Slack messages use the chat-style text
const CAPTION_FIELDS = {
  linkedin: "caption", whatsapp: "whatsapp_message", instagram: "instagram_caption", twitter: "twitter_text",
  facebook: "instagram_caption", slack: "whatsapp_message",
};

export const VIDEO_STYLES = [
  ["social", "Social clip: Claude picks the format"],
  ["capability_drop", "Capability drop (~24 s, “X can now…”)"],
  ["use_case", "Use-case story (~25 s)"],
  ["micro_loop", "Micro-loop (8 s, loops, no voice)"],
  ["launch", "Launch film (headline scenes)"],
];
export const VIDEO_VOICES = [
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

/* ------------------------------------------------------------ schedule summary */
function frequencyLabel(s) {
  const base = FREQUENCY[s.frequency] || s.frequency;
  const times = (s.slots || []).map((x) => x.time).join(", ");
  if (s.frequency === "daily") return `Daily at ${times}`;
  if (s.frequency === "weekly" || s.frequency === "custom") return `${(s.weekdays || []).map((d) => d[0].toUpperCase() + d.slice(1)).join(", ")} at ${times}`;
  return base;
}

export function ScheduleSummary({ schedule: s }) {
  const next = s.next_execution || s.upcoming_runs?.[0];
  return (
    <dl className="kv">
      <dt>Topic</dt><dd>{s.original_topic}</dd>
      <dt>Repeats</dt><dd>{frequencyLabel(s)}</dd>
      <dt>Next post</dt><dd>{next ? fmtDate(next) : "—"}</dd>
      <dt>Ends</dt><dd>{s.end_at || s.end_date ? fmtDate(s.end_at || `${s.end_date}T23:59:00+05:30`) : "No end date"}</dd>
      <dt>Platforms</dt><dd>{(s.platforms || []).map((p) => PLATFORMS[p]?.label || p).join(", ")}</dd>
    </dl>
  );
}

/* ------------------------------------------------------------------ parts */
export function SummaryBanner({ record }) {
  const results = record.destination_results || [];
  const published = results.filter((r) => r.status === "PUBLISHED").length;
  const counts = `${published} of ${results.length} destination${results.length === 1 ? "" : "s"}`;
  if (record.status === "COMPLETED") return <div className="banner banner-ok"><div><strong>Published</strong><span>{`Live on ${counts}.`}</span></div></div>;
  if (record.status === "PARTIALLY_COMPLETED") return <div className="banner banner-warn"><div><strong>Partly published</strong><span>{`Published to ${counts}. See the details below.`}</span></div></div>;
  if (RUNNING.has(record.status)) return <div className="banner banner-info"><div><strong>Still working</strong><span>Refresh in a moment.</span></div></div>;
  const reason = cleanMessage((record.errors || []).find((e) => !e.startsWith("No destination")) || record.errors?.[0]) || "The post could not be published.";
  return <div className="banner banner-bad"><div><strong>Not published</strong><span>{reason}</span></div></div>;
}

export function DestinationList({ record }) {
  const results = record.destination_results || [];
  if (!results.length) return null;
  return (
    <div>
      <p className="section-title">Destinations</p>
      {results.map((r, i) => (
        <div className="dest" key={i}>
          <PlatformBadge platform={r.platform} />
          <div className="dest-main">
            <strong>{r.target_name || PLATFORMS[r.platform]?.label || r.platform}</strong>
            {r.external_post_id ? <small>{`Post id: ${r.external_post_id}`}</small> : null}
            {r.error ? <small>{cleanMessage(r.error)}</small> : null}
          </div>
          <DestBadge status={r.status} />
        </div>
      ))}
    </div>
  );
}

export function CaptionPreview({ record }) {
  const toast = useToast();
  const platforms = (record.platforms || []).filter((p) => record[CAPTION_FIELDS[p]]);
  const [active, setActive] = useState(platforms[0] || null);
  if (!platforms.length && !record.generated_content) return null;
  const current = platforms.includes(active) ? active : platforms[0] || null;
  const tags = (record.hashtags || []).join(" ");
  const base = current ? record[CAPTION_FIELDS[current]] : record.generated_content;
  const text = tags && current !== "twitter" && current !== "slack" ? `${base}\n\n${tags}` : base;
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Copy is not available here", "error"); }
  };
  return (
    <div>
      <p className="section-title">Preview</p>
      <div className="preview-tabs" role="tablist">
        {platforms.map((p) => (
          <button key={p} type="button" role="tab" data-p={p} aria-selected={String(p === current)} onClick={() => setActive(p)}>{PLATFORMS[p].label}</button>
        ))}
        {!platforms.length ? <button type="button" role="tab" data-p="" aria-selected="true">Post</button> : null}
      </div>
      <div className="preview-text">{text}</div>
      <div className="preview-tools">
        <button type="button" className="btn btn-ghost btn-sm" onClick={copy}>Copy text</button>
      </div>
    </div>
  );
}

export function DetailsList({ record }) {
  const rows = [
    ["Topic", record.original_topic],
    ["Angle", record.content_angle],
    ["Website", record.website_url],
    ["Created", fmtDate(record.created_at)],
    ["Type", typeLabel(record.execution_type)],
    ["Execution id", record.execution_id],
  ].filter(([, v]) => v);
  return (
    <div>
      <p className="section-title">Details</p>
      <dl className="kv">
        {rows.flatMap(([k, v]) => [<dt key={`t${k}`}>{k}</dt>, <dd key={`d${k}`}>{v}</dd>])}
      </dl>
    </div>
  );
}

export function WarningsList({ record }) {
  const warnings = [...new Set(record.warnings || [])];
  if (!warnings.length) return null;
  return (
    <details>
      <summary className="muted">{`${warnings.length} note${warnings.length === 1 ? "" : "s"}`}</summary>
      <ul className="note-list">{warnings.map((w) => <li key={w}>{w}</li>)}</ul>
    </details>
  );
}

export function ImageBlock({ record }) {
  if (!record.image_path) return null;
  return (
    <div>
      <p className="section-title">Image</p>
      <MediaImage path={record.image_path} alt="Post image" className="post-image" />
      {record.image_concept ? <p className="hint">{`Idea: ${record.image_concept}`}</p> : null}
    </div>
  );
}

/* --------------------------------------------------------------------- video */
const videoCache = new Map();

// Videos are fetched with the API key, then played from a blob: URL.
function useVideoUrl(videoPath) {
  const [state, setState] = useState({ url: "", status: "loading" });
  useEffect(() => {
    let alive = true;
    const file = String(videoPath || "").replace(/\\/g, "/").split("/").pop();
    if (!file) { setState({ url: "", status: "none" }); return undefined; }
    setState({ url: "", status: "loading" });
    (async () => {
      try {
        if (!videoCache.has(videoPath)) {
          const res = await api(`/api/media/generated_videos/${encodeURIComponent(file)}`, { raw: true });
          videoCache.set(videoPath, URL.createObjectURL(await res.blob()));
        }
        if (alive) setState({ url: videoCache.get(videoPath), status: "ready" });
      } catch {
        if (alive) setState({ url: "", status: "failed" });
      }
    })();
    return () => { alive = false; };
  }, [videoPath]);
  return state;
}

/** The video note, short: "Voice: Andrew (Microsoft)." and the first sentence of the summary, without format codes. */
function shortVideoSummary(text) {
  let t = String(text)
    .replace(/Voice: Microsoft [a-z]{2}-[A-Z]{2}-(\w+?)(?:Multilingual)?Neural \(Gemini was unavailable\)\./, "Voice: $1 (Microsoft).")
    .replace(/\bF\d\s[^:]*:\s*/, "");  // "F1 capability drop (compressed): "
  const [voice, rest] = t.startsWith("Voice:") ? [t.slice(0, t.indexOf(".") + 1), t.slice(t.indexOf(".") + 1).trim()] : ["", t];
  let first = (rest.match(/^.*?[.!?](?=\s|$)/) || [rest])[0];
  const cut = first.slice(40).search(/,\s| while | as | with /);  // keep the main clause only
  if (cut >= 0) first = `${first.slice(0, 40 + cut).trim()}.`;
  const short = first.length > 130 ? `${first.slice(0, 127).replace(/\s+\S*$/, "")}…` : first;
  return [voice, short.charAt(0).toUpperCase() + short.slice(1)].filter(Boolean).join(" ");
}

function VideoInfo({ record, withPlayer }) {
  const claims = record.video_claims_needing_check || [];
  const file = String(record.video_path).replace(/\\/g, "/").split("/").pop();
  const { url, status } = useVideoUrl(record.video_path);
  return (
    <div>
      <p className="section-title">Video</p>
      {withPlayer && status !== "none" ? (status === "failed"
        ? <p className="muted">Video could not be loaded.</p>
        : <video className="post-video" controls playsInline preload="metadata" src={url || undefined} />) : null}
      {record.video_summary ? <p className="hint">{shortVideoSummary(record.video_summary)}</p> : null}
      <div className="preview-tools">
        {status === "ready" ? <a className="btn btn-ghost btn-sm" download={file} href={url}>Download video</a> : null}
      </div>
      {claims.length ? (
        <div className="banner banner-warn video-check">
          <div>
            <strong>Check these claims</strong>
            <ul className="note-list">{claims.map((c, i) => <li key={i}>{c}</li>)}</ul>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export const readDuration = (value) => {
  const n = Math.round(Number(value));
  return Number.isFinite(n) && n > 0 ? Math.min(60, Math.max(5, n)) : 5;
};

export function DurationInput({ value, onChange }) {
  return (
    <label className="duration-field">
      <input type="number" min="5" max="60" step="1" inputMode="numeric" aria-label="Video duration in seconds"
        value={value} onChange={(e) => onChange(e.target.value)} />
      <span>seconds</span>
    </label>
  );
}

function VideoOffer({ record, onStarted }) {
  const toast = useToast();
  const [style, setStyle] = useState(VIDEO_STYLES[0][0]);
  const [voice, setVoice] = useState(VIDEO_VOICES[0][0]);
  const [seconds, setSeconds] = useState(5);
  const [sfx, setSfx] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const published = record.status !== "AWAITING_APPROVAL";

  const start = async () => {
    setBusy(true);
    try {
      const started = await api(`/api/posts/${encodeURIComponent(record.execution_id)}/video`, {
        method: "POST", json: { aspect: "16x9", max_seconds: readDuration(seconds), voice, style, sfx },
      });
      toast("Video started");
      onStarted({ ...record, ...started, video_status: "RUNNING" });
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <div className="video-offer">
      <div className="video-offer-head">
        <span className="video-offer-icon" aria-hidden="true">▶</span>
        <div><strong>Video clip (optional)</strong><small>Turn this post into a short social clip.</small></div>
      </div>
      <p className="hint">{published
        ? "Make a motion-graphics video of this post with Claude Code. The post is no longer waiting for review, so the video is saved here, not posted."
        : "Make a motion-graphics video of this post with Claude Code. It is added to the post before you approve."}</p>
      <div className="video-actions">
        <select aria-label="Video style" value={style} onChange={(e) => setStyle(e.target.value)}>
          {VIDEO_STYLES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </select>
        <select aria-label="Video shape" hidden defaultValue="16x9">
          <option value="16x9">Landscape 16:9</option>
          <option value="1x1">Square 1:1</option>
          <option value="9x16">Vertical 9:16</option>
        </select>
        <DurationInput value={seconds} onChange={setSeconds} />
        <select aria-label="Voice-over" value={voice} onChange={(e) => setVoice(e.target.value)}>
          {VIDEO_VOICES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </select>
        <label className="check"><input type="checkbox" aria-label="Sound effects" checked={sfx} onChange={(e) => setSfx(e.target.checked)} /> Sound effects</label>
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={start}>
          {busy ? <><span className="spinner" aria-hidden="true" />Starting…</> : "Generate video"}
        </button>
      </div>
      {error ? <div className="form-error" role="alert">{error}</div> : null}
    </div>
  );
}

/* "Generate video": the only part of the app that uses Claude Code (text and images use OpenAI).
   player=false when the platform preview above already plays the video.
   onRecord(fresh) lets the parent re-render with the finished video; otherwise the section updates itself. */
/* The video options only appear for posts where the user chose a video on the Create page (or a video already exists). */
const wantsVideo = (rec) => Boolean(rec.video_path || rec.video_status) || (rec.preferences?.video_mode || "none") !== "none";

export function VideoSection({ record, player = true, onRecord = null }) {
  const toast = useToast();
  const [view, setView] = useState(record);
  const [failure, setFailure] = useState(null);
  const onRecordRef = useRef(onRecord);
  onRecordRef.current = onRecord;
  useEffect(() => { setView(record); setFailure(null); }, [record]);

  const id = view.execution_id;
  const running = view.video_status === "RUNNING";
  useEffect(() => {
    if (!running) return undefined;
    let alive = true;
    (async () => {
      while (alive) {
        await sleep(5000);
        if (!alive) return;
        let fresh;
        try { fresh = await api(`/api/posts/${encodeURIComponent(id)}`); } catch { continue; }
        if (!alive) return;
        if (fresh.video_status !== "RUNNING") {
          if (fresh.video_status === "GENERATED") {
            if (onRecordRef.current) onRecordRef.current(fresh); else setView(fresh);
            toast("Video ready");
          } else {
            const reason = (fresh.warnings || []).filter((w) => /video/i.test(w)).pop();
            setView(fresh);
            setFailure(reason || "See the post's notes for details.");
          }
          return;
        }
      }
    })();
    return () => { alive = false; };
  }, [running, id]); // eslint-disable-line react-hooks/exhaustive-deps

  let body = null;
  if (running) {
    body = (
      <div>
        <p className="section-title">Video</p>
        <div className="banner banner-info">
          <span className="spinner" aria-hidden="true" />
          <div>
            <strong>Claude Code is making the video</strong>
            <span>Usually 3 to 6 minutes. You can leave this page; it keeps going in the background.</span>
          </div>
        </div>
      </div>
    );
  } else if (view.video_path) {
    body = (
      <>
        <VideoInfo record={view} withPlayer={player} />
        {view.status === "AWAITING_APPROVAL"
          ? <p className="hint">The video goes out with the post when you approve it: as a video post on LinkedIn and X, a Reel on Instagram and a video message on WhatsApp.</p>
          : null}
      </>
    );
  } else if (wantsVideo(view) && view.generated_content && !RUNNING.has(view.status) && view.status !== "CANCELLED") {
    body = (
      <>
        {failure !== null ? (
          <div className="banner banner-warn"><div><strong>The video could not be made</strong><span>{failure}</span></div></div>
        ) : null}
        <VideoOffer record={view} onStarted={(next) => { setFailure(null); setView(next); }} />
      </>
    );
  }
  return <div className="video-section">{body}</div>;
}

/* ------------------------------------------------------------------ result */
export function ResultPanel({ record, schedule = null, expectSchedule = false, quiet = false }) {
  const toast = useToast();
  const [rec, setRec] = useState(record);
  const first = useRef(true);
  useEffect(() => {
    setRec(record);
    if (first.current && !quiet) toast(record.status === "COMPLETED" ? "Post published" : record.status === "FAILED" ? "Post not published" : "Done");
    first.current = false;
  }, [record]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="card" data-view="">
      <SummaryBanner record={rec} />
      {schedule ? (
        <div className="banner banner-info"><div><strong>Repeating</strong><ScheduleSummary schedule={schedule} /></div></div>
      ) : expectSchedule && ["COMPLETED", "PARTIALLY_COMPLETED"].includes(rec.status) ? (
        <div className="banner banner-info"><div><strong>Schedule</strong><span>Being set up. Check the Schedules page in a moment.</span></div></div>
      ) : null}
      <ImageBlock record={rec} />
      <VideoSection record={rec} onRecord={setRec} />
      <DestinationList record={rec} />
      <CaptionPreview record={rec} />
      <DetailsList record={rec} />
      <WarningsList record={rec} />
    </div>
  );
}

/* ------------------------------------------------------------ review/approve */
export function Approval({ record, onDone, stacked = false, column = false }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [rec, setRec] = useState(record);
  const [stage, setStage] = useState({ name: "review" });
  const [busy, setBusy] = useState(""); // "", "approve", "discard"
  const [error, setError] = useState("");
  useEffect(() => { setRec(record); }, [record]);

  if (stage.name === "published") return <ResultPanel record={stage.full} schedule={stage.schedule} />;
  if (stage.name === "discarded") {
    return (
      <div className="card">
        <div className="banner banner-info"><div><strong>Post discarded</strong><span>Nothing was published.</span></div></div>
      </div>
    );
  }

  const payloads = rec.pending_payloads || {};
  const skipped = Object.entries(payloads.rejected || {});
  const id = encodeURIComponent(rec.execution_id);

  const approve = async () => {
    setBusy("approve");
    try {
      const result = await api(`/api/posts/${id}/approve`, { method: "POST" });
      const full = await api(`/api/posts/${id}`);
      setStage({ name: "published", full, schedule: result.schedule });
      onDone?.();
    } catch (err) {
      setError(err.message);
      setBusy("");
    }
  };
  const discard = async () => {
    if (!(await confirm({ title: "Discard this post?", text: "Nothing will be published.", confirmLabel: "Discard post" }))) return;
    setBusy("discard");
    try {
      await api(`/api/posts/${id}/discard`, { method: "POST" });
      setStage({ name: "discarded" });
      toast("Post discarded");
      onDone?.();
    } catch (err) {
      setError(err.message);
      setBusy("");
    }
  };

  return (
    <div className="card" data-view="">
      <div className="banner banner-warn banner-review" role="status">
        <div><strong>Ready to review</strong> <span>· not posted yet</span></div>
      </div>
      {rec.pending_schedule ? <p className="hint">Approving also starts the repeating schedule.</p> : null}
      <PlatformPreview record={rec} editable onRecord={setRec} stacked={stacked} column={column} />
      <VideoSection record={rec} player={false} onRecord={setRec} />
      {skipped.length ? (
        <div className="skip-block">
          <p className="section-title">Won’t be posted</p>
          <ul className="skip-list">
            {skipped.map(([p, reason]) => (
              <li key={p}>
                <span className="skip-who"><PlatformBadge platform={p} /><strong>{PLATFORMS[p]?.label || p}</strong></span>
                <span className="skip-reason">{reason}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {error ? <div className="form-error" role="alert">{error}</div> : null}
      <div className="approve-actions">
        <button type="button" className="btn btn-danger" disabled={!!busy} onClick={discard}>Discard</button>
        <button type="button" className="btn btn-primary" disabled={!!busy} onClick={approve}>
          {busy === "approve" ? <><span className="spinner" aria-hidden="true" />Publishing…</> : "Approve & post"}
        </button>
      </div>
    </div>
  );
}
