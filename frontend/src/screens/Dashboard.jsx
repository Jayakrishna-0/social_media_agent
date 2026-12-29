import { useEffect, useState } from "react";
import { api } from "../api.js";
import { fmtDate } from "../lib/format.js";
import { useSession } from "../session.jsx";
import { ExecBadge } from "../components/Badges.jsx";
import { PlatformBadge } from "../components/Logos.jsx";

const CHANNELS = [
  ["linkedin", "LinkedIn"], ["whatsapp", "WhatsApp"], ["instagram", "Instagram"], ["twitter", "X (Twitter)"],
  ["facebook", "Facebook"], ["slack", "Slack"],
];
const total = (path) => api(path).then((r) => r.total || 0).catch(() => 0);

function Stat({ tone, value, label, hint, href }) {
  return (
    <a className={`dash-stat dash-${tone}`} href={href}>
      <span className="dash-stat-value">{value ?? "–"}</span>
      <strong>{label}</strong>
      <small>{hint}</small>
    </a>
  );
}

function Feature({ href, title, desc, value, unit, icon }) {
  return (
    <a className="dash-feature" href={href}>
      <span className="dash-feature-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{icon}</svg>
      </span>
      <span className="dash-feature-text">
        <strong>{title}</strong>
        <small>{desc}</small>
      </span>
      <span className="dash-feature-count"><b className={typeof value === "string" ? "is-word" : undefined}>{value ?? "–"}</b><em>{unit}</em></span>
    </a>
  );
}

export default function Dashboard() {
  const { brands, brandId } = useSession();
  const [d, setD] = useState(null);

  useEffect(() => {
    let alive = true;
    setD(null);
    Promise.all([
      total("/api/posts?limit=1&status=COMPLETED"),
      total("/api/posts?limit=1&status=PARTIALLY_COMPLETED"),
      total("/api/posts?limit=1&status=FAILED"),
      total("/api/posts?limit=1"),
      api("/api/agent/status").catch(() => ({})),
      api("/api/schedules").catch(() => []),
      api("/api/connectors/status").catch(() => []),
      api("/api/posts?limit=5").catch(() => ({ items: [] })),
    ]).then(([done, partial, failed, all, status, schedules, conns, recent]) => {
      if (!alive) return;
      setD({
        published: done + partial, failed, all,
        ready: status.feed_count || 0, scheduled: status.queued_count || 0,
        recurring: schedules.filter((s) => s.status === "ACTIVE").length,
        connected: new Set(conns.filter((c) => c.state === "CONNECTED").map((c) => c.platform)),
        needsFix: conns.filter((c) => c.state === "AUTH_FAILED").length,
        recent: recent.items || [],
      });
    });
    return () => { alive = false; };
  }, [brandId]);

  const pending = d ? Math.max(0, d.all - d.published - d.failed) : 0;
  const bar = d && d.all ? [["ok", d.published, "Published"], ["warn", pending, "In progress or waiting"], ["bad", d.failed, "Failed"]] : [];

  return (
    <section className="view" id="view-dashboard">
      <div className="hero hero-compact">
        <h1>Dashboard</h1>
        <p>Your whole Social Post Studio workspace at a glance: what is live, what is ready to go, and where to go next.</p>
      </div>

      <div className="dash-stats">
        <Stat tone="ok" value={d?.published} label="Published" hint="Posts that went live" href="#posts" />
        <Stat tone="info" value={d?.ready} label="Ready to publish" hint="Drafts waiting in your feed" href="#feed" />
        <Stat tone="accent" value={d?.scheduled} label="Scheduled" hint="Going out in the next 7 days" href="#schedules" />
        <Stat tone="bad" value={d?.failed} label="Need attention" hint="Posts that failed" href="#posts" />
      </div>

      <div className="dash-grid">
        <div className="card dash-card">
          <h2>Publishing overview</h2>
          {!d ? <p className="muted">Loading…</p> : !d.all ? <p className="muted">No posts yet. Create your first one to see it here.</p> : (
            <>
              <div className="dash-bar" role="img" aria-label={`${d.published} published, ${pending} in progress, ${d.failed} failed`}>
                {bar.filter((b) => b[1] > 0).map(([tone, n]) => <span key={tone} className={`dash-seg dash-${tone}`} style={{ flex: n }} />)}
              </div>
              <ul className="dash-legend">
                {bar.map(([tone, n, label]) => <li key={tone}><i className={`dash-dot dash-${tone}`} />{label}<b>{n}</b></li>)}
              </ul>
            </>
          )}
        </div>

        <div className="card dash-card">
          <h2>Channels</h2>
          <ul className="dash-channels">
            {CHANNELS.map(([key, name]) => {
              const on = d?.connected.has(key);
              return (
                <li key={key}>
                  <PlatformBadge platform={key} /><span>{name}</span>
                  <span className={`badge ${!d ? "badge-muted" : on ? "badge-ok" : "badge-muted"}`}>{!d ? "…" : on ? "Connected" : "Not connected"}</span>
                </li>
              );
            })}
          </ul>
          {d?.needsFix ? <a className="dash-fix" href="#connections">{d.needsFix} connection{d.needsFix === 1 ? "" : "s"} need reconnecting</a> : null}
        </div>
      </div>

      <h2 className="dash-title">Explore features</h2>
      <div className="dash-features">
        <Feature href="#brand" title="Brands" desc="Your voice, look and audience" value={brands.length} unit={brands.length === 1 ? "brand" : "brands"}
          icon={<path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.8-.8 1.8-1.7 0-1.3-1-1.5-1-2.6 0-.9.7-1.7 1.7-1.7H17a4 4 0 0 0 4-4C21 6.4 17 3 12 3z" />} />
        <Feature href="#feed" title="Feed" desc="Fresh drafts made by your agent" value={d?.ready} unit="ready"
          icon={<path d="M4 5h16M4 10h16M4 15h10M4 20h6" />} />
        <Feature href="#create" title="Create" desc="Research, write and design a post" value="New" unit="post"
          icon={<g><path d="M12 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-6" /><path d="M18.5 3.5a2.1 2.1 0 0 1 3 3L12 16l-4 1 1-4z" /></g>} />
        <Feature href="#posts" title="Posts" desc="Everything published, newest first" value={d?.published} unit="published"
          icon={<g><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M8 9h8M8 13h8M8 17h5" /></g>} />
        <Feature href="#schedules" title="Schedulings" desc="Brand posts and recurring schedules" value={d ? d.scheduled + d.recurring : null} unit="active"
          icon={<g><rect x="4" y="5" width="16" height="15" rx="2" /><path d="M4 10h16M9 3v4M15 3v4" /></g>} />
        <Feature href="#connections" title="Connections" desc="Accounts and WhatsApp groups" value={d?.connected.size} unit={`of ${CHANNELS.length} linked`}
          icon={<g><circle cx="12" cy="12" r="2.5" /><circle cx="5" cy="6" r="2" /><circle cx="19" cy="6" r="2" /><circle cx="5" cy="18" r="2" /><circle cx="19" cy="18" r="2" /><path d="M6.5 7.2l3.4 3M17.5 7.2l-3.4 3M6.5 16.8l3.4-3M17.5 16.8l-3.4-3" /></g>} />
      </div>

      <div className="card dash-card dash-recent">
        <div className="dash-recent-head"><h2>Recent posts</h2><a href="#posts">View all</a></div>
        {!d ? <p className="muted">Loading…</p> : !d.recent.length ? <p className="muted">Nothing yet.</p> : (
          <ul>
            {d.recent.map((p) => (
              <li key={p.execution_id}>
                <span className="dash-recent-topic">{p.original_topic || "Untitled post"}</span>
                <span className="mini-badges">{p.posts.map((x) => <PlatformBadge key={x.platform} platform={x.platform} />)}</span>
                <span className="muted dash-recent-date">{fmtDate(p.created_at)}</span>
                <ExecBadge status={p.status} />
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
