/* kit.js — saas-social-posts video kit (rebuilt 2026-12-01), on top of lib/mg.js (saas-launch-motion engine).
 * Load order: lib/gsap.min.js, lib/mg.js, kit.js (vo.js before lib/mg.js when there is narration).
 *
 * Scenes are hard cuts:   scene(name, start, dur, bg, fn)    bg: paper | white | dark | ink | brand | mesh
 * Timing:                 const T = plan([["title", 1.8], ["cap1", 1.2], ["demo1", 4.8, "l1"], ...])
 *                         -> T.demo1 = { start, dur }; an id as 3rd item stretches the scene to MG.voDur(id) + 0.5
 *                            and places the line with MG.vo(id, start + 0.3). T.total = the clip length.
 * Whole-scene cards:      titleCard(S, {kicker, text}), captionCard(S, text), endLine(S, {lead, tail}), lockup(S, {logo, name, url, cta})
 * Components (elements):  appWindow({app, icon, title, body}), promptBox({placeholder}), workflowSteps([{icon, label, detail}]),
 *                         chat([{who, name, icon, text, html}]), actionButton(label), confirmBubble(text), fileChip({icon, name, meta})
 * Animators (local t):    typePrompt(S, box, text, t) -> t done, runSteps(S, steps, t, gap) -> t done, playChat(S, chatEl, t, gap) -> t done,
 *                         press(S, el, t), punch(S, {t, scale, x, y, dur, hold})
 */
(function () {
  "use strict";
  if (!window.MG) throw new Error("kit.js: load lib/mg.js before kit.js");
  const h = MG.h;
  const asNodes = (b) => (b == null ? [] : typeof b === "string" ? [h("div", { html: b })] : Array.isArray(b) ? b : [b]);
  const iconImg = (name, cls = "") => (name ? h("img" + cls, { src: /[./]/.test(name) ? name : `icons/${name}.svg`, alt: "" }) : null);

  function scene(name, start, dur, bg, fn) {
    return MG.scene(name, start, dur, fn, { bg: bg || "paper", cls: "k-scene" });
  }

  function plan(items, o = {}) {
    const T = {};
    let t = o.start ?? 0;
    for (const [name, base, voId, voOffset = 0.3] of items) {
      let dur = base;
      if (voId) {
        if (!MG.hasVO(voId)) throw new Error(`kit.js plan: narration line "${voId}" not found (load vo.js before lib/mg.js)`);
        dur = Math.max(base, voOffset + MG.voDur(voId) + 0.5);
        MG.vo(voId, t + voOffset);
      }
      T[name] = { start: t, dur, end: t + dur };
      t += dur;
    }
    T.total = t;
    return T;
  }

  /* ------------------------------------------------------------ whole-scene cards */
  function titleCard(S, o = {}) {
    if (o.kicker) S.add(h("div.k-kicker", o.kicker));
    const hl = S.add(h("div.k-title", { html: o.text }));
    if (o.kicker) S.rise(".k-kicker", (o.t ?? 0) + 0.05, { y: 20 });
    S.reveal(hl, (o.t ?? 0) + 0.12, { stagger: 0.07 });
    return hl;
  }
  function captionCard(S, text, o = {}) {
    S.el.classList.add("k-caption-scene");
    const el = S.add(h("div.k-caption", { html: text }));
    const ws = MG.words(el);
    S.from(ws, { yPercent: 110, duration: 0.45, stagger: 0.05, ease: "power4.out" }, o.t ?? 0.05);
    return el;
  }
  function endLine(S, o = {}) {
    const box = S.add(h("div.k-endline", h("div.k-lead", { html: o.lead || "" }), h("div.k-tail", { html: o.tail || "" })));
    S.reveal(box.children[0], (o.t ?? 0) + 0.1);
    S.reveal(box.children[1], (o.t ?? 0) + 0.7);
    return box;
  }
  function lockup(S, o = {}) {
    const mark = o.logo ? h("img.k-logo", { src: o.logo, alt: o.name || "logo" }) : h("div.k-wordmark", o.name || "");
    S.add(mark);
    if (o.tagline) S.add(h("div.k-tagline", { html: o.tagline }));
    const row = h("div.actions");
    if (o.cta) row.appendChild(h("div.cta", o.cta, h("i", "→")));
    if (o.url) row.appendChild(h("div.k-url", o.url));
    if (row.children.length) S.add(row);
    const t = o.t ?? 0;
    S.from(mark, { scale: 0.86, opacity: 0, duration: 0.6, ease: "power3.out" }, t + 0.05);
    if (o.tagline) S.rise(".k-tagline", t + 0.35, { y: 24 });
    if (row.children.length) S.rise(row, t + 0.55, { y: 24 });
    return mark;
  }

  /* ------------------------------------------------------------ components */
  function appWindow(o = {}) {
    return h("div.k-win" + (o.cls ? "." + o.cls.split(" ").join(".") : ""), { style: o.w ? { width: o.w } : null },
      h("div.k-bar", h("i"), h("i"), h("i"),
        h("div.k-app", iconImg(o.icon), o.app ? h("b", o.app) : null, o.title ? h("span", o.title) : null),
        o.right ? h("div.k-right", { html: o.right }) : null),
      h("div.k-body", ...asNodes(o.body)));
  }
  function promptBox(o = {}) {
    return h("div.k-prompt", h("span.orb"), h("span.k-q", h("span.k-ph", o.placeholder || "Ask anything…")), h("div.k-send", h("b", "↑")));
  }
  function typePrompt(S, box, text, t = 0, o = {}) {
    const q = box.querySelector(".k-q");
    const ph = q.querySelector(".k-ph");
    const typed = h("span.k-typed");
    q.appendChild(typed);
    if (ph) S.set(ph, { display: "none" }, t);
    const done = S.type(typed, text, t, { cps: o.cps ?? 26 });
    press(S, box.querySelector(".k-send"), done + 0.25);
    return done + 0.4;
  }
  function press(S, el, t) {
    S.to(el, { scale: 0.88, duration: 0.09, ease: "power1.in" }, t);
    S.to(el, { scale: 1, duration: 0.16, ease: "power1.out" }, t + 0.09);
  }
  function workflowSteps(items) {
    return h("div.k-steps", items.map((it) => h("div.k-step",
      h("div.k-ic", iconImg(it.icon)),
      h("div.k-tx", h("b", it.label), it.detail ? h("span", it.detail) : null),
      h("div.k-state", h("i.k-ring"), h("i.k-done", "✓")))));
  }
  function runSteps(S, list, t = 0, gap = 0.7) {
    const steps = [...list.querySelectorAll(".k-step")];
    steps.forEach((st, i) => {
      const at = t + i * gap;
      S.from(st, { y: 24, opacity: 0, duration: 0.45 }, at);
      S.from(st.querySelector(".k-done"), { scale: 0, opacity: 0, duration: 0.35, ease: "back.out(2)" }, at + gap * 0.85);
      S.to(st.querySelector(".k-ring"), { opacity: 0, duration: 0.2 }, at + gap * 0.85);
      S.set(st, { attr: { class: "k-step k-ok" } }, at + gap * 0.85);
    });
    return t + steps.length * gap + 0.2;
  }
  function chat(msgs) {
    return h("div.k-chat", msgs.map((m) => h("div.k-msg" + (m.who === "me" ? ".k-me" : ""),
      m.who === "me" ? null : h("div.k-av", iconImg(m.icon) || h("span", (m.name || "?").slice(0, 1))),
      h("div.k-bub", m.name && m.who !== "me" ? h("b.k-name", m.name) : null, h("div", { html: m.html || "", text: m.html ? null : m.text })))));
  }
  function playChat(S, el, t = 0, gap = 1.1) {
    const ms = [...el.querySelectorAll(".k-msg")];
    ms.forEach((m, i) => S.from(m, { y: 30, opacity: 0, scale: 0.96, duration: 0.45, transformOrigin: m.classList.contains("k-me") ? "100% 100%" : "0% 100%" }, t + i * gap));
    return t + ms.length * gap;
  }
  const actionButton = (label, icon = "→") => h("div.k-action", h("span", label), h("i", icon));
  const confirmBubble = (text) => h("div.k-confirm", h("i", "✓"), h("span", { html: text }));
  const fileChip = (o = {}) => h("div.k-file", h("div.k-ic", iconImg(o.icon)), h("div", h("b", o.name || ""), o.meta ? h("span", o.meta) : null));
  const punch = (S, o) => S.punch(o);

  const K = { scene, plan, titleCard, captionCard, endLine, lockup, appWindow, promptBox, typePrompt, press, workflowSteps, runSteps,
    chat, playChat, actionButton, confirmBubble, fileChip, punch };
  window.K = K;
  Object.assign(window, K);
})();
