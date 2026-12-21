// render.mjs — copy of social_media_agent/renderer/render_film.mjs (same contract); see SKILL.md for options.
// render_film.mjs - vendored from ~/.claude/skills/saas-launch-motion/engine/render.mjs (2026-11-19 version:
// canvas size comes from MG.init({width, height})); adds the --w/--h check above. Re-sync when the engine changes.
// render.mjs — frame-exact renderer: headless Edge/Chrome seeks the GSAP master timeline, ffmpeg encodes.
//
//   node render.mjs film.html -o out.mp4                 final: 1920x1080 @ 60 fps
//   node render.mjs film.html --preview -o prev.mp4      960x540 @ 30 fps, fast
//   node render.mjs film.html --stills scenes            one still per scene (mid-point) + sheet.jpg
//   node render.mjs film.html --stills 1.2,4,7.5         chosen moments + sheet.jpg
//   node render.mjs film.html --strip 12.0:13.0          12-frame strip of a transition (12 fps) -> strip_12.0.jpg
//   options: --fps N  --scale 0.5  --from S --to S  --shutter N (motion blur, N sub-frames)  --crf 16
//            VO lines placed with MG.vo() are mixed + muxed automatically; --audio music.mp3 adds a bed (--music-gain 0.22)
import { chromium } from "playwright-core";
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const argv = process.argv.slice(2);
const opt = (k, d) => { const i = argv.indexOf(k); return i >= 0 ? argv[i + 1] : d; };
const flag = (k) => argv.includes(k);
const html = path.resolve(argv.find((a) => a.endsWith(".html")) || "film.html");
const dir = path.dirname(html);
const preview = flag("--preview");
const fps = +opt("--fps", preview ? 30 : 60);
const scale = +opt("--scale", preview ? 0.5 : 1);
const shutter = +opt("--shutter", 1);
const out = path.resolve(opt("-o", path.join(dir, preview ? "preview.mp4" : "film.mp4")));
fs.mkdirSync(path.dirname(out), { recursive: true });   // ffmpeg fails silently when the folder is missing

const BROWSERS = [
  process.env.MG_BROWSER,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome", "/usr/bin/chromium",
].filter(Boolean);
const exe = BROWSERS.find((p) => fs.existsSync(p));
if (!exe) { console.error("No Chrome/Edge found. Set MG_BROWSER to a Chromium executable."); process.exit(1); }

const browser = await chromium.launch({
  executablePath: exe, headless: true,
  args: ["--allow-file-access-from-files", "--force-color-profile=srgb", "--font-render-hinting=none", "--hide-scrollbars", "--disable-lcd-text"],
});
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: scale });
page.on("pageerror", (e) => console.error("[page error]", e.message));
page.on("console", (m) => { if (m.type() === "error") console.error("[console]", m.text()); });
await page.goto(pathToFileURL(html).href);
await page.waitForFunction(() => window.__mg);
await page.evaluate(() => window.__mg.ready);
await page.evaluate(() => document.fonts.ready);
// films scaffolded before MG.init sizing have no __mg.size: trust --w/--h for those
const [VW, VH] = (await page.evaluate(() => window.__mg.size || null)) || [+opt("--w", 1920), +opt("--h", 1080)];
if (VW !== 1920 || VH !== 1080) await page.setViewportSize({ width: VW, height: VH });
// social_media_agent: the backend passes the size the chosen aspect needs; a film declaring another size is an error
if (opt("--w") && (+opt("--w") !== VW || +opt("--h") !== VH)) {
  console.log(`[page error] the film's canvas is ${VW}x${VH} but this video must be ${opt("--w")}x${opt("--h")}: call MG.init({ width: ${opt("--w")}, height: ${opt("--h")} }) in the film`);
  await browser.close(); process.exit(1);
}
const duration = await page.evaluate(() => window.__mg.duration);
const scenes = await page.evaluate(() => window.__mg.scenes());
const seek = (t) => page.evaluate((t) => window.__mg.seek(t), t);
const shoot = (o = {}) => page.screenshot({ type: "jpeg", quality: 95, ...o });

function sheet(files, outFile, cols = 4) {
  const list = path.join(path.dirname(outFile), "_sheet.txt");
  const rows = Math.ceil(files.length / cols);
  const inputs = files.flatMap((f) => ["-i", f]);
  const th = Math.round(480 * VH / VW / 2) * 2;
  const fc = files.map((_, i) => `[${i}:v]scale=480:${th}[s${i}]`).join(";") + ";" + files.map((_, i) => `[s${i}]`).join("") +
    `xstack=inputs=${files.length}:layout=` + files.map((_, i) => `${(i % cols) * 480}_${Math.floor(i / cols) * th}`).join("|") + `:fill=black[o]`;
  if (files.length === 1) { fs.copyFileSync(files[0], outFile); return; }
  spawnSync("ffmpeg", ["-loglevel", "error", "-y", ...inputs, "-filter_complex", fc, "-map", "[o]", "-frames:v", "1", outFile], { stdio: "inherit" });
  fs.rmSync(list, { force: true });
}

if (flag("--stills")) {
  const spec = opt("--stills", "scenes");
  const times = spec === "scenes" ? scenes.map((s) => +(s.start + s.dur * 0.6).toFixed(2)) : spec.split(",").map(Number);
  const sdir = path.join(dir, "stills"); fs.mkdirSync(sdir, { recursive: true });
  const files = [];
  for (const t of times) { await seek(t); const f = path.join(sdir, `t${t.toFixed(2).padStart(6, "0")}.jpg`); await shoot({ path: f }); files.push(f); }
  sheet(files, path.join(sdir, "sheet.jpg"));
  console.log(`stills: ${files.length} -> ${path.join(sdir, "sheet.jpg")}`);
  scenes.forEach((s) => console.log(`  ${s.start.toFixed(2).padStart(6)}s +${s.dur.toFixed(2)}s  ${s.name}`));
  await browser.close(); process.exit(0);
}

if (flag("--strip")) {
  const [a, b] = opt("--strip").split(":").map(Number);
  const sdir = path.join(dir, "stills"); fs.mkdirSync(sdir, { recursive: true });
  const files = []; const n = 12;
  for (let i = 0; i < n; i++) { const t = a + ((b - a) * i) / (n - 1); await seek(t); const f = path.join(sdir, `_strip${i}.jpg`); await shoot({ path: f }); files.push(f); }
  const outFile = path.join(sdir, `strip_${a}.jpg`); sheet(files, outFile, 6); files.forEach((f) => fs.rmSync(f));
  console.log(`strip -> ${outFile}`); await browser.close(); process.exit(0);
}

const from = +opt("--from", 0), to = +opt("--to", duration);
const rate = fps * shutter;
const total = Math.round((to - from) * rate);
const vf = [shutter > 1 ? `tmix=frames=${shutter},framestep=${shutter}` : null, "format=yuv420p"].filter(Boolean).join(",");
// Audio: placed VO lines (MG.vo) are mixed into one track; --audio adds a music bed under them (or is used alone).
let cues = await page.evaluate(() => (window.__mg.audio ? window.__mg.audio() : []));
// social_media_agent: --no-sfx keeps the narration and music but drops every sound effect placed from sfx/
if (flag("--no-sfx")) cues = cues.filter((c) => !String(c.file).replace(/\\/g, "/").startsWith("sfx/"));
// social_media_agent: when each sound starts, saved next to the video (tutorial captions are timed from the vo/ cues)
fs.writeFileSync(out.replace(/\.mp4$/i, "") + ".cues.json", JSON.stringify(cues.map((c) => ({ file: String(c.file).replace(/\\/g, "/"), at: c.at }))));
const music = opt("--audio");
let audio = music;
if (cues.length) {
  audio = path.join(dir, "_mix.wav");
  const ins = [], fc = [];
  cues.forEach((c, i) => { ins.push("-i", path.resolve(dir, c.file)); const ms = Math.round(c.at * 1000); fc.push(`[${i}:a]aresample=48000,volume=${c.gain},adelay=${ms}|${ms}[v${i}]`); });
  let n = cues.length;
  if (music) { ins.push("-i", path.resolve(music)); fc.push(`[${n}:a]aresample=48000,volume=${opt("--music-gain", "0.22")},afade=t=out:st=${(duration - 1.5).toFixed(2)}:d=1.5[mu]`); }
  fc.push(cues.map((_, i) => `[v${i}]`).join("") + (music ? "[mu]" : "") + `amix=inputs=${n + (music ? 1 : 0)}:normalize=0:dropout_transition=0,apad,atrim=0:${duration.toFixed(3)},loudnorm=I=-16:TP=-1.5:LRA=11[out]`);
  spawnSync("ffmpeg", ["-loglevel", "error", "-y", ...ins, "-filter_complex", fc.join(";"), "-map", "[out]", "-ar", "48000", "-ac", "2", audio], { stdio: "inherit" });
  console.log(`audio: ${cues.length} VO lines${music ? " + music" : ""} -> ${audio}`);
}
const ff = spawn("ffmpeg", ["-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", String(rate), "-i", "-",
  ...(audio ? ["-ss", String(from), "-i", path.resolve(audio)] : []),
  "-vf", vf, "-r", String(fps), "-c:v", "libx264", "-preset", preview ? "veryfast" : "slow", "-crf", opt("--crf", preview ? "22" : "16"),
  ...(audio ? ["-c:a", "aac", "-b:a", "192k", "-shortest"] : []), "-movflags", "+faststart", out], { stdio: ["pipe", "inherit", "inherit"] });

const t0 = Date.now();
for (let i = 0; i < total; i++) {
  await seek(from + i / rate);
  const buf = await shoot({ quality: preview ? 88 : 96 });
  if (!ff.stdin.write(buf)) await new Promise((r) => ff.stdin.once("drain", r));
  if (i % (rate * 2) === 0) process.stdout.write(`\r  frame ${i}/${total}  ${((Date.now() - t0) / 1000).toFixed(0)}s `);
}
ff.stdin.end();
await new Promise((r) => ff.on("close", r));
await browser.close();
console.log(`\n${out}  (${(to - from).toFixed(2)} s, ${fps} fps, ${Math.round(VW * scale)}x${Math.round(VH * scale)}, ${((Date.now() - t0) / 1000).toFixed(0)} s to render)`);
