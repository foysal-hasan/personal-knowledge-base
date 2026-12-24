// Shows a note. Everything is built from elements and text, so a note can never add markup or scripts.
import { el } from "/static/common.js";

const INLINE = /`([^`\n]+)`|!?\[\[([^[\]|#\n]{1,300})(?:#[^[\]|\n]{0,300})?(?:\|([^[\]\n]{1,300}))?\]\]|\[([^[\]\n]{1,300})\]\(([^()\s]{1,500})\)|\*\*([^*\n]{1,2000})\*\*|\*([^*\n]{1,2000})\*/g;
const ITEM = /^\s*(?:[-*+]|(\d{1,9})[.)])\s+(.*)$/;
const FENCE = /^\s*(```|~~~)/;
const HEADING = /^(#{1,6})\s+(\S.*)$/;

export const noteLink = (id, textContent) => el("a", { href: `#note/${id}`, textContent });

function inline(text, links) {
  const out = [];
  let at = 0;
  for (const m of text.matchAll(INLINE)) {
    out.push(text.slice(at, m.index)); at = m.index + m[0].length;
    const [, code, wiki, label, name, url, strong, em] = m;
    if (code) out.push(el("code", { textContent: code }));
    else if (wiki) { const id = links[wiki.trim()]; out.push(id ? noteLink(id, label || wiki) : el("span", { className: "gone", title: "No note has this name", textContent: label || wiki })); }
    else if (name) { const id = links[url.split("#")[0]]; out.push(id ? noteLink(id, name) : /^https?:\/\//i.test(url) ? el("a", { href: url, rel: "noreferrer noopener", target: "_blank", textContent: name }) : name); }
    else out.push(el(strong ? "strong" : "em", { textContent: strong || em }));
  }
  return [...out, text.slice(at)];
}

export function renderMarkdown(body, links) {
  const out = [], lines = body.split("\n");
  let i = 0;
  const take = (test, clean = (x) => x) => { const taken = []; while (i < lines.length && test(lines[i])) taken.push(clean(lines[i++])); return taken; };
  while (i < lines.length) {
    const line = lines[i], heading = line.length < 500 && line.match(HEADING), item = line.match(ITEM);
    if (!line.trim()) i++;
    else if (FENCE.test(line)) { i++; const code = take((l) => !FENCE.test(l)); i++; out.push(el("pre", {}, el("code", { textContent: code.join("\n") }))); }
    else if (heading) { i++; if (heading[1].length > 1 || out.length) out.push(el(`h${Math.min(6, Math.max(2, heading[1].length))}`, {}, ...inline(heading[2], links))); }
    else if (item) out.push(el(item[1] ? "ol" : "ul", {}, ...take((l) => ITEM.test(l)).map((l) => el("li", {}, ...inline(l.match(ITEM)[2], links)))));
    else if (/^\s*>/.test(line)) out.push(el("blockquote", {}, ...inline(take((l) => /^\s*>/.test(l), (l) => l.replace(/^\s*>\s?/, "")).join(" "), links)));
    else { i++; out.push(el("p", {}, ...inline([line, ...take((l) => l.trim() && !HEADING.test(l) && !FENCE.test(l) && !ITEM.test(l) && !/^\s*>/.test(l))].join("\n"), links))); }
  }
  return out.length ? out : [el("p", { className: "soft", textContent: "This note is empty." })];
}
