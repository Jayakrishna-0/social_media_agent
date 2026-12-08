import { useEffect, useState } from "react";
import { store } from "./api.js";
import { Dialog } from "./components/Dialog.jsx";
import { LogoMark } from "./auth/AuthSide.jsx";
import { useSession, useHashRoute } from "./session.jsx";
import { ThemeToggle } from "./theme.jsx";
import Dashboard from "./screens/Dashboard.jsx";
import Feed from "./screens/Feed.jsx";
import Create from "./screens/Create.jsx";
import Posts from "./screens/Posts.jsx";
import Schedules from "./screens/Schedules.jsx";
import Brand from "./screens/Brand.jsx";
import Connections from "./screens/Connections.jsx";

const Icon = ({ children }) => (
  <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{children}</svg>
);

const NAV = [
  ["dashboard", "Dashboard", "Overview of everything", <g key="a"><rect x="4" y="4" width="7" height="8" rx="1.5" /><rect x="13" y="4" width="7" height="5" rx="1.5" /><rect x="13" y="11" width="7" height="9" rx="1.5" /><rect x="4" y="14" width="7" height="6" rx="1.5" /></g>, Dashboard],
  ["brand", "Brands", "Your voice and look", <g key="a"><path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.8-.8 1.8-1.7 0-1.3-1-1.5-1-2.6 0-.9.7-1.7 1.7-1.7H17a4 4 0 0 0 4-4C21 6.4 17 3 12 3z" /><circle cx="7.5" cy="11" r="1" /><circle cx="10" cy="7.5" r="1" /><circle cx="14.5" cy="7.5" r="1" /></g>, Brand],
  ["feed", "Feed", "Fresh posts from your agent", <path key="a" d="M4 5h16M4 10h16M4 15h10M4 20h6" />, Feed],
  ["create", "Create", "Research, write and post", <g key="a"><path d="M12 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-6" /><path d="M18.5 3.5a2.1 2.1 0 0 1 3 3L12 16l-4 1 1-4z" /></g>, Create],
  ["posts", "Posts", "Everything published", <g key="a"><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M8 9h8M8 13h8M8 17h5" /></g>, Posts],
  ["schedules", "Schedulings", "Brand and post schedules", <g key="a"><rect x="4" y="5" width="16" height="15" rx="2" /><path d="M4 10h16M9 3v4M15 3v4" /></g>, Schedules],
  ["connections", "Connections", "Accounts and WhatsApp groups", <g key="a"><circle cx="12" cy="12" r="2.5" /><circle cx="5" cy="6" r="2" /><circle cx="19" cy="6" r="2" /><circle cx="5" cy="18" r="2" /><circle cx="19" cy="18" r="2" /><path d="M6.5 7.2l3.4 3M17.5 7.2l-3.4 3M6.5 16.8l3.4-3M17.5 16.8l-3.4-3" /></g>, Connections],
];
const ROUTES = NAV.map((n) => n[0]);

/* The logged-in app: top bar, sidebar navigation, brand switcher and the current screen. */
export default function Shell({ onLogout }) {
  const { user, brandId } = useSession();
  const route = useHashRoute(ROUTES);
  const [collapsed, setCollapsed] = useState(() => store.get("sidebar") === "collapsed");
  const [confirmOut, setConfirmOut] = useState(false);
  const [signingOut, setSigningOut] = useState(false);

  useEffect(() => { document.body.classList.toggle("sidebar-collapsed", collapsed); }, [collapsed]);

  // The sidebar is fixed: wheel or touch scrolling over it never moves the page (the page scrolls only over the content).
  useEffect(() => {
    const bar = document.querySelector("header.topbar");
    if (!bar) return undefined;
    const stop = (e) => {
      if (window.innerWidth <= 900) return;                 // narrow screens: the bar is a top strip, leave it alone
      const nav = bar.querySelector(".nav");
      if (nav && nav.scrollHeight > nav.clientHeight && nav.contains(e.target)) return; // a very short window: let the menu scroll
      e.preventDefault();
    };
    bar.addEventListener("wheel", stop, { passive: false });
    bar.addEventListener("touchmove", stop, { passive: false });
    return () => { bar.removeEventListener("wheel", stop); bar.removeEventListener("touchmove", stop); };
  }, []);

  const toggleSidebar = () => {
    const next = !collapsed;
    setCollapsed(next);
    store.set("sidebar", next ? "collapsed" : "open", true);
  };

  const Screen = NAV.find((n) => n[0] === route)[4];
  const who = user.is_owner ? "Admin (API key)" : user.email;

  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <a className="brand" href="#dashboard" aria-label="Social Post Studio home">
            <span className="auth-logo" aria-hidden="true"><LogoMark size={22} /></span>
            <span className="brand-name">Social Post <em>Studio</em></span>
          </a>
          <button className="sidebar-toggle" id="sidebar-toggle" type="button" aria-expanded={!collapsed}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} onClick={toggleSidebar}>
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
          </button>
          <ThemeToggle />
          <nav className="nav" aria-label="Main">
            {NAV.map(([key, label, hint, icon]) => (
              <a key={key} href={`#${key}`} data-nav={key} className={route === key ? "active" : undefined}>
                <Icon>{icon}</Icon>
                <span className="nav-text">
                  <strong>{label}</strong>
                  <small>{hint}</small>
                </span>
              </a>
            ))}
          </nav>
          <div className="account" id="account">
            <span className="account-avatar" aria-hidden="true">{user.is_owner ? "AD" : (user.email || "?").slice(0, 2).toUpperCase()}</span>
            <span className="account-email">{who}</span>
            <button className="logout-link" type="button" title={`Logged in as ${who}`} onClick={() => setConfirmOut(true)}>
              <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4M10 16l-4-4 4-4M6 12h10" /></svg>
              <span>Log out</span>
            </button>
          </div>
        </div>
      </header>

      <main className="page" id="main">
        <Screen key={`${route}:${brandId}`} />
      </main>

      {/* Log out asks first: a misclick should not end the session. */}
      <Dialog open={confirmOut} onClose={() => setConfirmOut(false)} className="confirm-dialog" role="alertdialog" aria-labelledby="logout-title">
        <div className="confirm-body">
          <h2 id="logout-title">Log out?</h2>
          <p className="muted" id="logout-text">
            {user.is_owner ? "You'll need the API key to log in as admin again." : `You'll be signed out of ${user.email} on every device.`}
          </p>
        </div>
        <div className="confirm-actions">
          <button className="btn btn-ghost" type="button" autoFocus onClick={() => setConfirmOut(false)}>Cancel</button>
          <button className="btn btn-danger-solid" type="button" disabled={signingOut}
            onClick={async () => { setSigningOut(true); await onLogout(); setSigningOut(false); setConfirmOut(false); }}>Log out</button>
        </div>
      </Dialog>
    </>
  );
}
