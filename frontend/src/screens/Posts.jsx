import { useEffect, useState } from "react";
import { api } from "../api.js";
import { fmtDate, typeLabel } from "../lib/format.js";
import { DialogFrame } from "../components/Dialog.jsx";
import { EmptyState, ExecBadge } from "../components/Badges.jsx";
import { PlatformBadge } from "../components/Logos.jsx";
import { Approval, SummaryBanner, DestinationList, CaptionPreview, WarningsList, ImageBlock, VideoSection, DetailsList } from "../components/Result.jsx";

const LIMIT = 15;
const REFRESH_ICON = (
  <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M20 12a8 8 0 1 1-2.3-5.7M20 4v4h-4" /></svg>
);

// "#posts?schedule=ID" (set by the Schedules page) filters the list to one schedule's runs.
const scheduleFromHash = () => new URLSearchParams(window.location.hash.split("?")[1] || "").get("schedule") || null;

function PostDetail({ executionId, onClose, onDone }) {
  const [record, setRecord] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    api(`/api/posts/${encodeURIComponent(executionId)}`)
      .then((rec) => { if (alive) setRecord(rec); })
      .catch((err) => { if (alive) setError(err.message); });
    return () => { alive = false; };
  }, [executionId]);

  let body;
  if (error) body = <div className="form-error">{error}</div>;
  else if (!record) body = <p className="muted">Loading…</p>;
  else if (record.status === "AWAITING_APPROVAL") body = <Approval record={record} onDone={onDone} stacked />;
  else {
    body = (
      <div className="post-detail" data-view="">
        {/* 1st row: the post's picture and its video side by side (the video a little wider) */}
        <div className="pd-media">
          <ImageBlock record={record} />
          <VideoSection record={record} />
        </div>
        {/* 2nd row: the text, one tab per channel */}
        <div className="pd-card pd-empty-hide"><CaptionPreview record={record} /></div>
        {/* then the status, where it went and the details */}
        <SummaryBanner record={record} />
        <div className="pd-info">
          <div className="pd-card pd-empty-hide"><DestinationList record={record} /></div>
          <div className="pd-card"><DetailsList record={record} /></div>
        </div>
        <WarningsList record={record} />
      </div>
    );
  }
  return <DialogFrame open wide className="post-dialog" title={record?.original_topic || "Post"} onClose={onClose}>{body}</DialogFrame>;
}

export default function Posts() {
  const [platform, setPlatform] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [scheduleId, setScheduleId] = useState(scheduleFromHash);
  const [tick, setTick] = useState(0);
  const [page, setPage] = useState(null);
  const [error, setError] = useState("");
  const [detailId, setDetailId] = useState(null);

  useEffect(() => {
    let alive = true;
    const params = new URLSearchParams({ limit: LIMIT, offset });
    if (platform) params.set("platform", platform);
    if (status) params.set("status", status);
    if (scheduleId) params.set("schedule_id", scheduleId);
    setPage(null); setError("");
    api(`/api/posts?${params}`)
      .then((p) => { if (alive) setPage(p); })
      .catch((err) => { if (alive) setError(err.message); });
    return () => { alive = false; };
  }, [platform, status, offset, scheduleId, tick]);

  const reload = () => setTick((t) => t + 1);
  const filter = (setter) => (e) => { setter(e.target.value); setOffset(0); };
  const showAll = () => {
    setScheduleId(null); setOffset(0);
    if (window.location.hash.includes("?")) window.history.replaceState(null, "", "#posts");
  };

  let list;
  if (error) list = <EmptyState title="Could not load posts" text={error} />;
  else if (!page) list = <p className="muted">Loading…</p>;
  else if (!page.items.length) {
    list = <EmptyState title="No posts yet" text="Posts you create will show up here." action={<a className="btn btn-primary btn-sm" href="#create">Create a post</a>} />;
  } else {
    list = page.items.map((item) => (
      <button key={item.execution_id} type="button" className="item post-row" onClick={() => setDetailId(item.execution_id)}>
        <span className="post-topic">{item.original_topic || "Untitled post"}</span>
        <span className="post-date">{fmtDate(item.created_at)}</span>
        <span className="post-type"><span className={`badge badge-plain ${item.execution_type === "SCHEDULED" ? "badge-info" : "badge-muted"}`}>{typeLabel(item.execution_type)}</span></span>
        <span className="mini-badges">{item.posts.map((p) => <PlatformBadge key={p.platform} platform={p.platform} className={p.status === "PUBLISHED" ? "" : "is-failed"} />)}</span>
        <span className="post-status"><ExecBadge status={item.status} /></span>
      </button>
    ));
  }
  const showPager = page && page.items.length > 0 && page.total > page.limit;

  return (
    <section className="view" id="view-posts">
      <div className="hero hero-row">
        <div><h1>Posts</h1><p>Everything published from here, newest first.</p></div>
      </div>
      <div id="posts-banner">
        {scheduleId ? (
          <div className="banner banner-info schedule-banner">
            <div><strong>Showing runs of one schedule</strong></div>
            <button type="button" className="btn btn-ghost btn-sm" onClick={showAll}>Show all posts</button>
          </div>
        ) : null}
      </div>
      <div className="card posts-card">
        <div className="posts-toolbar">
          <div className="filters">
            <label className="filter-field"><span>Platform</span>
              <select id="filter-platform" value={platform} onChange={filter(setPlatform)}>
                <option value="">All platforms</option>
                <option value="linkedin">LinkedIn</option>
                <option value="whatsapp">WhatsApp</option>
                <option value="instagram">Instagram</option>
                <option value="facebook">Facebook</option>
                <option value="slack">Slack</option>
                <option value="twitter">X (Twitter)</option>
              </select></label>
            <label className="filter-field"><span>Status</span>
              <select id="filter-status" value={status} onChange={filter(setStatus)}>
                <option value="">All statuses</option>
                <option value="AWAITING_APPROVAL">Needs approval</option>
                <option value="COMPLETED">Published</option>
                <option value="PARTIALLY_COMPLETED">Partly published</option>
                <option value="FAILED">Failed</option>
                <option value="RUNNING">In progress</option>
              </select></label>
          </div>
          <button className="btn btn-ghost btn-sm posts-refresh" id="posts-refresh" type="button" onClick={reload}>{REFRESH_ICON}Refresh</button>
        </div>
        <div className="posts-head" aria-hidden="true"><span>Topic</span><span>Date</span><span>Type</span><span>Platforms</span><span>Status</span></div>
        <div id="posts-list" className="list">{list}</div>
        <div className="pager" id="posts-pager">
          {showPager ? (
            <>
              <button type="button" className="btn btn-ghost btn-sm" disabled={page.offset === 0} onClick={() => setOffset(Math.max(0, page.offset - page.limit))}>← Newer</button>
              <span className="muted">{`${page.offset + 1}–${Math.min(page.total, page.offset + page.limit)} of ${page.total}`}</span>
              <button type="button" className="btn btn-ghost btn-sm" disabled={page.offset + page.limit >= page.total} onClick={() => setOffset(page.offset + page.limit)}>Older →</button>
            </>
          ) : null}
        </div>
      </div>
      {detailId ? <PostDetail key={detailId} executionId={detailId} onClose={() => setDetailId(null)} onDone={reload} /> : null}
    </section>
  );
}
