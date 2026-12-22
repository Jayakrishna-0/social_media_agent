import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

/* A modal built on <dialog>. `open` controls it; onClose fires on Esc, the backdrop and close buttons. */
export function Dialog({ open, onClose, className = "", children, ...rest }) {
  const ref = useRef(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (open && !el.open) el.showModal();
    if (!open && el.open) el.close();
  }, [open]);
  return (
    <dialog ref={ref} className={`dialog ${className}`.trim()} {...rest}
      onClose={() => onClose?.()}
      onCancel={() => {}}
      onClick={(e) => { if (e.target === ref.current) onClose?.(); }}>
      {open ? children : null}
    </dialog>
  );
}

/* Header + close button + body, the layout of the post detail dialog. */
export function DialogFrame({ title, onClose, children, wide = false, open, className = "" }) {
  return (
    <Dialog open={open} onClose={onClose} className={`${wide ? "dialog-wide" : ""} ${className}`.trim()}>
      <div className="dialog-head">
        <h2>{title}</h2>
        <button className="icon-btn" type="button" aria-label="Close" onClick={onClose}>×</button>
      </div>
      <div className="dialog-body">{children}</div>
    </Dialog>
  );
}

/* const confirm = useConfirm(); if (await confirm({ title, text, confirmLabel })) ... */
const ConfirmContext = createContext(async () => false);
export const useConfirm = () => useContext(ConfirmContext);

export function ConfirmProvider({ children }) {
  const [ask, setAsk] = useState(null);
  const confirm = useCallback((options) => new Promise((resolve) => setAsk({ ...options, resolve })), []);
  const finish = (answer) => { ask?.resolve(answer); setAsk(null); };
  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      <Dialog open={Boolean(ask)} onClose={() => finish(false)} className="confirm-dialog" role="alertdialog" aria-labelledby="confirm-title">
        <div className="confirm-body">
          <h2 id="confirm-title">{ask?.title}</h2>
          {ask?.text ? <p className="muted" id="confirm-text">{ask.text}</p> : null}
        </div>
        <div className="confirm-actions">
          <button className="btn btn-ghost" type="button" autoFocus onClick={() => finish(false)}>Cancel</button>
          <button className="btn btn-danger-solid" type="button" onClick={() => finish(true)}>{ask?.confirmLabel || "Confirm"}</button>
        </div>
      </Dialog>
    </ConfirmContext.Provider>
  );
}
