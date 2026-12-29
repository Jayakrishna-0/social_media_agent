/* Picture formats per channel and the image models, loaded once from the server and cached. */
import { useEffect, useState } from "react";
import { api } from "../api.js";

/* The formats come from the server (GET /api/posts/image-formats, one table: app/utils/aspects.py).
 * This copy only paints the first screen before that answer arrives; keep it in step with the server. */
const FALLBACK_FORMATS = {
  linkedin: {
    default: { width: 1080, height: 1080, ratio: "1:1", label: "Square post" },
    portrait: { width: 1080, height: 1350, ratio: "4:5", label: "Portrait post" },
  },
  instagram: {
    default: { width: 1080, height: 1080, ratio: "1:1", label: "Feed square" },
    portrait: { width: 1080, height: 1350, ratio: "4:5", label: "Feed portrait" },
    story: { width: 1080, height: 1920, ratio: "9:16", label: "Story / Reel" },
  },
  whatsapp: {
    default: { width: 1080, height: 1080, ratio: "1:1", label: "Chat image" },
    status: { width: 1080, height: 1920, ratio: "9:16", label: "Status" },
  },
  twitter: {
    default: { width: 1080, height: 1080, ratio: "1:1", label: "Square post" },
    landscape: { width: 1600, height: 900, ratio: "16:9", label: "Landscape post" },
  },
  facebook: {
    default: { width: 1080, height: 1080, ratio: "1:1", label: "Square post" },
    portrait: { width: 1080, height: 1350, ratio: "4:5", label: "Portrait post" },
  },
  slack: {
    default: { width: 1080, height: 1080, ratio: "1:1", label: "Square image" },
  },
};

export const PREVIEW_ORDER = ["linkedin", "instagram", "twitter", "facebook", "whatsapp", "slack"];
export const VIDEO_ASPECT_FOR = { "16x9": "16 / 9", "9x16": "9 / 16", "1x1": "1 / 1" };

let IMAGE_FORMATS = FALLBACK_FORMATS;
let IMAGE_EDIT_SUPPORTED = null;  // null until the server says whether the image model can edit pictures
let IMAGE_PROVIDERS = null;       // {default, providers[{id,label,configured,key_setting,models[...]}]}
let ready = false;
let loading = null;
const listeners = new Set();

export function loadImageFormats() {
  if (!loading) {
    loading = (async () => {
      try {
        const info = await api("/api/posts/image-formats");
        IMAGE_FORMATS = info.platforms;
        IMAGE_EDIT_SUPPORTED = Boolean(info.edit_supported);
      } catch { /* keep the built-in copy */ }
      try { IMAGE_PROVIDERS = await api("/api/posts/image-providers"); } catch { /* the model picker stays hidden */ }
      ready = true;
      listeners.forEach((fn) => fn());
    })();
  }
  return loading;
}

/** Loads the tables on first use and re-renders when they arrive. */
export function useImageFormats() {
  const [, bump] = useState(0);
  useEffect(() => {
    const fn = () => bump((n) => n + 1);
    listeners.add(fn);
    loadImageFormats();
    return () => { listeners.delete(fn); };
  }, []);
  return { formats: IMAGE_FORMATS, editSupported: IMAGE_EDIT_SUPPORTED, providers: IMAGE_PROVIDERS, ready };
}

/** The picture format of a platform: {name, width, height, ratio, label}. `formats` = {platform: name} the user chose. */
export function formatOf(platform, formats) {
  const set = IMAGE_FORMATS[platform] || FALLBACK_FORMATS[platform];
  const name = formats?.[platform] && set[formats[platform]] ? formats[platform] : "default";
  return { name, ...set[name] };
}

/** "provider|model" (or "" = the server default) <-> the {provider, model} the API takes. */
export const modelKey = (provider, model) => (provider && model ? `${provider}|${model}` : "");
export const modelPick = (key) => { const [provider, model] = key ? key.split("|") : [null, null]; return { provider, model }; };
function findModel(provider, model) {
  const p = IMAGE_PROVIDERS?.providers.find((x) => x.id === provider);
  return { provider: p, model: p?.models.find((m) => m.id === model) };
}

/** What the chosen model can do: {editable, reason, label, ratios}. An empty key means the server default. */
export function modelInfo(key) {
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
export function modelLabel(provider, model) {
  if (!provider) return "";
  const hit = findModel(provider, model);
  return hit.model ? `${hit.provider.label.replace(/ \(.*\)/, "")} ${hit.model.label}` : [provider, model].filter(Boolean).join(" ");  // an old picture from a model that is gone keeps its raw name
}
