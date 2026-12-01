// VMware Backup (backend: vmware.py): VMs on ESXi / vCenter, backed up agentless over the network to a shared folder.
WM.register("vmware", {
  name: "VMware Backup", icon: "▣", color: "#16a34a", w: 1040, h: 700,
  open(body) {
    let show = null;
    show = sectioned({
      overview: { label: "Overview", render: (p) => vmwOverview(p, (k) => show(k)) },
      files: { label: "Files", render: (p) => vmwFiles(p, (k) => show(k)) },
      settings: { label: "Settings", render: (p) => vmwSettings(p, () => show("overview")) },
    }, body);
  },
});

const VMW = {
  state: { ok: ["ok", "Backed up"], partial: ["warn", "Finished with problems"], failed: ["err", "Failed"],
    running: ["info", "Backing up…"], stopped: ["warn", "Stopped"] },
  when: (t) => (t ? new Date(t * 1000).toLocaleString() : "-"),
  ver: (v) => { const m = /^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)$/.exec(v); return m ? new Date(Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6])).toLocaleString() : v; },
  async download(uuid, version, name) {
    const r = await API.post("/api/vmware/download", { uuid, version, name });
    const a = h("a", { href: r.url, download: "" }); document.body.append(a); a.click(); a.remove();
  },
};

async function vmwOverview(p, go) {
  let d;
  try { d = await API.get("/api/vmware"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  const c = d.config, st = d.status;
  if (!c.has_password || !c.share || !c.vms.length) {
    return p.replaceChildren(h("h2", {}, t("VMware Backup")),
      h("div", { class: "card", style: "max-width:720px;display:grid;gap:10px" },
        h("p", { style: "margin:0" }, t("Back up virtual machines from VMware ESXi or vCenter to this NAS - without installing anything in the VMs or on the hosts. Each backup is a complete copy of the VM; pieces already on the NAS aren't stored again.")),
        h("p", { class: "muted", style: "margin:0" }, t("To start, connect to your vCenter or ESXi host, choose a shared folder and the VMs.")),
        h("button", { class: "btn primary", style: "justify-self:start", onclick: () => go("settings") }, t("Set up VMware Backup"))));
  }
  const running = st.running;
  const [cls, label] = VMW.state[running ? "running" : st.state] || ["", t("Not backed up yet")];
  const logBox = h("pre", { class: "mono update-log hidden" });
  const g = st.progress;
  const sum = st.summary;
  p.replaceChildren(h("h2", {}, t("VMware Backup")),
    h("div", { class: "card", style: "display:grid;gap:8px" },
      h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("span", { class: `pill ${cls}` }, t(label)),
        h("span", { class: "muted" }, `${t("Last run")}: ${VMW.when(st.finished || st.started)}`),
        h("span", { class: "muted", translate: "no" }, `· ${c.host}`),
        c.enabled ? h("span", { class: "muted" }, `· ${t("daily at")} ${String(c.hour).padStart(2, "0")}:00 · ${t("keep")} ${c.keep}`)
          : h("span", { class: "pill warn" }, t("Schedule off"))),
      running && g ? h("div", { style: "font-size:13px" }, h("span", { class: "muted" }, t("Now") + ": "), h("b", { translate: "no" }, g.vm || ""),
        g.of ? h("span", { class: "muted" }, ` (${g.index} ${t("of")} ${g.of})`) : null,
        g.file ? [" · ", h("span", { translate: "no" }, g.file)] : null,
        h("div", { class: "muted" }, `${fmtBytes(g.read || 0)} ${t("read")} · ${fmtBytes(g.stored || 0)} ${t("new on the NAS")}`)) : null,
      sum && !running ? h("div", { class: "muted", style: "font-size:13px" },
        `${sum.ok} ${t("of")} ${sum.vms} ${t("VM(s)")} · ${fmtBytes(sum.read)} ${t("read")} · ${fmtBytes(sum.stored)} ${t("new on the NAS")}`) : null,
      st.error ? h("div", { class: "err", style: "font-size:13px;white-space:pre-wrap" }, st.error) : null,
      st.restore_state ? h("div", { style: "font-size:13px" }, h("b", {}, t("Restore") + ": "),
        st.restoring && st.restore_progress ? `${st.restore_progress.vm} - ${fmtBytes(st.restore_progress.done || 0)} / ${fmtBytes(st.restore_progress.total || 0)}`
          : st.restore_state === "ok" ? t("finished") : st.restore_state === "failed" ? h("span", { class: "err" }, st.restore_error) : t(st.restore_state)) : null,
      h("div", { class: "muted", style: "font-size:12px" }, t("Saved to"), " ", h("span", { class: "mono", translate: "no" }, d.path)),
      h("div", { class: "toolbar", style: "margin:0" },
        running ? h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/vmware/stop"), "Stopped"); vmwOverview(p, go); } }, t("Stop"))
          : h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/vmware/run"), "Backup started"); setTimeout(() => vmwOverview(p, go), 1500); } }, t("Back up now")),
        h("button", { class: "btn", onclick: async () => {
          logBox.classList.toggle("hidden");
          if (!logBox.classList.contains("hidden")) logBox.textContent = (await API.get("/api/vmware/log")).log || t("(nothing yet)");
        } }, t("Log")),
        st.restore_state ? h("button", { class: "btn", onclick: async () => { logBox.classList.remove("hidden"); logBox.textContent = (await API.get("/api/vmware/log?which=restore")).log || t("(nothing yet)"); } }, t("Restore log")) : null,
        h("button", { class: "btn", onclick: () => vmwOverview(p, go) }, "⟳")),
      logBox),
    d.share_open_to_users ? h("div", { class: "note warn", style: "margin-top:10px" },
      t("Everyone who may open this shared folder can read the VMs' disks. Choose a shared folder only administrators can open (Settings).")) : null,
    await vmwInstantCard(() => vmwOverview(p, go)),
    h("h3", { class: "section-title" }, t("Backups")),
    d.backups.length ? h("table", { class: "fs-table" },
      h("tr", {}, ...["VM", "Versions", "Last backup", "Size", ""].map((x) => h("th", { style: x === "" ? "width:220px" : x === "VM" ? "" : "width:150px" }, x ? t(x) : ""))),
      d.backups.map((b) => h("tr", {},
        h("td", { translate: "no" }, b.vm),
        h("td", {}, String(b.versions.length)),
        h("td", {}, VMW.ver(b.versions[0].version)),
        h("td", {}, fmtBytes(b.versions[0].size)),
        h("td", {}, h("div", { style: "display:flex;gap:6px" },
          h("button", { class: "btn", onclick: () => vmwRestore(b, b.versions[0], () => vmwOverview(p, go)) }, t("Restore")),
          h("button", { class: "btn", onclick: () => vmwVersions(b, () => vmwOverview(p, go), go) }, t("Versions")))))))
      : h("p", { class: "muted" }, running ? t("The first backup is running.") : t("No backups yet - press Back up now.")));
  if (running || st.restoring) {
    const tick = async () => {
      if (!p.isConnected) return;
      if (logBox.classList.contains("hidden")) return vmwOverview(p, go);
      setTimeout(tick, 4000);
    };
    setTimeout(tick, 4000);
  }
}

function vmwVersions(b, done, go) {
  const list = h("div", { style: "display:grid;gap:8px;max-height:60vh;overflow:auto" },
    b.versions.map((v) => h("div", { class: "card", style: "display:grid;gap:6px" },
      h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap" },
        h("b", {}, VMW.ver(v.version)), h("span", { class: "muted" }, fmtBytes(v.size)),
        h("span", { class: `pill ${v.quiesced ? "ok" : ""}` }, v.quiesced ? t("application-consistent") : t("crash-consistent")),
        h("span", { class: "pill" }, v.incremental ? t("changes only") : t("full read"))),
      h("div", { style: "display:grid;gap:2px;font-size:12px" },
        v.files.map((f) => h("div", { style: "display:flex;gap:8px;align-items:center" },
          h("a", { href: "#", translate: "no", onclick: (e) => { e.preventDefault(); VMW.download(b.uuid, v.version, f.name); } }, f.name),
          h("span", { class: "muted" }, `${fmtBytes(f.size)}${f.kind === "extent" ? " · " + t("disk image") : ""}`)))),
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn", onclick: () => { close(); vmwRestore(b, v, done); } }, t("Restore")),
        h("button", { class: "btn", title: t("Start the VM straight from this backup in seconds - then move it to a datastore while it runs"),
          onclick: () => { close(); vmwInstant(b, v, done); } }, t("Instant recovery")),
        [...new Set(v.files.filter((f) => f.kind === "extent").map((f) => f.disk))].map((disk) =>
          h("button", { class: "btn", onclick: async (e) => {
            e.target.disabled = true;
            e.target.textContent = t("Opening…");
            try {
              await API.post("/api/vmware/browse", { uuid: b.uuid, version: v.version, disk });
              close(); go && go("files");
            } catch (ex) { toast(ex.message); e.target.disabled = false; e.target.textContent = `${t("Browse files")}: ${disk}`; }
          } }, `${t("Browse files")}: ${disk}`)),
        h("button", { class: "btn danger", onclick: async () => {
          if (!confirm(t("Delete this backup version? Its pieces that no other version uses are removed."))) return;
          await act(() => API.post("/api/vmware/forget", { uuid: b.uuid, version: v.version }), "Deleted"); close(); done();
        } }, t("Delete"))))));
  const close = modal(`${b.vm}: ${t("versions")}`, h("div", {},
    h("p", { class: "muted", style: "font-size:12px;margin-top:0" }, t("A disk's -flat.vmdk file is the raw disk image (with its .vmdk descriptor next to it).")), list));
}

async function vmwRestore(b, v, done) {
  let inv;
  try { inv = await API.get("/api/vmware/inventory"); } catch (e) { return toast(e.message); }
  const f = { name: `${b.vm}-restored`, datastore: inv.datastores.find((x) => x.ok)?.name || "", host: inv.hosts[0]?.id || "", power_on: false };
  const form = h("div", { class: "form" },
    h("p", { class: "muted", style: "margin:0;font-size:13px" }, `${t("Version")}: ${VMW.ver(v.version)} · ${fmtBytes(v.size)}`),
    h("label", {}, t("Name of the restored VM"), h("input", { value: f.name, translate: "no", oninput: (e) => (f.name = e.target.value) })),
    h("label", {}, t("Datastore"), h("select", { onchange: (e) => (f.datastore = e.target.value) },
      inv.datastores.filter((x) => x.ok).map((x) => h("option", { value: x.name, selected: x.name === f.datastore, translate: "no" }, `${x.name} (${fmtBytes(x.free)} ${t("free")})`)))),
    inv.hosts.length > 1 ? h("label", {}, t("Host"), h("select", { onchange: (e) => (f.host = e.target.value) },
      inv.hosts.map((x) => h("option", { value: x.id, translate: "no" }, x.name)))) : null,
    h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (e) => (f.power_on = e.target.checked) }), t("Start it after restoring")),
    h("div", { class: "muted", style: "font-size:12px" }, t("The VM is restored as a new VM next to the original (which isn't touched), with a new identity and new network card addresses. Disconnect its network first if the original is still running.")));
  const close = modal(`${t("Restore")} ${b.vm}`, form, [["Cancel", null], [t("Restore"), async () => {
    try {
      await API.post("/api/vmware/restore", { uuid: b.uuid, version: v.version, name: f.name, datastore: f.datastore, host: f.host || null, power_on: f.power_on });
      toast(t("Restore started")); close(); done();
    } catch (e) { toast(e.message); }
  }, "primary"]]);
}

async function vmwSettings(p, done) {
  let d;
  try { d = await API.get("/api/vmware"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  const c = d.config;
  const conn = { host: c.host, port: c.port || 443, user: c.user, password: null, fingerprint: "" };
  const f = { share: c.share, folder: c.folder, vms: new Set(c.vms), names: { ...c.names }, enabled: c.enabled, hour: c.hour, keep: c.keep, quiesce: c.quiesce, cbt: c.cbt };
  const connOut = h("div"), vmBox = h("div", {}, c.has_password ? h("p", { class: "muted" }, t("Loading…")) : h("p", { class: "muted" }, t("Connect first.")));
  const field = (label, input, help) => h("label", {}, t(label), input, help ? h("div", { class: "muted", style: "font-size:12px" }, help) : null);
  const loadVMs = async () => {
    try {
      const inv = await API.get("/api/vmware/inventory");
      vmBox.replaceChildren(h("div", { class: "muted", style: "font-size:12px;margin-bottom:6px" }, `${inv.about.name}`),
        h("table", { class: "fs-table" },
          h("tr", {}, h("th", { style: "width:56px" }, ""), ...["VM", "State", "Guest", "Size", ""].map((x) => h("th", {}, x ? t(x) : ""))),
          inv.vms.map((v) => h("tr", {},
            h("td", {}, h("input", { type: "checkbox", checked: f.vms.has(v.id), onchange: (e) => { if (e.target.checked) { f.vms.add(v.id); f.names[v.id] = v.name; } else f.vms.delete(v.id); } })),
            h("td", { translate: "no" }, v.name),
            h("td", {}, v.power === "poweredOn" ? t("running") : t("off")),
            h("td", { class: "muted", translate: "no" }, v.guest),
            h("td", {}, fmtBytes(v.used)),
            h("td", {}, v.snapshots.filter((s) => s !== "Cynthology backup").length ? h("span", { class: "pill", title: v.snapshots.join(", ") }, t("has snapshots"))
              : !v.tools && v.power === "poweredOn" ? h("span", { class: "pill", title: t("Without VMware Tools the backup is crash-consistent") }, t("no VMware Tools")) : null)))));
    } catch (e) { vmBox.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  };
  const connect = async (btn) => {
    btn.disabled = true;
    const hp = /^([^:\[\]]+):(\d{1,5})$/.exec(conn.host || "");          // (host:port - not an IPv6 address)
    if (hp) { conn.host = hp[1]; conn.port = +hp[2]; }
    try {
      const pr = await API.post("/api/vmware/probe", { host: conn.host, port: +conn.port });
      if (!pr.trusted && !confirm(`${t("This host's certificate isn't from an authority this NAS trusts (normal for ESXi). Check that this fingerprint matches the one on the host (ESXi: Host > Manage > Security > Certificate), then confirm:")}\n\n${pr.fingerprint}\n${pr.subject}`)) { btn.disabled = false; return; }
      const r = await API.put("/api/vmware/connection", { ...conn, port: +conn.port, fingerprint: pr.trusted ? "" : pr.fingerprint });
      connOut.replaceChildren(h("div", { class: "note" }, "✓ ", t("Connected"), ": ", h("span", { translate: "no" }, r.about.name)));
      loadVMs();
    } catch (e) { connOut.replaceChildren(h("div", { class: "note warn" }, e.message)); }
    btn.disabled = false;
  };
  p.replaceChildren(h("h2", {}, t("Settings")),
    h("div", { class: "card form", style: "max-width:820px" },
      h("b", {}, t("vCenter or ESXi host")),
      field("Address", h("input", { class: "mono", value: conn.port && conn.port !== 443 ? `${conn.host}:${conn.port}` : conn.host, placeholder: "vcenter.example.lan", translate: "no", oninput: (e) => (conn.host = e.target.value.trim()) })),
      field("User", h("input", { value: conn.user, placeholder: "backup@vsphere.local", translate: "no", autocomplete: "off", oninput: (e) => (conn.user = e.target.value) }),
        t("An account allowed to take snapshots, read datastore files and, for restores, create VMs. The administrator role works; a dedicated role is better.")),
      field("Password", h("input", { type: "password", autocomplete: "new-password", placeholder: c.has_password ? t("(saved - leave empty to keep it)") : "", oninput: (e) => (conn.password = e.target.value || null) })),
      c.fingerprint ? h("div", { class: "muted", style: "font-size:12px" }, t("Pinned certificate"), ": ", h("span", { class: "mono", translate: "no" }, c.fingerprint)) : null,
      h("div", { class: "toolbar", style: "margin:0" }, h("button", { class: "btn", onclick: (e) => connect(e.target) }, t("Connect")),
        c.has_password ? h("button", { class: "btn danger", onclick: async () => {
          if (!confirm(t("Disconnect from this host? The backups stay in the shared folder."))) return;
          await act(() => API.post("/api/vmware/forget-connection"), "Disconnected"); done();
        } }, t("Disconnect")) : null),
      connOut),
    h("div", { class: "card form", style: "max-width:820px;margin-top:12px" },
      h("b", {}, t("Virtual machines")), vmBox,
      h("div", { class: "muted", style: "font-size:12px" }, t("A VM's own snapshots are backed up as they are; a restore merges them into one disk."))),
    h("div", { class: "card form", style: "max-width:820px;margin-top:12px" },
      h("b", {}, t("Where and when")),
      field("Shared folder", h("select", { onchange: (e) => (f.share = e.target.value) },
        h("option", { value: "" }, "-"), d.shares.map((n) => h("option", { value: n, selected: n === f.share, translate: "no" }, n))),
        t("Choose a shared folder only administrators can open: the backups hold the VMs' disks.")),
      field("Folder inside it", h("input", { value: f.folder, translate: "no", oninput: (e) => (f.folder = e.target.value) })),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.quiesce, onchange: (e) => (f.quiesce = e.target.checked) }),
        t("Application-consistent snapshots (VMware Tools quiesce the guest first)")),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.cbt, onchange: (e) => (f.cbt = e.target.checked) }),
        t("Read only what changed (VMware changed block tracking - turned on for the VMs; once a month everything is read)")),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), t("Back up every day")),
      field("At", h("select", { onchange: (e) => (f.hour = +e.target.value) },
        [...Array(24).keys()].map((x) => h("option", { value: x, selected: x === f.hour }, `${String(x).padStart(2, "0")}:00`)))),
      field("Versions to keep per VM", h("input", { type: "number", min: 1, max: 365, value: f.keep, oninput: (e) => (f.keep = +e.target.value) })),
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn primary", onclick: async () => {
          await act(() => API.put("/api/vmware/settings", { ...f, vms: [...f.vms], names: Object.fromEntries([...f.vms].map((id) => [id, f.names[id] || id])) }), "Saved");
          done();
        } }, t("Save")))));
  if (c.has_password) loadVMs();
}

// single files out of a backed-up disk (opened from Versions > Browse files)
async function vmwFiles(p, go, part = null, path = "") {
  let r;
  try { r = await API.get("/api/vmware/browse"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  const s = r.session;
  if (!s) {
    return p.replaceChildren(h("h2", {}, t("Files")),
      h("div", { class: "card", style: "max-width:680px" },
        h("p", { style: "margin:0" }, t("Get single files out of a backup: Overview > Versions > Browse files opens one of the VM's disks here, read-only."))));
  }
  const parts = s.parts.filter((x) => x.open);
  part = part || parts[0]?.name || null;
  const head = h("div", { class: "card", style: "display:grid;gap:8px" },
    h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
      h("b", { translate: "no" }, `${s.vm} · ${s.disk}`), h("span", { class: "muted" }, VMW.ver(s.version)),
      h("button", { class: "btn", style: "margin-left:auto", onclick: async () => { await act(() => API.post("/api/vmware/browse/close"), "Closed"); vmwFiles(p, go); } }, t("Close disk"))),
    h("div", { style: "display:flex;gap:6px;flex-wrap:wrap" },
      s.parts.map((x) => h("button", { class: `btn ${x.name === part ? "on" : ""}`, disabled: !x.open, title: x.error || "",
        onclick: () => vmwFiles(p, go, x.name, "") }, `${t("Partition")} ${x.name}: ${x.fs || "?"}${x.label ? ` (${x.label})` : ""} · ${fmtBytes(x.size || 0)}${x.open ? "" : " - " + (x.error || "")}`))));
  if (!part) return p.replaceChildren(h("h2", {}, t("Files")), head, h("p", { class: "muted" }, t("None of this disk's partitions could be opened.")));
  const crumbs = path ? path.split("/") : [];
  const list = h("div");
  const sel = new Set();
  const dl = async (paths) => {
    const x = await API.post("/api/vmware/browse/download", { part, paths });
    const a = h("a", { href: x.url, download: "" }); document.body.append(a); a.click(); a.remove();
    if (paths.length > 1) toast(t("Downloading as a .zip file"));
  };
  p.replaceChildren(h("h2", {}, t("Files")), head,
    h("div", { class: "toolbar", style: "margin:10px 0;justify-content:space-between" },
      h("div", { style: "display:flex;gap:2px;flex-wrap:wrap;align-items:center" },
        h("button", { class: "fs-crumb", onclick: () => vmwFiles(p, go, part, "") }, "/"),
        crumbs.map((c, i) => [h("span", { class: "muted" }, "›"), h("button", { class: "fs-crumb", translate: "no", onclick: () => vmwFiles(p, go, part, crumbs.slice(0, i + 1).join("/")) }, c)])),
      h("button", { class: "btn primary", onclick: () => (sel.size ? dl([...sel]) : dl([path || "/"])) }, t("Download"))),
    h("div", { class: "muted", style: "font-size:12px;margin-bottom:6px" }, t("Tick files or folders to download them; with nothing ticked, the whole folder is downloaded (folders as .zip).")),
    list);
  try {
    const r2 = await API.get(`/api/vmware/browse/list?part=${encodeURIComponent(part)}&path=${encodeURIComponent(path)}`);
    list.append(h("table", { class: "fs-table" },
      h("tr", {}, h("th", { style: "width:44px" }, ""), h("th", {}, t("Name")), h("th", { style: "width:100px" }, t("Size")), h("th", { style: "width:160px" }, t("Date"))),
      r2.items.map((it) => {
        const rel = path ? `${path}/${it.name}` : it.name;
        return h("tr", {},
          h("td", {}, it.kind === "dir" || it.kind === "file" ? h("input", { type: "checkbox", onchange: (e) => (e.target.checked ? sel.add(rel) : sel.delete(rel)) }) : null),
          h("td", {}, h("div", { style: "display:flex;gap:8px;align-items:center;min-width:0" }, fsIcon(it, 18),
            it.dir ? h("button", { class: "fs-crumb", translate: "no", onclick: () => vmwFiles(p, go, part, rel) }, it.name)
              : h("span", { translate: "no", class: it.kind === "file" ? "" : "muted", title: it.kind === "link" ? t("a link inside the VM - not followed") : "" }, it.name))),
          h("td", { class: "muted" }, it.kind === "file" ? fmtBytes(it.size) : ""),
          h("td", { class: "muted" }, DATE_FMT.format(new Date(it.mtime * 1000))));
      })),
      r2.total > r2.items.length ? h("p", { class: "muted" }, `${r2.total - r2.items.length} ${t("more not shown - download the folder")}`) : null);
  } catch (e) { list.replaceChildren(h("div", { class: "note warn" }, e.message)); }
}

// Instant VM Recovery: a VM running straight from a backup (instant.py)
async function vmwInstant(b, v, done) {
  let inv;
  try { inv = await API.get("/api/vmware/inventory"); } catch (e) { return toast(e.message); }
  const f = { name: `${b.vm}-instant`, host: inv.hosts.find((x) => x.state === "connected")?.id || inv.hosts[0]?.id || "", network: false, power_on: true };
  const form = h("div", { class: "form" },
    h("p", { class: "muted", style: "margin:0;font-size:13px" }, `${t("Version")}: ${VMW.ver(v.version)} · ${fmtBytes(v.size)}`),
    h("p", { style: "margin:0;font-size:13px" }, t("The VM starts straight from the backup in seconds: the NAS shares this version with the host over NFS as a datastore. The backup itself isn't changed. Then move it to one of your datastores while it keeps running, or stop it.")),
    h("label", {}, t("Name of the VM"), h("input", { value: f.name, translate: "no", oninput: (e) => (f.name = e.target.value) })),
    h("label", {}, t("Host"), h("select", { onchange: (e) => (f.host = e.target.value) },
      inv.hosts.map((x) => h("option", { value: x.id, selected: x.id === f.host, translate: "no" }, x.name)))),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.power_on, onchange: (e) => (f.power_on = e.target.checked) }), t("Start it")),
    h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (e) => (f.network = e.target.checked) }), t("Connect its network (leave off while the original is running)")),
    h("div", { class: "muted", style: "font-size:12px" }, t("The host mounts the NAS over NFS: if the NAS's firewall is on, allow NFS for that host.")));
  const close = modal(`${t("Instant recovery")}: ${b.vm}`, form, [["Cancel", null], [t("Start"), async () => {
    try {
      await API.post("/api/vmware/instant", { uuid: b.uuid, version: v.version, ...f });
      toast(t("Instant recovery started")); close(); done();
    } catch (e) { toast(e.message); }
  }, "primary"]]);
}

async function vmwInstantCard(refresh) {
  let d;
  try { d = await API.get("/api/vmware/instant"); } catch { return null; }
  if (!d.sessions.length) return null;
  const label = { starting: "Starting…", preparing: "Putting it together…", exporting: "Sharing it with the host…", registering: "Registering…",
    running: "Running from the NAS", moving: "Moving to the datastore…", cleaning: "Cleaning up…", failed: "Failed" };
  const busy = d.sessions.some((x) => x.state !== "running" && x.state !== "failed");
  const logBox = h("pre", { class: "mono update-log hidden" }, d.log || "");
  if (busy) setTimeout(() => document.body.contains(logBox) && refresh(), 4000);
  return h("div", {},
    h("h3", { class: "section-title" }, t("Instant recovery")),
    h("div", { class: "card", style: "display:grid;gap:10px" },
      d.sessions.map((x) => h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("b", { translate: "no" }, x.name),
        h("span", { class: `pill ${x.state === "running" ? "ok" : x.state === "failed" ? "err" : "info"}` }, t(label[x.state] || x.state)),
        h("span", { class: "muted", translate: "no" }, `${x.vm} · ${VMW.ver(x.version)}`),
        x.error ? h("span", { class: "err", style: "font-size:12px" }, x.error) : null,
        h("div", { style: "margin-left:auto;display:flex;gap:6px" },
          x.state === "running" ? h("button", { class: "btn primary", onclick: () => vmwInstantMove(x, refresh) }, t("Move to datastore")) : null,
          x.state === "running" || x.state === "failed" ? h("button", { class: "btn danger", onclick: async () => {
            if (!confirm(t("Stop this VM and remove it? Anything it changed while running from the NAS is lost (the backup itself stays as it was)."))) return;
            await act(() => API.post(`/api/vmware/instant/${x.id}/stop`), "Stopping"); setTimeout(refresh, 1500);
          } }, t("Stop")) : null))),
      h("div", {}, h("button", { class: "btn", onclick: () => logBox.classList.toggle("hidden") }, t("Log"))), logBox));
}

async function vmwInstantMove(x, refresh) {
  let inv;
  try { inv = await API.get("/api/vmware/inventory"); } catch (e) { return toast(e.message); }
  const dss = inv.datastores.filter((d) => d.ok && !d.name.startsWith("cyn-instant-"));
  let target = dss[0]?.name || "";
  const close = modal(`${t("Move to datastore")}: ${x.name}`, h("div", { class: "form" },
    h("p", { style: "margin:0;font-size:13px" }, t("The VM keeps running while its disks move to the datastore (vMotion of its storage - needs vCenter). When it's done, the NAS's temporary datastore is removed.")),
    h("label", {}, t("Datastore"), h("select", { onchange: (e) => (target = e.target.value) },
      dss.map((d) => h("option", { value: d.name, translate: "no" }, `${d.name} (${fmtBytes(d.free)} ${t("free")})`))))),
    [["Cancel", null], [t("Move"), async () => {
      try { await API.post(`/api/vmware/instant/${x.id}/move`, { datastore: target }); toast(t("Moving")); close(); setTimeout(refresh, 1500); }
      catch (e) { toast(e.message); }
    }, "primary"]]);
}
