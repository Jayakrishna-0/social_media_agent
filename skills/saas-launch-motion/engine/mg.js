/* mg.js — saas-launch-motion runtime (rebuilt 2026-12-01 for social_media_agent).
 *
 * A film is one paused GSAP master timeline. The renderer (render.mjs / render_film.mjs) seeks it
 * frame by frame through window.__mg and screenshots each frame; nothing runs on the wall clock.
 *
 *   MG.init({ width, height, bg })              stage size + background (call first, once)
 *   MG.scene(name, start, dur, build, {bg})      one scene at an absolute time  -> S
 *   MG.sequence(plan, {tx, txDur, start})        scenes back to back with transitions -> plan (+start, end, _txAt, S)
 *   MG.vo(id, at, {gain})  MG.voDur(id)  MG.hasVO(id)    narration lines from vo.js (window.VO)
 *   MG.track(file, at, {gain})                   any other sound (sfx/<name>.wav), at a film time
 *   MG.end(t)                                    force the total length (else: end of the last scene)
 *   MG.h(sel, attrs, ...children)                tiny DOM helper ("div.card.glass", {html, style, src, ...})
 *   MG.words(el) MG.type(el, text, at) MG.count(el, to, at, dur)   text helpers (absolute film times)
 *   MG.random(seed)                              seeded random (Math.random is forbidden: frames must repeat)
 *
 * Inside a scene builder, S has local-time helpers (t = seconds from the scene start):
 *   S.el S.cam S.start S.dur S.end S.at(t) S.$(sel) S.$$(sel) S.add(node...)
 *   S.from/to/fromTo/set(targets, vars, t)       GSAP on the master timeline at S.start + t
 *   S.rise(targets, t, {y, stagger, dur})        fade + rise in      S.pop(targets, t, {stagger})   scale-pop in
 *   S.reveal(el, t, {stagger})                   headline words slide up out of a mask
 *   S.out(targets, t, {dur})                     fade out            S.type(el, text, t) / S.count(el, to, t, dur)
 *   S.push({from, to, t, dur, origin})           slow camera push on S.cam
 *   S.punch({t, scale, x, y, dur, hold, back})   quick camera punch-in on a point (x/y in % of the stage)
 *   S.cursor([[x%, y%, t], ...], {tag, clicks})  a pointer that glides through the points (clicks = [t, ...])
 *   S.track(file, t, {gain})                     sound at a local time
 */
(function () {
  "use strict";
  if (!window.gsap) throw new Error("mg.js: load lib/gsap.min.js before lib/mg.js");
  const gsap = window.gsap;
  gsap.ticker.lagSmoothing(0);

  const st = { inited: false, W: 0, H: 0, u: 10, stage: null, scenes: [], cues: [], end: null, finalDur: null };
  const tl = gsap.timeline({ paused: true, defaults: { ease: "power3.out", duration: 0.7 } });
  const fail = (msg) => { console.error("mg.js: " + msg); throw new Error("mg.js: " + msg); };
  const num = (v, name) => { if (typeof v !== "number" || !isFinite(v)) fail(`${name} must be a number, got ${v}`); return v; };

  /* ---------------------------------------------------------------- DOM helper */
  function h(sel, attrs, ...kids) {
    if (attrs == null || typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs)) { kids.unshift(attrs); attrs = {}; }
    const m = String(sel || "div").match(/^([a-z0-9-]+)?((?:[.#][\w-]+)*)$/i);
    if (!m) fail(`bad selector for MG.h: ${sel}`);
    const el = document.createElement(m[1] || "div");
    for (const part of (m[2] || "").match(/[.#][\w-]+/g) || []) part[0] === "." ? el.classList.add(part.slice(1)) : (el.id = part.slice(1));
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "html") el.innerHTML = v;
      else if (k === "text") el.textContent = v;
      else if (k === "class") String(v).split(/\s+/).filter(Boolean).forEach((c) => el.classList.add(c));
      else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    const add = (k) => {
      if (k == null || k === false) return;
      if (Array.isArray(k)) return k.forEach(add);
      el.appendChild(k instanceof Node ? k : document.createTextNode(String(k)));
    };
    kids.forEach(add);
    return el;
  }

  /* ---------------------------------------------------------------- init */
  function init(opts = {}) {
    if (st.inited) fail("MG.init was called twice");
    const W = num(opts.width, "MG.init width"), H = num(opts.height, "MG.init height");
    st.W = W; st.H = H; st.inited = true;
    const aspect = W / H;
    // design unit: 1em ≈ 10 px on a 1080 square scale, a little larger on 16:9 and 9:16 (phones show them small)
    st.u = Math.round((Math.min(W, H) / 108) * (Math.abs(aspect - 1) < 0.05 ? 1.15 : 1.3) * 100) / 100;
    const root = document.documentElement;
    root.style.setProperty("--W", W + "px"); root.style.setProperty("--H", H + "px"); root.style.setProperty("--u", st.u + "px");
    Object.assign(document.body.style, { margin: "0", width: W + "px", height: H + "px", overflow: "hidden" });
    let stage = document.getElementById("stage");
    if (!stage) { stage = h("div#stage"); document.body.prepend(stage); }
    stage.classList.add("stage", aspect > 1.05 ? "ar-wide" : aspect < 0.95 ? "ar-tall" : "ar-square", "bg-" + (opts.bg || "paper"));
    Object.assign(stage.style, { width: W + "px", height: H + "px", fontSize: st.u + "px" });
    if (opts.grain !== false) stage.appendChild(h("div.grain"));
    st.stage = stage; st.bg = opts.bg || "paper";
    return { width: W, height: H, u: st.u, tl };
  }
  const need = () => { if (!st.inited) fail("call MG.init({ width, height }) before building scenes"); };

  /* ---------------------------------------------------------------- tween helpers (absolute time) */
  const T = (targets, scope) => {
    if (typeof targets !== "string") return targets;
    const list = (scope || document).querySelectorAll(targets);
    if (!list.length) fail(`selector "${targets}" matched nothing${scope && scope.dataset.scene ? ` in scene "${scope.dataset.scene}"` : ""}`);
    return list;
  };
  const rise = (t, at, o = {}) => tl.from(t, { y: o.y ?? 40, opacity: 0, duration: o.dur ?? 0.7, stagger: o.stagger ?? 0.08, ease: o.ease || "power3.out" }, at);
  const pop = (t, at, o = {}) => tl.from(t, { scale: o.from ?? 0.6, opacity: 0, duration: o.dur ?? 0.55, stagger: o.stagger ?? 0.07, ease: o.ease || "back.out(1.8)" }, at);
  const out = (t, at, o = {}) => tl.to(t, { opacity: 0, y: o.y ?? 0, scale: o.scale ?? 1, duration: o.dur ?? 0.4, ease: "power2.in", stagger: o.stagger ?? 0 }, at);

  /* ---------------------------------------------------------------- text */
  // Wrap every word in <span class="w"><span class="wi">word</span></span> (mask + mover). Keeps inner markup
  // such as <span class="grad">; gradient words carry the gradient themselves.
  function words(el) {
    const inner = [];
    const walk = (node, grad) => {
      for (const child of [...node.childNodes]) {
        if (child.nodeType === 3) {
          const frag = document.createDocumentFragment();
          for (const part of child.textContent.split(/(\s+)/)) {
            if (!part) continue;
            if (/^\s+$/.test(part)) { frag.appendChild(document.createTextNode(" ")); continue; }
            const wi = h("span.wi", part);
            if (grad) wi.classList.add("grad");
            frag.appendChild(h("span.w", wi)); inner.push(wi);
          }
          child.replaceWith(frag);
        } else if (child.nodeType === 1 && !child.classList.contains("w")) {
          const g = grad || child.classList.contains("grad");
          if (child.classList.contains("grad")) { child.classList.remove("grad"); child.classList.add("grad-host"); }
          walk(child, g);
        }
      }
    };
    walk(el, el.classList.contains("grad"));
    if (el.classList.contains("grad")) { el.classList.remove("grad"); el.classList.add("grad-host"); }
    return inner;
  }
  function reveal(el, at, o = {}) {
    const ws = words(el);
    tl.from(ws, { yPercent: 115, duration: o.dur ?? 0.75, stagger: o.stagger ?? 0.06, ease: o.ease || "power4.out" }, at);
    return ws;
  }
  // Typing: one span per character, shown at at + i / cps. Returns the time the last character appears.
  function type(el, text, at, o = {}) {
    const cps = o.cps ?? 24;
    el.textContent = "";
    const chars = [...String(text)].map((c) => h("span.ch", { style: { display: "none" } }, c));
    chars.forEach((c) => el.appendChild(c));
    if (o.caret !== false) el.appendChild(h("span.caret"));
    chars.forEach((c, i) => tl.set(c, { display: "inline" }, at + i / cps));
    return at + chars.length / cps;
  }
  function count(el, to, at, dur, o = {}) {
    const d = o.decimals ?? 0, from = o.from ?? 0;
    const fmt = (v) => (o.prefix || "") + v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }) + (o.suffix || "");
    el.textContent = fmt(from);
    const p = { v: from };
    tl.to(p, { v: to, duration: dur, ease: o.ease || "power2.out", onUpdate: () => { el.textContent = fmt(p.v); } }, at);
  }

  /* ---------------------------------------------------------------- sound */
  function vo(id, at, o = {}) {
    if (!window.VO) fail(`MG.vo("${id}"): no narration loaded. Add <script src="vo.js"></script> before lib/mg.js`);
    const line = window.VO[id];
    if (!line) fail(`MG.vo: unknown line "${id}". Lines: ${Object.keys(window.VO).join(", ")}`);
    st.cues.push({ file: line.file, at: num(at, "MG.vo time"), gain: o.gain ?? 1, vo: id });
    return line.dur;
  }
  function voDur(id) {
    if (!window.VO) fail(`MG.voDur("${id}"): no narration loaded (vo.js)`);
    if (!window.VO[id]) fail(`MG.voDur: unknown line "${id}". Lines: ${Object.keys(window.VO).join(", ")}`);
    return window.VO[id].dur;
  }
  const hasVO = (id) => !!(window.VO && (id == null || window.VO[id]));
  function track(file, at, o = {}) {
    if (num(at, "MG.track time") < 0) fail(`MG.track("${file}"): negative time`);
    st.cues.push({ file: String(file), at, gain: o.gain ?? 0.5 });
  }

  /* ---------------------------------------------------------------- scenes */
  function scene(name, start, dur, build, o = {}) {
    need();
    num(start, `scene "${name}" start`); num(dur, `scene "${name}" dur`);
    if (dur <= 0) fail(`scene "${name}" has no length`);
    const el = h("section.scene", { "data-scene": name, class: "bg-" + (o.bg || st.bg) });
    const cam = h("div.cam");
    el.appendChild(cam);
    if (o.cls) String(o.cls).split(/\s+/).forEach((c) => c && el.classList.add(c));
    el.style.visibility = "hidden";
    st.stage.insertBefore(el, st.stage.querySelector(":scope > .grain"));
    const S = {
      name, start, dur, end: start + dur, el, cam, tl,
      at: (t = 0) => start + t,
      $: (sel) => el.querySelector(sel), $$: (sel) => [...el.querySelectorAll(sel)],
      add: (...nodes) => { nodes.flat().forEach((n) => cam.appendChild(typeof n === "string" ? h("div", { html: n }) : n)); return nodes[0]; },
      from: (t, v, at = 0) => tl.from(T(t, el), v, start + at),
      to: (t, v, at = 0) => tl.to(T(t, el), v, start + at),
      fromTo: (t, a, b, at = 0) => tl.fromTo(T(t, el), a, { immediateRender: false, ...b }, start + at),
      set: (t, v, at = 0) => tl.set(T(t, el), v, start + at),
      rise: (t, at = 0, opt) => rise(T(t, el), start + at, opt),
      pop: (t, at = 0, opt) => pop(T(t, el), start + at, opt),
      out: (t, at = 0, opt) => out(T(t, el), start + at, opt),
      reveal: (t, at = 0, opt) => reveal(typeof t === "string" ? T(t, el)[0] : t, start + at, opt),
      type: (t, text, at = 0, opt) => type(typeof t === "string" ? T(t, el)[0] : t, text, start + at, opt) - start,
      count: (t, to, at = 0, d = 1.2, opt) => count(typeof t === "string" ? T(t, el)[0] : t, to, start + at, d, opt),
      track: (file, at = 0, opt) => track(file, start + at, opt),
      push: (p = {}) => tl.fromTo(cam, { scale: p.from ?? 1 }, { scale: p.to ?? 1.06, duration: p.dur ?? dur, ease: p.ease || "none", transformOrigin: p.origin || "50% 50%", immediateRender: false }, start + (p.t ?? 0)),
      punch: (p = {}) => {
        const at = start + num(p.t ?? 0, "punch t"), d = p.dur ?? 0.6, hold = p.hold ?? 1.2;
        tl.set(cam, { transformOrigin: `${p.x ?? 50}% ${p.y ?? 50}%` }, at);
        tl.to(cam, { scale: p.scale ?? 1.35, duration: d, ease: "power3.inOut" }, at);
        if (p.back !== false) tl.to(cam, { scale: 1, duration: d, ease: "power3.inOut" }, at + d + hold);
      },
      cursor: (pts, o2 = {}) => {
        const c = h("div.cursor", { html: '<svg viewBox="0 0 24 24"><path d="M4 2l16 9.5-7 1.6-3.4 6.9z" fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>' + (o2.tag ? `<span class="tag">${o2.tag}</span>` : "") });
        el.appendChild(c);
        const pos = (p) => ({ left: p[0] + "%", top: p[1] + "%" });
        gsap.set(c, { ...pos(pts[0]), opacity: 0 });
        tl.to(c, { opacity: 1, duration: 0.25 }, start + pts[0][2]);
        for (let i = 1; i < pts.length; i++) tl.to(c, { ...pos(pts[i]), duration: Math.max(0.15, pts[i][2] - pts[i - 1][2]), ease: "power2.inOut" }, start + pts[i - 1][2]);
        for (const ct of o2.clicks || []) {
          tl.to(c, { scale: 0.82, duration: 0.08, ease: "power1.in" }, start + ct).to(c, { scale: 1, duration: 0.14, ease: "power1.out" });
          const ring = h("div.click-ring"); c.appendChild(ring);
          tl.fromTo(ring, { scale: 0.2, opacity: 0.9 }, { scale: 1.6, opacity: 0, duration: 0.45, ease: "power2.out", immediateRender: false }, start + ct);
        }
        return c;
      },
    };
    st.scenes.push({ name, start, dur, el });
    if (build) build(S);
    return S;
  }

  // Transition from scene A into scene B over d seconds, starting at B.start (= A.end - d).
  function transition(A, B, type, d) {
    if (type === "cut" || d <= 0) return;
    const t0 = B.start, I = { immediateRender: false, duration: d, ease: "power3.inOut" };
    if (type === "fade") tl.fromTo(B.el, { opacity: 0 }, { ...I, opacity: 1, ease: "power1.inOut" }, t0);
    else if (type === "slide") {
      tl.fromTo(B.el, { xPercent: 100 }, { ...I, xPercent: 0 }, t0);
      tl.fromTo(A.el, { xPercent: 0, opacity: 1 }, { ...I, xPercent: -35, opacity: 0.2 }, t0);
    } else if (type === "up") {
      tl.fromTo(B.el, { yPercent: 100 }, { ...I, yPercent: 0 }, t0);
      tl.fromTo(A.el, { yPercent: 0, opacity: 1 }, { ...I, yPercent: -30, opacity: 0.2 }, t0);
    } else if (type === "zoom") {
      tl.fromTo(A.el, { scale: 1, opacity: 1 }, { ...I, scale: 1.14, opacity: 0 }, t0);
      tl.fromTo(B.el, { scale: 0.9, opacity: 0 }, { ...I, scale: 1, opacity: 1 }, t0);
    } else if (type === "blur") {
      tl.fromTo(A.el, { filter: "blur(0px)", opacity: 1 }, { ...I, filter: "blur(28px)", opacity: 0 }, t0);
      tl.fromTo(B.el, { filter: "blur(28px)", opacity: 0 }, { ...I, filter: "blur(0px)", opacity: 1 }, t0);
    } else if (type === "wipe") tl.fromTo(B.el, { clipPath: "inset(0% 0% 0% 100%)" }, { ...I, clipPath: "inset(0% 0% 0% 0%)" }, t0);
    else fail(`unknown transition "${type}" (cut, fade, slide, up, zoom, blur, wipe)`);
  }

  // plan: [{ name, dur, bg, build(S), tx, txDur, vo: [id, offset] }]. tx/txDur = the transition OUT of the item.
  function sequence(plan, o = {}) {
    need();
    if (!Array.isArray(plan) || !plan.length) fail("MG.sequence needs a non-empty array");
    const defTx = o.tx || "fade", defD = o.txDur ?? 0.6;
    let t = o.start ?? 0;
    const built = [];
    plan.forEach((it, i) => {
      const last = i === plan.length - 1;
      const tx = last ? "cut" : it.tx || defTx;
      const d = tx === "cut" ? 0 : it.txDur ?? defD;
      let dur = it.dur ?? 3;
      let voAt = null;
      if (it.vo) {
        const [id, off = 0.3] = Array.isArray(it.vo) ? it.vo : [it.vo];
        dur = Math.max(dur, off + voDur(id) + 0.5 + d);
        voAt = [id, off];
      }
      it.start = t; it.dur = dur; it.end = t + dur; it._txAt = it.end - d; it._tx = tx; it._txDur = d;
      it.S = scene(it.name || `scene${i + 1}`, t, dur, it.build, { bg: it.bg, cls: it.cls });
      if (voAt) vo(voAt[0], t + voAt[1], { gain: it.voGain ?? 1 });
      built.push(it);
      t = it._txAt;
    });
    for (let i = 1; i < built.length; i++) transition(built[i - 1].S, built[i].S, built[i - 1]._tx, built[i - 1]._txDur);
    return built;
  }

  function end(t) { st.end = num(t, "MG.end"); }

  function random(seed = 1) {
    let s = (Math.abs(Math.floor(seed)) % 2147483646) + 1;
    return () => { s = (s * 16807) % 2147483647; return (s - 1) / 2147483646; };
  }

  /* ---------------------------------------------------------------- renderer interface */
  function duration() {
    if (st.finalDur != null) return st.finalDur;
    const ends = st.scenes.map((s) => s.end ?? s.start + s.dur);
    return st.end ?? Math.max(0.1, ...ends);
  }
  function seek(t) {
    const D = duration();
    t = Math.max(0, Math.min(t, D - 1e-4));
    for (const s of st.scenes) s.el.style.visibility = t >= s.start && t < s.start + s.dur ? "visible" : "hidden";
    tl.seek(t, false);
  }
  function settle() {
    return new Promise((res) => (document.readyState === "complete" ? res() : window.addEventListener("load", res, { once: true })));
  }
  const ready = (async () => {
    await settle();
    if (!st.inited) fail("the film never called MG.init({ width, height })");
    if (!st.scenes.length) fail("the film has no scenes (MG.scene or MG.sequence)");
    const fams = ['400 1em "Inter"', '700 1em "Inter"', '800 1em "Brand"', '500 1em "Brand"'];
    await Promise.all(fams.map((f) => document.fonts.load(f).catch(() => null)));
    await document.fonts.ready;
    const imgs = [...document.images];
    const broken = [];
    await Promise.all(imgs.map((im) => (im.complete ? Promise.resolve() : new Promise((r) => { im.onload = im.onerror = r; }))
      .then(() => { if (!im.naturalWidth && !/\.svg($|\?)/i.test(im.src)) broken.push(im.getAttribute("src")); })));
    if (broken.length) fail("images did not load: " + broken.join(", "));
    for (const im of imgs) { try { await im.decode(); } catch (e) { /* svg in some builds */ } }
    for (const c of st.cues) if (c.at >= duration()) console.warn(`mg.js: sound ${c.file} at ${c.at.toFixed(2)} s starts after the film ends`);
    st.finalDur = duration();
    seek(0);
    return true;
  })();
  ready.catch(() => {});

  window.__mg = {
    ready,
    get size() { return st.inited ? [st.W, st.H] : null; },
    get duration() { return duration(); },
    scenes: () => st.scenes.map((s) => ({ name: s.name, start: s.start, dur: s.dur })),
    seek,
    audio: () => st.cues.map((c) => ({ file: c.file, at: c.at, gain: c.gain })),
  };
  window.MG = { init, scene, sequence, vo, voDur, hasVO, track, end, h, words, reveal, type, count, random, rise, pop, out, tl, gsap,
    get u() { return st.u; }, get W() { return st.W; }, get H() { return st.H; }, get duration() { return duration(); } };
})();
