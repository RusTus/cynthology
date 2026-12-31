const TOUCH = matchMedia("(pointer: coarse)").matches;
// File Station: folder tree, back/forward, path bar, search, list or icon view, sortable columns,
// Create / Upload / Action menus, right-click menu, keyboard shortcuts, drag & drop upload,
// zip download of folders and multiple items, Copy to / Move to.
WM.register("files", {
  name: "File Station", icon: "📁", color: "#e0a526", w: 1060, h: 640,
  open(body, win, arg) {
    const st = { path: "", items: [], access: "ro", sel: new Set(), last: null, clip: null, hidden: false,
      view: "list", sort: { key: "name", asc: true }, back: [], fwd: [], search: null };
    try { st.view = localStorage.getItem("cyn-fs-view") || "list"; } catch {}
    let isAdmin = false;
    const funDone = (e) => { const r = e.detail && e.detail.result; if (r && st.path && r.slice(0, r.lastIndexOf("/")) === st.path) go(st.path, true); };
    document.addEventListener("photofun-done", funDone);
    if (win) win.cleanup.push(() => document.removeEventListener("photofun-done", funDone));
    API.get("/api/auth/me").then((m) => (isAdmin = !!m.admin)).catch(() => {});

    // ---------- layout ----------
    const tree = h("nav", { class: "side fs-tree" });
    const pathbar = h("div", { class: "fs-path" });
    const searchBox = h("input", { class: "fs-search", placeholder: "Search in this folder", type: "search",
      onkeydown: (e) => { if (e.key === "Enter") runSearch(searchBox.value); if (e.key === "Escape") { searchBox.value = ""; closeSearch(); } } });
    const navBtn = (icon, title, fn) => h("button", { class: "btn fs-nav", title, onclick: fn }, icon);
    const bBack = navBtn("‹", "Back", () => history(-1)), bFwd = navBtn("›", "Forward", () => history(1));
    const treeBtn = h("button", { class: "btn fs-nav fs-tree-btn", title: "Folders", onclick: (e) => { e.stopPropagation(); body.classList.toggle("fs-tree-open"); } }, "☰");
    const top = h("div", { class: "fs-top" }, treeBtn, bBack, bFwd, navBtn("⟳", "Refresh", () => (st.search ? runSearch(st.search.q) : go(st.path, true))), pathbar, searchBox);
    const menuBtn = (label, items) => h("button", { class: "btn fs-menu-btn", onclick: (e) => { e.stopPropagation(); popup(e.currentTarget, items()); } }, label, h("span", { class: "fs-caret" }, "▾"));
    const viewBtn = h("button", { class: "btn fs-nav", title: "List / icons", onclick: () => { st.view = st.view === "list" ? "grid" : "list"; try { localStorage.setItem("cyn-fs-view", st.view); } catch {} render(); } });
    const tasksBtn = h("button", { class: "btn", style: "display:none", onclick: () => tasksDialog() });
    const cmd = h("div", { class: "fs-cmd" },
      menuBtn("Create", () => [["New folder", newFolder, !rw()], ["✨ " + t("Make a picture from words…"), () => makePictureDialog(st.path), !rw()]]),
      menuBtn("Upload", () => [["Upload files…", () => { upTo = null; fileInput.click(); }, !rw()], ["Upload a folder…", () => { upTo = null; folderInput.click(); }, !rw()]]),
      menuBtn("Action", actionItems),
      h("button", { class: "btn", onclick: () => sharedLinks() }, "Shared links"),
      tasksBtn,
      h("span", { style: "flex:1" }), viewBtn,
      menuBtn("Settings", () => [[(st.hidden ? "✓ " : "") + "Show hidden files", () => { st.hidden = !st.hidden; go(st.path, true); }],
                                 ["Office documents…", () => OFFICE.setupDialog(), !isAdmin]]));
    const list = h("div", { class: "fs-list", tabindex: 0 });
    const status = h("div", { class: "fs-status muted" });
    const fileInput = h("input", { type: "file", multiple: true, style: "display:none", onchange: (e) => { uploadFiles([...e.target.files]); e.target.value = ""; } });
    const folderInput = h("input", { type: "file", multiple: true, webkitdirectory: true, style: "display:none", onchange: (e) => { uploadFiles([...e.target.files]); e.target.value = ""; } });
    body.append(tree, h("div", { class: "fs-main" }, top, cmd, list, status, fileInput, folderInput));
    // touch: a long press opens the item's menu (iPhones never send a right-click)
    let hold = null;
    list.addEventListener("pointerdown", (e) => {
      if (e.pointerType !== "touch") return;
      const row = e.target.closest(".fs-tile, .fs-table tr");
      if (!row) return;
      hold = setTimeout(() => { hold = null; row.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, clientX: e.clientX, clientY: e.clientY })); }, 550);
    });
    for (const ev of ["pointerup", "pointermove", "pointercancel"]) list.addEventListener(ev, (e) => {
      if (hold && (ev !== "pointermove" || Math.abs(e.movementX) + Math.abs(e.movementY) > 6)) { clearTimeout(hold); hold = null; }
    });
    // phones: the folder tree slides over the list - close it once a folder is chosen or the list is tapped
    tree.addEventListener("click", (e) => { if (e.target.closest(".fs-node")) body.classList.remove("fs-tree-open"); });
    list.addEventListener("click", () => body.classList.remove("fs-tree-open"));

    const parent = (p) => p.split("/").slice(0, -1).join("/");
    const join = (a, b) => (a ? `${a}/${b}` : b);
    const rw = () => st.access === "rw" && !st.search;
    const itemPath = (it) => join(it.folder || st.path, it.name);
    const ARCHIVE = /\.(zip|7z|iso|rar|cab|wim|img|tar|tgz|tbz2|txz|tar\.gz|tar\.bz2|tar\.xz)$/i;
    const archiveStem = (n) => n.replace(/\.(tar\.gz|tar\.bz2|tar\.xz|zip|7z|iso|rar|cab|wim|img|tar|tgz|tbz2|txz)$/i, "") || "extracted";
    const selected = () => st.items.filter((i) => st.sel.has(itemPath(i)));

    // ---------- folder tree ----------
    const nodes = new Map();   // path -> { row, kids, caret, open, loaded, depth }
    let shareAccess = {};
    const writable = (path) => shareAccess[path.split("/")[0]] !== "ro";
    // right-click on a folder in the tree: the same things as on a folder in the list
    function treeItems(path, name, depth) {
      const w = writable(path), root = depth === 0;
      return [
        ["Open", () => go(path)],
        [t("Open in a new window"), () => WM.open("files", { path })],
        null,
        ["New folder…", () => newFolder(path), !w],
        ["Upload files…", () => { upTo = path; fileInput.click(); }, !w],
        ["Paste", () => pasteInto(path), !w || !st.clip],
        null,
        ["Copy", () => { st.clip = { paths: [path], move: false }; renderStatus(); }],
        ["Cut", () => { st.clip = { paths: [path], move: true }; renderStatus(); }, root || !w],
        ["Copy to…", async () => { const d = await pickFolder("Copy to", parent(path) || path); if (d) runTransfer([path], d, false); }],
        ["Move to…", async () => { const d = await pickFolder("Move to", parent(path)); if (d) runTransfer([path], d, true); }, root || !w],
        null,
        ["Download", () => downloadPaths([path], true)],
        [`${t("Compress to")} “${name}.zip”`, () => compress([{ name, dir: true, folder: parent(path) }], { format: "zip" }), root || !w],
        ["Share link…", () => shareLink(path, name)],
        ["Previous versions…", () => previousVersions(path, { name, dir: true })],
        null,
        ["Rename", () => renamePath(path, name), root || !w],
        ["Delete", () => deletePaths([path], `"${name}"`), root || !w, "danger"],
        null,
        ["Properties", () => properties(path)],
      ];
    }

    // ---------- drag & drop: move (copy with Ctrl, or between shared folders) inside File Station; files from the computer upload ----------
    const DRAG = "application/x-cyn-paths";
    let dragging = null, upTo = null, dragOut = null;
    function dragFrom(e, paths) {
      dragging = paths;
      e.dataTransfer.effectAllowed = "copyMove";
      e.dataTransfer.setData(DRAG, JSON.stringify(paths));
      e.dataTransfer.setData("text/plain", paths.map((p) => p.split("/").pop()).join("\n"));
      if (paths.length > 1) {   // (the picture under the pointer: "3 items")
        const ghost = h("div", { class: "fs-drag-ghost" }, `${paths.length} ${t("items")}`);
        document.body.append(ghost); e.dataTransfer.setDragImage(ghost, 10, 10); setTimeout(() => ghost.remove(), 0);
      }
    }
    function dragEnd() { dragging = null; document.querySelectorAll(".fs-drop-on").forEach((x) => x.classList.remove("fs-drop-on")); list.classList.remove("drop"); }
    const moving = (e, dest) => !(e.ctrlKey || e.altKey) && (e.shiftKey || dragging.every((p) => p.split("/")[0] === dest.split("/")[0] && writable(p)));
    const fits = (dest) => dragging && !dragging.some((p) => dest === p || dest.startsWith(p + "/") || parent(p) === dest);
    // el takes drops into the folder dest(); hover (a folder in the tree opens when you hold over it)
    function dropOn(el, dest, hover, cls = "fs-drop-on") {
      let wait = null;
      el.addEventListener("dragover", (e) => {
        const d = dest(); if (!d) return;
        const files = !dragging && e.dataTransfer.types.includes("Files");
        if (!files && !fits(d)) return;
        e.preventDefault(); e.stopPropagation();
        e.dataTransfer.dropEffect = files ? "copy" : moving(e, d) ? "move" : "copy";
        el.classList.add(cls);
        if (hover && !wait) wait = setTimeout(hover, 800);
      });
      el.addEventListener("dragleave", (e) => { if (!el.contains(e.relatedTarget)) { el.classList.remove(cls); clearTimeout(wait); wait = null; } });
      el.addEventListener("drop", (e) => {
        const d = dest(); el.classList.remove(cls); clearTimeout(wait); wait = null;
        if (!d) return;
        e.preventDefault(); e.stopPropagation();
        if (dragging) { if (fits(d)) { const mv = moving(e, d); runTransfer(dragging, d, mv); } dragEnd(); }
        else if (e.dataTransfer.files.length) uploadFiles([...e.dataTransfer.files], d);
      });
    }
    function treeNode(path, name, depth, extra) {
      const kids = h("div", { class: "hidden" });
      const caret = h("span", { class: "fs-twisty", onclick: (e) => { e.stopPropagation(); toggle(path); } }, "▸");
      const row = h("button", { class: "fs-node", translate: "no", style: `padding-left:${8 + depth * 14}px`, onclick: () => go(path),
        oncontextmenu: (e) => { e.preventDefault(); e.stopPropagation(); popup(null, treeItems(path, name, depth), e.clientX, e.clientY); } },
        caret, fsIcon({ dir: true, name }, 18), h("span", { class: "fs-node-name" }, name), extra || null);
      if (!TOUCH && depth) { row.draggable = true; row.addEventListener("dragstart", (e) => dragFrom(e, [path])); row.addEventListener("dragend", dragEnd); }
      dropOn(row, () => path, () => { if (!nodes.get(path)?.open) toggle(path, true); });
      nodes.set(path, { row, kids, caret, open: false, loaded: false, depth });
      return h("div", {}, row, kids);
    }
    async function toggle(path, open) {
      const n = nodes.get(path); if (!n) return;
      n.open = open ?? !n.open;
      n.kids.classList.toggle("hidden", !n.open);
      n.caret.textContent = n.open ? "▾" : "▸";
      if (n.open && !n.loaded) {
        n.loaded = true;
        try {
          const r = await API.get(`/api/files/list?path=${encodeURIComponent(path)}&dirs_only=true&hidden=${st.hidden}`);
          n.kids.replaceChildren(...r.items.map((it) => treeNode(join(path, it.name), it.name, n.depth + 1)));
          n.caret.style.visibility = r.items.length ? "" : "hidden";
        } catch { n.loaded = false; }
      }
    }
    async function revealInTree(path) {
      const parts = path.split("/");
      for (let i = 1; i < parts.length; i++) await toggle(parts.slice(0, i).join("/"), true);
      nodes.forEach((n, p) => n.row.classList.toggle("on", p === path));
    }
    async function loadShares() {
      const shares = await API.get("/api/files/shares");
      kickJobs();
      nodes.clear();
      shareAccess = Object.fromEntries(shares.map((s) => [s.name, s.access]));
      tree.replaceChildren(...(shares.length ? shares.map((s) => treeNode(s.name, s.name, 0, s.access === "ro" ? h("span", { class: "muted fs-ro" }, "read-only") : null))
        : [h("p", { class: "muted", style: "padding:8px" }, "No shared folders yet. Create one in Control Panel → Shared Folder.")]));
      if (arg?.path) return showItem(arg);
      if (shares.length && !st.path) go(shares[0].name);
    }
    // open a folder and select an item in it (Universal Search, ...)
    async function showItem(a) {
      await go(a.path);
      if (a.select) {
        st.sel = new Set([a.select]);
        render();
        body.querySelector(".sel")?.scrollIntoView?.({ block: "nearest" });
      }
    }
    if (win) win.navigate = showItem;

    // ---------- navigation ----------
    async function go(path, keepHistory = false, fromHistory = false) {
      if (!path) return;
      let r;
      try { r = await API.get(`/api/files/list?path=${encodeURIComponent(path)}&hidden=${st.hidden}`); }
      catch (e) { return toast("Error: " + e.message); }
      if (!fromHistory && !keepHistory && st.path && st.path !== r.path) { st.back.push(st.path); st.fwd = []; }
      Object.assign(st, { path: r.path, items: r.items, access: r.access, search: null, last: null, limit: BATCH });
      st.sel.clear();
      searchBox.value = "";
      searchBox.placeholder = `Search in ${r.path.split("/").pop()}`;
      render();
      revealInTree(r.path);
    }
    function history(dir) {
      const from = dir < 0 ? st.back : st.fwd, to = dir < 0 ? st.fwd : st.back;
      const p = from.pop(); if (!p) return;
      to.push(st.path);
      go(p, false, true);
    }
    async function runSearch(q) {
      if (!q.trim()) return closeSearch();
      status.textContent = "Searching…";
      const base = st.search ? st.search.base : st.path;
      let r;
      try { r = await API.get(`/api/files/search?path=${encodeURIComponent(base)}&q=${encodeURIComponent(q)}&hidden=${st.hidden}`); }
      catch (e) { return toast(e.message); }
      st.search = { q, truncated: r.truncated, base };
      st.items = r.items; st.sel.clear(); st.last = null; st.limit = BATCH;
      render();
    }
    function closeSearch() { if (st.search) go(st.search.base, true); }

    // ---------- rendering ----------
    const cmp = {
      name: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" }),
      size: (a, b) => a.size - b.size,
      type: (a, b) => fileType(a).localeCompare(fileType(b)) || cmp.name(a, b),
      mtime: (a, b) => a.mtime - b.mtime,
      folder: (a, b) => (a.folder || "").localeCompare(b.folder || "") || cmp.name(a, b),
    };
    function sorted() {
      const f = cmp[st.sort.key] || cmp.name;
      return [...st.items].sort((a, b) => (b.dir - a.dir) || (st.sort.asc ? f(a, b) : f(b, a)));
    }
    function renderPath() {
      if (st.search) {
        pathbar.onclick = null;
        pathbar.replaceChildren(h("span", { class: "fs-crumb static" }, `Search results for “${st.search.q}” in ${st.search.base}`),
          h("span", { style: "flex:1" }), h("button", { class: "btn fs-nav", title: "Close search", onclick: closeSearch }, "✕"));
        return;
      }
      const parts = st.path.split("/");
      pathbar.replaceChildren(...parts.flatMap((p, i) => [i ? h("span", { class: "fs-sep" }, "›") : null,
        (() => { const b = h("button", { class: "fs-crumb", translate: "no", onclick: (e) => { e.stopPropagation(); go(parts.slice(0, i + 1).join("/")); } }, p);
          dropOn(b, () => parts.slice(0, i + 1).join("/")); return b; })()]),
        h("span", { style: "flex:1" }));
      pathbar.onclick = () => {   // click the empty part of the bar to type a path
        const inp = h("input", { value: st.path, class: "fs-path-input",
          onkeydown: (e) => { if (e.key === "Enter") go(inp.value.trim().replace(/^\/+|\/+$/g, "")); if (e.key === "Escape") renderPath(); },
          onblur: () => setTimeout(renderPath, 150) });
        pathbar.onclick = null;
        pathbar.replaceChildren(inp); inp.focus(); inp.select();
      };
    }
    function clickItem(e, it, idx, rows) {
      const p = itemPath(it);
      if (e.shiftKey && st.last != null) {
        const [a, b] = [Math.min(st.last, idx), Math.max(st.last, idx)];
        if (!(e.ctrlKey || e.metaKey)) st.sel.clear();
        rows.slice(a, b + 1).forEach((x) => st.sel.add(itemPath(x)));
      } else if (e.ctrlKey || e.metaKey) {
        st.sel.has(p) ? st.sel.delete(p) : st.sel.add(p);
        st.last = idx;
      } else if (TOUCH) {
        // phones/tablets: a tap opens a folder; files are picked one by one (then use Action)
        if (it.dir) return open(it);
        st.sel.has(p) ? st.sel.delete(p) : st.sel.add(p);
        st.last = idx;
      } else {
        st.sel.clear(); st.sel.add(p); st.last = idx;
      }
      paintSel();
    }
    // (a big folder: changing the selection repaints the highlights, not thousands of rows)
    function paintSel() {
      for (const el of list.querySelectorAll("[data-p]")) el.classList.toggle("sel", st.sel.has(el.dataset.p));
      renderStatus();
    }
    let moreObs = null;
    function render() {
      if (moreObs) { moreObs.disconnect(); moreObs = null; }
      renderPath();
      bBack.disabled = !st.back.length; bFwd.disabled = !st.fwd.length;
      viewBtn.textContent = st.view === "list" ? "▦" : "☰";
      const rows = sorted();
      const open = (it) => (it.dir ? go(itemPath(it)) : openFile(it));
      const ctx = (e, it, idx) => {
        e.preventDefault(); e.stopPropagation();
        if (it && !st.sel.has(itemPath(it))) { st.sel.clear(); st.sel.add(itemPath(it)); st.last = idx; paintSel(); }
        if (!it && st.sel.size) { st.sel.clear(); paintSel(); }
        popup(null, it ? actionItems() : [["New folder", newFolder, !rw()], ["Upload files…", () => { upTo = null; fileInput.click(); }, !rw()],
          ["Paste", paste, !rw() || !st.clip], null, ["Refresh", () => go(st.path, true)], ["Properties", properties, !!st.search]], e.clientX, e.clientY);
      };
      let content, more = null;
      const shown = rows.slice(0, st.limit || BATCH);
      const dnd = (el, it) => {
        if (!TOUCH) {
          el.draggable = true;
          // drag out to the computer's desktop or a folder (Chrome and Edge): a download link has to be ready before the drag starts
          el.addEventListener("pointerdown", (e) => {
            if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
            const p = itemPath(it), paths = st.sel.has(p) ? [...st.sel] : [p], key = paths.join("\n");
            const name = paths.length > 1 ? `${st.path.split("/").pop() || "files"}.zip` : it.dir ? `${it.name}.zip` : it.name;
            if (dragOut && dragOut.key === key && dragOut.until > Date.now()) return;
            dragOut = { key, name, url: null, until: Date.now() + 50000 };
            const mine = dragOut;
            API.post("/api/files/ticket", { paths }).then((r) => { mine.url = location.origin + r.url; }).catch(() => {});
          });
          el.addEventListener("dragstart", (e) => {
            if (!st.sel.has(itemPath(it))) { st.sel.clear(); st.sel.add(itemPath(it)); paintSel(); }
            dragFrom(e, [...st.sel]);
            const out = dragOut;
            if (out && out.url && out.key === [...st.sel].join("\n")) {
              e.dataTransfer.setData("DownloadURL", `application/octet-stream:${out.name.replace(/:/g, "_")}:${out.url}`);
              dragOut = null;     // (a link works once)
            }
          });
          el.addEventListener("dragend", dragEnd);
        }
        if (it.dir) dropOn(el, () => itemPath(it));
        return el;
      };
      const tile = (it, i) => dnd(h("div", {
          class: "fs-tile" + (st.sel.has(itemPath(it)) ? " sel" : ""), "data-p": itemPath(it), title: it.folder ? `${it.folder}/${it.name}` : it.name,
          onclick: (e) => { e.stopPropagation(); clickItem(e, it, i, rows); }, ondblclick: () => open(it), oncontextmenu: (e) => ctx(e, it, i) },
          !it.dir && THUMBABLE.has(previewKind(it.name)) ? lazyThumb(itemPath(it), fsIcon(it, 56)) : fsIcon(it, 56),
          h("div", { class: "fs-tile-name" }, it.name)), it);
      const row = (it, i) => dnd(h("tr", { class: st.sel.has(itemPath(it)) ? "sel" : "", "data-p": itemPath(it),
            onclick: (e) => { e.stopPropagation(); clickItem(e, it, i, rows); }, ondblclick: () => open(it), oncontextmenu: (e) => ctx(e, it, i) },
            h("td", {}, h("div", { class: "fs-name" }, fsIcon(it, 20), h("span", {}, it.name))),
            st.search ? h("td", { class: "muted fs-ellipsis" }, h("a", { href: "#", translate: "no", onclick: (e) => { e.preventDefault(); go(it.folder); } }, it.folder)) : null,
            h("td", { class: "muted" }, it.dir ? "" : fmtBytes(it.size)),
            h("td", { class: "muted" }, fileType(it)),
            h("td", { class: "muted" }, DATE_FMT.format(new Date(it.mtime * 1000)))), it);
      if (!rows.length) {
        content = h("div", { class: "fs-empty muted" }, st.search ? "Nothing found." : rw() ? "This folder is empty. Drop files here to upload them." : "This folder is empty.");
      } else if (st.view === "grid") {
        content = h("div", { class: "fs-grid" }, shown.map(tile));
      } else {
        const col = (key, label, style) => h("th", { style, class: "fs-sortable", onclick: () => { st.sort = { key, asc: st.sort.key === key ? !st.sort.asc : true }; st.limit = BATCH; render(); } },
          label, st.sort.key === key ? h("span", { class: "fs-caret" }, st.sort.asc ? " ▲" : " ▼") : null);
        content = h("table", { class: "fs-table" },
          h("tr", {}, col("name", "Name"), st.search ? col("folder", "Folder", "width:200px") : null, col("size", "Size", "width:100px"),
            col("type", "File Type", "width:160px"), col("mtime", "Modified Date", "width:150px")),
          shown.map(row));
      }
      if (rows.length > shown.length) {
        // the rest comes in batches as you scroll near the end (a folder of 10 000 mails opens at once)
        more = h("div", { class: "muted", style: "padding:10px;text-align:center;font-size:12px" }, `${shown.length.toLocaleString()} / ${rows.length.toLocaleString()} …`);
        moreObs = "IntersectionObserver" in window ? new IntersectionObserver((ent) => {
          if (!ent[0].isIntersecting) return;
          const from = st.limit || BATCH, to = Math.min(rows.length, from + BATCH * 2);
          st.limit = to;
          const add = rows.slice(from, to).map((it, j) => (st.view === "grid" ? tile : row)(it, from + j));
          content.append(...add);
          more.textContent = `${to.toLocaleString()} / ${rows.length.toLocaleString()} …`;
          if (to >= rows.length) { moreObs.disconnect(); more.remove(); }
        }, { rootMargin: "600px" }) : null;
        moreObs?.observe(more);
        if (!moreObs) { st.limit = rows.length; return render(); }
      }
      list.replaceChildren(content, ...(more ? [more] : []));
      list.oncontextmenu = (e) => ctx(e, null);
      list.onclick = () => { if (st.sel.size) { st.sel.clear(); paintSel(); } };
      renderStatus();
    }
    function renderStatus() {
      const n = st.sel.size;
      const bytes = (n ? selected() : st.items).filter((i) => !i.dir).reduce((a, i) => a + i.size, 0);
      status.replaceChildren(h("span", {}, `${st.items.length} item${st.items.length === 1 ? "" : "s"}` + (st.search?.truncated ? " (first results only)" : "")),
        n ? h("span", {}, ` · ${n} selected${bytes ? " · " + fmtBytes(bytes) : ""}`) : null,
        st.access !== "rw" && !st.search ? h("span", {}, " · read-only") : null,
        st.clip ? h("span", {}, ` · ${st.clip.paths.length} item(s) to ${st.clip.move ? "move" : "copy"} - open a folder and Paste`) : null);
    }

    // ---------- menus ----------
    function actionItems() {
      const sel = selected(), n = sel.length, one = n === 1 ? sel[0] : null;
      const canWrite = st.access === "rw" || (st.search && n);
      return [
        ["Open", () => (one.dir ? go(itemPath(one)) : openFile(one)), !one],
        ["Download", downloadSel, !n],
        ["Share link…", () => shareLink(itemPath(one), one.name), !one || !!st.search && !one],
        ["Previous versions…", () => previousVersions(itemPath(one), one), !one],
        ...(one && !one.dir && ARCHIVE.test(one.name) ? [null,
          [`${t("Extract to")} “${archiveStem(one.name)}/”`, () => extract(one, true), !rw()],
          [t("Extract here"), () => extract(one, false), !rw()],
          [t("Extract to…"), () => extract(one, true, true), false]] : []),
        ...(one && !one.dir && FUN_EXT.test(one.name) ? [null,
          ["✨ " + t("Have fun with this photo…"), () => photoFunDialog(itemPath(one), one.name), !canWrite]] : []),
        ...(n > 1 && !st.search && sel.every((x) => !x.dir && FUN_EXT.test(x.name)) ? [null,
          ["✨ " + t("Have fun with these photos…"), () => photoFunManyDialog({ paths: sel.map(itemPath) }, { count: n, text: `${n} ${t("photos")}` }), !canWrite]] : []),
        ...(n > 1 && !st.search && sel.every((x) => !x.dir && /\.(png|jpe?g)$/i.test(x.name)) ? [
          ["🎬 " + t("Make a video from these…"), () => makeVideoDialog({ paths: sel.map(itemPath) }, n, st.path), !canWrite]] : []),
        ...(one && one.dir && !st.search ? [null,
          ["✨ " + t("Have fun with every photo in it…"), () => photoFunManyDialog({ folder: itemPath(one) }, { count: one.photos ?? 0, text: `${t("Every photo in")} ${one.name}` }), !canWrite],
          ["🎬 " + t("Make a video from the pictures in it…"), async () => {
            const r = await API.get(`/api/files/list?path=${encodeURIComponent(itemPath(one))}`).catch(() => ({ items: [] }));
            const pics = r.items.filter((it) => !it.dir && /\.(png|jpe?g)$/i.test(it.name) && !it.name.startsWith("."));
            if (!pics.length) return toast(t("There are no PNG or JPG pictures in that folder"));
            makeVideoDialog({ folder: itemPath(one) }, pics.length, itemPath(one));
          }, !canWrite]] : []),
        ...(one && !one.dir && previewKind(one.name) === "video" && !/^\.(capturing|enhancing) - /.test(one.name) ? [
          ["✨ " + t("Have fun with this video, frame by frame…"), () => photoFunManyDialog(null, null, { path: itemPath(one), name: one.name }), !canWrite],
          ["🎞 " + t("Extract frames…"), () => extractFramesDialog(itemPath(one), one.name), !canWrite]] : []),
        ...(isAdmin && one && !one.dir && (/\.(tc|hc|vc|tcrypt|veracrypt)$/i.test(one.name) || !one.name.replace(/^\./, "").includes(".")) && (one.size || 0) >= 262144 ? [null,
          ["🔑 " + t("Open encrypted container…"), () => tcryptOpenDialog({ path: itemPath(one) }, one.name, (r) => WM.open("files", { path: r.share })), false]] : []),
        ...(isAdmin && one && !one.dir && previewKind(one.name) === "video" && !/^\.(capturing|enhancing) - /.test(one.name) ? [null,
          [t("Enhance video…"), () => enhanceDialog(one), !canWrite],
          [t("Make subtitles…"), () => subtitlesDialog(one), !canWrite]] : []),
        ...(n && !st.search ? [null,
          [`${t("Compress to")} “${zipName(sel)}”`, () => compress(sel, { format: "zip" }), !rw()],
          [t("Compress…"), () => compressDialog(sel), false]] : []),
        null,
        ["Copy to…", () => transferTo(false), !n],
        ["Move to…", () => transferTo(true), !n || !canWrite],
        ["Copy", () => clip(false), !n],
        ["Cut", () => clip(true), !n || !canWrite],
        ["Paste", paste, !rw() || !st.clip],
        null,
        ["Rename", renameSel, !one || !canWrite],
        ["Delete", deleteSel, !n || !canWrite, "danger"],
        null,
        ["Properties", properties, !n && !!st.search],
      ];
    }
    function popup(anchor, items, x, y) {
      document.querySelectorAll(".fs-pop").forEach((m) => m.remove());
      const m = h("div", { class: "fs-pop" }, items.map((it) => it === null ? h("div", { class: "fs-pop-sep" })
        : h("button", { disabled: !!it[2], class: it[3] || "", onclick: () => { m.remove(); it[1](); } }, it[0])));
      document.body.append(m);
      const r = anchor ? anchor.getBoundingClientRect() : { left: x, bottom: y };
      m.style.left = Math.max(8, Math.min(r.left, innerWidth - m.offsetWidth - 8)) + "px";
      m.style.top = Math.max(8, Math.min(r.bottom + 4, innerHeight - m.offsetHeight - 8)) + "px";
      setTimeout(() => document.addEventListener("click", () => m.remove(), { once: true }), 0);
    }

    // ---------- extract archives (backend archive.py: 7-Zip / tarfile, unpacked where nobody else can reach) ----------
    async function extract(item, folder, pick = false, password = "") {
      let dest;
      if (pick) {
        dest = await pickFolder("Extract to", st.search ? st.search.base : st.path);
        if (!dest) return;
      }
      let r;
      try { r = await API.post("/api/files/extract", { path: itemPath(item), dest, folder, password }); }
      catch (e) { return toast("Error: " + (e.message || e)); }
      kickJobs();
      const bar = h("div", { style: "height:100%;width:0%;background:var(--accent);transition:width .3s" });
      const line = h("div", { class: "muted", style: "font-size:12px" }, t("Checking the archive…"));
      let closed = false, timer = null;
      const close = modal(`${t("Extracting")} ${item.name}`, h("div", { style: "display:grid;gap:8px;min-width:320px" },
        h("div", { style: "height:8px;background:var(--panel-2);border-radius:4px;overflow:hidden" }, bar), line),
        [[t("Stop"), async () => { await API.post(`/api/files/extract/${r.id}/stop`).catch(() => {}); }, ""],
         [t("Run in the background"), () => { closed = true; close(); }, "primary"]]);
      const poll = async () => {
        let j;
        try { j = await API.get(`/api/files/extract/${r.id}`); } catch { return; }
        bar.style.width = (j.percent || 0) + "%";
        line.textContent = j.state === "copying" ? t("Putting the files in place…")
          : `${j.percent || 0}%` + (j.total ? ` · ${fmtBytes(j.total)} · ${j.files} ${t("items")}` : "");
        if (j.state === "done" || j.state === "failed") {
          if (!closed) close();
          if (j.state === "done") {
            toast(`${t("Extracted")} ${item.name}` + (j.folder ? ` → ${j.folder}/` : "") + (j.dropped || j.links_refused ? ` (${t("links left out")})` : ""));
            go(st.path, true);
          } else if (j.code === 401) {
            const pw = prompt(`${item.name}: ${t(j.error)}.\n${t("Password")}:`);
            if (pw) extract(item, folder, false, pw);
          } else toast(`${t("Couldn't extract")} ${item.name}: ${t(j.error || "")}`);
          return;
        }
        timer = setTimeout(poll, 800);
      };
      poll();
    }

    // ---------- compress (backend archive.py: copied privately first, then 7-Zip / tarfile) ----------
    function zipName(sel, ext = "zip") {
      const base = sel.length === 1 ? (sel[0].dir ? sel[0].name : sel[0].name.replace(/\.[^.]+$/, "") || sel[0].name)
        : (st.path.split("/").filter(Boolean).pop() || "archive");
      return `${base.replace(/^\.+/, "") || "archive"}.${ext}`;
    }
    function subtitlesDialog(one) {
      const subs = typeof subtitlePicker === "function" ? subtitlePicker() : null;
      const base = one.name.replace(/\.[^.]+$/, "");
      const ns = h("input", { type: "checkbox" });
      const close = modal(`${t("Make subtitles")}: ${one.name}`, h("div", { style: "display:grid;gap:10px;max-width:460px" },
        h("p", { style: "margin:0" }, t("Writes down what's said in this video, as subtitles - the video itself isn't changed.")),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("They're saved next to it as \"{name}.srt\" (Jellyfin and VLC show them). An older .srt of it is kept, renamed. Uses the Speech to text (Whisper) app, on the NAS - follow it in Tape Capture.").replace("{name}", base),
          " ", h("a", { href: "#", onclick: (e) => { e.preventDefault(); WM.open("capture"); } }, t("Open Tape Capture"))),
        subs ? subs.el : null,
        h("label", { class: "check" }, ns, " ", t("Don't add to Search what was said"))),
        [["Cancel", null, ""], [t("Make subtitles"), async () => {
          close();
          try { await API.post("/api/capture/enhance", { path: itemPath(one), subs_only: true, nosearch: ns.checked, ...(subs ? subs.value() : {}) }); toast(t("On its way - follow it in Tape Capture")); }
          catch (e) { toast(e.message); }
        }, "primary"]]);
    }
    function enhanceDialog(one) {
      const subs = typeof subtitlePicker === "function" ? subtitlePicker() : null;
      const rep = h("input", { type: "checkbox" });
      const ns = h("input", { type: "checkbox" });
      const close = modal(`${t("Enhance video")}: ${one.name}`, h("div", { style: "display:grid;gap:10px;max-width:460px" },
        h("p", { style: "margin:0" }, t("Cleans up an old video (a VHS tape, a camcorder) in the background:")),
        h("ul", { style: "margin:0;padding-left:20px;display:grid;gap:4px" },
          h("li", {}, t("smooth 60 frames a second, if the video still has both fields of the old TV picture")),
          h("li", {}, t("less noise in the picture")), h("li", {}, t("a steadier picture (shaky camcorder footage)")), h("li", {}, t("less tape hiss"))),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("This video stays as it is. The cleaned-up one is saved next to it as \"{name} (enhanced).mp4\". It takes a few hours for a 2-hour tape - follow it in Tape Capture.").replace("{name}", one.name.replace(/\.[^.]+$/, "")),
          " ", h("a", { href: "#", onclick: (e) => { e.preventDefault(); WM.open("capture"); } }, t("Open Tape Capture"))),
        h("label", { class: "check" }, rep, " ", t("Replace this video instead (it's kept, untouched, in an Originals folder next to it)")),
        subs ? h("div", { style: "display:grid;gap:4px" }, subs.el,
          h("div", { class: "muted", style: "font-size:12px" }, t("Subtitles are made when the Speech to text (Whisper) app is installed - Package Center > Containers.")),
          h("label", { class: "check" }, ns, " ", t("Don't add to Search what was said"))) : null),
        [["Cancel", null, ""], [t("Enhance"), async () => {
          close();
          try { await API.post("/api/capture/enhance", { path: itemPath(one), replace: rep.checked, nosearch: ns.checked, ...(subs ? subs.value() : {}) }); toast(t("On its way - follow it in Tape Capture")); }
          catch (e) { toast(e.message); }
        }, "primary"]]);
    }
    function compressDialog(sel) {
      const f = { format: "zip", name: zipName(sel).replace(/\.zip$/, ""), password: "", dest: undefined };
      const pw = h("input", { type: "password", autocomplete: "new-password", oninput: (e) => (f.password = e.target.value) });
      const pw2 = h("input", { type: "password", autocomplete: "new-password" });
      const pwRow = h("div", { style: "display:grid;gap:8px" },
        h("label", {}, t("Password (optional)"), pw), h("label", {}, t("Repeat the password"), pw2),
        h("div", { class: "muted", style: "font-size:12px" }, t("Without the password nobody can open the archive - not even an administrator. Keep it somewhere safe.")));
      const where = h("span", { translate: "no" }, st.path);
      const body = h("div", { class: "form" },
        h("label", {}, t("Name"), h("input", { type: "text", value: f.name, oninput: (e) => (f.name = e.target.value) })),
        h("label", {}, t("Format"), h("select", { onchange: (e) => { f.format = e.target.value; pwRow.style.display = f.format === "tar.gz" ? "none" : ""; } },
          [["zip", t(".zip - opens on every computer")], ["7z", t(".7z - smaller, needs 7-Zip on Windows")], ["tar.gz", t(".tar.gz - for Linux and Mac")]]
            .map(([v, l]) => h("option", { value: v }, l)))),
        pwRow,
        h("label", {}, t("Save in"), h("div", { style: "display:flex;gap:8px;align-items:center" }, where,
          h("button", { class: "btn", type: "button", onclick: async () => {
            const d = await pickFolder("Save the archive in", st.path);
            if (d) { f.dest = d; where.textContent = d; }
          } }, t("Change…")))));
      const close = modal(`${t("Compress")} ${sel.length === 1 ? sel[0].name : sel.length + " " + t("items")}`, body, [["Cancel", null, ""], [t("Compress"), () => {
        if (f.format !== "tar.gz" && f.password !== pw2.value) return toast(t("The passwords don't match"));
        close();
        compress(sel, { ...f, password: f.format === "tar.gz" ? "" : f.password });
      }, "primary"]]);
    }
    async function compress(sel, opts) {
      let r;
      try { r = await API.post("/api/files/compress", { paths: sel.map(itemPath), ...opts }); }
      catch (e) { return toast("Error: " + (e.message || e)); }
      kickJobs();
      const bar = h("div", { style: "height:100%;width:0%;background:var(--accent);transition:width .3s" });
      const line = h("div", { class: "muted", style: "font-size:12px" }, t("Gathering the files…"));
      let closed = false;
      const close = modal(`${t("Compressing")} ${sel.length === 1 ? sel[0].name : sel.length + " " + t("items")}`,
        h("div", { style: "display:grid;gap:8px;min-width:320px" },
          h("div", { style: "height:8px;background:var(--panel-2);border-radius:4px;overflow:hidden" }, bar), line),
        [[t("Stop"), async () => { await API.post(`/api/files/compress/${r.id}/stop`).catch(() => {}); }, ""],
         [t("Run in the background"), () => { closed = true; close(); }, "primary"]]);
      const poll = async () => {
        let j;
        try { j = await API.get(`/api/files/compress/${r.id}`); } catch { return; }
        bar.style.width = (j.percent || 0) + "%";
        line.textContent = j.state === "preparing" ? t("Gathering the files…") : j.state === "copying" ? t("Saving the archive…")
          : `${j.percent || 0}%` + (j.total ? ` · ${fmtBytes(j.total)} · ${j.files} ${t("items")}` : "");
        if (j.state === "done" || j.state === "failed") {
          if (!closed) close();
          if (j.state === "done") { toast(`${t("Created")} ${j.name} (${fmtBytes(j.size)})`); go(st.path, true); }
          else toast(`${t("Couldn't compress")}: ${t(j.error || "")}`);
          return;
        }
        setTimeout(poll, 800);
      };
      poll();
    }

    // ---------- previous versions (snapshots + backups; backend versions.py) ----------
    async function previousVersions(path, item) {
      const box = h("div", {}, h("p", { class: "muted" }, t("Looking for earlier versions…")));
      const close = modal(`${t("Previous versions of")} ${item.name}`, box);
      const when = (s) => (s ? new Date(s * 1000).toLocaleString() : "-");
      const q = encodeURIComponent(path);
      const restore = async (v, mode) => {
        if (mode === "replace" && !confirm(t("Replace the current version with this one? The current one goes to the recycle bin (if it is on)."))) return;
        const r = await act(() => API.post("/api/versions/restore", { path, source: v.source, id: v.id, task: v.task || "", mode }));
        if (r) { toast(`${t("Restored")}: ${r.name}`); close(); go(st.path, true); }
      };
      const table = (list, can) => h("table", {}, list.map((v) => h("tr", {},
        h("td", {}, h("b", {}, when(v.time)), h("div", { class: "muted", style: "font-size:12px" },
          (v.source === "backup" ? `${t("Backup")}: ${v.task_name} · ` : `${t("Snapshot")} · `) + `${t("modified")} ${when(v.mtime)}` + (v.size != null ? ` · ${fmtBytes(v.size)}` : ""),
          v.same_as_current ? h("span", { class: "pill", style: "margin-left:6px" }, t("same as now")) : null)),
        h("td", { style: "text-align:right;white-space:nowrap" },
          v.download ? h("button", { class: "btn", onclick: async () => {
            const r = await API.post("/api/files/ticket", { path: v.download });
            const a = h("a", { href: r.url, download: "" }); document.body.append(a); a.click(); a.remove();
          } }, "Download") : null,
          can ? h("button", { class: "btn", onclick: () => restore(v, "copy") }, "Restore as copy") : null,
          can && !v.same_as_current ? h("button", { class: "btn primary", onclick: () => restore(v, "replace") }, "Restore") : null))));
      const snaps = await API.get(`/api/versions/snapshots?path=${q}`).catch((e) => ({ versions: [], note: e.message }));
      const snapBox = h("div", {}, h("h3", { class: "pc-group" }, "Snapshots"),
        snaps.versions.length ? table(snaps.versions, snaps.can_restore) : h("p", { class: "muted" }, snaps.note || t("No earlier versions in the snapshots.")));
      const backBox = h("div", {}, h("h3", { class: "pc-group", style: "margin-top:14px" }, "Backups"), h("p", { class: "muted" }, t("Searching the backups…")));
      box.replaceChildren(snapBox, backBox);
      const b = await API.get(`/api/versions/backups?path=${q}`).catch((e) => ({ versions: [], note: e.message }));
      backBox.replaceChildren(h("h3", { class: "pc-group", style: "margin-top:14px" }, "Backups"),
        b.versions.length ? table(b.versions, b.can_restore) : h("p", { class: "muted" }, b.note || t("Not found in any backup.")),
        ...(b.errors || []).map((e) => h("div", { class: "err" }, e)));
    }

    // ---------- actions ----------
    async function newFolder(at) {
      at = typeof at === "string" ? at : st.path;
      const name = prompt("New folder name", "New folder"); if (!name) return;
      await act(() => API.post("/api/files/mkdir", { path: at, name }));
      refreshTreeAt(at);
      if (at === st.path) go(st.path, true); else { await toggle(at, true); go(join(at, name)); }
    }
    function renameSel() { const it = selected()[0]; return renamePath(itemPath(it), it.name); }
    async function renamePath(path, old) {
      const name = prompt("New name", old); if (!name || name === old) return;
      try { await API.post("/api/files/rename", { path, new_name: name }); } catch (e) { return toast("Error: " + e.message); }
      const now = join(parent(path), name);
      refreshTreeAt(parent(path));
      if (st.path === path || st.path.startsWith(path + "/")) return go(now + st.path.slice(path.length), true);
      st.search ? runSearch(st.search.q) : go(st.path, true);
    }
    function deleteSel() { const sel = selected(); return deletePaths(sel.map(itemPath), sel.length === 1 ? `"${sel[0].name}"` : `${sel.length} items`); }
    async function deletePaths(paths, what) {
      if (!confirm(`Delete ${what}?\n\nShared folders with a recycle bin keep deleted items in #recycle.`)) return;
      try { await API.post("/api/files/delete", { paths }); toast("Deleted"); } catch (e) { return toast("Error: " + e.message); }
      new Set(paths.map(parent)).forEach(refreshTreeAt);
      if (paths.some((p) => st.path === p || st.path.startsWith(p + "/"))) return go(parent(paths[0]));
      st.search ? runSearch(st.search.q) : go(st.path, true);
    }
    function clip(move) { st.clip = { paths: selected().map(itemPath), move }; render(); }
    function paste() { pasteInto(st.path); }
    function pasteInto(dest) {
      const c = st.clip;
      if (c.move) st.clip = null;
      runTransfer(c.paths, dest, c.move);
    }
    async function transferTo(move) {
      const paths = selected().map(itemPath);
      const dest = await pickFolder(move ? "Move to" : "Copy to", selected()[0]?.folder || (st.search ? st.search.base : st.path));
      if (!dest) return;
      runTransfer(paths, dest, move);
    }

    // ---------- copy / move as background jobs (backend fileops.py) ----------
    async function runTransfer(paths, dest, move, conflict = "ask") {
      let r;
      try { r = await API.post("/api/files/jobs/transfer", { paths, dest, move, conflict }); }
      catch (e) { return toast("Error: " + (e.message || e)); }
      if (r.conflicts) {
        const shown = r.conflicts.slice(0, 8);
        const close = modal(t("Some items are already there"), h("div", {},
          h("p", {}, `${r.count} ${t(r.count === 1 ? "item already exists in" : "items already exist in")} `, h("b", { translate: "no" }, dest), ":"),
          h("ul", { style: "margin:6px 0 0 18px;max-height:180px;overflow:auto" }, shown.map((n) => h("li", { translate: "no" }, n)),
            r.count > shown.length ? h("li", { class: "muted" }, `… ${t("and")} ${r.count - shown.length} ${t("more")}`) : null),
          h("p", { class: "muted", style: "font-size:12px;margin-top:10px" }, t("Nothing is ever overwritten. Keep both adds a number to the new copy's name."))),
          [["Cancel", null, ""],
           [t("Skip those"), () => { close(); runTransfer(paths, dest, move, "skip"); }, ""],
           [t("Keep both"), () => { close(); runTransfer(paths, dest, move, "rename"); }, "primary"]]);
        return;
      }
      kickJobs();
      const verb = move ? t("Moving") : t("Copying");
      const bar = h("div", { style: "height:100%;width:0%;background:var(--accent);transition:width .3s" });
      const line = h("div", { class: "muted", style: "font-size:12px" }, t("Counting the files…"));
      let close = null, closed = false;
      const show = setTimeout(() => {
        close = modal(`${verb} ${paths.length === 1 ? paths[0].split("/").pop() : paths.length + " " + t("items")} → ${dest}`,
          h("div", { style: "display:grid;gap:8px;min-width:320px" },
            h("div", { style: "height:8px;background:var(--panel-2);border-radius:4px;overflow:hidden" }, bar), line),
          [[t("Stop"), async () => { await API.post(`/api/files/jobs/${r.id}/stop`).catch(() => {}); }, ""],
           [t("Run in the background"), () => { closed = true; close(); }, "primary"]]);
      }, 700);
      const poll = async () => {
        let j;
        try { j = await API.get(`/api/files/jobs/${r.id}`); } catch { return setTimeout(poll, 2000); }
        bar.style.width = (j.percent || 0) + "%";
        line.textContent = jobLine(j);
        if (j.state === "done" || j.state === "failed") {
          clearTimeout(show);
          if (close && !closed) close();
          if (j.state === "done") {
            toast(`${move ? t("Moved") : t("Copied")} ${j.copied_count} ${t(j.copied_count === 1 ? "item" : "items")} → ${dest}` +
              (j.skipped?.length ? ` · ${j.skipped.length} ${t("skipped")}` : ""));
          } else if (j.code !== 499) toast(`${move ? t("Couldn't move") : t("Couldn't copy")}: ${t(j.error || "")}` +
              (j.copied_count ? ` (${j.copied_count} ${t("items were done before that")})` : ""));
          else toast(t("Stopped") + (j.copied_count ? ` - ${j.copied_count} ${t("items were done before that")}` : ""));
          refreshTreeAt(dest);
          if (move) new Set(paths.map(parent)).forEach(refreshTreeAt);
          st.search ? runSearch(st.search.q) : go(st.path, true);
          return;
        }
        setTimeout(poll, 700);
      };
      poll();
    }
    function jobLine(j) {
      if (j.state === "preparing") return j.kind === "compress" ? t("Gathering the files…") : t("Counting the files…");
      if (j.state === "done") return t("Done");
      if (j.state === "failed") return j.code === 499 ? t("Stopped") : t(j.error || "Failed");
      if (j.kind === "transfer" && j.total)
        return `${j.percent || 0}% · ${fmtBytes(j.done || 0)} / ${fmtBytes(j.total)}` + (j.current ? ` · ${j.current}` : "");
      return `${j.percent || 0}%` + (j.total ? ` · ${fmtBytes(j.total)}` : "") + (j.files ? ` · ${j.files} ${t("items")}` : "");
    }
    const ACTIVE = ["checking", "extracting", "copying", "preparing", "compressing", "moving"];
    let jobsTimer = null, jobsList = [];
    async function kickJobs() {
      clearTimeout(jobsTimer);
      try { jobsList = await API.get("/api/files/jobs"); } catch { jobsList = []; }
      const running = jobsList.filter((j) => ACTIVE.includes(j.state)).length;
      tasksBtn.style.display = jobsList.length ? "" : "none";
      tasksBtn.textContent = running ? `${t("Background tasks")} (${running})` : t("Background tasks");
      tasksBtn.classList.toggle("primary", !!running);
      if (running && body.isConnected) jobsTimer = setTimeout(kickJobs, 1500);
    }
    function tasksDialog() {
      const box = h("div", { style: "display:grid;gap:12px;min-width:360px;max-height:60vh;overflow:auto" });
      const what = (j) => (j.state === "done"
        ? { transfer: j.move ? t("Moved") : t("Copied"), extract: t("Extracted"), compress: t("Created") }
        : { transfer: j.move ? t("Moving") : t("Copying"), extract: t("Extracting"), compress: t("Compressing") })[j.kind] || "";
      const draw = () => {
        box.replaceChildren(...(jobsList.length ? jobsList.map((j) => {
          const on = ACTIVE.includes(j.state);
          return h("div", { style: "display:grid;gap:4px" },
            h("div", { style: "display:flex;gap:8px;align-items:center" },
              h("b", { style: "flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, `${what(j)} `, h("span", { translate: "no" }, j.name || ""),
                j.dest ? h("span", { class: "muted", translate: "no" }, ` → ${j.dest}`) : null),
              on ? h("button", { class: "btn", onclick: async () => { await API.post(`/api/files/jobs/${j.id}/stop`).catch(() => {}); kickJobs(); } }, t("Stop"))
                : h("span", { class: "pill " + (j.state === "done" ? "ok" : j.code === 499 ? "" : "bad") }, t(j.state === "done" ? "done" : j.code === 499 ? "stopped" : "failed"))),
            h("div", { style: "height:6px;background:var(--panel-2);border-radius:3px;overflow:hidden" },
              h("div", { style: `height:100%;width:${j.state === "done" ? 100 : j.percent || 0}%;background:${j.state === "failed" ? "var(--bad, #d55)" : "var(--accent)"}` })),
            h("div", { class: "muted", style: "font-size:12px" }, jobLine(j)));
        }) : [h("p", { class: "muted" }, t("Nothing running."))]));
      };
      draw();
      modal(t("Background tasks"), box);
      const tick = async () => { if (!box.isConnected) return; await kickJobs(); draw(); setTimeout(tick, 1000); };
      setTimeout(tick, 1000);
    }
    function refreshTreeAt(path) {
      const n = nodes.get(path); if (!n) return;
      n.loaded = false; if (n.open) toggle(path, true);
    }
    function downloadSel() { const sel = selected(); return downloadPaths(sel.map(itemPath), sel.length > 1 || sel[0]?.dir); }
    async function downloadPaths(paths, zip) {
      const r = await API.post("/api/files/ticket", { paths });
      const a = h("a", { href: r.url, download: "" }); document.body.append(a); a.click(); a.remove();
      if (zip) toast("Downloading as a .zip file");
    }
    async function openFile(it) {
      if (OFFICE.isDoc(it.name) && await OFFICE.open(itemPath(it))) return;     // (Word/Excel/PowerPoint: ONLYOFFICE)
      // the viewer steps through the previewable files of this folder (or of the search results)
      const files = sorted().filter((x) => !x.dir && previewKind(x.name));
      const idx = files.findIndex((x) => itemPath(x) === itemPath(it));
      if (idx >= 0) return openViewer(files.map((x) => ({ name: x.name, path: itemPath(x), size: x.size })), idx);
      const r = await API.post("/api/files/ticket", { path: itemPath(it) });
      const a = h("a", { href: r.url, download: "" }); document.body.append(a); a.click(); a.remove();
    }
    // ---------- sharing links (backend sharelinks.py) ----------
    async function linkBase() {
      const a = await API.get("/api/sharelinks/addresses").catch(() => ({ names: [] }));
      const port = a.https_port === 443 ? "" : `:${a.https_port}`;
      return [a.preferred, location.origin, ...a.names.map((n) => `https://${n}${port}`)].filter((v, i, all) => v && all.indexOf(v) === i);
    }
    function linkResult(link, bases) {
      const sel = h("select", {}, bases.map((b) => h("option", { value: b }, b.replace(/^https?:\/\//, ""))));
      const url = h("input", { readonly: true, value: bases[0] + link.url, style: "width:100%", onfocus: (e) => e.target.select() });
      sel.onchange = () => (url.value = sel.value + link.url);
      return h("div", { class: "form" },
        bases.length > 1 ? h("label", {}, "Address", sel) : null,
        h("label", {}, "Link", url),
        h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async () => {
          try { await navigator.clipboard.writeText(url.value); toast("Link copied"); } catch { url.select(); document.execCommand("copy"); toast("Link copied"); }
        } }, "Copy link")),
        h("div", { class: "muted", style: "font-size:12px" },
          bases[0].includes("://192.168.") || bases[0].includes("://10.") || bases[0].includes("://172.") || bases[0].includes("localhost")
            ? t("This address only works in your home network. For people outside, set up External Access (DDNS + Let's Encrypt) and forward this port on your router:") + " " + (new URL(bases[0]).port || "443")
            : t(link.has_password ? "Anyone with this link and the password can open it." : "Anyone with this link can open it.")));
    }
    async function shareLink(path, name) {
      const f = { path, expires_days: 7, password: "", max_downloads: 0 };
      const body = h("div", { class: "form" },
        h("label", {}, "Link expires", h("select", { onchange: (e) => (f.expires_days = +e.target.value) },
          [[1, "after 1 day"], [7, "after 7 days"], [30, "after 30 days"], [90, "after 90 days"], [0, "never"]].map(([v, l]) => h("option", { value: v, selected: v === 7 }, l)))),
        h("label", {}, "Password (optional)", h("input", { type: "text", autocomplete: "off", oninput: (e) => (f.password = e.target.value) })),
        h("label", {}, "Download limit (0 = no limit)", h("input", { type: "number", min: 0, value: 0, style: "width:120px", oninput: (e) => (f.max_downloads = +e.target.value) })));
      const close = modal(t("Share") + " " + name, body, [["Cancel", null, ""], ["Create link", async () => {
        const link = await act(() => API.post("/api/sharelinks", f));
        const bases = await linkBase();
        close();
        modal(t("Link for") + " " + name, linkResult(link, bases));
      }, "primary"]]);
    }
    async function sharedLinks() {
      const [links, bases] = await Promise.all([API.get("/api/sharelinks"), linkBase()]);
      const box = h("div", { style: "max-height:60vh;overflow:auto" });
      const draw = (items) => box.replaceChildren(items.length ? h("table", {}, items.map((l) => h("tr", {},
        h("td", {}, h("b", { translate: "no" }, l.name), " ", h("span", { class: "pill " + (l.state === "active" ? "ok" : "") }, t(l.state)),
          h("div", { class: "muted", translate: "no", style: "font-size:12px" }, l.path),
          h("div", { class: "muted", style: "font-size:12px" },
            (l.expires ? t("until") + " " + new Date(l.expires * 1000).toLocaleDateString() : t("no expiry")) +
            ` · ${t("downloads")}: ${l.downloads}${l.max_downloads ? "/" + l.max_downloads : ""}` + (l.has_password ? " · 🔒 " + t("password") : ""))),
        h("td", { style: "white-space:nowrap;text-align:right;vertical-align:top" },
          h("button", { class: "btn", onclick: () => modal(l.name, linkResult(l, bases)) }, "Copy"),
          h("button", { class: "btn", onclick: async () => {
            if (!confirm(t("Delete this link? It stops working for everyone who has it."))) return;
            await act(() => API.del(`/api/sharelinks/${l.id}`), "Link deleted");
            draw(await API.get("/api/sharelinks"));
          } }, "Delete")))))
        : h("p", { class: "muted" }, "You haven't shared anything yet. Right-click a file or folder → Share link…"));
      draw(links);
      modal("Shared links", box);
    }

    async function properties(of) {
      const sel = typeof of === "string" ? [{ name: of.split("/").pop(), dir: true, folder: parent(of) }] : selected();
      const kv = (k, v) => h("tr", {}, h("td", { class: "muted", style: "width:130px" }, k), h("td", {}, v));
      const size = h("span", { class: "muted" }, "calculating…");
      const self = !sel.length;
      const target = self ? [{ name: st.path.split("/").pop(), dir: true }] : sel;
      const one = target.length === 1 ? target[0] : null;
      const paths = typeof of === "string" ? [of] : self ? [st.path] : sel.map(itemPath);
      const where = typeof of === "string" ? parent(of) : self ? parent(st.path) : (one ? one.folder || st.path : st.path);
      const table = h("table", {},
        one ? kv("Type", fileType(one)) : null,
        kv("Location", "/" + where),
        kv("Size", size),
        one && one.mtime ? kv("Modified", new Date(one.mtime * 1000).toLocaleString()) : null);
      modal(one ? one.name : `${target.length} items`, table);
      // a video or music file: what it's made of (codec, frame rate, size, sound...)
      if (one && !one.dir && ["video", "audio"].includes(previewKind(one.name))) {
        const wait = kv(t("Video"), h("span", { class: "muted" }, t("Reading…")));
        table.append(wait);
        API.get(`/api/preview/media?path=${encodeURIComponent(itemPath(one))}`)
          .then((m) => { wait.remove(); table.append(...mediaRows(m).map(([k, v]) => kv(t(k), v))); })
          .catch((e) => { wait.lastChild.textContent = e.message; });
      }
      let bytes = 0, files = 0;
      for (const p of paths) {
        const u = await API.get(`/api/files/usage?path=${encodeURIComponent(p)}`).catch(() => ({ bytes: 0, files: 0 }));
        bytes += u.bytes; files += u.files;
      }
      size.replaceChildren(`${fmtBytes(bytes)} (${bytes.toLocaleString()} bytes)` + (target.some((t) => t.dir) ? ` · ${files.toLocaleString()} file(s)` : ""));
      size.className = "";
    }
    async function uploadFiles(files, into) {
      if (!files.length) return;
      const base = into || upTo || st.path;
      upTo = null;
      if (base === st.path && !rw()) return toast("This folder is read-only for you");
      const made = new Set();
      let done = 0, skipped = 0;
      for (const f of files) {
        const rel = (f.webkitRelativePath || f.name).split("/");
        const name = rel.pop();
        let folder = base;
        for (const d of rel) {   // folder upload: create the sub-folders first
          const next = join(folder, d);
          if (!made.has(next)) {
            await API.post("/api/files/mkdir", { path: folder, name: d }).catch(() => {});
            made.add(next);
          }
          folder = next;
        }
        status.textContent = `Uploading ${name} (${done + skipped + 1}/${files.length})…`;
        const url = `/api/files/upload?path=${encodeURIComponent(folder)}&name=${encodeURIComponent(name)}`;
        let res = await fetch(url, { method: "POST", headers: { Authorization: `Bearer ${API.token}` }, body: f });
        if (res.status === 409 && confirm(`${name} already exists. Replace it?`))
          res = await fetch(url + "&overwrite=true", { method: "POST", headers: { Authorization: `Bearer ${API.token}` }, body: f });
        if (res.ok) done++;
        else if (res.status === 409) skipped++;
        else { toast(`${name}: ` + ((await res.json().catch(() => ({}))).detail || res.statusText)); skipped++; }
      }
      toast(`Uploaded ${done} file(s)` + (skipped ? `, ${skipped} skipped` : ""));
      if (made.size || base !== st.path) refreshTreeAt(base);
      go(st.path, true);
    }

    // drag & drop upload
    dropOn(list, () => (st.search ? null : st.path), null, "drop");

    // keyboard shortcuts (when the file list has focus)
    list.addEventListener("keydown", (e) => {
      const mod = e.ctrlKey || e.metaKey, sel = selected(), canWrite = st.access === "rw" || st.search;
      if (mod && e.key === "a") { st.items.forEach((i) => st.sel.add(itemPath(i))); paintSel(); }
      else if (mod && e.key === "c" && sel.length) clip(false);
      else if (mod && e.key === "x" && sel.length && canWrite) clip(true);
      else if (mod && e.key === "v" && rw() && st.clip) paste();
      else if (e.key === "Delete" && sel.length && canWrite) deleteSel();
      else if (e.key === "F2" && sel.length === 1 && canWrite) renameSel();
      else if (e.key === "Enter" && sel.length === 1) sel[0].dir ? go(itemPath(sel[0])) : openFile(sel[0]);
      else if (e.key === "Backspace" && !st.search && st.path.includes("/")) go(parent(st.path));
      else return;
      e.preventDefault();
    });

    // Folder picker for Copy to / Move to
    async function pickFolder(title, start) {
      let chosen = start;
      const label = h("div", { class: "mono muted", style: "font-size:12px;margin-top:8px" }, "/" + chosen);
      const box = h("div", { class: "fs-picker" });
      const rowsByPath = new Map(), openers = new Map();
      const pick = (path) => { chosen = path; label.textContent = "/" + path; rowsByPath.forEach((r, p) => r.classList.toggle("on", p === path)); };
      const node = (path, name, depth) => {
        const kids = h("div", { class: "hidden" });
        let loaded = false, opened = false;
        const caret = h("span", { class: "fs-twisty" }, "▸");
        const show = async (open, reload) => {
          opened = open; kids.classList.toggle("hidden", !opened); caret.textContent = opened ? "▾" : "▸";
          if (opened && (!loaded || reload)) {
            loaded = true;
            const r = await API.get(`/api/files/list?path=${encodeURIComponent(path)}&dirs_only=true`).catch(() => ({ items: [] }));
            kids.replaceChildren(...r.items.map((it) => node(join(path, it.name), it.name, depth + 1)));
            caret.style.visibility = r.items.length ? "" : "hidden";
          }
        };
        const row = h("button", { class: "fs-node" + (path === chosen ? " on" : ""), translate: "no", style: `padding-left:${8 + depth * 14}px`, onclick: () => { pick(path); show(!opened); } },
          caret, fsIcon({ dir: true, name }, 18), h("span", {}, name));
        rowsByPath.set(path, row); openers.set(path, show);
        return h("div", {}, row, kids);
      };
      const shares = (await API.get("/api/files/shares")).filter((s) => s.access === "rw");
      box.append(...shares.map((s) => node(s.name, s.name, 0)));
      // open the tree down to where the item is now, so a folder next to it is one click away
      const parts = (start || "").split("/").filter(Boolean);
      for (let i = 1; i <= parts.length; i++) { const show = openers.get(parts.slice(0, i).join("/")); if (!show) break; await show(true); }
      if (!rowsByPath.has(chosen)) chosen = shares[0]?.name || "";
      pick(chosen);
      setTimeout(() => rowsByPath.get(chosen)?.scrollIntoView({ block: "center" }), 50);
      const mk = h("button", { class: "btn small", onclick: async () => {
        const name = prompt(t("New folder name"), t("New folder")); if (!name || !chosen) return;
        try { await API.post("/api/files/mkdir", { path: chosen, name }); } catch (e) { return toast("Error: " + e.message); }
        await openers.get(chosen)(true, true);
        pick(join(chosen, name)); refreshTreeAt(chosen);
      } }, "＋ " + t("New folder"));
      return new Promise((resolve) => {
        const close = modal(title, h("div", {}, box, h("div", { style: "display:flex;gap:8px;align-items:center;justify-content:space-between" }, label, mk)), [
          ["Cancel", () => { close(); resolve(null); }],
          ["OK", () => { close(); resolve(chosen); }, "primary"]]);
      });
    }

    loadShares();
  },
});

const FS_TYPES = {
  image: [["jpg", "jpeg", "png", "gif", "webp", "heic", "heif", "bmp", "svg", "tif", "tiff", "raw", "cr2", "nef", "arw", "dng"], "#22c55e", "Image"],
  video: [["mp4", "mkv", "mov", "avi", "webm", "m4v", "wmv", "mts", "m2ts", "ts", "flv"], "#a855f7", "Video"],
  audio: [["mp3", "flac", "wav", "m4a", "ogg", "aac", "opus", "wma", "alac", "aiff"], "#ec4899", "Audio"],
  archive: [["zip", "7z", "rar", "gz", "tgz", "tar", "xz", "bz2", "zst", "iso", "img", "dmg"], "#a16207", "Archive"],
  pdf: [["pdf"], "#ef4444", "PDF document"],
  doc: [["doc", "docx", "odt", "rtf", "pages"], "#3b82f6", "Document"],
  sheet: [["xls", "xlsx", "ods", "csv", "numbers"], "#16a34a", "Spreadsheet"],
  slides: [["ppt", "pptx", "odp", "key"], "#f97316", "Presentation"],
  text: [["txt", "md", "log", "ini", "conf", "cfg", "nfo", "srt"], "#64748b", "Text"],
  code: [["js", "ts", "py", "sh", "html", "css", "json", "xml", "yml", "yaml", "php", "c", "h", "cpp", "go", "rs", "java", "sql"], "#0ea5e9", "Code"],
  exe: [["exe", "msi", "deb", "rpm", "apk", "spk", "pkg", "appimage"], "#475569", "Program"],
};
function fsKind(name) {
  const ext = name.includes(".") ? name.split(".").pop().toLowerCase() : "";
  for (const [k, [exts]] of Object.entries(FS_TYPES)) if (exts.includes(ext)) return [k, ext];
  return ["file", ext];
}
function fileType(it) {
  if (it.dir) return t("Folder");
  const [k, ext] = fsKind(it.name);
  if (k === "file") return ext ? `${ext.toUpperCase()} ${t("file")}` : t("File");
  return FS_TYPES[k][0].length === 1 ? t(FS_TYPES[k][2]) : `${t(FS_TYPES[k][2])} (${ext.toUpperCase()})`;
}
// SVG folder / file icon; files get a coloured badge with their extension.
// Rows in a big folder are drawn in batches (BATCH, then more while scrolling); dates with one shared formatter
const BATCH = 300;
const DATE_FMT = new Intl.DateTimeFormat(undefined, { dateStyle: "short", timeStyle: "short" });
const FS_ICONS = new Map();          // (one icon per kind and size, copied - not drawn again for every row)

function fsIcon(it, size = 20) {
  const [k, ext] = it.dir ? ["dir", ""] : fsKind(it.name);
  const key = `${size}|${k}|${it.dir ? "" : (ext || "").slice(0, 4)}`;
  let tpl = FS_ICONS.get(key);
  if (!tpl) {
    tpl = fsIconDraw(it, size);
    if (FS_ICONS.size < 500) FS_ICONS.set(key, tpl);
    else return tpl;
  }
  return tpl.cloneNode(true);
}

function fsIconDraw(it, size) {
  const span = document.createElement("span");
  span.className = "fs-icon";
  if (it.dir) {
    span.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 6.5a2 2 0 0 1 2-2h4.6l2 2h8.4a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-15a2 2 0 0 1-2-2z" fill="#f5b83d"/><path d="M2.5 9h19v8.5a2 2 0 0 1-2 2h-15a2 2 0 0 1-2-2z" fill="#fbcd5a"/></svg>`;
    return span;
  }
  const [k, ext] = fsKind(it.name);
  const color = FS_TYPES[k]?.[1] || "#94a3b8";
  const label = (ext || "").slice(0, 4).toUpperCase().replace(/[^A-Z0-9]/g, "");
  span.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true"><path d="M6.5 2.5h8l4.5 4.5v13a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 5 20V4a1.5 1.5 0 0 1 1.5-1.5z" fill="#e8edf3"/><path d="M14.5 2.5V7H19z" fill="#c3ccd8"/>` +
    (label && size >= 20 ? `<rect x="3" y="12" width="15" height="7" rx="1.5" fill="${color}"/><text x="10.5" y="17.3" font-size="${label.length > 3 ? 4.2 : 5}" font-family="system-ui,sans-serif" font-weight="700" fill="#fff" text-anchor="middle">${label}</text>`
      : `<rect x="7.5" y="12.5" width="9" height="1.8" rx=".9" fill="${color}"/><rect x="7.5" y="16" width="6" height="1.8" rx=".9" fill="${color}"/>`) + `</svg>`;
  return span;
}
