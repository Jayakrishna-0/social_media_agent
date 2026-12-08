import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { useToast } from "../components/Toast.jsx";
import AuthSide, { LogoMark } from "./AuthSide.jsx";
import OtpInput from "./OtpInput.jsx";

/* "send a new code (60s)" countdown */
function useCooldown() {
  const [left, setLeft] = useState(0);
  const timer = useRef(0);
  const start = (seconds) => {
    clearInterval(timer.current);
    setLeft(seconds);
    timer.current = setInterval(() => setLeft((s) => { if (s <= 1) clearInterval(timer.current); return Math.max(0, s - 1); }), 1000);
  };
  const stop = () => { clearInterval(timer.current); setLeft(0); };
  useEffect(() => () => clearInterval(timer.current), []);
  return [left, start, stop];
}

const ShowPassword = ({ checked, onChange, plural }) => (
  <label className="check show-pass-row">
    <input type="checkbox" className="show-pass" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {plural ? "Show passwords" : "Show password"}
  </label>
);

const AuthIcon = ({ children }) => <div className="auth-icon" aria-hidden="true">{children}</div>;

/* Segmented progress for the multi-step flows (sign up, reset); plain log in has none. */
function Steps({ at, labels }) {
  if (!at) return <div className="auth-steps" role="progressbar" hidden />;
  const text = `Step ${at} of ${labels.length}`;
  return (
    <div className="auth-steps" role="progressbar" aria-valuemin="1" aria-valuemax={labels.length} aria-valuenow={at} aria-label={`${text}: ${labels[at - 1]}`}>
      {labels.map((l, i) => <span key={l} className={`seg${i + 1 < at ? " done" : i + 1 === at ? " active" : ""}`}><i /></span>)}
      <small>{`${text} · ${labels[at - 1]}`}</small>
    </div>
  );
}

/* The log in / sign up / verify / reset page, shown while nobody is logged in. */
export default function AuthPage({ onAuthed, onAdminKey }) {
  const toast = useToast();
  const [mode, setMode] = useState("login"); // login | signup | verify | reset
  const signup = mode === "signup";

  // log in / sign up
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPass, setShowPass] = useState(false);
  const [loginError, setLoginError] = useState("");
  const [badPassword, setBadPassword] = useState(false);
  const [busy, setBusy] = useState(false);

  // verify
  const [verifyEmail, setVerifyEmail] = useState("");
  const [verifyText, setVerifyText] = useState("");
  const [code, setCode] = useState("");
  const [otpKey, setOtpKey] = useState(0);
  const [otpBad, setOtpBad] = useState(false);
  const [verifyError, setVerifyError] = useState("");
  const [verifyLeft, startVerifyCooldown, stopVerifyCooldown] = useCooldown();

  // reset
  const [resetEmail, setResetEmail] = useState(""); // set once the code was sent (step 2)
  const [resetInput, setResetInput] = useState("");
  const [resetCode, setResetCode] = useState("");
  const [resetKey, setResetKey] = useState(0);
  const [resetBad, setResetBad] = useState(false);
  const [newPass, setNewPass] = useState("");
  const [newPass2, setNewPass2] = useState("");
  const [showNew, setShowNew] = useState(false);
  const [resetError, setResetError] = useState("");
  const [resetLeft, startResetCooldown, stopResetCooldown] = useCooldown();
  const resetStep2 = mode === "reset" && Boolean(resetEmail);

  const card = useRef(null);
  const main = useRef(null);
  const emailRef = useRef(null);

  // The page never scrolls: when the card is taller than the window it is scaled down to fit.
  const fit = () => {
    const c = card.current, m = main.current;
    if (!c || !m) return;
    c.style.zoom = 1;
    const pad = getComputedStyle(m);
    const room = m.clientHeight - parseFloat(pad.paddingTop) - parseFloat(pad.paddingBottom);
    c.style.zoom = c.offsetHeight > room ? Math.max(0.5, room / c.offsetHeight) : 1;
  };
  useLayoutEffect(fit); // after every render: the form changes height (errors, steps, sign up)
  useEffect(() => {
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, []);
  useEffect(() => { if (mode === "login" || mode === "signup") emailRef.current?.focus(); }, [mode]);

  // ripple where a main button is pressed
  const ripple = (e) => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const btn = e.target.closest?.(".btn-primary");
    if (!btn || btn.disabled) return;
    const r = btn.getBoundingClientRect(), size = Math.max(r.width, r.height) * 2;
    const ring = document.createElement("span");
    ring.className = "btn-ripple";
    ring.style.cssText = `width:${size}px;height:${size}px;left:${e.clientX - r.left - size / 2}px;top:${e.clientY - r.top - size / 2}px`;
    btn.appendChild(ring);
    setTimeout(() => ring.remove(), 650);
  };

  const switchMode = (next) => { setMode(next); setLoginError(""); setBadPassword(false); };

  const showVerify = (addr, message) => {
    setVerifyEmail(addr);
    setVerifyText(message || "");
    setVerifyError("");
    setCode("");
    setOtpBad(false);
    setOtpKey((k) => k + 1);
    startVerifyCooldown(60);
    setMode("verify");
  };

  const submitLogin = async (e) => {
    e.preventDefault();
    if (!email.trim() || !password) { setLoginError("Enter your email and password."); return; }
    if (signup && password.length < 8) { setLoginError("Use at least 8 characters for the password."); return; }
    setBusy(true);
    try {
      const result = await api(signup ? "/api/auth/signup" : "/api/auth/login", { method: "POST", json: { email: email.trim(), password } });
      setPassword("");
      if (result?.verification_required) { showVerify(result.email, result.detail); return; }
      await onAuthed(signup ? "Account created" : "Logged in");
    } catch (err) {
      if (err.body?.verification_required) { // right password, email not verified yet
        setPassword("");
        showVerify(err.body.email, err.message);
        return;
      }
      setLoginError(err.message);
      if (!signup && err.status === 401) setBadPassword(true);
    } finally {
      setBusy(false);
    }
  };

  const submitVerify = async (e) => {
    e.preventDefault();
    if (busy) return;
    if (code.length !== 6) { setVerifyError("Enter all 6 digits from the email."); return; }
    setBusy(true);
    try {
      await api("/api/auth/verify", { method: "POST", json: { email: verifyEmail, code } });
      stopVerifyCooldown();
      await onAuthed("Email verified. Welcome!");
    } catch (err) {
      setVerifyError(err.message);
      setOtpBad(true);
      setCode("");
      setOtpKey((k) => k + 1);
    } finally {
      setBusy(false);
    }
  };

  const resendVerify = async () => {
    try {
      await api("/api/auth/resend", { method: "POST", json: { email: verifyEmail } });
      setVerifyError("");
      setOtpBad(false);
      setCode("");
      setOtpKey((k) => k + 1);
      toast("A new code is on its way");
      startVerifyCooldown(60);
    } catch (err) {
      setVerifyError(err.message);
      const wait = /Wait (\d+) seconds/.exec(err.message);
      if (wait) startVerifyCooldown(+wait[1]);
    }
  };

  const openReset = () => {
    setResetEmail("");
    setResetInput(email.trim());
    setResetError("");
    setMode("reset");
  };

  const closeReset = () => {
    stopResetCooldown();
    setResetEmail("");
    setShowNew(false);
    switchMode("login");
  };

  const goResetCode = (addr) => {
    setResetEmail(addr);
    setResetError("");
    setNewPass(""); setNewPass2("");
    setResetCode(""); setResetBad(false);
    setResetKey((k) => k + 1);
    startResetCooldown(60);
  };

  const submitReset = async (e) => {
    e.preventDefault();
    if (busy) return;
    if (!resetEmail) { // step 1: send the code
      const addr = resetInput.trim();
      if (!addr || !addr.includes("@")) { setResetError("Enter the email you signed up with."); return; }
      setBusy(true);
      try {
        await api("/api/auth/forgot", { method: "POST", json: { email: addr } });
        goResetCode(addr);
      } catch (err) { setResetError(err.message); } finally { setBusy(false); }
      return;
    }
    // step 2: code + new password
    if (resetCode.length !== 6) { setResetError("Enter all 6 digits from the email."); return; }
    if (newPass.length < 8) { setResetError("Use at least 8 characters for the new password."); return; }
    if (newPass !== newPass2) { setResetError("The two passwords don't match."); return; }
    setBusy(true);
    try {
      await api("/api/auth/reset", { method: "POST", json: { email: resetEmail, code: resetCode, password: newPass } });
      stopResetCooldown();
      setResetEmail("");
      setShowNew(false);
      await onAuthed("Password changed. You're logged in.");
    } catch (err) {
      setResetError(err.message);
      if (err.status === 400) { setResetBad(true); setResetCode(""); setResetKey((k) => k + 1); } // wrong or expired code
    } finally {
      setBusy(false);
    }
  };

  const resendReset = async () => {
    try {
      await api("/api/auth/forgot", { method: "POST", json: { email: resetEmail } });
      setResetError("");
      setResetBad(false);
      setResetCode("");
      setResetKey((k) => k + 1);
      toast("A new code is on its way");
      startResetCooldown(60);
    } catch (err) {
      setResetError(err.message);
      const wait = /Wait (\d+) seconds/.exec(err.message);
      if (wait) startResetCooldown(+wait[1]);
    }
  };

  const steps = mode === "verify" ? { at: 2, labels: ["Account", "Verify email"] }
    : mode === "reset" ? { at: resetStep2 ? 2 : 1, labels: ["Your email", "New password"] }
      : signup ? { at: 1, labels: ["Account", "Verify email"] } : { at: 0, labels: [] };

  return (
    <div className="auth" id="auth-page">
      <AuthSide />
      <main className="auth-main" ref={main}>
        <div className="auth-card" ref={card} onPointerDown={ripple}>
          <Steps {...steps} />
          <div className="auth-brand auth-brand-mobile">
            <span className="auth-logo" aria-hidden="true"><LogoMark /></span>
            <span>Social Post <em>Studio</em></span>
          </div>

          {(mode === "login" || mode === "signup") && (
            <form id="login-form" noValidate onSubmit={submitLogin}>
              <div className="auth-tabs" role="tablist" aria-label="Sign in or sign up">
                <button type="button" role="tab" aria-selected={!signup} onClick={() => switchMode("login")}>Sign in</button>
                <button type="button" role="tab" aria-selected={signup} onClick={() => switchMode("signup")}>Sign up</button>
              </div>
              <h1 id="login-title">{signup ? <>Create <em>your account</em></> : <>Welcome <em>back</em></>}</h1>
              <p className="auth-sub" id="login-intro">
                {signup ? "Set up your workspace to start publishing across channels." : "Sign in to manage your research, drafts, and scheduled posts."}
              </p>
              {signup && (
                <div className="auth-note" id="signup-note">
                  <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M4 6.5h16a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1z" /><path d="M3.5 7.5l8.5 6 8.5-6" /></svg>
                  <p>A 6-digit verification code will be emailed to confirm your address.</p>
                </div>
              )}
              <div className="form-error login-banner" id="login-error" role="alert" hidden={!loginError}>{loginError}</div>
              <label className="field"><span>Email</span>
                <input type="email" id="login-email" ref={emailRef} autoComplete="username" required maxLength={254} placeholder="you@company.com"
                  value={email} onChange={(e) => setEmail(e.target.value)} />
                <small id="login-email-hint">{signup ? "We'll send your 6-digit confirmation code here." : "Use your work or team workspace email."}</small>
              </label>
              <div className="field">
                <div className="label-row">
                  <label htmlFor="login-password">Password</label>
                  {!signup && <button className="link-btn link-sm" type="button" id="login-forgot" onClick={openReset}>Forgot password?</button>}
                </div>
                <input type={showPass ? "text" : "password"} id="login-password" autoComplete={signup ? "new-password" : "current-password"} required minLength={8} maxLength={256}
                  placeholder={signup ? "At least 8 characters" : "Enter your password"} aria-invalid={badPassword || undefined}
                  value={password} onChange={(e) => { setPassword(e.target.value); setBadPassword(false); }} />
                {signup && <small id="login-password-hint">Use 8 or more characters with a mix of letters and numbers.</small>}
                <ShowPassword checked={showPass} onChange={setShowPass} />
              </div>
              <button className="btn btn-primary btn-lg auth-submit" type="submit" id="login-submit" disabled={busy}>{signup ? "Create account" : "Log in"}</button>
              <div className="auth-foot">
                <p className="login-switch">
                  <span>{signup ? "Already have an account?" : "New here?"}</span>{" "}
                  <button className="link-btn" type="button" id="login-switch" onClick={() => switchMode(signup ? "login" : "signup")}>{signup ? "Log in" : "Create an account"}</button>
                </p>
                <p className="login-switch login-admin"><button className="link-btn" type="button" id="login-use-key" onClick={onAdminKey}>Admin: use the API key</button></p>
              </div>
            </form>
          )}

          {mode === "reset" && (
            <form id="reset-form" noValidate onSubmit={submitReset}>
              <AuthIcon>
                <svg viewBox="0 0 24 24" width="26" height="26"><rect x="5" y="10.5" width="14" height="10" rx="2.2" fill="none" stroke="currentColor" strokeWidth="1.8" /><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" /><circle cx="12" cy="15.5" r="1.4" fill="currentColor" /></svg>
              </AuthIcon>
              <h1 id="reset-title">{resetStep2 ? <>Choose <em>a new password</em></> : <>Reset <em>your password</em></>}</h1>
              <p className="auth-sub" id="reset-text">
                {resetStep2 ? `If ${resetEmail} has an account, we sent it a 6-digit code. Enter it and your new password.`
                  : "Enter your workspace email and we'll send a 6-digit code to reset your password."}
              </p>
              {!resetStep2 && (
                <div id="reset-step-email">
                  <label className="field"><span>Email</span>
                    <input type="email" id="reset-email" autoFocus autoComplete="username" maxLength={254} placeholder="you@company.com" aria-describedby="reset-email-hint"
                      value={resetInput} onChange={(e) => setResetInput(e.target.value)} />
                    <small className="field-hint" id="reset-email-hint">We'll send a 6-digit verification code if an account exists.</small>
                  </label>
                </div>
              )}
              {resetStep2 && (
                <div id="reset-step-code">
                  <span className="field-label">6-digit reset code</span>
                  <OtpInput key={resetKey} label="6-digit reset code" invalid={resetBad} autoFocus onChange={setResetCode}
                    onComplete={() => document.getElementById("reset-password")?.focus()} />
                  <div className="field">
                    <label htmlFor="reset-password" className="field-label">New password</label>
                    <input type={showNew ? "text" : "password"} id="reset-password" autoComplete="new-password" minLength={8} maxLength={256} placeholder="At least 8 characters"
                      value={newPass} onChange={(e) => setNewPass(e.target.value)} />
                    <small className="field-hint">Use 8 or more characters with a mix of letters and numbers.</small>
                  </div>
                  <div className="field">
                    <label htmlFor="reset-password2" className="field-label">Confirm new password</label>
                    <input type={showNew ? "text" : "password"} id="reset-password2" autoComplete="new-password" minLength={8} maxLength={256} placeholder="Re-enter your new password"
                      value={newPass2} onChange={(e) => setNewPass2(e.target.value)} />
                    <small className="field-hint">Must match your new password above.</small>
                    <ShowPassword checked={showNew} onChange={setShowNew} plural />
                  </div>
                </div>
              )}
              <div className="form-error" id="reset-error" role="alert" hidden={!resetError}>{resetError}</div>
              <button className="btn btn-primary btn-lg auth-submit" type="submit" id="reset-submit" disabled={busy}>
                {resetStep2 ? (busy ? "Saving…" : "Save new password") : "Send code"}
              </button>
              <div className="auth-foot">
                {resetStep2 && (
                  <p className="login-switch" id="reset-resend-row">
                    <span>Didn't get a code?</span>{" "}
                    <button className="link-btn" type="button" id="reset-resend" disabled={resetLeft > 0} onClick={resendReset}>
                      {resetLeft > 0 ? `send a new code (${resetLeft}s)` : "send a new code"}
                    </button>
                  </p>
                )}
                <p className="login-switch"><button className="link-btn link-back" type="button" id="reset-back" onClick={closeReset}>Back to log in</button></p>
              </div>
            </form>
          )}

          {mode === "verify" && (
            <form id="verify-form" noValidate onSubmit={submitVerify}>
              <AuthIcon>
                <svg viewBox="0 0 24 24" width="26" height="26"><path d="M4 6.5h16a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1z" fill="none" stroke="currentColor" strokeWidth="1.8" /><path d="M3.5 7.5l8.5 6 8.5-6" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" /></svg>
              </AuthIcon>
              <h1>Check <em>your email</em></h1>
              <p className="auth-sub" id="verify-text">
                {verifyText || <>We sent a 6-digit code to <strong>{verifyEmail}</strong></>}
              </p>
              <span className="field-label">Verification code</span>
              <OtpInput key={otpKey} label="6-digit verification code" invalid={otpBad} autoFocus onChange={setCode}
                onComplete={(c) => { setCode(c); setTimeout(() => document.getElementById("verify-submit")?.click(), 0); }} />
              <div className="form-error" id="verify-error" role="alert" hidden={!verifyError}>{verifyError}</div>
              <button className="btn btn-primary btn-lg auth-submit" type="submit" id="verify-submit" disabled={busy}>{busy ? "Verifying…" : "Verify email"}</button>
              <div className="auth-foot">
                <p className="login-switch">
                  <span>Didn't get it? Check spam, or</span>{" "}
                  <button className="link-btn" type="button" id="verify-resend" disabled={verifyLeft > 0} onClick={resendVerify}>
                    {verifyLeft > 0 ? `send a new code (${verifyLeft}s)` : "send a new code"}
                  </button>
                </p>
                <p className="login-switch"><button className="link-btn link-back" type="button" id="verify-back" onClick={() => { stopVerifyCooldown(); switchMode("login"); }}>Use a different email</button></p>
              </div>
            </form>
          )}
        </div>
      </main>
    </div>
  );
}
