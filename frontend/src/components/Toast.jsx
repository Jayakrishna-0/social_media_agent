import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

const ICONS = {
  success: "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20zm-1.2-6.2 6-6-1.4-1.4-4.6 4.6-2-2-1.4 1.4 3.4 3.4z",
  info: "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20zM9.5 8v8h2V8h-2zm3 0v8h2V8h-2z",
  error: "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20zm-1-14v6h2V8h-2zm0 8v2h2v-2h-2z",
};
const CLOSE = "M18.3 5.7 12 12l6.3 6.3-1.4 1.4L10.6 13.4 4.3 19.7 2.9 18.3 9.2 12 2.9 5.7l1.4-1.4 6.3 6.3 6.3-6.3z";

const ToastContext = createContext(() => {});
export const useToast = () => useContext(ToastContext);

/* kind: "success" (default) | "info" | "error" */
export function ToastProvider({ children }) {
  const [item, setItem] = useState(null);
  const timer = useRef(0);
  const dismiss = useCallback(() => setItem(null), []);
  const toast = useCallback((message, kind = "success") => {
    clearTimeout(timer.current);
    setItem({ message, kind, id: Date.now() });
    timer.current = setTimeout(dismiss, kind === "error" ? 6000 : 3500);
  }, [dismiss]);
  useEffect(() => () => clearTimeout(timer.current), []);

  return (
    <ToastContext.Provider value={toast}>
      {children}
      <div id="toast" className="toast toast-enter" role="status" aria-live="polite" hidden={!item} key={item?.id}>
        {item && (
          <>
            <span className={`toast-icon toast-${item.kind}`}>
              <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d={ICONS[item.kind] || ICONS.success} fill="currentColor" /></svg>
            </span>
            <span className="toast-text">{item.message}</span>
            <button type="button" className="toast-close" aria-label="Dismiss" onClick={dismiss}>
              <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d={CLOSE} fill="currentColor" /></svg>
            </button>
          </>
        )}
      </div>
    </ToastContext.Provider>
  );
}
