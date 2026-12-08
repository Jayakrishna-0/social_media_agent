import { useCallback, useEffect, useState } from "react";

const KEY = "sps-theme";
const read = () => (document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light");

export function useTheme() {
  const [theme, setTheme] = useState(read);
  const toggle = useCallback(() => {
    const next = read() === "dark" ? "light" : "dark";
    const root = document.documentElement;
    root.classList.add("theme-switching"); // colours fade instead of snapping
    root.setAttribute("data-theme", next);
    setTheme(next);
    clearTimeout(window.__themeTimer);
    window.__themeTimer = setTimeout(() => root.classList.remove("theme-switching"), 400);
    try { localStorage.setItem(KEY, next); } catch { /* not saved */ }
  }, []);
  useEffect(() => { setTheme(read()); }, []);
  return [theme, toggle];
}

export function ThemeToggle() {
  const [theme, toggle] = useTheme();
  const dark = theme === "dark";
  return (
    <button className="theme-toggle" id="theme-toggle" type="button" role="switch" aria-checked={dark}
      aria-label="Dark mode" title={dark ? "Switch to light mode" : "Switch to dark mode"} onClick={toggle}>
      <svg className="theme-icon theme-sun" viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>
      <svg className="theme-icon theme-moon" viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z" /></svg>
      <span className="theme-knob" aria-hidden="true" />
    </button>
  );
}
