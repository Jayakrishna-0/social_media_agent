import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { sleep } from "../lib/format.js";
import { useToast } from "../components/Toast.jsx";
import { useConfirm } from "../components/Dialog.jsx";
import { EmptyState } from "../components/Badges.jsx";
import { PLATFORMS, PlatformBadge } from "../components/Logos.jsx";
import { CHANNEL_PLATFORMS, CHANNEL_TITLE, channelNoun } from "../components/ChannelPicker.jsx";

const STATES = {
  CONNECTED: ["badge-ok", "Connected"],
  NOT_CONNECTED: ["badge-muted", "Not connected"],
  AUTH_FAILED: ["badge-bad", "Needs reconnecting"],
  NOT_CONFIGURED: ["badge-warn", "Not configured"],
  ERROR: ["badge-bad", "Error"],
};

function ConnectionCard({ c, alive, onStatus, onGroups }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState("");  // "", "connecting", "waiting", "disconnecting"
  const label = PLATFORMS[c.platform]?.label || c.platform;
  const [cls, stateText] = STATES[c.state] || ["badge-muted", c.state];
  const help = c.mode === "mock" ? "Test mode: nothing is really posted."
    : {
      NOT_CONNECTED: `No ${label} account is connected yet.`,
      AUTH_FAILED: `The ${label} connection has expired. Reconnect the account.`,
      NOT_CONFIGURED: "Publishing is not set up on the server yet.",
      ERROR: "The connection could not be checked. Try again in a moment.",
    }[c.state] || null;

  const connect = async () => {
    // Open the tab now, while the click still counts as a user gesture, so popup blockers allow it.
    const popup = window.open("", "_blank");
    setBusy("connecting");
    let result;
    try {
      result = await api(`/api/connectors/${c.platform}/connect`, {
        method: "POST", json: { callback_url: `${window.location.origin}${window.location.pathname}#connections` },
      });
    } catch (err) {
      popup?.close();
      toast(err.message, "error");
      if (alive.current) setBusy("");
      return;
    }
    if (!result.redirect_url) {  // test mode: connected immediately
      popup?.close();
      if (result.status && alive.current) onStatus(result.status);
      toast(`${label} connected`);
      return;
    }
    if (popup) popup.location.href = result.redirect_url;
    else window.open(result.redirect_url, "_blank");
    if (alive.current) setBusy("waiting");
    // Poll until the account shows up (up to 5 minutes), only while this tab is visible.
    const deadline = Date.now() + 5 * 60 * 1000;
    while (Date.now() < deadline) {
      await sleep(5000);
      if (!alive.current) return;  // unmounted: stop polling
      if (document.hidden) continue;
      try {
        const statuses = await api(`/api/connectors/status?platform=${c.platform}&refresh=true`);
        const s = statuses.find((x) => x.platform === c.platform);
        if (!alive.current) return;
        if (s && s.state === "CONNECTED") {
          onStatus(s);
          toast(`${label} connected`);
          onGroups(c.platform, true);
          return;
        }
      } catch { /* keep waiting */ }
    }
    if (!alive.current) return;
    setBusy("");
    toast(`${label} was not connected. Try again.`);
  };

  const disconnect = async () => {
    const groupsNote = c.platform === "whatsapp" ? " Your saved WhatsApp groups will be cleared too."
      : CHANNEL_PLATFORMS.includes(c.platform) ? ` Your saved ${label} ${channelNoun(c.platform)} will be cleared too.` : "";
    if (!(await confirm({ title: `Disconnect ${label}?`, text: `Posts will not be published to ${label} until you connect it again.${groupsNote}`, confirmLabel: "Disconnect" }))) return;
    setBusy("disconnecting");
    try {
      const status = await api(`/api/connectors/${c.platform}/disconnect`, { method: "POST" });
      if (alive.current) { setBusy(""); onStatus(status); }
      toast(`${label} disconnected`);
      onGroups(c.platform, false);
    } catch (err) {
      toast(err.message, "error");
      if (alive.current) setBusy("");
    }
  };

  let action = null;
  if (c.state === "CONNECTED") {
    action = <button className="btn btn-ghost btn-sm" type="button" disabled={Boolean(busy)} onClick={disconnect}>{busy === "disconnecting" ? "Disconnecting…" : "Disconnect"}</button>;
  } else if (c.state === "NOT_CONNECTED" || c.state === "AUTH_FAILED") {
    const text = busy === "connecting" ? "Connecting…" : busy === "waiting" ? "Waiting for approval…" : c.state === "AUTH_FAILED" ? "Reconnect" : "Connect";
    action = <button className="btn btn-primary btn-sm" type="button" disabled={Boolean(busy)} onClick={connect}>{text}</button>;
  }
  return (
    <div className="card conn" data-platform={c.platform}>
      <div className="conn-top"><div className="conn-id"><PlatformBadge platform={c.platform} /><strong>{label}</strong></div><span className={`badge ${cls}`}>{stateText}</span></div>
      {help ? <p>{help}</p> : null}
      {action ? <div className="conn-actions">{action}</div> : null}
    </div>
  );
}

function GroupRow({ g }) {
  const toast = useToast();
  const [checked, setChecked] = useState(Boolean(g.selected));
  const [busy, setBusy] = useState(false);
  const change = async (e) => {
    const want = e.target.checked;
    setChecked(want); setBusy(true);
    try {
      if (want) await api("/api/whatsapp/groups/select", { method: "POST", json: { group_ids: [g.group_id] } });
      else await api(`/api/whatsapp/groups/${encodeURIComponent(g.group_id)}`, { method: "DELETE" });
      toast(want ? `“${g.name}” will receive posts` : `“${g.name}” removed`);
    } catch (err) {
      setChecked(!want);
      toast(err.message, "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <label className="group-row">
      <input type="checkbox" checked={checked} disabled={busy || !g.available} onChange={change} />
      <span>{g.name} <small>{g.available ? "" : "(no longer found)"}</small></span>
    </label>
  );
}

function DestinationRow({ platform, d }) {
  const toast = useToast();
  const [checked, setChecked] = useState(Boolean(d.selected));
  const [busy, setBusy] = useState(false);
  const blocked = !d.available || d.can_post === false;
  const change = async (e) => {
    const want = e.target.checked;
    setChecked(want); setBusy(true);
    try {
      if (want) await api(`/api/channels/${platform}/select`, { method: "POST", json: { destination_ids: [d.destination_id] } });
      else await api(`/api/channels/${platform}/${encodeURIComponent(d.destination_id)}`, { method: "DELETE" });
      toast(want ? `“${d.name}” will receive posts` : `“${d.name}” removed`);
    } catch (err) {
      setChecked(!want);
      toast(err.message, "error");
    } finally {
      setBusy(false);
    }
  };
  const note = !d.available ? "(no longer found)" : d.problem || (d.kind === "private_channel" ? "private" : "");
  return (
    <label className="group-row">
      <input type="checkbox" checked={checked} disabled={busy || (blocked && !checked)} onChange={change} />
      <span>{d.name} {note ? <small>{note}</small> : null}</span>
    </label>
  );
}

/** One app's Pages / channels: found from the connected account, ticked ones receive posts. */
function DestinationsCard({ platform, connected, trigger }) {
  const label = PLATFORMS[platform]?.label || platform;
  const many = channelNoun(platform);
  const [state, setState] = useState(cache.channels[platform] || { loading: true, refresh: false, message: "", list: [], version: 0 });
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const load = async (refresh) => {
    const quiet = !refresh && cache.channels[platform];
    if (!quiet) setState((st) => ({ ...st, loading: true, refresh, message: "", list: [] }));
    setBusy(true);
    try {
      const result = await api(`/api/channels/${platform}?refresh=${refresh}`);
      if (!alive.current) return;
      const message = result.destinations.length ? "" : (result.message || (result.supported
        ? `No ${many} found yet. Click “Find ${many}”.`
        : `${label} is not available on this server.`));
      setState((st) => { const next = { loading: false, refresh, message, list: result.destinations, version: st.version + 1 }; cache.channels[platform] = next; return next; });
    } catch (err) {
      if (alive.current) setState((st) => ({ loading: false, refresh, message: err.message, list: [], version: st.version + 1 }));
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  useEffect(() => { load(Boolean(trigger?.refresh)); }, [trigger?.n]); // eslint-disable-line react-hooks/exhaustive-deps

  const hint = platform === "facebook"
    ? "Only ticked Pages receive posts. Facebook doesn't let apps post into groups, so posts go to your Pages."
    : "Only ticked channels receive posts. Channels you haven't joined in Slack aren't listed.";
  let body;
  if (connected === false && !state.list.length) body = <p className="muted">{`Connect ${label} above to choose your ${many}.`}</p>;
  else if (state.loading) body = <p className="muted">{state.refresh ? `Looking for ${many}…` : "Loading…"}</p>;
  else if (state.message) body = <p className="muted">{state.message}</p>;
  else body = <div className="groups-table">{state.list.map((d) => <DestinationRow key={`${state.version}:${d.destination_id}`} platform={platform} d={d} />)}</div>;

  return (
    <div className="card" id={`${platform}-channels-card`}>
      <div className="card-head card-head-row">
        <div><h2>{CHANNEL_TITLE[platform] || label}</h2><p className="muted">{hint}</p></div>
        <button className="btn btn-ghost btn-sm" type="button" disabled={busy || connected === false} onClick={() => load(true)}>{`Find ${many}`}</button>
      </div>
      <div>{body}</div>
    </div>
  );
}

// The last answers are kept, so coming back to this page shows them at once and refreshes quietly behind them.
const cache = { statuses: null, groups: null, channels: {} };

export default function Connections() {
  const alive = useRef(true);
  const [statuses, setStatuses] = useState(cache.statuses);
  const [error, setError] = useState("");
  const [groups, setGroups] = useState(cache.groups || { loading: true, refresh: false, message: "", list: [], version: 0 });
  const [groupsBusy, setGroupsBusy] = useState(!cache.groups);
  // bumping n reloads that app's Pages/channels card (refresh: ask the account now, e.g. right after connecting)
  const [channelTriggers, setChannelTriggers] = useState({ facebook: { n: 0 }, slack: { n: 0 } });
  const reloadChannels = (platform, refresh) => setChannelTriggers((t) => ({ ...t, [platform]: { n: (t[platform]?.n || 0) + 1, refresh } }));
  const afterConnectChange = (platform, connected) => {
    if (platform === "whatsapp") loadGroups(false);
    else if (CHANNEL_PLATFORMS.includes(platform)) reloadChannels(platform, connected);
  };

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  // refresh=false may be answered from the server's short per-user cache (cheap page loads).
  const loadConnections = async (refresh = false) => {
    if (refresh === true || !cache.statuses) setStatuses(null);
    setError("");
    loadGroups(refresh === true ? false : null);
    try {
      const result = await api(`/api/connectors/status${refresh === true ? "?refresh=true" : ""}`);
      cache.statuses = result;
      if (alive.current) setStatuses(result);
    } catch (err) {
      if (alive.current) setError(err.message);
    }
  };

  const loadGroups = async (want) => {
    const quiet = want === null && cache.groups; // a revisit: keep showing the saved list while it refreshes
    const refresh = want === true;
    if (!quiet) setGroups((g) => ({ ...g, loading: true, refresh, message: "", list: [] }));
    setGroupsBusy(true);
    try {
      const result = await api(`/api/whatsapp/groups?refresh=${refresh}`);
      if (!alive.current) return;
      const message = result.groups.length ? "" : (result.message || (result.supported
        ? "No groups found yet. Click “Find groups”."
        : "Your WhatsApp connection does not support groups."));
      setGroups((g) => { const next = { loading: false, refresh, message, list: result.groups, version: g.version + 1 }; cache.groups = next; return next; });
    } catch (err) {
      if (alive.current) setGroups((g) => ({ loading: false, refresh, message: err.message, list: [], version: g.version + 1 }));
    } finally {
      if (alive.current) setGroupsBusy(false);
    }
  };

  useEffect(() => { loadConnections(false); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const replaceStatus = (status) => setStatuses((list) => list && list.map((x) => (x.platform === status.platform ? status : x)));

  let grid;
  if (error) grid = <EmptyState title="Could not check connections" text={error} />;
  else if (!statuses) grid = <p className="muted">Checking connections…</p>;
  else grid = statuses.map((c) => <ConnectionCard key={c.platform} c={c} alive={alive} onStatus={replaceStatus} onGroups={afterConnectChange} />);
  const stateOf = (platform) => statuses?.find((x) => x.platform === platform)?.state;

  let groupsBody;
  if (groups.loading) groupsBody = <p className="muted">{groups.refresh ? "Looking for groups…" : "Loading…"}</p>;
  else if (groups.message) groupsBody = <p className="muted">{groups.message}</p>;
  else groupsBody = <div className="groups-table">{groups.list.map((g) => <GroupRow key={`${groups.version}:${g.group_id}`} g={g} />)}</div>;

  return (
    <section className="view" id="view-connections">
      <div className="hero hero-row">
        <div><h1>Connections</h1><p>Connect or disconnect your accounts and choose your WhatsApp groups, Facebook Pages and Slack channels.</p></div>
        <button className="btn btn-ghost btn-sm" id="connections-refresh" type="button" onClick={() => loadConnections(true)}>Check again</button>
      </div>
      <div id="connections-list" className="conn-grid">{grid}</div>
      <div className="card" id="groups-card">
        <div className="card-head card-head-row">
          <div><h2>WhatsApp groups</h2><p className="muted">Only selected groups receive posts.</p></div>
          <button className="btn btn-ghost btn-sm" id="discover-groups" type="button" disabled={groupsBusy} onClick={() => loadGroups(true)}>Find groups</button>
        </div>
        <div id="groups-manage">{groupsBody}</div>
      </div>
      {CHANNEL_PLATFORMS.filter((p) => !statuses || statuses.some((x) => x.platform === p)).map((p) => (
        <DestinationsCard key={p} platform={p} trigger={channelTriggers[p]}
          connected={statuses ? stateOf(p) === "CONNECTED" : undefined} />
      ))}
    </section>
  );
}
