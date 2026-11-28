// Active Backup for PCs (backend: pcbackup.py - restic to the Backup Vault, append-only).
WM.register("activebackup", {
  name: "Active Backup", icon: "💻", color: "#10b981", w: 980, h: 660,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    const OS = { windows: "Windows", mac: "macOS", linux: "Linux" };
    const when = (s) => (s ? new Date(s * 1000).toLocaleString() : t("never"));

    async function draw() {
      const d = await API.get("/api/pcbackup");
      if (!d.vault.ready) return drawSetup(d);
      const STATE = { ok: ["ok", "Backed up"], overdue: ["bad", "Overdue"], waiting: ["warn", "Waiting for the first backup"] };
      pane.replaceChildren(h("h2", {}, "Active Backup"),
        h("p", { class: "muted" }, t("Your computers back themselves up to the NAS every day. A computer can only add backups - never delete or change old ones - so ransomware on it can't take its backups with it.")),
        h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: () => addDevice() }, t("Add a computer")),
          d.agent ? h("span", { class: "muted" }, `restic ${d.agent}`) : null),
        d.devices.length ? h("div", { style: "display:grid;gap:10px" }, d.devices.map((dev) => {
          const [cls, label] = STATE[dev.state] || ["", dev.state];
          return h("div", { class: "card", style: "display:flex;gap:14px;align-items:center;flex-wrap:wrap" },
            appTile("activebackup", 40),
            h("div", { style: "flex:1;min-width:240px" },
              h("div", {}, h("b", { translate: "no" }, dev.name), " ", h("span", { class: "muted" }, OS[dev.os]), " ", h("span", { class: "pill " + cls }, t(label))),
              h("div", { class: "muted", style: "font-size:12px" },
                `${t("Last backup")}: ${when(dev.last)} · ${dev.versions} ${t("versions")} · ${fmtBytes(dev.size)} · ${t("daily at")} ${dev.time}`),
              h("div", { class: "muted mono", style: "font-size:11px" }, dev.paths.join("  "))),
            h("div", { class: "toolbar", style: "margin:0" },
              h("button", { class: "btn", disabled: !dev.versions, onclick: () => browseDevice(dev) }, t("Versions & restore")),
              h("button", { class: "btn", onclick: () => downloadScript(dev) }, t("Setup script")),
              h("button", { class: "btn danger", onclick: async () => {
                if (!confirm(`${t("Remove")} ${dev.name}? ${t("It stops backing up to this NAS.")}`)) return;
                const del = confirm(t("Also DELETE all its backups? This cannot be undone.\n\nOK = delete them, Cancel = keep them (still browsable)"));
                await act(() => API.del(`/api/pcbackup/devices/${encodeURIComponent(dev.name)}?delete_backups=${del}`), "Removed"); draw();
              } }, t("Remove"))));
        })) : h("p", { class: "muted" }, t("No computers yet. Add one, then run its setup script on it.")),
        retentionCard(d.retention));
    }

    async function drawSetup(d) {
      const pools = await API.get("/api/storage/pools").catch(() => []);
      let pool = pools[0]?.id ?? null;
      pane.replaceChildren(h("h2", {}, "Active Backup"),
        h("div", { class: "card", style: "max-width:660px" },
          h("p", {}, t("Back up Windows, Mac and Linux computers to this NAS: every day, only what changed, with versions to go back to, and files restored into a shared folder.")),
          h("p", { class: "muted" }, t("The backups go into the Backup Vault - its own space on a volume, not a shared folder - in append-only mode: the computers can add backups but never delete them.")),
          pools.length ? h("div", { class: "form" },
            h("label", {}, t("Volume for the backups"), h("select", { onchange: (e) => (pool = +e.target.value) },
              pools.map((p) => h("option", { value: p.id }, `${p.label || p.mount} (${p.mount}) - ${fmtBytes(p.total - p.used)} ${t("free")}`)))),
            h("button", { class: "btn primary", onclick: async () => {
              await act(() => API.put("/api/vault", { enabled: true, port: d.vault.port || 6281, pool_id: pool, append_only: true }), "Backup Vault on");
              draw();
            } }, t("Turn on")))
            : h("div", { class: "note warn" }, t("Create a storage pool first (Storage Manager)."))));
    }

    function addDevice() {
      const f = { name: "", os: "windows", paths: "", time: "12:30" };
      const DEF = { windows: "C:\\Users", mac: "/Users", linux: "/home\n/etc" };
      const paths = h("textarea", { rows: 3, class: "mono", placeholder: DEF.windows, oninput: (e) => (f.paths = e.target.value) });
      const form = h("div", { class: "form" },
        h("label", {}, t("Computer name"), h("input", { maxlength: 25, placeholder: "anna-laptop", oninput: (e) => (f.name = e.target.value.trim().toLowerCase()) })),
        h("label", {}, t("System"), h("select", { onchange: (e) => { f.os = e.target.value; paths.placeholder = DEF[f.os]; } },
          Object.entries(OS).map(([k, l]) => h("option", { value: k }, l)))),
        h("label", {}, t("Folders to back up (one per line; empty = all users' folders)"), paths),
        h("label", {}, t("Every day at"), h("input", { type: "time", value: f.time, onchange: (e) => (f.time = e.target.value) })),
        h("p", { class: "muted", style: "font-size:12px" }, t("Missed (computer off or away)? It runs when the computer is next on. Temporary files and caches are left out.")));
      const close = modal(t("Add a computer"), form, [["Cancel", null], [t("Add and download the setup script"), async () => {
        if (!f.name) return toast(t("Give the computer a name"));
        try {
          await act(() => API.post("/api/pcbackup/devices", { name: f.name, os: f.os, time: f.time,
            paths: f.paths.split("\n").map((p) => p.trim()).filter(Boolean) }), "Added");
        } catch { return; }
        close();
        await downloadScript({ name: f.name, os: f.os });
        draw();
      }, "primary"]]);
    }

    async function downloadScript(dev) {
      const r = await fetch(`/api/pcbackup/devices/${encodeURIComponent(dev.name)}/script?host=${encodeURIComponent(location.hostname)}`,
        { headers: { Authorization: "Bearer " + API.token } });
      if (!r.ok) return toast(t("Error") + ": " + ((await r.json().catch(() => ({}))).detail || r.status));
      const fn = `cynthology-backup-${dev.name}.${dev.os === "windows" ? "ps1" : "sh"}`;
      const a = h("a", { href: URL.createObjectURL(await r.blob()), download: fn });
      document.body.append(a); a.click(); a.remove();
      modal(t("Setup script"), h("div", { class: "form" },
        h("p", {}, t("Copy"), " ", h("b", { class: "mono", translate: "no" }, fn), " ", t("to the computer and run it there:")),
        dev.os === "windows"
          ? h("p", {}, t("Right-click Start > Terminal (Admin), then:"), copyField(`powershell -ExecutionPolicy Bypass -File .\\${fn}`))
          : h("p", {}, t("In a terminal:"), copyField(`sudo sh ${fn}`)),
        h("div", { class: "note warn" }, t("The script contains this computer's backup password: delete it once it has run.")),
        dev.os === "mac" ? h("p", { class: "muted" }, t("On a Mac, give restic Full Disk Access afterwards (the script says how), or it can't read everything.")) : null));
    }

    async function browseDevice(dev) {
      const n = encodeURIComponent(dev.name);
      const vers = await API.get(`/api/pcbackup/devices/${n}/versions`);
      let ver = vers[0]?.id, cur = "";
      const chosen = new Set();
      const list = h("div", { class: "fs-picker", style: "max-height:320px;overflow:auto" });
      const crumbs = h("div", { class: "mono muted", style: "font-size:12px;margin:6px 0" });
      const show = async (path) => {
        cur = path; crumbs.textContent = path || t("(backed-up folders)");
        list.replaceChildren(h("div", { class: "muted" }, t("Loading…")));
        const items = await API.get(`/api/pcbackup/devices/${n}/versions/${ver}/ls?path=${encodeURIComponent(path)}`);
        const up = path && !items.some(() => false) ? h("button", { class: "fs-node", onclick: () => {
          const roots = vers.find((v) => v.id === ver)?.paths || [];
          show(roots.includes(path) ? "" : path.replace(/[\\/][^\\/]*$/, ""));
        } }, "⬑ ..") : null;
        list.replaceChildren(up, ...items.map((it) => h("div", { style: "display:flex;gap:6px;align-items:center" },
          h("input", { type: "checkbox", checked: chosen.has(it.path), onchange: (e) => e.target.checked ? chosen.add(it.path) : chosen.delete(it.path) }),
          h("button", { class: "fs-node", style: "flex:1", translate: "no", onclick: () => it.dir && show(it.path) },
            (it.dir ? "📁 " : "📄 ") + it.name, it.dir ? "" : h("span", { class: "muted", style: "margin-left:8px;font-size:11px" }, fmtBytes(it.size))))));
      };
      const verSel = h("select", { onchange: (e) => { ver = e.target.value; chosen.clear(); show(""); } },
        vers.map((v) => h("option", { value: v.id }, new Date(v.time * 1000).toLocaleString())));
      await show("");
      const close = modal(`${dev.name}: ${t("versions")}`, h("div", {}, h("label", {}, t("Version"), " ", verSel), crumbs, list,
        h("p", { class: "muted", style: "font-size:12px" }, t("Tick files or folders, then restore them into a shared folder (a new folder named after the computer and the date)."))), [
        ["Close", null],
        [t("Restore…"), async () => {
          if (!chosen.size) return toast(t("Tick what to restore"));
          const dest = await pickShareFolder();
          if (!dest) return;
          try {
            const r = await act(() => API.post(`/api/pcbackup/devices/${n}/restore`, { version: ver, paths: [...chosen], dest }), "Restored");
            toast(`${t("Restored to")} ${r.folder}`); close();
          } catch { /* (shown) */ }
        }, "primary"]]);
    }

    async function pickShareFolder() {
      const shares = (await API.get("/api/files/shares")).filter((s) => s.access === "rw");
      let pick = shares[0]?.name;
      return new Promise((resolve) => {
        const close = modal(t("Restore into"), h("div", { class: "form" }, h("label", {}, t("Shared folder"),
          h("select", { onchange: (e) => (pick = e.target.value) }, shares.map((s) => h("option", { value: s.name }, s.name))))),
          [["Cancel", () => { close(); resolve(null); }], ["OK", () => { close(); resolve(pick); }, "primary"]]);
      });
    }

    function retentionCard(r) {
      const f = { ...r };
      const num = (k, label) => h("label", {}, t(label), h("input", { type: "number", min: 0, value: f[k], oninput: (e) => (f[k] = +e.target.value) }));
      return h("div", { class: "card", style: "margin-top:14px;max-width:720px" },
        h("b", {}, t("Versions to keep")),
        h("div", { class: "muted", style: "font-size:12px" }, t("Every night the NAS removes older versions by these rules (the computers themselves can't delete anything).")),
        h("div", { style: "display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:6px" },
          num("daily", "Daily"), num("weekly", "Weekly"), num("monthly", "Monthly"), num("yearly", "Yearly")),
        h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: () => act(() => API.put("/api/pcbackup/retention", f), "Saved") }, t("Save"))));
    }

    draw();
  },
});
