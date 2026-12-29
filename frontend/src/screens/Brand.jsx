import { useEffect, useRef, useState } from "react";
import { api, errorCode } from "../api.js";
import { MAX_BRANDS, splitLines } from "../lib/format.js";
import { useToast } from "../components/Toast.jsx";
import { useConfirm } from "../components/Dialog.jsx";
import { WebsiteBlockedDialog } from "../components/WebsiteBlockedDialog.jsx";
import { useSession } from "../session.jsx";

const EMPTY = { name: "", website_url: "", product: "", audience: "", voice: "", facts: "", pillars: "", competitors: "", avoid: "", use: true };

const toForm = (p) => ({
  name: p.name || "",
  website_url: p.website_url || "",
  product: p.product || "",
  audience: p.audience || "",
  voice: p.voice || "",
  facts: (p.key_facts || []).join("\n"),
  pillars: (p.content_pillars || []).join("\n"),
  competitors: (p.competitors || []).join(", "),
  avoid: p.avoid || "",
  use: p.use_in_posts !== false,
});

const norm = (t) => String(t).toLowerCase().replace(/\W+/g, " ").trim();

/** The lines of `first`, then the lines of `then` not already there (same words, case ignored), at most `max`. */
function mergeLines(first, then, max) {
  const seen = new Set();
  const out = [];
  for (const line of [...first, ...then]) {
    const key = norm(line);
    if (key && !seen.has(key)) { seen.add(key); out.push(line.trim()); }
  }
  return out.slice(0, max);
}

export default function Brand() {
  const toast = useToast();
  const confirm = useConfirm();
  const { brands, brandId, reloadBrands } = useSession();
  const [list, setList] = useState(brands);
  const [editing, setEditing] = useState(null); // brand id, or null for a new brand
  const [analysis, setAnalysis] = useState(null);
  const [website, setWebsite] = useState("");
  const [form, setForm] = useState({ ...EMPTY });
  const [analyzing, setAnalyzing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [analyzeError, setAnalyzeError] = useState("");
  const [error, setError] = useState("");
  const [justSaved, setJustSaved] = useState(null);
  const [blocked, setBlocked] = useState(null); // {site}: the website refused reading, the user picks what to do
  const [fromSearch, setFromSearch] = useState(false); // the draft below came from web search results
  const [readInfo, setReadInfo] = useState(null); // {notes, pages, dropped}: what the last reading found and left out
  const websiteRef = useRef(null);
  const formRef = useRef(null);

  const current = list.find((b) => b.brand_id === editing) || null;
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));

  function newBrand(nextList = list) {
    setEditing(null);
    setAnalysis(null);
    setWebsite("");
    setForm(toForm({ use_in_posts: true }));
    setFromSearch(false);
    setReadInfo(null);
    setAnalyzeError("");
    setError("");
    setList(nextList);
    websiteRef.current?.focus();
  }

  function editBrand(id, nextList = list) {
    const b = nextList.find((x) => x.brand_id === id);
    if (!b) { newBrand(nextList); return; }
    setEditing(id);
    setAnalysis(null);
    setWebsite(b.website_url || "");
    setForm(toForm(b));
    setFromSearch(false);
    setReadInfo(null);
    setAnalyzeError("");
    setError("");
    setList(nextList);
  }

  useEffect(() => {
    let alive = true;
    (async () => {
      const fresh = await reloadBrands();
      if (!alive) return;
      if (!fresh.length) newBrand(fresh);
      else editBrand(fresh.some((b) => b.brand_id === brandId) ? brandId : fresh[0].brand_id, fresh);
    })();
    return () => { alive = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function analyze(useSearch = false) {
    const site = website.trim();
    if (!site) { setAnalyzeError("Paste the website address first."); return; }
    setAnalyzeError("");
    setBlocked(null);
    setAnalyzing(true);
    try {
      const result = await api("/api/brands/analyze", { method: "POST", json: { website: site, use_search: useSearch } });
      setFromSearch(result.source === "search");
      setAnalysis({ theme_color: result.theme_color, logo_urls: result.logo_urls });
      const draft = { ...result.draft };
      let dropped = [];
      if (editing) {
        if (current?.use_in_posts !== undefined) draft.use_in_posts = current.use_in_posts;
        draft.avoid = form.avoid;
        // Reading again adds to the brand: the facts already here stay, new ones from the site are added after them
        draft.key_facts = mergeLines(splitLines(form.facts), draft.key_facts || [], 30);
        // Themes are the new reading's (each one has facts behind it); earlier ones not kept are listed to re-add
        const fresh = new Set((draft.content_pillars || []).map(norm));
        dropped = splitLines(form.pillars).filter((t) => !fresh.has(norm(t)));
      }
      setReadInfo({ notes: result.notes || [], pages: result.pages_read || [], dropped });
      setForm(toForm(draft));
      setWebsite(result.draft.website_url || site);
      toast(result.source === "search" ? "Drafted from web search results. Check every detail, then save."
        : "Done. Check the details, then save.", "info");
      setTimeout(() => formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }), 0);
    } catch (err) {
      if (errorCode(err) === "website_blocked") {
        setBlocked({ site: err.body.detail.website || site }); // ask: web search results, or fill in the fields
      } else {
        setAnalyzeError(err.message);
      }
    } finally {
      setAnalyzing(false);
    }
  }

  async function save(event) {
    event.preventDefault();
    const body = {
      name: form.name.trim(),
      website_url: form.website_url.trim() || null,
      product: form.product.trim(),
      audience: form.audience.trim(),
      voice: form.voice.trim(),
      key_facts: splitLines(form.facts),
      content_pillars: splitLines(form.pillars),
      competitors: form.competitors.split(",").map((s) => s.trim()).filter(Boolean),
      avoid: form.avoid.trim(),
      use_in_posts: form.use,
    };
    if (!body.name) { setError("Give the brand a name."); return; }
    if (analysis) Object.assign(body, analysis);
    setError("");
    setSaving(true);
    const creating = editing === null;
    const firstBrand = !list.length;
    try {
      const saved = creating
        ? await api("/api/brands", { method: "POST", json: body })
        : await api(`/api/brands/${encodeURIComponent(editing)}`, { method: "PUT", json: body });
      // a new brand is usually the one to post for next
      const fresh = await reloadBrands(creating ? saved.brand_id : brandId);
      editBrand(saved.brand_id, fresh);
      setJustSaved(saved.brand_id);
      toast(`@${saved.name} saved`, "success");
      if (firstBrand) window.location.hash = "#feed";
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    const b = current;
    if (!b) return;
    const ok = await confirm({
      title: `Delete @${b.name}?`,
      text: `Delete @${b.name}? Its posts and schedules stay, but you can no longer switch to it.`,
      confirmLabel: "Delete brand",
    });
    if (!ok) return;
    try {
      await api(`/api/brands/${encodeURIComponent(b.brand_id)}`, { method: "DELETE" });
      const fresh = await reloadBrands(brandId === b.brand_id ? null : brandId);
      toast(`@${b.name} deleted`, "success");
      if (!fresh.length) newBrand(fresh);
      else editBrand(fresh.some((x) => x.brand_id === brandId) ? brandId : fresh[0].brand_id, fresh);
    } catch (err) { toast(err.message, "error"); }
  }

  const full = list.length >= MAX_BRANDS;

  return (
    <section className="view" id="view-brand">
      <div className="hero">
        <h1 id="brand-title">{editing ? "Your brands" : list.length ? "Add a brand" : "Set up your first brand"}</h1>
        <p>Paste a brand's website once. We learn what it sells, who it's for and how it sounds, and its posts use it.</p>
      </div>
      <div className="brand-chips" id="brand-chips" aria-label="Saved brands">
        {list.map((b) => (
          <button key={b.brand_id} type="button" title={b.is_default ? "Your first brand" : ""}
            className={`mention${b.brand_id === editing ? " active" : ""}${b.brand_id === justSaved ? " just-saved" : ""}`}
            onClick={() => editBrand(b.brand_id)}>
            <span className="at">@</span>{b.name}
          </button>
        ))}
        <button type="button" className={`mention add${editing === null ? " active" : ""}`}
          title={full ? `You can have up to ${MAX_BRANDS} brands` : ""} disabled={full} onClick={() => newBrand()}>
          + New brand
        </button>
      </div>

      <div className="card brand-analyze">
        <label className="field"><span id="brand-website-label">{current ? `@${current.name}'s website` : "The new brand's website"}</span>
          <div className="input-row">
            <input type="text" id="brand-website" ref={websiteRef} placeholder="https://yourbrand.com" maxLength={500} autoComplete="url"
              value={website} onChange={(e) => setWebsite(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); analyze(); } }} />
            <button className="btn btn-primary" type="button" id="brand-analyze" disabled={analyzing} onClick={() => analyze()}>
              {analyzing
                ? <><span className="spinner" aria-hidden="true"></span>Reading the website…</>
                : current ? "Read it again" : "Read the website"}
            </button>
          </div>
          <small>Takes about half a minute. You can edit everything before saving.</small>
        </label>
        <div className="form-error" id="brand-analyze-error" role="alert" hidden={!analyzeError}>{analyzeError}</div>
        {readInfo && (readInfo.pages.length > 1 || readInfo.notes.length || readInfo.dropped.length) ? (
          <div className="banner banner-info" id="brand-read-info" role="status">
            <div>
              {readInfo.pages.length > 1 ? <p>{`Read ${readInfo.pages.length} pages of the site: `}
                {readInfo.pages.map((u) => { try { return new URL(u).pathname || "/"; } catch { return u; } }).join(", ")}</p> : null}
              {readInfo.notes.length ? <ul>{readInfo.notes.map((n) => <li key={n}>{n}</li>)}</ul> : null}
              {readInfo.dropped.length ? <p>{`Themes from before that the site no longer backs with facts (add them back if you want): ${readInfo.dropped.join("; ")}`}</p> : null}
            </div>
          </div>
        ) : null}
        {fromSearch ? (
          <p className="search-draft-note" id="brand-search-note" role="status">
            Drafted from web search results, because the website blocks automated reading. Search snippets are short and
            can be out of date: check every field before you save.
          </p>
        ) : null}
      </div>

      <WebsiteBlockedDialog open={Boolean(blocked)} site={blocked?.site}
        manualLabel="Fill in the fields myself"
        onClose={() => setBlocked(null)}
        onSearch={() => analyze(true)}
        onManual={() => {
          const site = blocked?.site || website.trim();
          setBlocked(null);
          setFromSearch(false);
          setForm((cur) => ({ ...cur, website_url: cur.website_url || site }));
          setTimeout(() => {
            formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
            document.getElementById("bf-name")?.focus();
          }, 0);
        }} />

      <form id="brand-form" ref={formRef} className="card stack brand-form" noValidate onSubmit={save}>
        <div className="row-2">
          <label className="field"><span>Brand name</span><input type="text" id="bf-name" maxLength={120} required value={form.name} onChange={set("name")} /></label>
          <label className="field"><span>Website</span><input type="text" id="bf-website" maxLength={500} value={form.website_url} onChange={set("website_url")} /></label>
        </div>
        <label className="field"><span>What it sells</span>
          <textarea id="bf-product" maxLength={600} rows={2} value={form.product} onChange={set("product")}></textarea></label>
        <label className="field"><span>Who it's for</span><input type="text" id="bf-audience" maxLength={400} value={form.audience} onChange={set("audience")} /></label>
        <label className="field"><span>How it sounds</span><input type="text" id="bf-voice" maxLength={300} placeholder="e.g. friendly, plain-spoken, a little playful" value={form.voice} onChange={set("voice")} /></label>
        <label className="field"><span>Facts posts may use <em>(one per line)</em></span>
          <textarea id="bf-facts" rows={4} value={form.facts} onChange={set("facts")}></textarea>
          <small>Posts only claim what's listed here, so nothing about the product is made up.</small></label>
        <label className="field"><span>Themes to post about <em>(one per line)</em></span>
          <textarea id="bf-pillars" rows={4} value={form.pillars} onChange={set("pillars")}></textarea>
          <small>The feed takes turns through these, so posts don't repeat themselves.</small></label>
        <label className="field"><span>Competitors <em>(comma separated, never named in posts)</em></span>
          <input type="text" id="bf-competitors" value={form.competitors} onChange={set("competitors")} /></label>
        <label className="field"><span>Never say <em>(optional)</em></span>
          <input type="text" id="bf-avoid" maxLength={600} placeholder="e.g. no discounts, no medical claims" value={form.avoid} onChange={set("avoid")} /></label>
        <label className="check"><input type="checkbox" id="bf-use" checked={form.use} onChange={(e) => setForm((f) => ({ ...f, use: e.target.checked }))} /> Write every post for this brand in its voice (Create page and schedules too)</label>
        <div className="form-error" id="brand-error" role="alert" hidden={!error}>{error}</div>
        <div className="brand-actions">
          <button className="btn btn-danger" type="button" id="brand-delete" hidden={!current || !!current.is_default} onClick={remove}>Delete brand</button>
          <button className="btn btn-primary" type="submit" id="brand-save" disabled={saving}>Save brand</button>
        </div>
      </form>
    </section>
  );
}
