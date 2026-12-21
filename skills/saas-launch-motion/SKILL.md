---
name: saas-launch-motion
description: Make short motion-graphics launch films for SaaS / software products (feature launches, product announcements, explainer clips, social video) as GSAP timelines written in HTML and rendered frame by frame to MP4 with headless Chrome + ffmpeg - premium UI-driven look (real product UI rebuilt as cards, one headline with a gradient accent word, soft brand glow, real app icons, CTA + logo end card), narration and sound effects placed on the timeline. Use when the user asks for a launch film, product video, feature announcement video, animated explainer or motion graphics for their SaaS, app or website.
---

# SaaS launch motion (HTML + GSAP → MP4)

Rebuilt 2026-12-01 to match social_media_agent's video pipeline (`app/video/film_project.py`, `renderer/render_film.mjs`).
Look and rules: `style-guide.md`. Sister skills: `saas-promo-images` (stills, same tokens and component names) and
`saas-social-posts` (short social clips built on this engine).

## Files
- `engine/new.mjs <film-dir> [--font dm-sans]` scaffolds a film: `lib/` (gsap.min.js, mg.js, base.css, inter.woff2, brand.woff2) + `film.html` (the worked example in `templates/film.html`). `--font` adds a `@fontsource-variable/<font>` as font-family "Brand".
- `engine/mg.js` the runtime (API below). `engine/base.css` the look + UI kit, sized in em. **`lib/` is read-only in a film.**
- `engine/render.mjs` the renderer: `node render.mjs film.html --stills scenes` (one still per scene + `stills/sheet.jpg`), `--stills 0.3,4,7.7` (chosen times), `--strip 9.3:10.1` (12 frames across a transition), `-o out.mp4 [--fps 30] [--audio music.mp3] [--no-sfx]` (final). Set `MG_BROWSER` if Chrome is not found.

## A film file
```html
<link rel="stylesheet" href="lib/base.css">
<style> :root { --accent: #4f46e5; --accent-2: #818cf8; --ink: #0f172a; --ink-2: #64748b; --paper: #f8f9fc; } </style>
<div id="stage"></div>
<script src="vo.js"></script>            <!-- only when there is narration -->
<script src="lib/gsap.min.js"></script>
<script src="lib/mg.js"></script>
<script>
  MG.init({ width: 1920, height: 1080, bg: "paper" });   // the canvas size comes ONLY from here
  const plan = MG.sequence([ { name: "hook", dur: 3, build(S) { ... } }, ... ]);
</script>
```

## Engine API (mg.js)
Times are seconds. Everything is placed on one paused GSAP timeline that the renderer seeks frame by frame.

**Setup and layout**
- `MG.init({ width, height, bg = "paper", grain = true })`: call once, first. Sets `--W/--H`, the design unit (`MG.u`, px per em: ≈14 at 1920x1080 and 1080x1920, ≈12.4 at 1080x1080) and the stage class `ar-wide | ar-tall | ar-square`.
- `MG.sequence(plan, { tx = "fade", txDur = 0.6, start = 0 })` lays scenes back to back. Plan item: `{ name, dur, build(S), bg, cls, tx, txDur, vo: [id, offset] }`. `tx`/`txDur` are the transition **out of** that item into the next: `cut | fade | slide | up | zoom | blur | wipe`. With `vo: [id, 0.3]` the scene stretches to `offset + line + 0.5 s (+ txDur)` and the line is placed for you. Returns the items with `start`, `dur`, `end`, `_txAt` (when the outgoing transition starts; = end for the last) and `S`.
- `MG.scene(name, start, dur, build, { bg, cls })` one scene at an absolute time (hard cuts, overlays, custom timing). Returns `S`.
- `MG.end(t)` forces the total length (default: the end of the last scene).

**Inside `build(S)`**, all `t` are local (seconds from the scene start); film time = `S.start + t`.
- `S.el` the scene `<section>` (background class `bg-*`), `S.cam` the camera wrapper (content goes here: one group centred vertically), `S.add(node | html, ...)` appends to `S.cam` and returns the first node, `S.$(sel)`, `S.$$(sel)`.
- GSAP: `S.from / S.to / S.set(targets, vars, t)`, `S.fromTo(targets, fromVars, toVars, t)`; targets are nodes, lists, or selectors inside the scene (a selector that matches nothing throws).
- Presets: `S.rise(targets, t, { y: 40, stagger: .08, dur: .7 })`, `S.pop(targets, t, { from: .6, stagger })`, `S.out(targets, t, { dur: .4 })`, `S.reveal(el, t, { stagger: .06 })` (headline words slide up out of a mask; keeps `<span class="grad">`).
- Text: `S.type(el, text, t, { cps: 24, caret: true })` types character by character and returns the local time the last one shows; `S.count(el, to, t, dur, { from, decimals, prefix, suffix })` counts a number up.
- Camera: `S.push({ from: 1, to: 1.06, t: 0, dur: S.dur })` slow push; `S.punch({ t, scale: 1.35, x: 50, y: 50, dur: .6, hold: 1.2, back: true })` quick punch-in on a point (x/y in % of the stage).
- Pointer: `S.cursor([[x%, y%, t], ...], { tag: "You", clicks: [t, ...] })` glides through the points and shows click rings.
- Sound: `S.track("sfx/pop.wav", t, { gain })`.

**Sound (absolute film times)**
- `MG.vo(id, at, { gain = 1 })` places a narration line from `vo.js` (`window.VO = { id: { file, dur, text } }`) and returns its duration. `MG.voDur(id)` its length; `MG.hasVO(id?)`. Both throw when vo.js is missing or the id is unknown.
- `MG.track(file, at, { gain = .5 })` any other sound, e.g. `MG.track("sfx/whoosh_soft.wav", plan[1]._txAt - 0.1, { gain: .3 })`. The renderer mixes every cue, adds `--audio` music under them, and loudness-normalises.

**Helpers**: `MG.h("div.card.glass", { html, text, style, src, class, ... }, ...children)` builds DOM; `MG.words(el)`; `MG.random(seed)` seeded random; `MG.rise/pop/out(targets, at)` at absolute times; `MG.tl` the master timeline; `MG.gsap`.

**Renderer interface** (do not call from a film): `window.__mg = { ready, size, duration, scenes(), seek(t), audio() }`.

## Workflow
1. **Collect** the brand (colours, font, logo), the claims you may use, the icons available, and the message. Only facts from the brief or the product's own site.
2. **Plan** 4-7 scenes as a table: time, headline (≤ 6 words, accent word marked), UI shown, transition, sound. Hook inside 2 s; one idea per scene; end on CTA + logo.
3. **Scaffold** with `new.mjs`, read `film.html` (worked example) and `lib/mg.js`, then write your film. Override tokens in the film's `<style>`; film-specific components go there too.
4. **Preview** `--stills scenes`, open `stills/sheet.jpg`, fix: centring, overlaps, safe area (≥ 80 px), accent visible, nothing crossing headline text, text big enough on a phone. Check transitions with `--strip`.
5. **Render** the MP4 and watch it once. Deliver the MP4 plus a list of what can be changed.

## Rules
- Determinism: no `setTimeout`, `requestAnimationFrame`, CSS animations/transitions or `Math.random`; everything lives on the GSAP timeline. Do not measure layout (`getBoundingClientRect`) while building: fonts are not loaded yet.
- Failed images and JavaScript errors fail the render: reference only files that exist (`icons/<name>.svg`, `logo.png`, `shots/...`).
- Third-party apps only with their real icons, never letter monograms. Never invent numbers, customers, quotes or features.
- Narration and sound effects come from the tools provided (vo.js, sfx/); do not generate music or effects yourself.
