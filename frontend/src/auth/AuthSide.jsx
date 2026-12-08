import { useEffect, useMemo, useRef, useState } from "react";
import { PlatformLogo } from "../components/Logos.jsx";

const reduced = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const STEP_MS = 5200;
const TARGET = 12480;
const CHANNELS = [["linkedin", "LinkedIn"], ["instagram", "Instagram"], ["twitter", "X"], ["whatsapp", "WhatsApp"]];
const DOT_COLORS = ["#7dd3fc", "#ffffff", "#93c5fd", "#fbbf24"];

export const LogoMark = ({ size = 26 }) => (
  <svg viewBox="0 0 24 24" width={size} height={size}>
    <path d="M3 10.5v3a1 1 0 0 0 1 1h2.5l5.5 4V5.5l-5.5 4H4a1 1 0 0 0-1 1zM15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

/* The three-step story that loops (write it, swipe it, post it). Purely decorative. */
function Story({ storyRef }) {
  const [step, setStep] = useState(1);
  const [views, setViews] = useState(0);

  useEffect(() => {
    if (reduced()) { setStep(3); setViews(TARGET); return undefined; }
    const id = setInterval(() => {
      if (document.hidden) return; // nothing to animate in another tab
      setStep((s) => (s % 3) + 1);
    }, STEP_MS);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    if (reduced()) return undefined;
    if (step !== 3) { setViews(0); return undefined; }
    let raf = 0;
    setViews(0);
    const start = setTimeout(() => { // after "POSTING NOW" has shown for a moment
      const t0 = performance.now();
      const tick = (now) => {
        const p = Math.min(1, (now - t0) / 2200);
        setViews(Math.round(TARGET * (1 - (1 - p) ** 3)));
        if (p < 1) raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    }, 1500);
    return () => { clearTimeout(start); cancelAnimationFrame(raf); };
  }, [step]);

  return (
    <div className="auth-demo story" id="auth-story" data-step={step} aria-hidden="true" ref={storyRef}>
      <div className="story-head">
        <span className="story-num"><i className="n1">01</i><i className="n2">02</i><i className="n3">03</i></span>
        <span className="story-titles"><b className="t1">We write it.</b><b className="t2">Swipe your feed.</b><b className="t3">We post it.</b></span>
        <span className="story-dots"><i /><i /><i /></span>
      </div>
      <div className="story-stage">
        <div className="scene s1">
          <div className="demo-head"><span className="demo-dot" /><span className="demo-bar b1" /><span className="demo-bar b2" /><span className="demo-live">Drafting</span></div>
          <div className="demo-media"><span className="demo-sheen" />
            <svg viewBox="0 0 200 60" preserveAspectRatio="none" fill="none"><path className="demo-spark" d="M0 48 C20 44 28 20 50 28 S80 52 100 34 S140 6 160 20 S190 30 200 12" pathLength="100" /></svg>
          </div>
          <div className="demo-lines"><span className="demo-bar l1" /><span className="demo-bar l2" /><span className="demo-bar l3" /></div>
        </div>
        <div className="scene s2">
          <div className="sw-stack">
            <span className="sw-card c3" /><span className="sw-card c2" />
            <span className="sw-card c1"><i className="sw-img" /><i className="sw-line" /><i className="sw-line short" /></span>
          </div>
          <span className="sw-keep"><span className="sw-tick">✓</span>Kept · posting soon</span>
        </div>
        <div className="scene s3">
          <div className="post-panel">
            <span className="post-pill"><span className="pp-now"><i className="pp-dot" />POSTING NOW</span><span className="pp-done"><i className="pp-dot ok" />POSTED</span></span>
            <span className="post-views"><b id="story-views">{views.toLocaleString("en-US")}</b> views</span>
            <span className="post-bar"><i /></span>
            <span className="post-note">EXAMPLE · EVERY NETWORK, ON TIME</span>
          </div>
        </div>
      </div>
      <div className="story-sub"><span className="u1">RESEARCH · WRITE · DESIGN</span><span className="u2">TURN · RIGHT TO KEEP</span><span className="u3">LINKEDIN · INSTAGRAM · X · WHATSAPP</span></div>
    </div>
  );
}

/* Big channel pills scroll right to left along the bottom of the blue panel. Two identical halves: seamless at -50%. */
function Marquee() {
  const pills = [];
  for (let copy = 0; copy < 2; copy += 1) {
    for (let i = 0; i < CHANNELS.length * 2; i += 1) {
      const [key, name] = CHANNELS[i % CHANNELS.length];
      pills.push(
        <span className="mq-pill" data-k={key} key={`${copy}-${i}`}>
          <span className="mq-badge"><PlatformLogo platform={key} /></span>
          <span className="mq-name">{name}</span>
        </span>,
      );
    }
  }
  return <div className="mq-layer" aria-hidden="true"><div className="mq-track">{pills}</div></div>;
}

export default function AuthSide() {
  const sideRef = useRef(null);
  const fxRef = useRef(null);
  const storyRef = useRef(null);
  const dots = useMemo(() => (reduced() ? [] : Array.from({ length: 16 }, (_, i) => ({
    left: `${Math.round(Math.random() * 96)}%`,
    top: `${Math.round(Math.random() * 96)}%`,
    "--s": `${(3 + Math.random() * 4).toFixed(1)}px`,
    "--d": `${(7 + Math.random() * 8).toFixed(1)}s`,
    "--x": `${Math.round(Math.random() * 60 - 30)}px`,
    background: DOT_COLORS[i % DOT_COLORS.length],
    animationDelay: `-${(Math.random() * 12).toFixed(1)}s`,
  }))), []);

  // the story card leans toward the pointer
  useEffect(() => {
    const side = sideRef.current, story = storyRef.current, fx = fxRef.current;
    if (!side || !story || !fx || reduced()) return undefined;
    const move = (e) => {
      const r = side.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
      story.style.setProperty("--ry", `${(x * 10).toFixed(2)}deg`);
      story.style.setProperty("--rx", `${(-y * 8).toFixed(2)}deg`);
      fx.style.setProperty("--px", `${(x * -14).toFixed(1)}px`);
      fx.style.setProperty("--py", `${(y * -14).toFixed(1)}px`);
    };
    const leave = () => {
      story.style.setProperty("--ry", "0deg"); story.style.setProperty("--rx", "0deg");
      fx.style.setProperty("--px", "0px"); fx.style.setProperty("--py", "0px");
    };
    side.addEventListener("pointermove", move);
    side.addEventListener("pointerleave", leave);
    return () => { side.removeEventListener("pointermove", move); side.removeEventListener("pointerleave", leave); };
  }, []);

  return (
    <aside className="auth-side" aria-hidden="true" ref={sideRef}>
      <div className="auth-fx" ref={fxRef}>
        <svg viewBox="0 0 800 1000" preserveAspectRatio="xMidYMid slice" fill="none" strokeLinecap="round" strokeLinejoin="round">
          <g className="fx-lines" stroke="rgba(255,255,255,.16)" strokeWidth="1.5">
            <path d="M40 180 H180 V90 H330" /><path d="M760 140 H640 V260 H520" /><path d="M60 520 H150 V620 H300" />
            <path d="M740 560 H650 V470 H560 V380" /><path d="M120 860 H260 V780" /><path d="M700 820 H600 V900 H470" />
          </g>
          <g className="fx-glow" stroke="#7dd3fc" strokeWidth="2.5">
            <path className="fx-run r1" d="M40 180 H180 V90 H330" pathLength="100" /><path className="fx-run r2" d="M760 140 H640 V260 H520" pathLength="100" />
            <path className="fx-run r3" d="M60 520 H150 V620 H300" pathLength="100" /><path className="fx-run r4" d="M740 560 H650 V470 H560 V380" pathLength="100" />
            <path className="fx-run r5" d="M120 860 H260 V780" pathLength="100" /><path className="fx-run r6" d="M700 820 H600 V900 H470" pathLength="100" />
          </g>
          <g className="fx-corners" stroke="rgba(255,255,255,.28)" strokeWidth="1.5">
            <path d="M120 300 V270 H150" /><path d="M690 330 V300 H660" /><path d="M90 700 V730 H120" /><path d="M700 720 V750 H670" />
          </g>
          <g className="fx-stars" fill="#fff">
            <path className="s1" d="M200 420 l3 9 9 3 -9 3 -3 9 -3 -9 -9 -3 9 -3z" /><path className="s2" d="M590 200 l2.5 7 7 2.5 -7 2.5 -2.5 7 -2.5 -7 -7 -2.5 7 -2.5z" />
            <path className="s3" d="M90 380 l2 6 6 2 -6 2 -2 6 -2 -6 -6 -2 6 -2z" /><path className="s4" d="M710 640 l3 9 9 3 -9 3 -3 9 -3 -9 -9 -3 9 -3z" />
            <path className="s5" d="M420 90 l2 6 6 2 -6 2 -2 6 -2 -6 -6 -2 6 -2z" /><path className="s6" d="M330 940 l2.5 7 7 2.5 -7 2.5 -2.5 7 -2.5 -7 -7 -2.5 7 -2.5z" />
          </g>
        </svg>
        <span className="fx-orb" />
        {dots.map((style, i) => <span className="fx-dot" style={style} key={i} />)}
      </div>
      <div className="auth-brand">
        <span className="auth-logo" aria-hidden="true"><LogoMark /></span>
        <span>Social Post <em>Studio</em></span>
      </div>
      <div className="auth-pitch">
        <p className="auth-eyebrow">One idea, every network</p>
        <h2>Research it, write it, <em>design it, post it.</em></h2>
        <p>One idea becomes a ready-to-publish post for every network you use.</p>
        <div className="auth-stats">
          <div><b>4</b><span>networks</span></div>
          <div><b>1 brief</b><span>every channel</span></div>
          <div><b>You</b><span>approve first</span></div>
        </div>
      </div>
      <Story storyRef={storyRef} />
      <Marquee />
    </aside>
  );
}
