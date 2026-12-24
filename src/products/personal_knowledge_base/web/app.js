import { $, action, api as call, busy, el, say, showUser } from "/static/common.js";
import { noteLink, renderMarkdown } from "./markdown.js";

const api = (path, ...rest) => call("/personal-knowledge-base" + path, ...rest);
const POLL_MS = 1200, PAGE = 50;
const view = $("view");
let visit = 0; // Grows with each page change, so a late reply never draws over a newer page.

const soft = (textContent) => el("p", { className: "soft", textContent });
const note = (textContent) => el("p", { className: "note", textContent });
const day = (d) => (d ? new Date(d + "T12:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "no date");
const badge = (n) => el("span", { className: n.shared ? "lock shared" : "lock", textContent: n.shared ? (n.mine ? "Shared by you" : `Shared by ${n.author}`) : "Only you" });
const pause = () => new Promise((done) => setTimeout(done, POLL_MS));
const draw = (...parts) => view.replaceChildren(...parts.flat().filter(Boolean));

// Reads `path` until `done` says so, and stops when the person opens another page.
async function follow(path, done) {
  const here = visit;
  for (;;) {
    await pause();
    if (visit !== here) return null;
    const state = await api(path);
    if (visit !== here) return null;
    if (done(state)) return state;
  }
}
const copyLink = (text) => action("Copy link", async (e) => { try { await navigator.clipboard.writeText(text); e.target.textContent = "Copied"; } catch { say("Could not copy. Select the text instead.", true); } });
const dismiss = (key, box) => action("Dismiss", (e) => busy(e.target, "", async () => { await api("/dismissals", "POST", { key }); box().remove(); }));

function highlight(text, query) {
  const words = [...new Set(query.toLowerCase().match(/[\p{L}\p{N}]{3,}/gu) || [])].map((w) => w.slice(0, Math.max(4, w.length - 2)));
  if (!words.length) return [text];
  return text.split(new RegExp(`((?<![\\p{L}\\p{N}])(?:${words.join("|")})[\\p{L}\\p{N}]*)`, "giu")).map((part, i) => (i % 2 ? el("mark", { textContent: part }) : part));
}

// Search
function searchPage(params) {
  const query = params.get("q") ?? "", mode = params.get("mode") ?? "hybrid";
  const input = el("input", { type: "search", ariaLabel: "Search your notes", placeholder: "Search by words or by meaning", required: true, maxLength: 500, value: query });
  const pick = el("select", { ariaLabel: "Search type" }, ...[["hybrid", "Words and meaning"], ["keyword", "Words"], ["semantic", "Meaning"]].map(([value, textContent]) => el("option", { value, textContent, selected: value === mode })));
  const form = el("form", { className: "find" }, input, pick, el("button", { className: "main", textContent: "Search" })), out = el("div", {});
  form.onsubmit = (e) => { e.preventDefault(); const next = `#search?${new URLSearchParams({ q: input.value, mode: pick.value })}`; if (location.hash === next) route(); else location.hash = next; };
  draw(el("h1", { textContent: "Find a note" }), form, out);
  if (!query) { out.append(soft("Try a question in your own words. The exact words do not have to be in the note.")); welcome(out); return input.focus(); }
  return search(query, mode, out);
}
async function search(q, mode, out) {
  const path = `/search?${new URLSearchParams({ q, mode })}`, here = visit;
  const show = (r) => out.replaceChildren(...[r.meaning === "pending" && soft("These notes contain your words. Looking for notes with the same meaning…"), r.meaning === "partial" && soft("Some notes are still being prepared for search by meaning."),
    ...r.results.map((x) => el("div", { className: "hit" }, el("h2", {}, noteLink(x.note_id, x.title)), el("p", {}, ...highlight(x.snippet, q)), el("small", { textContent: `${x.path}, line ${x.line}. Found by ${x.found_by.map((f) => (f === "semantic" ? "meaning" : "words")).join(" and ")}.` }))),
    !r.results.length && r.meaning !== "pending" && el("p", { textContent: "Nothing found. Try other words, or search by meaning." })].filter(Boolean));
  const first = await api(path);
  if (visit !== here) return;
  show(first);
  if (first.meaning !== "pending") return;
  follow(path, (r) => r.meaning !== "pending").then((r) => r && show(r), (e) => say(e.message, true));
}
async function welcome(out) {
  const here = visit, notes = await api("/notes?limit=1").catch(() => null);
  if (visit === here && notes && !notes.length) out.replaceChildren(el("p", {}, "There are no notes yet. ", el("a", { href: "#add", textContent: "Add your notes" }), " or try the example."), exampleButton());
}
const exampleButton = () => action("Add 22 example notes", (e) => busy(e.target, "Adding…", async () => { const done = await finishImport(await api("/imports/example", "POST")); if (done) location.hash = "#notes"; return done && summary(done); }));

// Notes
async function notesPage(params) {
  const mine = params.get("mine") === "1", tag = params.get("tag") ?? "", here = visit, list = el("div", {});
  const go = (next) => { location.hash = `#notes?${new URLSearchParams(next)}`; };
  const only = el("input", { type: "checkbox", checked: mine, onchange: () => go({ ...(only.checked && { mine: "1" }), ...(tag && { tag }) }) });
  const load = async (before) => {
    const query = new URLSearchParams({ limit: PAGE, mine, ...(tag && { tag }), ...(before && { before }) }), notes = await api(`/notes?${query}`);
    if (visit !== here) return;
    more.hidden = notes.length < PAGE; more.last = notes.at(-1)?.id;
    list.append(...notes.map((n) => el("div", { className: "hit" }, el("h2", {}, noteLink(n.id, n.title), " ", badge(n)), el("small", {}, `${n.path}, ${day(n.noted_on)}. `, ...n.tags.flatMap((t) => [el("a", { href: `#notes?${new URLSearchParams({ tag: t })}`, textContent: `#${t}` }), " "])))));
    if (!before && !notes.length) list.append(el("p", {}, "No notes here. ", el("a", { href: "#add", textContent: "Add some." })));
  };
  const more = action("Show older", (e) => busy(e.target, "Loading…", () => load(more.last))); more.hidden = true;
  draw(el("h1", { textContent: tag ? `Notes tagged #${tag}` : "Notes" }), el("div", { className: "row" }, el("label", {}, only, " Only my notes"), tag && action("Show all tags", () => go({}))), list, more);
  await load();
}
async function notePage(_, id) {
  const here = visit, n = await api(`/notes/${id}`), related = el("div", {}, soft("Looking…"));
  if (visit !== here) return;
  const share = action(n.shared ? "Make private" : "Share with my organization", (e) => { if (confirm(n.shared ? "Only you will be able to read this note. Continue?" : "Everyone in your organization will be able to read this note. Continue?")) busy(e.target, "Saving…", async () => { await api(`/notes/${id}/sharing`, "PUT", { shared: !n.shared }); await route(); }); });
  const remove = action("Delete", (e) => { if (confirm(`Delete “${n.title}”?`)) busy(e.target, "Deleting…", async () => { await api(`/notes/${id}`, "DELETE"); location.hash = "#notes"; }); });
  draw(el("h1", { textContent: n.title }), el("p", {}, badge(n), " ", el("small", { textContent: [day(n.noted_on), n.path, ...n.tags.map((t) => "#" + t)].join("  ") })),
    el("div", { className: "row" }, n.editable && action("Edit", () => editor(n)), n.mine && share, n.editable && remove),
    el("div", { className: "reader" }, el("article", {}, ...renderMarkdown(n.body, n.links)), el("div", {}, el("h3", { textContent: "Linked from" }), n.backlinks.length ? el("ul", {}, ...n.backlinks.map((b) => el("li", {}, noteLink(b.id, b.title)))) : soft("No notes link here."), el("h3", { textContent: "Related, not linked" }), related)));
  const found = await api(`/notes/${id}/related`);
  related.replaceChildren(...[!found.by_meaning && soft("Compared by words only, until this note is prepared for search by meaning."), ...found.related.map((r) => { const box = el("div", { className: "hit" }, noteLink(r.note_id, r.title), r.shared_words.length > 0 && el("p", { className: "soft", textContent: `Shares: ${r.shared_words.join(", ")}` }), el("div", { className: "row" }, copyLink(r.insert), dismiss(r.key, () => box))); return box; }), !found.related.length && soft("None found.")].filter(Boolean));
}
function editor(n) {
  const path = el("input", { required: true, maxLength: 300, value: n.path, disabled: !n.mine }), text = el("textarea", { className: "markdown", rows: 20, value: n.content });
  const form = el("form", { className: "stack" }, el("label", {}, "File name", path), el("label", {}, "Markdown text", text), el("div", { className: "row" }, el("button", { className: "main", textContent: "Save" }), action("Cancel", () => route())));
  form.onsubmit = (e) => { e.preventDefault(); busy(e.submitter, "Saving…", async () => { await api(`/notes/${n.id}`, "PUT", { path: path.value, content: text.value, version: n.version }); await route(); }); };
  draw(el("h1", { textContent: `Edit ${n.title}` }), form);
  text.focus({ preventScroll: true });
}

// Ask
const NAMES = { contradiction: "Contradiction", changed_over_time: "Changed over time", compatible: "No conflict" };
function answerBox(a) {
  const box = el("div", { className: "hit" });
  const fill = (x) => box.replaceChildren(...[el("h2", { textContent: x.question }), x.status === "working" && soft("Reading your notes. This can take a minute."), x.error && note(`No answer: ${x.error}${x.passages.length ? " These passages are the closest." : ""}`), x.hidden && note("Parts of this answer are left out, because a note was deleted or is private now."),
    ...x.statements.map((s) => el("div", { className: "claim" }, s.text, ...s.citations.map((c) => el("q", {}, `${c.quote} `, noteLink(c.note_id, c.title))))), x.missing && soft(`Not in your notes: ${x.missing}`), ...x.rejected.map(note),
    x.passages.length > 0 && el("details", { open: Boolean(x.error) }, el("summary", { textContent: `Passages used (${x.passages.length})` }), ...x.passages.map((p) => el("p", {}, noteLink(p.note_id, p.title), `: ${p.text}`))),
    x.status !== "working" && el("div", { className: "row" }, action("Delete answer", (e) => busy(e.target, "Deleting…", async () => { await api(`/answers/${x.id}`, "DELETE"); box.remove(); })))].filter(Boolean));
  fill(a);
  if (a.status === "working") follow(`/answers/${a.id}`, (x) => x.status !== "working").then((x) => x && fill(x), (e) => say(e.message, true));
  return box;
}
async function askPage() {
  const here = visit, old = await api("/answers");
  if (visit !== here) return;
  const input = el("input", { ariaLabel: "Your question", placeholder: "How long do I wait between coats of oil?", required: true, minLength: 3, maxLength: 1000 }), list = el("div", {}, ...old.map(answerBox));
  const form = el("form", { className: "find ask" }, input, el("button", { className: "main", textContent: "Ask" }));
  form.onsubmit = (e) => { e.preventDefault(); busy(e.submitter, "", async () => { list.prepend(answerBox(await api("/answers", "POST", { question: input.value }))); input.value = ""; }); };
  draw(el("h1", { textContent: "Ask your notes" }), soft("Claude reads the 8 closest passages, which are sent to Anthropic. Every sentence must quote a note, or it is removed. Only you can see your questions and answers."), form, list);
}

// Links and conflicts come from one report
async function reportPage(title, intro, parts) {
  const here = visit;
  let report = await api("/report");
  if (visit !== here) return;
  const show = (r) => {
    const working = r.status === "working", check = action(r.looked_at ? "Check again" : "Check my notes", () => start(check), "main");
    check.disabled = working;
    draw(el("h1", { textContent: title }), soft(intro), el("div", { className: "row" }, check, r.looked_at && el("small", { textContent: `Last checked ${new Date(r.looked_at).toLocaleString()}, ${r.notes} notes.` })),
      working && note("Checking your notes. This can take a minute."), r.error && note(r.error), r.outdated && !working && note("Notes have changed since this check. Suggestions about changed notes are hidden until you check again."),
      !r.complete && note("You have too many notes to compare them all. The most recent ones were checked."), r.looked_at && parts(r, reload));
  };
  const reload = async () => { const r = await api("/report"); if (visit === here) show(r); };
  const wait = () => follow("/report", (r) => r.status !== "working").then((r) => r && show(r), (e) => say(e.message, true));
  const start = (button) => busy(button, "", async () => { report = await api("/report", "POST"); show(report); wait(); });
  show(report);
  if (report.status === "working") wait();
}
const linksPage = () => reportPage("Links worth adding", "These notes name another note without linking to it. Copy a link and paste it into your note.", (r) => [
  ...r.mentions.map((m) => { const box = el("div", { className: "hit" }, el("h2", {}, noteLink(m.note_id, m.title), " mentions ", noteLink(m.target_id, m.target_title)), el("p", { textContent: m.quote }), el("div", { className: "row" }, el("code", { textContent: m.insert }), copyLink(m.insert), dismiss(m.key, () => box))); return box; }), !r.mentions.length && el("p", { textContent: "No unlinked mentions." }),
  el("h2", { textContent: `Broken links (${r.broken.length})` }), el("ul", {}, ...r.broken.map((b) => el("li", {}, noteLink(b.note_id, b.title), ": ", el("code", { textContent: b.link })))),
  el("h2", { textContent: `Notes without links (${r.orphans.length})` }), el("ul", {}, ...r.orphans.map((o) => el("li", {}, noteLink(o.note_id, o.title))))]);
const conflictsPage = () => reportPage("Do these agree?", "Simple rules compare similar sentences for different numbers, dates and opposites. They can be wrong, and they miss conflicts written in other words.", (r, reload) => [
  ...r.conflicts.map((c) => conflictBox(c, reload)), !r.conflicts.length && el("p", { textContent: "No conflicts found." })]);
function conflictBox(c, reload) {
  const side = (s) => el("div", {}, noteLink(s.note_id, s.title), el("small", { textContent: `  ${day(s.noted_on)}` }), el("p", { textContent: s.text }));
  const v = c.verdict, slot = el("div", {}), ask = action(v ? "Ask Claude again" : "Ask Claude", (e) => busy(e.target, "", async () => { await api(`/conflicts/${c.key}/judgement`, "POST"); await reload(); }));
  if (v?.status === "working") { ask.disabled = true; slot.append(soft("Claude is reading both statements…")); follow("/report", (r) => r.conflicts.find((x) => x.key === c.key)?.verdict?.status !== "working").then((r) => r && reload(), (e) => say(e.message, true)); }
  if (v?.error) slot.append(note(`No judgement: ${v.error}`));
  if (v?.relation) slot.append(el("p", {}, el("strong", { textContent: `${NAMES[v.relation]}. ` }), v.explanation), v.quotes_verified ? "" : note("Claude's quotes do not match the notes, so do not rely on this explanation."));
  const box = el("section", { className: "hit" }, el("h2", { textContent: c.why[0].toUpperCase() + c.why.slice(1) }), el("div", { className: "pair" }, side(c.first), side(c.second)), c.newer && soft(`“${c.newer}” is newer.`), slot, el("div", { className: "row" }, ask, el("small", { textContent: "Sends these two statements to Anthropic." }), dismiss(c.key, () => box)));
  return box;
}

// Add
const summary = (s) => `${s.added} added, ${s.updated} updated, ${s.removed} removed, ${s.unchanged} unchanged.`;
async function finishImport(state) { const done = state.status === "working" ? await follow(`/imports/${state.id}`, (s) => s.status !== "working") : state; if (done?.error) throw new Error(done.error); return done; }
function addPage() {
  const out = el("div", {}), check = (name, text) => el("label", { className: "check" }, el("input", { type: "checkbox", name, value: "true" }), text);
  const files = el("form", { className: "stack" }, el("label", { className: "file" }, "Markdown files, or a zip file of your notes folder", el("input", { type: "file", name: "files", multiple: true, required: true, accept: ".md,.zip" })),
    check("shared", "Share new notes with my organization. Notes you already have keep their setting."), check("remove_missing", "This is my whole folder: delete my notes that are not in it."), el("div", { className: "row" }, el("button", { className: "main", textContent: "Upload" }), exampleButton()));
  files.onsubmit = (e) => {
    e.preventDefault();
    if (files.elements.remove_missing.checked && !confirm("Your notes that are not in this upload will be deleted. Continue?")) return;
    busy(e.submitter, "Reading your notes…", async () => {
      out.replaceChildren();
      const done = await finishImport(await api("/imports", "POST", new FormData(files)));
      if (!done) return "";
      files.reset();
      if (done.skipped_count) out.replaceChildren(el("h3", { textContent: `${done.skipped_count} file(s) were not read` }), el("ul", {}, ...done.skipped.map((s) => el("li", { textContent: `${s.path}: ${s.reason}` }))));
      return summary(done);
    });
  };
  const path = el("input", { required: true, maxLength: 300, placeholder: "ideas/bread.md" }), text = el("textarea", { className: "markdown", rows: 12, required: true, maxLength: 200000 }), shared = el("input", { type: "checkbox" });
  const write = el("form", { className: "stack" }, el("label", {}, "File name", path), el("label", {}, "Markdown text", text), el("label", { className: "check" }, shared, "Share with my organization"), el("div", { className: "row" }, el("button", { className: "main", textContent: "Save note" })));
  write.onsubmit = (e) => { e.preventDefault(); busy(e.submitter, "Saving…", async () => { const saved = await api("/notes", "POST", { path: path.value, content: text.value, shared: shared.checked }); location.hash = `#note/${saved.id}`; }); };
  draw(el("h1", { textContent: "Add notes" }), soft("Only you can read your notes, until you share them. A file with the same path as one of your notes replaces it. Up to 5 MB at a time."), files, out, el("h2", { textContent: "Write one" }), write);
}

const PAGES = { search: searchPage, notes: notesPage, note: notePage, ask: askPage, links: linksPage, conflicts: conflictsPage, add: addPage };
async function route() {
  const [path, query] = location.hash.slice(1).split("?"), [name, id] = path.split("/"), page = PAGES[name] && (name !== "note" || id) ? name : "search";
  visit++;
  document.querySelectorAll("nav a").forEach((a) => (a.hash === `#${page === "note" ? "notes" : page}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  draw(soft("Loading…")); say("");
  try { await PAGES[page](new URLSearchParams(query), id); } catch (e) { draw(el("p", { textContent: "This page could not be loaded." }), action("Try again", route)); say(e.message, true); }
  if (document.activeElement === document.body) view.focus({ preventScroll: true }); // What had the focus is gone.
}
addEventListener("hashchange", () => { route(); scrollTo(0, 0); });
showUser().then(route, (e) => say(e.message, true));
