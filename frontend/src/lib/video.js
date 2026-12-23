/* "Regenerate video": the request for POST /api/posts/{id}/video, made from the post's own video settings
   (shape, length, voice, style, sound effects), so the new video is made the same way as the first one. */
const ASPECTS = ["16x9", "9x16", "1x1"];

export function videoRequest(record) {
  const p = record?.preferences || {};
  const n = Math.round(Number(p.video_max_seconds));
  const body = {
    aspect: ASPECTS.includes(p.video_aspect) ? p.video_aspect : "16x9",
    max_seconds: Number.isFinite(n) && n > 0 ? Math.min(60, Math.max(5, n)) : 5,
    sfx: Boolean(p.video_sfx),
  };
  if (p.video_voice) body.voice = p.video_voice;
  if (p.video_style) body.style = p.video_style;
  return body;
}

/* Whether a post has (or was asked to have) a video, or a picture. */
export const hasVideo = (r) => Boolean(r?.video_path) || (r?.preferences?.video_mode || "none") !== "none";
export const hasImage = (r) => Boolean(r?.image_path) || (r?.preferences?.image_mode || "auto") !== "none";
