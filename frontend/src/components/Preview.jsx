/* Platform previews: every chosen channel as a slide in its own picture format, the review actions
 * (Edit image, Regenerate image, Edit content, Regenerate content), version history and the ideas box. */
import { useEffect, useRef, useState } from "react";
import { api, mediaUrl } from "../api.js";
import { fmtDate } from "../lib/format.js";
import {
  PREVIEW_ORDER, VIDEO_ASPECT_FOR, formatOf, modelKey, modelLabel, modelPick, useImageFormats,
} from "../lib/imageFormats.js";
import { MediaImage } from "./Badges.jsx";
import { hasImage, hasVideo, videoRequest } from "../lib/video.js";
import { useConfirm } from "./Dialog.jsx";
import { PLATFORMS, PlatformBadge } from "./Logos.jsx";
import { channelNoun } from "./ChannelPicker.jsx";

/** "Goes to 2 Slack channels." for the channels/Pages a payload is sent to, else null. */
function channelNote(platform, payload) {
  if (!["facebook", "slack"].includes(platform)) return null;
  const n = (payload?.channel_ids || []).length;
  return n ? `Goes to ${n} ${PLATFORMS[platform].label} ${channelNoun(platform, n)}.` : null;
}
import { useToast } from "./Toast.jsx";

// [emoji shown on the chip, text added to the ideas box]
const IDEAS = [
  ["✂️", "Shorter and punchier"], ["🎉", "More playful"], ["⏰", "Add urgency"], ["💡", "Focus on the benefits"],
  ["✍️", "A different opening line"], ["💼", "More professional"],
];

const frameRatio = (text) => { const [a, b] = String(text).split("/").map(Number); return a / b; };
const channelName = (platform) => PLATFORMS[platform].label.replace(" (Twitter)", "");

/** One platform's post as it will look: the picture/video in that platform's format, and the text. */
function PreviewSlide({ platform, frame, media, placeholder, text, textNode, note, textFirst = false, pair = null, stacked = false, column = false, cover = false }) {
  const style = { aspectRatio: frame, "--pv-ratio": String(frameRatio(frame)) };  // the frame never grows taller than the panel allows
  const head = <div className="pv-head" key="head"><PlatformBadge platform={platform} /><strong>{channelName(platform)}</strong></div>;
  const body = textNode || <div className="pv-text" key="body">{text || ""}</div>;
  // Post + Video: the post's picture and the video side by side.
  // Plain: two frames of the same size (the video's shape).
  // Stacked (Create, Posts): the post in its own shape (as in a post-only preview) and the video in its shape,
  // both the same height: each column's width is in proportion to its frame's width/height.
  // Column (Create): the same sizes, but the post above the video.
  stacked = stacked || column;
  const postFrame = stacked && pair?.postFrame ? pair.postFrame : pair?.frame;
  const postRatio = pair ? frameRatio(postFrame) : 1, videoRatio = pair ? frameRatio(pair.frame) : 1;
  const itemStyle = (ratio) => !stacked ? undefined
    : column ? { width: `min(100%, calc(${ratio} * var(--pair-h)))` } : { flex: `${ratio} 1 0` };
  const mediaBox = pair ? (
    <div className={`pv-pair${stacked ? " pv-pair-stacked" : ""}${column ? " pv-pair-column" : ""}`} key="media"
      style={{ "--pv-ratio": String(videoRatio), "--pv-post": String(postRatio), "--pv-video": String(videoRatio) }}>
      <figure className="pv-pair-item" style={itemStyle(postRatio)}><figcaption>Post</figcaption>
        <div className="pv-pair-frame" style={{ aspectRatio: postFrame }}>{pair.post}</div></figure>
      <figure className="pv-pair-item" style={itemStyle(videoRatio)}><figcaption>Video</figcaption>
        <div className="pv-pair-frame pv-pair-video" style={{ aspectRatio: pair.frame }}>{pair.video}</div></figure>
    </div>
  ) : <div className="pv-media" style={style} key="media">{media || <span className="pv-placeholder">{placeholder || "No image"}</span>}</div>;
  const extra = note ? <p className="pv-note" key="note">{note}</p> : null;
  // Post + Video on Create reads top to bottom: post, video, then the text box.
  // Otherwise each network puts the picture and the words in its own order.
  const stack = Boolean(pair && stacked);
  const mediaFirst = stack || (!textFirst && (platform === "instagram" || platform === "whatsapp"));
  const parts = mediaFirst ? [head, mediaBox, body, extra] : [head, body, mediaBox, extra];
  return <div className={`pv-card pv-${platform}${stack ? " pv-card-pair" : ""}${cover ? " pv-cover" : ""}`}>{parts}</div>;
}

/** Tabs + previous/next + dots around one visible slide. */
let lastShellActive = null;  // the channel the previous preview showed: a change plays the "handle" intro

function PreviewShell({ platforms, active, onSelect, children }) {
  const [from, setFrom] = useState("");  // which way the slide comes in: "next" (from the right) or "prev" (from the left)
  const stage = useRef(null);
  const start = useRef(null);
  const index = platforms.indexOf(active);
  const many = platforms.length > 1;
  const choose = (target, dir) => { setFrom(dir || (platforms.indexOf(target) >= index ? "next" : "prev")); onSelect(target); };
  // no looping: the first and last channel are the ends, and you come back with the other arrow
  const canGo = (step) => index + step >= 0 && index + step < platforms.length;
  const go = (step) => { if (canGo(step)) choose(platforms[index + step], step > 0 ? "next" : "prev"); };

  useEffect(() => {
    const intro = lastShellActive !== null && lastShellActive !== active;
    lastShellActive = active;
    if (!intro) return;
    const head = stage.current?.querySelector(".pv-head");
    if (head) { head.classList.add("pv-head-intro"); head.addEventListener("animationend", () => head.classList.remove("pv-head-intro"), { once: true }); }
  }, [active]);

  const onKeyDown = (event) => {
    if (event.key === "ArrowRight") { event.preventDefault(); go(1); }
    if (event.key === "ArrowLeft") { event.preventDefault(); go(-1); }
  };
  // swipe or drag left / right on the preview to move between channels
  const skip = (t) => t.closest("textarea, input, select, video, a, [contenteditable]");
  const swipe = many ? {
    onPointerDown: (e) => { if (!skip(e.target)) start.current = { x: e.clientX, y: e.clientY }; },
    onPointerUp: (e) => {
      const s = start.current;
      if (!s) return;
      const dx = e.clientX - s.x, dy = e.clientY - s.y;
      start.current = null;
      if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5) go(dx < 0 ? 1 : -1);
    },
    onPointerCancel: () => { start.current = null; },
  } : {};

  return (
    <div className="pv-shell">
      {many ? (
        <div className="pv-tabs" role="tablist" aria-label="Channels" onKeyDown={onKeyDown}>
          {platforms.map((p) => (
            <button key={p} type="button" role="tab" className="pv-tab" aria-selected={String(p === active)}
              title={PLATFORMS[p].label} aria-label={PLATFORMS[p].label} onClick={() => choose(p)}>
              <PlatformBadge platform={p} />
            </button>
          ))}
        </div>
      ) : null}
      <div className={`pv-stage${many ? "" : " pv-single"}`} ref={stage} {...swipe}>
        {many ? <button type="button" className="pv-nav" aria-label="Previous channel" disabled={!canGo(-1)} onClick={() => go(-1)}>‹</button> : null}
        <div key={active} className={`pv-slide${from ? ` pv-in-${from}` : ""}`} role="tabpanel">{children(active)}</div>
        {many ? <button type="button" className="pv-nav" aria-label="Next channel" disabled={!canGo(1)} onClick={() => go(1)}>›</button> : null}
      </div>
      {many ? (
        <div className="pv-dots" aria-hidden="true">
          {platforms.map((p) => <span key={p} className={p === active ? "on" : ""} />)}
          <small>{`${index + 1} of ${platforms.length}`}</small>
        </div>
      ) : null}
    </div>
  );
}

/* ---------------------------------------------------------------- the post to review */
/** A generated video, fetched with the login and played from a blob: URL. */
function PreviewVideo({ path }) {
  const [src, setSrc] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    setSrc(""); setFailed(false);
    mediaUrl(path).then((url) => { if (!alive) return; if (url) setSrc(url); else setFailed(true); });
    return () => { alive = false; };
  }, [path]);
  const ref = useRef(null);
  const [started, setStarted] = useState(false);
  // Thumbnail: a frame from about a second in (the first frame is often blank), with a play button over it
  const thumb = () => { const v = ref.current; if (v && Number.isFinite(v.duration)) v.currentTime = Math.min(1, v.duration / 4); };
  if (failed) return <p className="muted">Video could not be loaded.</p>;
  return (
    <div className={`pv-video-wrap${started ? " playing" : ""}`}>
      <video ref={ref} className="pv-video" controls={started} playsInline preload="auto" src={src || undefined}
        onLoadedMetadata={thumb} onPlay={() => setStarted(true)} onEnded={() => { setStarted(false); thumb(); }} />
      {!started ? (
        <button type="button" className="pv-play" aria-label="Play video" disabled={!src} onClick={() => ref.current?.play()}>
          {src ? <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.14v13.72a1 1 0 0 0 1.5.86l11-6.86a1 1 0 0 0 0-1.72l-11-6.86A1 1 0 0 0 8 5.14z" fill="currentColor" /></svg>
            : <span className="spinner" aria-hidden="true" />}
        </button>
      ) : null}
    </div>
  );
}

/** "Caption" and "#tags" of what a platform posts (the server writes the tags after a blank line). */
function splitPostText(text) {
  const m = String(text || "").match(/^([\s\S]*?)\n\s*\n\s*((?:#[\p{L}\p{N}_]+[ \t]*)+)\s*$/u);
  return m ? { caption: m[1].trimEnd(), tags: m[2].trim().split(/\s+/) } : { caption: String(text || ""), tags: [] };
}

/** Step 5B: what can be made for the picture. The first four are drawn by the image model. */
const CREATIVE_TYPES = [
  { id: "ad", label: "Ad creative", hint: "Bold headline, key benefits and a call to action" },
  { id: "illustration", label: "Illustration", hint: "A picture without text" },
  { id: "infographic", label: "Infographic", hint: "A structured visual: title and 3 to 5 labelled points" },
  { id: "carousel", label: "Carousel", hint: "3 to 5 swipeable slides in one design" },
  { id: "upload", label: "Upload image", hint: "Your own PNG, JPEG, WebP or GIF" },
  { id: "none", label: "No image", hint: "Post the text only" },
];
const STYLE_TO_TYPE = { poster: "ad", illustration: "illustration", infographic: "infographic", carousel: "carousel" };
const UPLOAD_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];
const UPLOAD_MAX_MB = 8;
const DIRECTION_EXAMPLE = "e.g. Create a professional promotional visual with a modern blue background, the product in the centre, clean typography and a clear call to action.";

const BUSY_TEXT = {
  creative: "Designing your image from the approved text. A carousel takes a little longer.",
  direction: "Writing a visual direction from your post…",
  approve: "Saving…",
  noimage: "Removing the picture…",
  image: "Designing a new picture for each channel. This takes up to a minute.",
  editImage: "The image model is editing your picture. This takes up to a minute.",
  text: "Writing again from the same research…",
  editText: "The writer is changing your post…",
  format: "Designing the picture in the new format. This takes up to a minute.",
};

/** <select> of image models: one group per provider; a provider without a key on the server is listed but disabled. */
export function ModelSelect({ value, onChange, disabled = false, label = "Image model" }) {
  const { providers } = useImageFormats();
  if (!providers) return null;
  const d = providers.default;
  return (
    <select aria-label={label} disabled={disabled} value={value || ""} onChange={(e) => onChange?.(e.target.value)}>
      <option value="">{d ? `Server default (${d.label}${d.model ? ` · ${d.model}` : ""})` : "Server default (no image model set up)"}</option>
      {providers.providers.map((p) => (
        <optgroup key={p.id} label={p.configured ? p.label : `${p.label} (not set up: add ${p.key_setting})`}>
          {p.models.map((m) => (
            <option key={m.id} value={modelKey(p.id, m.id)} disabled={!p.configured}>
              {`${m.label}${m.edit ? "" : " (cannot edit pictures)"}${m.note ? ` · ${m.note}` : ""}`}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}

/** The post text edited right in the preview (saved when you click away). */
function InlineText({ platform, text, disabled, onSave }) {
  const [value, setValue] = useState(text || "");
  const box = useRef(null);
  const atFocus = useRef(value);
  useEffect(() => { setValue(text || ""); }, [text]);
  useEffect(() => {
    const el = box.current;
    if (el) { el.style.height = "auto"; el.style.height = `${el.scrollHeight + 2}px`; }
  }, [value]);
  return (
    <div className="pv-inline-wrap">
      <textarea ref={box} className="pv-text pv-inline" rows={6} maxLength={6000} aria-label={`${PLATFORMS[platform].label} post text`}
        disabled={disabled} value={value} onChange={(e) => setValue(e.target.value)}
        onFocus={() => { atFocus.current = value; }}
        onBlur={() => { if (value !== atFocus.current) onSave(value); }}
        title="Click to edit. Your changes are saved when you click outside the box." />
      {/* pencil in the box's top-right corner: shows the text can be edited (clicks pass through to the box) */}
      <span className="pv-inline-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
          <path d="M4 20h4L19 9a2.1 2.1 0 0 0-4-4L4 16v4z" /><path d="M13.5 6.5l4 4" />
        </svg>
      </span>
    </div>
  );
}

/**
 * The review card for a post that waits for approval.
 * `editable` adds the actions, the ideas box, the creative panel and the version history.
 */
export function PlatformPreview({ record, editable = false, onRecord = null, stacked = false, column = false }) {
  useImageFormats();  // re-render once the formats and models arrive
  const toast = useToast();
  const confirm = useConfirm();
  const [current, setCurrent] = useState(record);
  const currentRef = useRef(record);
  const [active, setActive] = useState(null);
  const [panel, setPanel] = useState(null);      // "creative" while the creative panel is open
  const [busy, setBusy] = useState(null);        // the running action
  const [error, setError] = useState("");
  const [picked, setPicked] = useState(null);    // the image model picked for the next action (null = the one saved with the post)
  const [creativeType, setCreativeType] = useState(null);   // the creative type chosen in the panel (null = the one the post uses)
  const [directionDraft, setDirectionDraft] = useState(null);  // the creative direction the user is typing (null = the saved one)
  const [slideIndex, setSlideIndex] = useState(0);
  const [ideas, setIdeas] = useState("");
  const ideasBox = useRef(null);
  const fileInput = useRef(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  // a newer copy from the parent (e.g. a finished video) replaces what is shown
  useEffect(() => { currentRef.current = record; setCurrent(record); }, [record]);

  const url = (path) => `/api/posts/${encodeURIComponent(current.execution_id)}/${path}`;
  const savedKey = modelKey(current.preferences?.image_provider, current.preferences?.image_model);
  const choice = () => modelPick(picked === null ? savedKey : picked);  // sent with Regenerate; the server saves it only when it worked

  const slidesKey = (current.image_slides || []).join("|");
  useEffect(() => { setSlideIndex(0); }, [slidesKey]);

  async function run(kind, call, done) {
    setBusy(kind); setError("");
    try {
      const next = await call();   // only a successful answer replaces what is on screen
      currentRef.current = next;
      if (alive.current) { setCurrent(next); if (kind !== "direction") setPicked(null); }  // the model that worked is now saved with the post
      onRecord?.(next);
      if (done) toast(done);
      return true;
    } catch (err) {
      if (alive.current) setError(err.message || "Something went wrong. Your post is unchanged; try again.");
      return false;
    } finally {
      if (alive.current) setBusy(null);
    }
  }
  const send = (path, json, method = "POST") => api(url(path), { method, json, timeout: 240000 });
  const idea = () => ideas.trim() || null;

  const onFile = (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    if (!UPLOAD_TYPES.includes(file.type)) { setError("Choose a PNG, JPEG, WebP or GIF image."); return; }
    if (file.size > UPLOAD_MAX_MB * 1024 * 1024) { setError(`That image is larger than ${UPLOAD_MAX_MB} MB. Choose a smaller one.`); return; }
    const form = new FormData();
    form.append("image", file);
    run("upload", () => api(url("image"), { method: "POST", form, timeout: 120000 }), "Your image is in the preview");
  };

  const lock = busy !== null;
  const Spin = ({ label }) => <><span className="spinner" aria-hidden="true" />{label}</>;
  const button = (kind, label, onClick, extra = "btn-ghost", busyLabel = "Working…") => (
    <button type="button" className={`btn ${extra} btn-sm`} disabled={lock} aria-busy={String(busy === kind)} onClick={onClick}>
      {busy === kind ? <Spin label={busyLabel} /> : label}
    </button>
  );

  const saveText = (platform, value) => {
    const parts = splitPostText(value);
    if (!parts.caption.trim()) { setError("The post text cannot be empty."); return; }
    run("saveText", () => send("content", {
      platform, caption: parts.caption, hashtags: parts.tags, title: current.content_headline || null,
      call_to_action: current.preferences?.call_to_action || null,
      description: current.content_descriptions?.[platform] || current.content_description || "",
    }, "PUT"), `${PLATFORMS[platform].label} post saved`);
  };

  /* ----- Step 5A: approve the written content, Step 5B: create the image from it */
  const staged = Boolean(current.preferences?.stage_images);
  const approveButton = () => button("approve", "Approve written content", () => run("approve", () => send("approve-content"), "Written content approved").then((ok) => {
    if (ok && alive.current) setPanel("creative");
  }), "btn-primary", "Approving…");

  function creativePanel() {
    const gated = staged && !current.content_approved;
    const type = creativeType || STYLE_TO_TYPE[current.preferences?.image_style] || "ad";
    const drawn = ["ad", "illustration", "infographic", "carousel"].includes(type);
    const direction = directionDraft ?? current.preferences?.creative_direction ?? "";
    const generate = () => run("creative", () => send("regenerate-image", {
      creative_type: type, direction: direction.trim() || null, suggestion: null, ...choice(),
    }), `${CREATIVE_TYPES.find((t) => t.id === type).label} ready`).then((ok) => { if (ok && alive.current) setDirectionDraft(null); });
    const suggest = () => run("direction", () => send("creative-direction", { creative_type: type }).then((r) => {
      setDirectionDraft(r.direction);
      return currentRef.current;  // the post itself did not change
    }), "Direction written: edit it before you generate");
    const has = Boolean(current.image_path);
    return (
      <div className="pv-panel">
        <p className="section-title">Image creative</p>
        {gated ? (
          <div className="banner banner-warn"><div>
            <strong>Approve the written content first</strong>
            <span>The image is made from the approved text, so it matches your message.</span>
            {approveButton()}
          </div></div>
        ) : null}
        <div className="pv-types" role="radiogroup" aria-label="Creative type">
          {CREATIVE_TYPES.map((t) => (
            <button key={t.id} type="button" role="radio" className={`pv-type${t.id === type ? " on" : ""}`} aria-checked={String(t.id === type)}
              disabled={lock || gated} onClick={() => { setCreativeType(t.id); setError(""); }}>
              <strong>{t.label}</strong><small>{t.hint}</small>
            </button>
          ))}
        </div>
        {drawn ? (
          <label className="field">
            <span>Creative direction <em>(editable)</em></span>
            <textarea rows={4} maxLength={1500} aria-label="Creative direction" placeholder={DIRECTION_EXAMPLE}
              value={direction} disabled={lock || gated} onChange={(e) => setDirectionDraft(e.target.value)} />
            <small>Describe the look you want. Leave it empty and the AI plans the visual from your approved text. Brand colours and your logo are added automatically.</small>
          </label>
        ) : null}
        {drawn ? (
          <div className="pv-panel-actions">
            {button("direction", "Suggest a direction", suggest, "btn-ghost", "Writing…")}
            <button type="button" className="btn btn-primary btn-sm" disabled={lock || gated} aria-busy={String(busy === "creative")} onClick={generate}>
              {busy === "creative" ? <Spin label="Designing…" /> : (has ? "Regenerate image" : "Generate image")}
            </button>
          </div>
        ) : null}
        {type === "upload" ? (
          <div className="pv-panel-actions">
            <p className="pv-hint">{`PNG, JPEG, WebP or GIF, up to ${UPLOAD_MAX_MB} MB. It is cropped to each channel's shape and shown in the preview.`}</p>
            {button("upload", "Choose an image", () => fileInput.current?.click(), "btn-primary", "Uploading…")}
          </div>
        ) : null}
        {type === "none" ? (
          <div className="pv-panel-actions">
            <p className="pv-hint">The post goes out as text only. Your earlier pictures stay in the image versions.</p>
            {button("noimage", "Post without an image", async () => {
              if (await confirm({ title: "Post without an image?", text: "You can restore an earlier picture from the image versions.", confirmLabel: "Post without an image" })) {
                run("noimage", () => send("remove-image"), "The post has no image now");
              }
            }, "btn-primary", "Removing…")}
          </div>
        ) : null}
        {has && drawn ? <p className="pv-hint">Regenerate designs a new picture. Every picture stays in the image versions.</p> : null}
      </div>
    );
  }

  function stepBar() {
    if (!staged) return null;
    return (
      <div className={`pv-stepbar${current.content_approved ? " done" : ""}`} role="group" aria-label="Steps">
        <div>
          <strong>Step 5 · A. Written content</strong>
          <small>{current.content_approved ? "Approved. The image is made from this text. Changing the text asks for approval again." : "Check and edit each channel's text, then approve it. The image comes next."}</small>
        </div>
        {current.content_approved ? <span className="pv-chip-ok">✓ Approved</span> : approveButton()}
      </div>
    );
  }

  /* ----- a carousel: slide preview and navigation */
  function carouselControls() {
    const slides = current.image_slides || [];
    if (slides.length < 2) return null;
    const go = (step) => setSlideIndex((i) => (i + step + slides.length) % slides.length);
    return (
      <div className="pv-carousel" role="group" aria-label="Carousel slides">
        <div className="pv-carousel-bar">
          <button type="button" className="btn btn-ghost btn-sm" aria-label="Previous slide" onClick={() => go(-1)}>‹ Previous</button>
          <strong>{`Slide ${slideIndex + 1} of ${slides.length}`}</strong>
          <button type="button" className="btn btn-ghost btn-sm" aria-label="Next slide" onClick={() => go(1)}>Next ›</button>
        </div>
        <div className="pv-strip">
          {slides.map((path, i) => (
            <button key={i} type="button" className={`pv-thumb${i === slideIndex ? " on" : ""}`} aria-label={`Show slide ${i + 1}`}
              aria-current={String(i === slideIndex)} onClick={() => setSlideIndex(i)}>
              <MediaImage path={path} alt={`Slide ${i + 1}`} />
              <small>{i === 0 ? "1 · cover" : String(i + 1)}</small>
            </button>
          ))}
        </div>
        <small className="pv-hint">Slide 1 is the cover. This version posts the cover on each channel; the other slides are for preview.</small>
      </div>
    );
  }

  /* ----- earlier pictures and texts */
  function versions(platform) {
    const pics = current.image_versions || [];
    const texts = current.content_versions || [];
    return (
      <>
        {pics.length > 1 ? (
          <div className="pv-versions">
            <p className="section-title">Image versions</p>
            <div className="pv-strip">
              {pics.slice().reverse().map((v) => {
                const on = v.id === current.image_version_id;
                const model = modelLabel(v.provider, v.model);
                return (
                  <button key={v.id} type="button" className={`pv-thumb${on ? " on" : ""}`} disabled={lock || on}
                    title={on ? "In use" : `Use this picture: ${v.label}`}
                    onClick={() => run("restore", () => api(url(`image-versions/${v.id}/restore`), { method: "POST", timeout: 60000 }), "Earlier image restored")}>
                    <MediaImage path={v.variants?.[platform] || v.path} alt={v.label} />
                    <small title={model}>{[on ? `${v.label} · in use` : v.label, model].filter(Boolean).join(" · ")}</small>
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}
        {texts.length > 1 ? (
          <div className="pv-versions">
            <p className="section-title">Text versions</p>
            <ul className="pv-list">
              {texts.slice().reverse().map((v) => {
                const on = v.id === current.content_version_id;
                const snippet = splitPostText(v.texts?.[platform] || v.body || "").caption.replace(/\s+/g, " ").slice(0, 90);
                return (
                  <li key={v.id} className={on ? "on" : ""}>
                    <div><strong>{v.label}</strong><small>{` · ${fmtDate(v.created_at)}`}</small><p>{snippet}</p></div>
                    <button type="button" className="btn btn-ghost btn-sm" disabled={lock || on}
                      onClick={() => run("restore", () => api(url(`content-versions/${v.id}/restore`), { method: "POST", timeout: 60000 }), "Earlier text restored")}>
                      {on ? "In use" : "Restore"}
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        ) : null}
      </>
    );
  }

  const payloads = current.pending_payloads || {};
  const platforms = PREVIEW_ORDER.filter((p) => payloads[p]);
  if (!platforms.length) return null;
  const shown = platforms.includes(active) ? active : platforms[0];
  const formats = current.preferences?.image_formats || {};
  const slides = current.image_slides || [];

  const slide = (platform) => {
    const payload = payloads[platform];
    const groups = platform === "whatsapp" ? (payload.group_ids || []).length : null;
    const notes = [];
    if (groups !== null) notes.push(`Goes to ${groups} WhatsApp group${groups === 1 ? "" : "s"}.`);
    const both = payload.video_path && payload.image_path && !["video_only", "image_only"].includes(current.preferences?.media_mix);
    if (both) notes.push("Goes out as two posts: the post with its image, then the video.");
    const format = formatOf(platform, formats);
    // The same two frames everywhere: a square post and a 16:9 video, equally tall (.pv-std in styles.css)
    const postFrame = "1 / 1", videoFrame = "16 / 9";
    // a nearly square picture (4:5, 1:1) fills the square; a wide or story picture is shown whole instead
    const shape = format.width / format.height;
    const cover = shape >= 0.75 && shape <= 1.25;
    let media = null;
    if (payload.video_path) {  // video first; a picture next to a video becomes its own post
      media = <PreviewVideo path={payload.video_path} />;
    } else if (slides.length > 1) {
      media = <MediaImage className="pv-img" path={slides[slideIndex]} alt={`Carousel slide ${slideIndex + 1} of ${slides.length}`} />;
    } else if (payload.image_path) {
      media = <MediaImage className="pv-img" path={payload.image_path} alt={payload.image_alt_text || "Post image"} />;
    }
    const pair = both ? {
      frame: videoFrame,
      postFrame,
      post: slides.length > 1
        ? <MediaImage className="pv-img" path={slides[slideIndex]} alt={`Carousel slide ${slideIndex + 1} of ${slides.length}`} />
        : <MediaImage className="pv-img" path={payload.image_path} alt={payload.image_alt_text || "Post image"} />,
      video: media,
    } : null;
    return (
      <PreviewSlide platform={platform} frame={payload.video_path ? videoFrame : postFrame} media={media} pair={pair} stacked={stacked} column={column} cover={cover} text={payload.text}
        textNode={editable ? <InlineText key="body" platform={platform} text={payload.text} disabled={lock} onSave={(v) => saveText(platform, v)} /> : null}
        note={notes.join(" ")} placeholder={current.image_status === "FAILED" ? "The image could not be made" : "No image"} />
    );
  };

  const imageWarnings = [...new Set((current.warnings || []).filter((w) => /image may contain/i.test(w)))].slice(-2);
  return (
    <div className="pv pv-std">
      <p className="section-title">{editable ? "Preview: exactly what will be posted" : "Exactly what will be posted"}</p>
      {current.content_headline ? <h3 className="pv-title">{current.content_headline}</h3> : null}
      <PreviewShell platforms={platforms} active={shown} onSelect={(p) => { setActive(p); setError(""); }}>{slide}</PreviewShell>
      {carouselControls()}
      {imageWarnings.map((w) => <div key={w} className="banner banner-warn"><div><span>{w}</span></div></div>)}
      {editable ? stepBar() : null}
      {editable ? (
        <div className="pv-actions" role="group" aria-label="Change this post">
          {/* Post: image + content. Video: content + video. Post + video: all three. */}
          {hasImage(current) ? button("image", "Regenerate image", () => run("image", () => send("regenerate-image", { suggestion: idea(), ...choice() }), "New image ready"), "pv-act pv-act-image", "Designing…") : null}
          {button("text", "Regenerate content", () => run("text", () => send("regenerate-content", { suggestion: idea() }), "New content ready"), "pv-act pv-act-text", "Writing…")}
          {hasVideo(current) ? (current.video_status === "RUNNING"
            ? <button type="button" className="btn pv-act pv-act-video btn-sm" disabled><Spin label="Making video…" /></button>
            : button("video", "Regenerate video", () => run("video",
              () => send("video", videoRequest(current)).then(() => ({ ...currentRef.current, video_status: "RUNNING" })),
              "Making a new video: 3 to 6 minutes"), "pv-act pv-act-video", "Starting…")) : null}
        </div>
      ) : null}
      {editable ? (
        <label className="field pv-ideas">
          <span>Your ideas for Regenerate <em>(optional)</em></span>
          <textarea ref={ideasBox} rows={2} maxLength={1500} aria-label="Your ideas for the AI" value={ideas} onChange={(e) => setIdeas(e.target.value)}
            placeholder="Optional. e.g. Make it about saving time. Use a calmer picture with blue tones." />
          <small>Regenerate follows your ideas first. Leave it empty for a fresh version. To edit the text, click it in the preview above.</small>
        </label>
      ) : null}
      {editable ? (
        <div className="pv-chips">
          {IDEAS.map(([emoji, text]) => (
            <button key={text} type="button" className="pv-chip" disabled={lock} onClick={() => {
              setIdeas(ideas.trim() ? `${ideas.trim()}. ${text}` : text);
              ideasBox.current?.focus();
            }}><span aria-hidden="true">{emoji}</span> {text}</button>
          ))}
        </div>
      ) : null}
      {busy && BUSY_TEXT[busy] ? (
        <div className="banner banner-info" role="status"><span className="spinner" aria-hidden="true" /><div><span>{BUSY_TEXT[busy]}</span></div></div>
      ) : null}
      {error ? <div className="form-error" role="alert">{error}</div> : null}
      {editable && panel === "creative" ? creativePanel() : null}
      {editable ? versions(shown) : null}
      {editable ? <input ref={fileInput} type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden onChange={onFile} /> : null}
    </div>
  );
}

/* ---------------------------------------------------------- before anything is made */
/** Live preview on the Create page: the chosen channels in their formats, filled in as the form is filled in. */
export function DraftPreview({ platforms, formats, text, upload, imageKind, videoAspect, link, active: wanted, onActive }) {
  useImageFormats();
  const [own, setOwn] = useState(wanted);
  useEffect(() => { if (wanted) setOwn(wanted); }, [wanted]);
  if (!platforms.length) return null;
  const active = platforms.includes(own) ? own : platforms[0];
  const slide = (platform) => {
    const format = formatOf(platform, formats);
    // Before anything is made, every option (post, video, post + video) shows one frame in the post's shape
    const frame = `${format.width} / ${format.height}`;
    // Video only: a blank frame with just a video symbol
    const videoMark = (
      <span className="pv-video-mark" role="img" aria-label="Your video">
        <svg viewBox="0 0 24 24" width="40" height="40" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round">
          <rect x="2.5" y="5.5" width="13" height="13" rx="2.5" /><path d="M15.5 10l6-3.5v11l-6-3.5z" />
        </svg>
      </span>
    );
    const media = upload ? <img className="pv-img" alt="Your image" src={upload} />
      : videoAspect && imageKind === "none" ? videoMark : null;
    const placeholder = videoAspect
      ? `Your ${imageKind} and video are made for this channel`
      : (imageKind === "none" ? "Text only" : `Your ${imageKind} is made for this channel`);
    return (
      <PreviewSlide platform={platform} frame={frame} media={media} stacked text={text || "The post text shows here once it is written."}
        placeholder={placeholder}
        note={link ? `Link in the post: ${link}` : ""} />
    );
  };
  return (
    <div className="pv pv-draft">
      <PreviewShell platforms={platforms} active={active} onSelect={(p) => { setOwn(p); onActive?.(p); }}>{slide}</PreviewShell>
    </div>
  );
}

/* ---------------------------------------------------------- a feed draft */
/** One feed draft as it will post: each channel with a draft in its own format, with that channel's picture or video and live text. */
export function ChannelPreview({ record, platforms, texts, rejected = {}, fallback = null, active, onActive, show = "image_video" }) {
  // show: which part of the draft to preview ("image", "video", "image_video" = everything, "text")
  const showImage = show === "image" || show === "image_video", showVideo = show === "video" || show === "image_video";
  useImageFormats();
  if (!platforms.length) return null;
  const shown = platforms.includes(active) ? active : platforms[0];
  const payloads = record.pending_payloads || {};
  const formats = record.preferences?.image_formats || {};
  const slide = (platform) => {
    const payload = payloads[platform] || {};
    const format = formatOf(platform, formats);
    let frame = `${format.width} / ${format.height}`;
    let media = null;
    // a channel this draft was not made for previews the draft's own text and picture
    const own = Boolean(payload.text);
    const base = payloads[fallback] || {};
    const video = showVideo && (payload.video_path || record.video_path || (!own && base.video_path));
    const image = showImage && (payload.image_path || record.image_path || (!own && base.image_path));
    const picture = image ? <MediaImage className="pv-img" path={image} alt={payload.image_alt_text || "Post image"} /> : null;
    if (video) {
      frame = VIDEO_ASPECT_FOR[record.preferences?.video_aspect] || "16 / 9";
      media = <PreviewVideo path={video} />;
    } else if (picture) {
      media = picture;
    }
    // Image + video: the post (in its own shape) and the video side by side, as on Create
    const both = Boolean(video && picture) && !["video_only", "image_only"].includes(record.preferences?.media_mix);
    const pair = both ? { frame, postFrame: `${format.width} / ${format.height}`, post: picture, video: media } : null;
    const notes = [];
    if (platform === "whatsapp") {
      const n = (payload.group_ids || []).length;
      if (n) notes.push(`Goes to ${n} WhatsApp group${n === 1 ? "" : "s"}.`);
    }
    if (both) notes.push("Goes out as two posts: the post with its image, then the video.");
    if (!own) notes.push(rejected[platform] ? `Not made for this channel: ${rejected[platform]}.` : "Preview only: press Make posts to create it for this channel.");
    return (
      <PreviewSlide platform={platform} frame={frame} media={media} pair={pair} stacked={both} textFirst
        text={texts?.[fallback] ?? base.text ?? payload.text ?? ""}
        placeholder="Text-only post" note={notes.join(" ")} />
    );
  };
  return (
    <div className="pv pv-draft">
      <PreviewShell platforms={platforms} active={shown} onSelect={(p) => onActive?.(p)}>{slide}</PreviewShell>
    </div>
  );
}
