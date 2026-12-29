/* Facebook Pages and Slack channels on the Create page: the ones chosen in Connections, all ticked to start with,
 * so the user can leave some out of this one post (like the WhatsApp groups picker). */
import { useEffect, useState } from "react";
import { api } from "../api.js";

export const CHANNEL_PLATFORMS = ["facebook", "slack"];
export const CHANNEL_NOUN = { facebook: ["Page", "Pages"], slack: ["channel", "channels"] };
export const CHANNEL_TITLE = { facebook: "Facebook Pages", slack: "Slack channels" };

export const channelNoun = (platform, n = 2) => (CHANNEL_NOUN[platform] || ["place", "places"])[n === 1 ? 0 : 1];

/** Usable = selected in Connections, turned on, still found, and the account may post there. */
export const usable = (d) => d.selected && d.enabled && d.available && d.can_post !== false;

export function ChannelPicker({ platform, selected, onSelected }) {
  const [state, setState] = useState({ loading: true, list: [], error: "" });
  useEffect(() => {
    let alive = true;
    api(`/api/channels/${platform}/selected`)
      .then((all) => {
        if (!alive) return;
        const list = all.filter(usable);
        setState({ loading: false, list, error: "" });
        onSelected(new Set(list.map((d) => d.destination_id)));
      })
      .catch((err) => {
        if (!alive) return;
        setState({ loading: false, list: [], error: err.message });
        onSelected(new Set());
      });
    return () => { alive = false; };
  }, [platform]); // eslint-disable-line react-hooks/exhaustive-deps

  const title = CHANNEL_TITLE[platform] || platform;
  let body;
  if (state.loading) body = <span className="empty">{`Loading ${channelNoun(platform)}…`}</span>;
  else if (state.error) body = <span className="empty">{`Could not load ${channelNoun(platform)}: ${state.error}`}</span>;
  else if (!state.list.length) {
    body = <span className="empty">{`No ${channelNoun(platform)} chosen yet. `}<a href="#connections">{`Choose ${channelNoun(platform)} in Connections`}</a>.</span>;
  } else {
    body = state.list.map((d) => (
      <label key={d.destination_id} className="chip-check">
        <input type="checkbox" name={`${platform}-channel`} value={d.destination_id} checked={Boolean(selected?.has(d.destination_id))}
          onChange={(e) => {
            const next = new Set(selected || []);
            if (e.target.checked) next.add(d.destination_id); else next.delete(d.destination_id);
            onSelected(next);
          }} />
        {d.name}
      </label>
    ));
  }
  return (
    <div className="subpanel" data-channels={platform}>
      <p className="subpanel-title">{title}</p>
      <div className="group-list">{body}</div>
    </div>
  );
}
