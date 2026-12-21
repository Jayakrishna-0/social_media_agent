import { Dialog } from "./Dialog.jsx";

/* The website refused automated reading (bot protection such as Cloudflare).
   The user chooses: use web search results about the site, or fill things in themselves.

   <WebsiteBlockedDialog open site="https://example.com" searchAvailable
     manualLabel="Fill in the fields myself" onSearch={...} onManual={...} onClose={...} /> */
export function WebsiteBlockedDialog({ open, site, searchAvailable = true, manualLabel, manualHint, onSearch, onManual, onClose }) {
  return (
    <Dialog open={open} onClose={onClose} className="confirm-dialog blocked-dialog" role="alertdialog"
      aria-labelledby="blocked-title" aria-describedby="blocked-text">
      <div className="confirm-body">
        <h2 id="blocked-title"><span aria-hidden="true">⚠️ </span>This website blocks automated reading</h2>
        <p className="muted" id="blocked-text">
          <strong>{site}</strong> didn’t let the app read its pages (it uses bot protection).
          {searchAvailable
            ? " You can use what web search results say about it instead. They are short snippets, so check the facts."
            : " Web search is not set up on the server, so please fill things in yourself."}
        </p>
        {manualHint ? <p className="muted blocked-hint">{manualHint}</p> : null}
      </div>
      <div className="confirm-actions">
        <button className="btn btn-ghost" type="button" onClick={onManual} autoFocus={!searchAvailable}>{manualLabel}</button>
        {searchAvailable ? (
          <button className="btn btn-primary" type="button" id="blocked-use-search" autoFocus onClick={onSearch}>
            Use web search results
          </button>
        ) : null}
      </div>
    </Dialog>
  );
}
