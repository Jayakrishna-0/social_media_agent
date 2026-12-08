import { useEffect, useState } from "react";
import { Dialog } from "../components/Dialog.jsx";

/* Admin (owner) login with the server's API key. onSubmit(key, remember) throws an Error with a message when refused. */
export default function KeyDialog({ open, onClose, onSubmit }) {
  const [value, setValue] = useState("");
  const [remember, setRemember] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { if (open) { setValue(""); setError(""); } }, [open]);

  const submit = async (e) => {
    e.preventDefault();
    if (!value.trim()) return;
    try { await onSubmit(value.trim(), remember); } catch (err) { setError(err.message); }
  };

  return (
    <Dialog open={open} onClose={onClose} className="key-dialog" aria-labelledby="key-title" aria-describedby="key-desc">
      <form id="key-form" noValidate onSubmit={submit}>
        <div className="key-head">
          <span className="key-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><circle cx="8" cy="15" r="4" /><path d="M11 12l9-9M16 7l3 3M14 9l2 2" /></svg>
          </span>
          <div className="key-head-text">
            <h2 id="key-title">Log in with the API key</h2>
            <p id="key-desc">For workspace administrators signing in with a server key.</p>
          </div>
          <button className="key-close" type="button" aria-label="Close dialog" onClick={onClose}>
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg>
          </button>
        </div>
        <div className="key-body">
          <label className="field"><span>API key</span>
            <input type="password" id="key-input" autoFocus autoComplete="off" placeholder="Paste your API key" required
              aria-invalid={error ? "true" : undefined} value={value} onChange={(e) => { setValue(e.target.value); setError(""); }} />
          </label>
          <div className="key-error" id="key-error" role="alert" hidden={!error}>{error}</div>
          <label className="check"><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Remember on this device</label>
        </div>
        <div className="key-foot">
          <button className="btn btn-ghost" type="button" onClick={onClose}>Back</button>
          <button className="btn btn-primary" type="submit">Continue</button>
        </div>
      </form>
    </Dialog>
  );
}
