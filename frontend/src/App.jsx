import { useCallback, useEffect, useState } from "react";
import { api, clearMediaCache, KEY_NAME, setApiKey, setBrand, setBrandMissingHandler, setUnauthorizedHandler, store } from "./api.js";
import AuthPage from "./auth/AuthPage.jsx";
import KeyDialog from "./auth/KeyDialog.jsx";
import { ConfirmProvider } from "./components/Dialog.jsx";
import { useToast } from "./components/Toast.jsx";
import { SessionProvider, useSession } from "./session.jsx";
import Shell from "./Shell.jsx";
import { ThemeToggle } from "./theme.jsx";

/* After login: load the brands once, send a brand-less first-time user to the Brands page, then show the app. */
function LoggedIn({ user, onLogout }) {
  const { reloadBrands, refreshStatus } = useSession();
  const [ready, setReady] = useState(false);
  useEffect(() => {
    (async () => {
      const brands = await reloadBrands(null);
      const flag = `sps_onboarded_${user.user_id || ""}`;
      if (!brands.length && !store.get(flag)) { store.set(flag, "1", true); window.location.hash = "#brand"; }
      setReady(true);
      refreshStatus();
    })();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return ready ? <Shell onLogout={onLogout} /> : null;
}

/* A fresh login always opens on the Dashboard, whatever page the address still shows from before. */
const toDashboard = () => { window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#dashboard`); };

export default function App() {
  const toast = useToast();
  const [user, setUser] = useState(undefined); // undefined = checking, null = logged out
  const [keyOpen, setKeyOpen] = useState(false);

  const loggedOut = useCallback((message) => {
    setUser(null);
    setBrand(null);
    clearMediaCache();
    if (message) toast(message, "info");
  }, [toast]);

  useEffect(() => {
    setUnauthorizedHandler(() => { setApiKey(null); loggedOut("Please log in again."); });
    setBrandMissingHandler(() => { window.location.reload(); }); // a brand deleted elsewhere: start from the first one
    api("/api/auth/me").then(setUser, () => { setApiKey(null); setUser(null); });
  }, [loggedOut]);

  useEffect(() => { document.body.classList.toggle("logged-out", !user); }, [user]);

  const onAuthed = async (message) => {
    setApiKey(null); // a normal login replaces any admin key
    const me = await api("/api/auth/me");
    toDashboard();
    setUser(me);
    toast(message);
  };

  const keyLogin = async (key, remember) => {
    setApiKey(key);
    let me;
    try { me = await api("/api/auth/me"); } catch (err) {
      setApiKey(null);
      throw new Error(err.status === 401 ? "That key was not accepted." : err.message);
    }
    store.set(KEY_NAME, key, remember);
    setKeyOpen(false);
    toDashboard();
    setUser(me);
    toast("Logged in as admin");
  };

  const logout = async () => {
    try { if (!store.get(KEY_NAME)) await api("/api/auth/logout", { method: "POST" }); } catch { /* logged out anyway */ }
    setApiKey(null);
    loggedOut();
  };

  if (user === undefined) return null;
  return (
    <ConfirmProvider>
      {!user ? (
        <>
          <ThemeToggle />
          <AuthPage onAuthed={onAuthed} onAdminKey={() => setKeyOpen(true)} />
          <KeyDialog open={keyOpen} onClose={() => setKeyOpen(false)} onSubmit={keyLogin} />
        </>
      ) : (
        <SessionProvider user={user}>
          <LoggedIn user={user} onLogout={logout} />
        </SessionProvider>
      )}
    </ConfirmProvider>
  );
}
