/* Platform previews: every chosen channel as a slide in its own picture format, the four review actions
 * (Edit image, Regenerate image, Edit content, Regenerate content), version history and the ideas box.
 * Uses h(), $(), api(), toast(), loadImage() and loadVideo() from app.js (called at run time).
 * Everything from the server is inserted as text, never as HTML.
 */
"use strict";

/* The formats come from the server (GET /api/posts/image-formats, one table: app/utils/aspects.py).
 * This copy only paints the first screen before that answer arrives; keep it in step with the server. */
const FALLBACK_FORMATS = {
  linkedin: {
    default: { width: 1080, height: 1350, ratio: "4:5", label: "Portrait post" },
    square: { width: 1080, height: 1080, ratio: "1:1", label: "Square post" },
  },
  instagram: {
    default: { width: 1080, height: 1350, ratio: "4:5", label: "Feed portrait" },
    square: { width: 1080, height: 1080, ratio: "1:1", label: "Feed square" },
    story: { width: 1080, height: 1920, ratio: "9:16", label: "Story / Reel" },
  },
  whatsapp: {
    default: { width: 1080, height: 1080, ratio: "1:1", label: "Chat image" },
    status: { width: 1080, height: 1920, ratio: "9:16", label: "Status" },
  },
  twitter: {
    default: { width: 1600, height: 900, ratio: "16:9", label: "Landscape post" },
    square: { width: 1080, height: 1080, ratio: "1:1", label: "Square post" },
  },
};
let IMAGE_FORMATS = FALLBACK_FORMATS;
let IMAGE_EDIT_SUPPORTED = null;  // null until the server says whether the image model can edit pictures

const PREVIEW_ORDER = ["linkedin", "instagram", "twitter", "whatsapp"];
const VIDEO_FRAME = { "16x9": "16 / 9", "9x16": "9 / 16", "1x1": "1 / 1" };
const IDEAS = [
  "Shorter and punchier", "More playful", "Add urgency", "Focus on the benefits", "A different opening line", "More professional",
];
const IMAGE_EDIT_IDEAS = [
  "Change the background", "Change the product color", "Remove unwanted objects", "Add my brand name as text", "Change the image style to a clean 3D look",
];
const CONTENT_EDIT_IDEAS = ["Make it shorter", "Add a call to action", "Make the tone friendlier", "Add a short description of the product"];

let IMAGE_PROVIDERS = null;  // {default, providers[{id,label,configured,key_setting,models[{id,label,edit,note,aspect_ratios,edit_note}]}]}

async function loadImageFormats() {
  try {
    const info = await api("/api/posts/image-formats");
    IMAGE_FORMATS = info.platforms;
    IMAGE_EDIT_SUPPORTED = Boolean(info.edit_supported);
  } catch { /* keep the built-in copy */ }
  try { IMAGE_PROVIDERS = await api("/api/posts/image-providers"); } catch { /* the model picker stays hidden */ }
}

/** "provider|model" (or "" = the server default) <-> the {provider, model} the API takes. */
const modelKey = (provider, model) => (provider && model ? `${provider}|${model}` : "");
const modelPick = (key) => { const [provider, model] = key ? key.split("|") : [null, null]; return { provider, model }; };
function findModel(provider, model) {
  const p = IMAGE_PROVIDERS?.providers.find((x) => x.id === provider);
  return { provider: p, model: p?.models.find((m) => m.id === model) };
}
/** What the chosen model can do: {editable, reason, label, ratios}. An empty key means the server default. */
function modelInfo(key) {
  if (!IMAGE_PROVIDERS) return { editable: IMAGE_EDIT_SUPPORTED !== false, reason: "", label: "", ratios: [] };
  if (!key) {
    const d = IMAGE_PROVIDERS.default;
    if (!d) return { editable: false, reason: "No image model is set up on this server.", label: "none", ratios: [] };
    const hit = findModel(d.provider, d.model);
    return { editable: d.edit_supported, reason: hit.model?.edit_note || (d.edit_supported ? "" : `${d.label} cannot edit pictures.`),
      label: `${d.label}${d.model ? ` · ${d.model}` : ""}`, ratios: hit.model?.aspect_ratios || [] };
  }
  const { provider, model } = modelPick(key);
  const hit = findModel(provider, model);
  if (!hit.model) return { editable: false, reason: "", label: model, ratios: [] };
  return { editable: hit.model.edit, reason: hit.model.edit ? "" : (hit.model.edit_note || `${hit.provider.label} cannot edit pictures`),
    label: `${hit.provider.label} · ${hit.model.label}`, ratios: hit.model.aspect_ratios };
}
/** The model that drew a version, as people read it. */
function modelLabel(provider, model) {
  if (!provider) return "";
  const hit = findModel(provider, model);
  return hit.model ? `${hit.provider.label.replace(/ \(.*\)/, "")} ${hit.model.label}` : [provider, model].filter(Boolean).join(" ");  // an old picture from a model that is gone keeps its raw name
}

/** <select> of image models: one group per provider; a provider without a key on the server is listed but disabled. */
function modelSelect(value, { disabled = false, label = "Image model" } = {}) {
  if (!IMAGE_PROVIDERS) return null;
  const d = IMAGE_PROVIDERS.default;
  const groups = IMAGE_PROVIDERS.providers.map((p) => h("optgroup", { label: p.configured ? p.label : `${p.label} (not set up: add ${p.key_setting})` },
    ...p.models.map((m) => h("option", {
      value: modelKey(p.id, m.id), disabled: !p.configured, selected: modelKey(p.id, m.id) === value,
    }, `${m.label}${m.edit ? "" : " (cannot edit pictures)"}${m.note ? ` · ${m.note}` : ""}`))));
  return h("select", { "aria-label": label, disabled },
    h("option", { value: "", selected: !value }, d ? `Server default (${d.label}${d.model ? ` · ${d.model}` : ""})` : "Server default (no image model set up)"),
    ...groups);
}

/** The picture format of a platform: {name, width, height, ratio, label}. `formats` = {platform: name} the user chose. */
function formatOf(platform, formats) {
  const set = IMAGE_FORMATS[platform] || FALLBACK_FORMATS[platform];
  const name = formats?.[platform] && set[formats[platform]] ? formats[platform] : "default";
  return { name, ...set[name] };
}
const dims = (f) => `${f.width}×${f.height}`;
const frameRatio = (text) => { const [a, b] = String(text).split("/").map(Number); return a / b; };

/** One platform's post as it will look: the picture/video in that platform's format, and the text. */
function previewSlide(platform, { name, text, media, placeholder, note, textNode, format }) {
  const own = media?.dataset?.frame;  // a video keeps the shape it was rendered in
  const css = own || `${format.width} / ${format.height}`;
  const frame = h("div", { class: "pv-media" }, media || h("span", { class: "pv-placeholder" }, placeholder || "No image"),
    h("span", { class: "pv-ratio" }, own ? `video · ${own.replace(" / ", ":")}` : `${format.ratio} · ${dims(format)}`));
  frame.style.aspectRatio = css;
  frame.style.setProperty("--pv-ratio", String(frameRatio(css)));  // the frame never grows taller than the panel allows
  const head = h("div", { class: "pv-head" }, platformBadge(platform),
    h("div", {}, h("strong", {}, name || "Your brand"), h("small", {}, `${PLATFORMS[platform].label} · ${format.label}`)));
  const body = textNode || h("div", { class: "pv-text" }, text || "");
  const extra = note ? h("p", { class: "pv-note" }, note) : null;
  // each network puts the picture and the words in its own order
  const parts = platform === "instagram" ? [head, frame, body, extra] : platform === "whatsapp" ? [frame, body, extra] : [head, body, frame, extra];
  return h("div", { class: `pv-card pv-${platform}` }, ...parts.filter(Boolean));
}

/** Tabs + previous/next + dots around one visible slide. `slide(platform)` builds the slide. */
function previewShell(platforms, active, { onSelect, slide, formats }) {
  const index = platforms.indexOf(active);
  const go = (step) => onSelect(platforms[(index + step + platforms.length) % platforms.length]);
  const tabs = h("div", { class: "pv-tabs", role: "tablist", "aria-label": "Channels" },
    ...platforms.map((p) => {
      const f = formatOf(p, formats);
      return h("button", {
        type: "button", role: "tab", class: "pv-tab", "aria-selected": String(p === active),
        title: `${PLATFORMS[p].label}: ${f.ratio}, ${dims(f)}`, onclick: () => onSelect(p),
      }, platformBadge(p), h("span", {}, PLATFORMS[p].label), h("small", {}, f.ratio));
    }));
  tabs.addEventListener("keydown", (event) => {
    if (event.key === "ArrowRight") { event.preventDefault(); go(1); }
    if (event.key === "ArrowLeft") { event.preventDefault(); go(-1); }
  });
  const many = platforms.length > 1;
  const stage = h("div", { class: "pv-stage" },
    many ? h("button", { type: "button", class: "pv-nav", "aria-label": "Previous channel", onclick: () => go(-1) }, "‹") : null,
    h("div", { class: "pv-slide", role: "tabpanel" }, slide(active)),
    many ? h("button", { type: "button", class: "pv-nav", "aria-label": "Next channel", onclick: () => go(1) }, "›") : null);
  const dots = many ? h("div", { class: "pv-dots", "aria-hidden": "true" },
    ...platforms.map((p) => h("span", { class: p === active ? "on" : "" })), h("small", {}, `${index + 1} of ${platforms.length}`)) : null;
  return h("div", { class: "pv-shell" }, many ? tabs : null, stage, dots);
}

/* ---------------------------------------------------------------- the post to review */
function mediaFor(payload, record) {
  // video first (it fills the frame); a picture next to a video becomes its own post
  if (payload.video_path) {
    const video = h("video", { class: "pv-video", controls: "", playsinline: "", preload: "metadata" });
    video.dataset.frame = VIDEO_FRAME[record.preferences?.video_aspect] || "16 / 9";
    loadVideo(video, payload.video_path);
    return video;
  }
  if (payload.image_path) {
    const img = h("img", { class: "pv-img", alt: payload.image_alt_text || "Post image" });
    loadImage(img, payload.image_path);
    return img;
  }
  return null;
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

/**
 * The review card for a post that waits for approval.
 * `editable` adds the four actions, the format choice, the ideas box and the version history.
 */
function platformPreview(record, { editable = false, onRecord = null } = {}) {
  let current = record;
  let active = null;
  let panel = null;      // "image" | "content": which edit panel is open
  let busy = null;       // the running action
  let error = "";
  let picked = null;     // the image model the user picked for the next action (null = the one saved with the post)
  let creativeType = null;   // Step 5B: the creative type chosen in the panel (null = the one the post uses)
  let directionDraft = null; // the creative direction the user is typing (null = the saved one)
  let slideIndex = 0;        // the carousel slide on show
  let slideKey = "";
  const drafts = {};     // what the user is typing in the content form, per platform
  const root = h("div", { class: "pv" });
  const textarea = (rows, label, placeholder) => h("textarea", { rows: String(rows), maxlength: "1500", "aria-label": label, placeholder });
  const ideas = textarea(2, "Your ideas for the AI", "Optional. e.g. Make it about saving time. Use a calmer picture with blue tones.");
  const imageInstruction = textarea(3, "What should change in the image", "e.g. Change the background to a sunset beach");
  const contentInstruction = textarea(2, "What should change in the post", "e.g. Make it shorter and end with a question");
  const fileInput = h("input", { type: "file", accept: "image/png,image/jpeg,image/webp,image/gif", hidden: true });
  const creativeDirection = textarea(4, "Creative direction", DIRECTION_EXAMPLE);
  const url = (path) => `/api/posts/${encodeURIComponent(current.execution_id)}/${path}`;

  const savedKey = () => modelKey(current.preferences?.image_provider, current.preferences?.image_model);
  const pickedKey = () => (picked === null ? savedKey() : picked);
  const choice = () => modelPick(pickedKey());  // sent with Regenerate / Apply edit; the server saves it only when it worked

  async function run(kind, call, done) {
    busy = kind; error = ""; render();
    try {
      current = await call();   // only a successful answer replaces what is on screen
      if (kind !== "direction") picked = null;  // the model that worked is now saved with the post
      onRecord?.(current);
      if (done) toast(done);
      return true;
    } catch (err) {
      error = err.message || "Something went wrong. Your post is unchanged; try again.";
      return false;
    } finally {
      busy = null; render();
    }
  }
  const send = (path, json, method = "POST") => api(url(path), { method, json, timeout: 240000 });
  const idea = () => ideas.value.trim() || null;
  const withChips = (box, list, lock) => h("div", { class: "pv-chips" }, ...list.map((text) => h("button", {
    type: "button", class: "pv-chip", disabled: lock, onclick: () => {
      box.value = box.value.trim() ? `${box.value.trim()}. ${text}` : text;
      box.focus();
    },
  }, text)));

  fileInput.addEventListener("change", () => {
    const file = fileInput.files[0];
    fileInput.value = "";
    if (!file) return;
    if (!UPLOAD_TYPES.includes(file.type)) { error = "Choose a PNG, JPEG, WebP or GIF image."; render(); return; }
    if (file.size > UPLOAD_MAX_MB * 1024 * 1024) { error = `That image is larger than ${UPLOAD_MAX_MB} MB. Choose a smaller one.`; render(); return; }
    const form = new FormData();
    form.append("image", file);
    run("upload", () => api(url("image"), { method: "POST", form, timeout: 120000 }), "Your image is in the preview");
  });

  const spin = (label) => [h("span", { class: "spinner", "aria-hidden": "true" }), label];
  const button = (kind, label, onclick, extra = "btn-ghost", busyLabel = "Working…") => h("button", {
    type: "button", class: `btn ${extra} btn-sm`, disabled: busy !== null, "aria-busy": String(busy === kind), onclick,
  }, ...(busy === kind ? spin(busyLabel) : [label]));

  /* ----- format of this channel's picture */
  function formatRow(platform) {
    const set = IMAGE_FORMATS[platform] || {};
    if (Object.keys(set).length < 2) return null;
    const chosen = formatOf(platform, current.preferences?.image_formats).name;
    const select = h("select", { "aria-label": `${PLATFORMS[platform].label} image format`, disabled: busy !== null },
      ...Object.entries(set).map(([name, f]) => h("option", { value: name, selected: name === chosen },
        `${f.label} · ${f.ratio} · ${dims(f)}${name === "default" ? " (recommended)" : ""}`)));
    select.addEventListener("change", () => {
      const f = set[select.value];
      if (!confirm(`Make the ${PLATFORMS[platform].label} image ${f.ratio} (${dims(f)})? A new picture is designed in that format.`)) {
        select.value = chosen; return;
      }
      run("format", () => send("regenerate-image", { suggestion: idea(), formats: { [platform]: select.value }, ...choice() }), `New ${f.ratio} image ready`);
    });
    return h("label", { class: "pv-format" }, h("span", {}, `${PLATFORMS[platform].label} image format`), select);
  }

  /* ----- image model of this post (applies to the next Regenerate / Apply edit; nothing changes until one succeeds) */
  function modelRow() {
    const select = modelSelect(pickedKey(), { disabled: busy !== null });
    if (!select) return null;
    select.addEventListener("change", () => { picked = select.value; error = ""; render(); });
    const info = modelInfo(pickedKey());
    const made = modelLabel(current.image_provider, current.image_model);
    const bits = [made ? `This picture: ${made}.` : "",
      info.editable ? "Can edit pictures." : `Cannot edit pictures${info.reason ? `: ${info.reason.replace(/\.$/, "")}` : ""}. Edit image will say so; it never redraws instead.`,
      info.ratios.length ? `Native shapes: ${info.ratios.join(", ")}; other shapes are fitted to the channel size.` : ""].filter(Boolean);
    return h("label", { class: "pv-model" }, h("span", {}, "Image model"), select,
      h("small", { class: "pv-model-note" }, bits.join(" ")),
      picked !== null && picked !== savedKey() ? h("small", { class: "pv-model-note" }, "Applies to the next Regenerate image or Apply edit.") : null);
  }

  /* ----- edit image panel */
  function imagePanel() {
    const lock = busy !== null;
    const info = modelInfo(pickedKey());
    const unsupported = !info.editable;
    const apply = () => {
      const instruction = imageInstruction.value.trim();
      if (instruction.length < 3) { error = "Tell the AI what to change in the image."; render(); return; }
      run("editImage", () => send("edit-image", { instruction, ...choice() }), "Image updated").then((ok) => { if (ok) imageInstruction.value = ""; });
    };
    // an explicit, labelled alternative: a NEW picture from the instruction (never passed off as an edit)
    const redraw = () => {
      const instruction = imageInstruction.value.trim();
      if (instruction.length < 3) { error = "Tell the AI what to change in the image."; render(); return; }
      run("image", () => send("regenerate-image", { suggestion: instruction, ...choice() }), "New image ready (redrawn, not edited)");
    };
    return h("div", { class: "pv-panel" },
      h("label", { class: "field" }, h("span", {}, "What should change in the image?"), imageInstruction,
        h("small", {}, "Your current picture is edited, not redrawn. You can go back to any earlier picture below.")),
      withChips(imageInstruction, IMAGE_EDIT_IDEAS, lock),
      unsupported ? h("div", { class: "banner banner-warn" }, h("div", {}, h("strong", {}, "Editing is not available with this image model"),
        h("span", {}, `${info.reason || "This model cannot edit pictures."} Pick a model that can edit pictures, redraw the picture from your instruction, or upload your own.`))) : null,
      h("div", { class: "pv-panel-actions" },
        unsupported ? button("image", "Redraw as a new picture instead", redraw, "btn-ghost", "Designing…") : null,
        button("upload", "Upload my own", () => fileInput.click(), "btn-ghost", "Uploading…"),
        h("button", { type: "button", class: "btn btn-primary btn-sm", disabled: lock || unsupported, "aria-busy": String(busy === "editImage"), onclick: apply },
          ...(busy === "editImage" ? spin("Editing…") : ["Apply edit"]))));
  }

  /* ----- edit content panel */
  function contentPanel(platform, payload) {
    const lock = busy !== null;
    const parts = splitPostText(payload.text);
    const d = drafts[platform] || (drafts[platform] = {
      title: current.content_headline || "", caption: parts.caption, tags: parts.tags.join(" "), cta: current.preferences?.call_to_action || "",
      desc: current.content_descriptions?.[platform] || current.content_description || "",
    });
    const field = (label, key, node) => {
      node.value = d[key];
      node.addEventListener("input", () => { d[key] = node.value; });
      return h("label", { class: "field" }, h("span", {}, label), node);
    };
    const caption = h("textarea", { rows: "8", maxlength: "6000", "aria-label": `${PLATFORMS[platform].label} caption` });
    const save = () => {
      const tags = d.tags.split(/[\s,]+/).filter(Boolean);
      if (!d.caption.trim()) { error = "The caption cannot be empty."; render(); return; }
      run("saveText", () => send("content", { platform, caption: d.caption, hashtags: tags, title: d.title || null, call_to_action: d.cta || null, description: d.desc }, "PUT"),
        `${PLATFORMS[platform].label} post saved`).then((ok) => { if (ok) delete drafts[platform]; });
    };
    const applyAi = () => {
      const instruction = contentInstruction.value.trim();
      if (instruction.length < 3) { error = "Tell the AI what to change in the post."; render(); return; }
      run("editText", () => send("edit-content", { instruction }), "Post updated").then((ok) => {
        if (ok) { contentInstruction.value = ""; for (const key of Object.keys(drafts)) delete drafts[key]; }
      });
    };
    return h("div", { class: "pv-panel" },
      h("p", { class: "pv-hint" }, `This is the ${PLATFORMS[platform].label} version. Every channel keeps its own text; your edits stay when you switch channel.`),
      field("Headline", "title", h("input", { type: "text", maxlength: "200", "aria-label": "Headline" })),
      field(`Main caption for ${PLATFORMS[platform].label}`, "caption", caption),
      field("Description", "desc", h("textarea", { rows: "2", maxlength: "400", "aria-label": "Description", placeholder: "One short sentence describing the post and its picture" })),
      h("small", { class: "pv-hint" }, "The description is the picture's description (LinkedIn alt text) and guides the image. It is not added to the caption."),
      h("div", { class: "row-2" },
        field("Hashtags", "tags", h("input", { type: "text", maxlength: "400", placeholder: "#tag #another", "aria-label": "Hashtags" })),
        field("Call to action", "cta", h("input", { type: "text", maxlength: "200", placeholder: "e.g. Book a demo", "aria-label": "Call to action" }))),
      h("div", { class: "pv-panel-actions" },
        button("saveText", `Save ${PLATFORMS[platform].label} post`, save, "btn-primary", "Saving…")),
      h("div", { class: "pv-divider" }, h("span", {}, "or ask the AI to change it")),
      h("label", { class: "field" }, h("span", {}, "What should change?"), contentInstruction,
        h("small", {}, "Changes every channel's post and keeps the rest as it is.")),
      withChips(contentInstruction, CONTENT_EDIT_IDEAS, lock),
      h("div", { class: "pv-panel-actions" }, button("editText", "Apply with AI", applyAi, "btn-primary", "Changing…")));
  }

  /* ----- Step 5A: approve the written content, Step 5B: create the image from it */
  const staged = () => Boolean(current.preferences?.stage_images);
  const approved = () => !staged() || current.content_approved;
  const typeNow = () => creativeType || STYLE_TO_TYPE[current.preferences?.image_style] || "ad";
  const approveButton = () => button("approve", "Approve written content", () => run("approve", () => send("approve-content"), "Written content approved").then((ok) => {
    if (ok) { panel = "creative"; render(); }
  }), "btn-primary", "Approving…");

  function creativePanel() {
    const lock = busy !== null;
    const gated = staged() && !current.content_approved;
    const type = typeNow();
    const drawn = ["ad", "illustration", "infographic", "carousel"].includes(type);
    const typeButtons = CREATIVE_TYPES.map((t) => h("button", {
      type: "button", role: "radio", class: `pv-type${t.id === type ? " on" : ""}`, "aria-checked": String(t.id === type), disabled: lock || gated,
      onclick: () => { creativeType = t.id; error = ""; render(); },
    }, h("strong", {}, t.label), h("small", {}, t.hint)));
    const direction = () => (directionDraft ?? current.preferences?.creative_direction ?? "");
    creativeDirection.value = direction();
    creativeDirection.disabled = lock || gated;
    creativeDirection.oninput = () => { directionDraft = creativeDirection.value; };
    const generate = () => run("creative", () => send("regenerate-image", {
      creative_type: type, direction: direction().trim() || null, suggestion: null, ...choice(),
    }), `${CREATIVE_TYPES.find((t) => t.id === type).label} ready`).then((ok) => { if (ok) directionDraft = null; });
    const suggest = () => run("direction", () => send("creative-direction", { creative_type: type }).then((r) => {
      directionDraft = r.direction;
      return current;  // the post itself did not change
    }), "Direction written: edit it before you generate");
    const has = Boolean(current.image_path);
    return h("div", { class: "pv-panel" },
      h("p", { class: "section-title" }, "Image creative"),
      gated ? h("div", { class: "banner banner-warn" }, h("div", {}, h("strong", {}, "Approve the written content first"),
        h("span", {}, "The image is made from the approved text, so it matches your message."), approveButton())) : null,
      h("div", { class: "pv-types", role: "radiogroup", "aria-label": "Creative type" }, ...typeButtons),
      drawn ? h("label", { class: "field" }, h("span", {}, "Creative direction ", h("em", {}, "(editable)")), creativeDirection,
        h("small", {}, "Describe the look you want. Leave it empty and the AI plans the visual from your approved text. Brand colours and your logo are added automatically.")) : null,
      drawn ? h("div", { class: "pv-panel-actions" },
        button("direction", "Suggest a direction", suggest, "btn-ghost", "Writing…"),
        h("button", { type: "button", class: "btn btn-primary btn-sm", disabled: lock || gated, "aria-busy": String(busy === "creative"), onclick: generate },
          ...(busy === "creative" ? spin("Designing…") : [has ? "Regenerate image" : "Generate image"]))) : null,
      type === "upload" ? h("div", { class: "pv-panel-actions" },
        h("p", { class: "pv-hint" }, `PNG, JPEG, WebP or GIF, up to ${UPLOAD_MAX_MB} MB. It is cropped to each channel's shape and shown in the preview.`),
        button("upload", "Choose an image", () => fileInput.click(), "btn-primary", "Uploading…")) : null,
      type === "none" ? h("div", { class: "pv-panel-actions" },
        h("p", { class: "pv-hint" }, "The post goes out as text only. Your earlier pictures stay in the image versions."),
        button("noimage", "Post without an image", () => {
          if (confirm("Post without an image? You can restore an earlier picture from the image versions.")) run("noimage", () => send("remove-image"), "The post has no image now");
        }, "btn-primary", "Removing…")) : null,
      has && drawn ? h("p", { class: "pv-hint" }, "Edit image changes the current picture; Regenerate designs a new one. Every picture stays in the image versions.") : null);
  }

  function stepBar() {
    if (!staged()) return null;
    return h("div", { class: `pv-stepbar${current.content_approved ? " done" : ""}`, role: "group", "aria-label": "Steps" },
      h("div", {}, h("strong", {}, "Step 5 · A. Written content"),
        h("small", {}, current.content_approved ? "Approved. The image is made from this text. Changing the text asks for approval again." : "Check and edit each channel's text, then approve it. The image comes next.")),
      current.content_approved ? h("span", { class: "pv-chip-ok" }, "✓ Approved") : approveButton());
  }

  /* ----- a carousel: slide preview and navigation */
  function carouselControls() {
    const slides = current.image_slides || [];
    if (slides.length < 2) return null;
    const go = (step) => { slideIndex = (slideIndex + step + slides.length) % slides.length; render(); };
    return h("div", { class: "pv-carousel", role: "group", "aria-label": "Carousel slides" },
      h("div", { class: "pv-carousel-bar" },
        h("button", { type: "button", class: "btn btn-ghost btn-sm", "aria-label": "Previous slide", onclick: () => go(-1) }, "‹ Previous"),
        h("strong", {}, `Slide ${slideIndex + 1} of ${slides.length}`),
        h("button", { type: "button", class: "btn btn-ghost btn-sm", "aria-label": "Next slide", onclick: () => go(1) }, "Next ›")),
      h("div", { class: "pv-strip" }, ...slides.map((path, i) => {
        const img = h("img", { alt: `Slide ${i + 1}` });
        loadImage(img, path);
        return h("button", { type: "button", class: `pv-thumb${i === slideIndex ? " on" : ""}`, "aria-label": `Show slide ${i + 1}`, "aria-current": String(i === slideIndex),
          onclick: () => { slideIndex = i; render(); } }, img, h("small", {}, i === 0 ? "1 · cover" : String(i + 1)));
      })),
      h("small", { class: "pv-hint" }, "Slide 1 is the cover. This version posts the cover on each channel; the other slides are for preview."));
  }

  /* ----- earlier pictures and texts */
  function versions(platform) {
    const sections = [];
    const pics = current.image_versions || [];
    if (pics.length > 1) {
      sections.push(h("div", { class: "pv-versions" }, h("p", { class: "section-title" }, "Image versions"),
        h("div", { class: "pv-strip" }, ...pics.slice().reverse().map((v) => {
          const img = h("img", { alt: v.label });
          loadImage(img, v.variants?.[platform] || v.path);
          const on = v.id === current.image_version_id;
          return h("button", {
            type: "button", class: `pv-thumb${on ? " on" : ""}`, disabled: busy !== null || on, title: on ? "In use" : `Use this picture: ${v.label}`,
            onclick: () => run("restore", () => api(url(`image-versions/${v.id}/restore`), { method: "POST", timeout: 60000 }), "Earlier image restored"),
          }, img, h("small", { title: modelLabel(v.provider, v.model) }, [on ? `${v.label} · in use` : v.label, modelLabel(v.provider, v.model)].filter(Boolean).join(" · ")));
        }))));
    }
    const texts = current.content_versions || [];
    if (texts.length > 1) {
      sections.push(h("div", { class: "pv-versions" }, h("p", { class: "section-title" }, "Text versions"),
        h("ul", { class: "pv-list" }, ...texts.slice().reverse().map((v) => {
          const on = v.id === current.content_version_id;
          const snippet = splitPostText(v.texts?.[platform] || v.body || "").caption.replace(/\s+/g, " ").slice(0, 90);
          return h("li", { class: on ? "on" : "" }, h("div", {}, h("strong", {}, v.label), h("small", {}, ` · ${fmtDate(v.created_at)}`),
            h("p", {}, snippet)),
            h("button", { type: "button", class: "btn btn-ghost btn-sm", disabled: busy !== null || on,
              onclick: () => run("restore", () => api(url(`content-versions/${v.id}/restore`), { method: "POST", timeout: 60000 }), "Earlier text restored") },
              on ? "In use" : "Restore"));
        }))));
    }
    return sections;
  }

  function render() {
    const payloads = current.pending_payloads || {};
    const platforms = PREVIEW_ORDER.filter((p) => payloads[p]);
    if (!platforms.length) { root.replaceChildren(); return; }
    if (!platforms.includes(active)) active = platforms[0];
    const formats = current.preferences?.image_formats || {};
    const key = (current.image_slides || []).join("|");
    if (key !== slideKey) { slideKey = key; slideIndex = 0; }
    const name = current.website_title || null;
    const slide = (platform) => {
      const payload = payloads[platform];
      const groups = platform === "whatsapp" ? (payload.group_ids || []).length : null;
      const notes = [];
      if (groups !== null) notes.push(`Goes to ${groups} WhatsApp group${groups === 1 ? "" : "s"}.`);
      if (payload.video_path && payload.image_path) notes.push("The image goes out as its own post after the video.");
      const slides = current.image_slides || [];
      let media = mediaFor(payload, current);
      if (slides.length > 1 && !payload.video_path) {
        media = h("img", { class: "pv-img", alt: `Carousel slide ${slideIndex + 1} of ${slides.length}` });
        loadImage(media, slides[slideIndex]);
      }
      return previewSlide(platform, {
        name, media, text: payload.text, note: notes.join(" "), format: formatOf(platform, formats),
        placeholder: current.image_status === "FAILED" ? "The image could not be made" : "No image",
      });
    };
    const imageWarnings = [...new Set((current.warnings || []).filter((w) => /image may contain/i.test(w)))].slice(-2);
    const payload = payloads[active];
    const lock = busy !== null;
    const actions = editable ? h("div", { class: "pv-actions", role: "group", "aria-label": "Change this post" },
      button("editImageToggle", panel === "image" ? "Close image editor" : "Edit image", () => { panel = panel === "image" ? null : "image"; error = ""; render(); }),
      button("image", "Regenerate image", () => run("image", () => send("regenerate-image", { suggestion: idea(), ...choice() }), "New image ready"), "btn-ghost", "Designing…"),
      button("editContentToggle", panel === "content" ? "Close content editor" : "Edit content", () => { panel = panel === "content" ? null : "content"; error = ""; render(); }),
      button("text", "Regenerate content", () => run("text", () => send("regenerate-content", { suggestion: idea() }), "New content ready"), "btn-ghost", "Writing…")) : null;
    // replaceChildren() would print "null" for an empty part, so drop the empty ones
    root.replaceChildren(...[
      h("p", { class: "section-title" }, editable ? "Preview: exactly what will be posted" : "Exactly what will be posted"),
      current.content_headline ? h("h3", { class: "pv-title" }, current.content_headline) : null,
      previewShell(platforms, active, { formats, onSelect: (p) => { active = p; error = ""; render(); }, slide }),
      carouselControls(),
      ...imageWarnings.map((w) => h("div", { class: "banner banner-warn" }, h("div", {}, h("span", {}, w)))),
      editable ? stepBar() : null,
      editable ? formatRow(active) : null,
      editable ? modelRow() : null,
      editable ? h("div", { class: "pv-steps", role: "group", "aria-label": "Create the image" },
        button("creativeToggle", panel === "creative" ? "Close image creative" : "Image creative", () => { panel = panel === "creative" ? null : "creative"; error = ""; render(); }, panel === "creative" ? "btn-ghost" : "btn-primary")) : null,
      actions,
      editable ? h("label", { class: "field pv-ideas" }, h("span", {}, "Your ideas for Regenerate ", h("em", {}, "(optional)")), ideas,
        h("small", {}, "Regenerate follows your ideas first. Leave it empty for a fresh version. Changing the text keeps your image, and the other way round.")) : null,
      editable ? withChips(ideas, IDEAS, lock) : null,
      busy && BUSY_TEXT[busy] ? h("div", { class: "banner banner-info", role: "status" }, h("span", { class: "spinner", "aria-hidden": "true" }), h("div", {}, h("span", {}, BUSY_TEXT[busy]))) : null,
      error ? h("div", { class: "form-error", role: "alert" }, error) : null,
      editable && panel === "creative" ? creativePanel() : null,
      editable && panel === "image" ? imagePanel() : null,
      editable && panel === "content" ? contentPanel(active, payload) : null,
      ...(editable ? versions(active) : []),
      editable ? fileInput : null].filter(Boolean));
  }
  render();
  return root;
}

/* ---------------------------------------------------------- before anything is made */
/** Live preview on the Create page: the chosen channels in their formats, filled in as the form is filled in. */
function draftPreview({ platforms, formats, text, upload, imageKind, videoAspect, link, active: wanted, onActive }) {
  if (!platforms.length) return null;
  let active = platforms.includes(wanted) ? wanted : platforms[0];
  const root = h("div", { class: "pv pv-draft" });
  const render = () => {
    const slide = (platform) => {
      const format = formatOf(platform, formats);
      let media = null;
      let placeholder = imageKind === "none" ? "Text only" : `Your ${imageKind} is made at ${dims(format)}`;
      if (videoAspect) {
        media = h("span", { class: "pv-placeholder" }, `Video · ${videoAspect.replace("x", ":")} (made after the text)`);
        media.dataset.frame = VIDEO_FRAME[videoAspect];
      } else if (upload) {
        media = h("img", { class: "pv-img", alt: "Your image", src: upload });
      }
      return previewSlide(platform, {
        text: text || "The post text shows here once it is written.", media, placeholder, format,
        note: link ? `Link in the post: ${link}` : "",
      });
    };
    root.replaceChildren(previewShell(platforms, active, { formats, onSelect: (p) => { active = p; onActive?.(p); render(); }, slide }));
  };
  render();
  return root;
}
