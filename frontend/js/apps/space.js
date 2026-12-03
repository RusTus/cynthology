// Space Explorer: what is using the space in each shared folder, and the duplicates you could get back.
WM.register("space", {
  name: "Space Explorer", icon: "📊", color: "#0ea5b7", w: 1060, h: 720,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let timer = null, cur = null, view = "folders", trail = [];
    win.cleanup.push(() => clearTimeout(timer));
    const when = (s) => (s ? new Date(s * 1000).toLocaleString() : t("never"));
    const day = (s) => new Date(s * 1000).toLocaleDateString();

    async function draw() {
      clearTimeout(timer);
      const d = await API.get("/api/space");
      const st = d.status || {}, running = st.state === "running";
      const dd = d.dedupe || {};
      if (running || dd.state === "running") timer = setTimeout(draw, 2500);
      if (!cur && d.shares.length) cur = (d.shares.find((s) => s.scanned) || d.shares[0]).share;
      const shareRow = h("div", { class: "sx-shares" }, d.shares.map((s) =>
        h("button", { class: "sx-share" + (s.share === cur ? " on" : ""), onclick: () => { cur = s.share; trail = []; draw(); } },
          h("b", { translate: "no" }, s.share),
          h("span", { class: "muted" }, s.scanned ? fmtBytes(s.total || 0) : t("not scanned yet")),
          s.reclaim ? h("span", { class: "sx-reclaim" }, `${fmtBytes(s.reclaim)} ${t("duplicates")}`) : null)));
      const progress = running ? h("div", { class: "note" }, "⏳ ",
        `${t("Scanning")} ${st.share || ""}${st.of > 1 ? ` (${st.n}/${st.of})` : ""}: ${t(st.phase || "starting")} · ${(st.files || 0).toLocaleString()} ${t("files")} · ${fmtBytes(st.bytes || 0)}`,
        " ", h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/space/stop")); draw(); } }, "Stop")) : null;
      const dedupeNote = dd.state === "running" ? h("div", { class: "note" }, "⏳ ", `${t("Deduplicating")}: ${dd.done || 0}/${dd.groups} · ${fmtBytes(dd.freed || 0)} ${t("freed so far")}`)
        : dd.state === "done" && dd.finished > Date.now() / 1000 - 600 ? h("div", { class: "note" }, "✓ ",
          `${t("Deduplicated")} ${dd.files} ${t("file(s)")}: ${fmtBytes(dd.freed)} ${dd.snapshots ? t("released - the space comes back once the older snapshots of this folder are gone") : t("freed")}.`,
          dd.problems?.length ? h("div", { class: "muted" }, dd.problems.slice(0, 3).map((p) => h("div", {}, h("span", { translate: "no" }, p.path), ": ", t(p.problem)))) : null) : null;
      const head = h("div", { class: "sx-head" },
        h("h2", {}, "Space Explorer"),
        h("div", { class: "row" },
          cur ? h("button", { class: "btn primary", disabled: running, onclick: () => scan([cur]) }, t("Scan") + " " + cur) : null,
          h("button", { class: "btn", disabled: running, onclick: () => scan([]) }, "Scan all")));
      if (!d.shares.length) { pane.replaceChildren(head, h("p", { class: "muted" }, "No shared folders yet.")); return; }
      const res = cur ? await API.get(`/api/space/${encodeURIComponent(cur)}`).catch(() => null) : null;
      pane.replaceChildren(head, shareRow, progress, dedupeNote, res ? detail(res) :
        h("div", { class: "card", style: "max-width:640px" },
          h("p", {}, "A scan looks at every file in the shared folder once and shows what is using the space: the biggest folders and files, ",
            "the kinds of files, files nobody has changed in years, and identical copies you could get back."),
          h("p", { class: "muted" }, "It runs at low priority, so the NAS stays responsive; a large folder can take a while.")));
    }

    async function scan(shares) {
      await act(() => API.post("/api/space/scan", { shares }), "Scan started");
      draw();
    }

    function detail(r) {
      if (r.error && !r.tree) return h("div", { class: "note warn" }, `${t("The scan failed")}: ${r.error}`);
      const dup = r.duplicates || { groups: [], reclaim: 0 };
      const tabs = [["folders", "Folders"], ["types", "File types"], ["largest", "Largest files"], ["old", "Old files"],
        ["dups", t("Duplicates") + (dup.count ? ` (${dup.count})` : "")]];
      return h("div", { class: "sx-detail" },
        h("div", { class: "sx-sum" },
          h("span", {}, h("b", {}, fmtBytes(r.total)), " ", t("in"), " ", r.files.toLocaleString(), " ", t("files"), ", ", r.folders.toLocaleString(), " ", t("folders")),
          dup.reclaim ? h("span", { class: "sx-reclaim" }, `${fmtBytes(dup.reclaim)} ${t("in duplicates")}`) : null,
          h("span", { class: "muted" }, `${t("Scanned")} ${when(r.finished)}`),
          r.errors ? h("span", { class: "muted", title: t("Files or folders that couldn't be read were skipped.") }, `${r.errors} ${t("unreadable")}`) : null),
        h("div", { class: "seg" }, tabs.map(([k, l]) => h("button", { class: view === k ? "on" : "", onclick: () => { view = k; draw(); } }, l))),
        { folders: folders, types: types, largest: largest, old: old, dups: dups }[view](r));
    }

    // ---- folders: a treemap you can click into ----
    function folders(r) {
      let node = r.tree;
      for (const n of trail) node = (node.c || []).find((c) => c.n === n && !c.file) || node;
      const crumbs = h("div", { class: "sx-crumbs" },
        h("a", { onclick: () => { trail = []; draw(); } }, r.share),
        trail.flatMap((n, i) => [" / ", h("a", { translate: "no", onclick: () => { trail = trail.slice(0, i + 1); draw(); } }, n)]));
      const kids = (node.c || []).filter((c) => c.s > 0);
      const box = h("div", { class: "sx-map" });
      requestAnimationFrame(() => {
        const W = box.clientWidth, H = box.clientHeight;
        const PAL = ["#2b5d9a", "#0f766e", "#7c3aed", "#b45309", "#be185d", "#4d7c0f", "#0369a1", "#9f1239"];
        let idx = 0;
        for (const [c, x, y, w, hh] of squarify(kids, 0, 0, W, H)) {
          const bg = c.file || c.other ? "" : `;background:${PAL[idx++ % PAL.length]}`;
          const pct = (100 * c.s / (node.s || 1)).toFixed(1);
          const canOpen = !c.file && !c.other && c.c;
          const el = h("div", { class: "sx-cell" + (c.file ? " file k-" + kindKey(c.n) : c.other ? " other" : ""),
            style: `left:${x}px;top:${y}px;width:${Math.max(w - 2, 0)}px;height:${Math.max(hh - 2, 0)}px${bg}`,
            title: `${c.n}\n${fmtBytes(c.s)} (${pct}%)` + (c.f && !c.file ? ` · ${c.f.toLocaleString()} ${t("files")}` : ""),
            onclick: canOpen ? () => { trail = [...trail, c.n]; draw(); } : null },
          w > 60 && hh > 30 ? [h("b", { translate: "no" }, (c.file ? "" : "📁 ") + c.n), h("span", {}, fmtBytes(c.s))] : null);
          if (canOpen) el.classList.add("open");
          box.append(el);
        }
      });
      const list = h("table", { class: "sx-list" }, kids.slice(0, 15).map((c) =>
        h("tr", {}, h("td", { translate: "no" }, c.file ? "📄 " : c.other ? "… " : "📁 ",
          !c.file && !c.other && c.c ? h("a", { onclick: () => { trail = [...trail, c.n]; draw(); } }, c.n) : c.n),
        h("td", { class: "sx-barcell" }, h("div", { class: "sx-bar", style: `width:${(100 * c.s / (kids[0]?.s || 1)).toFixed(1)}%` })),
        h("td", { class: "num" }, fmtBytes(c.s)))));
      const path = [r.share, ...trail].join("/");
      return h("div", {}, h("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:10px" }, crumbs,
        h("button", { class: "btn", onclick: () => WM.open("files", { path }) }, "Open in File Station")), box, list);
    }

    function types(r) {
      const max = r.kinds[0]?.bytes || 1, emax = r.extensions[0]?.bytes || 1;
      return h("div", { class: "cards", style: "grid-template-columns:repeat(auto-fit,minmax(360px,1fr))" },
        h("div", { class: "card" }, h("b", {}, "By kind"),
          h("table", { class: "sx-list" }, r.kinds.map((k) => h("tr", {},
            h("td", {}, h("span", { class: "sx-dot k-" + kindKey("x." + k.kind) }), t(k.kind)),
            h("td", { class: "sx-barcell" }, h("div", { class: "sx-bar k-" + kindKey("x." + k.kind), style: `width:${(100 * k.bytes / max).toFixed(1)}%` })),
            h("td", { class: "num" }, fmtBytes(k.bytes)), h("td", { class: "num muted" }, k.files.toLocaleString()))))),
        h("div", { class: "card" }, h("b", {}, "By extension"),
          h("table", { class: "sx-list" }, r.extensions.map((e) => h("tr", {},
            h("td", { translate: "no" }, e.ext === "(none)" ? t("(no extension)") : "." + e.ext),
            h("td", { class: "sx-barcell" }, h("div", { class: "sx-bar", style: `width:${(100 * e.bytes / emax).toFixed(1)}%` })),
            h("td", { class: "num" }, fmtBytes(e.bytes)), h("td", { class: "num muted" }, e.files.toLocaleString()))))));
    }

    function fileTable(r, rows) {
      return h("table", {}, h("tr", {}, h("th", {}, "File"), h("th", { class: "num" }, "Size"), h("th", {}, "Last changed"), h("th", {})),
        rows.map((f) => {
          const dir = f.path.includes("/") ? f.path.slice(0, f.path.lastIndexOf("/")) : "";
          return h("tr", {}, h("td", { translate: "no", class: "sx-path" }, f.path), h("td", { class: "num" }, fmtBytes(f.size)),
            h("td", {}, day(f.mtime)),
            h("td", {}, h("button", { class: "btn small", onclick: () => WM.open("files", { path: `${r.share}/${dir}`, select: `${r.share}/${f.path}` }) }, "Show")));
        }));
    }

    function largest(r) {
      return h("div", {}, h("p", { class: "muted" }, "The 100 biggest files."), fileTable(r, r.largest));
    }

    function old(r) {
      const a = r.old.ages, tot = Object.values(a).reduce((x, y) => x + y, 0) || 1;
      return h("div", {},
        h("div", { class: "sx-ages" }, Object.entries(a).map(([k, v]) => h("div", { style: `flex:${Math.max(v / tot, 0.04)}`, class: "sx-age " + k.replace(/\W+/g, "-"), title: fmtBytes(v) },
          h("b", {}, t(k)), h("span", {}, `${fmtBytes(v)} · ${Math.round(100 * v / tot)}%`)))),
        h("p", { class: "muted" }, `${t("The biggest files nobody has changed in")} ${r.old.years}+ ${t("years - candidates for an archive or a cheaper drive.")}`),
        r.old.largest.length ? fileTable(r, r.old.largest) : h("p", {}, "None."));
    }

    // ---- duplicates ----
    function dups(r) {
      const d = r.duplicates, btrfs = ["btrfs", "xfs"].includes(r.fs);
      const pick = new Set(d.groups.filter((g) => g.reclaim > 0).map((g) => g.id));
      const del = new Set();
      if (!d.groups.length) return h("p", {}, `${t("No identical files of")} ${fmtBytes(d.min_size)} ${t("or more.")}`);
      const sumBtn = h("button", { class: "btn primary", disabled: !btrfs });
      const delBtn = h("button", { class: "btn danger" });
      const refresh = () => {
        const n = d.groups.filter((g) => pick.has(g.id)).reduce((s, g) => s + g.reclaim, 0);
        sumBtn.textContent = `${t("Deduplicate selected")} (${fmtBytes(n)})`;
        sumBtn.disabled = !btrfs || !n;
        delBtn.textContent = `${t("Delete ticked copies")} (${del.size})`;
        delBtn.disabled = !del.size;
      };
      sumBtn.onclick = async () => {
        await act(() => API.post(`/api/space/${encodeURIComponent(r.share)}/dedupe`, { groups: [...pick] }), "Deduplicating");
        draw();
      };
      delBtn.onclick = async () => {
        if (!confirm(`${t("Delete")} ${del.size} ${t("file(s)? They go to the shared folder's recycle bin if it's on.")}`)) return;
        await act(() => API.post(`/api/space/${encodeURIComponent(r.share)}/delete`, { paths: [...del] }), "Deleted");
        draw();
      };
      refresh();
      return h("div", {},
        h("div", { class: "note" },
          btrfs ? [h("b", {}, t("Deduplicate")), " ", t("keeps every file where it is - same names, owners and permissions - but lets identical copies share their space on disk. Btrfs checks byte for byte that they really are identical first, and if one copy is changed later it gets its own space again. Nothing is deleted.")]
            : t("This shared folder isn't on Btrfs, so copies can't share their space - you can delete the extra copies instead.")),
        r.snapshots ? h("div", { class: "note sx-snapnote" }, "ℹ ", `${t("This shared folder has")} ${r.snapshots} ${t("snapshot(s). They still hold the original copies, so deduplicating or deleting copies only gives the space back once the snapshots taken before it have expired or been deleted.")}`) : null,
        h("div", { class: "row", style: "margin:10px 0" }, sumBtn, delBtn,
          h("span", { class: "muted" }, `${d.count} ${t("groups")} · ${fmtBytes(d.reclaim)} ${r.snapshots ? t("could be freed (after the snapshots expire)") : t("could be freed")}`)),
        h("div", { class: "sx-dups" }, d.groups.slice(0, 200).map((g) => {
          const cb = h("input", { type: "checkbox", checked: pick.has(g.id), disabled: !g.reclaim || !btrfs,
            onchange: (e) => { e.target.checked ? pick.add(g.id) : pick.delete(g.id); refresh(); } });
          return h("div", { class: "sx-group" + (g.reclaim ? "" : " done") },
            h("div", { class: "sx-ghead" }, h("label", {}, cb, h("b", {}, `${g.copies} × ${fmtBytes(g.size)}`)),
              g.reclaim ? h("span", { class: "sx-reclaim" }, `${fmtBytes(g.reclaim)} ${t("to free")}`)
                : h("span", { class: "pill ok" }, t("already sharing space"))),
            g.files.map((f) => h("div", { class: "sx-gfile" },
              h("label", { title: t("Tick to delete this copy") },
                h("input", { type: "checkbox", onchange: (e) => { e.target.checked ? del.add(f) : del.delete(f); refresh(); } }),
                h("span", { translate: "no", class: "sx-path" }, f)))));
        })),
        d.count > 200 ? h("p", { class: "muted" }, `${t("Showing the 200 groups with the most to gain of")} ${d.count}.`) : null);
    }

    draw();
  },
});

function kindKey(name) {
  const k = { mp4: "v", mkv: "v", avi: "v", mov: "v", m4v: "v", ts: "v", webm: "v", jpg: "p", jpeg: "p", png: "p", heic: "p", gif: "p", raw: "p", cr2: "p", nef: "p", arw: "p", dng: "p", tif: "p", tiff: "p",
    mp3: "m", flac: "m", m4a: "m", wav: "m", ogg: "m", aac: "m", pdf: "d", docx: "d", doc: "d", xlsx: "d", xls: "d", pptx: "d", txt: "d", zip: "a", rar: "a", "7z": "a", gz: "a", tar: "a", zst: "a",
    iso: "i", img: "i", vmdk: "i", vhdx: "i", qcow2: "i", vdi: "i",
    video: "v", photos: "p", music: "m", documents: "d", archives: "a", "disk images": "i" };
  return k[(name.split(".").pop() || "").toLowerCase()] || "o";
}

// squarified treemap: items (sorted by size, descending) -> [item, x, y, w, h]
function squarify(items, x, y, w, h) {
  const out = [], total = items.reduce((s, i) => s + i.s, 0);
  if (!total || w <= 0 || h <= 0) return out;
  let rest = items.slice(), scale = (w * h) / total;
  while (rest.length) {
    const short = Math.min(w, h);
    let row = [rest[0]], best = worst(row);
    for (let i = 1; i < rest.length; i++) {
      const next = worst([...row, rest[i]]);
      if (next > best) break;
      row.push(rest[i]); best = next;
    }
    const area = row.reduce((s, i) => s + i.s, 0) * scale, thick = area / short;
    let off = 0;
    for (const it of row) {
      const len = (it.s * scale) / thick;
      out.push(w >= h ? [it, x, y + off, thick, len] : [it, x + off, y, len, thick]);
      off += len;
    }
    if (w >= h) { x += thick; w -= thick; } else { y += thick; h -= thick; }
    rest = rest.slice(row.length);
    function worst(r) {
      const a = r.reduce((s, i) => s + i.s, 0) * scale, mx = r[0].s * scale, mn = r[r.length - 1].s * scale;
      return Math.max((short * short * mx) / (a * a), (a * a) / (short * short * mn));
    }
  }
  return out;
}
