// Universal Search (backend: search.py - an index of file names and contents of the shared folders).
WM.register("search", {
  name: "Universal Search", icon: "🔎", color: "#6366f1", w: 860, h: 620,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let q = "", type = "", timer = null;
    win.cleanup.push(() => clearTimeout(timer));
    const input = h("input", { type: "search", placeholder: t("Search files and folders - names and what's inside"), style: "flex:1;min-width:200px;font-size:15px",
      oninput: (e) => { q = e.target.value; clearTimeout(timer); timer = setTimeout(run, 300); },
      onkeydown: (e) => { if (e.key === "Enter") { clearTimeout(timer); run(); } } });
    const TYPES = [["", "Everything"], ["document", "Documents"], ["spreadsheet", "Spreadsheets"], ["presentation", "Presentations"],
                   ["image", "Pictures"], ["video", "Videos"], ["audio", "Music"], ["folder", "Folders"]];
    const typeSel = h("select", { onchange: (e) => { type = e.target.value; run(); } }, TYPES.map(([v, l]) => h("option", { value: v }, t(l))));
    const results = h("div", { style: "display:grid;gap:2px" });
    const info = h("div", { class: "muted", style: "font-size:12px" });

    // [[word]] in a snippet -> highlighted (built from text nodes: file contents are never HTML here)
    const snippet = (s) => h("div", { class: "muted", style: "font-size:12px;overflow-wrap:anywhere" },
      ...s.split(/(\[\[.*?\]\])/).map((p) => p.startsWith("[[") ? h("mark", {}, p.slice(2, -2)) : document.createTextNode(p)));

    async function run() {
      if (q.trim().length < 2) { results.replaceChildren(); return; }
      let r;
      try { r = await API.get(`/api/search?q=${encodeURIComponent(q)}&type=${type}`); }
      catch (e) { results.replaceChildren(h("div", { class: "err" }, e.message)); return; }
      results.replaceChildren(...(r.results.length ? r.results.map((it) => h("button", { class: "search-hit",
        onclick: () => WM.open("files", { path: it.folder, select: it.path }) },
        fsIcon({ dir: it.dir, name: it.name }, 28),
        h("div", { style: "flex:1;min-width:0" },
          h("div", { translate: "no", style: "overflow-wrap:anywhere" }, h("b", {}, it.name)),
          h("div", { class: "muted mono", translate: "no", style: "font-size:11px;overflow-wrap:anywhere" },
            `/${it.folder}` + (it.dir ? "" : ` · ${fmtBytes(it.size)}`) + ` · ${new Date(it.mtime * 1000).toLocaleDateString()}`),
          it.snippet ? snippet(it.snippet) : null)))
        : [h("p", { class: "muted" }, r.indexed ? t("Nothing found.") : t("The search index is being built - try again in a few minutes."))]));
    }

    async function status() {
      const s = await API.get("/api/search/status").catch(() => null);
      if (!s) return;
      info.textContent = (s.total != null ? `${s.total.toLocaleString()} ${t("files and folders indexed")}` : t("Not indexed yet"))
        + (s.updated ? ` · ${t("updated")} ${new Date(s.updated * 1000).toLocaleString()}` : "") + (s.indexing ? ` · ${t("updating now…")}` : "");
      if (s.admin) info.append(" · ", h("a", { href: "#", onclick: (e) => { e.preventDefault(); settings(s); } }, t("Settings")));
      if (s.indexing) setTimeout(status, 5000);
    }

    function settings(s) {
      const chosen = new Set(s.indexed);
      const f = { contents: s.config.contents, max_mb: s.config.max_mb };
      const close = modal(t("Universal Search settings"), h("div", { class: "form" },
        h("div", {}, t("Shared folders to index"), ...s.shares.map((n) => h("label", { class: "check" },
          h("input", { type: "checkbox", checked: chosen.has(n), onchange: (e) => e.target.checked ? chosen.add(n) : chosen.delete(n) }), n))),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.contents, onchange: (e) => (f.contents = e.target.checked) }),
          t("Also what's inside: text, PDF and Office documents")),
        h("label", {}, t("Skip files larger than (MB)"), h("input", { type: "number", min: 1, max: 2000, value: f.max_mb, oninput: (e) => (f.max_mb = +e.target.value) })),
        h("p", { class: "muted", style: "font-size:12px" }, t("The index is brought up to date every hour. Everyone only finds what they can open. Users' home folders aren't indexed."))),
        [["Cancel", null], [t("Save and re-index"), async () => {
          const shares = [...chosen];
          try { await act(() => API.put("/api/search/settings", { shares, ...f }), "Re-indexing"); close(); status(); } catch { /* (shown) */ }
        }, "primary"]]);
    }

    pane.replaceChildren(h("h2", {}, "Universal Search"), h("div", { class: "toolbar" }, input, typeSel), info, results);
    setTimeout(() => input.focus(), 50);
    status();
  },
});
