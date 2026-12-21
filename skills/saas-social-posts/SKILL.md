---
name: saas-social-posts
description: Make short social video clips for SaaS / software products (LinkedIn, X, Instagram Reels, TikTok, YouTube Shorts) - capability drops, seamless micro-loops and use-case stories - as GSAP films in HTML rendered to MP4, built from a kit of hard-cut scenes, caption cards, app windows, prompt boxes, workflow steps, chat threads, end lines and logo lockups on top of the saas-launch-motion engine. Use when the user asks for a social clip, a short product video for a feed, a feature-drop video, a looping product GIF/video or a use-case reel for their SaaS or app.
---

# SaaS social posts: video clips (kit on the saas-launch-motion engine)

Rebuilt 2026-12-01 to match social_media_agent's video pipeline (`app/video/film_project.py` copies `templates/video/` next to the film).
Formats, pacing and copy rules: `playbook.md` (section 1 = the three formats). Engine API: the `saas-launch-motion` SKILL.md.

## Files (`templates/video/`)
- `kit.css` (after `lib/base.css`) and `kit.js` (after `lib/mg.js`): scenes, cards and components below.
- Worked examples, one per format: `agents-drop.html` (F1 capability drop, 16:9), `slack-loop.html` (F2 micro-loop, 1:1), `board-brief.html` (F3 use-case story, 16:9). In a social_media_agent run they are next to the film as `_example_<name>.html`.

## Setup
Scaffold with the engine (`node <saas-launch-motion skill>/engine/new.mjs <dir> --font dm-sans`), copy `kit.css`, `kit.js` and an example into the folder, then write `film_<aspect>.html`:
```html
<link rel="stylesheet" href="lib/base.css"> <link rel="stylesheet" href="kit.css">
<div id="stage"></div>
<script src="vo.js"></script>          <!-- only with narration -->
<script src="lib/gsap.min.js"></script> <script src="lib/mg.js"></script> <script src="kit.js"></script>
<script> MG.init({ width: 1080, height: 1920 }); const T = plan([...]); scene(...); </script>
```

## kit.js
Times inside a scene are local seconds (S helpers from the engine: `S.rise`, `S.pop`, `S.reveal`, `S.punch`, `S.cursor`, `S.track`, ...).

**Timing.** Keep the scene starts in one small array:
`const T = plan([["title", 1.8], ["cap1", 1.2], ["demo1", 4.8, "l1"], ...])` → `T.demo1 = { start, dur, end }`, `T.total`.
A narration id as the third item stretches that scene to at least `MG.voDur(id) + 0.5` s and places the line with `MG.vo(id, start + 0.3)` (4th item = another offset). Without plan(): `dur = Math.max(base, MG.voDur(id) + 0.5)` and `MG.vo(id, start + 0.3)` yourself. Lines go over demo/story scenes, never over the 1.2 s caption cards.

**Scenes are hard cuts:** `scene(name, start, dur, bg, (S) => { ... })`, bg = `paper | white | dark | ink | brand | mesh`.

**Whole-scene cards** (fill S and animate themselves; `t` option = local start):
- `titleCard(S, { kicker: "New", text: 'Agents now <span class="grad">do the work</span>' })`
- `captionCard(S, "Triage every ticket")` on a `brand` scene: huge words pop in.
- `endLine(S, { lead: "Your next board brief,", tail: '<span class="grad">already drafted.</span>' })`
- `lockup(S, { logo: "logo.png", name, tagline, cta, url })` (logo image, else the name as a wordmark).

**Components** (return elements; add with `S.add(el)`):
- `appWindow({ app, icon, title, right, body, w })` a desktop window (traffic lights, real app icon, title); `body` = element(s) or HTML.
- `promptBox({ placeholder })` + `typePrompt(S, box, text, t, { cps })` types, presses send, returns the local time it was sent.
- `workflowSteps([{ icon, label, detail }])` + `runSteps(S, steps, t, gap = .7)` each step slides in, its spinner turns into a green check; returns the end time.
- `chat([{ who: "me" | "bot", name, icon, text | html }])` + `playChat(S, chatEl, t, gap = 1.1)` bubbles appear one by one.
- `actionButton(label)`, `confirmBubble(text)`, `fileChip({ icon, name, meta })`; `press(S, el, t)` a button press; `punch(S, { t, scale, x, y, hold })` camera punch-in.
- Icons are names from `icons/` (`"slack"` → `icons/slack.svg`) or a path.

## Workflow
1. Pick the format (playbook §1) from the post; write the beats as a table (time, caption/headline, UI, sound).
2. Copy the matching example's structure; replace copy, UI and icons. Keep the product UI plausible and neutral (placeholder names, grey text lines); it must never look like a real customer's result or number.
3. Preview the scenes (`render.mjs --stills scenes`, for a loop `--stills 0.05,4,7.95`), fix, render, deliver.

## Rules
Everything in the saas-launch-motion rules applies (determinism, real icons, no invented facts, files must exist). Plus: captions ≤ 5 words, readable in one second; one interaction per demo; sound-off first; the last scene is the lockup.
