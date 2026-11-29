// Help: the user guide (frontend/help/*.md - the same files GitHub shows), rendered here.
// A small Markdown subset - headings, paragraphs, lists, tables, code, quotes, links, bold/italic/code -
// built as DOM nodes (never innerHTML).
const HELP = {
  inline(text) {
    const out = [];
    const re = /(\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`|\[([^\]]+)\]\(([^)\s]+)\)|<(https?:\/\/[^>\s]+)>)/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) out.push(document.createTextNode(text.slice(last, m.index)));
      if (m[2]) out.push(h("b", { translate: "no" }, ...HELP.inline(m[2])));
      else if (m[3]) out.push(h("i", { translate: "no" }, ...HELP.inline(m[3])));
      else if (m[4]) out.push(h("code", {}, m[4]));
      else if (m[5]) out.push(HELP.link(m[5], m[6]));
      else if (m[7]) out.push(HELP.link(m[7], m[7]));
      last = m.index + m[0].length;
    }
    if (last < text.length) out.push(document.createTextNode(text.slice(last)));
    return out;
  },
  link(label, href) {
    if (/^[\w-]+\.md(#.*)?$/.test(href)) return h("a", { href: "#", "data-page": href.replace(/#.*/, ""), translate: "no" }, label);
    if (/^https?:\/\//.test(href)) return h("a", { href, target: "_blank", rel: "noopener noreferrer", translate: "no" }, label);
    return document.createTextNode(label);
  },
  render(md) {
    const lines = md.replace(/\r/g, "").split("\n");
    const out = [];
    let i = 0;
    const para = [];
    const flush = () => { if (para.length) { out.push(h("p", { translate: "no" }, ...HELP.inline(para.join(" ")))); para.length = 0; } };
    while (i < lines.length) {
      const ln = lines[i];
      const ind = ln.match(/^\s*/)[0].length;
      const s = ln.trim();
      if (!s) { flush(); i++; continue; }
      if (s.startsWith("```")) {
        flush();
        const code = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith("```")) code.push(lines[i++].slice(ind));
        i++;
        out.push(h("pre", { class: "mono help-code", translate: "no" }, code.join("\n")));
        continue;
      }
      let m;
      if ((m = s.match(/^(#{1,4})\s+(.*)$/))) { flush(); out.push(h("h" + Math.min(4, m[1].length + 1), { translate: "no" }, ...HELP.inline(m[2]))); i++; continue; }
      if (s.startsWith("|")) {
        flush();
        const rows = [];
        while (i < lines.length && lines[i].trim().startsWith("|")) rows.push(lines[i++].trim());
        const cells = (r) => r.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const body = rows.filter((r, k) => k !== 1 || !/^\|[\s:|-]+\|$/.test(r));
        out.push(h("div", { style: "overflow:auto" }, h("table", { class: "fs-table help-table", translate: "no" },
          h("tr", {}, cells(body[0]).map((c) => h("th", {}, ...HELP.inline(c)))),
          body.slice(1).map((r) => h("tr", {}, cells(r).map((c) => h("td", {}, ...HELP.inline(c))))))));
        continue;
      }
      if (s.startsWith(">")) {
        flush();
        const q = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) q.push(lines[i++].trim().replace(/^>\s?/, ""));
        out.push(h("blockquote", { class: "help-quote", translate: "no" }, ...HELP.inline(q.join(" "))));
        continue;
      }
      if (/^([-*]|\d+\.)\s/.test(s)) {
        flush();
        const ordered = /^\d+\./.test(s);
        const list = h(ordered ? "ol" : "ul", { translate: "no" });
        while (i < lines.length && /^\s*([-*]|\d+\.)\s/.test(lines[i])) {
          let item = lines[i].trim().replace(/^([-*]|\d+\.)\s+/, "");
          const sub = [];
          i++;
          while (i < lines.length && lines[i].trim() && (!/^\s*([-*]|\d+\.)\s/.test(lines[i]) || /^\s{2,}([-*]|\d+\.)\s/.test(lines[i]))) {
            if (/^\s{2,}([-*]|\d+\.)\s/.test(lines[i])) {           // (one level of nested list)
              const nested = h("ul", {});
              while (i < lines.length && /^\s{2,}([-*]|\d+\.)\s/.test(lines[i])) {
                let t2 = lines[i++].trim().replace(/^([-*]|\d+\.)\s+/, "");
                while (i < lines.length && lines[i].trim() && !/^\s*([-*]|\d+\.)\s/.test(lines[i])) t2 += " " + lines[i++].trim();
                nested.append(h("li", {}, ...HELP.inline(t2)));
              }
              sub.push(nested);
            } else if (lines[i].trim().startsWith("```")) {
              const code = [];
              const ci = lines[i].match(/^\s*/)[0].length;
              i++;
              while (i < lines.length && !lines[i].trim().startsWith("```")) code.push(lines[i++].slice(ci));
              i++;
              sub.push(h("pre", { class: "mono help-code" }, code.join("\n")));
            } else item += " " + lines[i++].trim();
          }
          list.append(h("li", {}, ...HELP.inline(item), ...sub));
        }
        out.push(list);
        continue;
      }
      para.push(s);
      i++;
    }
    flush();
    return out;
  },
};

WM.register("help", {
  name: "Help", icon: "?", color: "#64748b", w: 860, h: 680,
  open(body, win, arg) {
    const pane = h("div", { class: "pane help" });
    body.append(pane);
    const history = [];
    async function show(page, push = true) {
      if (!/^[\w-]+\.md$/.test(page)) page = "index.md";
      let md, translated = false;
      try {
        // the guide in the interface's language (frontend/help/<lang>/), English where a page isn't translated
        if (LANG !== "en" && /^[a-z]{2}$/.test(LANG)) {
          const r = await fetch(`/static/help/${LANG}/${page}`, { cache: "no-cache" });
          if (r.ok) { md = await r.text(); translated = true; }
        }
        if (md === undefined) {
          const r = await fetch(`/static/help/${page}`, { cache: "no-cache" });
          if (!r.ok) throw new Error(r.statusText);
          md = await r.text();
        }
      } catch (e) { pane.replaceChildren(h("div", { class: "err" }, e.message)); return; }
      if (push) history.push(page);
      pane.replaceChildren(
        h("div", { class: "toolbar" },
          page !== "index.md" ? h("button", { class: "btn", onclick: () => show("index.md") }, "‹ " + t("Contents")) : null,
          history.length > 1 ? h("button", { class: "btn", onclick: () => { history.pop(); show(history.pop() || "index.md"); } }, t("Back")) : null,
          LANG !== "en" && !translated ? h("span", { class: "muted", style: "font-size:12px;align-self:center" }, t("This page is in English.")) : null),
        h("article", { class: "help-body" }, HELP.render(md)));
      pane.querySelectorAll("a[data-page]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); show(a.dataset.page); }));
      pane.scrollTop = 0;
    }
    show(typeof arg === "string" ? arg : "index.md");
  },
});
