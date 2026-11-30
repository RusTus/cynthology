// Proxmox Backup Server (backend: pbs.py): Proxmox VE hosts back up to the NAS.
WM.register("pbs", {
  name: "Proxmox Backup Server", icon: "▤", color: "#e57000", w: 980, h: 680,
  open(body) {
    let show = null;
    show = sectioned({
      overview: { label: "Overview", render: (p) => pbsOverview(p, (k) => show(k)) },
      connect: { label: "Connect Proxmox VE", render: (p) => pbsConnect(p) },
      settings: { label: "Settings", render: (p) => pbsSettings(p, () => show("overview")) },
    }, body);
  },
});

async function pbsOverview(p, go) {
  let d;
  try { d = await API.get("/api/pbs"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  const c = d.config;
  const logBox = h("pre", { class: "mono update-log hidden" });
  const showLog = async () => { logBox.classList.remove("hidden"); logBox.textContent = (await API.get("/api/pbs/log")).log || t("(nothing yet)"); };
  if (!c.installed) {
    p.replaceChildren(h("h2", {}, t("Proxmox Backup Server")),
      h("div", { class: "card", style: "max-width:740px;display:grid;gap:10px" },
        h("p", { style: "margin:0" }, t("Let your Proxmox VE hosts back up their VMs and containers to this NAS: incremental and deduplicated, with file-level and live restore from Proxmox. Proxmox Backup Server is Proxmox's own open-source software; it runs in a container on the NAS and keeps its backups in a shared folder.")),
        !d.docker ? h("div", { class: "note warn" }, t("Container Manager (Docker) is needed - it isn't installed.")) : null,
        d.setting_up ? h("div", {}, h("span", { class: "pill info" }, t("Setting up…")), " ", h("span", { class: "muted" }, t("Building the container from Proxmox's repository takes a few minutes.")))
          : h("div", { class: "toolbar", style: "margin:0" },
            h("button", { class: "btn primary", onclick: () => go("settings") }, t("Choose where to keep the backups")),
            c.share ? h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/pbs/setup"), "Setting up"); setTimeout(() => pbsOverview(p, go), 1500); } }, t("Set up")) : null),
        h("button", { class: "btn", style: "justify-self:start", onclick: showLog }, t("Log")), logBox));
    if (d.setting_up) setTimeout(() => p.isConnected && (logBox.classList.contains("hidden") ? pbsOverview(p, go) : showLog().then(() => setTimeout(() => pbsOverview(p, go), 4000))), 5000);
    return;
  }
  const u = d.usage;
  p.replaceChildren(h("h2", {}, t("Proxmox Backup Server")),
    h("div", { class: "card", style: "display:grid;gap:8px" },
      h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("span", { class: `pill ${d.running ? "ok" : "err"}` }, d.running ? t("Running") : t("Stopped")),
        h("span", { class: "muted", translate: "no" }, `${t("Datastore")}: ${c.store} · ${c.share}/${c.folder}`),
        u ? h("span", { class: "muted" }, `· ${fmtBytes(u.used)} ${t("used")}, ${fmtBytes(u.avail)} ${t("free")}`) : null),
      d.error ? h("div", { class: "err", style: "font-size:13px" }, d.error) : null,
      h("div", { class: "toolbar", style: "margin:0" },
        h("a", { class: "btn primary", href: `https://${location.hostname}:${c.port}/`, target: "_blank", rel: "noopener noreferrer" }, t("Open Proxmox Backup Server")),
        h("button", { class: "btn", onclick: () => go("connect") }, t("Connect Proxmox VE")),
        h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/pbs/restart"), "Restarted"); setTimeout(() => pbsOverview(p, go), 3000); } }, t("Restart")),
        h("button", { class: "btn", onclick: showLog }, t("Log")),
        h("button", { class: "btn", onclick: () => pbsOverview(p, go) }, "⟳")),
      logBox),
    h("h3", { class: "section-title" }, t("Backed up")),
    d.groups.length ? h("table", { class: "fs-table" },
      h("tr", {}, ...["Type", "ID", "Backups", "Last backup", "Owner"].map((x) => h("th", {}, t(x)))),
      d.groups.map((g) => h("tr", {},
        h("td", {}, { vm: "VM", ct: t("Container"), host: t("Host") }[g["backup-type"]] || g["backup-type"]),
        h("td", { translate: "no" }, `${g["backup-id"]}${g.comment ? ` - ${g.comment}` : ""}`),
        h("td", {}, String(g["backup-count"])),
        h("td", {}, g["last-backup"] ? new Date(g["last-backup"] * 1000).toLocaleString() : "-"),
        h("td", { class: "muted", translate: "no" }, g.owner || ""))))
      : h("p", { class: "muted" }, t("Nothing backed up yet. Connect Proxmox VE, then back up from Proxmox (Datacenter > Backup, or a VM's Backup tab).")));
}

function pbsConnect(p) {
  const out = h("div");
  const row = (k, v) => h("tr", {}, h("td", { class: "muted", style: "width:200px" }, t(k)), h("td", { class: "mono", translate: "no", style: "white-space:normal;word-break:break-all" }, v));
  p.replaceChildren(h("h2", {}, t("Connect Proxmox VE")),
    h("div", { class: "card", style: "max-width:760px;display:grid;gap:10px" },
      h("p", { style: "margin:0" }, t("In Proxmox VE: Datacenter > Storage > Add > Proxmox Backup Server, and enter what's below. Each host or cluster gets its own token; it may back up and restore what it backed up itself.")),
      h("button", { class: "btn primary", style: "justify-self:start", onclick: async (e) => {
        e.target.disabled = true;
        try {
          const r = await API.post("/api/pbs/token");
          out.replaceChildren(h("table", { class: "fs-table" },
            row("Server", location.hostname), row("Port", String(r.port)), row("Username", r.username), row("Password", r.secret),
            row("Datastore", r.datastore), row("Fingerprint", r.fingerprint)),
            h("div", { class: "note warn", style: "margin-top:8px" }, t("Copy the password now - it isn't shown again (make a new token if you lose it).")));
        } catch (ex) { out.replaceChildren(h("div", { class: "note warn" }, ex.message)); }
        e.target.disabled = false;
      } }, t("Make a token for a Proxmox VE host")), out,
      h("div", { class: "muted", style: "font-size:12px" }, t("Tip: in the storage's Encryption tab Proxmox VE can encrypt the backups before they leave the host - keep that key safe, without it nothing can be restored."))));
}

async function pbsSettings(p, done) {
  let d;
  try { d = await API.get("/api/pbs"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  const c = d.config;
  const f = { ...c };
  const field = (label, input, help) => h("label", {}, t(label), input, help ? h("div", { class: "muted", style: "font-size:12px" }, help) : null);
  const num = (k) => h("input", { type: "number", min: 0, max: 1000, value: f[k], style: "width:90px", oninput: (e) => (f[k] = +e.target.value) });
  let pw = "";
  p.replaceChildren(h("h2", {}, t("Settings")),
    h("div", { class: "card form", style: "max-width:760px" },
      h("b", {}, t("Datastore")),
      field("Shared folder", h("select", { disabled: c.installed, onchange: (e) => (f.share = e.target.value) },
        h("option", { value: "" }, "-"), d.shares.map((n) => h("option", { value: n, selected: n === f.share, translate: "no" }, n))),
        t("Choose a shared folder only administrators can open. Turn on snapshots for it, or Backup to another NAS, to keep a second copy.")),
      field("Folder inside it", h("input", { value: f.folder, disabled: c.installed, translate: "no", oninput: (e) => (f.folder = e.target.value) })),
      field("Datastore name (as Proxmox VE sees it)", h("input", { value: f.store, disabled: c.installed, translate: "no", oninput: (e) => (f.store = e.target.value.trim()) })),
      h("b", {}, t("Keep")),
      h("div", { style: "display:flex;gap:12px;flex-wrap:wrap" },
        ...[["keep_last", "last"], ["keep_daily", "daily"], ["keep_weekly", "weekly"], ["keep_monthly", "monthly"], ["keep_yearly", "yearly"]]
          .map(([k, l]) => h("label", {}, t(l), num(k)))),
      h("div", { class: "muted", style: "font-size:12px" }, t("Older backups are pruned every day and their space freed by garbage collection.")),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.verify, onchange: (e) => (f.verify = e.target.checked) }), t("Verify the backups every week")),
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/pbs/settings", f), "Saved"); done(); } }, t("Save")))),
    c.installed ? h("div", { class: "card form", style: "max-width:760px;margin-top:12px" },
      h("b", {}, t("Login for Proxmox Backup Server's web interface")),
      h("div", { class: "muted", style: "font-size:13px" }, t("User admin@pbs (realm: Proxmox Backup authentication server), full rights.")),
      field("New password", h("input", { type: "password", autocomplete: "new-password", oninput: (e) => (pw = e.target.value) })),
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn", onclick: () => act(() => API.post("/api/pbs/admin-password", { password: pw }), "Password set") }, t("Set password")))) : null);
}
