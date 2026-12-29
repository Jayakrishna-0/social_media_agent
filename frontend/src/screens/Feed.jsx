import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useToast } from "../components/Toast.jsx";
import { EmptyState } from "../components/Badges.jsx";
import { useSession } from "../session.jsx";
import DraftCard, { draftHas } from "./feed/DraftCard.jsx";
import { PlatformBadge } from "../components/Logos.jsx";

const MEDIA = [["image", "Image"], ["video", "Video"], ["image_video", "Image + video"], ["text", "Text only"]];
const PLATFORM_CHOICES = [
  ["linkedin", "LinkedIn"], ["instagram", "Instagram"], ["twitter", "X (Twitter)"], ["facebook", "Facebook Pages"],
  ["whatsapp", "WhatsApp groups"], ["slack", "Slack channels"],
];
const VIDEO_STYLES = [
  ["social", "Social clip: Claude picks the format"],
  ["capability_drop", "Capability drop (“X can now…”)"],
  ["use_case", "Use-case story"],
  ["micro_loop", "Micro-loop (loops, no voice, up to 12 s)"],
  ["launch", "Launch film (headline scenes)"],
];
const VOICES = [
  ["Charon", "Charon: informative, calm"], ["Kore", "Kore: firm, confident"], ["Puck", "Puck: upbeat"],
  ["Aoede", "Aoede: breezy, friendly"], ["Fenrir", "Fenrir: excitable, energetic"], ["Leda", "Leda: youthful"],
  ["Zephyr", "Zephyr: bright"], ["Orus", "Orus: firm, steady"], ["none", "No voice-over"],
];

const tomorrowTen = () => {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  d.setHours(10, 0, 0, 0);
  return d;
};

export default function Feed() {
  const { brands, brandId, brandOf, switchBrand, refreshStatus } = useSession();
  const toast = useToast();

  /* generator form */
  const [media, setMedia] = useState("image");
  const [platforms, setPlatforms] = useState(["linkedin"]);
  const [seconds, setSeconds] = useState("5");
  const [style, setStyle] = useState("social");
  const [voice, setVoice] = useState("Charon");
  const [sfx, setSfx] = useState(false);
  const [formError, setFormError] = useState("");
  const [starting, setStarting] = useState(false);

  /* feed */
  const [items, setItems] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [making, setMaking] = useState(false);
  const [videoAvailable, setVideoAvailable] = useState(true);
  const [revs, setRevs] = useState({}); // bumped when a draft is regenerated so its card starts fresh
  const signature = useRef("");
  const timer = useRef(null);
  const alive = useRef(true);
  const itemsRef = useRef(null);
  itemsRef.current = items;

  const loadFeed = async () => {
    clearTimeout(timer.current);
    if (!brands.length) { setItems([]); return; }
    let status, list;
    try {
      [status, list] = await Promise.all([api("/api/agent/status"), api("/api/agent/feed")]);
    } catch (err) {
      if (alive.current) { setLoadError(err.message); setItems([]); }
      return;
    }
    if (!alive.current) return;
    setLoadError("");
    setVideoAvailable(status.video_available);
    setMaking(!!status.making_posts);
    refreshStatus();
    const sig = `${brandId}|` + list.map((i) => `${i.execution_id}:${i.status}`).join("|");
    if (sig !== signature.current || !itemsRef.current?.length) { // re-render only when something changed (keeps edits)
      signature.current = sig;
      setItems(list);
    }
    if (status.making_posts || list.some((i) => i.status !== "AWAITING_APPROVAL")) {
      timer.current = setTimeout(loadFeed, 4000);
    }
  };

  useEffect(() => {
    alive.current = true;
    loadFeed();
    return () => { alive.current = false; clearTimeout(timer.current); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const makesVideo = ["video", "image_video"].includes(media);
  const notes = [];
  if (media === "text" && platforms.includes("instagram")) notes.push("Instagram needs an image or a video.");
  if (media !== "image" && media !== "text") notes.push(videoAvailable ? "Videos take a few minutes each to make." : "Video is turned off on this server.");

  const togglePlatform = (p) => setPlatforms((cur) => (cur.includes(p) ? cur.filter((x) => x !== p) : [...cur, p]));

  const generate = async (event) => {
    event.preventDefault();
    const fail = (m) => setFormError(m);
    const chosen = platforms;
    const when = [tomorrowTen()]; // a placeholder slot: the real time is chosen when you schedule the approved draft
    if (!brandId) return fail("Add a brand first.");
    if (!chosen.length) return fail("Pick at least one place to post.");
    setFormError("");
    setStarting(true);
    try {
      const secs = Math.min(60, Math.max(5, Math.round(Number(seconds)) || 5));
      setSeconds(String(secs));
      const made = await api("/api/agent/generate", { method: "POST", json: {
        brand_id: brandId, media, video_seconds: secs, platforms: chosen, post_times: when.map((t) => t.toISOString()),
        video_style: style, video_voice: voice, video_sfx: sfx } });
      toast(`Making ${made.length} post${made.length === 1 ? "" : "s"} for @${brands.find((b) => b.brand_id === brandId)?.name}. They appear below when ready.`);
      signature.current = "";
      loadFeed();
    } catch (err) {
      fail(err.message);
    } finally {
      setStarting(false);
    }
  };

  const replaceItem = (fresh) => {
    signature.current = "";
    setRevs((r) => ({ ...r, [fresh.execution_id]: (r[fresh.execution_id] || 0) + 1 }));
    setItems((cur) => cur.map((i) => (i.execution_id === fresh.execution_id ? fresh : i)));
  };
  const removeItem = (executionId) => {
    signature.current = "";
    const next = (itemsRef.current || []).filter((i) => i.execution_id !== executionId);
    setItems(next);
    if (!next.length) loadFeed();
  };

  const noBrands = !brands.length;
  // the list follows the "Make" choice: every draft that has that part (a Post + video draft shows under Post as its
  // post, under Video as its video, under Text only as its text), and only that part is shown and posted
  const mediaLabel = (MEDIA.find(([m]) => m === media) || [, ""])[1];
  const visible = (items || []).filter((i) => draftHas(i, media));
  const currentName = brands.find((b) => b.brand_id === brandId)?.name;

  return (
    <section className="view" id="view-feed">
      <div className="hero">
        <h1>Your feed</h1>
        <p>Pick a brand and what to make. Edit each draft, ask for changes, approve it, then schedule it or post it.</p>
      </div>

            <form className="card gen-panel" id="gen-form" noValidate hidden={noBrands} onSubmit={generate}>
        <div className="gen-grid">
          <label className="field"><span>Brand</span>
            <select id="gen-brand" value={brandId || ""} onChange={(e) => switchBrand(e.target.value)}>
              {brands.map((b) => <option key={b.brand_id} value={b.brand_id}>{`@${b.name}`}</option>)}
            </select></label>
          <div className="field"><span className="field-label">Make</span>
            <div className="segmented" id="gen-media" role="radiogroup" aria-label="What to make">
              {MEDIA.map(([m, label]) => (
                <button key={m} type="button" data-media={m} aria-selected={String(m === media)} onClick={() => setMedia(m)}>{label}</button>
              ))}
            </div></div>
        </div>
        <label className="field gen-video-len" id="gen-video-len" hidden={!makesVideo}><span>Video length</span>
          <span className="duration-field"><input type="number" id="gen-video-seconds" min="5" max="60" step="1" value={seconds}
            inputMode="numeric" aria-label="Video length in seconds" onChange={(e) => setSeconds(e.target.value)} /><span>seconds</span></span>
          <small>5 to 60 seconds. Each video is at most this long.</small></label>
        <div className="gen-video-opts" id="gen-video-opts" hidden={!makesVideo}>
          <label className="field"><span>Video style</span>
            <select id="gen-video-style" value={style} onChange={(e) => setStyle(e.target.value)}>
              {VIDEO_STYLES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
            </select></label>
          <label className="field"><span>Voice-over</span>
            {/* a micro-loop is a silent loop: the voice-over choice does not apply */}
            <select id="gen-video-voice" value={voice} disabled={style === "micro_loop"} onChange={(e) => setVoice(e.target.value)}>
              {VOICES.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
            </select></label>
          <label className="check gen-sfx"><input type="checkbox" id="gen-video-sfx" checked={sfx} onChange={(e) => setSfx(e.target.checked)} /> Add sound effects (whoosh, pop, click)</label>
        </div>
        <p className="hint" id="gen-hint">{notes.join(" ")}</p>
        <div className="form-error" id="gen-error" role="alert" hidden={!formError}>{formError}</div>
        {/* Post to (left) and Make posts (right) on one row */}
        <div className="gen-send-row">
          <div className="field"><span className="field-label">Post to</span>
            {/* the networks' own logos, as on Create: click a logo to post there (the name shows on hover) */}
            <div className="logo-pick" id="gen-platforms" role="group" aria-label="Post to">
              {PLATFORM_CHOICES.map(([p, label]) => (
                <label key={p} className="logo-pick-item" title={label}>
                  <input type="checkbox" value={p} aria-label={label} checked={platforms.includes(p)} onChange={() => togglePlatform(p)} />
                  <PlatformBadge platform={p} />
                </label>
              ))}
            </div></div>
          <div className="gen-actions">
            <button className="btn btn-primary" type="submit" id="gen-submit" disabled={starting}>
              {starting ? <><span className="spinner" aria-hidden="true" />Starting…</> : "Make posts"}
            </button>
          </div>
        </div>
      </form>

      <div id="feed-status">
        {noBrands ? (
          <div className="banner banner-info feed-banner"><div>
            <strong>Add a brand first</strong><span>Paste its website once and the feed knows what to post about.</span>
            <div className="banner-action"><a className="btn btn-primary btn-sm" href="#brand">Add a brand</a></div>
          </div></div>
        ) : making ? (
          <div className="banner banner-info feed-banner"><div>
            <strong>Making your posts…</strong><span>Each one takes a minute or two (videos longer). They appear below as they're ready.</span>
          </div></div>
        ) : null}
      </div>
      <div id="feed-list" className="draft-list">
        {noBrands || items === null ? null
          : loadError ? <EmptyState title="Could not load your feed" text={loadError} />
          : visible.length ? visible.map((i) => (
            <DraftCard channels={platforms} view={media} key={`${i.execution_id}:${i.status}:${revs[i.execution_id] || 0}`} record={i} onReplace={replaceItem} onLeave={removeItem} />
          ))
          : <EmptyState title={`No ${mediaLabel} drafts for @${currentName || "this brand"}`}
              text={items.length ? `Your other drafts are under the other “Make” choices. Press “Make posts” to make ${mediaLabel} drafts.`
                : "Choose what to make above and press “Make posts”."} />}
      </div>
    </section>
  );
}
