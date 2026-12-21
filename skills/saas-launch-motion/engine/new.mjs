#!/usr/bin/env node
// new.mjs <film-dir> [--font dm-sans]  — scaffold a film: lib/ (gsap.min.js, mg.js, base.css, fonts) + film.html from the template.
// --font pulls a brand font from @fontsource-variable/<font> (npm-installed into this engine on first use) as font-family "Brand".
// lib/ is the runtime: films link it and never edit it. An existing film.html is left alone.
import fs from "node:fs";
import path from "node:path";
import { execSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const fi = args.indexOf("--font");
const font = fi >= 0 && args[fi + 1] ? args[fi + 1].toLowerCase().replace(/[^a-z0-9-]/g, "") : null;
const target = args.find((a, i) => !a.startsWith("--") && i !== fi + 1);
if (!target) { console.error("usage: node new.mjs <film-dir> [--font dm-sans]"); process.exit(1); }
const dir = path.resolve(target);
const lib = path.join(dir, "lib");
fs.mkdirSync(lib, { recursive: true });
fs.mkdirSync(path.join(dir, "icons"), { recursive: true });

const nm = path.join(here, "node_modules");
const need = (p, pkg) => {
  if (!fs.existsSync(p)) execSync(`npm i --no-audit --no-fund ${pkg}`, { cwd: here, stdio: "inherit" });
  if (!fs.existsSync(p)) { console.error(`missing ${p} after installing ${pkg}`); process.exit(1); }
  return p;
};
const cp = (src, name) => fs.copyFileSync(src, path.join(lib, name));

cp(need(path.join(nm, "gsap", "dist", "gsap.min.js"), "gsap@3.13.0"), "gsap.min.js");
cp(path.join(here, "mg.js"), "mg.js");
cp(need(path.join(nm, "@fontsource-variable", "inter", "files", "inter-latin-wght-normal.woff2"), "@fontsource-variable/inter"), "inter.woff2");

let css = fs.readFileSync(path.join(here, "base.css"), "utf8");
if (font) {
  const woff = need(path.join(nm, "@fontsource-variable", font, "files", `${font}-latin-wght-normal.woff2`), `@fontsource-variable/${font}`);
  cp(woff, "brand.woff2");
  css += `\n/* brand font (new.mjs --font ${font}) */\n@font-face { font-family: "Brand"; src: url("brand.woff2") format("woff2"); font-weight: 100 900; font-display: block; }\n:root { --font: "Brand", "Inter", system-ui, sans-serif; --hl-font: "Brand", "Inter", system-ui, sans-serif; }\n`;
}
fs.writeFileSync(path.join(lib, "base.css"), css);

const film = path.join(dir, "film.html");
if (!fs.existsSync(film)) fs.copyFileSync(path.join(here, "..", "templates", "film.html"), film);
console.log(`scaffolded ${dir}\n  lib/: ${fs.readdirSync(lib).join(", ")}\n  film.html ready: edit it, then: node ${path.join(here, "render.mjs")} "${film}" --stills scenes`);
