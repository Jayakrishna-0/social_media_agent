import { useEffect, useMemo, useRef, useState } from "react";
import { api, errorCode } from "../api.js";
import { useToast } from "../components/Toast.jsx";
import { WebsiteBlockedDialog } from "../components/WebsiteBlockedDialog.jsx";
import { PLATFORMS, PlatformBadge } from "../components/Logos.jsx";
import { DraftPreview } from "../components/Preview.jsx";
import { CHANNEL_PLATFORMS, ChannelPicker, channelNoun } from "../components/ChannelPicker.jsx";
import { ResultPanel, Approval } from "../components/Result.jsx";
import { PREVIEW_ORDER, useImageFormats } from "../lib/imageFormats.js";
import { FREQUENCY, RUNNING, fmtDate, sleep } from "../lib/format.js";
import { Progress, followExecution } from "./create/Progress.jsx";

/* The post being made right now, kept for this browser tab so Create can resume it after visiting other pages. */
const JOB_KEY = "create.runningJob";
const saveJob = (job) => { try { sessionStorage.setItem(JOB_KEY, JSON.stringify(job)); } catch { /* storage full or off */ } };
const forgetJob = () => { try { sessionStorage.removeItem(JOB_KEY); } catch { /* ignore */ } };
const readJob = () => {
  try { const job = JSON.parse(sessionStorage.getItem(JOB_KEY) || "null"); return job?.id ? job : null; } catch { return null; }
};

const SOURCES = [
  { key: "topic", icon: "#", title: "Topic", desc: "A subject to research and write about" },
  { key: "website", icon: "🔗", title: "Website", desc: "A link or site name to post about" },
  { key: "text", icon: "¶", title: "My text", desc: "Notes or an article to turn into a post" },
  { key: "script", icon: "✎", title: "Script", desc: "A post you have already written" },
];

const CHANNELS = [
  ["linkedin", "in", "LinkedIn", "Professional post · 4:5 image"],
  ["whatsapp", "W", "WhatsApp", "Selected groups · 1:1 image"],
  ["instagram", "IG", "Instagram", "Needs an image · 4:5"],
  ["twitter", "X", "X (Twitter)", "Short post · 16:9 image"],
  ["facebook", "f", "Facebook", "Your Pages · 1:1 image"],
  ["slack", "S", "Slack", "Your channels · 1:1 image"],
];

const IMAGE_AI = [
  ["poster", "Ad creative", "An eye-catching ad with a bold headline and your offer"],
  ["illustration", "Illustration", "A picture without text"],
];
const IMAGE_OWN = [
  ["upload", "Upload my own", "PNG, JPEG, WebP or GIF"],
  ["none", "No image", "Text only"],
];
const IMAGE_KIND = { poster: "ad creative", illustration: "illustration", none: "none", upload: "image" };

const VIDEO_STYLES = [
  ["social", "Social clip: Claude picks the format"],
  ["capability_drop", "Capability drop (~24 s, “X can now…”)"],
  ["use_case", "Use-case story (~25 s)"],
  ["micro_loop", "Micro-loop (8 s, loops, no voice)"],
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
const MEDIA_MIX = [
  ["both", "Two posts", "The video post, then the image as its own post (Instagram and WhatsApp too)"],
  ["reply", "Image as a reply on X", "X: the image in a reply under the video. Elsewhere: two posts"],
  ["alternate", "Take turns", "Schedules: one run posts the video, the next the image (only that one is made)"],
];
const RECURRENCE = [["hourly", "Every hour"], ["every_6_hours", "Every 6 hours"], ["every_12_hours", "Every 12 hours"], ["daily", "Daily"]];
const VIDEO_ASPECT = "16x9";  // every video is landscape, so it fills the 16:9 preview frame

const DEFAULTS = {
  topic: "", website: "", website_notes: "", text: "", script: "", verbatim: false,
  platforms: { linkedin: true, whatsapp: false, instagram: false, twitter: false, facebook: false, slack: false },
  image_choice: "poster", offer: "",
  video_choice: "none", video_max_seconds: "5", video_style: "social", video_sfx: false, video_voice: "Charon", media_mix: "both",
  recurrence: "daily", start_date: "", end_date: "",
  post_style: "promotional", tone: "professional", language: "English", audience: "", call_to_action: "",
  max_words: "220", emoji_level: "minimal", include_hashtags: true, review: true,
};

function ScheduleSummary({ s }) {
  const next = s.next_execution || s.upcoming_runs?.[0];
  const times = (s.slots || []).map((x) => x.time).join(", ");
  const day = (d) => d[0].toUpperCase() + d.slice(1);
  const repeats = s.frequency === "daily" ? `Daily at ${times}`
    : s.frequency === "weekly" || s.frequency === "custom" ? `${(s.weekdays || []).map(day).join(", ")} at ${times}`
      : FREQUENCY[s.frequency] || s.frequency;
  return (
    <dl className="kv">
      <dt>Topic</dt><dd>{s.original_topic}</dd>
      <dt>Repeats</dt><dd>{repeats}</dd>
      <dt>Next post</dt><dd>{next ? fmtDate(next) : "—"}</dd>
      <dt>Ends</dt><dd>{s.end_at || s.end_date ? fmtDate(s.end_at || `${s.end_date}T23:59:00+05:30`) : "No end date"}</dd>
      <dt>Platforms</dt><dd>{(s.platforms || []).map((p) => PLATFORMS[p]?.label || p).join(", ")}</dd>
    </dl>
  );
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

function SourceDropdown({ source, onChoose }) {
  const [open, setOpen] = useState(false);
  const root = useRef(null);
  const toggle = useRef(null);
  const options = useRef([]);
  const current = SOURCES.find((s) => s.key === source);

  useEffect(() => {
    if (!open) return undefined;
    (options.current[SOURCES.findIndex((s) => s.key === source)] || options.current[0])?.focus();
    const away = (event) => { if (!root.current?.contains(event.target)) setOpen(false); };
    document.addEventListener("click", away);
    return () => document.removeEventListener("click", away);
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const close = (refocus = true) => { setOpen(false); if (refocus) toggle.current?.focus(); };
  const onOptionKey = (event, i, key) => {
    const n = SOURCES.length;
    if (event.key === "ArrowDown") { event.preventDefault(); options.current[(i + 1) % n].focus(); }
    else if (event.key === "ArrowUp") { event.preventDefault(); options.current[(i - 1 + n) % n].focus(); }
    else if (event.key === "Enter" || event.key === " ") { event.preventDefault(); close(false); onChoose(key); }
    else if (event.key === "Escape" || event.key === "Tab") close(event.key === "Escape");
  };

  return (
    <div className="dropdown" id="source-dropdown" ref={root}>
      <button type="button" className="dropdown-toggle" id="source-toggle" ref={toggle} aria-haspopup="listbox"
        aria-expanded={open} aria-controls="source-menu"
        onClick={() => (open ? close() : setOpen(true))}
        onKeyDown={(event) => { if (["ArrowDown", "ArrowUp"].includes(event.key)) { event.preventDefault(); setOpen(true); } }}>
        <span className="option-icon" aria-hidden="true" id="source-icon">{current.icon}</span>
        <span className="option-text"><strong id="source-title">{current.title}</strong><small id="source-desc">{current.desc}</small></span>
        <span className="chevron" aria-hidden="true" />
      </button>
      <ul className="dropdown-menu" id="source-menu" role="listbox" aria-label="Post source" tabIndex={-1} hidden={!open}>
        {SOURCES.map((o, i) => (
          <li key={o.key} role="option" tabIndex={-1} aria-selected={o.key === source} ref={(el) => { options.current[i] = el; }}
            onClick={() => { close(false); onChoose(o.key); }} onKeyDown={(event) => onOptionKey(event, i, o.key)}>
            <span className="option-icon" aria-hidden="true">{o.icon}</span>
            <span className="option-text"><strong>{o.title}</strong><small>{o.desc}</small></span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function WhatsappGroups({ selected, onSelected }) {
  const [state, setState] = useState({ loading: true, groups: [], error: "" });
  useEffect(() => {
    let alive = true;
    api("/api/whatsapp/groups/selected")
      .then((all) => {
        if (!alive) return;
        const groups = all.filter((g) => g.enabled);
        setState({ loading: false, groups, error: "" });
        onSelected(new Set(groups.map((g) => g.group_id)));
      })
      .catch((err) => { if (alive) setState({ loading: false, groups: [], error: err.message }); });
    return () => { alive = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  let body;
  if (state.loading) body = <span className="empty">Loading groups…</span>;
  else if (state.error) body = <span className="empty">{`Could not load groups: ${state.error}`}</span>;
  else if (!state.groups.length) {
    body = <span className="empty">No groups selected yet. <a href="#connections">Choose groups in Connections</a>.</span>;
  } else {
    body = state.groups.map((g) => (
      <label key={g.group_id} className="chip-check">
        <input type="checkbox" name="group" value={g.group_id} checked={selected.has(g.group_id)}
          onChange={(e) => {
            const next = new Set(selected);
            if (e.target.checked) next.add(g.group_id); else next.delete(g.group_id);
            onSelected(next);
          }} />
        {g.name}
      </label>
    ));
  }
  return (
    <div id="whatsapp-groups" className="subpanel">
      <p className="subpanel-title">WhatsApp groups</p>
      <div id="group-list" className="group-list">{body}</div>
    </div>
  );
}

export default function Create() {
  const toast = useToast();
  const { formats: imageFormats } = useImageFormats(); // re-renders once the picture formats are known
  const [f, setF] = useState(DEFAULTS);
  const [source, setSource] = useState("topic");
  const [when, setWhen] = useState("once");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(false); // the quick "can the website be read?" check before a post
  const [blocked, setBlocked] = useState(null); // {site, searchAvailable}: the website refused reading
  const [result, setResult] = useState(null);
  const [file, setFile] = useState(null);
  const [groups, setGroups] = useState(new Set());
  const [channelPicks, setChannelPicks] = useState({});  // {facebook: Set of Page ids, slack: Set of channel ids}
  const [active, setActive] = useState(null);
  const alive = useRef(true);
  const fileInput = useRef(null);
  const topicInput = useRef(null);
  const focusPanel = useRef(false);
  const form = useRef(null);

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  /* Follow a post being made until it is ready, then show it for review (or the result).
   * The job is remembered for this browser tab, so leaving Create and coming back shows the same progress. */
  async function track(executionId, withImage, withVideo, mode) {
    setResult({ kind: "progress", steps: {}, errors: [], image: withImage, video: withVideo });
    const record = await followExecution(executionId,
      (status) => setResult({ kind: "progress", steps: status.steps || {}, errors: status.errors || [], image: withImage, video: withVideo }),
      () => !alive.current);
    if (!record || !alive.current) return;  // left the page: the job stays saved and resumes on return
    forgetJob();
    if (record.status === "AWAITING_APPROVAL") {
      setResult({ kind: "approval", record });
      toast("Your post is ready for review");
      return;
    }
    let schedule = null;
    if (mode === "repeat" && !RUNNING.has(record.status)) schedule = await findSchedule(record.execution_id);
    if (!alive.current) return;
    setResult({ kind: "result", record, schedule, expectSchedule: mode === "repeat" });
  }

  // Back on Create while a post is still being made: restore the form and keep showing its progress.
  const resumed = useRef(false);
  useEffect(() => {
    const job = readJob();
    if (!job || resumed.current) return;
    resumed.current = true;
    if (job.f) setF((cur) => ({ ...cur, ...job.f }));
    if (job.source) setSource(job.source);
    if (job.when) setWhen(job.when);
    setBusy(true);
    track(job.id, job.image !== false, job.video, job.when)
      .catch((err) => { if (!alive.current) return; forgetJob(); setResult(null); setError(err.message); })
      .finally(() => { if (alive.current) setBusy(false); });
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  const set = (name) => (event) => {
    const t = event.target;
    setF((cur) => ({ ...cur, [name]: t.type === "checkbox" ? t.checked : t.value }));
  };
  const text = (name, extra) => ({ name, value: f[name], onChange: set(name), ...extra });
  const check = (name) => ({ name, checked: f[name], onChange: set(name) });
  const radio = (name, value) => ({
    type: "radio", name, value, checked: f[name] === value,
    onChange: () => setF((cur) => ({ ...cur, [name]: value })),
  });

  const platforms = CHANNELS.map((c) => c[0]).filter((p) => f.platforms[p]);
  const draftPlatforms = PREVIEW_ORDER.filter((p) => f.platforms[p]);
  const video = f.video_choice !== "none";
  const image = f.video_choice !== "generate" && f.image_choice !== "none";  // "generate" = video only
  // Post + Video, once both are made: the preview (post | video, equal height) goes on top at full width and the
  // options are listed below it. While the options are being chosen (and while it is being made) the layout stays as is.
  const made = (result?.kind === "approval" || result?.kind === "result") ? result.record : null;
  // A video on its own gets the same layout: the side column is too narrow for the full-size video frame.
  const pairMode = Boolean(made?.video_path && made.preferences?.media_mix !== "image_only");
  useEffect(() => {
    if (pairMode) window.scrollTo({ top: 0, behavior: "auto" });  // show the finished post and video at the top
  }, [pairMode]);
  const upload = f.image_choice === "upload";

  // The file's preview (in the upload box and in the draft preview)
  const uploadUrl = useMemo(() => (upload && file ? URL.createObjectURL(file) : null), [upload, file]);
  useEffect(() => () => { if (uploadUrl) URL.revokeObjectURL(uploadUrl); }, [uploadUrl]);

  const draftText = (() => {
    if (source === "topic") return f.topic.trim();
    if (source === "website") return [f.website.trim() && `A post about ${f.website.trim()}`, f.website_notes.trim()].filter(Boolean).join("\n\n");
    return f[source].trim().slice(0, 600);
  })();

  useEffect(() => {
    if (focusPanel.current) {
      focusPanel.current = false;
      form.current?.querySelector(`.source-panel[data-panel="${source}"] input, .source-panel[data-panel="${source}"] textarea`)?.focus();
    }
  }, [source]);

  function chooseSource(key) {
    focusPanel.current = true;
    setSource(key);
  }

  function resetForm() {
    setF(DEFAULTS);
    setFile(null);
    if (fileInput.current) fileInput.current.value = "";
    setError("");
  }

  function buildRequest() {
    const val = (name) => String(f[name] ?? "").trim();
    const data = new FormData();

    if (source === "topic") {
      if (!val("topic")) throw new Error("Enter a topic.");
      data.append("topic", val("topic"));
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

    if (!platforms.length) throw new Error("Choose at least one platform.");
    platforms.forEach((p) => data.append("platforms", p));
    if (platforms.includes("whatsapp")) groups.forEach((g) => data.append("whatsapp_group_ids", g));
    for (const p of CHANNEL_PLATFORMS) {
      if (!platforms.includes(p)) continue;
      const picks = channelPicks[p];
      const name = PLATFORMS[p]?.label || p;
      if (!picks) throw new Error(`Still loading your ${name} ${channelNoun(p)}. Try again in a moment.`);
      if (!picks.size) throw new Error(`Choose at least one ${name} ${channelNoun(p, 1)}, or untick ${name}.`);
      picks.forEach((id) => data.append("channel_ids", `${p}:${id}`));
    }

    // Generate video = the video only (no image is made); Post + Video = the post with its image, and the video
    const videoOnly = f.video_choice === "generate";
    const choice = videoOnly ? "none" : f.image_choice;
    if (choice === "none" && !videoOnly && platforms.includes("instagram")) {
      throw new Error("Instagram posts need an image. Choose Ad creative, Illustration or upload one.");
    }
    const prefs = {
      tone: val("tone") || "professional",
      language: val("language") || "English",
      max_words: Number(val("max_words")) || 220,
      emoji_level: val("emoji_level") || "minimal",
      include_hashtags: f.include_hashtags,
      image_mode: choice === "none" ? "none" : choice === "upload" ? "reuse_uploaded" : "generate",
      image_style: { illustration: "illustration" }[choice] || "poster",
      use_script_verbatim: source === "script" && f.verbatim,
    };
    if (video) {
      prefs.video_mode = "generate";
      if (videoOnly) prefs.media_mix = "video_only";
      else if (choice !== "none") prefs.media_mix = f.media_mix || "both";
      prefs.video_aspect = VIDEO_ASPECT;
      prefs.video_max_seconds = Math.min(60, Math.max(5, Math.round(Number(val("video_max_seconds")) || 5)));
      prefs.video_voice = val("video_voice") || "Charon";
      prefs.video_style = val("video_style") || "social";
      prefs.video_sfx = Boolean(f.video_sfx);
    }
    prefs.post_style = val("post_style") || "promotional";
    if (val("offer")) prefs.offer = val("offer");
    if (val("audience")) prefs.audience = val("audience");
    if (val("call_to_action")) prefs.call_to_action = val("call_to_action");
    data.append("preferences", JSON.stringify(prefs));

    if (choice === "upload") {
      if (!file) throw new Error("Choose an image to upload, or pick another image option.");
      data.append("image", file);
    }

    if (f.review) data.append("review", "true");
    if (when === "repeat") {
      data.append("recurrence", f.recurrence);
      if (val("start_date")) data.append("start_date", val("start_date"));
      if (val("end_date")) data.append("end_date", val("end_date"));
    }
    return data;
  }

  /* "Write it myself": the site blocked reading, so switch to Text and keep the user's notes to build on. */
  function writeItMyself() {
    const site = blocked?.site || f.website.trim();
    setBlocked(null);
    setF((cur) => ({ ...cur, text: cur.text || cur.website_notes || "" }));
    chooseSource("text");
    toast(`Paste the important parts of ${site}, or describe it in your own words.`, "info");
  }

  async function submit(event, { fromSearch = false } = {}) {
    event?.preventDefault();
    if (busy) return;
    setError("");
    setBlocked(null);
    let data;
    try {
      data = buildRequest();
    } catch (err) {
      setError(err.message);
      return;
    }
    const aboutWebsite = source === "website";
    if (aboutWebsite && fromSearch) data.append("website_source", "search");

    setBusy(true);
    try {
      if (aboutWebsite && !fromSearch) {
        // A few seconds, nothing spent: can the site be read? If not, the user chooses what to do first.
        setChecking(true);
        const check = await api("/api/posts/check-website", { method: "POST", json: { website: f.website.trim() } })
          .finally(() => { if (alive.current) setChecking(false); });
        if (!alive.current) return;
        if (check.blocked) {
          setBlocked({ site: check.url, searchAvailable: check.search_available !== false });
          return;
        }
      }
      const res = await api("/api/posts/create?wait=false", { method: "POST", form: data, raw: true });
      const body = await res.json();
      if (!alive.current) return;
      if (body.status === "SCHEDULED") {
        setResult({ kind: "scheduled", schedule: body.schedule });
        toast("Schedule created");
        return;
      }
      saveJob({ id: body.execution_id, image, video, when, source, f });
      await track(body.execution_id, image, video, when);
    } catch (err) {
      if (!alive.current) return;
      forgetJob();
      setResult(null);
      if (errorCode(err) === "website_blocked") {  // e.g. a schedule starting later reads the site when it is made
        setBlocked({ site: err.body.detail.website || f.website.trim(), searchAvailable: true });
      } else {
        setError(err.message);
      }
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  const label = when === "once" ? "Create post" : f.start_date ? "Schedule posts" : "Post now and repeat";

  return (
    <section className="view" id="view-create">
      <div className="hero hero-compact">
        <div>
          <h1>Create a post</h1>
          <p>Research, write, and design a ready-to-publish post for your channels.</p>
        </div>
      </div>

      <div className={`create-grid${pairMode ? " pair-mode" : ""}`}>
        <form id="create-form" className="stack create-pane" noValidate ref={form} onSubmit={submit}>
          {/* 1. Source */}
          <div className="card">
            <div className="card-head"><span className="step-no">1</span><h2>What should the post be about?</h2></div>
            <SourceDropdown source={source} onChoose={chooseSource} />

            {source === "topic" && (
              <div className="source-panel" data-panel="topic">
                <label className="field"><span>Topic</span>
                  <input {...text("topic")} ref={topicInput} type="text" maxLength={300} placeholder="e.g. AI agents in healthcare" autoComplete="off" />
                </label>
              </div>
            )}
            {source === "website" && (
              <div className="source-panel" data-panel="website">
                <label className="field"><span>Website</span>
                  <input {...text("website")} type="text" maxLength={500} placeholder="https://example.com, example.com or “the Stripe website”" autoComplete="off" />
                  <small>Paste a link, or just name the site and we’ll find it with web search.</small>
                </label>
                <label className="field"><span>Notes for the writer <em>(optional)</em></span>
                  <textarea {...text("website_notes")} rows={3} maxLength={2000} placeholder="e.g. Give an overview for small business owners" />
                </label>
              </div>
            )}
            {source === "text" && (
              <div className="source-panel" data-panel="text">
                <label className="field"><span>Your text</span>
                  <textarea {...text("text")} rows={6} maxLength={6000} placeholder="Paste notes, an announcement or an article. We’ll turn it into a post." />
                </label>
              </div>
            )}
            {source === "script" && (
              <div className="source-panel" data-panel="script">
                <label className="field"><span>Your script</span>
                  <textarea {...text("script")} rows={6} maxLength={6000} placeholder="A post you have already written." />
                </label>
                <label className="check"><input type="checkbox" {...check("verbatim")} /> Publish my script exactly as written</label>
              </div>
            )}
          </div>

          {/* 2. Platforms */}
          <div className="card">
            <div className="card-head"><span className="step-no">2</span><h2>Where should it go?</h2></div>
            <div className="platforms" id="platform-picker">
              {CHANNELS.map(([key, , name, hint]) => (
                <label key={key} className="platform" data-platform={key}>
                  <input type="checkbox" name="platforms" value={key} checked={f.platforms[key]}
                    onChange={(e) => { const on = e.target.checked; setF((cur) => ({ ...cur, platforms: { ...cur.platforms, [key]: on } })); }} />
                  <PlatformBadge platform={key} />
                  <span className="platform-text"><strong>{name}</strong><small>{hint}</small></span>
                </label>
              ))}
            </div>
            {f.platforms.whatsapp && <WhatsappGroups selected={groups} onSelected={setGroups} />}
            {CHANNEL_PLATFORMS.filter((p) => f.platforms[p]).map((p) => (
              <ChannelPicker key={p} platform={p} selected={channelPicks[p]}
                onSelected={(next) => setChannelPicks((cur) => ({ ...cur, [p]: next }))} />
            ))}
          </div>

          {/* 3. Image */}
          <div className="card" id="image-card">
            <div className="card-head"><span className="step-no">3</span><h2>Image</h2></div>
            <p className="group-label">Made by AI</p>
            <div className="choice-grid choice-grid-2" role="radiogroup" aria-label="Image made by AI">
              {IMAGE_AI.map(([value, title, desc]) => (
                <label key={value} className="choice"><input {...radio("image_choice", value)} />
                  <span><strong>{title}</strong><small>{desc}</small></span></label>
              ))}
            </div>
            <p className="group-label">Or use your own</p>
            <div className="choice-grid choice-grid-2" role="radiogroup" aria-label="Your own image or none">
              {IMAGE_OWN.map(([value, title, desc]) => (
                <label key={value} className="choice"><input {...radio("image_choice", value)} />
                  <span><strong>{title}</strong><small>{desc}</small></span></label>
              ))}
            </div>
            {upload && (
              <div id="upload-box" className="upload">
                <input type="file" name="image" id="image-input" ref={fileInput} accept="image/png,image/jpeg,image/webp,image/gif"
                  onChange={(e) => setFile(e.target.files[0] || null)} />
                <label htmlFor="image-input" className="upload-drop">
                  {uploadUrl && <img id="upload-preview" alt="" src={uploadUrl} />}
                  <span id="upload-label">{file ? `${file.name} · click to change` : "Click to choose an image"}</span>
                </label>
              </div>
            )}
            {f.image_choice === "poster" && (
              <div id="ad-settings" className="image-section">
                <p className="group-label">Ad creative details</p>
                <label className="field"><span>Offer or deal <em>(optional)</em></span>
                  <input {...text("offer")} type="text" maxLength={200} placeholder="e.g. 20% off this week · Free demo for new customers" autoComplete="off" />
                  <small>Shown on the ad exactly as you write it. We never make up discounts or prices.</small>
                </label>
              </div>
            )}
            {!upload && f.image_choice !== "none" && (
              <div id="image-settings" className="image-section">
                <p className="group-label">Size</p>
              </div>
            )}
          </div>

          {/* 4. Video */}
          <div className="card">
            <div className="card-head"><span className="step-no">4</span><h2>Video <em className="muted">(optional)</em></h2></div>
            <div className="choice-grid choice-grid-3" role="radiogroup" aria-label="Video">
              <label className="choice"><input {...radio("video_choice", "none")} />
                <span><strong>Post</strong><small>Text and image only (OpenAI)</small></span></label>
              <label className="choice"><input {...radio("video_choice", "generate")} />
                <span><strong>Generate video</strong><small>Motion graphics made by Claude Code on this PC</small></span></label>
              <label className="choice"><input {...radio("video_choice", "post_video")} />
                <span><strong>Post + Video</strong><small>The post with its image, and a video with it</small></span></label>
            </div>
            {video && (
              <div id="video-box">
                <div className="row-2">
                  <label className="field"><span>Duration (seconds)</span>
                    <input type="number" {...text("video_max_seconds")} min={5} max={60} step={1} inputMode="numeric" required />
                    <small>5 to 60 seconds. The video is at most this long.</small>
                  </label>
                </div>
                <label className="field"><span>Video style</span>
                  <select {...text("video_style")}>
                    {VIDEO_STYLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>
                </label>
                <label className="check"><input type="checkbox" {...check("video_sfx")} /> <span>Add sound effects (whoosh, pop, click)</span></label>
                <label className="field"><span>Voice-over</span>
                  <select {...text("video_voice")}>
                    {VIDEO_VOICES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>
                </label>
                <p className="hint">Sound effects are off unless ticked. Voice-over by Google Gemini (or a free Microsoft voice).</p>
                <p className="hint">Takes 3–6 minutes and uses Claude credits. Turn on “Let me review it first” to check the video before it posts.</p>
              </div>
            )}
            <p className="hint">Add a video later from any post with <strong>Generate video</strong>.</p>
          </div>

          {/* 5. When */}
          <div className="card">
            <div className="card-head"><span className="step-no">5</span><h2>When?</h2></div>
            <div className="segmented" role="tablist" aria-label="Timing">
              <button type="button" role="tab" aria-selected={when === "once"} onClick={() => setWhen("once")}>Post once now</button>
              <button type="button" role="tab" aria-selected={when === "repeat"} onClick={() => setWhen("repeat")}>Repeat on a schedule</button>
            </div>
            {when === "repeat" && (
              <div id="repeat-panel">
                <div className="pills" role="radiogroup" aria-label="How often">
                  {RECURRENCE.map(([value, title]) => (
                    <label key={value} className="pill"><input {...radio("recurrence", value)} /><span>{title}</span></label>
                  ))}
                </div>
                <div className="row-2">
                  <label className="field"><span>Start <em>(India time)</em></span>
                    <input type="datetime-local" {...text("start_date")} />
                    <small>Leave empty to post the first one now.</small>
                  </label>
                  <label className="field"><span>End <em>(optional)</em></span>
                    <input type="datetime-local" {...text("end_date")} />
                    <small>Leave empty to keep posting.</small>
                  </label>
                </div>
                <p className="hint">Every run researches and writes a fresh post, never a repeat.</p>
              </div>
            )}
          </div>

          {/* Advanced */}
          <details className="card advanced">
            <summary>Writing preferences</summary>
            <div className="row-2">
              <label className="field"><span>Post style</span>
                <select {...text("post_style")}>
                  <option value="promotional">Promotional ad (sells)</option>
                  <option value="informative">Informative (educates)</option>
                </select>
              </label>
              <label className="field"><span>Tone</span>
                <select {...text("tone")}>
                  <option value="professional">Professional</option>
                  <option value="exciting and persuasive">Exciting</option>
                  <option value="friendly">Friendly</option>
                  <option value="inspiring">Inspiring</option>
                  <option value="informative">Informative</option>
                  <option value="witty">Witty</option>
                </select>
              </label>
              <label className="field"><span>Language</span>
                <input {...text("language")} type="text" maxLength={40} />
              </label>
              <label className="field"><span>Audience <em>(optional)</em></span>
                <input {...text("audience")} type="text" maxLength={200} placeholder="e.g. hospital administrators" />
              </label>
              <label className="field"><span>Call to action <em>(optional)</em></span>
                <input {...text("call_to_action")} type="text" maxLength={200} placeholder="e.g. Book a demo" />
              </label>
              <label className="field"><span>Length</span>
                <select {...text("max_words")}>
                  <option value="120">Short (~120 words)</option>
                  <option value="220">Medium (~220 words)</option>
                  <option value="400">Long (~400 words)</option>
                </select>
              </label>
              <label className="field"><span>Emojis</span>
                <select {...text("emoji_level")}>
                  <option value="none">None</option>
                  <option value="minimal">A few</option>
                  <option value="moderate">More</option>
                </select>
              </label>
            </div>
            <label className="check"><input type="checkbox" {...check("include_hashtags")} /> Add hashtags</label>
          </details>

          <div className="action-bar">
            <label className="check review-check">
              <input type="checkbox" {...check("review")} />
              <span><strong>Let me review it first</strong> · see the text and image and approve before anything is posted</span>
            </label>
            <div className="form-error" id="form-error" role="alert" hidden={!error}>{error}</div>
            <div className="action-buttons">
              <button className="btn btn-ghost" id="reset-button" type="button" onClick={resetForm}>Clear form</button>
              <button className="btn btn-primary btn-lg" id="submit-button" type="submit" disabled={busy}>
                {busy ? <><span className="spinner" aria-hidden="true" />{checking ? "Checking the website…" : "Working…"}</> : label}
              </button>
            </div>
          </div>
        </form>

        <WebsiteBlockedDialog open={Boolean(blocked)} site={blocked?.site} searchAvailable={blocked?.searchAvailable}
          manualLabel="Write it myself"
          manualHint="“Write it myself” switches to Text: paste the important parts of the website, or describe it."
          onClose={() => setBlocked(null)}
          onSearch={() => submit(null, { fromSearch: true })}
          onManual={writeItMyself} />

        {/* Result */}
        <aside className="result" id="result" aria-live="polite">
          {!result && (
            <div className="card result-empty" id="result-empty">
              <div className="empty-art" aria-hidden="true">
                <svg viewBox="0 0 24 24" width="28" height="28" fill="currentColor"><path d="M12 2l1.8 5.2L19 9l-5.2 1.8L12 16l-1.8-5.2L5 9l5.2-1.8zM19 14l.9 2.6 2.6.9-2.6.9L19 21l-.9-2.6-2.6-.9 2.6-.9zM5 15l.7 2.3L8 18l-2.3.7L5 21l-.7-2.3L2 18l2.3-.7z" /></svg>
              </div>
              <h3>Your post will appear here</h3>
              <p>Pick a topic and channels, then click Create post.</p>
              <div id="draft-preview" className="draft-preview" aria-label="Preview of your post by channel">
                <DraftPreview platforms={draftPlatforms} formats={{}} text={draftText} upload={f.video_choice === "generate" ? null : uploadUrl}
                  imageKind={f.video_choice === "generate" ? "none" : IMAGE_KIND[f.image_choice] || "image"} videoAspect={video ? VIDEO_ASPECT : null}
                  link={source === "website" ? f.website.trim() : ""} active={active} onActive={setActive} />
              </div>
            </div>
          )}
          {result && (
            <div id="result-body">
              {result.kind === "progress" && <Progress steps={result.steps} errors={result.errors} image={result.image} video={result.video} />}
              {result.kind === "approval" && <Approval record={result.record} stacked />}
              {result.kind === "result" && <ResultPanel record={result.record} schedule={result.schedule} expectSchedule={result.expectSchedule} />}
              {result.kind === "scheduled" && (
                <div className="card stack">
                  <div className="banner banner-ok"><div><strong>Schedule created</strong><span>Nothing was published yet.</span></div></div>
                  <ScheduleSummary s={result.schedule} />
                  <a className="btn btn-ghost" href="#schedules">View all schedules</a>
                </div>
              )}
            </div>
          )}
        </aside>
      </div>
    </section>
  );
}
