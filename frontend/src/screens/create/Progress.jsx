import { api } from "../../api.js";
import { RUNNING, STEPS, sleep } from "../../lib/format.js";

const LABEL = { COMPLETED: "Done", RUNNING: "Running", FAILED: "Failed", SKIPPED: "Skipped", PENDING: "Pending" };
const CLASS = { COMPLETED: "done", RUNNING: "running", FAILED: "failed", SKIPPED: "skipped" };
const MARK = { COMPLETED: "✓", FAILED: "×", SKIPPED: "–" };

const FINISHED = new Set(["COMPLETED", "FAILED", "SKIPPED"]);

/** The steps to list, [key, label, state], ticked strictly from top to bottom.
 *  The server writes the captions while the image and video are being made, so a later step can finish first:
 *  it stays Pending here until every step above it has finished. */
export function stepsInOrder(steps = {}, { image = true, video = true } = {}) {
  const listed = STEPS.filter(([key]) => (key !== "image" || image) && (key !== "video" || video));
  const stateOf = (key) => steps[key] || "PENDING";
  const current = listed.findIndex(([key]) => !FINISHED.has(stateOf(key)));
  const started = listed.some(([key]) => stateOf(key) !== "PENDING");
  return listed.map(([key, label], i) => {
    if (current === -1 || i < current) return [key, label, stateOf(key)];
    return [key, label, i === current && started ? "RUNNING" : "PENDING"];
  });
}

/** The pipeline steps with their state. `image` / `video`: whether this post has one (its step is left out otherwise). */
export function ExecutionSteps({ steps = {}, errors = [], image = true, video = true }) {
  return (
    <ol className="steps">
      {stepsInOrder(steps, { image, video }).map(([key, label, state]) => {
        const mark = state === "RUNNING" ? <span className="spinner" />
          : MARK[state] || (state === "PENDING" ? <span className="dot-pending" /> : "");
        return (
          <li key={key} className={CLASS[state] || ""}>
            <div className="step-row">
              <span className="dot" aria-hidden="true">{mark}</span>
              <span className="step-label">{label}</span>
              <span className="step-state">{LABEL[state] || state}</span>
            </div>
            {state === "FAILED" && errors.length ? <small className="step-error">{errors[errors.length - 1]}</small> : null}
          </li>
        );
      })}
    </ol>
  );
}

/** Polls the execution until it is no longer running, then returns the full record.
 *  onUpdate(status) is called on every poll; isCancelled() stops the loop (returns null). */
export async function followExecution(executionId, onUpdate, isCancelled = () => false) {
  for (;;) {
    let status;
    try {
      status = await api(`/api/posts/status/${encodeURIComponent(executionId)}`);
    } catch (err) {
      if (isCancelled()) return null;
      if (err.status === 0) { await sleep(3000); continue; }
      throw err;
    }
    if (isCancelled()) return null;
    onUpdate?.(status);
    if (!RUNNING.has(status.status)) break;
    await sleep(1500);
  }
  return api(`/api/posts/${encodeURIComponent(executionId)}`);
}

/** The "Creating your post…" card. */
export function Progress({ steps, errors, image = true, video }) {
  return (
    <div className="card">
      <div className="card-head progress-head">
        <h2>Creating your post…</h2>
        <span className="progress-badge"><span className="progress-dot" aria-hidden="true" />In progress</span>
      </div>
      <ExecutionSteps steps={steps} errors={errors} image={image} video={Boolean(video)} />
      <p className="progress-note">
        <span className="progress-i" aria-hidden="true">i</span>
        {video
          ? "With a video this takes 3 to 6 minutes. You can leave this page; the post continues in the background."
          : "This usually takes under a minute. You can leave this page; the post continues in the background."}
      </p>
    </div>
  );
}
