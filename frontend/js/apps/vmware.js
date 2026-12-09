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
  if (!c.has_password || !c.share || !c.jobs.length) {
    return p.replaceChildren(h("h2", {}, t("VMware Backup")),
      h("div", { class: "card", style: "max-width:720px;display:grid;gap:10px" },
        h("p", { style: "margin:0" }, t("Back up virtual machines from VMware ESXi or vCenter to this NAS - without installing anything in the VMs or on the hosts. Each backup is a complete copy of the VM; pieces already on the NAS aren't stored again.")),
        h("p", { class: "muted", style: "margin:0" }, t("To start, connect to your vCenter or ESXi host, choose a shared folder and the VMs.")),
        h("button", { class: "btn primary", style: "justify-self:start", onclick: () => go("settings") }, t("Set up VMware Backup"))));
  }
  const running = st.running;
  const [cls, label] = VMW.state[running ? "running" : st.state] || ["", t("Not backed up yet")];
  const logBox = h("pre", { class: "mono update-log hidden" });
  const showLog = async (which) => {                 // (stays open across the page's own refreshes)
    VMW.openLog = which;
    if (!which) return logBox.classList.add("hidden");
    logBox.classList.remove("hidden");
    logBox.textContent = (await API.get(`/api/vmware/log${which === "restore" ? "?which=restore" : ""}`).catch(() => ({}))).log || t("(nothing yet)");
  };
  const g = st.progress;
  const sum = st.summary;
  p.replaceChildren(h("h2", {}, t("VMware Backup")),
    h("div", { class: "card", style: "display:grid;gap:8px" },
      h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("span", { class: `pill ${cls}` }, t(label)),
        h("span", { class: "muted" }, `${t("Last run")}: ${VMW.when(st.finished || st.started)}`),
        h("span", { class: "muted", translate: "no" }, `· ${c.host}`),
        st.job_name ? h("span", { class: "muted", translate: "no" }, `· ${st.job_name}`) : null),
      running && g ? h("div", { style: "font-size:13px;display:grid;gap:2px" },
        Object.keys(g.running || {}).length ? Object.entries(g.running).map(([vm, x]) => h("div", {}, h("span", { class: "muted" }, t("Now") + ": "),
          h("b", { translate: "no" }, vm), x.file ? [" · ", h("span", { translate: "no" }, x.file)] : null,
          x.file_done ? h("span", { class: "muted" }, ` · ${fmtBytes(x.file_done)}`) : null))
          : h("div", {}, h("span", { class: "muted" }, t("Now") + ": "), h("b", { translate: "no" }, g.vm || ""), g.file ? [" · ", h("span", { translate: "no" }, g.file)] : null),
        g.of ? h("div", { class: "muted" }, `${t("VM")} ${g.index} ${t("of")} ${g.of}`) : null,
        h("div", { class: "muted" }, `${fmtBytes(g.read || 0)} ${t("read")} · ${fmtBytes(g.stored || 0)} ${t("new on the NAS")}`)) : null,
      sum && !running ? h("div", { class: "muted", style: "font-size:13px" },
        `${sum.ok} ${t("of")} ${sum.vms} ${t("VM(s)")} · ${fmtBytes(sum.read)} ${t("read")} · ${fmtBytes(sum.stored)} ${t("new on the NAS")}`) : null,
      st.error ? h("div", { class: "err", style: "font-size:13px;white-space:pre-wrap" }, st.error) : null,
      st.restore_state && !st.restoring ? h("div", { style: "font-size:13px" }, h("b", {}, t("Last restore") + ": "),
        st.restore_state === "ok" ? [t("finished"), st.restore_finished ? h("span", { class: "muted" }, ` · ${VMW.when(st.restore_finished)}`) : null]
          : st.restore_state === "failed" ? h("span", { class: "err" }, st.restore_error) : t(st.restore_state)) : null,
      h("div", { class: "muted", style: "font-size:12px" }, t("Saved to"), " ", h("span", { class: "mono", translate: "no" }, d.path)),
      h("div", { class: "toolbar", style: "margin:0" },
        running ? h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/vmware/stop"), "Stopped"); vmwOverview(p, go); } }, t("Stop"))
          : c.jobs.length === 1 ? h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/vmware/run", { job: c.jobs[0].id }), "Backup started"); setTimeout(() => vmwOverview(p, go), 1500); } }, t("Back up now")) : null,
        h("button", { class: "btn", onclick: async () => {
          showLog(VMW.openLog === "backup" ? null : "backup");
        } }, t("Log")),
        st.restore_state ? h("button", { class: "btn", onclick: () => showLog(VMW.openLog === "restore" ? null : "restore") }, t("Restore log")) : null,
        h("button", { class: "btn", onclick: () => vmwOverview(p, go) }, "⟳")),
      logBox),
    st.restoring ? vmwRestorePanel(st, showLog) : null,
    d.repo_error ? h("div", { class: "note warn", style: "margin-top:10px" }, d.repo_error) : null,
    (st.encrypting || {}).state === "running" ? h("div", { class: "note", style: "margin-top:10px" },
      `🔒 ${t("Encrypting the existing backups…")} ${st.encrypting.done || 0} / ${st.encrypting.total || 0}`) : null,
    d.share_open_to_users ? h("div", { class: "note warn", style: "margin-top:10px" },
      t("Everyone who may open this shared folder can read the VMs' disks. Choose a shared folder only administrators can open (Settings).")) : null,
    c.jobs.length > 1 ? [h("h3", { class: "section-title" }, t("Backup jobs")), h("table", { class: "fs-table" },
      h("tr", {}, ...["Job", "VMs", "Last run", "Result", ""].map((x) => h("th", { style: x === "" ? "width:150px" : "" }, x ? t(x) : ""))),
      c.jobs.map((j) => {
        const js = (st.jobs || {})[j.id] || {};
        const [jc, jl] = VMW.state[js.state] || ["", "-"];
        return h("tr", {},
          h("td", { translate: "no" }, j.name), h("td", {}, String(j.vms.length)),
          h("td", {}, VMW.when(js.finished || js.started)),
          h("td", {}, js.state ? h("span", { class: `pill ${jc}`, title: js.error || "" }, t(jl)) : "-"),
          h("td", {}, h("button", { class: "btn", disabled: running, onclick: async () => { await act(() => API.post("/api/vmware/run", { job: j.id }), "Backup started"); setTimeout(() => vmwOverview(p, go), 1500); } }, t("Back up now"))));
      }))] : null,
    await vmwInstantCard(() => vmwOverview(p, go)),
    vmwChecksCard(st, () => vmwOverview(p, go), d.config),
    await vmwOffsiteCard(() => vmwOverview(p, go)),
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
  if (VMW.openLog) showLog(VMW.openLog);
  if (running || st.restoring) {
    const tick = async () => {
      if (!p.isConnected) return;
      return vmwOverview(p, go);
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
  const disks = [...new Set(v.files.filter((x) => x.kind === "extent").map((x) => x.disk))];
  const f = { mode: "new", name: `${b.vm}-restored`, datastore: inv.datastores.find((x) => x.ok)?.name || "", host: inv.hosts[0]?.id || "", power_on: false,
    disk: disks[0] || "", target: inv.vms.find((x) => x.name !== b.vm)?.id || "" };
  const original = inv.vms.find((x) => x.id === b.id);
  const body = h("div", { class: "form" });
  const draw = () => body.replaceChildren(
    h("p", { class: "muted", style: "margin:0;font-size:13px" }, `${t("Version")}: ${VMW.ver(v.version)} · ${fmtBytes(v.size)}`),
    h("div", { style: "display:grid;gap:4px" }, [["new", "As a new VM"], ["replace", "Over the original VM"], ["disk", "One disk, attached to another VM"]].map(([k, l]) =>
      h("label", { class: "check" }, h("input", { type: "radio", name: "vmw-rmode", checked: f.mode === k, disabled: k === "replace" && !original,
        onchange: () => { f.mode = k; draw(); } }), t(l), k === "replace" && !original ? h("span", { class: "muted" }, ` (${t("the original isn't there any more")})`) : null))),
    f.mode === "new" ? h("label", {}, t("Name of the restored VM"), h("input", { value: f.name, translate: "no", oninput: (e) => (f.name = e.target.value) })) : null,
    f.mode === "disk" ? [
      h("label", {}, t("Disk"), h("select", { onchange: (e) => (f.disk = e.target.value) }, disks.map((x) => h("option", { value: x, selected: x === f.disk, translate: "no" }, x)))),
      h("label", {}, t("Attach it to"), h("select", { onchange: (e) => (f.target = e.target.value) },
        inv.vms.map((x) => h("option", { value: x.id, selected: x.id === f.target, translate: "no" }, x.name))))] : null,
    h("label", {}, t("Datastore"), h("select", { onchange: (e) => (f.datastore = e.target.value) },
      inv.datastores.filter((x) => x.ok && !x.name.startsWith("cyn-instant-")).map((x) => h("option", { value: x.name, selected: x.name === f.datastore, translate: "no" }, `${x.name} (${fmtBytes(x.free)} ${t("free")})`)))),
    f.mode !== "disk" && inv.hosts.length > 1 ? h("label", {}, t("Host"), h("select", { onchange: (e) => (f.host = e.target.value) },
      inv.hosts.map((x) => h("option", { value: x.id, selected: x.id === f.host, translate: "no" }, x.name)))) : null,
    f.mode !== "disk" ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.power_on, onchange: (e) => (f.power_on = e.target.checked) }), t("Start it after restoring")) : null,
    h("div", { class: f.mode === "replace" ? "note warn" : "muted", style: "font-size:12px" },
      f.mode === "new" ? t("The VM is restored as a new VM next to the original (which isn't touched), with a new identity and new network card addresses. Disconnect its network first if the original is still running.")
        : f.mode === "replace" ? t("The original VM is powered off and renamed (…-before-restore-<date>) - it's kept until you delete it. The backup is restored under its name, with its identity and network card addresses.")
          : t("The disk is restored to the datastore and added to the VM as an extra disk; nothing on the VM is replaced.")));
  draw();
  const close = modal(`${t("Restore")} ${b.vm}`, body, [["Cancel", null], [t("Restore"), async () => {
    if (f.mode === "replace" && !confirm(`${t("Power off and rename")} ${original.name}, ${t("and restore this backup in its place?")}`)) return;
    try {
      await API.post("/api/vmware/restore", { uuid: b.uuid, version: v.version, name: f.name, datastore: f.datastore, host: f.host || null,
        power_on: f.power_on, mode: f.mode, disk: f.mode === "disk" ? f.disk : null, target: f.mode === "disk" ? f.target : null });
      toast(t("Restore started")); close(); done();
    } catch (e) { toast(e.message); }
  }, "primary"]]);
}

async function vmwSettings(p, done) {
  let d;
  try { d = await API.get("/api/vmware"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  const c = d.config;
  const conn = { host: c.host, port: c.port || 443, user: c.user, password: null, fingerprint: "" };
  const f = { share: c.share, folder: c.folder, parallel: c.parallel || 2 };
  const connOut = h("div"), jobBox = h("div");
  const field = (label, input, help) => h("label", {}, t(label), input, help ? h("div", { class: "muted", style: "font-size:12px" }, help) : null);
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const showJobs = () => jobBox.replaceChildren(
    c.jobs.length ? h("table", { class: "fs-table" },
      h("tr", {}, ...["Job", "VMs", "When", "Keep", ""].map((x) => h("th", { style: x === "" ? "width:170px" : "" }, x ? t(x) : ""))),
      c.jobs.map((j) => h("tr", {},
        h("td", {}, h("b", { translate: "no" }, j.name), j.enabled ? null : [" ", h("span", { class: "pill warn" }, t("off"))]),
        h("td", { translate: "no", title: j.vms.map((v) => j.names[v] || v).join(", ") }, `${j.vms.length} · ${j.vms.slice(0, 3).map((v) => j.names[v] || v).join(", ")}${j.vms.length > 3 ? "…" : ""}`),
        h("td", {}, `${j.days.length === 7 ? t("every day") : j.days.map((x) => t(DAYS[x])).join(" ")} ${String(j.hour).padStart(2, "0")}:${String(j.minute || 0).padStart(2, "0")}`),
        h("td", { class: "muted" }, vmwKeepText(j)),
        h("td", {}, h("div", { style: "display:flex;gap:6px" },
          h("button", { class: "btn", onclick: () => vmwJob(j, c, done) }, t("Edit")),
          h("button", { class: "btn danger", onclick: async () => {
            if (!confirm(t("Delete this job? Its VMs' backups stay; they're kept as they are until the VMs are in a job again."))) return;
            await act(() => API.del(`/api/vmware/jobs/${j.id}`), "Deleted"); done();
          } }, t("Delete")))))))
      : h("p", { class: "muted" }, c.has_password ? t("No backup jobs yet.") : t("Connect first.")),
    c.has_password ? h("button", { class: "btn primary", style: "margin-top:8px", onclick: () => vmwJob(null, c, done) }, t("New backup job")) : null);
  showJobs();
  const connect = async (btn) => {
    btn.disabled = true;
    const hp = /^([^:\[\]]+):(\d{1,5})$/.exec(conn.host || "");          // (host:port - not an IPv6 address)
    if (hp) { conn.host = hp[1]; conn.port = +hp[2]; }
    try {
      const pr = await API.post("/api/vmware/probe", { host: conn.host, port: +conn.port });
      if (!pr.trusted && !confirm(`${t("This host's certificate isn't from an authority this NAS trusts (normal for ESXi). Check that this fingerprint matches the one on the host (ESXi: Host > Manage > Security > Certificate), then confirm:")}\n\n${pr.fingerprint}\n${pr.subject}`)) { btn.disabled = false; return; }
      const r = await API.put("/api/vmware/connection", { ...conn, port: +conn.port, fingerprint: pr.trusted ? "" : pr.fingerprint });
      connOut.replaceChildren(h("div", { class: "note" }, "✓ ", t("Connected"), ": ", h("span", { translate: "no" }, r.about.name)));
      done();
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
      h("b", {}, t("Where")),
      field("Shared folder", h("select", { onchange: (e) => (f.share = e.target.value) },
        h("option", { value: "" }, "-"), d.shares.map((n) => h("option", { value: n, selected: n === f.share, translate: "no" }, n))),
        t("Choose a shared folder only administrators can open: the backups hold the VMs' disks.")),
      field("Folder inside it", h("input", { value: f.folder, translate: "no", oninput: (e) => (f.folder = e.target.value) })),
      field("VMs backed up at the same time", h("select", { onchange: (e) => (f.parallel = +e.target.value) },
        [1, 2, 3, 4, 6, 8].map((n) => h("option", { value: n, selected: n === f.parallel }, String(n)))),
        t("More at once is faster with many VMs, as long as the network and the hosts keep up.")),
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/vmware/settings", f), "Saved"); done(); } }, t("Save")))),
    h("div", { class: "card form", style: "max-width:820px;margin-top:12px" },
      h("b", {}, t("Backup jobs")), jobBox,
      h("div", { class: "muted", style: "font-size:12px" }, t("A VM's own snapshots are backed up as they are; a restore merges them into one disk."))),
    await vmwEncryptionCard(done));
}

// encryption of the backups (vmcrypt.py)
async function vmwEncryptionCard(done) {
  let e;
  try { e = await API.get("/api/vmware/encryption"); } catch { return null; }
  const field = (label, input) => h("label", {}, t(label), input);
  const card = h("div", { class: "card form", style: "max-width:820px;margin-top:12px" }, h("b", {}, "🔒 " + t("Encryption")));
  const pr = e.progress || {};
  if (pr.state === "running") setTimeout(() => document.body.contains(card) && done(), 4000);
  const pw = () => h("input", { type: "password", autocomplete: "new-password", minlength: 10 });
  if (e.encrypted && !e.unlocked) {
    const p1 = pw();
    card.append(h("div", { class: "note warn", style: "margin:0" }, t("These backups are encrypted, and this NAS doesn't have their key (a new NAS, or a reinstall). Enter their password to use them.")),
      field("Password", p1),
      h("div", { class: "toolbar", style: "margin:0" }, h("button", { class: "btn primary", onclick: async () => {
        await act(() => API.post("/api/vmware/encryption/unlock", { password: p1.value }), "Unlocked"); done();
      } }, t("Unlock"))));
    return card;
  }
  if (e.encrypted) {
    const p1 = pw(), p2 = pw();
    card.append(h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap" },
        h("span", { class: "pill ok" }, t("Encrypted")), h("span", { class: "muted" }, "AES-256-GCM"),
        pr.state === "running" ? [h("span", { class: "pill info" }, `${t("Encrypting the existing backups…")} ${pr.done || 0} / ${pr.total || 0}`),
          h("progress", { max: pr.total || 1, value: pr.done || 0, style: "width:160px" })]
          : pr.state === "failed" ? h("span", { class: "err" }, pr.error || t("Failed")) : null,
        !e.converted && pr.state !== "running" ? h("button", { class: "btn", onclick: async () => {
          await act(() => API.post("/api/vmware/encryption/continue"), "Encrypting"); done();
        } }, t("Finish encrypting the existing backups")) : null),
      h("div", { class: "muted", style: "font-size:12px" }, t("Pieces and manifests are unreadable without the key. This NAS keeps the key, so backups run on their own; the password opens them anywhere else (a new NAS, an offsite copy).")),
      h("details", {}, h("summary", {}, t("Change the password")),
        field("New password (10+ characters)", p1), field("Again", p2),
        h("button", { class: "btn", onclick: async () => {
          if (p1.value !== p2.value) return toast(t("The two passwords differ"));
          await act(() => API.post("/api/vmware/encryption/password", { password: p1.value }), "Password changed"); done();
        } }, t("Change the password"))));
    return card;
  }
  const p1 = pw(), p2 = pw();
  const saved = h("input", { type: "checkbox" });
  card.append(h("div", { class: "muted", style: "font-size:13px" }, t("Encrypt the VM backups with a password (AES-256-GCM): then nobody who can open the shared folder - or an offsite copy - can read the VMs' disks. Backups already there are encrypted in the background. Restores, browsing and Instant Recovery work as before.")),
    h("div", { class: "note warn", style: "margin:0" }, h("b", {}, t("Without the password the backups can't be opened on another NAS")), " - ",
      t("e.g. after this one dies. Write it down or keep it in a password manager, not only on this NAS.")),
    field("Password (10+ characters)", p1), field("Again", p2),
    h("label", { class: "check" }, saved, t("I have saved the password somewhere safe")),
    h("div", { class: "toolbar", style: "margin:0" }, h("button", { class: "btn primary", onclick: async () => {
      if (p1.value !== p2.value) return toast(t("The two passwords differ"));
      if (!saved.checked) return toast(t("Please confirm you saved the password"));
      const r = await act(() => API.post("/api/vmware/encryption", { password: p1.value }), "Encryption turned on");
      if (r?.converting) toast(t("The existing backups are being encrypted - backups wait until it's done"));
      done();
    } }, t("Encrypt the backups"))));
  return card;
}

function vmwKeepText(j) {
  return [j.keep_last ? `${j.keep_last} ${t("last")}` : "", j.keep_daily ? `${j.keep_daily} ${t("daily")}` : "",
    j.keep_weekly ? `${j.keep_weekly} ${t("weekly")}` : "", j.keep_monthly ? `${j.keep_monthly} ${t("monthly")}` : ""].filter(Boolean).join(" · ");
}

// a backup job: its VMs, when, what's kept
async function vmwJob(j, c, done) {
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const f = j ? { ...j, vms: new Set(j.vms), names: { ...j.names }, days: new Set(j.days) }
    : { name: "", vms: new Set(), names: {}, enabled: true, days: new Set([0, 1, 2, 3, 4, 5, 6]), hour: 1, minute: 0,
      keep_last: 7, keep_daily: 0, keep_weekly: 4, keep_monthly: 3, quiesce: true, cbt: true };
  const taken = Object.fromEntries(c.jobs.filter((x) => !j || x.id !== j.id).flatMap((x) => x.vms.map((v) => [v, x.name])));
  const vmBox = h("div", {}, h("p", { class: "muted" }, t("Loading…")));
  const num = (k, max) => h("input", { type: "number", min: 0, max, value: f[k], style: "width:80px", oninput: (e) => (f[k] = +e.target.value) });
  const form = h("div", { class: "form", style: "max-height:70vh;overflow:auto" },
    h("label", {}, t("Name"), h("input", { value: f.name, oninput: (e) => (f.name = e.target.value) })),
    h("b", {}, t("Virtual machines")), vmBox,
    h("b", {}, t("When")),
    h("div", { style: "display:flex;gap:10px;flex-wrap:wrap" }, DAYS.map((name, i) => h("label", { class: "check" },
      h("input", { type: "checkbox", checked: f.days.has(i), onchange: (e) => (e.target.checked ? f.days.add(i) : f.days.delete(i)) }), t(name)))),
    h("div", { style: "display:flex;gap:8px;align-items:center" }, t("At"),
      h("select", { onchange: (e) => (f.hour = +e.target.value) }, [...Array(24).keys()].map((x) => h("option", { value: x, selected: x === f.hour }, String(x).padStart(2, "0")))), ":",
      h("select", { onchange: (e) => (f.minute = +e.target.value) }, [0, 15, 30, 45].map((x) => h("option", { value: x, selected: x === (f.minute || 0) }, String(x).padStart(2, "0"))))),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), t("On schedule")),
    h("b", {}, t("Keep")),
    h("div", { style: "display:flex;gap:12px;flex-wrap:wrap" },
      h("label", {}, t("the last"), num("keep_last", 1000)), h("label", {}, t("daily"), num("keep_daily", 1000)),
      h("label", {}, t("weekly"), num("keep_weekly", 520)), h("label", {}, t("monthly"), num("keep_monthly", 240))),
    h("div", { class: "muted", style: "font-size:12px" }, t("E.g. last 7, weekly 4, monthly 12: a week of every backup, then one a week for a month, then one a month for a year.")),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.quiesce, onchange: (e) => (f.quiesce = e.target.checked) }),
      t("Application-consistent snapshots (VMware Tools quiesce the guest first)")),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.cbt, onchange: (e) => (f.cbt = e.target.checked) }),
      t("Read only what changed (VMware changed block tracking - turned on for the VMs; once a month everything is read)")),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!f.boottest, onchange: (e) => (f.boottest = e.target.checked) }),
      t("Boot-test the new backups after each run (each VM is started from its backup with Instant Recovery, network off, and removed again)")));
  const close = modal(j ? `${t("Edit")}: ${j.name}` : t("New backup job"), form, [["Cancel", null], [t("Save"), async () => {
    try {
      await API.put(`/api/vmware/jobs/${j ? j.id : "new"}`, { ...f, vms: [...f.vms], days: [...f.days].sort(), names: Object.fromEntries([...f.vms].map((id) => [id, f.names[id] || id])) });
      toast(t("Saved")); close(); done();
    } catch (e) { toast(e.message); }
  }, "primary"]]);
  const card = form.closest(".wiz-card");
  if (card) card.style.maxWidth = "780px";                 // (room for the VMs' names)
  try {
    const inv = await API.get("/api/vmware/inventory");
    vmBox.replaceChildren(h("div", { style: "max-height:240px;overflow:auto" }, h("table", { class: "fs-table" },
      h("tr", {}, h("th", { style: "width:44px" }, ""), ...["VM", "State", "Size", ""].map((x) => h("th", {}, x ? t(x) : ""))),
      inv.vms.map((v) => h("tr", {},
        h("td", {}, h("input", { type: "checkbox", checked: f.vms.has(v.id), disabled: !!taken[v.id],
          onchange: (e) => { if (e.target.checked) { f.vms.add(v.id); f.names[v.id] = v.name; } else f.vms.delete(v.id); } })),
        h("td", { translate: "no" }, v.name),
        h("td", {}, v.power === "poweredOn" ? t("running") : t("off")),
        h("td", {}, fmtBytes(v.used)),
        h("td", { class: "muted", style: "font-size:12px" }, taken[v.id] ? `${t("in job")} ${taken[v.id]}`
          : v.snapshots.filter((x) => x !== "Cairnstone NAS backup").length ? t("has snapshots")
            : !v.tools && v.power === "poweredOn" ? t("no VMware Tools") : ""))))));
  } catch (e) { vmBox.replaceChildren(h("div", { class: "note warn" }, e.message)); }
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
    running: "Running from the NAS", moving: "Moving to the datastore…", cleaning: "Cleaning up…", failed: "Failed", moved: "Moved" };
  const busy = d.sessions.some((x) => x.boottest || !["running", "failed", "moved"].includes(x.state));
  const logBox = h("pre", { class: `mono update-log${VMW.instLog ? "" : " hidden"}` }, d.log || "");
  if (busy) setTimeout(() => document.body.contains(logBox) && refresh(), 4000);
  return h("div", {},
    h("h3", { class: "section-title" }, t("Instant recovery")),
    h("div", { class: "card", style: "display:grid;gap:10px" },
      d.sessions.map((x) => h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("b", { translate: "no" }, x.name),
        x.boottest && x.state === "running"
          ? h("span", { class: "pill info" }, x.test_until ? `${t("Boot test - waiting for the guest to start")} (${t("up to")} ${Math.max(1, Math.ceil((x.test_until - Date.now() / 1000) / 60))} min)` : t("Boot test - starting"))
          : h("span", { class: `pill ${x.state === "running" || x.state === "moved" ? "ok" : x.state === "failed" ? "err" : "info"}` }, t(label[x.state] || x.state)),
        h("span", { class: "muted", translate: "no" }, `${x.vm} · ${VMW.ver(x.version)}`),
        x.state === "moving" ? h("span", { style: "display:flex;gap:8px;align-items:center;min-width:220px" },
          h("progress", { max: 100, value: x.progress || 0, style: "width:160px" }), h("span", { class: "muted", translate: "no" }, `${x.progress || 0}% → ${x.target || ""}`)) : null,
        x.state === "moved" ? h("span", { class: "muted" }, `${t("now runs from")} `, h("b", { translate: "no" }, x.target || ""), ` · ${VMW.when(x.finished)}`) : null,
        x.error ? h("span", { class: "err", style: "font-size:12px" }, x.error) : null,
        h("div", { style: "margin-left:auto;display:flex;gap:6px" },
          x.state === "running" && !x.boottest ? h("button", { class: "btn primary", onclick: () => vmwInstantMove(x, refresh) }, t("Move to datastore")) : null,
          x.state === "moved" ? h("button", { class: "btn", onclick: async () => { await act(() => API.del(`/api/vmware/instant/${x.id}`), "Done"); refresh(); } }, t("Dismiss")) : null,
          (x.state === "running" || x.state === "failed") ? h("button", { class: "btn danger", onclick: async () => {
            if (!confirm(x.boottest ? t("Stop the boot test and remove its test VM?") : t("Stop this VM and remove it? Anything it changed while running from the NAS is lost (the backup itself stays as it was)."))) return;
            await act(() => API.post(`/api/vmware/instant/${x.id}/stop`), "Stopping"); setTimeout(refresh, 1500);
          } }, t("Stop")) : null))),
      h("div", {}, h("button", { class: "btn", onclick: () => { VMW.instLog = !VMW.instLog; logBox.classList.toggle("hidden", !VMW.instLog); } }, t("Log"))), logBox));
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
      try { await API.post(`/api/vmware/instant/${x.id}/move`, { datastore: target }); toast(t("Moving")); close(); refresh(); }
      catch (e) { toast(e.message); }
    }, "primary"]]);
}

// offsite copies (vmoffsite.py): Backup tasks that copy the VMware folder; bringing a version back from one
async function vmwOffsiteCard(refresh) {
  let d;
  try { d = await API.get("/api/vmware/offsite"); } catch { return null; }
  const bb = d.bring_back || {};
  const busy = d.running || bb.state === "running" || d.tasks.some((x) => x.status?.state === "running");
  if (busy) setTimeout(() => document.body.contains(box) && refresh(), 5000);
  const pill = { success: "ok", warning: "warn", failed: "err", running: "info" };
  const box = h("div", {},
    h("h3", { class: "section-title" }, t("Offsite copy")),
    h("div", { class: "card", style: "display:grid;gap:10px" },
      d.tasks.length ? null : h("div", { class: "note warn", style: "margin:0" },
        t("Your VM backups are only on this NAS. If it's lost (fire, theft, ransomware, a failed pool), they're gone with it. Copy them to a USB drive, another NAS or cloud storage - encrypted, and after the first copy only what's new is sent.")),
      d.tasks.map((x) => h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("b", { translate: "no" }, x.name),
        h("span", { class: `pill ${pill[x.status?.state] || ""}`, title: x.status?.error || "" },
          t({ success: "Copied", warning: "Copied with warnings", failed: "Failed", running: "Copying…" }[x.status?.state] || "Not run yet")),
        x.status?.state === "running" && x.status.progress ? h("span", { class: "muted" }, `${x.status.progress.percent}%`) : null,
        h("span", { class: "muted" }, `${t("Last run")}: ${VMW.when(x.status?.finished || x.status?.started)}`),
        h("span", { class: "muted" }, x.after_vmware && x.enabled ? t("after each VMware backup") : x.next_run ? `${t("Next run")}: ${VMW.when(x.next_run)}` : t("not scheduled")),
        h("div", { style: "margin-left:auto;display:flex;gap:6px" },
          h("button", { class: "btn", disabled: x.status?.state === "running", onclick: async () => { await act(() => API.post(`/api/backup/${x.id}/run`), "Copy started"); setTimeout(refresh, 1500); } }, t("Copy now")),
          h("button", { class: "btn", onclick: () => vmwBringBack(x, refresh) }, t("Bring back…"))))),
      bb.state ? h("div", { style: "font-size:13px;display:flex;gap:8px;align-items:center;flex-wrap:wrap" }, h("b", {}, t("Bring back") + ":"),
        h("span", { translate: "no" }, `${bb.vm || ""} ${bb.version ? VMW.ver(bb.version) : ""}`),
        bb.state === "running" ? [h("span", { class: "pill info" }, t(bb.step || "working")), bb.total ? h("progress", { max: bb.total, value: bb.done || 0, style: "width:160px" }) : null]
          : bb.state === "ok" ? h("span", { class: "pill ok" }, t("back in Backups"))
            : h("span", { class: "err" }, bb.error || t("Failed")),
        h("button", { class: "btn", onclick: async () => { const r = await API.get("/api/vmware/offsite-log"); modal(t("Log"), h("pre", { class: "mono update-log" }, r.log || t("(nothing yet)"))); } }, t("Log"))) : null,
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: d.tasks.length ? "btn" : "btn primary", onclick: () => WM.open("backup", { vmwareCopy: true }) }, t(d.tasks.length ? "Add another copy…" : "Set up an offsite copy…")))));
  return box;
}

async function vmwBringBack(x, refresh) {
  let snaps;
  try { snaps = (await API.get(`/api/vmware/offsite/${x.id}/snapshots`)).snapshots; } catch (e) { return toast(e.message); }
  if (!snaps.length) return toast(t("This copy has no versions yet - run it first"));
  let snap = snaps[0].id;
  const list = h("div", { style: "display:grid;gap:6px;max-height:320px;overflow:auto" });
  const load = async () => {
    list.replaceChildren(h("span", { class: "muted" }, t("Reading the copy…")));
    let vers;
    try { vers = (await API.get(`/api/vmware/offsite/${x.id}/versions?snap=${encodeURIComponent(snap)}`)).versions; } catch (e) {
      if (!/encrypted/i.test(e.message)) return list.replaceChildren(h("span", { class: "err" }, e.message));
      // (a new NAS: the copy's VM backups are encrypted - their password opens them here)
      const pw = h("input", { type: "password", autocomplete: "off" });
      return list.replaceChildren(h("div", { class: "note warn", style: "margin:0" }, t("The VM backups in this copy are encrypted. Enter their encryption password (VMware Backup's, not the copy's) to use them on this NAS.")),
        h("label", {}, t("Password"), pw),
        h("div", {}, h("button", { class: "btn primary", onclick: async () => {
          try { await API.post(`/api/vmware/offsite/${x.id}/unlock`, { snap, password: pw.value }); toast(t("Unlocked")); load(); } catch (err) { toast(err.message); }
        } }, t("Unlock"))));
    }
    list.replaceChildren(...(vers.length ? vers.map((v) => h("div", { style: "display:flex;gap:8px;align-items:center" },
      h("b", { translate: "no" }, v.vm), h("span", { class: "muted" }, `${VMW.ver(v.version)} · ${fmtBytes(v.size)}`),
      v.here ? h("span", { class: "pill ok", style: "margin-left:auto" }, t("already here"))
        : h("button", { class: "btn primary", style: "margin-left:auto", onclick: async () => {
          try { await API.post(`/api/vmware/offsite/${x.id}/bring-back`, { snap, uuid: v.uuid, version: v.version }); toast(t("Bringing it back")); close(); setTimeout(refresh, 1500); }
          catch (e) { toast(e.message); }
        } }, t("Bring back")))) : [h("span", { class: "muted" }, t("No VM backups in this copy"))]));
  };
  const close = modal(`${t("Bring back from")} ${x.name}`, h("div", { class: "form" },
    h("p", { style: "margin:0;font-size:13px" }, t("Copies a VM backup version from the offsite copy back to this NAS - only the pieces it doesn't have. Then it's in Backups, to restore, browse or start with Instant Recovery as usual (kept at least 14 days).")),
    h("label", {}, t("Copy made"), h("select", { onchange: (e) => { snap = e.target.value; load(); } },
      snaps.map((s) => h("option", { value: s.id }, new Date(s.time).toLocaleString())))),
    list));
  load();
}

// a running restore, on its own (so it isn't mixed up with the backup's status)
function vmwRestorePanel(st, showLog) {
  const r = st.restore_progress || {};
  const pct = r.total ? Math.min(100, Math.round((r.done / r.total) * 100)) : null;
  const secs = st.restore_started ? Math.max(0, Math.round(Date.now() / 1000 - st.restore_started)) : 0;
  return h("div", { class: "card", style: "display:grid;gap:8px;margin-top:10px;border-left:3px solid var(--accent)" },
    h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
      h("span", { class: "pill info" }, t("Restoring")), h("b", { translate: "no" }, r.vm || ""),
      h("span", { class: "muted" }, `${t("for")} ${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")} min`)),
    h("div", { style: "font-size:13px" }, h("span", { class: "muted" }, t("Now") + ": "), h("span", { translate: "no" }, r.step || t("starting…"))),
    pct !== null ? h("div", { style: "display:flex;gap:10px;align-items:center" }, h("progress", { max: 100, value: pct, style: "flex:1;max-width:420px" }),
      h("span", { class: "muted", style: "font-size:12px" }, `${pct}% · ${fmtBytes(r.done || 0)} / ${fmtBytes(r.total || 0)}`))
      : h("div", { class: "muted", style: "font-size:12px" }, t("working - this step doesn't report how far it is")),
    h("div", { class: "muted", style: "font-size:12px" }, t("Other VMs can still be backed up meanwhile; the VM being restored is skipped until it's done. The page updates by itself.")),
    h("div", {}, h("button", { class: "btn", onclick: () => showLog("restore") }, t("Restore log"))));
}

// checking the backups (vmverify.py): integrity of the pieces, boot tests
function vmwChecksCard(st, refresh, cfg = {}) {
  const v = st.verify || {}, bt = st.boottests || {};
  const busy = v.state === "running" || bt.state === "running";
  if (busy) setTimeout(() => refresh(), 6000);
  const shot = (name) => {
    const img = h("img", { style: "max-width:220px;border-radius:6px;border:1px solid var(--line);cursor:zoom-in", alt: "" });
    fetch(`/api/vmware/boottest/${name}`, { headers: { Authorization: `Bearer ${API.token}` } })
      .then((r) => (r.ok ? r.blob() : null)).then((b) => { if (b) { img.src = URL.createObjectURL(b); img.onclick = () => window.open(img.src); } });
    return img;
  };
  return h("div", {},
    h("h3", { class: "section-title" }, t("Checks")),
    h("div", { class: "card", style: "display:grid;gap:10px" },
      h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("b", {}, t("Integrity")),
        v.state === "running" ? h("span", { class: "pill info" }, v.total ? `${t("Checking…")} ${v.done || 0} / ${v.total}` : t("Checking…"))
          : v.state === "ok" ? h("span", { class: "pill ok" }, `${v.pieces} ${t("pieces intact")}`)
            : v.state === "damaged" ? h("span", { class: "pill err" }, `${v.bad_count} ${t("damaged")}, ${v.missing_count} ${t("missing")}`)
              : v.state === "failed" ? h("span", { class: "pill err", title: v.error || "" }, t("Failed")) : h("span", { class: "muted" }, t("not checked yet")),
        v.finished ? h("span", { class: "muted" }, VMW.when(v.finished)) : null,
        h("span", { class: "muted", style: "font-size:12px" }, t("(every Sunday at 04:00)"))),
      v.affected?.length ? h("div", { class: "err", style: "font-size:13px" }, `${t("Affected")}: `,
        v.affected.slice(0, 8).map((a) => `${a.vm} ${VMW.ver(a.version)}`).join(", "),
        h("div", { class: "muted" }, t("Make a new backup of these VMs; versions with damaged pieces can't be restored completely."))) : null,
      h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("b", {}, t("Boot test")),
        bt.state === "running" ? h("span", { class: "pill info" }, bt.current ? `${t("Testing…")} ${bt.current} (${(bt.results || []).length + 1} / ${bt.total || 1})` : t("Testing…"))
          : bt.state === "ok" ? h("span", { class: "pill ok" }, t("All started"))
            : bt.state === "failed" ? h("span", { class: "pill err", title: bt.error || "" }, t("Problems")) : h("span", { class: "muted" }, t("not tested yet")),
        bt.finished ? h("span", { class: "muted" }, VMW.when(bt.finished)) : null,
        bt.host ? h("span", { class: "muted", translate: "no" }, `${t("on host")} ${bt.host}`) : null,
        bt.state === "failed" && bt.error ? h("span", { class: "err", style: "font-size:12px" }, bt.error) : null),
      (bt.results || []).length ? h("div", { style: "display:flex;gap:14px;flex-wrap:wrap" }, bt.results.map((r) => h("div", { style: "display:grid;gap:4px;max-width:230px" },
        h("div", {}, h("span", { class: `pill ${r.ok ? "ok" : "err"}` }, r.ok ? "✓" : "✗"), " ", h("b", { translate: "no" }, r.vm)),
        h("div", { class: "muted", style: "font-size:12px" }, `${VMW.ver(r.version)} · ${r.detail}`),
        r.shot ? shot(r.shot) : null))) : null,
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn", disabled: busy, onclick: async () => { await act(() => API.post("/api/vmware/check", { what: "pieces" }), "Check started"); setTimeout(refresh, 1500); } }, t("Check backups")),
        h("button", { class: "btn", disabled: busy, title: t("Starts the newest backup of each VM in a job with Instant Recovery, network off, waits for it to come up, keeps a screenshot, and removes it again"),
          onclick: () => vmwBootTest(cfg, refresh) }, t("Boot test")))));
}

async function vmwBootTest(cfg, refresh) {
  let inv;
  try { inv = await API.get("/api/vmware/inventory"); } catch (e) { return toast(e.message); }
  const hosts = inv.hosts.filter((x) => x.state === "connected");
  if (!hosts.length) return toast(t("No connected host to start the test VMs on"));
  let host = hosts.find((x) => x.id === cfg.boot_host)?.id || hosts[0].id;
  const close = modal(t("Boot test"), h("div", { class: "form" },
    h("p", { style: "margin:0;font-size:13px" }, t("The newest backup of every VM in your jobs is started on this host straight from the NAS (a temporary NFS datastore), with its network disconnected. It counts as good when VMware Tools in the guest answer - or, without VMware Tools, when it's still running after 10 minutes. A screenshot is kept, then the test VM and the datastore are removed again.")),
    h("label", {}, t("Host"), h("select", { onchange: (e) => (host = e.target.value) },
      hosts.map((x) => h("option", { value: x.id, selected: x.id === host, translate: "no" }, x.name)))),
    h("div", { class: "muted", style: "font-size:12px" }, t("Also used for the boot tests after scheduled backups."))),
    [["Cancel", null], [t("Start"), async () => {
      try { await API.post("/api/vmware/check", { what: "boot", host }); toast(t("Boot test started")); close(); setTimeout(refresh, 1500); }
      catch (e) { toast(e.message); }
    }, "primary"]]);
}
