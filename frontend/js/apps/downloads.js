// Download Station (backend: downloads.py - aria2 as its own account; HTTP(S), FTP, BitTorrent, magnet links).
WM.register("downloads", {
  name: "Download Station", icon: "⬇", color: "#22c55e", w: 960, h: 640,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let timer = null;
    win.cleanup.push(() => clearTimeout(timer));
    const rate = (b) => (b ? `${fmtBytes(b)}/s` : "-");
    const eta = (s) => (s == null ? "" : s > 86400 ? `${Math.round(s / 86400)} d` : s > 3600 ? `${Math.round(s / 3600)} h` : s > 60 ? `${Math.round(s / 60)} min` : `${s} s`);
    const STATE = { active: ["info", "Downloading"], waiting: ["", "Waiting"], paused: ["", "Paused"], complete: ["ok", "Done"],
                    error: ["bad", "Failed"], removed: ["", "Removed"] };
    let lastDest = "";

    async function draw() {
      clearTimeout(timer);
      const s = await API.get("/api/downloads/status");
      if (!s.installed) return drawInstall(s);
      const list = await API.get("/api/downloads").catch((e) => ({ error: e.message }));
      const rows = Array.isArray(list) ? list.map((d) => {
        const st = d.status === "active" && d.torrent && d.total && d.done >= d.total ? ["ok", "Seeding"] : (STATE[d.status] || ["", d.status]);
        const pct = d.total ? Math.floor((100 * d.done) / d.total) : 0;
        return h("div", { class: "card", style: "display:grid;gap:6px" },
          h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
            h("b", { translate: "no", style: "flex:1;min-width:200px;overflow-wrap:anywhere" }, d.metadata ? `${d.name} (${t("getting the torrent's details")})` : d.name),
            h("span", { class: "pill " + st[0] }, t(st[1])),
            d.status === "active" || d.status === "waiting" ? h("button", { class: "btn", onclick: () => act(() => API.post(`/api/downloads/${d.gid}/pause`)).then(draw) }, t("Pause")) : null,
            d.status === "paused" ? h("button", { class: "btn", onclick: () => act(() => API.post(`/api/downloads/${d.gid}/resume`)).then(draw) }, t("Resume")) : null,
            h("button", { class: "btn danger", onclick: async () => {
              const del = d.status !== "complete" ? confirm(t("Remove this download and the part already downloaded?")) || null
                : confirm(t("Remove it from the list? (OK = keep the downloaded files, Cancel = also delete them)")) ? false : confirm(t("Delete the downloaded files too?")) ? true : null;
              if (del === null) return;
              await act(() => API.del(`/api/downloads/${d.gid}?delete_files=${d.status !== "complete" ? true : del}`), "Removed"); draw();
            } }, t("Remove"))),
          h("div", { style: "height:6px;background:var(--panel-2);border-radius:3px;overflow:hidden" },
            h("div", { style: `height:100%;width:${pct}%;background:${d.status === "error" ? "var(--bad,#ef4444)" : "var(--accent)"}` })),
          h("div", { class: "muted", style: "font-size:12px" },
            `${fmtBytes(d.done)} / ${d.total ? fmtBytes(d.total) : "?"} (${pct}%) · ↓ ${rate(d.down)}` + (d.torrent ? ` · ↑ ${rate(d.up)} · ${d.seeders} ${t("seeders")}, ${d.peers} ${t("connections")}` : "")
            + (d.eta != null && d.status === "active" ? ` · ${eta(d.eta)} ${t("left")}` : "") + ` · /${d.dest}` + (s.admin ? ` · ${d.owner}` : ""),
            d.error ? h("div", { class: "err" }, d.error) : null));
      }) : [h("div", { class: "err" }, list.error)];
      pane.replaceChildren(h("h2", {}, "Download Station"),
        h("div", { class: "toolbar" },
          h("button", { class: "btn primary", onclick: () => addTask() }, t("Add a download")),
          h("button", { class: "btn", onclick: () => act(() => API.post("/api/downloads/clear-finished"), "Cleared").then(draw) }, t("Clear finished")),
          s.admin ? h("button", { class: "btn", onclick: () => settings(s.config) }, t("Settings")) : null,
          s.running ? null : h("span", { class: "pill bad" }, t("not running"))),
        rows.length ? h("div", { style: "display:grid;gap:8px" }, rows) : h("p", { class: "muted" }, t("No downloads. Add a link (http, https, ftp), a magnet link or a .torrent file.")));
      if (Array.isArray(list) && list.some((d) => ["active", "waiting"].includes(d.status))) timer = setTimeout(draw, 3000);
    }

    function drawInstall(s) {
      pane.replaceChildren(h("h2", {}, "Download Station"),
        h("div", { class: "card", style: "max-width:620px" },
          h("p", {}, t("Download files from the web, FTP and BitTorrent (also magnet links) straight into your shared folders - the NAS keeps going while your computer is off.")),
          h("p", { class: "muted" }, t("It runs as its own restricted account and may only write into the folders you download into.")),
          !s.admin ? h("p", { class: "muted" }, t("An administrator has to install it first."))
            : s.installing ? h("div", { class: "muted" }, "⏳ ", t("Installing…"))
            : h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/downloads/install"), "Installing"); setTimeout(draw, 4000); } }, t("Install Download Station"))));
      if (s.installing) timer = setTimeout(draw, 4000);
    }

    async function addTask() {
      const shares = (await API.get("/api/files/shares")).filter((x) => x.access === "rw" && x.name !== "home");
      const f = { urls: "", dest: lastDest || shares[0]?.name || "", torrent: "" };
      const tlabel = h("span", { class: "muted" });
      const form = h("div", { class: "form" },
        h("label", {}, t("Links (one per line): http(s)://, ftp://, magnet:?"), h("textarea", { rows: 4, class: "mono", oninput: (e) => (f.urls = e.target.value) })),
        h("label", {}, t("or a .torrent file"), h("input", { type: "file", accept: ".torrent,application/x-bittorrent", onchange: async (e) => {
          const file = e.target.files[0]; if (!file) return;
          const buf = new Uint8Array(await file.arrayBuffer());
          let bin = ""; for (let i = 0; i < buf.length; i += 32768) bin += String.fromCharCode(...buf.subarray(i, i + 32768));
          f.torrent = btoa(bin); tlabel.textContent = file.name;
        } }), tlabel),
        h("label", {}, t("Save to (shared folder, optionally a subfolder)"),
          h("input", { list: "dl-shares", value: f.dest, oninput: (e) => (f.dest = e.target.value.trim().replace(/^\/+/, "")) }),
          h("datalist", { id: "dl-shares" }, shares.map((x) => h("option", { value: x.name })))));
      const close = modal(t("Add a download"), form, [["Cancel", null], [t("Download"), async () => {
        try {
          await act(() => API.post("/api/downloads", { urls: f.urls.split("\n"), torrent: f.torrent, dest: f.dest }), "Added");
          lastDest = f.dest; close(); draw();
        } catch { /* (shown) */ }
      }, "primary"]]);
    }

    function settings(c) {
      const f = { ...c };
      const num = (k, label, step = 1) => h("label", {}, t(label), h("input", { type: "number", min: 0, step, value: f[k], oninput: (e) => (f[k] = +e.target.value) }));
      const close = modal(t("Download Station settings"), h("div", { class: "form" },
        h("div", { style: "display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px" },
          num("max_active", "Downloads at the same time"), num("bt_port", "BitTorrent port"),
          num("down_kbps", "Download limit (KB/s, 0 = none)"), num("up_kbps", "Upload limit (KB/s, 0 = none)"),
          num("seed_ratio", "Keep seeding until ratio", 0.1), num("seed_hours", "…or for hours", 1)),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!f.allow_lan, onchange: (e) => (f.allow_lan = e.target.checked) }),
          t("Allow downloads from the local network")),
        h("p", { class: "muted", style: "font-size:12px" }, t("Off: links to addresses on your own network (routers, printers, other devices) are refused, so a download link can't be used to reach them. The NAS itself is never reachable.")),
        h("p", { class: "muted", style: "font-size:12px" }, t("For incoming BitTorrent connections, forward the BitTorrent port (TCP and UDP) on your router to the NAS; downloads also work without it."))),
        [["Cancel", null], ["Save", async () => { try { await act(() => API.put("/api/downloads/settings", f), "Saved"); close(); } catch { /* (shown) */ } }, "primary"]]);
    }

    draw();
  },
});
