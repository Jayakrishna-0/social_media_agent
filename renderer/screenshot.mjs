// screenshot.mjs - real product screenshots for the video films (headless Chrome via playwright-core).
//
//   node screenshot.mjs <out_dir> <url> [<url> ...] [--max 4] [--w 1440] [--h 900]
//
// For each URL: the first screen, then further screens while scrolling down (up to --max per URL),
// saved as <out_dir>/<host>_<n>.png at 2x pixel density. Cookie banners are dismissed when they
// match common button texts. Prints one JSON line per file: {"file", "url", "title"}, and for the first
// page that loads one {"brand": {theme, accent, bg, ink, font}} line (the site's look, for the film's tokens).
// Bot-check pages ("Just a moment...", captchas) are skipped: they are not the product.
import fs from "fs";
import path from "path";
import { chromium } from "playwright-core";

const argv = process.argv.slice(2);
const opt = (k, d) => { const i = argv.indexOf(k); return i >= 0 ? argv[i + 1] : d; };
const flags = new Set(["--max", "--w", "--h"]);
const positional = argv.filter((a, i) => !a.startsWith("--") && !flags.has(argv[i - 1]));
const [outDir, ...urls] = positional;
const MAX = +opt("--max", 4), W = +opt("--w", 1440), H = +opt("--h", 900);
if (!outDir || !urls.length) { console.error("usage: node screenshot.mjs <out_dir> <url>..."); process.exit(2); }
fs.mkdirSync(outDir, { recursive: true });

const exe = [process.env.MG_BROWSER, "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome", "/usr/bin/chromium"].filter(Boolean).find((p) => fs.existsSync(p));
if (!exe) { console.error("No Chrome/Edge found. Set MG_BROWSER to a Chromium executable."); process.exit(1); }

const browser = await chromium.launch({ executablePath: exe, headless: true, args: ["--hide-scrollbars", "--force-color-profile=srgb"] });
const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 2 });
let failures = 0;
let brandDone = false;
const BOT_CHECK = /just a moment|attention required|verify you are human|are you a robot|access denied|security check|captcha|checking your browser|request blocked|forbidden/i;

// The site's look, read from the live page: theme-color, the most used saturated colour on buttons/links,
// the page background and text colours, and the heading font.
const readBrand = () => page.evaluate(() => {
  const parse = (c) => { const m = /rgba?\(([\d.]+),\s*([\d.]+),\s*([\d.]+)(?:,\s*([\d.]+))?\)/.exec(c || ""); return m && (m[4] === undefined || +m[4] > 0.5) ? [+m[1], +m[2], +m[3]] : null; };
  const hex = (rgb) => "#" + rgb.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
  const hsl = ([r, g, b]) => { r /= 255; g /= 255; b /= 255; const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2;
    const s = mx === mn ? 0 : l > 0.5 ? (mx - mn) / (2 - mx - mn) : (mx - mn) / (mx + mn); return [s, l]; };
  const counts = new Map();
  for (const el of [...document.querySelectorAll("a, button, [role=button], [class*=btn], [class*=button]")].slice(0, 400)) {
    const r = el.getBoundingClientRect();
    if (r.width < 16 || r.height < 10 || r.bottom < 0 || r.top > 4000) continue;
    const cs = getComputedStyle(el);
    for (const [c, w] of [[cs.backgroundColor, 3], [cs.color, 1]]) {
      const rgb = parse(c); if (!rgb) continue;
      const [s, l] = hsl(rgb); if (s < 0.35 || l < 0.18 || l > 0.82) continue;
      const k = hex(rgb); counts.set(k, (counts.get(k) || 0) + w);
    }
  }
  const accent = [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || null;
  const head = document.querySelector("h1") || document.querySelector("h2") || document.body;
  const body = parse(getComputedStyle(document.body).backgroundColor) || [255, 255, 255];
  const ink = parse(getComputedStyle(head).color);
  const font = (getComputedStyle(head).fontFamily || "").split(",")[0].replace(/["']/g, "").trim();
  const theme = document.querySelector('meta[name="theme-color"]')?.content?.trim() || null;
  return { theme, accent, bg: hex(body), ink: ink ? hex(ink) : null, font };
}).catch(() => null);

for (const url of urls) {
  try {
    await page.goto(url, { waitUntil: "networkidle", timeout: 45000 }).catch(() => page.waitForLoadState("load"));
    await page.waitForTimeout(1500);
    for (const label of ["Accept all", "Accept", "Allow all", "I agree", "Got it", "OK"]) {  // cookie banners
      const btn = page.getByRole("button", { name: label, exact: true });
      if (await btn.count().catch(() => 0)) { await btn.first().click({ timeout: 1500 }).catch(() => {}); break; }
    }
    const host = new URL(page.url()).hostname.replace(/^www\./, "").replace(/[^a-z0-9.-]/gi, "_");
    const title = (await page.title()).slice(0, 120);
    const bodyText = await page.evaluate(() => (document.body?.innerText || "").slice(0, 600)).catch(() => "");
    if (BOT_CHECK.test(title) || (bodyText.length < 400 && BOT_CHECK.test(bodyText))) {
      failures++;
      console.error(`[screenshot] ${url}: skipped, the site showed a bot check ("${title}")`);
      continue;
    }
    if (!brandDone) {
      const brand = await readBrand();
      if (brand) { console.log(JSON.stringify({ brand, url })); brandDone = true; }
    }
    const height = await page.evaluate(() => document.documentElement.scrollHeight);
    for (let n = 0; n < MAX; n++) {
      const y = n * Math.round(H * 0.9);
      if (n > 0 && y >= height - H * 0.4) break;
      await page.evaluate((yy) => window.scrollTo(0, yy), y);
      await page.waitForTimeout(900);  // lazy images and scroll animations
      const file = path.join(outDir, `${host}_${n + 1}.png`);
      await page.screenshot({ path: file });
      console.log(JSON.stringify({ file: path.basename(file), url, title }));
    }
  } catch (e) {
    failures++;
    console.error(`[screenshot] ${url}: ${e.message.split("\n")[0]}`);
  }
}
await browser.close();
process.exit(failures === urls.length ? 1 : 0);
