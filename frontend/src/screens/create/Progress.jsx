import { api } from "../../api.js";
import { RUNNING, STEPS, sleep } from "../../lib/format.js";

const LABEL = { COMPLETED: "Done", RUNNING: "Running", FAILED: "Failed", SKIPPED: "Skipped", PENDING: "Pending" };
const CLASS = { COMPLETED: "done", RUNNING: "running", FAILED: "failed", SKIPPED: "skipped" };
const MARK = { COMPLETED: "✓", FAILED: "×", SKIPPED: "–" };

/** The classic renderSteps: the pipeline steps with their state. */
export function ExecutionSteps({ steps = {}, errors = [] }) {
  return (
    <ol className="steps">
      {STEPS.map(([key, label]) => {
        const state = steps[key] || "PENDING";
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
export function Progress({ steps, errors, video }) {
  return (
    <div className="card">
      <div className="card-head progress-head">
        <h2>Creating your post…</h2>
        <span className="progress-badge"><span className="progress-dot" aria-hidden="true" />In progress</span>
      </div>
      <ExecutionSteps steps={steps} errors={errors} />
      <p className="progress-note">
        <span className="progress-i" aria-hidden="true">i</span>
        {video
          ? "With a video this takes 3 to 6 minutes. You can leave this page; the post continues in the background."
          : "This usually takes under a minute. You can leave this page; the post continues in the background."}
      </p>
    </div>
  );
}
