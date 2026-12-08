import { useEffect, useRef, useState } from "react";

const LEN = 6;

/* Six code boxes: typing moves forward, Backspace moves back, arrows move, and pasting (or the phone's
   "fill code") spreads the digits over the boxes. To clear it, give it a new `key`. */
export default function OtpInput({ label, onChange, onComplete, invalid = false, autoFocus = false }) {
  const [digits, setDigits] = useState(() => Array(LEN).fill(""));
  const refs = useRef([]);

  useEffect(() => { if (autoFocus) refs.current[0]?.focus(); }, [autoFocus]);

  const commit = (next, focusAt) => {
    setDigits(next);
    onChange?.(next.join(""));
    if (focusAt !== undefined) refs.current[Math.min(focusAt, LEN - 1)]?.focus();
    if (next.every(Boolean)) onComplete?.(next.join(""));
  };

  const spread = (text, from) => {
    const clean = text.replace(/\D/g, "");
    if (!clean) return;
    const start = clean.length >= LEN ? 0 : from;
    const next = start === 0 ? Array(LEN).fill("") : [...digits];
    [...clean].slice(0, LEN - start).forEach((d, i) => { next[start + i] = d; });
    commit(next, next.filter(Boolean).length);
  };

  const onInput = (i, value) => {
    const clean = value.replace(/\D/g, "");
    if (clean.length > 1) { spread(clean, i); return; } // autofill or pasted into one box
    const next = [...digits];
    next[i] = clean;
    commit(next, clean && i < LEN - 1 ? i + 1 : undefined);
  };

  const onKeyDown = (i, e) => {
    if (e.key === "Backspace" && !digits[i] && i > 0) {
      e.preventDefault();
      const next = [...digits];
      next[i - 1] = "";
      commit(next, i - 1);
    } else if (e.key === "ArrowLeft" && i > 0) { e.preventDefault(); refs.current[i - 1]?.focus(); }
    else if (e.key === "ArrowRight" && i < LEN - 1) { e.preventDefault(); refs.current[i + 1]?.focus(); }
  };

  const onPaste = (i, e) => {
    const text = e.clipboardData?.getData("text") || "";
    if (!text.replace(/\D/g, "")) return;
    e.preventDefault();
    spread(text, i);
  };

  const box = (i) => (
    <input key={i} ref={(el) => { refs.current[i] = el; }} className={`otp-box${digits[i] ? " filled" : ""}`}
      inputMode="numeric" autoComplete={i === 0 ? "one-time-code" : "off"} maxLength={i === 0 ? 6 : 1}
      aria-label={`Digit ${i + 1}`} value={digits[i]}
      onFocus={(e) => e.target.select()} onChange={(e) => onInput(i, e.target.value)}
      onKeyDown={(e) => onKeyDown(i, e)} onPaste={(e) => onPaste(i, e)} />
  );

  return (
    <div className={`otp${invalid ? " invalid" : ""}`} role="group" aria-label={label}>
      {[0, 1, 2].map(box)}
      <span className="otp-gap" aria-hidden="true">-</span>
      {[3, 4, 5].map(box)}
    </div>
  );
}
