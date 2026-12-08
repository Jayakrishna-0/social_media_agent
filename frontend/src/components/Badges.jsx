import { useEffect, useState } from "react";
import { mediaUrl } from "../api.js";

const EXEC = {
  COMPLETED: ["badge-ok", "Published"],
  PARTIALLY_COMPLETED: ["badge-warn", "Partly published"],
  AWAITING_APPROVAL: ["badge-warn", "Needs approval"],
  FAILED: ["badge-bad", "Failed"],
  CANCELLED: ["badge-muted", "Cancelled"],
  RUNNING: ["badge-info", "In progress"],
  PENDING: ["badge-info", "Waiting"],
  SCHEDULED: ["badge-info", "Scheduled"],
};
const DEST = {
  PUBLISHED: ["badge-ok", "Published"],
  FAILED: ["badge-bad", "Failed"],
  UNSUPPORTED: ["badge-muted", "Not supported"],
  SKIPPED: ["badge-muted", "Skipped"],
  PENDING: ["badge-info", "Sending"],
};

export function ExecBadge({ status }) {
  const [cls, label] = EXEC[status] || ["badge-muted", status];
  return <span className={`badge ${cls}`}>{label}</span>;
}

export function DestBadge({ status }) {
  const [cls, label] = DEST[status] || ["badge-muted", status];
  return <span className={`badge ${cls}`}>{label}</span>;
}

export function EmptyState({ title, text, action }) {
  return (
    <div className="empty-state">
      <strong>{title}</strong>
      <span>{text}</span>
      {action ? <div className="preview-tools">{action}</div> : null}
    </div>
  );
}

/* An image stored on the server (e.g. "generated_images/x.png"), fetched through /api/media. */
export function MediaImage({ path, alt = "", className, onMissing, ...rest }) {
  const [src, setSrc] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    setSrc(""); setFailed(false);
    mediaUrl(path).then((url) => { if (!alive) return; if (url) setSrc(url); else { setFailed(true); onMissing?.(); } });
    return () => { alive = false; };
  }, [path]); // eslint-disable-line react-hooks/exhaustive-deps
  if (failed) return <p className="muted">Image could not be loaded.</p>;
  return src ? <img src={src} alt={alt} className={className} {...rest} /> : null;
}
