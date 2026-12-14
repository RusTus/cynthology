// Control Panel: shared folders, users, file services, info.
const CP_SECTIONS = {
  shares: { label: "Shared Folders", group: "File Sharing", icon: "cp_shares", desc: "Folders on your storage pools", render: (p) => cpShares(p) },
  services: { label: "File Services", group: "File Sharing", icon: "cp_services", desc: "SMB, NFS, Time Machine, SSH", render: (p) => cpServices(p) },
  users: { label: "Users & Groups", group: "File Sharing", icon: "cp_users", desc: "Accounts and 2-step status", render: (p) => cpUsers(p) },
  privileges: { label: "Application Privileges", group: "File Sharing", icon: "cp_privileges", desc: "Who may use File Station, SMB, WebDAV, SFTP and sharing links - and from where", render: (p) => cpPrivileges(p) },
  domain: { label: "Domain/LDAP", group: "File Sharing", icon: "cp_domain", desc: "Join an Active Directory domain", render: (p) => cpDomain(p) },
  network: { label: "Network", group: "Connectivity", icon: "cp_network", desc: "IP address, DNS, link aggregation", render: (p) => cpNetwork(p) },
  security: { label: "Security", group: "Connectivity", icon: "cp_security", desc: "Firewall, auto-block, certificates, 2-step policy, sign-out timer, TLS", render: (p) => cpSecurity(p) },
  advisor: { label: "Security Advisor", group: "Connectivity", icon: "cp_advisor", desc: "Check your settings and see what to fix", render: (p) => cpAdvisor(p) },
  vpn: { label: "VPN", group: "Connectivity", icon: "cp_vpn", desc: "VPN Server (reach home from anywhere) and VPN Client (the NAS through IPVanish, NordVPN, PIA, Surfshark…)", render: (p) => cpVpnTabs(p) },
  snmp: { label: "SNMP", group: "Connectivity", icon: "cp_snmp", desc: "Let monitoring tools read the NAS's status", render: (p) => cpSnmp(p) },
  external: { label: "External Access", group: "Connectivity", icon: "cp_external", desc: "DDNS host name for reaching the NAS from the internet", render: (p) => cpExternal(p) },
  general: { label: "General", group: "System", icon: "cp_general", desc: "Server name, time zone, time server, language, NTP service", render: (p) => cpGeneral(p) },
  portal: { label: "Login Portal", group: "System", icon: "cp_portal", desc: "Sign-in page, app addresses and ports, your domain name, HSTS", render: (p) => cpPortal(p) },
  info: { label: "Info Center", group: "System", icon: "cp_info", desc: "Hardware and system details", render: (p) => cpInfo(p) },
  myhw: { label: "My hardware", group: "System", icon: "cp_myhw", desc: "Photos of your motherboard and case, with a pin on each drive port and fan", render: (p) => cpMyHardware(p) },
  wall: { label: "Wall display", group: "System", icon: "cp_wall", desc: "A status page for a TV: health, space, now playing, who is connected", render: (p) => cpWall(p) },
  notify: { label: "Notifications", group: "System", icon: "cp_notify", desc: "Email alerts", render: (p) => cpNotify(p) },
  hardware: { label: "Hardware & Power", group: "System", icon: "cp_power", desc: "Memory compression, power schedule, drive hibernation, UPS, Wake-on-LAN, temperatures, fans, energy use", render: (p) => cpHardware(p) },
  usb: { label: "External Devices", group: "System", icon: "cp_usb", desc: "USB drives", render: (p) => cpUsb(p) },
  indexing: { label: "Indexing Service", group: "System", icon: "search", desc: "Search and Photos indexes: folders, re-index, when they run", render: (p) => cpIndexing(p) },
  tasks: { label: "Task Scheduler", group: "System", icon: "cp_tasks", desc: "Scripts, drive tests and clean-ups on a schedule", render: (p) => cpTasks(p) },
  history: { label: "Settings History", group: "System", icon: "cp_history", desc: "Who changed which setting and when - see the change and undo it", render: (p) => cpHistory(p) },
  update: { label: "Update & Restore", group: "System", icon: "cp_update", desc: "Cairnstone NAS and Debian updates, configuration backup", render: (p) => cpUpdate(p) },
};

WM.register("control", {
  name: "Control Panel", icon: "⚙️", color: "#4f6d8a", w: 960, h: 620,
  open(body) {
    const home = () => {
      const search = h("input", { class: "cp-search", placeholder: "Search settings", oninput: () => draw() });
      const grid = h("div");
      const draw = () => {
        const q = search.value.toLowerCase();
        const groups = {};
        for (const [k, s] of Object.entries(CP_SECTIONS))
          if (!q || (s.label + " " + t(s.label) + " " + s.desc).toLowerCase().includes(q)) (groups[s.group] ||= []).push([k, s]);
        grid.replaceChildren(...Object.entries(groups).map(([g, items]) => h("div", { class: "cp-group" },
          h("div", { class: "cp-group-title" }, t(g)),
          h("div", { class: "cp-grid" }, items.map(([k, s]) => h("button", { class: "cp-item", "data-k": k, title: s.desc, onclick: () => open(k) },
            appTile(s.icon, 44), h("span", {}, t(s.label))))))));
        if (!Object.keys(groups).length) grid.append(h("p", { class: "muted", style: "text-align:center" }, "Nothing matches."));
      };
      body.replaceChildren(h("div", { class: "pane cp-home" }, h("div", { style: "text-align:center" }, search), grid));
      draw();
      search.focus();
    };
    const open = (key) => {
      body.replaceChildren();
      const sections = Object.fromEntries(Object.entries(CP_SECTIONS).map(([k, s]) => [k, { label: s.label, render: s.render }]));
      const show = sectioned(sections, body);
      const side = body.querySelector(".side");
      side.prepend(h("button", { class: "cp-back", onclick: home }, "‹ All settings"));
      side.querySelectorAll("button[data-k]").forEach((b) => b.prepend(svgIcon(CP_SECTIONS[b.dataset.k].icon, 16)));
      show(key);
    };
    home();
  },
});

// A folder icon; encrypted folders carry a lock (closed = locked, open = unlocked and in use).
function folderIcon(s) {
  const span = document.createElement("span");
  span.className = "share-ico";
  const lock = !s.encrypted ? "" : s.locked
    ? '<g transform="translate(19 17)"><rect x="0" y="5" width="11" height="8" rx="1.5" fill="#64748b"/><path d="M2.5 5V3.5a3 3 0 0 1 6 0V5" stroke="#64748b" stroke-width="1.8" fill="none"/></g>'
    : '<g transform="translate(19 17)"><rect x="0" y="5" width="11" height="8" rx="1.5" fill="#22a06b"/><path d="M2.5 5V3.5a3 3 0 0 1 5.6-1.4" stroke="#22a06b" stroke-width="1.8" fill="none"/></g>';
  span.innerHTML = `<svg width="32" height="30" viewBox="0 0 32 30"><path d="M2 6a2 2 0 0 1 2-2h7l3 3h12a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z" fill="${s.usb ? "#94a3b8" : "#f6c344"}"/><path d="M2 10h26v13a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z" fill="${s.usb ? "#cbd5e1" : "#fcd768"}"/>${lock}</svg>`;
  return span;
}

let SHARES_SEL = null, SHARES_OPEN = new Set(), SHARES_FILTER = "";
async function cpShares(p) {
  const [shares, pools, usage, conv] = await Promise.all([API.get("/api/shares"), API.get("/api/storage/pools"), API.get("/api/shares/usage/all").catch(() => ({})),
    API.get("/api/sharecrypt").catch(() => ({}))]);
  const reload = () => { if (p.isConnected) cpShares(p); };     // (swaps the content when the new one is ready: no flicker)
  if (Object.values(conv).some((c) => !["done", "failed"].includes(c.phase)))
    setTimeout(() => { if (p.querySelector(".share-list") && !document.querySelector(".wiz")) reload(); }, 2500);
  const volOf = (s) => { const pl = pools.find((x) => s.path?.startsWith(x.mount + "/")); return pl ? `${pl.label || pl.mount}` : (s.usb ? t("USB drive") : "-"); };
  const sel = shares.find((x) => x.name === SHARES_SEL) || null;
  const yes = (b) => (b ? h("span", { style: "color:var(--ok)" }, t("On")) : h("span", { class: "muted" }, t("Off")));
  const used = (s) => { const u = usage[s.name]; return u ? fmtBytes(u.used) : "-"; };

  // toolbar with menus for the selected folder
  const menuBtn = (label, items) => {
    const m = h("div", { class: "vmm-menu hidden", style: "left:0" });
    m.append(...items.filter(Boolean).map(([l, fn, cls, dis]) => h("button", { class: cls || "", disabled: !!dis, onclick: () => { m.classList.add("hidden"); fn(); } }, t(l))));
    return h("span", { style: "position:relative" }, h("button", { class: "btn", disabled: !sel || !items.some(Boolean), onclick: (e) => {
      e.stopPropagation(); document.querySelectorAll(".share-tools .vmm-menu").forEach((x) => x !== m && x.classList.add("hidden")); m.classList.toggle("hidden");
    } }, t(label), " ▾"), m);
  };
  const locked = sel?.encrypted && sel?.locked;
  const busy = sel && conv[sel.name] && !["done", "failed"].includes(conv[sel.name].phase);
  const toolbar = h("div", { class: "toolbar share-tools", style: "position:relative" },
    h("button", { class: "btn primary", disabled: !pools.length, onclick: () => shareForm(p, pools, reload) }, t("Create")),
    h("button", { class: "btn", disabled: !sel || sel.usb || busy, onclick: () => shareEdit(sel, pools, usage[sel.name], reload) }, t("Edit")),
    h("button", { class: "btn danger", disabled: !sel || sel.homes || busy, onclick: async () => {
      if (!confirm(`${t("Remove the shared folder")} ${sel.name}? ${t("Its files stay on the volume; the folder is just no longer shared.")}`)) return;
      await act(() => API.del(`/api/shares/${sel.name}`), "Share removed"); SHARES_SEL = null; reload();
    } }, t("Remove")),
    menuBtn("Encryption", sel && !sel.usb && !sel.homes && !busy ? [
      !sel.encrypted ? ["Encrypt…", () => encryptDialog(sel, reload)] : null,
      sel.encrypted && locked ? ["Unlock", () => unlockDialog(sel, reload)] : null,
      sel.encrypted && !locked ? ["Lock", async () => {
        if (!confirm(`Lock ${sel.name}? It disappears from the network until it is unlocked again.` + (sel.auto_unlock ? "\n\nThe key stored on the NAS is removed too (no automatic unlock at boot)." : ""))) return;
        try {
          await API.post(`/api/shares/${sel.name}/lock`); toast(t("Locked"));
        } catch (e) {
          if (!/in use/.test(e.message)) { toast("Error: " + e.message); return; }
          // (still open somewhere: say by what, and offer to lock anyway)
          if (!confirm(`${e.message}\n\n${t("Lock anyway? Programs still using the folder lose access to it, and unsaved changes in them are lost.")}`)) return;
          await act(() => API.post(`/api/shares/${sel.name}/lock?force=true`), "Locked");
        }
        reload();
      }] : null,
      sel.encrypted ? ["Change password…", () => folderPasswordDialog(sel)] : null,
      sel.encrypted && !locked ? ["Decrypt…", () => decryptDialog(sel, reload)] : null] : []),
    menuBtn("Action", sel ? [
      !sel.usb && !sel.encrypted ? ["Take a snapshot now", () => act(() => API.post(`/api/snapshots/${sel.name}`), "Snapshot taken")] : null,
      ["Open in File Station", () => WM.open("files")],
      !sel.usb && !sel.homes ? ["Snapshots and schedule…", () => WM.open("snapshots")] : null] : []),
    h("input", { placeholder: t("Filter"), value: SHARES_FILTER, style: "margin-left:auto;max-width:200px", oninput: (e) => { SHARES_FILTER = e.target.value; draw(); } }));
  p.onclick = () => p.querySelectorAll(".share-tools .vmm-menu").forEach((x) => x.classList.add("hidden"));

  const list = h("div", { class: "share-list" });
  const draw = () => {
    const q = SHARES_FILTER.toLowerCase();
    list.replaceChildren(...shares.filter((s) => !q || s.name.toLowerCase().includes(q) || (s.description || "").toLowerCase().includes(q)).map((s) => {
      const open = SHARES_OPEN.has(s.name), c = conv[s.name];
      const kv = (k, v) => h("div", { class: "share-kv" }, h("span", { class: "muted" }, t(k)), h("span", {}, v));
      return h("div", { class: "share-row" + (s.name === SHARES_SEL ? " on" : ""), onclick: () => { SHARES_SEL = s.name; reload(); },
          ondblclick: () => !s.usb && shareEdit(s, pools, usage[s.name], reload) },
        h("div", { class: "share-head" }, folderIcon(s),
          h("div", { style: "flex:1;min-width:0" },
            h("div", {}, h("b", { translate: "no" }, s.name), s.homes ? h("span", { class: "pill info", style: "margin-left:6px" }, t("user homes")) : null,
              s.encrypted ? h("span", { class: "pill " + (s.locked ? "warn" : "ok"), style: "margin-left:6px" }, s.locked ? t("locked") : t("encrypted")) : null),
            h("div", { class: "muted", style: "font-size:12px" }, volOf(s), s.description ? ` · ${s.description}` : ""),
            c ? convProgress(s, c, reload) : null),
          h("span", { class: "muted", style: "font-size:12px;margin-right:12px" }, used(s)),
          h("button", { class: "share-caret", title: open ? t("Less") : t("More"), onclick: (e) => { e.stopPropagation(); open ? SHARES_OPEN.delete(s.name) : SHARES_OPEN.add(s.name); draw(); } }, open ? "▴" : "▾")),
        open ? h("div", { class: "share-details" },
          kv("Location", h("span", { class: "mono", translate: "no" }, s.path)),
          kv("Size used", used(s)), kv("Size limit", s.quota_gb ? `${s.quota_gb} GB` : t("none")),
          kv("Recycle bin", yes(s.recycle_bin)), kv("Windows / Mac (SMB)", yes(s.homes || s.smb)), kv("NFS", yes(s.nfs)),
          kv("Encryption", s.encrypted ? (s.locked ? t("encrypted, locked") : t("encrypted, unlocked")) : t("Off")),
          kv("Compression", yes(s.compress)), kv("Access logging", yes(s.audit)),
          kv("Hidden from network browsing", yes(s.hidden))) : null);
    }));
    if (!list.children.length) list.append(h("p", { class: "muted" }, t("No shared folders match.")));
  };
  draw();
  p.replaceChildren(h("h2", {}, t("Shared Folders")), toolbar,
    !pools.length ? h("div", { class: "note warn" }, t("Create a storage pool in Storage Manager first.")) : null,
    list, h("div", { class: "muted", style: "font-size:12px;margin-top:8px" }, `${shares.length} ${t("shared folders")}`));
}

// Edit a shared folder: General, Permissions, Advanced, NFS, Encryption (like DSM's dialog, our own way)
async function shareEdit(s, pools, usage, done) {
  const [users, groups] = await Promise.all([API.get("/api/users").catch(() => []), API.get("/api/users/groups").catch(() => [])]);
  const enc = encodeURIComponent(s.name);
  const f = { description: s.description || "", recycle_bin: !!s.recycle_bin, smb: s.smb !== false, nfs: !!s.nfs, nfs_clients: s.nfs_clients || "",
    compress: !!s.compress, hidden: !!s.hidden, hide_unreadable: !!s.hide_unreadable, quota_gb: s.quota_gb || 0, audit: !!s.audit };
  // permissions: every user and group gets a row; entries we don't know (domain accounts) keep theirs
  const perm = {};
  for (const e of s.write_users || []) perm[e] = "rw";
  for (const e of s.read_users || []) perm[e] ||= "ro";
  const principals = [...groups.filter((g) => ["users", "cairnstone-admin"].includes(g.name) || g.members.length).map((g) => ({ id: "@" + g.name, label: g.name, group: true })),
    ...users.map((u) => ({ id: u.name, label: u.name, group: false }))];
  for (const id of Object.keys(perm)) if (!principals.some((x) => x.id === id)) principals.push({ id, label: id.replace(/^@/, ""), group: id.startsWith("@"), other: true });
  const permsBefore = JSON.stringify(perm);
  const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);
  const chk = (k, label, extra = {}) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: f[k], onchange: (e) => (f[k] = e.target.checked), ...extra }), t(label));
  const locked = s.encrypted && s.locked;

  const tabs = {
    general: [t("General"), () => [
      h("label", {}, t("Name"), h("input", { value: s.name, disabled: true })),
      h("label", {}, t("Description"), h("input", { value: f.description, maxlength: 200, oninput: (e) => (f.description = e.target.value) })),
      h("div", { class: "muted", style: "font-size:12px" }, `${t("Location")}: `, h("span", { class: "mono", translate: "no" }, s.path)),
      s.homes ? null : chk("smb", "Share over the network (SMB: Windows, Mac, Linux)"),
      chk("hidden", "Hide this shared folder in “My Network Places” (it still opens at \\\\NAS\\name for those allowed)"),
      chk("hide_unreadable", "Hide sub-folders and files from users without permissions"),
      chk("recycle_bin", "Recycle bin: deleted files go to #recycle first"),
      note(t("To empty recycle bins on a schedule (e.g. files older than 30 days), add an \"Empty recycle bins\" task in Task Scheduler."))]],
    perms: [t("Permissions"), () => {
      if (s.homes) return [note(t("Every user has their own home folder - nobody else can open it. Nothing to set here."))];
      const filt = { q: "" };
      const tbl = h("table", { class: "fs-table" });
      const drawPerm = () => tbl.replaceChildren(h("tr", {}, h("th", {}, t("Name")), h("th", {}, t("No access")), h("th", {}, t("Read/write")), h("th", {}, t("Read only"))),
        principals.filter((x) => !filt.q || x.label.toLowerCase().includes(filt.q)).map((x) => h("tr", {},
          h("td", { translate: "no" }, x.group ? h("b", {}, x.label) : x.label, x.group ? h("span", { class: "muted" }, ` (${t("group")})`) : null),
          ...[undefined, "rw", "ro"].map((v) => h("td", {}, h("input", { type: "radio", name: "perm-" + x.id, checked: perm[x.id] === v,
            onchange: () => { if (v) perm[x.id] = v; else delete perm[x.id]; } }))))));
      drawPerm();
      return [note(t("A user gets the most a group or their own entry gives them. @users is every local user. Who may use which app is set in Application Privileges.")),
        h("input", { placeholder: t("Search"), style: "max-width:220px", oninput: (e) => { filt.q = e.target.value.toLowerCase(); drawPerm(); } }),
        h("div", { class: "vmm-table", style: "max-height:42vh" }, tbl),
        domainSearch((n) => { if (!principals.some((x) => x.id === n)) principals.push({ id: n, label: n, group: n.startsWith("@"), other: true }); perm[n] = "rw"; drawPerm(); })];
    }],
    advanced: [t("Advanced"), () => [
      h("label", {}, `${t("Size limit in GB (0 = none)")} · ${t("used")}: ${usage ? fmtBytes(usage.used) : "-"}`,
        h("input", { type: "number", min: 0, value: f.quota_gb, style: "width:140px", oninput: (e) => (f.quota_gb = +e.target.value || 0) })),
      s.encrypted ? note(t("Compression is off for encrypted folders: encrypted data doesn't compress.")) : chk("compress", "Compress new files (Btrfs, zstd) - saves space for documents; photos and videos are already compressed"),
      chk("audit", "Log file access over SMB (who opened, changed, renamed and deleted what) - shown in Log Center"),
      note(t("Btrfs checks every block it reads against its checksum, so silent corruption is noticed and reported instead of passed on - always on, nothing to switch. A data scrub (Storage Manager) checks everything. Virtual machine disks are stored without copy-on-write, so they stay fast."))]],
    nfs: [t("NFS"), () => s.encrypted || s.homes ? [note(s.encrypted ? t("Encrypted folders can't be shared over NFS.") : t("User homes aren't shared over NFS."))] : [
      chk("nfs", "Share over NFS (Linux, VMware ESXi, Proxmox)"),
      h("label", {}, t("Which computers may connect (addresses or networks, separated by spaces; empty = this NAS's own networks)"),
        h("input", { value: f.nfs_clients, placeholder: "192.168.1.0/24 10.1.1.50", oninput: (e) => (f.nfs_clients = e.target.value) })),
      note(t("They get read/write access with the user IDs they claim; root is mapped to an unprivileged user. Allow only computers you trust. NFS must be on in File Services > NFS.")),
      h("div", { class: "muted", style: "font-size:12px" }, `${t("Mount path")}: `, h("span", { class: "mono", translate: "no" }, s.path))]],
    encryption: [t("Encryption"), () => [
      note(s.encrypted ? (locked ? t("This folder is encrypted and locked: unlock it to use it.") : t("This folder is encrypted and unlocked.")) : t("This folder is not encrypted. Encrypting keeps its files unreadable without the password - also on a stolen drive.")),
      h("div", { class: "toolbar", style: "margin:0" },
        !s.encrypted && !s.usb && !s.homes ? h("button", { class: "btn", onclick: () => { close(); encryptDialog(s, done); } }, t("Encrypt…")) : null,
        s.encrypted && locked ? h("button", { class: "btn primary", onclick: () => { close(); unlockDialog(s, done); } }, t("Unlock")) : null,
        s.encrypted ? h("button", { class: "btn", onclick: () => folderPasswordDialog(s) }, t("Change password…")) : null,
        s.encrypted && !locked ? h("button", { class: "btn", onclick: () => { close(); decryptDialog(s, done); } }, t("Decrypt…")) : null),
      note(t("Encrypted folders are a little slower, and file names can be at most about 140 characters long."))]],
  };
  const head = h("div", { class: "vmm-tabs" }), body = h("div", { class: "form", style: "min-height:300px;gap:10px" });
  const show = (k) => { head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k)); body.replaceChildren(...tabs[k][1]().filter(Boolean)); };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  const err = h("div", { class: "err" });
  const close = modal(`${t("Edit shared folder")} ${s.name}`, h("div", {}, head, body, err), [[t("Cancel")], [t("Save"), async (e) => {
    err.textContent = ""; e.target.disabled = true;
    try {
      await API.put(`/api/shares/${enc}/settings`, { description: f.description, recycle_bin: f.recycle_bin, smb: f.smb, nfs: f.nfs, nfs_clients: f.nfs_clients, compress: f.compress });
      if (!s.homes) await API.put(`/api/shares/${enc}/visibility`, { hidden: f.hidden, hide_unreadable: f.hide_unreadable });
      if (!s.homes && JSON.stringify(perm) !== permsBefore) {
        const write = Object.keys(perm).filter((k) => perm[k] === "rw"), read = Object.keys(perm).filter((k) => perm[k] === "ro");
        await API.put(`/api/shares/${enc}/permissions`, { write_users: write, read_users: read });
      }
      if (f.quota_gb !== (s.quota_gb || 0)) await API.put(`/api/shares/${enc}/quota`, { quota_gb: f.quota_gb });
      if (f.audit !== !!s.audit) await API.put(`/api/shares/${enc}/audit`, { enabled: f.audit });
      close(); toast(t("Saved")); done();
    } catch (ex) { err.textContent = ex.message; e.target.disabled = false; }
  }, "primary"]]);
  const card = [...document.querySelectorAll(".wiz-card")].pop();
  if (card) { card.style.maxWidth = "none"; card.style.width = "min(760px, 94vw)"; }
  show("general");
}

// Encrypting/decrypting an existing folder (backend sharecrypt.py): progress under the folder's name.
function convProgress(s, c, reload) {
  const pct = c.total ? Math.min(100, Math.floor((c.done || 0) / c.total * 100)) : 0;
  const what = c.to === "encrypt" ? t("Encrypting") : t("Decrypting");
  const phase = { starting: t("starting"), copying: t("copying"), verifying: t("checking the copy"), switching: t("switching over"),
    "cleaning up": t("removing the old copy"), done: t("done"), failed: t("failed") }[c.phase] || c.phase;
  const btn = (label, path, cls) => h("button", { class: "btn " + (cls || ""), style: "padding:2px 10px;font-size:12px", onclick: async () => {
    if (path === "cancel" && !confirm(t("Cancel? The copy made so far is thrown away; the folder stays as it was."))) return;
    await act(() => API.post(`/api/sharecrypt/${encodeURIComponent(s.name)}/${path}`), path === "cancel" ? "Cancelled" : "OK"); reload();
  } }, label);
  return h("div", { style: "margin-top:6px;max-width:420px" },
    h("div", { style: "font-size:12px" }, h("b", {}, what), " · ", phase,
      c.phase === "copying" ? ` · ${pct}% · ${fmtBytes(c.done || 0)} / ${fmtBytes(c.total || 0)}` : ""),
    ["starting", "copying", "verifying"].includes(c.phase) ? h("div", { class: "bar", style: "margin:4px 0" }, h("div", { style: `width:${c.phase === "verifying" ? 100 : pct}%` })) : null,
    c.phase === "copying" && c.rate ? h("div", { class: "muted", style: "font-size:12px" }, `${t("Speed")}: ${c.rate} · ${t("Time left")}: ${c.eta || "?"}`) : null,
    c.phase === "failed" ? h("div", { class: "err", style: "font-size:12px" }, c.error || "") : null,
    h("div", { style: "margin-top:4px" },
      ["starting", "copying", "verifying"].includes(c.phase) ? btn(t("Cancel"), "cancel") : null,
      ["done", "failed"].includes(c.phase) ? btn(t("OK"), "dismiss") : null));
}

function folderPasswordDialog(s) {
  const v = { old: "", new: "", new2: "" };
  const err = h("div", { class: "err" });
  const inp = (k) => h("input", { type: "password", autocomplete: k === "old" ? "current-password" : "new-password", oninput: (e) => (v[k] = e.target.value) });
  const close = modal(`${t("Change password")} - ${s.name}`, h("div", { class: "form", style: "padding:0" },
    h("div", { class: "muted", style: "font-size:12px" }, t("The files aren't re-encrypted: the folder's key is stored again under the new password (also with today's stronger protection against guessing). The recovery key stays valid.")),
    h("label", {}, t("Current password"), inp("old")),
    h("label", {}, t("New password (12+ characters - several random words are easiest)"), inp("new")),
    h("label", {}, t("Confirm password"), inp("new2")),
    err), [[t("Cancel"), () => close()], [t("Change password"), () => go(), "primary"]]);
  async function go() {
    err.textContent = "";
    if (v.new.length < 12) { err.textContent = t("The password needs at least 12 characters"); return; }
    if (v.new !== v.new2) { err.textContent = t("The passwords don't match"); return; }
    try { await API.post(`/api/shares/${encodeURIComponent(s.name)}/password`, { old: v.old, new: v.new }); close(); toast(t("Password changed")); }
    catch (e) { err.textContent = e.message; }
  }
}

function decryptDialog(s, done) {
  const v = { password: "" };
  const err = h("div", { class: "err" });
  const close = modal(`${t("Decrypt")} ${s.name}`, h("div", { class: "form", style: "padding:0" },
    h("p", {}, t("Remove the encryption from {name}? Its files are copied back unencrypted; the folder is offline meanwhile.").replace("{name}", s.name)),
    h("label", {}, t("The folder's password"), h("input", { type: "password", autocomplete: "off", oninput: (e) => (v.password = e.target.value) })),
    err), [[t("Cancel"), () => close()], [t("Decrypt"), async (e) => {
      err.textContent = ""; e.target.disabled = true;
      try { await API.post(`/api/sharecrypt/${encodeURIComponent(s.name)}/decrypt`, { password: v.password }); close(); toast(t("Started")); done(); }
      catch (ex) { err.textContent = ex.message; e.target.disabled = false; }
    }, "primary"]]);
}

function encryptDialog(s, done) {
  const v = { password: "", pw2: "", remember: false };
  const err = h("div", { class: "err" });
  const close = modal(`${t("Encrypt")} ${s.name}`, h("div", { class: "form", style: "padding:0" },
    h("div", { class: "note warn" }, h("ul", { style: "margin:0;padding-left:18px" },
      h("li", {}, t("The folder is offline (network, File Station, apps) while its files are copied into encrypted storage - about a minute per few GB.")),
      h("li", {}, t("Its snapshots are deleted: they contain the files unencrypted. Copies in backups or on other NAS boxes stay as they are.")),
      h("li", {}, t("Stop apps that use this folder first.")),
      h("li", {}, t("The original is only removed after the copy has been checked; until then you can cancel.")))),
    h("label", {}, t("Encryption password (12+ characters - several random words are easiest)"), h("input", { type: "password", autocomplete: "new-password", oninput: (e) => (v.password = e.target.value) })),
    h("label", {}, t("Confirm password"), h("input", { type: "password", autocomplete: "new-password", oninput: (e) => (v.pw2 = e.target.value) })),
    h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (e) => (v.remember = e.target.checked) }),
      t("Unlock automatically when the NAS starts (key stored on the NAS)")),
    err), [[t("Cancel"), () => close()], [t("Encrypt"), () => go(), "primary"]]);
  async function go() {
    err.textContent = "";
    if (v.password.length < 12) { err.textContent = t("The password needs at least 12 characters"); return; }
    if (v.password !== v.pw2) { err.textContent = t("The passwords don't match"); return; }
    try {
      const r = await API.post(`/api/sharecrypt/${encodeURIComponent(s.name)}/encrypt`, { password: v.password, remember: v.remember });
      close(); done();
      if (r.recovery_key) recoveryKeyDialog(s.name, r.recovery_key);
    } catch (e) { err.textContent = e.message; }
  }
}

function unlockDialog(s, done) {
  const v = { secret: "", remember: !!s.auto_unlock };
  const err = h("div", { class: "err" });
  const close = modal(`Unlock ${s.name}`, h("div", { class: "form", style: "padding:0" },
    h("label", {}, "Password (or recovery key)", h("input", { type: "password", autocomplete: "off", oninput: (e) => (v.secret = e.target.value),
      onkeydown: (e) => e.key === "Enter" && go() })),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: v.remember, onchange: (e) => (v.remember = e.target.checked) }),
      "Unlock automatically when the NAS starts (stores the key on the NAS - convenient, but anyone who takes the whole NAS can read the folder)"),
    err), [["Cancel", () => close()], ["Unlock", () => go(), "primary"]]);
  async function go() {
    err.textContent = "";
    try { await API.post(`/api/shares/${s.name}/unlock`, v); close(); toast(`${s.name} unlocked`); done(); }
    catch (e) { err.textContent = e.message; }
  }
}

function recoveryKeyDialog(name, key) {
  const text = `Cairnstone NAS encrypted shared folder "${name}" on ${location.hostname}\n\nRecovery key:\n${key}\n\nUse it instead of the password (Unlock → Password or recovery key) if the password is lost.\n`;
  modal(`Recovery key for ${name}`, h("div", { class: "form", style: "padding:0" },
    h("div", { class: "note warn" }, "Save this key somewhere safe. Without the password or this key the data can never be read - not even by an administrator."),
    h("pre", { class: "mono", style: "white-space:pre-wrap;background:var(--panel-2);padding:12px;border-radius:8px;margin:0;font-size:14px", translate: "no" }, key),
    h("div", { class: "toolbar" },
      h("button", { class: "btn", onclick: () => navigator.clipboard?.writeText(key).then(() => toast("Copied")) }, "Copy"),
      h("button", { class: "btn", onclick: () => {
        const a = h("a", { href: URL.createObjectURL(new Blob([text], { type: "text/plain" })), download: `${name}-recovery-key.txt` });
        document.body.append(a); a.click(); a.remove();
      } }, "Download"))), [["I saved it", null, "primary"]]);
}

function shareForm(p, pools, done) {
  const f = { name: "", description: "", pool_id: pools[0].id, smb: true, nfs: false, recycle_bin: true, quota_gb: 0, encrypted: false, password: "", auto_unlock: false,
    hidden: false, hide_unreadable: false };
  const pw2 = { v: "" };
  const enc = h("div", { class: "form", style: "padding:0" });
  const drawEnc = () => enc.replaceChildren(
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.encrypted, onchange: (e) => { f.encrypted = e.target.checked; drawEnc(); } }), "Encrypt this shared folder"),
    f.encrypted ? [
      h("div", { class: "muted", style: "font-size:12px" }, "Files are stored encrypted. The folder is only readable while unlocked; snapshots and Previous Versions aren't available for encrypted folders. You'll get a recovery key."),
      h("label", {}, "Encryption password (12+ characters - several random words are easiest)", h("input", { type: "password", autocomplete: "new-password", oninput: (e) => (f.password = e.target.value) })),
      h("label", {}, "Repeat password", h("input", { type: "password", autocomplete: "new-password", oninput: (e) => (pw2.v = e.target.value) })),
      h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (e) => (f.auto_unlock = e.target.checked) }), "Unlock automatically when the NAS starts (key stored on the NAS)")] : null);
  drawEnc();
  p.replaceChildren(h("h2", {}, "Create shared folder"), h("div", { class: "form" },
    h("label", {}, "Name", h("input", { oninput: (e) => (f.name = e.target.value) })),
    h("label", {}, "Description", h("input", { oninput: (e) => (f.description = e.target.value) })),
    h("label", {}, "Location", h("select", { onchange: (e) => (f.pool_id = +e.target.value) },
      pools.map((x) => h("option", { value: x.id }, `${x.label} (${x.mount})`)))),
    h("label", {}, "Size limit in GB (0 = no limit)", h("input", { type: "number", min: 0, value: 0, style: "width:140px", oninput: (e) => (f.quota_gb = +e.target.value || 0) })),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: true, onchange: (e) => (f.smb = e.target.checked) }), "Share over SMB (Windows / macOS)"),
    h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (e) => (f.nfs = e.target.checked) }), "Share over NFS (Linux)"),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: true, onchange: (e) => (f.recycle_bin = e.target.checked) }), "Enable recycle bin"),
    visibilityChecks(f),
    enc,
    h("div", { class: "toolbar" },
      h("button", { class: "btn", onclick: done }, "Cancel"),
      h("button", { class: "btn primary", onclick: async () => {
        if (f.encrypted && f.password.length < 12) return toast(t("The password needs at least 12 characters"));
        if (f.encrypted && f.password !== pw2.v) return toast("The passwords don't match");
        const r = await act(() => API.post("/api/shares", f), "Shared folder created");
        if (r?.recovery_key) recoveryKeyDialog(r.name, r.recovery_key);
        done();
      } }, "Create"))));
}

async function cpUsers(p, tab = "user") {
  const [users, tfa, groups, pol] = await Promise.all([API.get("/api/users"), API.get("/api/2fa/users"), API.get("/api/users/groups"), API.get("/api/users/policy")]);
  let current = tab;
  const reload = (k) => { p.replaceChildren(); cpUsers(p, k || current); };
  const box = (...c) => h("div", { class: "card", style: "max-width:760px;margin-bottom:14px;display:grid;gap:8px" }, ...c);
  const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);
  const sec = (title) => h("h3", { class: "pc-group", style: "margin:4px 0 0" }, t(title));
  const groupNames = groups.map((g) => g.name);
  const rules = () => [pol.min_length > 8 ? `${pol.min_length}+ ${t("characters")}` : t("8+ characters"),
    pol.mixed_case && t("upper and lower case"), pol.digit && t("a number"), pol.special && t("a special character")].filter(Boolean).join(", ");

  // a dialog for creating or editing a user
  const userDialog = (u) => {
    const f = { name: u?.name || "", full_name: u?.full_name || "", email: u?.email || "", password: "", password2: "",
      admin: !!u?.admin, disabled: !!u?.disabled, groups: new Set(u ? u.groups.filter((g) => groupNames.includes(g)) : ["users"]) };
    const err = h("div", { class: "err" });
    const inp = (k, attrs = {}) => h("input", { value: f[k], oninput: (e) => (f[k] = e.target.value), ...attrs });
    const content = h("div", { class: "form" },
      u ? h("div", {}, h("b", { translate: "no" }, u.name)) : h("label", {}, t("Name"), inp("name", { autocomplete: "off" })),
      h("label", {}, t("Description (full name)"), inp("full_name")),
      h("label", {}, t("Email"), inp("email", { type: "email" }), note(t("For password-change notices and, for administrators, the NAS's alerts."))),
      h("label", {}, u ? t("New password (leave empty to keep it)") : t("Password"), inp("password", { type: "password", autocomplete: "new-password" }), note(rules())),
      h("label", {}, t("Password again"), inp("password2", { type: "password", autocomplete: "new-password" })),
      h("div", {}, h("b", {}, t("Groups")), h("div", { style: "display:flex;flex-wrap:wrap;gap:4px 16px;margin-top:4px" },
        groups.filter((g) => g.name !== "users").map((g) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: g.name === "cairnstone-admin" ? f.admin : f.groups.has(g.name),
          onchange: (e) => { if (g.name === "cairnstone-admin") f.admin = e.target.checked; else (e.target.checked ? f.groups.add(g.name) : f.groups.delete(g.name)); } }),
          h("span", { translate: "no" }, g.name === "cairnstone-admin" ? `${g.name} (${t("administrators")})` : g.name))))),
      u ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.disabled, onchange: (e) => (f.disabled = e.target.checked) }),
        t("Disable this account (it can't sign in anywhere; files and settings stay)")) : null,
      err);
    const close = modal(u ? t("Edit user") : t("Create user"), content, [[t("Cancel")], [u ? t("Save") : t("Create"), async () => {
      err.textContent = "";
      if (f.password !== f.password2) return (err.textContent = t("The passwords don't match."));
      if (!u && !f.password) return (err.textContent = t("Enter a password."));
      try {
        if (f.password) {
          const c = await API.post("/api/users/policy/check", { password: f.password, name: f.name });
          if (c.problems.length) return (err.textContent = t("The password needs") + " " + c.problems.map((x) => t(x)).join(", "));
        }
        const gs = [...f.groups].filter((g) => g !== "cairnstone-admin");
        if (f.admin) gs.push("cairnstone-admin");
        if (!u) {
          await API.post("/api/users", { name: f.name.trim(), full_name: f.full_name, password: f.password, admin: f.admin });
          await API.put(`/api/users/${encodeURIComponent(f.name.trim())}`, { email: f.email, groups: gs });
        } else {
          await API.put(`/api/users/${encodeURIComponent(u.name)}`, { full_name: f.full_name, email: f.email, groups: gs, disabled: f.disabled });
          if (f.password) await API.put(`/api/users/${encodeURIComponent(u.name)}/password`, { password: f.password });
        }
        toast(u ? t("Saved") : t("User created")); close(); reload("user");
      } catch (e) { err.textContent = e.message; }
    }, "primary"]]);
  };

  const groupDialog = (g) => {
    const f = { name: g?.name || "", members: new Set(g?.members || []) };
    const err = h("div", { class: "err" });
    const content = h("div", { class: "form" },
      g ? h("div", {}, h("b", { translate: "no" }, g.name)) : h("label", {}, t("Name"), h("input", { oninput: (e) => (f.name = e.target.value.trim()) })),
      h("div", {}, h("b", {}, t("Members")), h("div", { style: "display:flex;flex-wrap:wrap;gap:4px 16px;margin-top:4px;max-height:40vh;overflow:auto" },
        users.map((u) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.members.has(u.name),
          onchange: (e) => (e.target.checked ? f.members.add(u.name) : f.members.delete(u.name)) }), h("span", { translate: "no" }, u.name))))),
      note(t("Give a group access to shared folders in Shared Folders > Edit > Permissions, and to apps in Application Privileges.")), err);
    const close = modal(g ? t("Edit group") : t("Create group"), content, [[t("Cancel")], [g ? t("Save") : t("Create"), async () => {
      try {
        if (g) await API.put(`/api/users/groups/${encodeURIComponent(g.name)}`, { members: [...f.members] });
        else await API.post("/api/users/groups", { name: f.name, members: [...f.members] });
        toast(t("Saved")); close(); reload("group");
      } catch (e) { err.textContent = e.message; }
    }, "primary"]]);
  };

  // the list with a toolbar that acts on the selected row
  const listView = (rows, cols, cells, actions) => {
    let sel = null;
    const btns = actions.map(([label, fn, needSel, cls]) => {
      const b = h("button", { class: "btn " + (cls || ""), disabled: needSel, onclick: () => fn(sel) }, label);
      b.dataset.needSel = needSel ? "1" : ""; return b;
    });
    const trs = rows.map((r) => {
      const tr = h("tr", { style: "cursor:pointer", onclick: () => { sel = r; trs.forEach((x) => x.classList.toggle("on", x === tr)); btns.forEach((b) => { if (b.dataset.needSel) b.disabled = false; }); },
        ondblclick: () => actions[1]?.[1](r) }, cells(r).map((c) => h("td", {}, c)));
      return tr;
    });
    return [h("div", { class: "toolbar" }, btns),
      h("div", { class: "vmm-table" }, h("table", {}, h("tr", {}, cols.map((c) => h("th", {}, t(c)))), trs.length ? trs : h("tr", {}, h("td", { colspan: cols.length, class: "muted" }, t("No items")))))];
  };

  const status = (u) => u.disabled ? h("span", { class: "pill bad" }, t("Disabled"))
    : u.must_change || (u.pw_expires && u.pw_expires * 1000 < Date.now()) ? h("span", { class: "pill warn" }, t("Must change password"))
    : h("span", { class: "pill ok" }, t("Normal"));

  const tabs = {
    user: [t("User"), () => listView(users, ["Name", "Description", "Email", "2-step", "Status"],
      (u) => [h("b", { translate: "no" }, u.name, u.admin ? h("span", { class: "muted", style: "font-weight:400" }, ` (${t("admin")})`) : null), u.full_name, u.email || h("span", { class: "muted" }, "-"),
        tfa[u.name] ? h("span", { class: "pill ok" }, t("On")) : h("span", { class: "muted" }, t("Off")), status(u)],
      [[t("Create"), () => userDialog(null), false, "primary"],
       [t("Edit"), (u) => userDialog(u), true],
       [t("Reset 2-step"), async (u) => {
         if (!tfa[u.name]) return toast(t("2-step verification is off for this user"));
         if (!confirm(t(`Reset 2-step verification for ${u.name}? They can then sign in with only their password.`))) return;
         await act(() => API.del(`/api/2fa/users/${u.name}`), t("2-step verification reset")); reload("user");
       }, true],
       [t("Delete"), async (u) => {
         if (!confirm(t(`Delete user ${u.name}?`) + "\n" + t("Their home folder stays on the NAS."))) return;
         await act(() => API.del(`/api/users/${u.name}`), t("User deleted")); reload("user");
       }, true, "danger"]])],
    group: [t("Group"), () => listView(groups, ["Name", "Members"],
      (g) => [h("b", { translate: "no" }, g.name), h("span", { translate: "no" }, g.members.join(", ") || "-")],
      [[t("Create"), () => groupDialog(null), false, "primary"],
       [t("Edit"), (g) => g.name === "users" ? toast(t("Every user is in 'users' - it can't be edited")) : groupDialog(g), true],
       [t("Delete"), async (g) => {
         if (g.builtin) return toast(t("Built-in groups can't be deleted"));
         if (!confirm(t(`Delete group ${g.name}?`))) return;
         await act(() => API.del(`/api/users/groups/${encodeURIComponent(g.name)}`), t("Group deleted")); reload("group");
       }, true, "danger"]])],
    advanced: [t("Advanced"), () => {
      const f = { ...pol };
      const chk = (k, label) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: f[k], onchange: (e) => (f[k] = e.target.checked) }), t(label));
      const num = (k, attrs) => h("input", { type: "number", value: f[k], style: "width:90px", oninput: (e) => (f[k] = +e.target.value), ...attrs });
      const save = () => h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/users/policy", f), t("Saved")); reload("advanced"); } }, t("Save")));
      return [box(sec("Password settings"),
          note(t("Rules for new passwords - set by the user or by an administrator. Existing passwords keep working.")),
          h("label", {}, t("Minimum length"), num("min_length", { min: 8, max: 64 })),
          chk("mixed_case", "Include upper and lower case letters"),
          chk("digit", "Include a number"),
          chk("special", "Include a special character"),
          chk("exclude_name", "Must not contain the user name"),
          chk("exclude_common", "Refuse the most common passwords (123456, password, qwerty…)"),
          chk("change_after_reset", "Users must choose a new password after an administrator sets theirs"), save()),
        box(sec("Password expiration"),
          h("label", {}, t("A password expires after (days, 0 = never)"), num("max_age_days", { min: 0, max: 3650 })),
          note(t("When it has expired, the next sign-in asks for a new password before anything else. Shared folders (SMB) keep working with the old one until it is changed.")), save()),
        box(sec("User home"), homesBox(() => reload("advanced")))];
    }],
  };
  const head = h("div", { class: "vmm-tabs" }), body = h("div");
  const show = (k) => {
    current = k;
    head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
    body.replaceChildren(...tabs[k][1]().filter(Boolean));
  };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  p.append(h("h2", {}, t("Users & Groups")), head, body);
  show(tabs[tab] ? tab : "user");
}

async function cpServices(p, tab = "smb") {
  const [svcs, tm, shares, info] = await Promise.all([API.get("/api/services"), API.get("/api/shares/timemachine/status"), API.get("/api/shares"),
    API.get("/api/system/info").catch(() => ({}))]);
  const reload = (k) => { p.replaceChildren(); cpServices(p, k || current); };
  let current = tab;
  const cards = await fileServicesCards(() => reload());
  const fs = cards.fs;
  const svc = Object.fromEntries(svcs.map((s) => [s.id, s]));
  const box = (...c) => h("div", { class: "card", style: "max-width:720px;margin-bottom:14px;display:grid;gap:8px" }, ...c);
  const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);
  // a service's on/off switch (systemd unit), with what it is for
  const toggle = (id, label, help) => {
    const s = svc[id];
    if (!s) return null;
    return h("div", { style: "display:grid;gap:4px" },
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: s.running, onchange: async (e) => {
        await act(() => API.post(`/api/services/${id}/${e.target.checked ? "enable" : "disable"}`), `${t(s.label)} ${e.target.checked ? t("on") : t("off")}`);
        reload();
      } }), h("b", {}, t(label || s.label)), " ", h("span", { class: "pill " + (s.running ? "ok" : "") }, s.running ? t("Running") : t("Stopped"))),
      help ? note(t(help)) : null);
  };
  const host = (info.hostname || location.hostname).toUpperCase(), ip = (info.ips || [])[0];
  const addr = (k, v) => h("tr", {}, h("td", { class: "muted", style: "padding-right:18px" }, t(k)), h("td", { class: "mono", translate: "no" }, v));
  const names = shares.filter((s) => !s.usb).map((s) => s.name);

  const f = { enabled: tm.enabled, share: tm.share || "TimeMachine", max_gb: tm.max_gb || 0 };
  const tmCard = box(
    h("div", {}, h("b", {}, "Time Machine (Mac backups)"), " ", h("span", { class: "pill " + (tm.enabled ? "ok" : "") }, tm.enabled ? `on - ${tm.share}` : "off")),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }),
      "Let Macs back up to this NAS with Time Machine"),
    h("label", {}, "Shared folder", h("input", { list: "tm-shares", value: f.share, oninput: (e) => (f.share = e.target.value.trim()) }),
      h("datalist", { id: "tm-shares" }, names.map((n) => h("option", { value: n })))),
    h("label", {}, "Size limit in GB (0 = no limit; with several Macs the limit is shared)",
      h("input", { type: "number", min: 0, value: f.max_gb, style: "width:140px", oninput: (e) => (f.max_gb = +e.target.value) })),
    note("On the Mac: System Settings → General → Time Machine → Add Backup Disk, then pick this NAS. ",
      "Sign in with your Cairnstone NAS user. A new folder name creates that shared folder."),
    h("div", {}, h("button", { class: "btn primary", onclick: async () => {
      await act(() => API.put("/api/shares/timemachine/config", f), f.enabled ? "Time Machine is on" : "Time Machine is off"); reload("mac");
    } }, "Apply")));

  const tabs = {
    smb: ["SMB", () => [
      box(toggle("smb", "SMB / Windows file sharing", "Shared folders as network drives on Windows, Mac and Linux. Switching it off disconnects everyone."),
        h("div", { class: "note", style: "margin:4px 0 0" },
          h("div", { style: "margin-bottom:6px" }, t("To open the shared folders from a computer on your network:")),
          h("table", {}, addr("Windows (File Explorer)", `\\\\${host}`), ip ? addr("Windows, by address", `\\\\${ip}`) : null,
            addr("Mac (Finder > Go > Connect to Server)", `smb://${host}`), addr("Linux", `smb://${host.toLowerCase()}/`))),
        h("div", {}, h("span", { class: "muted" }, t("Workgroup")), ": ", h("b", { translate: "no" }, fs.workgroup || "WORKGROUP"),
          h("span", { class: "muted", style: "font-size:12px" }, " - ", t("set by Control Panel > Domain/LDAP when the NAS joins a domain")))),
      box(h("b", {}, t("SMB write speed")),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!fs.smb_fast_sync, onchange: async (e) => {
          await act(() => API.put("/api/fileservices/smb-sync", { fast: e.target.checked }), "Saved");
        } }), t("Faster writes for programs that flush to disk all the time (like Synology)")),
        note(t("Some programs - robocopy /Z, some backup tools - ask after every small piece for the data to be safely on the drives. Normally the NAS waits for that each time; with this on it doesn't (Synology's default), which makes those programs many times faster. The cost: if the power fails, the last few seconds of writes can be lost. Best with a UPS.")),
        note(t("SMB Multichannel is on: a Windows 10/11 PC copies over several connections at once when the NAS's network card supports RSS (most 10 GbE cards do) or it has several ports - faster single transfers, nothing to set up. To see it in use, run this in PowerShell on the PC during a copy:"), " ", h("code", { translate: "no" }, "Get-SmbMultichannelConnection"))),
      box(h("b", {}, t("Per shared folder")),
        note(t("Recycle bin, Previous Versions (snapshots), hiding a folder from people who can't open it, and access logging are set for each folder:")),
        h("div", {}, h("button", { class: "btn", onclick: () => openControl("shares") }, t("Shared Folders…"))))]],
    mac: ["Mac", () => [tmCard,
      box(toggle("avahi", "Bonjour", "Macs (and Linux) find the NAS by name in Finder's sidebar, and Time Machine finds its backup disk. Keep it on if you have Macs."))]],
    nfs: ["NFS", () => [box(toggle("nfs", "NFS", "For Linux and Unix machines, VMware ESXi and Proxmox datastores. Off unless you need it."),
      note(t("Which computers may connect, and with which rights, is set for each folder: Shared Folders > Edit > NFS. NFS trusts the user IDs a client claims, so allow only addresses you trust.")),
      h("div", {}, h("button", { class: "btn", onclick: () => openControl("shares") }, t("Shared Folders…"))))]],
    webdav: ["WebDAV", () => [cards.dav]],
    ssh: ["SSH / SFTP", () => [box(toggle("ssh", "SSH terminal", "Command-line access for administrators (also used for snapshot replication and the Migration Assistant).")), cards.sftp]],
    rsync: ["rsync", () => [cards.rs, cards.vault]],
    advanced: [t("Advanced"), () => [box(
      toggle("wsdd", "Windows network discovery (WS-Discovery)", "The NAS appears under Network in Windows File Explorer. Windows 10/11 no longer uses the old NetBIOS browsing, so this is how it shows up there."),
      toggle("avahi", "Bonjour / mDNS discovery", "Macs, Linux and many apps find the NAS by its name (name.local) and the services it offers."))]],
  };
  const head = h("div", { class: "vmm-tabs" }), body = h("div");
  const show = (k) => {
    current = k;
    head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
    body.replaceChildren(...tabs[k][1]().filter(Boolean));
  };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  p.append(h("h2", {}, "File Services"), head, body);
  show(tabs[tab] ? tab : "smb");
}

// WebDAV, SFTP for users, rsync server (see backend fileservices.py)
async function fileServicesCards(reload) {
  const [fs, users] = await Promise.all([API.get("/api/fileservices"), API.get("/api/users")]);
  const host = location.hostname;
  const card = (...c) => h("div", { class: "card", style: "max-width:640px;margin-bottom:18px" }, ...c);
  const pill = (on, txt) => h("span", { class: "pill " + (on ? "ok" : "") }, txt);

  const w = { ...fs.webdav };
  const dav = card(
    h("div", {}, h("b", {}, "WebDAV"), " ", pill(fs.running.webdav, fs.running.webdav ? "Running" : "Off")),
    h("div", { class: "muted", style: "font-size:12px" }, "Open shared folders as a network drive over HTTP(S) - from outside your home too, and from phone apps. Users sign in with their NAS password and see only their folders."),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: w.enabled, onchange: (e) => (w.enabled = e.target.checked) }), "Enable WebDAV"),
    h("div", { style: "display:flex;gap:18px;flex-wrap:wrap" },
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: w.https, onchange: (e) => (w.https = e.target.checked) }), "HTTPS, port"),
      h("input", { type: "number", value: w.https_port, style: "width:90px", oninput: (e) => (w.https_port = +e.target.value) }),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: w.http, onchange: (e) => (w.http = e.target.checked) }), "HTTP (not encrypted), port"),
      h("input", { type: "number", value: w.http_port, style: "width:90px", oninput: (e) => (w.http_port = +e.target.value) })),
    h("div", { class: "muted", style: "font-size:12px" },
      `Windows: Map network drive → https://${host}:${w.https_port}/  ·  Mac: Finder → Go → Connect to Server → https://${host}:${w.https_port}/  ·  `,
      "Windows only accepts a trusted certificate (Control Panel → Security → Let's Encrypt) or plain HTTP."),
    h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/fileservices/webdav", w), "WebDAV settings saved"); reload(); } }, "Apply")));

  const sftp = card(
    h("div", {}, h("b", {}, "SFTP for users"), " ", pill(fs.sftp.users, fs.sftp.users ? "On" : "Off")),
    h("div", { class: "muted", style: "font-size:12px" }, "Administrators always have SSH. With this on, other users can transfer files with SFTP (FileZilla, WinSCP, Cyberduck) - no command line, no tunnels. They get the same access as over SMB."),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: fs.sftp.users, onchange: async (e) => {
      await act(() => API.put("/api/fileservices/sftp", { users: e.target.checked }), e.target.checked ? "SFTP is on for users" : "SFTP is off for users"); reload();
    } }), "Let users connect with SFTP"),
    h("div", { class: "muted", style: "font-size:12px" }, `Server: ${host}, port 22, with the user's NAS password.`));

  const acc = new Set(fs.rsync.accounts);
  const local = users.filter((u) => !u.name.includes("\\"));
  const rs = card(
    h("div", {}, h("b", {}, "rsync server"), " ", pill(fs.running.rsync, fs.running.rsync ? "Running" : "Off")),
    h("div", { class: "muted", style: "font-size:12px" }, "For backups from another NAS or from rsync on a computer (port 873). Every shared folder is an rsync module with the same permissions. rsync uses its own password per user."),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: fs.rsync.enabled, onchange: async (e) => {
      await act(() => API.put("/api/fileservices/rsync", { enabled: e.target.checked }), e.target.checked ? "rsync server started" : "rsync server stopped"); reload();
    } }), "Enable the rsync server"),
    fs.rsync.enabled ? h("table", {}, local.map((u) => h("tr", {},
      h("td", {}, u.name), h("td", {}, acc.has(u.name) ? pill(true, "rsync password set") : h("span", { class: "muted" }, "no rsync access")),
      h("td", {}, h("button", { class: "btn", onclick: () => {
        const pw = h("input", { type: "password", autocomplete: "new-password" });
        const close = modal(t("rsync password for") + " " + u.name, h("div", {}, h("label", {}, "Password (at least 8 characters)", pw)), [
          ["Cancel", null, ""],
          ["Save", async () => { await act(() => API.put("/api/fileservices/rsync/account", { user: u.name, password: pw.value }), "rsync password saved"); close(); reload(); }, "primary"]]);
      } }, acc.has(u.name) ? "Change" : "Set password"),
        acc.has(u.name) ? h("button", { class: "btn", onclick: async () => { await act(() => API.put("/api/fileservices/rsync/account", { user: u.name, password: "" }), "rsync access removed"); reload(); } }, "Remove") : null)))) : null,
    fs.rsync.enabled ? h("div", { class: "muted", style: "font-size:12px" }, `Example: rsync -av ./photos/ rsync://USER@${host}/SHARE/photos/`) : null);
  return { dav, sftp, rs, vault: await vaultCard(reload), fs };
}

// Backup Vault: other Cairnstone NAS boxes back up here (backend vault.py)
async function vaultCard(reload) {
  const [v, pools] = await Promise.all([API.get("/api/vault"), API.get("/api/storage/pools").catch(() => [])]);
  const f = { enabled: v.enabled, port: v.port, pool_id: v.pool_id ?? pools[0]?.id ?? null, append_only: v.append_only };
  const card = h("div", { class: "card", style: "max-width:640px;margin-bottom:18px" },
    h("div", {}, h("b", {}, "Backup Vault"), " ", h("span", { class: "pill " + (v.running ? "ok" : "") }, v.running ? "Running" : "Off")),
    h("div", { class: "muted", style: "font-size:12px" }, "Let other Cairnstone NAS boxes back up to this one (Backup → Another Cairnstone NAS). Backups arrive encrypted; this NAS can't read them."),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), "Enable the Backup Vault"),
    h("div", { style: "display:flex;gap:14px;flex-wrap:wrap" },
      h("label", { style: "display:grid;gap:4px" }, "Store backups on", h("select", { onchange: (e) => (f.pool_id = +e.target.value) },
        pools.map((p) => h("option", { value: p.id, selected: p.id === f.pool_id }, p.name || p.mount)))),
      h("label", { style: "display:grid;gap:4px" }, "Port", h("input", { type: "number", value: f.port, style: "width:100px", oninput: (e) => (f.port = +e.target.value) }))),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.append_only, onchange: (e) => (f.append_only = e.target.checked) }),
      "Append-only: senders can add backups but never delete them (recommended)"),
    h("div", { class: "muted", style: "font-size:12px" }, "To free space: switch append-only off for a day - the sending NAS then removes old versions by its own rules on its next run - then switch it back on."),
    v.enabled && !v.own_cert ? h("div", { class: "note" }, t("The vault uses this NAS's web certificate, which doesn't cover addresses added later (like Tailscale). Giving it its own certificate fixes that; NAS boxes already sending here then ask once to trust the new one."), " ",
      h("button", { class: "btn small", onclick: async () => { await act(() => API.post("/api/vault/own-cert"), "Done"); reload(); } }, t("Give the vault its own certificate"))) : null,
    v.fingerprint ? h("div", { class: "muted", style: "font-size:12px" }, t("Certificate fingerprint (compare it on the sending NAS):"), h("div", { class: "mono", style: "font-size:11px;word-break:break-all" }, v.fingerprint)) : null,
    h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/vault", f), "Backup Vault saved"); reload(); } }, "Apply")),
    h("h4", { style: "margin:10px 0 4px" }, "Accounts"),
    v.accounts.length ? h("table", {}, v.accounts.map((a) => h("tr", {}, h("td", { translate: "no" }, h("b", {}, a)),
      h("td", { class: "muted" }, v.sizes[a] != null ? fmtBytes(v.sizes[a]) : ""),
      h("td", {}, h("button", { class: "btn", onclick: async () => {
        if (!confirm(t("Remove this account? Its backups stay on the disk."))) return;
        await act(() => API.put("/api/vault/account", { name: a, password: "" }), "Account removed"); reload();
      } }, "Remove"))))) : h("div", { class: "muted" }, "No accounts yet - add one per NAS that sends backups here."),
    h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: () => {
      const name = h("input", { placeholder: "home-nas" });
      const gen = Array.from(crypto.getRandomValues(new Uint8Array(18)), (b) => "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"[b % 57]).join("");
      const pw = h("input", { value: gen, readonly: true, onfocus: (e) => e.target.select() });
      const close = modal(t("Add a vault account"), h("div", { class: "form" }, h("label", {}, "Account name", name), h("label", {}, "Password (copy it for the sending NAS)", pw)), [
        ["Cancel", null, ""],
        ["Add", async () => { await act(() => API.put("/api/vault/account", { name: name.value.trim(), password: pw.value }), "Account added"); close(); reload(); }, "primary"]]);
    } }, "+ Add account")));
  return card;
}

// Security Advisor (backend advisor.py)
async function cpAdvisor(p, fresh = false) {
  p.replaceChildren(h("h2", {}, "Security Advisor"), h("p", { class: "muted" }, fresh ? "Checking…" : "Loading…"));
  const r = await (fresh ? API.post("/api/security/advisor") : API.get("/api/security/advisor"));
  const go = (fix) => {
    if (!fix) return null;
    if (fix.cp) return () => p.parentElement.querySelector(`.side button[data-k="${fix.cp}"]`)?.click();
    if (fix.app) return () => WM.open(fix.app);
    return null;
  };
  const pillCls = { critical: "bad", warning: "warn", info: "info", ok: "ok" };
  const label = { critical: "Critical", warning: "Fix this", info: "Suggestion", ok: "OK" };
  const c = r.counts;
  const verdict = c.critical ? ["bad", "There are critical problems"] : c.warning ? ["warn", "A few things to fix"] : ["ok", "Your NAS is set up securely"];
  const groups = {};
  for (const x of r.checks) (groups[x.category] ||= []).push(x);
  const showOk = h("input", { type: "checkbox", onchange: () => draw() });
  const list = h("div");
  const draw = () => list.replaceChildren(...Object.entries(groups).map(([cat, items]) => {
    const shown = items.filter((x) => showOk.checked || x.status !== "ok");
    if (!shown.length) return null;
    return h("div", { style: "margin-top:14px" }, h("h3", { class: "pc-group" }, cat),
      h("table", {}, shown.map((x) => h("tr", {},
        h("td", { style: "width:110px;vertical-align:top" }, h("span", { class: "pill " + pillCls[x.status] }, label[x.status])),
        h("td", {}, h("b", {}, t(x.title)), h("div", { class: "muted", style: "font-size:12px", translate: "no" }, t(x.detail))),
        h("td", { style: "vertical-align:top;text-align:right" }, x.status !== "ok" && go(x.fix) ? h("button", { class: "btn", onclick: go(x.fix) }, "Fix") : null)))));
  }));
  draw();
  p.replaceChildren(h("h2", {}, "Security Advisor"),
    h("div", { class: "card", style: "display:flex;gap:16px;align-items:center;max-width:760px" }, appTile("cp_advisor", 44),
      h("div", { style: "flex:1" }, h("div", { style: "font-size:16px;font-weight:600" }, t(verdict[1])),
        h("div", { class: "muted", style: "font-size:12px" },
          `${c.critical} ${t("critical")} · ${c.warning} ${t("to fix")} · ${c.info} ${t("suggestions")} · ${c.ok} OK · ${t("checked")} ${new Date(r.time * 1000).toLocaleString()}`)),
      h("button", { class: "btn primary", onclick: () => cpAdvisor(p, true) }, "Check now")),
    h("label", { class: "check", style: "margin-top:10px" }, showOk, "Show passed checks too"),
    list);
}

// Hardware & Power (backend hardware.py)
// System details, like CPU-Z: processor, each memory stick by slot, motherboard and BIOS (no serial numbers).
async function detailsBox(x, card) {
  const d = await API.get("/api/hardware/details");
  const GB = (b) => (b / 1073741824).toFixed(1).replace(/\.0$/, "") + " GB";
  const rows = (pairs) => h("table", {}, pairs.filter(([, v]) => v).map(([k, v]) => h("tr", {}, h("td", { class: "muted", style: "width:38%" }, k), h("td", { translate: "no" }, v))));
  const c = d.cpu || {};
  const used = d.slots.filter((s) => s.size);
  x.append(
    card(h("b", {}, t("Processor")), rows([
      [t("Model"), c.model], [t("Cores / threads"), c.cores ? `${c.cores} / ${c.threads}` : ""],
      [t("Top speed"), c.max_mhz ? `${(c.max_mhz / 1000).toFixed(2)} GHz` : ""],
      [t("Cache"), Object.entries(c.caches || {}).map(([k, v]) => `${k} ${v}`).join(" · ")],
      [t("Virtual machines"), c.virtualization ? `${t("supported")} (${c.virtualization})` : ""]])),
    card(h("b", {}, t("Memory")), rows([[t("Installed"), GB(d.memory_total)], [t("Most the board takes"), d.max_memory],
      [t("Slots"), d.slots.length ? `${used.length} ${t("of")} ${d.slots.length} ${t("in use")}` : ""]]),
      d.tool ? h("table", { style: "margin-top:8px" },
        h("tr", {}, [t("Slot"), t("Size"), t("Type"), t("Speed"), t("Maker"), t("Part number")].map((l) => h("th", {}, l))),
        d.slots.map((s) => h("tr", { class: s.size ? "" : "muted" },
          h("td", { translate: "no" }, s.slot), h("td", {}, s.size || t("empty")), h("td", {}, [s.type, s.form].filter(Boolean).join(" ")),
          h("td", { title: s.rated ? `${t("rated")} ${s.rated}` : "" }, s.speed || s.rated,
            s.rated && s.speed && s.rated !== s.speed ? h("span", { class: "muted" }, ` (${t("rated")} ${s.rated})`) : null),
          h("td", { translate: "no" }, s.maker), h("td", { translate: "no", class: "mono", style: "font-size:12px" }, s.part))))
        : null,
      used.some((s) => s.speed && s.rated && parseInt(s.speed) < parseInt(s.rated)) ? h("div", { class: "note", style: "margin-top:8px" },
        t("The memory runs below its rated speed. That's the safe default; to use the full speed, turn on XMP (Intel boards) or DOCP / EXPO (AMD boards) in the BIOS.")) : null,
      d.tool ? null : h("div", { style: "display:flex;gap:10px;align-items:center;margin-top:8px" },
          h("span", { class: "muted", style: "font-size:12px" }, t("To list each memory stick, Cairnstone needs dmidecode - a small Debian tool that reads the motherboard's own list.")),
          h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/hardware/details/tool"), t("Installed")); x.replaceChildren(); detailsBox(x, card); } }, t("Get it")))),
    card(h("b", {}, t("Motherboard")), rows([[t("Maker"), d.board.maker], [t("Model"), d.board.model], [t("Version"), d.board.version],
      ["BIOS", [d.bios.maker, d.bios.version, d.bios.date].filter(Boolean).join(" · ")]])));
}

async function cpHardware(p, tab = "general") {
  const d = await API.get("/api/hardware");
  const f = { hibernate_minutes: d.hibernate_minutes, schedule: d.schedule.map((e) => ({ ...e })), wol: [...d.wol] };
  let current = tab;
  const reload = (k) => { p.replaceChildren(); cpHardware(p, k || current); };
  const card = (...c) => h("div", { class: "card", style: "max-width:720px;margin-bottom:16px" }, ...c);
  const DAYN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" }) : t("not scheduled"));

  const hib = card(h("b", {}, "Drive hibernation"),
    h("div", { class: "muted", style: "font-size:12px" }, "Hard drives that haven't been used for a while spin down: quieter, cooler and less power. The first access afterwards takes a few seconds while they spin up. SSDs and the system drive are not affected."),
    h("label", { style: "display:grid;gap:4px;max-width:260px" }, "Spin down idle hard drives after",
      h("select", { onchange: (e) => (f.hibernate_minutes = +e.target.value) },
        [[0, "Never"], [10, "10 minutes"], [20, "20 minutes"], [30, "30 minutes"], [60, "1 hour"], [120, "2 hours"], [240, "4 hours"]].map(([v, l]) =>
          h("option", { value: v, selected: f.hibernate_minutes === v }, l)))),
    !d.hdidle_installed ? h("div", { class: "note warn" }, "hd-idle is not installed yet - update Cairnstone NAS.") : null,
    d.drives.length ? h("table", {}, d.drives.map((x) => h("tr", {}, h("td", { translate: "no" }, h("b", {}, x.name), " ", h("span", { class: "muted" }, x.model)),
      h("td", {}, h("span", { class: "pill " + (x.state === "asleep" ? "info" : x.state === "spinning" ? "ok" : "") }, t(x.state === "asleep" ? "sleeping" : x.state)))))) :
      h("div", { class: "muted" }, "No hard drives (only SSDs) - nothing to spin down."),
    h("div", { class: "muted", style: "font-size:12px" }, "Drives stay awake while something uses them: containers or downloads on that volume, Time Machine, indexing on computers that keep the share open."));

  const sched = h("div");
  const drawSched = () => sched.replaceChildren(
    f.schedule.length ? h("table", {}, f.schedule.map((e, i) => h("tr", {},
      h("td", {}, h("select", { onchange: (ev) => (e.action = ev.target.value) },
        [["shutdown", "Shut down"], ["startup", "Start up"]].map(([v, l]) => h("option", { value: v, selected: e.action === v }, l)))),
      h("td", {}, h("input", { type: "time", value: e.time, onchange: (ev) => (e.time = ev.target.value) })),
      h("td", {}, h("div", { style: "display:flex;gap:6px;flex-wrap:wrap" }, DAYN.map((dn, di) => h("label", { class: "check", style: "font-size:12px" },
        h("input", { type: "checkbox", checked: e.days.includes(di), onchange: (ev) => { e.days = ev.target.checked ? [...e.days, di].sort() : e.days.filter((x) => x !== di); } }), t(dn))))),
      h("td", {}, h("button", { class: "btn", onclick: () => { f.schedule.splice(i, 1); drawSched(); } }, "Remove")))))
      : h("div", { class: "muted" }, "No schedule - the NAS stays on."),
    h("div", { class: "toolbar" },
      h("button", { class: "btn", onclick: () => { f.schedule.push({ action: "shutdown", time: "23:30", days: [0, 1, 2, 3, 4, 5, 6], enabled: true }); drawSched(); } }, "+ Shut down at…"),
      h("button", { class: "btn", onclick: () => { f.schedule.push({ action: "startup", time: "07:00", days: [0, 1, 2, 3, 4, 5, 6], enabled: true }); drawSched(); } }, "+ Start up at…")));
  drawSched();
  const pw = card(h("b", {}, "Power schedule"),
    h("div", { class: "muted", style: "font-size:12px" }, `${t("Next shutdown")}: ${when(d.next_shutdown)} · ${t("next start-up")}: ${when(d.next_startup)}. ` +
      t("A scheduled shutdown waits if a backup, RAID rebuild or scrub is running.")),
    !d.rtc ? h("div", { class: "note warn" }, "This machine's clock can't switch it on - start-up times won't work here (shutdowns do). Wake-on-LAN or the BIOS's own power-on timer can do it instead.") : null,
    d.rtc && d.next_startup && d.alarm_set !== d.next_startup ? h("div", { class: "note warn" },
      t("The clock couldn't be set for the next start-up. Many PCs can only switch themselves on up to 24 hours ahead - a start-up more than a day after the last shutdown (e.g. after a weekend off) won't happen. Use Wake-on-LAN or the BIOS's power-on timer for those.")) : null,
    sched);

  const wake = h("input", { placeholder: "00:11:22:33:44:55", style: "max-width:220px" });
  const wol = card(h("b", {}, "Wake-on-LAN"),
    h("div", { class: "muted", style: "font-size:12px" }, "Switch the NAS on from another device with a Wake-on-LAN app, using the network port's MAC address. It may also need to be enabled in the BIOS."),
    d.nics.length ? h("table", {}, d.nics.map((n) => h("tr", {},
      h("td", { translate: "no" }, h("b", {}, n.name), " ", h("span", { class: "mono muted" }, n.mac)),
      h("td", {}, n.supported ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.wol.includes(n.name),
        onchange: (e) => { f.wol = e.target.checked ? [...f.wol, n.name] : f.wol.filter((x) => x !== n.name); } }), "Wake on LAN")
        : h("span", { class: "muted" }, "not supported by this port"))))) : null,
    h("div", { style: "display:flex;gap:8px;align-items:end;flex-wrap:wrap;margin-top:8px" },
      h("label", { style: "display:grid;gap:4px" }, "Wake another computer (its MAC address)", wake),
      h("button", { class: "btn", onclick: () => act(() => API.post("/api/hardware/wake", { mac: wake.value }), "Wake-up packet sent") }, "Wake")));

  const sensors = Object.entries(d.temps), fans = Object.entries(d.fans);
  const env = card(h("b", {}, "Temperatures and fans"),
    sensors.length || fans.length ? h("table", {},
      sensors.map(([k, v]) => h("tr", {}, h("td", { translate: "no" }, k), h("td", {}, h("span", { class: "pill " + (v >= 85 ? "bad" : v >= 70 ? "warn" : "ok") }, `${v.toFixed(0)} °C`)))),
      fans.map(([k, v]) => h("tr", {}, h("td", { translate: "no" }, k), h("td", {}, `${v} RPM`))))
      : h("div", { class: "muted" }, "This machine doesn't report temperatures or fans (common in virtual machines)."),
    h("div", { class: "muted", style: "font-size:12px" }, "Drive temperatures are in Storage Manager → Drives."));

  const VEND = { intel: "Intel", amd: "AMD", nvidia: "NVIDIA", other: "" };
  const nv = d.nvidia;
  const nvOut = h("pre", { class: "mono update-log hidden" });
  // A failed install keeps its log on screen; only a finished one reloads.
  const nvDone = (j) => {
    if (!j || j.state === "done") return reload();
    nvOut.after(h("div", { class: "note warn" },
      t("The installation stopped before it finished - the last lines above say why. You can press Install again once that is sorted out.")));
  };
  const nvHint = h("div", { class: "note hidden" },
    t("Installing - this usually takes 5 to 10 minutes (the driver is built for this system), and the log can sit still for a while. It runs on the NAS: you can leave this page and come back. No need to press anything."));
  const nvFollow = (job) => { nvHint.classList.remove("hidden"); followJob(job, nvOut, (j) => { nvHint.classList.add("hidden"); nvDone(j); }); };
  const gfx = (d.graphics || []).length ? card(h("b", {}, "Graphics cards"),
    h("table", {}, d.graphics.map((g) => h("tr", {},
      h("td", { translate: "no" }, `${VEND[g.vendor] || ""} ${g.name}`.trim()),
      h("td", { class: "muted", translate: "no" }, g.driver ? `${t("driver")}: ${g.driver}` : t("no driver"))))),
    (d.gpu_live || []).map((c) => h("div", { class: "gpu-live", style: "display:grid;grid-template-columns:auto 1fr;gap:4px 14px;margin:6px 0;font-size:13px" },
      h("b", { style: "grid-column:1/-1", translate: "no" }, c.name),
      c.mem_total != null ? [h("span", { class: "muted" }, t("Graphics memory")),
        h("div", { style: "display:flex;align-items:center;gap:8px" },
          h("div", { class: "bar", style: "flex:1;max-width:220px" }, h("div", { style: `width:${Math.round(100 * (c.mem_used || 0) / c.mem_total)}%` })),
          h("span", { translate: "no" }, `${((c.mem_used || 0) / 1024).toFixed(1)} / ${(c.mem_total / 1024).toFixed(0)} GB`))] : null,
      c.busy != null ? [h("span", { class: "muted" }, t("In use")), h("span", {}, `${c.busy.toFixed(0)} %`)] : null,
      c.temp != null ? [h("span", { class: "muted" }, t("Temperature")),
        h("span", {}, h("span", { class: "pill " + (c.temp >= 85 ? "bad" : c.temp >= 75 ? "warn" : "ok") }, `${c.temp.toFixed(0)} °C`))] : null,
      c.watts != null ? [h("span", { class: "muted" }, t("Power")), h("span", {}, `${c.watts.toFixed(0)} W`)] : null,
      [h("span", { class: "muted" }, t("NVIDIA driver")), h("span", { translate: "no" }, c.driver)])),
    h("div", { class: "muted", style: "font-size:12px" }, "Intel and AMD graphics work out of the box for hardware video transcoding (Jellyfin, Immich, Surveillance)."),
    nv ? h("div", { style: "display:grid;gap:8px;margin-top:6px" },
      nv.needs_newer && !nv.installing ? h("div", { style: "display:grid;gap:6px" },
          h("div", { class: "note warn" }, t("This card needs NVIDIA's newer driver (620 series, from NVIDIA's own repository) - the one installed is Debian's 550, which doesn't drive the RTX 50 series. The newer one also drives the GeForce 20, 30 and 40 series, so you can swap cards later without reinstalling.")),
          h("div", {}, h("button", { class: "btn primary", onclick: async (e) => {
            e.target.disabled = true;
            const r = await act(() => API.post("/api/hardware/nvidia/install"), "Installing");
            if (r?.job) nvFollow(r.job);
          } }, t("Install the newer NVIDIA driver"))))
      : nv.driver ? h("div", {}, h("span", { class: "pill ok" }, "NVIDIA driver active"), nv.toolkit ? null : h("span", { class: "muted" }, " - " + t("apps can't use it yet: install again to add NVIDIA's container toolkit")))
      : nv.driver_installed ? h("div", { class: "note" }, "The NVIDIA driver is installed. Restart the NAS to start using it.",
          nv.secure_boot ? h("div", { style: "margin-top:4px" }, t("Secure Boot is on, so the driver only loads once its key is enrolled. Simplest: turn Secure Boot off in the BIOS. Or, at the console, run"), " ",
            h("code", { translate: "no" }, "sudo mokutil --import /var/lib/dkms/mok.pub"), " ", t("(choose a one-time password), restart, and on the blue MOK management screen choose Enroll MOK and enter that password.")) : null)
      : h("div", { style: "display:grid;gap:6px" },
          h("div", { class: "muted", style: "font-size:13px" }, nv.plan === "debian" ? "NVIDIA cards need NVIDIA's own driver (built for the system's kernel) and NVIDIA's container toolkit so apps can use them. This card is older than the GeForce 20 series, so it gets Debian's driver (550). The NAS needs a restart afterwards."
            : "NVIDIA cards need NVIDIA's own driver (built for the system's kernel) and NVIDIA's container toolkit so apps can use them. This installs NVIDIA's 620 driver series from NVIDIA's own repository: it drives the GeForce 20, 30, 40 and 50 series, so you can swap one for another later without reinstalling. The NAS needs a restart afterwards."),
          nv.secure_boot ? h("div", { class: "note warn" }, "Secure Boot is on: the driver will also need its key enrolled once (explained after the installation), or Secure Boot turned off in the BIOS.") : null,
          h("div", {}, h("button", { class: "btn primary", disabled: !!nv.installing, onclick: async (e) => {
            e.target.disabled = true;
            const r = await act(() => API.post("/api/hardware/nvidia/install"), "Installing");
            if (r?.job) nvFollow(r.job);
          } }, nv.installing ? t("Installing…") : t("Install NVIDIA driver")))),
      nvHint, nvOut) : null) : null;
  if (nv?.installing) nvFollow(nv.installing);    // (came back while it runs: show its log again)

  const mem = d.memtest ? card(h("b", {}, "Memory test"),
    h("div", { class: "muted", style: "font-size:13px" }, "Programs crashing at random, or the whole NAS freezing, is most often faulty memory. The memory test (memtest86+) checks every byte of RAM; it runs at the next restart, on the screen connected to the NAS, until you press Esc. Let it finish at least one full pass: any error means a memory problem."),
    d.memtest.available ? h("div", {}, h("button", { class: "btn", onclick: async () => {
      if (!confirm(t("Restart now into the memory test? The NAS is offline until you end the test (Esc on its keyboard) - the restart after that is a normal one."))) return;
      await act(() => API.post("/api/hardware/memtest"), "Restarting into the memory test");
    } }, t("Test memory")))
      : h("div", { class: "muted", style: "font-size:12px" }, t("Not installed on this NAS yet (it comes with the next update on real hardware)."))) : null;

  const z = d.zram || {};
  const zram = card(h("b", {}, t("Memory compression")),
    h("div", { class: "muted", style: "font-size:12px" }, t("When memory runs short, the NAS compresses what it would otherwise move to disk (zram). Virtual machines, containers and the web interface stay responsive. Uses at most a quarter of the RAM.")),
    z.available ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: z.on, onchange: async (e) => {
      try { await act(() => API.put("/api/hardware/memory-compression", { on: e.target.checked }), e.target.checked ? t("Memory compression on") : t("Memory compression off")); }
      finally { reload("general"); }
    } }), t("Enable memory compression"), z.active ? h("span", { class: "muted" }, ` (${t("active")}, ${z.size_mb} MB)`) : null)
      : h("div", { class: "muted", style: "font-size:12px" }, t("Arrives with the next Cairnstone NAS update.")));
  const recovery = card(h("b", {}, t("Power recovery")),
    h("div", { class: "muted", style: "font-size:12px" }, t("Whether the NAS switches itself back on after a power cut is a BIOS setting on a PC: look for \"Restore on AC power loss\" (or \"AC back\") and set it to Power On. A UPS (tab UPS) shuts the NAS down cleanly before the battery runs out.")));
  const fanCtl = h("div");
  fanBox(fanCtl, card);
  const apply = (k) => h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/hardware", f), t("Hardware settings saved")); reload(k); } }, t("Apply")));
  const upsBox = () => { const x = h("div"); cpUps(x); return x; };
  const tabs = {
    general: [t("General"), () => [zram, wol, apply("general"), recovery, env, fanCtl, gfx, mem]],
    details: [t("System details"), () => { const x = h("div"); detailsBox(x, card); return [x]; }],
    power: [t("Power Schedule"), () => [pw, apply("power")]],
    hibernation: [t("Drive Hibernation"), () => [hib, apply("hibernation")]],
    ups: ["UPS", () => [upsBox()]],
    energy: [t("Energy"), () => { const x = h("div"); energyBox(x, card, () => show("hibernation")); return [x]; }],
  };
  const head = h("div", { class: "vmm-tabs" }), body = h("div");
  const show = (k) => {
    current = k;
    head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
    body.replaceChildren(...tabs[k][1]().filter(Boolean));
  };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  p.append(h("h2", {}, t("Hardware & Power")), head, body);
  show(tabs[tab] ? tab : "general");
}

async function cpInfo(p) {
  const wait = h("div", { class: "muted" }, t("Loading…"));
  p.append(wait);
  const d = await API.get("/api/system/details").finally(() => wait.remove());
  const g = d.general, n = d.network, hw = d.hardware;
  const row = (k, ...v) => h("tr", {}, h("th", { style: "width:200px" }, k), h("td", { translate: "no" }, ...v));
  const sect = (title, ...rows) => [h("h3", { class: "section-title" }, title), h("table", { class: "kv" }, ...rows.flat().filter(Boolean))];
  const port = location.protocol === "https:" ? n.https_port : n.http_port;
  const link = (ip) => h("a", { href: `${location.protocol}//${ip.includes(":") ? `[${ip}]` : ip}:${port}/`, target: "_blank", rel: "noopener" }, ip);
  const pub = h("span", {}, h("button", { class: "btn", onclick: async (e) => {
    e.target.disabled = true;
    try { const r = await API.get("/api/system/public-ip"); pub.replaceChildren(r.ip); }
    catch (err) { pub.replaceChildren(h("span", { class: "muted" }, err.message)); }
  } }, t("Show")), " ", h("span", { class: "muted", style: "font-size:12px" }, t("(asks an internet service)")));
  const pct = (u, tot) => tot ? ` (${Math.round(100 * u / tot)}%)` : "";
  p.append(h("h2", {}, "Info Center"),
    ...sect("General",
      row("Server name", g.hostname),
      g.fqdn ? row("Full domain name", g.fqdn) : null,
      row("Cairnstone NAS", `${g.version}  `, g.update_available ? h("span", { class: "pill info" }, `${t("update available")}: ${g.latest}`) : h("span", { class: "pill ok" }, t("up to date"))),
      row("Debian", g.debian), row("Kernel", g.kernel),
      row("Time", new Date(g.time * 1000).toLocaleString(), `  ·  ${g.timezone}  `, g.ntp ? h("span", { class: "pill ok" }, t("synchronised")) : h("span", { class: "pill warn" }, t("not synchronised"))),
      row("Uptime", fmtUptime(g.uptime), h("span", { class: "muted" }, `  ·  ${t("since")} ${new Date(g.boot * 1000).toLocaleString()}`))),
    ...sect("Network",
      n.nics.map((x) => row(x.name, ...(x.ipv4.length ? x.ipv4.flatMap((ip, i) => [i ? ", " : "", link(ip)]) : [h("span", { class: "muted" }, t("no address"))]),
        h("div", { class: "muted", style: "font-size:12px" }, [x.mac, x.up ? (x.speed ? `${x.speed >= 1000 ? x.speed / 1000 + " Gbit/s" : x.speed + " Mbit/s"}` : t("connected")) : t("not connected"),
          x.mtu !== 1500 ? `MTU ${x.mtu}` : "", ...x.ipv6].filter(Boolean).join("  ·  ")))),
      row("Public IP", pub),
      n.ddns.length ? row("Internet name (DDNS)", ...n.ddns.flatMap((x, i) => [i ? ", " : "", h("a", { href: `https://${x}${n.https_port === 443 ? "" : ":" + n.https_port}/`, target: "_blank", rel: "noopener" }, x)])) : null,
      row("Gateway", n.gateway || "-"), row("DNS servers", n.dns.join(", ") || "-"),
      row("Web interface ports", `HTTP ${n.http_port} · HTTPS ${n.https_port}`)),
    ...sect("Hardware",
      hw.vendor || hw.model ? row("Model", [hw.vendor, hw.model].filter(Boolean).join(" ")) : null,
      hw.board ? row("Mainboard", hw.board) : null, hw.bios ? row("BIOS", hw.bios) : null,
      row("CPU", `${hw.cpu} · ${hw.cores || "?"} ${t("cores")} / ${hw.threads} ${t("threads")}`),
      row("Memory", `${fmtBytes(hw.memory_used)} ${t("of")} ${fmtBytes(hw.memory_total)} ${t("in use")}${pct(hw.memory_used, hw.memory_total)}`),
      hw.swap_total ? row("Swap", `${fmtBytes(hw.swap_used)} ${t("of")} ${fmtBytes(hw.swap_total)}`) : null,
      row("Load average", hw.load.join("  ")),
      hw.temp != null ? row("Temperature", `${Math.round(hw.temp)} °C`) : null,
      row("Video transcoding", hw.video || t("CPU only (no video hardware found)"))),
    ...sect("Storage",
      d.storage.pools.length ? d.storage.pools.map((x) => row(x.label, `${fmtBytes(x.used)} ${t("of")} ${fmtBytes(x.total)}${pct(x.used, x.total)} · ${x.raid.toUpperCase()} · ${x.mount}  `,
        h("span", { class: "pill " + (x.status === "healthy" ? "ok" : x.status === "degraded" ? "bad" : "info") }, x.status))) : row("Storage pools", t("none yet")),
      row("Data drives", String(d.storage.drives)), d.storage.system_drive ? row("System drive", d.storage.system_drive) : null),
    ...sect("Services",
      row("Running", Object.entries(d.services).filter(([, on]) => on).map(([k]) => k).join(", ") || "-"),
      Object.keys(d.versions).length ? row("Versions", Object.entries(d.versions).map(([k, v]) => `${k} ${v}`).join("  ·  ")) : null));
}

async function cpGeneral(p, tab = "general") {
  const [g, tm] = await Promise.all([API.get("/api/setup/general"), API.get("/api/setup/time")]);
  const reload = (k) => { p.replaceChildren(); cpGeneral(p, k); };
  const box = (...c) => h("div", { class: "card", style: "max-width:760px;margin-bottom:14px;display:grid;gap:8px" }, ...c);
  const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);
  const sec = (title) => h("h3", { class: "pc-group", style: "margin:4px 0 0" }, t(title));

  const general = () => {
    const f = { hostname: g.hostname };
    return [box(sec("Server name"),
        h("div", { style: "display:flex;gap:8px" }, h("input", { value: f.hostname, style: "max-width:280px", oninput: (e) => (f.hostname = e.target.value.trim()) }),
          h("button", { class: "btn primary", onclick: async () => {
            const r = await act(() => API.put("/api/setup/general", { hostname: f.hostname, timezone: g.timezone, ntp: g.ntp }), t("Saved"));
            if (r?.restarting) { toast(t("Server name changed - reconnecting…")); await waitForServer(); }
          } }, t("Save"))),
        note(t("How the NAS shows up on the network: \\\\NAME in Windows, NAME.local on Macs and phones.")),
        h("div", { class: "muted" }, t("IP addresses") + ": ", h("span", { class: "mono", translate: "no" }, g.ips.filter((i) => i !== "127.0.0.1" && i !== "::1").join(", ")))),
      box(sec("Setup wizard"), note(t("Go through the first-time setup again: server name, time zone, administrator 2-step verification, HTTPS. Nothing is erased.")),
        h("div", {}, h("button", { class: "btn", onclick: runSetupWizard }, t("Run setup wizard again"))))];
  };

  const time = () => {
    const f = { timezone: tm.timezone, ntp: tm.ntp, server: tm.server, manual: "" };
    const offset = tm.now * 1000 - Date.now();
    const clock = h("b", { class: "mono" });
    const tick = () => { if (!clock.isConnected && clock.dataset.started) return; clock.dataset.started = "1"; clock.textContent = new Date(Date.now() + offset).toLocaleString(); setTimeout(tick, 1000); };
    tick();
    const manualBox = h("div");
    const drawManual = () => manualBox.replaceChildren(f.ntp ? null : h("label", {}, t("Date and time (in the NAS's time zone)"),
      h("input", { type: "datetime-local", style: "max-width:240px", onchange: (e) => (f.manual = e.target.value.replace("T", " ")) })));
    drawManual();
    const radio = (v, label) => h("label", { class: "check" }, h("input", { type: "radio", name: "ntpmode", checked: f.ntp === v, onchange: () => { f.ntp = v; drawManual(); } }), t(label));
    return [box(sec("Date & time"),
        h("div", {}, h("span", { class: "muted" }, t("Time on the NAS") + ": "), clock),
        h("label", {}, t("Time zone"), h("input", { list: "cp-tz", value: f.timezone, style: "max-width:320px", oninput: (e) => (f.timezone = e.target.value.trim()) }),
          h("datalist", { id: "cp-tz" }, tm.timezones.map((z) => h("option", { value: z })))),
        note(t("Date and time formats are chosen by each user (Personal settings > Display)."))),
      box(sec("Time setting"),
        radio(true, "Synchronize with a time server (NTP)"),
        h("div", { style: "margin-left:26px;display:grid;gap:6px" },
          h("label", {}, t("Time server (empty = Debian's servers)"), h("input", { value: f.server, list: "ntp-servers", placeholder: "time.google.com, pool.ntp.org, 10.1.1.1…", style: "max-width:320px",
            oninput: (e) => (f.server = e.target.value.trim()) }),
            h("datalist", { id: "ntp-servers" }, ["time.google.com", "time.cloudflare.com", "pool.ntp.org", "time.windows.com", "time.apple.com"].map((x) => h("option", { value: x })))),
          h("div", {}, h("span", { class: "muted" }, t("Status") + ": "), tm.ntp ? (tm.synced ? h("span", { class: "pill ok" }, t("Synchronized")) : h("span", { class: "pill warn" }, t("Not synchronized yet"))) : h("span", { class: "muted" }, t("off")),
            " ", h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/setup/time/sync"), t("Synchronizing")); setTimeout(() => reload("time"), 3000); } }, t("Update now")))),
        radio(false, "Set manually"), manualBox,
        h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/setup/time", f), t("Saved")); reload("time"); } }, t("Apply"))))];
  };

  const language = () => {
    const LN = [["auto", t("Browser language")], ["en", "English"], ["de", "Deutsch"], ["fr", "Français"], ["es", "Español"], ["nl", "Nederlands"]];
    let v = tm.language;
    return [box(sec("Display language"),
      note(t("The language of the sign-in page and for everyone who hasn't chosen their own (Personal settings > Display). \"Browser language\" follows each browser's setting.")),
      h("select", { style: "max-width:260px", onchange: (e) => (v = e.target.value) }, LN.map(([k, l]) => h("option", { value: k, selected: v === k, translate: k === "auto" ? null : "no" }, l))),
      h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/setup/language", { default: v }), t("Saved")); reload("language"); } }, t("Save"))),
      note(t("Notification emails are in English for now.")))];
  };

  const ntpService = () => [box(sec("NTP service"),
    note(t("Cameras, switches, PCs and VMs on your network can take their time from the NAS - useful when they can't reach the internet, and so recordings and logs line up. Only devices on local networks are answered (192.168.x.x, 10.x.x.x and the like).")),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: tm.serving, onchange: async (e) => {
      e.target.disabled = true;
      try { await act(() => API.put("/api/setup/ntp-service", { enabled: e.target.checked }), e.target.checked ? t("NTP service on") : t("NTP service off")); }
      finally { reload("ntp"); }
    } }), t("Let devices on the network synchronize their time with this NAS")),
    tm.serving ? note(t("Point devices at this NAS's address as their NTP server. If the firewall blocks unknown traffic, allow UDP port 123 from your network.")) : null,
    !tm.chrony ? note(t("The first time it is switched on, the NAS installs chrony (a time server) in place of its simpler time client - it takes a few seconds.")) : null)];

  const tabs = { general: [t("General"), general], time: [t("Time"), time], language: [t("Language"), language], ntp: [t("NTP Service"), ntpService] };
  const head = h("div", { class: "vmm-tabs" }), body = h("div");
  const show = (k) => {
    head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
    body.replaceChildren(...tabs[k][1]().filter(Boolean));
  };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  p.append(h("h2", {}, t("General")), head, body);
  show(tabs[tab] ? tab : "general");
}

async function cpSecurity(p, tab = "general") {
  const [s, tfa] = await Promise.all([API.get("/api/security"), API.get("/api/2fa/policy")]);
  const c = s.cert;
  let current = tab;
  const reload = (k) => { p.replaceChildren(); cpSecurity(p, k || current); };
  const box = (...x) => h("div", { class: "card", style: "max-width:760px;margin-bottom:14px;display:grid;gap:8px" }, ...x);
  const note = (...x) => h("div", { class: "muted", style: "font-size:12px" }, ...x);
  const sec = (title) => h("h3", { class: "pc-group", style: "margin:4px 0 0" }, t(title));
  const row = (k, v) => h("tr", {}, h("th", {}, t(k)), h("td", {}, v));
  const radio = (name, value, cur, label, help, on) => h("div", {},
    h("label", { class: "check" }, h("input", { type: "radio", name, checked: cur === value, onchange: () => on(value) }), h("b", {}, t(label))),
    help ? h("div", { class: "muted", style: "font-size:12px;margin-left:26px" }, t(help)) : null);

  const general = () => {
    const f = { idle: s.idle_logout_minutes };
    return [box(sec("HTTPS"),
        h("div", {}, `${t("Web interface")}: HTTP ${t("port")} ${s.http_port}, HTTPS ${t("port")} ${s.https_port}.`),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: s.https_redirect, onchange: async (e) => {
          await act(() => API.put("/api/security", { https_redirect: e.target.checked }), e.target.checked ? t("HTTP now redirects to HTTPS") : t("Redirect off"));
          if (e.target.checked && location.protocol === "http:") switchToHttps(false);
        } }), t("Redirect HTTP connections to HTTPS")),
        note(t("HTTP Strict Transport Security, the port numbers and a custom domain are in Login Portal."))),
      box(sec("Login settings"),
        h("label", {}, t("Sign out after this many minutes without using the page (0 = never)"),
          h("div", { style: "display:flex;gap:8px" }, h("input", { type: "number", min: 0, max: 1440, value: f.idle, style: "width:100px", oninput: (e) => (f.idle = +e.target.value || 0) }),
            h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/security", { idle_logout_minutes: f.idle }), t("Saved")); reload("general"); } }, t("Save")))),
        note(t("Counts mouse and keyboard activity in the browser; a page left open on a shared computer signs itself out. Sign-ins otherwise last 8 hours."))),
      box(sec("Security Advisor"), note(t("Checks your settings (passwords, 2-step, firewall, updates, open ports…) and tells you what to fix.")),
        h("div", {}, h("button", { class: "btn", onclick: () => openControl("advisor") }, t("Open Security Advisor"))))];
  };

  const account = () => {
    const mode = tfa.enforce_all ? "all" : tfa.enforce_admins ? "admins" : "off";
    const set = async (v) => {
      try { await act(() => API.put("/api/2fa/policy", { enforce_admins: v !== "off", enforce_all: v === "all" }), t("Saved")); }
      finally { reload("account"); }
    };
    return [box(sec("2-step verification"),
        radio("tfa", "off", mode, "Optional", "Each user decides (Personal settings > Security).", set),
        radio("tfa", "admins", mode, "Required for administrators", "Administrators set it up at their next sign-in before they can do anything else.", set),
        radio("tfa", "all", mode, "Required for everyone", "Every user sets it up at their next sign-in. File sharing (SMB) and app passwords are not affected.", set),
        note(t("A code from an authenticator app or a passkey (Face ID, Windows Hello, a security key) both count. A user who lost their phone: Users & Groups > Reset 2-step."))),
      box(sec("Account protection"),
        note(t("5 wrong passwords in 15 minutes lock that account and address for 15 minutes - always on. Blocking whole addresses after repeated failures is in Protection.")),
        h("div", {}, h("button", { class: "btn", onclick: () => openControl("users") }, t("Password rules: Users & Groups > Advanced"))))];
  };

  const certificate = () => {
    const certPem = h("textarea", { placeholder: "-----BEGIN CERTIFICATE-----\n… (certificate, then any intermediate certificates)" });
    const keyPem = h("textarea", { placeholder: "-----BEGIN PRIVATE KEY-----\n…" });
    const le = box(sec("Free certificate from Let's Encrypt"),
      note(t("A trusted certificate for your DDNS name or your own domain: browsers and phone apps connect without a warning. Free, renewed automatically every 2 months. Your router must forward port 80 to this NAS while it is issued and renewed.")),
      leBox(() => reload("cert")));
    const trusted = c.present && (c.kind === "letsencrypt" || c.kind === "uploaded");
    return [trusted ? null : le, box(sec("Certificate in use"),
        c.present ? h("table", {},
          row("Type", h("span", { class: "pill " + (c.kind === "uploaded" || c.kind === "letsencrypt" ? "ok" : "") }, c.kind)),
          row("Issued to", c.subject), row("Issued by", c.issuer),
          row("Expires", h("span", { class: c.days_left < 30 ? "err" : "" }, `${c.expires} (${c.days_left} ${t("days")})`)),
          row("Valid for", h("span", { class: "mono" }, c.san.join(", "))))
          : h("p", { class: "muted" }, t("No certificate yet.")),
        h("div", {}, h("button", { class: "btn", onclick: async () => {
          if (!confirm(t("Create a new self-signed certificate? The web server restarts and browsers will warn once more."))) return;
          await act(() => API.post("/api/security/cert/self-signed"), t("New certificate - reconnecting…"));
          await waitForServer(); reload("cert");
        } }, t("Create new self-signed certificate")))),

      trusted ? le : null,
      box(sec("Use your own certificate"),
        note(t("Paste PEM text, e.g. from Let's Encrypt (fullchain.pem + privkey.pem).")),
        h("div", { class: "form" }, h("label", {}, t("Certificate (+ intermediates)"), certPem), h("label", {}, t("Private key"), keyPem)),
        h("div", {}, h("button", { class: "btn primary", onclick: async () => {
          await act(() => API.post("/api/security/cert/upload", { cert: certPem.value, key: keyPem.value }), t("Certificate installed - reconnecting…"));
          await waitForServer(); reload("cert");
        } }, t("Install certificate"))))];
  };

  const advanced = () => {
    const setTls = async (v) => {
      const r = await act(() => API.put("/api/security", { tls_profile: v }), t("Saved"));
      if (r?.restarting) { toast(t("The web server restarts - reconnecting…")); await waitForServer(); }
      reload("advanced");
    };
    const bad = s.cpu.filter((x) => x.level === "bad");
    return [box(sec("TLS / SSL profile"), note(t("Which encryption the web interface accepts over HTTPS.")),
        radio("tls", "modern", s.tls_profile, "Modern", "TLS 1.3 only. The most secure; browsers from 2018 and later.", setTls),
        radio("tls", "intermediate", s.tls_profile, "Intermediate (recommended)", "TLS 1.2 and 1.3 with forward-secret ciphers. Works with every current browser and app.", setTls),
        radio("tls", "old", s.tls_profile, "Wide compatibility", "TLS 1.2 and 1.3 with every cipher OpenSSL still allows, for older devices. TLS 1.0/1.1 stay off: they are broken.", setTls)),
      box(sec("Spectre, Meltdown and other CPU flaws"),
        note(t("The Linux kernel protects against these by default (Synology makes it an option). What it reports for this processor:")),
        bad.length ? h("div", { class: "note warn" }, t("Some flaws are not mitigated - a BIOS/firmware update for the mainboard often adds the missing CPU microcode.")) : null,
        h("div", { class: "vmm-table" }, h("table", {}, [...s.cpu].sort((a, b) => /^not affected/i.test(a.state) - /^not affected/i.test(b.state)).map((x) => h("tr", {}, h("td", { style: "white-space:nowrap" }, x.name),
          h("td", {}, h("span", { class: "pill " + (x.level === "ok" ? "ok" : x.level === "bad" ? "bad" : "") }, x.level === "ok" ? (/^not affected/i.test(x.state) ? t("Not affected") : t("Protected")) : x.level === "bad" ? t("Vulnerable") : t("Info"))),
          h("td", { class: "muted", style: "font-size:12px" }, x.state))))))];
  };

  const fwBox = (part) => { const d = h("div"); cpFirewall(d, part); return d; };
  const tabs = {
    general: [t("Security"), general],
    account: [t("Account"), account],
    firewall: [t("Firewall"), () => [fwBox("rules")]],
    protection: [t("Protection"), () => [fwBox("protection")]],
    shield: [t("Ransomware Shield"), () => { const d = h("div"); cpShield(d); return [d]; }],
    cert: [t("Certificate"), certificate],
    advanced: [t("Advanced"), advanced],
  };
  const head = h("div", { class: "vmm-tabs" }), body = h("div");
  const show = (k) => {
    current = k;
    head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
    body.replaceChildren(...tabs[k][1]().filter(Boolean));
  };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  p.append(h("h2", {}, t("Security")), head, body);
  show(tabs[tab] ? tab : "general");
}

async function cpShield(p) {
  const r = await API.get("/api/shield");
  const reload = () => { p.replaceChildren(); cpShield(p); };
  const box = (...x) => h("div", { class: "card", style: "max-width:760px;margin-bottom:14px;display:grid;gap:8px" }, ...x);
  const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);
  const sec = (title) => h("h3", { class: "pc-group", style: "margin:4px 0 0" }, t(title));
  const ago = (ts) => { if (!ts) return t("not yet"); const m = Math.round((Date.now() / 1000 - ts) / 60); return m < 1 ? t("just now") : m < 60 ? `${m} ${t("min ago")}` : new Date(ts * 1000).toLocaleString(); };
  const f = { enabled: r.enabled, shares: [...r.shares], sensitivity: r.sensitivity, snap_minutes: r.snap_minutes, keep_hours: r.keep_hours,
    cut_off: r.cut_off, read_only: r.read_only, trusted: [...r.trusted] };
  const all = !f.shares.length;
  const chosen = new Set(all ? r.shares_info.filter((x) => !x.why_not).map((x) => x.name) : f.shares);

  const open = r.incidents.filter((i) => i.status === "open");
  const incCard = (i) => {
    const bad = (i.counts.rewritten || 0) + (i.counts.renamed || 0);
    const when = new Date(i.time * 1000).toLocaleString();
    const isOpen = i.status === "open";
    return h("div", { class: "shield-inc" + (isOpen ? " open" : "") },
      h("div", { class: "shield-inc-head" },
        h("span", { class: "shield-inc-icon" }, isOpen ? "⛔" : i.status === "false_alarm" ? "✓" : "🛡"),
        h("div", { style: "flex:1;min-width:0" },
          h("b", {}, `${t("Possible ransomware on")} `, h("span", { translate: "no" }, i.share)),
          h("div", { class: "muted", style: "font-size:12px" }, when, " · ",
            `${bad} ${t("files scrambled")}`, i.counts.note ? ` · ${i.counts.note} ${t("ransom note(s)")}` : "",
            i.writers.length ? [" · ", t("by"), " ", h("span", { translate: "no" }, i.writers.map((w) => `${w.ip} (${w.user})`).join(", "))] : "")),
        h("span", { class: "pill " + (isOpen ? "bad" : i.status === "false_alarm" ? "" : "ok") },
          isOpen ? t("Blocked") : i.status === "false_alarm" ? t("False alarm") : t("Resolved"))),
      h("ul", { class: "shield-actions" }, i.actions.map((a) => h("li", {}, a)), i.restored_at ? null : null),
      i.examples.length ? h("details", {}, h("summary", { class: "muted", style: "font-size:12px;cursor:pointer" }, t("Files it noticed")),
        h("div", { class: "shield-files" }, i.examples.map((x) => h("div", {}, h("span", { class: "pill " + (x.kind === "note" ? "warn" : "bad") },
          { rewritten: t("scrambled"), renamed: t("renamed"), note: t("ransom note") }[x.kind]), " ", h("code", { translate: "no" }, x.path))))) : null,
      isOpen ? h("div", { class: "toolbar", style: "margin:0;flex-wrap:wrap" },
        i.snapshot && !i.restored_at ? h("button", { class: "btn primary", onclick: async () => {
          if (!confirm(`${t("Put the whole shared folder back as it was at")} ${new Date(i.snapshot.replace(/^@GMT-(\d+)\.(\d+)\.(\d+)-(\d+)\.(\d+)\.(\d+)$/, "$1-$2-$3T$4:$5:$6Z")).toLocaleString()}?\n\n${t("Changes made since then are replaced - a snapshot of the folder as it is now is kept first, so nothing is lost.")}`)) return;
          await act(() => API.post(`/api/shield/incidents/${i.id}/restore`), t("Folder put back")); reload(); } }, "↶ " + t("Put the folder back")) : null,
        h("button", { class: "btn", onclick: async () => {
          if (!confirm(t("Lift the block? Do this once the computer is clean (or disconnected).")) ) return;
          await act(() => API.post(`/api/shield/incidents/${i.id}/release`), t("Block lifted")); reload(); } }, t("Lift the block")),
        h("button", { class: "btn", onclick: async () => {
          await act(() => API.post(`/api/shield/incidents/${i.id}/dismiss`), t("Marked as a false alarm")); reload(); } }, t("It was me - false alarm"))) : null);
  };

  const status = box(
    h("div", { class: "shield-hero" + (f.enabled ? (open.length ? " alarm" : " on") : "") },
      h("div", { class: "shield-badge" }, open.length ? "⛔" : "🛡"),
      h("div", {},
        h("div", { style: "font-size:17px;font-weight:600" }, !f.enabled ? t("The shield is off") : open.length ? t("The shield stopped an attack") : t("Watching your shared folders")),
        h("div", { class: "muted", style: "font-size:13px" }, !f.enabled
          ? t("Switch it on to notice a computer scrambling your files, stop it and get the files back.")
          : open.length ? t("Look at what happened below, put the folder back, then lift the block once the computer is clean.")
          : `${r.shares_info.filter((x) => x.watched).length} ${t("folders watched")} · ${t("looks every minute")}`))),
    note(t("Ransomware on a PC encrypts everything it can reach - including the NAS's shared folders. Every minute the shield looks at the files written since its last look: documents, pictures and archives turning into scrambled data, files renamed to a new extension, ransom notes. New files, backups, videos and VM disks don't set it off. When it sees an attack it locks the last clean snapshot, cuts off the computer that's writing, and alerts you.")));

  const settings = box(sec("Settings"),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), h("b", {}, t("Switch the Ransomware Shield on"))),
    h("b", {}, t("Shared folders to watch")),
    h("div", { class: "shield-shares" }, r.shares_info.map((x) => h("label", { class: "check" + (x.why_not ? " muted" : ""), title: x.why_not || "" },
      h("input", { type: "checkbox", disabled: !!x.why_not, checked: !x.why_not && chosen.has(x.name), onchange: (e) => { e.target.checked ? chosen.add(x.name) : chosen.delete(x.name); } }),
      h("span", { translate: "no" }, x.name),
      x.why_not ? h("span", { style: "font-size:11px" }, ` (${t(x.why_not)})`) : x.watched ? h("span", { class: "muted", style: "font-size:11px" }, ` · ${t("clean copy")} ${ago(x.last_snapshot)}`) : null))),
    h("label", {}, t("Sensitivity"), h("select", { onchange: (e) => (f.sensitivity = e.target.value) },
      [["high", t("High - acts after 10 scrambled files")], ["normal", t("Normal - after 25 (recommended)")], ["low", t("Low - after 60 (folders where programs rewrite many files)")]]
        .map(([v, l]) => h("option", { value: v, selected: f.sensitivity === v }, l)))),
    h("div", { style: "display:flex;gap:12px;flex-wrap:wrap" },
      h("label", {}, t("Clean copy every (minutes)"), h("input", { type: "number", min: 5, max: 120, value: f.snap_minutes, style: "width:90px", oninput: (e) => (f.snap_minutes = +e.target.value) })),
      h("label", {}, t("Keep clean copies for (hours)"), h("input", { type: "number", min: 1, max: 48, value: f.keep_hours, style: "width:90px", oninput: (e) => (f.keep_hours = +e.target.value) }))),
    note(t("Clean copies are Btrfs snapshots: they take no space until files change, and only while the folder is being written to. They don't count against the folder's own snapshot schedule.")),
    h("b", {}, t("When it sees an attack")),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.cut_off, onchange: (e) => (f.cut_off = e.target.checked) }), t("Cut off the computer writing (close its connection, refuse its address and account on every shared folder)")),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.read_only, onchange: (e) => (f.read_only = e.target.checked) }), t("If that computer can't be told, make the folder read-only")),
    h("label", {}, t("Never cut off these addresses (e.g. a backup server), comma-separated"),
      h("input", { value: f.trusted.join(", "), placeholder: "192.168.1.5", oninput: (e) => (f.trusted = e.target.value.split(/[ ,]+/).filter(Boolean)) })),
    note(t("Alerts go to everyone set up in Control Panel > Notifications - set up at least one way to reach you.")),
    h("div", {}, h("button", { class: "btn primary", onclick: async () => {
      const pick = r.shares_info.filter((x) => !x.why_not).map((x) => x.name);
      f.shares = pick.every((n) => chosen.has(n)) ? [] : [...chosen];
      await act(() => API.put("/api/shield", f), t("Saved")); reload(); } }, t("Save"))));

  const hist = r.incidents.length ? box(sec("What the shield has seen"), ...r.incidents.map(incCard)) : null;
  p.append(status, ...(open.length ? [hist, settings] : [settings, hist]));
}

async function cpNotify(p) {
  const [cfg, alerts] = await Promise.all([API.get("/api/health/smtp"), API.get("/api/health/alerts")]);
  const f = { ...cfg, password: null };
  const inp = (label, key, attrs = {}) => h("label", {}, label, h("input", { value: f[key] ?? "", oninput: (e) => (f[key] = attrs.type === "number" ? +e.target.value : e.target.value), ...attrs }));
  const save = () => API.put("/api/health/smtp", f);
  p.append(h("h2", {}, "Notifications"),
    h("div", { class: "note" }, "Get an email when a drive fails, a pool is degraded or a volume fills up. ",
      "For Gmail or Outlook use an ", h("b", {}, "app password"), " (smtp.gmail.com / smtp.office365.com, port 587, STARTTLS)."),
    h("div", { class: "form", style: "margin-top:12px" },
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), "Send email notifications"),
      inp("Send to (comma-separated)", "to", { placeholder: "you@example.com" }),
      inp("SMTP server", "host", { placeholder: "smtp.gmail.com" }),
      h("div", { style: "display:flex;gap:10px" },
        inp("Port", "port", { type: "number", style: "width:100px" }),
        h("label", {}, "Security", h("select", { onchange: (e) => (f.security = e.target.value) },
          [["starttls", "STARTTLS"], ["ssl", "SSL/TLS"], ["none", "None"]].map(([v, l]) => h("option", { value: v, selected: f.security === v }, l))))),
      inp("Username", "username", { autocomplete: "off" }),
      h("label", {}, "Password", h("input", { type: "password", autocomplete: "new-password", placeholder: cfg.has_password ? "(unchanged)" : "", oninput: (e) => (f.password = e.target.value) })),
      inp("From address (optional)", "sender"),
      h("div", { class: "toolbar" },
        h("button", { class: "btn primary", onclick: () => act(save, "Saved") }, "Save"),
        h("button", { class: "btn", onclick: async () => { await save(); await act(() => API.post("/api/health/smtp/test"), "Test email sent"); } }, "Save & send test email"))),
    await pushServices(() => { p.replaceChildren(); cpNotify(p); }),
    h("h3", { class: "pc-group", style: "margin-top:22px" }, "Recent alerts"),
    alerts.length ? h("table", {}, alerts.slice(0, 30).map((a) => h("tr", {},
      h("td", { class: "muted", style: "white-space:nowrap" }, new Date(a.time * 1000).toLocaleString()),
      h("td", {}, h("span", { class: "pill " + (a.level === "critical" ? "bad" : a.level === "warning" ? "warn" : "ok") }, a.event === "resolved" ? "resolved" : a.level)),
      h("td", {}, h("b", {}, a.title), h("div", { class: "muted" }, a.detail || "")))))
      : h("p", { class: "muted" }, "No alerts so far."));
}

// Phone notifications: ntfy, Telegram, Discord, Pushover (backend notify.py)
const PUSH_HELP = {
  ntfy: "Install the ntfy app, subscribe to a topic name that is hard to guess (anyone who knows it can read it). Your own ntfy server works too.",
  telegram: "In Telegram, create a bot with @BotFather (you get the token), send your bot a message, then get your chat ID from @userinfobot.",
  discord: "Discord channel → Edit channel → Integrations → Webhooks → New webhook → Copy webhook URL.",
  pushover: "pushover.net → Create an application (API token); your user key is on the dashboard.",
  gotify: "Your Gotify server → Apps → Create application, then copy its token.",
  webhook: "Any address that accepts a POST: a Home Assistant automation webhook, n8n, Node-RED, your own script - or Slack, Mattermost, Rocket.Chat and Google Chat incoming webhooks (format: Slack).",
  sms: "twilio.com → Console: Account SID and Auth Token; 'From' is your Twilio phone number. Texts cost money - send critical alerts only.",
};
async function pushServices(reload) {
  const { types, channels } = await API.get("/api/notify");
  const levelName = { info: "Everything", warning: "Warnings and critical", critical: "Critical only" };
  const edit = (c) => {
    const f = c ? { ...c } : { type: "ntfy", name: "", enabled: true, min_level: "warning", server: "https://ntfy.sh", topic: "" };
    if (f.type === "gotify" && f.server === "https://ntfy.sh") f.server = "";
    const body = h("div", { class: "form" });
    const inp = (label, key, attrs = {}) => h("label", {}, label, h("input", { value: f[key] ?? "", oninput: (e) => (f[key] = e.target.value.trim()), ...attrs }));
    const secret = (label, key) => inp(label, key, { type: "password", autocomplete: "new-password", value: "", placeholder: c && c["has_" + key] ? t("(unchanged)") : "" });
    const draw = () => body.replaceChildren(
      c ? null : h("label", {}, "Service", h("select", { onchange: (e) => { f.type = e.target.value; draw(); } },
        Object.entries(types).map(([k, l]) => h("option", { value: k, selected: f.type === k }, l)))),
      h("div", { class: "muted", style: "font-size:12px" }, PUSH_HELP[f.type]),
      inp("Name (optional)", "name", { placeholder: types[f.type] }),
      ...(f.type === "ntfy" ? [inp("Server", "server"), inp("Topic", "topic", { placeholder: "nas-" + Math.random().toString(36).slice(2, 10) }), secret("Access token (only for protected topics)", "token")]
        : f.type === "telegram" ? [secret("Bot token", "bot_token"), inp("Chat ID", "chat_id")]
        : f.type === "discord" ? [secret("Webhook URL", "webhook_url")]
        : f.type === "gotify" ? [inp("Server", "server", { placeholder: "https://gotify.example.com" }), secret("Application token", "app_token")]
        : f.type === "webhook" ? [secret("Address (URL)", "url"),
          h("label", {}, "Format", h("select", { onchange: (e) => (f.format = e.target.value) },
            [["json", t("JSON (Home Assistant, n8n, scripts)")], ["slack", t("Slack-compatible (Slack, Mattermost, Rocket.Chat, Google Chat)")]].map(([k, l]) => h("option", { value: k, selected: (f.format || "json") === k }, l)))),
          secret("Signing secret (optional - sent as an HMAC-SHA256 signature header)", "secret")]
        : f.type === "sms" ? [inp("Account SID", "account_sid", { placeholder: "AC…" }), secret("Auth token", "auth_token"),
          inp("From (your Twilio number)", "from_number", { placeholder: "+14155550123" }), inp("To (your mobile)", "to_number", { placeholder: "+14155550123" })]
        : [secret("Application API token", "app_token"), secret("User key", "user_key")]),
      h("label", {}, "Send", h("select", { onchange: (e) => (f.min_level = e.target.value) },
        Object.entries(levelName).map(([k, l]) => h("option", { value: k, selected: f.min_level === k }, l)))));
    draw();
    const close = modal(c ? t("Edit") + " " + (c.name || types[c.type]) : "Add a phone notification service", body, [
      ["Cancel", null, ""],
      ["Save & send test", async () => {
        if (f.type === "ntfy" && !f.topic) f.topic = body.querySelector("input[placeholder^='nas-']")?.placeholder || "";
        const saved = await act(() => API.post("/api/notify", f), "Saved");
        if (!saved) return;
        close();
        await act(() => API.post(`/api/notify/${saved.id}/test`), "Test notification sent");
        reload();
      }, "primary"]]);
  };
  return h("div", { style: "margin-top:22px" },
    await appDevices(),
    h("h3", { class: "pc-group" }, "Phone notifications"),
    h("div", { class: "muted", style: "font-size:12px;margin-bottom:8px" }, "Get alerts on your phone or in a chat as well: drive failures, degraded pools, full volumes, failed backups, power events."),
    channels.length ? h("table", {}, channels.map((c) => h("tr", {},
      h("td", {}, h("b", {}, c.name || types[c.type]), h("div", { class: "muted" }, types[c.type] + (c.type === "ntfy" ? ` · ${c.topic}` : ""))),
      h("td", {}, h("span", { class: "pill " + (c.enabled ? "ok" : "") }, c.enabled ? levelName[c.min_level] : t("Off"))),
      h("td", { style: "white-space:nowrap" },
        h("button", { class: "btn", onclick: () => act(() => API.post(`/api/notify/${c.id}/test`), "Test notification sent") }, "Test"),
        h("button", { class: "btn", onclick: () => edit(c) }, "Edit"),
        h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/notify", { ...c, enabled: !c.enabled }), c.enabled ? "Paused" : "Resumed"); reload(); } }, c.enabled ? "Pause" : "Resume"),
        h("button", { class: "btn", onclick: async () => { if (confirm(t("Remove this service?"))) { await act(() => API.del(`/api/notify/${c.id}`), "Removed"); reload(); } } }, "Remove")))))
      : h("p", { class: "muted" }, "No phone notifications yet."),
    h("button", { class: "btn", onclick: () => edit(null) }, "+ Add service"),
    await digestBox());
}

// Fan control (backend fans.py): find the fan headers (only when asked), then BIOS / Quiet / Cool / Full speed
async function fanBox(box, card) {
  let d;
  try { d = await API.get("/api/hardware/fans"); } catch (e) { return box.replaceChildren(); }
  const NAME = { bios: t("BIOS"), quiet: t("Quiet"), cool: t("Cool"), full: t("Full speed") };
  const DESC = { bios: t("The mainboard decides, as before."), quiet: t("Slow while the drives stay below 40 °C; speeds up from there."),
    cool: t("Keeps the drives cooler, at the cost of some noise."), full: t("Every fan at 100 %.") };
  const ctl = d.headers.filter((x) => x.controls?.length);
  const st = d.state || {};
  const pct = (hid) => st.headers?.[hid]?.pct;
  const redraw = () => fanBox(box, card);
  const chart = (mode) => {                             // (the curve, drives and processor, as a small picture)
    if (mode === "bios" || mode === "full") return null;
    const W = 260, H = 90, x = (t) => ((t - 20) / 75) * W, y = (p) => H - (p / 100) * H;
    const line = (pts) => [[20, pts[0][1]], ...pts, [95, pts[pts.length - 1][1]]].map(([a, b], i) => `${i ? "L" : "M"}${x(a).toFixed(1)},${y(b).toFixed(1)}`).join(" ");
    const svg = `<svg viewBox="-40 -8 ${W + 48} ${H + 26}" width="${W + 48}" height="${H + 24}" role="img">
      <g stroke="var(--line)" stroke-width="1">${[0, 50, 100].map((p) => `<line x1="0" x2="${W}" y1="${y(p)}" y2="${y(p)}"/>`).join("")}</g>
      <g fill="var(--muted)" font-size="10">${[0, 50, 100].map((p) => `<text x="-6" y="${y(p) + 3}" text-anchor="end">${p}%</text>`).join("")}
      ${[30, 50, 70, 90].map((c) => `<text x="${x(c)}" y="${H + 14}" text-anchor="middle">${c}°</text>`).join("")}</g>
      <path d="${line(d.presets[mode].drive)}" fill="none" stroke="#38bdd0" stroke-width="2"/>
      <path d="${line(d.presets[mode].cpu)}" fill="none" stroke="#f0a35e" stroke-width="2" stroke-dasharray="4 3"/></svg>`;
    const el = h("div", { class: "fan-chart" });
    el.innerHTML = svg;
    return h("div", { style: "display:flex;gap:14px;align-items:center;flex-wrap:wrap" }, el,
      h("div", { class: "muted", style: "font-size:12px;display:grid;gap:4px" },
        h("span", {}, h("b", { style: "color:#38bdd0" }, "━ "), t("by the hottest hard drive")),
        h("span", {}, h("b", { style: "color:#f0a35e" }, "┅ "), t("by the processor")),
        h("span", {}, t("The faster of the two wins.")),
        h("span", {}, `${t("Always full speed at")} ${d.emergency.drive} °C (${t("drives")}) / ${d.emergency.cpu} °C (${t("processor")})`)));
  };
  const probing = d.probe.running;
  box.replaceChildren(card(h("b", {}, t("Fan speed")),
    h("div", { class: "muted", style: "font-size:12px" }, t("Let the NAS set the fans from the drives' and processor's temperature - quiet when idle. Nothing changes until you switch it on here; BIOS gives the fans back to the mainboard.")),
    !d.headers.length ? h("div", { class: "note" }, t("This machine doesn't offer fan control to the system (no fan headers found). Many mainboards only allow it in the BIOS; server boards with IPMI aren't supported yet."),
      h("div", { style: "margin-top:8px" }, findFans(() => fanBox(box, card))))
    : probing ? h("div", { class: "note" }, `${t("Testing the fans")}… ${d.probe.done} / ${d.probe.total} - ${t("they'll speed up and slow down for a minute.")}`)
    : !d.probed ? h("div", { style: "display:grid;gap:8px" },
        h("div", {}, `${d.headers.length} ${t("fan header(s) found.")} ` + t("First find out which fans they control: each is run at full speed and at 40 % for a few seconds, then put back.")),
        h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/hardware/fans/probe"), "Testing the fans"); poll(); } }, "🔍 " + t("Find my fans"))))
    : h("div", { style: "display:grid;gap:10px" },
        ctl.length ? h("table", {}, ctl.map((x) => h("tr", {},
          h("td", {}, h("b", { translate: "no" }, x.label || x.id), h("div", { class: "muted mono", style: "font-size:11px" }, x.id)),
          h("td", {}, x.controls.map((f) => h("span", { class: "pill", style: "margin-right:4px" }, `${d.fans[f] ?? "?"} RPM`))),
          h("td", { class: "muted" }, pct(x.id) != null ? `${pct(x.id)} %` : ""),
          h("td", { class: "muted", style: "font-size:12px" }, `${t("min.")} ${x.min_user || x.min_pct} %`))))
          : h("div", { class: "note warn" }, t("None of the fan headers changed a fan's speed - this mainboard keeps fan control to itself. Look in the BIOS for a quieter fan profile.")),
        ctl.length ? h("div", {}, h("div", { class: "seg" }, d.modes.map((m) => h("button", { class: d.mode === m ? "on" : "", title: DESC[m],
          onclick: async () => { await act(() => API.put("/api/hardware/fans", { mode: m }), NAME[m]); redraw(); } }, NAME[m])))) : null,
        ctl.length ? h("div", { class: "muted", style: "font-size:12px" }, DESC[d.mode]) : null,
        st.why && d.mode !== "bios" ? h("div", { style: "font-size:13px" }, `${t("Now")}: ${st.want} % · ${st.why}`) : null,
        ctl.length ? chart(d.mode) : null,
        h("div", {}, h("button", { class: "btn small", disabled: d.mode !== "bios", title: d.mode !== "bios" ? t("Switch to BIOS first") : "",
          onclick: async () => { await act(() => API.post("/api/hardware/fans/probe"), "Testing the fans"); poll(); } }, t("Test the fans again"))))));
  function poll() { setTimeout(async () => { if (!box.isConnected) return; await redraw(); const x = await API.get("/api/hardware/fans"); if (x.probe.running) poll(); }, 2000); }
  if (probing) poll();
}

// The app on this phone / computer: install it, and get alerts by Web Push while it's closed (backend webpush.py, sw.js)
async function appDevices() {
  const box = h("div", { style: "margin-bottom:22px" });
  const levelName = { info: t("Everything"), warning: t("Warnings and critical"), critical: t("Critical only") };
  const ua = navigator.userAgent;
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  const can = window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const guess = () => {
    const dev = /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) || (ios && /Macintosh/.test(ua)) ? "iPad" : /Android/.test(ua) ? "Android"
      : /Windows/.test(ua) ? "Windows" : /Macintosh/.test(ua) ? "Mac" : /Linux/.test(ua) ? "Linux" : t("This device");
    const br = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "";
    return br ? `${dev} · ${br}` : dev;
  };
  const b64 = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (s.length % 4)) % 4)), (c) => c.charCodeAt(0));
  let myId = "";
  try { myId = localStorage.getItem("cyn-push-id") || ""; } catch {}
  const draw = async () => {
    const d = await API.get("/api/push");
    let mine = null;
    if (can) {
      try { const reg = await navigator.serviceWorker.getRegistration("/"); mine = reg && (await reg.pushManager.getSubscription()); } catch {}
    }
    const here = mine && d.devices.some((x) => x.id === myId);
    let why = "";
    if (!window.isSecureContext) why = t("Alerts on this device need the secure address (https://) - open the NAS with https and a certificate this device trusts (Let's Encrypt in Control Panel > Security, or your Tailscale name).");
    else if (ios && !standalone) why = t("On iPhone and iPad, add the NAS to your Home Screen first (Share > Add to Home Screen), then open it from there and turn alerts on.");
    else if (!can) why = t("This browser can't receive alerts while closed.");
    else if (!d.public_key) why = t("The NAS is missing a component for this (python3-cryptography) - update Cairnstone NAS.");
    box.replaceChildren(
      h("h3", { class: "pc-group" }, t("The app on your phone and computer")),
      h("div", { class: "muted", style: "font-size:12px;margin-bottom:8px" },
        t("Install this web interface as an app and get the NAS's alerts as notifications - no other app or service needed. Messages are encrypted for each device.")),
      h("div", { class: "toolbar", style: "margin:0 0 10px;flex-wrap:wrap" },
        window.cynInstall ? h("button", { class: "btn", onclick: async () => { window.cynInstall.prompt(); await window.cynInstall.userChoice; window.cynInstall = null; draw(); } }, "⬇ " + t("Install the app")) : null,
        why ? h("div", { class: "note warn", style: "margin:0" }, why)
          : here ? h("span", { class: "pill ok" }, "✓ " + t("Alerts are on for this device"))
          : h("button", { class: "btn primary", onclick: on }, "🔔 " + t("Get alerts on this device"))),
      d.devices.length ? h("table", {}, d.devices.map((x) => h("tr", {},
        h("td", {}, h("b", {}, x.name), x.id === myId && here ? h("span", { class: "pill info", style: "margin-left:6px" }, t("this device")) : null,
          h("div", { class: "muted" }, `${x.service} · ${t("since")} ${new Date(x.created * 1000).toLocaleDateString()}`)),
        h("td", {}, h("select", { onchange: (e) => act(() => API.put(`/api/push/${x.id}`, { min_level: e.target.value }), "Saved") },
          Object.entries(levelName).map(([k, l]) => h("option", { value: k, selected: x.min_level === k }, l)))),
        h("td", { style: "white-space:nowrap" },
          h("button", { class: "btn", onclick: () => act(() => API.post(`/api/push/${x.id}/test`), "Test notification sent") }, t("Test")),
          h("button", { class: "btn", onclick: async () => {
            await act(() => API.del(`/api/push/${x.id}`), "Removed");
            if (x.id === myId && mine) { try { await mine.unsubscribe(); } catch {} }
            draw();
          } }, t("Remove")))))) : null);
  };
  async function on() {
    try {
      if ((await Notification.requestPermission()) !== "granted") return toast(t("Notifications are blocked for this site - allow them in the browser's site settings."));
      const reg = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
      await navigator.serviceWorker.ready;
      const { public_key } = await API.get("/api/push");
      let sub = await reg.pushManager.getSubscription();
      if (sub) await sub.unsubscribe();                      // (a fresh one, bound to this NAS's key)
      sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64(public_key) });
      const j = sub.toJSON();
      const r = await act(() => API.post("/api/push", { endpoint: j.endpoint, keys: j.keys, name: guess(), min_level: "warning" }), "Alerts are on for this device");
      if (!r) return;
      myId = r.id;
      try { localStorage.setItem("cyn-push-id", r.id); } catch {}
      await API.post(`/api/push/${r.id}/test`).catch(() => {});
      draw();
    } catch (e) { toast(t("Couldn't turn alerts on") + ": " + e.message); }
  }
  await draw();
  return box;
}

// Status report: a daily/weekly summary by email (backend digest.py)
async function digestBox() {
  const d = await API.get("/api/notify/digest");
  const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  const box = h("div", { style: "margin-top:22px" });
  const draw = () => box.replaceChildren(
    h("h3", { class: "pc-group" }, "Status report"),
    h("div", { class: "muted", style: "font-size:12px;margin-bottom:8px" }, "A summary of how the NAS is doing - health, pools, drives, backups, Cloud Sync, antivirus, updates and the alerts since the last report - sent by email."),
    h("div", { class: "toolbar", style: "margin:0;flex-wrap:wrap" },
      h("select", { onchange: (e) => { d.frequency = e.target.value; draw(); } }, [["off", "Off"], ["daily", "Every day"], ["weekly", "Every week"]].map(([k, l]) => h("option", { value: k, selected: d.frequency === k }, l))),
      d.frequency === "weekly" ? h("select", { onchange: (e) => (d.day = +e.target.value) }, DAYS.map((x, i) => h("option", { value: i, selected: d.day === i }, x))) : null,
      d.frequency !== "off" ? h("input", { type: "time", value: d.time, onchange: (e) => (d.time = e.target.value) }) : null),
    h("label", { class: "check", style: "margin-top:8px" }, h("input", { type: "checkbox", checked: d.push, onchange: (e) => (d.push = e.target.checked) }),
      t("Also send a one-line summary to the services above")),
    h("div", { class: "toolbar" },
      h("button", { class: "btn primary", onclick: () => act(() => API.put("/api/notify/digest", d), "Saved") }, "Save"),
      h("button", { class: "btn", onclick: async () => {
        const r = await API.get("/api/notify/digest/preview");
        modal(r.subject, h("pre", { class: "mono", style: "max-height:60vh;overflow:auto;font-size:12px;white-space:pre-wrap" }, r.body));
      } }, "Preview"),
      h("button", { class: "btn", onclick: async () => {
        const r = await act(() => API.post("/api/notify/digest/send"));
        if (r) toast(r.errors?.length ? `${t("Sent by")} ${r.sent.join(", ")} - ${r.errors.join("; ")}` : t("Report sent"));
      } }, "Send now")));
  draw();
  return box;
}

async function cpUps(p) {
  const { config: cfg, status: st } = await API.get("/api/ups");
  const f = { ...cfg };
  const reload = () => { p.replaceChildren(); cpUps(p); };
  const box = h("div", { class: "form" });
  const mins = (s) => (s == null ? "?" : `${Math.round(s / 60)} min`);

  const statusCard = !st.enabled ? null : st.connected
    ? h("div", { class: "card", style: "max-width:560px;margin-bottom:16px" },
        h("div", {}, h("b", {}, st.model || "UPS"), " ", h("span", { class: "pill " + (st.on_battery || st.low_battery ? "bad" : st.replace_battery ? "warn" : "ok") }, st.status)),
        st.charge != null ? h("div", {}, h("div", { class: "bar" }, h("div", { style: `width:${st.charge}%;background:${st.charge < 30 ? "var(--bad)" : "var(--ok)"}` })),
          h("div", { class: "muted" }, `Battery ${st.charge}% · runtime ${mins(st.runtime)}` + (st.load != null ? ` · load ${st.load}%` : ""))) : null,
        st.input_voltage != null ? h("div", { class: "muted" }, `Input ${st.input_voltage} V` + (st.output_voltage != null ? ` · output ${st.output_voltage} V` : "")) : null,
        h("div", { class: "muted mono" }, st.target + (st.serial ? ` · serial ${st.serial}` : "")))
    : h("div", { class: "note warn", style: "max-width:560px;margin-bottom:16px" }, "Can't reach the UPS: " + [].concat(st.error).join(" "));

  async function draw() {
    const parts = [
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => { f.enabled = e.target.checked; draw(); } }), "Enable UPS support"),
    ];
    if (f.enabled) {
      parts.push(h("label", {}, "UPS type", h("select", { onchange: (e) => { f.mode = e.target.value; draw(); } },
        [["usb", "USB UPS (connected to this NAS)"], ["snmp", "SNMP UPS (network card)"], ["network", "UPS server on the network (another Cairnstone NAS or Synology NAS)"]]
          .map(([v, l]) => h("option", { value: v, selected: f.mode === v }, l)))));
      if (f.mode === "usb") {
        const found = h("div", { class: "muted" });
        parts.push(h("div", {}, h("button", { class: "btn", onclick: async () => {
          found.textContent = "Looking for USB UPS devices…";
          const r = await API.get("/api/ups/detect");
          found.textContent = r.length ? "Found: " + r.map((u) => `${u.vendor || ""} ${u.product || ""} (${u.driver})`.trim()).join("; ") : "No USB UPS found. Check the cable (a USB data cable, not just power).";
        } }, "Detect USB UPS"), found));
      } else if (f.mode === "snmp") {
        parts.push(h("label", {}, "UPS IP address", h("input", { value: f.snmp_host, oninput: (e) => (f.snmp_host = e.target.value.trim()) })),
          h("label", {}, "SNMP community", h("input", { value: f.snmp_community, oninput: (e) => (f.snmp_community = e.target.value.trim()) })));
      } else {
        parts.push(h("label", {}, "UPS server IP address", h("input", { value: f.server_host, placeholder: "192.168.1.10", oninput: (e) => (f.server_host = e.target.value.trim()) })),
          h("details", {}, h("summary", { class: "muted" }, "Advanced (UPS name, login)"),
            h("div", { class: "form", style: "margin-top:8px" },
              h("label", {}, "UPS name", h("input", { value: f.server_ups, oninput: (e) => (f.server_ups = e.target.value.trim()) })),
              h("label", {}, "User", h("input", { value: f.server_user, oninput: (e) => (f.server_user = e.target.value.trim()) })),
              h("label", {}, "Password", h("input", { value: f.server_password, oninput: (e) => (f.server_password = e.target.value.trim()) })),
              h("div", { class: "muted" }, "Synology NAS servers use ups / monuser / secret (the defaults)."))));
      }
      parts.push(h("h3", { class: "pc-group" }, "When the power fails"),
        h("label", { class: "check" }, h("input", { type: "radio", name: "ups-sd", checked: f.shutdown === "timer", onchange: () => { f.shutdown = "timer"; draw(); } }),
          "Shut down safely after ", h("input", { type: "number", min: 1, max: 240, value: f.shutdown_minutes, style: "width:70px", disabled: f.shutdown !== "timer",
            oninput: (e) => (f.shutdown_minutes = +e.target.value) }), " minutes on battery"),
        h("label", { class: "check" }, h("input", { type: "radio", name: "ups-sd", checked: f.shutdown === "lowbatt", onchange: () => { f.shutdown = "lowbatt"; draw(); } }),
          "Run on battery until the UPS reports low battery, then shut down"));
      if (f.mode !== "network") {
        parts.push(h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.ups_poweroff, onchange: (e) => (f.ups_poweroff = e.target.checked) }),
            "Turn the UPS off after the NAS has shut down (so everything restarts cleanly when power returns)"),
          h("h3", { class: "pc-group" }, "UPS server"),
          h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.serve, onchange: (e) => (f.serve = e.target.checked) }),
            "Let other devices on the network use this UPS (e.g. another NAS or a Synology - they connect to this NAS's IP)"));
      }
    }
    parts.push(h("div", { class: "toolbar" },
      h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/ups", f), "UPS settings applied"); reload(); } }, "Apply"),
      st.enabled ? h("button", { class: "btn", onclick: reload }, "Refresh status") : null));
    box.replaceChildren(...parts);
  }
  p.append(h("div", { class: "muted", style: "margin-bottom:10px" }, t("A UPS keeps the NAS running through short power cuts and shuts it down cleanly before the battery runs out - no damaged volumes. Connect it by USB, or use another NAS or server that has one (network UPS).")), statusCard, box);
  draw();
}

// TrueCrypt / VeraCrypt: the open dialog (File Station uses it too) - src {path} for a container file, {device} for a drive
function tcryptOpenDialog(src, label, done) {
  const pw = h("input", { type: "password", autocomplete: "off" });
  const kf = h("input", { placeholder: t("optional - e.g. Documents/keys/mykey.jpg") });
  const pim = h("input", { type: "number", min: 1, placeholder: t("optional") });
  const hidden = h("input", { type: "checkbox" }), system = h("input", { type: "checkbox" }), writable = h("input", { type: "checkbox" });
  const close = modal(`${t("Open encrypted")}: ${label}`, h("div", { class: "form", style: "max-width:460px" },
    h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("A TrueCrypt or VeraCrypt volume. It opens as a shared folder (administrators only) you can browse in File Station. Nothing on it is changed unless you allow writing - a wrong password changes nothing.")),
    h("label", {}, t("Password"), pw),
    h("label", {}, t("Keyfile (a file on the NAS)"), kf),
    h("label", {}, t("PIM (VeraCrypt, only if you set one)"), pim),
    h("label", { class: "check" }, hidden, " ", t("Open the hidden volume inside it")),
    src.device ? h("label", { class: "check" }, system, " ", t("It's a Windows system drive (encrypted with TrueCrypt/VeraCrypt)")) : null,
    h("label", { class: "check" }, writable, " ", t("Allow changes (otherwise read-only - safest)")),
    h("div", { class: "muted", style: "font-size:12px" }, t("Opening can take up to a minute: VeraCrypt makes trying a password slow on purpose."))),
    [["Cancel", null, ""], [t("Open"), async () => {
      const body = { ...src, password: pw.value, keyfiles: kf.value.trim() ? [kf.value.trim()] : [], pim: pim.value ? Number(pim.value) : null,
        hidden: hidden.checked, system: system.checked, writable: writable.checked };
      toast(t("Opening… (up to a minute)"));
      try { const r = await API.post("/api/tcrypt/open", body); close(); toast(t("Opened as") + " " + r.share); if (done) done(r); }
      catch (e) { toast(e.message); }
    }, "primary"]]);
  setTimeout(() => pw.focus(), 50);
}

async function cpTcrypt(p, reload) {
  let d;
  try { d = await API.get("/api/tcrypt"); } catch { return; }
  if (!d.open.length && !d.drives.length) return;
  p.append(h("h3", { style: "margin-top:18px" }, t("Encrypted drives and containers (TrueCrypt / VeraCrypt)")),
    h("div", { class: "cards" },
      ...d.open.map((v) => h("div", { class: "card" },
        h("div", {}, "🔓 ", h("b", { translate: "no" }, v.label), " ", h("span", { class: "pill" + (v.writable ? " warn" : "") }, v.writable ? t("changes allowed") : t("read-only"))),
        h("div", {}, t("Shared folder") + " ", h("b", { translate: "no" }, v.share)),
        h("div", { class: "toolbar", style: "margin:4px 0 0" },
          h("button", { class: "btn", onclick: () => WM.open("files", { path: v.share }) }, t("Open in File Station")),
          h("button", { class: "btn primary", onclick: async () => { await act(() => API.post(`/api/tcrypt/${v.n}/close`), t("Closed")); reload(); } }, "🔒 " + t("Close"))))),
      ...d.drives.map((x) => h("div", { class: "card" },
        h("div", {}, h("b", {}, x.model || x.disk), " ", h("span", { class: "muted" }, `${fmtBytes(x.size)} · /dev/${x.device}`)),
        h("div", { class: "muted", style: "font-size:12px" }, t("No filesystem the NAS recognises - it might be a TrueCrypt or VeraCrypt drive.")),
        h("div", { class: "toolbar", style: "margin:4px 0 0" },
          h("button", { class: "btn", onclick: () => tcryptOpenDialog({ device: x.device }, `${x.model || x.disk} (${x.device})`, reload) }, "🔑 " + t("Open encrypted drive…")))))));
}

async function cpUsb(p) {
  const disks = await API.get("/api/usb");
  const reload = () => { p.replaceChildren(); cpUsb(p); };
  const fsName = { vfat: "FAT32", exfat: "exFAT", ntfs: "NTFS", ntfs3: "NTFS", ext4: "ext4", btrfs: "Btrfs", xfs: "XFS", hfsplus: "HFS+ (read-only)" };
  p.append(h("h2", {}, "External Devices"),
    h("p", { class: "muted" }, "USB drives are mounted automatically when plugged in and appear as shared folders usbshare1, usbshare2… in File Station and on the network."),
    disks.length ? h("div", { class: "cards" }, disks.map((d) => h("div", { class: "card" },
      h("div", {}, h("b", {}, d.model || d.name), " ", h("span", { class: "muted" }, `${fmtBytes(d.size)} · /dev/${d.name}`)),
      d.volumes.length ? d.volumes.map((v) => h("div", { style: "border-top:1px solid var(--line);padding-top:8px" },
          h("div", {}, h("b", {}, v.label || "(no label)"), " ", h("span", { class: "pill" }, fsName[v.fstype] || v.fstype), " ", h("span", { class: "muted" }, fmtBytes(v.size))),
          v.share ? h("div", {}, "Shared folder ", h("b", {}, v.share), h("span", { class: "muted mono" }, "  " + v.mountpoint))
            : v.supported ? h("div", { class: "muted" }, "Not mounted") : h("div", { class: "err" }, `Unsupported filesystem (${v.fstype})`)))
        : h("div", { class: "muted" }, t("No filesystem the NAS recognises. If it's a TrueCrypt or VeraCrypt drive, open it below - otherwise format it to use it.")),
      h("div", { class: "toolbar", style: "margin:4px 0 0" },
        d.volumes.some((v) => v.share)
          ? h("button", { class: "btn primary", onclick: async () => { await act(() => API.post(`/api/usb/${d.name}/eject`), "Ejected - you can unplug the drive now"); reload(); } }, "⏏ Eject")
          : d.volumes.some((v) => v.supported) ? h("button", { class: "btn", onclick: async () => { await act(() => API.post(`/api/usb/${d.name}/mount`), "Mounted"); reload(); } }, "Mount") : null,
        h("button", { class: "btn danger", onclick: () => usbFormat(p, d, reload) }, "Format…")))))
      : h("p", { class: "muted" }, "No external drives connected."),
    h("div", { class: "toolbar", style: "margin-top:12px" }, h("button", { class: "btn", onclick: reload }, "⟳ Refresh")));
  await cpTcrypt(p, reload);
}

function usbFormat(p, d, done) {
  const f = { fs: "exfat", label: "USB" };
  p.replaceChildren(h("h2", {}, `Format ${d.model || d.name}`),
    h("div", { class: "form" },
      h("div", { class: "note warn" }, `Everything on this ${fmtBytes(d.size)} drive will be erased.`),
      h("label", {}, "Format as", h("select", { onchange: (e) => (f.fs = e.target.value) },
        [["exfat", "exFAT - works on Windows, macOS and Linux (recommended)"], ["ntfs", "NTFS - Windows"], ["ext4", "ext4 - Linux only, fastest on the NAS"]].map(([v, l]) => h("option", { value: v }, l)))),
      h("label", {}, "Label (max 11 characters)", h("input", { value: f.label, maxlength: 11, oninput: (e) => (f.label = e.target.value) })),
      h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: done }, "Cancel"),
        h("button", { class: "btn danger", onclick: async () => {
          if (!confirm(`Erase ${d.model || d.name} and format it as ${f.fs}?`)) return;
          p.replaceChildren(h("p", { class: "muted" }, "Formatting…"));
          try { await act(() => API.post(`/api/usb/${d.name}/format`, f), "Formatted and mounted"); } finally { done(); }
        } }, "Erase and format"))));
}

async function cpNetwork(p, tab = "general") {
  const [data, gen] = await Promise.all([API.get("/api/network"), API.get("/api/setup/general").catch(() => ({}))]);
  const st = data.status;
  const cfg = JSON.parse(JSON.stringify(data.config));
  cfg.routes ||= [];
  let current = tab;
  const reload = (k) => { p.replaceChildren(); cpNetwork(p, k || current); };
  const speed = (s) => (s ? (s >= 1000 ? `${s / 1000} Gbps` : `${s} Mbps`) : "");
  const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);
  const box = (...c) => h("div", { class: "card", style: "max-width:760px;margin-bottom:14px;display:grid;gap:8px" }, ...c);
  const sec = (title) => h("h3", { class: "pc-group", style: "margin:4px 0 0" }, t(title));
  const ro = !!st.manager;

  // switching a port to a fixed address starts from the address it has now (and the current gateway)
  const ipEditor = (ip, label, ifname, redraw) => h("div", { class: "form", style: "gap:8px" },
    h("label", {}, t(label), h("select", { onchange: (e) => {
      ip.mode = e.target.value;
      if (ip.mode === "static" && !ip.address) {
        const now = (st.interfaces.find((i) => i.name === ifname)?.ipv4 || [])[0];
        if (now) { ip.address = now; ip.gateway ||= st.gateway || ""; }
      }
      redraw();
    } },
      [["dhcp", "Get an address automatically (DHCP)"], ["static", "Use a fixed address"], ["off", "No IPv4 address"]].map(([v, l]) => h("option", { value: v, selected: ip.mode === v }, t(l))))),
    ip.mode === "static" ? h("div", { style: "display:flex;gap:8px;flex-wrap:wrap" },
      h("label", {}, t("Address / subnet"), h("input", { value: ip.address, placeholder: "192.168.1.50/24", oninput: (e) => (ip.address = e.target.value.trim()) })),
      h("label", {}, t("Gateway (router)"), h("input", { value: ip.gateway, placeholder: "192.168.1.1", oninput: (e) => (ip.gateway = e.target.value.trim()) }))) : null);
  const mtuSel = (o) => h("label", {}, "MTU", h("select", { onchange: (e) => (o.mtu = +e.target.value) },
    [[1500, "1500 (standard)"], [9000, "9000 (jumbo frames - every device on the path must support it)"]].concat(o.mtu !== 1500 && o.mtu !== 9000 ? [[o.mtu, String(o.mtu)]] : [])
      .map(([v, l]) => h("option", { value: v, selected: o.mtu === v }, t(l)))));

  // every interface as one row: ports (not in a bond), bonds, VLANs
  const inBond = () => new Set(cfg.bonds.flatMap((b) => b.members));
  const rows = () => [
    ...cfg.nics.filter((n) => !inBond().has(n.name)).map((n) => ({ kind: "port", name: n.name, o: n })),
    ...cfg.bonds.map((b) => ({ kind: "bond", name: b.name, o: b })),
    ...(cfg.vlans || []).map((v) => ({ kind: "vlan", name: `${v.parent}.${v.id}`, o: v }))];
  const ifNames = () => rows().filter((r) => r.kind !== "port" || r.o.enabled).map((r) => r.name);

  // edit one interface in a dialog; Save applies the whole configuration (with the automatic rollback)
  const editDialog = (r) => {
    const body = h("div", { class: "form" });
    const o = r.o;
    const draw = () => body.replaceChildren(
      r.kind === "bond" ? h("div", { class: "muted" }, t("Ports") + ": " + o.members.join(" + ")) : null,
      r.kind === "bond" ? h("label", {}, t("Mode"), h("select", { onchange: (e) => (o.mode = e.target.value) },
        Object.entries(data.bond_modes).map(([v, l]) => h("option", { value: v, selected: o.mode === v }, l)))) : null,
      r.kind === "port" ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: o.enabled, onchange: (e) => { o.enabled = e.target.checked; draw(); } }), t("Enabled")) : null,
      r.kind !== "port" || o.enabled ? [ipEditor(o.ipv4, "IPv4", r.name, draw), mtuSel(o)] : null);
    draw();
    const close = modal(`${t("Edit")} ${r.name}`, body, [[t("Cancel"), () => { close(); reload("iface"); }], [t("Apply"), () => { close(); applyNet(); }, "primary"]]);
  };

  const status = (name) => st.interfaces.find((i) => i.name === name) || {};
  const ifaceTab = () => {
    let sel = null;
    const needSel = [];
    const btn = (label, fn, cls) => { const b = h("button", { class: "btn " + (cls || ""), disabled: true, onclick: () => fn(sel) }, t(label)); needSel.push(b); return b; };
    const trs = rows().map((r) => {
      const live = status(r.name), on = r.kind !== "port" || r.o.enabled;
      const mode = !on ? t("Disabled") : r.o.ipv4.mode === "dhcp" ? "DHCP" : r.o.ipv4.mode === "static" ? t("Fixed address") : t("No IPv4 address");
      const tr = h("tr", { style: "cursor:pointer", ondblclick: () => !ro && editDialog(r), onclick: () => {
        sel = r; trs.forEach((x) => x.classList.toggle("on", x === tr));
        needSel.forEach((b) => (b.disabled = ro || (b.dataset.vb === "1" && r.kind === "port")));
      } },
        h("td", {}, h("span", { style: `display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:8px;background:${live.carrier || (r.kind !== "port" && live.up) ? "var(--ok)" : "var(--muted)"}` }),
          h("b", { translate: "no" }, r.name), " ", h("span", { class: "muted" }, r.kind === "bond" ? `${t("bond")}: ${r.o.members.join(" + ")}` : r.kind === "vlan" ? `VLAN ${r.o.id}` : "")),
        h("td", {}, live.carrier || (r.kind !== "port" && live.up) ? h("span", { style: "color:var(--ok)" }, `${t("Connected")} ${speed(live.speed)}`) : h("span", { class: "muted" }, t("Disconnected"))),
        h("td", {}, mode),
        h("td", { class: "mono", translate: "no" }, (live.ipv4 || []).join(", ") || "-"),
        h("td", { class: "mono muted", translate: "no", style: "font-size:12px" }, live.mac || ""));
      return tr;
    });
    const del = btn("Delete", (r) => {
      if (r.kind === "bond") cfg.bonds = cfg.bonds.filter((b) => b !== r.o);
      else if (r.kind === "vlan") cfg.vlans = cfg.vlans.filter((v) => v !== r.o);
      cfg.routes = cfg.routes.filter((x) => x.dev !== r.name);
      if (confirm(`${t("Remove")} ${r.name}?`)) applyNet(); else reload("iface");
    }, "danger");
    del.dataset.vb = "1";
    const free = cfg.nics.filter((n) => !inBond().has(n.name)).map((n) => n.name);
    return [
      h("div", { class: "toolbar" },
        free.length >= 2 && !ro ? h("button", { class: "btn", onclick: () => {
          const pick = prompt(`${t("Ports to combine (comma-separated, at least two):")}\n${free.join(", ")}`, free.slice(0, 2).join(", "));
          if (!pick) return;
          const members = pick.split(",").map((x) => x.trim()).filter(Boolean);
          const first = cfg.nics.find((n) => n.name === members[0]);
          const b = { name: `bond${cfg.bonds.length}`, mode: "balance-alb", members, mtu: 1500, ipv4: first ? { ...first.ipv4 } : { mode: "dhcp", address: "", gateway: "" } };
          cfg.bonds.push(b); editDialog({ kind: "bond", name: b.name, o: b });
        } }, t("+ Bond")) : null,
        !ro ? h("button", { class: "btn", onclick: () => {
          const parents = [...cfg.nics.filter((n) => n.enabled && !inBond().has(n.name)).map((n) => n.name), ...cfg.bonds.map((b) => b.name)];
          const id = parseInt(prompt(t("VLAN ID (1-4094)"), "10"), 10);
          if (!id) return;
          const parent = parents.length === 1 ? parents[0] : prompt(`${t("On which port or bond?")}\n${parents.join(", ")}`, parents[0]);
          if (!parent) return;
          const v = { parent: parent.trim(), id, mtu: 1500, ipv4: { mode: "dhcp", address: "", gateway: "" } };
          (cfg.vlans ||= []).push(v); editDialog({ kind: "vlan", name: `${v.parent}.${v.id}`, o: v });
        } }, t("+ VLAN")) : null,
        btn("Edit", (r) => editDialog(r)), del),
      h("div", { class: "vmm-table" }, h("table", {}, h("tr", {}, ["Name", "Status", "IPv4", "Address", "MAC"].map((c) => h("th", {}, t(c)))), trs)),
      note(t("Bonds combine ports for more speed or a spare cable (the switch may need LACP). VLANs are tagged 802.1Q networks on a port or bond: the switch port must carry them. Applying a change restores the previous settings by itself if this browser can't reach the NAS afterwards."))];
  };

  const routesTab = () => {
    const tbl = h("table", {});
    const names = ifNames();
    const draw = () => tbl.replaceChildren(h("tr", {}, ["On", "Network destination", "Gateway", "Interface", ""].map((c) => h("th", {}, c ? t(c) : ""))),
      cfg.routes.length ? cfg.routes.map((r, i) => h("tr", {},
        h("td", {}, h("input", { type: "checkbox", checked: r.enabled !== false, onchange: (e) => (r.enabled = e.target.checked) })),
        h("td", {}, h("input", { value: r.dest, placeholder: "10.20.0.0/16", style: "width:150px", oninput: (e) => (r.dest = e.target.value.trim()) })),
        h("td", {}, h("input", { value: r.gateway, placeholder: "192.168.1.254", style: "width:140px", oninput: (e) => (r.gateway = e.target.value.trim()) })),
        h("td", {}, h("select", { onchange: (e) => (r.dev = e.target.value) }, names.map((n) => h("option", { value: n, selected: r.dev === n }, n)))),
        h("td", {}, h("button", { class: "btn danger", onclick: () => { cfg.routes.splice(i, 1); draw(); } }, t("Delete")))))
        : h("tr", {}, h("td", { colspan: 5, class: "muted" }, t("No static routes - traffic for other networks goes to the default gateway."))));
    draw();
    return [h("div", { class: "toolbar" },
        !ro ? h("button", { class: "btn", onclick: () => { cfg.routes.push({ dest: "", gateway: "", dev: names[0], enabled: true }); draw(); } }, t("Create")) : null,
        h("button", { class: "btn", onclick: async () => {
          const rt = await API.get("/api/network/routes");
          modal(t("IP routing table"), h("table", {}, h("tr", {}, ["Destination", "Gateway", "Interface", "Source"].map((c) => h("th", {}, t(c)))),
            rt.map((x) => h("tr", {}, h("td", { class: "mono" }, x.dst), h("td", { class: "mono" }, x.gateway || "-"), h("td", { class: "mono" }, x.dev), h("td", { class: "muted" }, x.protocol)))));
        } }, t("IP routing table"))),
      h("div", { class: "vmm-table" }, tbl),
      note(t("For networks behind another router (a second site over VPN, a lab network): traffic for the destination goes to that gateway instead of the default one. The gateway must be in the chosen interface's network.")),
      !ro ? h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: applyNet }, t("Apply")), h("button", { class: "btn", onclick: () => reload("routes") }, t("Cancel"))) : null];
  };

  const generalTab = () => {
    let dnsIn;
    const gwDev = st.interfaces.find((i) => (i.ipv4 || []).some((a) => {
      try { const [ip, len] = a.split("/"); const n = (x) => x.split(".").reduce((s, o) => s * 256 + +o, 0); const m = 2 ** 32 - 2 ** (32 - len); return (n(ip) & m) === (n(st.gateway) & m); } catch { return false; }
    }))?.name;
    const g = { hostname: gen.hostname || "" };
    return [box(sec("General"),
        h("label", {}, t("Server name"), h("div", { style: "display:flex;gap:8px" }, h("input", { value: g.hostname, style: "max-width:280px", oninput: (e) => (g.hostname = e.target.value.trim()) }),
          h("button", { class: "btn", onclick: async () => {
            const r = await act(() => API.put("/api/setup/general", { hostname: g.hostname, timezone: gen.timezone, ntp: gen.ntp }), t("Saved"));
            if (r?.restarting) { toast(t("Server name changed - reconnecting…")); await waitForServer(); }
          } }, t("Save")))),
        note(t("How the NAS shows up on the network: \\\\NAME in Windows, NAME.local on Macs and phones.")),
        h("div", {}, h("span", { class: "muted" }, t("Default gateway") + ": "), h("b", { class: "mono" }, st.gateway || "-"), gwDev ? h("span", { class: "muted" }, ` (${gwDev})`) : null,
          note(t("Set by the port that has a gateway: Network Interface > Edit.")))),
      box(sec("DNS servers"),
        h("div", { style: "display:flex;gap:8px;flex-wrap:wrap;align-items:center" },
          dnsIn = h("input", { value: cfg.dns.join(", "), disabled: ro, placeholder: t("empty = from DHCP, e.g. 1.1.1.1, 9.9.9.9"), style: "flex:1;min-width:240px;max-width:520px",
            oninput: (e) => (cfg.dns = e.target.value.split(/[ ,]+/).filter(Boolean)) }),
          h("button", { class: "btn", disabled: ro, title: "Cloudflare 1.1.1.1 and Google 8.8.8.8", onclick: () => { cfg.dns = [...data.public_dns]; dnsIn.value = cfg.dns.join(", "); } }, t("Use public DNS"))),
        note(t("In use now:"), " ", h("span", { translate: "no" }, st.dns.join(", ") || "-"),
          " · ", t("With only fixed addresses (no DHCP), the DNS servers in use now are kept unless you enter others - or public ones if there are none. A domain (Active Directory) or a local DNS server like Pi-hole needs its own address here.")),
        !ro ? h("div", {}, h("button", { class: "btn primary", onclick: applyNet }, t("Apply"))) : null)];
  };

  async function applyNet() {
    const statics = [...cfg.nics.filter((n) => n.enabled), ...cfg.bonds, ...(cfg.vlans || [])].filter((x) => x.ipv4.mode === "static").map((x) => x.ipv4.address.split("/")[0]);
    const host = location.hostname;
    const hostIsIp = /^\d+\.\d+\.\d+\.\d+$/.test(host);
    const currentIps = st.interfaces.flatMap((i) => i.ipv4.map((a) => a.split("/")[0]));
    // where will the browser find the NAS afterwards?
    let target = host;
    if (hostIsIp && currentIps.includes(host) && !statics.includes(host)) {
      const stays = cfg.nics.some((n) => n.enabled && n.ipv4.mode === "dhcp" && (st.interfaces.find((i) => i.name === n.name)?.ipv4 || []).some((a) => a.startsWith(host + "/")));
      if (!stays) target = statics[0] || host;
    }
    const msg = target !== host
      ? `The NAS will move to ${target}. Your browser follows automatically.` +
        (location.protocol === "https:" ? `\n\nYour browser may warn about the certificate at the new address: accept it (Advanced > continue) to finish - that confirms the change.` : "")
      : "The network restarts briefly.";
    if (!confirm(`${msg}\n\nIf the NAS can't be reached from this browser within ${data.rollback_seconds} seconds, the previous settings are restored automatically.\n\nApply?`)) return;
    try { await API.put("/api/network", cfg); } catch (e) { return toast("Error: " + e.message); }
    const overlay = h("div", { class: "wiz" }, h("div", { class: "wiz-card" }, h("h2", {}, "Applying network settings…"),
      h("p", { class: "muted" }, target !== host ? `Moving to ${target}…` : "Waiting for the NAS to come back…")));
    document.body.append(overlay);
    await new Promise((r) => setTimeout(r, 8000));
    if (target !== host) {
      location.href = `${location.protocol}//${target}:${location.port || (location.protocol === "https:" ? 443 : 80)}/#token=${encodeURIComponent(API.token)}&net-confirm=1`;
      return;
    }
    for (let i = 0; i < 30; i++) {
      try { await API.post("/api/network/confirm"); overlay.remove(); toast("Network settings saved"); return reload(); }
      catch (e) { if (/nothing to confirm/.test(e.message)) { overlay.remove(); toast("The change was rolled back"); return reload(); } }
      await new Promise((r) => setTimeout(r, 2000));
    }
    overlay.remove(); toast("Could not reach the NAS - it will restore the previous settings by itself"); 
  }


  const tabs = { general: [t("General"), generalTab], iface: [t("Network Interface"), ifaceTab], routes: [t("Static Route"), routesTab] };
  const head = h("div", { class: "vmm-tabs" }), body = h("div");
  const show = (k) => {
    current = k;
    head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
    body.replaceChildren(...tabs[k][1]().filter(Boolean));
  };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  p.append(h("h2", {}, t("Network")),
    ro ? h("div", { class: "note warn" }, `Networking on this system is managed by ${st.manager}. Change it with ${st.manager}'s tools; the settings below are read-only.`) : null,
    st.pending ? h("div", { class: "note warn" }, t("A network change is waiting for confirmation."), " ",
      h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/network/confirm"), "Confirmed"); reload(); } }, t("Keep these settings"))) : null,
    head, body);
  show(tabs[tab] ? tab : "general");
}

// Configuration backup / restore (backend configbackup.py)
function configBackupCard() {
  const pw = () => h("input", { type: "password", autocomplete: "new-password" });
  const out = h("div", {});
  const exportPw = pw(), exportPw2 = pw();
  const withKeys = h("input", { type: "checkbox" });
  const file = h("input", { type: "file", accept: ".cyncfg" }), restorePw = pw();
  const doExport = async () => {
    if (exportPw.value.length < 8) return toast(t("Choose a password of at least 8 characters"));
    if (exportPw.value !== exportPw2.value) return toast(t("The passwords don't match"));
    const res = await fetch("/api/config/backup", { method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${API.token}` },
      body: JSON.stringify({ password: exportPw.value, folder_keys: withKeys.checked }) });
    if (!res.ok) return toast("Error: " + ((await res.json().catch(() => ({}))).detail || res.statusText));
    const blob = await res.blob();
    const name = (res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "cairnstone.cyncfg";
    const a = h("a", { href: URL.createObjectURL(blob), download: name });
    document.body.append(a); a.click(); a.remove();
    toast("Configuration saved - keep the file and its password somewhere safe");
  };
  const inspect = async () => {
    if (!file.files[0]) return toast(t("Choose the .cyncfg file first"));
    const res = await fetch("/api/config/restore/upload", { method: "POST", headers: { Authorization: `Bearer ${API.token}` }, body: file.files[0] });
    if (!res.ok) return toast("Error: " + ((await res.json().catch(() => ({}))).detail || res.statusText));
    return showRestore(restorePw);
  };
  const showRestore = async (restorePw) => {
    const d = await act(() => API.post("/api/config/restore/inspect", { password: restorePw.value }));
    const pick = new Set(Object.keys(d.categories));
    const stateTxt = { new: "will be created", exists: "already here - left as it is", ready: "will be restored", missing: "folder not found - import its pool first" };
    const list = (items, label) => items.length ? h("details", {}, h("summary", {}, `${t(label)}: ${items.length}`),
      h("table", {}, items.map((x) => h("tr", {}, h("td", { translate: "no" }, x.name), h("td", { class: "muted" }, t(stateTxt[x.state] || x.state)))))) : null;
    out.replaceChildren(h("div", { class: "card", style: "max-width:720px;margin-top:10px" },
      h("div", {}, h("b", {}, t("Backup of") + " " + d.manifest.hostname), " ",
        h("span", { class: "muted" }, `${new Date(d.manifest.created * 1000).toLocaleString()} · Cairnstone NAS ${d.manifest.version}`)),
      list(d.users, "Users"), list(d.shares, "Shared folders"),
      d.settings.length ? h("div", { class: "muted", style: "font-size:12px" }, t("Settings") + ": " + d.settings.join(", ")) : null,
      h("div", { style: "margin-top:8px" }, Object.entries(d.categories).map(([k, label]) => h("label", { class: "check" },
        h("input", { type: "checkbox", checked: true, onchange: (e) => (e.target.checked ? pick.add(k) : pick.delete(k)) }), label))),
      h("div", { class: "muted", style: "font-size:12px" }, "Network settings and iSCSI are not part of the backup. Restored firewall rules start switched off."),
      h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async () => {
        if (!pick.size || !confirm(t("Restore the selected parts now?"))) return;
        const r = await act(() => API.post("/api/config/restore/apply", { password: restorePw.value, categories: [...pick] }), "Configuration restored");
        out.replaceChildren(h("div", { class: "card", style: "max-width:720px;margin-top:10px" }, h("b", {}, "Restored"),
          h("ul", {}, r.report.map((x) => h("li", { translate: "no" }, x)))));
      } }, "Restore"))));
    out.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  // automatic copies on the storage pools, and the copies found there (after a reinstall: an earlier installation's)
  const autoCard = h("div", { class: "card", style: "max-width:720px;margin-top:10px" }, h("span", { class: "muted" }, t("Loading…")));
  const loadAuto = async () => {
    const a = await API.get("/api/config/auto").catch(() => null);
    if (!a) return autoCard.remove();
    const on = h("input", { type: "checkbox", checked: a.enabled });
    const apw = pw(), apw2 = pw();
    const save = async () => {
      if (apw.value || !a.has_password) {
        if (apw.value.length < 8) return toast(t("Choose a password of at least 8 characters"));
        if (apw.value !== apw2.value) return toast(t("The passwords don't match"));
      }
      await act(() => API.put("/api/config/auto", { enabled: on.checked, password: apw.value || null }), t("Saved"));
      loadAuto();
    };
    const when = (ts) => new Date(ts * 1000).toLocaleString();
    const status = !a.enabled ? h("span", { class: "pill" }, t("Off"))
      : a.last_error ? h("span", { class: "pill warn" }, t("Last copy failed"))
      : a.last ? h("span", { class: "pill ok" }, t("Copied") + " " + when(a.last)) : h("span", { class: "pill" }, t("Not copied yet"));
    const copyPw = pw();
    const copies = a.copies.length ? h("div", { style: "display:grid;gap:6px;margin-top:6px" },
      h("b", {}, t("Copies on the storage pools")),
      h("table", { class: "table" }, a.copies.slice(0, 30).map((c) => h("tr", {},
        h("td", { translate: "no" }, c.name), h("td", { class: "muted", translate: "no" }, c.pool), h("td", { class: "muted" }, when(c.time)),
        h("td", {}, h("button", { class: "btn small", onclick: async () => {
          if (!copyPw.value) { copyPw.focus(); return toast(t("Enter the password of the automatic copies first")); }
          await act(() => API.post("/api/config/restore/from-pool", { path: c.path }));
          showRestore(copyPw);
        } }, t("Restore…")))))),
      h("label", { style: "display:grid;gap:4px;max-width:260px" }, t("Password of the copies"), copyPw)) : null;
    autoCard.replaceChildren(
      h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap" }, h("b", {}, t("Automatic copies on the storage pools")), status),
      h("div", { class: "muted", style: "font-size:12px" }, t("Every night an encrypted copy of this configuration - users, shared folders, permissions, and the backup tasks with their passwords - is written to every storage pool (in @cynthology/config, outside the shared folders; the newest 14 are kept). If the system drive fails, reinstall, import the pools, and restore from here.")),
      a.last_error ? h("div", { class: "muted", style: "font-size:12px;color:var(--warn)" }, a.last_error) : null,
      h("label", { class: "check" }, on, t("Copy the configuration to the storage pools every night")),
      h("div", { style: "display:flex;gap:10px;flex-wrap:wrap" },
        h("label", { style: "display:grid;gap:4px" }, a.has_password ? t("New password (leave empty to keep it)") : t("Password"), apw),
        h("label", { style: "display:grid;gap:4px" }, t("Repeat password"), apw2)),
      h("div", { class: "muted", style: "font-size:12px" }, t("Write the password down and keep it away from the NAS - without it the copies can't be opened. Keys of encrypted folders are never included.")),
      h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: save }, t("Save")),
        a.enabled ? h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/config/auto/run"), t("Copied")); loadAuto(); } }, t("Make a copy now")) : null),
      copies);
  };
  loadAuto();
  return h("div", {},
    h("h3", { class: "section-title", style: "max-width:720px" }, "Configuration backup"),
    h("div", { class: "card", style: "max-width:720px" },
      h("div", { class: "muted", style: "font-size:12px" }, "One file with your users and passwords, shared folders and permissions, and the settings of all services - to set up a reinstalled or new NAS in minutes. It is encrypted with the password you choose here."),
      h("div", { style: "display:flex;gap:10px;flex-wrap:wrap" }, h("label", { style: "display:grid;gap:4px" }, "Password", exportPw), h("label", { style: "display:grid;gap:4px" }, "Repeat password", exportPw2)),
      h("label", { class: "check", style: "margin-top:6px" }, withKeys, t("Include the keys of encrypted folders that unlock at start-up (then this file and its password open those folders)")),
      h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: () => doExport() }, "Download configuration backup"))),
    autoCard,
    h("div", { class: "card", style: "max-width:720px;margin-top:10px" },
      h("b", {}, "Restore a configuration"),
      h("div", { class: "muted", style: "font-size:12px" }, "After a reinstall: first import your storage pools (Storage Manager), then restore - shared folders come back where their folders exist."),
      h("div", { style: "display:flex;gap:10px;flex-wrap:wrap;align-items:end" }, h("label", { style: "display:grid;gap:4px" }, "Configuration file", file), h("label", { style: "display:grid;gap:4px" }, "Its password", restorePw)),
      h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: () => inspect() }, "Open"))),
    out);
}

// Indexing Service: the Universal Search and Photos indexes in one place, and when they may run
async function cpIndexing(p) {
  const [ix, se, ph] = await Promise.all([API.get("/api/indexing"), API.get("/api/search/status"), API.get("/api/photos/status").catch(() => null)]);
  const reload = () => { p.replaceChildren(); cpIndexing(p); };
  const box = (...c) => h("div", { class: "card", style: "max-width:760px;margin-bottom:14px;display:grid;gap:8px" }, ...c);
  const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);
  const sec = (title) => h("h3", { class: "pc-group", style: "margin:4px 0 0" }, t(title));
  const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString() : t("never"));
  const state = (st) => st.indexing ? h("span", { class: "pill info" }, t("Indexing…")) : h("span", { class: "pill ok" }, t("Up to date"));
  const folderPicks = (all, chosen, onChange) => h("div", { style: "display:flex;flex-wrap:wrap;gap:4px 16px" },
    all.map((n) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: chosen.has(n), onchange: (e) => { e.target.checked ? chosen.add(n) : chosen.delete(n); onChange && onChange(); } }),
      h("span", { translate: "no" }, n))));

  // Universal Search
  const sf = { contents: se.config.contents, max_mb: se.config.max_mb };
  const sChosen = new Set(se.indexed);
  const search = box(sec("File search (Universal Search)"),
    h("div", {}, state(se), " ", h("span", { class: "muted" }, `${se.total ?? 0} ${t("files")} · ${t("last updated")} ${when(se.updated)}`)),
    note(t("File names in the chosen folders - and the text inside documents, if switched on - so Universal Search and File Station find them instantly. Only what each user may open shows up in their results.")),
    h("b", {}, t("Folders")), folderPicks(se.shares, sChosen),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: sf.contents, onchange: (e) => (sf.contents = e.target.checked) }), t("Also index the text inside documents (PDF, Office, text files)")),
    h("label", {}, t("Skip documents larger than (MB)"), h("input", { type: "number", min: 1, max: 2000, value: sf.max_mb, style: "width:100px", oninput: (e) => (sf.max_mb = +e.target.value) })),
    h("div", { class: "toolbar", style: "margin:0" },
      h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/search/settings", { shares: [...sChosen], ...sf }), t("Saved - re-indexing")); reload(); } }, t("Save")),
      h("button", { class: "btn", disabled: se.indexing, onclick: async () => { await act(() => API.post("/api/search/reindex"), t("Re-indexing")); reload(); } }, t("Re-index now"))));

  // Photos
  let photos = null;
  if (ph) {
    const pChosen = new Set(ph.config.shares || ph.shares.filter((n) => /^photos?$/i.test(n)));
    const pf = { personal: ph.config.personal, faces: ph.config.faces };
    photos = box(sec("Photos"),
      h("div", {}, state(ph), " ", h("span", { class: "muted" }, `${ph.total ?? 0} ${t("photos and videos")} · ${t("last updated")} ${when(ph.updated)}`)),
      note(t("Thumbnails, dates, places and - if switched on - faces for the Photos app. Each user's own Photos folder (home) is always included when that option is on.")),
      h("b", {}, t("Shared folders")), folderPicks(ph.shares, pChosen),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: pf.personal, onchange: (e) => (pf.personal = e.target.checked) }), t("Each user's personal Photos folder (in their home)")),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: pf.faces, onchange: (e) => (pf.faces = e.target.checked) }), t("Recognize faces (People) - on this NAS only, nothing leaves it")),
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/photos/settings", { shares: [...pChosen], ...pf }), t("Saved - re-indexing")); reload(); } }, t("Save")),
        h("button", { class: "btn", disabled: ph.indexing, onclick: async () => { await act(() => API.post("/api/photos/refresh"), t("Re-indexing")); reload(); } }, t("Re-index now"))));
  }

  // When
  const w = { ...ix.window };
  const win = box(sec("When indexing runs"),
    note(t("Both indexes look for new and changed files every hour, at low priority (they give way to everything else). To keep the NAS completely quiet during the day, let them run only at night. Re-index now always runs right away.")),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: w.enabled, onchange: (e) => (w.enabled = e.target.checked) }), t("Only index between")),
    h("div", { style: "display:flex;gap:8px;align-items:center" },
      h("input", { type: "time", value: w.start, onchange: (e) => (w.start = e.target.value) }), t("and"),
      h("input", { type: "time", value: w.end, onchange: (e) => (w.end = e.target.value) })),
    h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/indexing", w), t("Saved")); reload(); } }, t("Save"))));

  p.append(h("h2", {}, t("Indexing Service")), search, photos, win);
}

async function cpHistory(p) {
  const f = { area: CP_HISTORY_FILTER.area, user: CP_HISTORY_FILTER.user };
  const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const r = await API.get("/api/settings-history" + (q ? "?" + q : ""));
  const reload = () => { p.replaceChildren(); cpHistory(p); };
  const users = [...new Set(r.entries.map((e) => e.user))].sort();
  const pick = (k, opts, label) => h("select", { onchange: (e) => { CP_HISTORY_FILTER[k] = e.target.value; reload(); } },
    h("option", { value: "" }, label), opts.map((o) => h("option", { value: o, selected: f[k] === o }, t(o))));
  const head = h("div", { class: "hist-head" },
    h("div", {}, h("h2", { style: "margin:0" }, t("Settings History")),
      h("div", { class: "muted", style: "font-size:12px;max-width:620px" },
        t("Every change to the NAS's settings is noted here: who made it, when, and exactly what changed. Undo puts the settings back as they were before that change - and the undo itself shows up here, so it can be undone too."))),
    h("div", { class: "hist-filters" }, pick("area", r.areas, t("All settings")), pick("user", f.user && !users.includes(f.user) ? [...users, f.user] : users, t("Everyone"))));
  const list = h("div", { class: "hist-list" });
  if (!r.entries.length) list.append(h("div", { class: "card muted", style: "text-align:center;padding:30px" },
    f.area || f.user ? t("No changes match.") : t("No changes yet. From now on, every settings change is recorded here.")));
  let lastDay = "";
  for (const e of r.entries) {
    const d = new Date(e.time * 1000);
    const day = d.toLocaleDateString(undefined, { weekday: "long", year: "numeric", month: "long", day: "numeric" });
    if (day !== lastDay) { list.append(h("div", { class: "hist-day" }, day)); lastDay = day; }
    const detail = h("div", { class: "hist-detail hidden" });
    const row = h("div", { class: "hist-row" + (e.via === "undo" ? " undo" : "") },
      h("button", { class: "hist-line", onclick: async () => {
        const open = detail.classList.toggle("hidden") === false;
        row.classList.toggle("open", open);
        if (open && !detail.childElementCount) detail.append(...(await histDetail(e, reload)));
      } },
        h("span", { class: "hist-time" }, d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })),
        h("span", { class: "hist-dot" }),
        h("span", { class: "hist-what" },
          h("span", { class: "hist-areas" }, e.areas.map((a) => h("span", { class: "pill" + (e.via === "undo" ? " info" : "") }, t(a)))),
          e.note ? h("span", { class: "muted" }, " " + (e.note === "suggested by the Assistant" ? "✨ " : "") + t(e.note)) : null),
        h("span", { class: "hist-who", translate: "no" }, e.user === "system" ? h("i", { class: "muted" }, t("system")) : e.user),
        h("span", { class: "hist-chev" }, "›")),
      detail);
    list.append(row);
  }
  p.append(head, list);
}
const CP_HISTORY_FILTER = { area: "", user: "" };

async function histDetail(e, reload) {
  const d = await API.get(`/api/settings-history/${e.id}`);
  const val = (v) => v === null || v === undefined ? h("span", { class: "muted" }, "—")
    : typeof v === "boolean" ? h("span", { class: "pill " + (v ? "ok" : "") }, v ? t("on") : t("off"))
    : h("code", { translate: "no" }, typeof v === "object" ? JSON.stringify(v) : String(v));
  const out = [];
  out.push(h("div", { class: "muted", style: "font-size:12px" },
    e.user === "system" ? t("Changed outside the web interface (command line, an update or a background job).")
      : h("span", {}, t("Changed by"), " ", h("b", { translate: "no" }, e.user), e.via && e.via !== "undo" ? " · " : "", e.via && e.via !== "undo" ? h("code", {}, e.via) : "")));
  const undoable = d.changes.filter((c) => !c.no_undo);
  for (const c of d.changes) {
    const tbl = h("table", { class: "grid hist-diff" },
      h("thead", {}, h("tr", {}, h("th", {}, t("Setting")), h("th", {}, t("Before")), h("th", {}, t("After")))),
      h("tbody", {}, c.rows.map((x) => h("tr", {}, h("td", { translate: "no" }, h("code", {}, x.field)),
        h("td", { class: "before" }, val(x.before)), h("td", { class: "after" }, val(x.after))))));
    const tag = c.created ? h("span", { class: "pill ok" }, t("new")) : c.removed ? h("span", { class: "pill bad" }, t("removed")) : null;
    out.push(h("div", { class: "hist-file" },
      h("div", { class: "hist-file-head" }, h("b", {}, t(c.area)), " ", tag, h("span", { class: "muted", translate: "no", style: "margin-left:auto;font-size:11px" }, c.file),
        undoable.length > 1 && !c.no_undo ? h("button", { class: "btn small", onclick: () => histUndo(e, [c.file], c.area, reload) }, t("Undo only this")) : null),
      c.rows.length ? tbl : h("div", { class: "muted" }, t("(no readable details)")),
      c.more ? h("div", { class: "muted" }, `+${c.more} ${t("more")}`) : null,
      c.no_undo ? h("div", { class: "muted", style: "font-size:12px" }, "↩ " + t(c.no_undo)) : null));
  }
  if (undoable.length) out.push(h("div", { class: "toolbar", style: "margin:4px 0 0" },
    h("button", { class: "btn primary", onclick: () => histUndo(e, null, d.areas.join(", "), reload) }, "↶ " + t("Undo this change"))));
  return out;
}

async function histUndo(e, files, what, reload) {
  const when = new Date(e.time * 1000).toLocaleString();
  if (!confirm(`${t("Put these settings back as they were before this change?")}\n\n${what}\n${when}${e.user !== "system" ? " · " + e.user : ""}\n\n${t("Changes made to the same settings since then are undone too.")}`)) return;
  try {
    const r = await API.post(`/api/settings-history/${e.id}/undo`, files ? { files } : {});
    const lines = [...r.report];
    if (r.later_changes_overwritten.length) lines.unshift(t("Later changes replaced:") + " " + r.later_changes_overwritten.join(", "));
    toast(t("Undone") + (lines.length ? " - " + lines.join("; ") : ""));
  } catch (err) { return toast(t("Error") + ": " + err.message); }
  reload();
}

async function cpUpdate(p) {
  // (asking GitHub for the latest release can take a while: say so instead of a blank page)
  p.replaceChildren(h("h2", {}, t("Update & Restore")), loadingRow("Checking for updates…"));
  let s;
  try { s = await API.get("/api/update?refresh=1"); }
  finally { p.replaceChildren(); }
  const logBox = h("pre", { class: "mono update-log hidden" });
  const reload = () => { p.replaceChildren(); cpUpdate(p); };
  const follow = async (logUrl, done) => {
    if (logBox.classList.contains("hidden")) {
      logBox.classList.remove("hidden");
      logBox.textContent = logBox.textContent || "Starting…";
      logBox.scrollIntoView({ behavior: "smooth", block: "center" });   // (where it can be seen - not below the fold)
    }
    for (;;) {
      let r = null;
      try { r = await API.get(logUrl); }
      catch (e) {
        // the web UI restarts during an update; once it answers but has no log page, the new version is running
        if (/Not Found/.test(e.message)) return done({ current: "the new version" });
      }
      if (r) {
        logBox.textContent = r.log || "Starting…";
        logBox.scrollTop = logBox.scrollHeight;
        if (!r.running) return done(r);
      } else logBox.textContent += "\n… restarting the web interface …";
      await new Promise((res) => setTimeout(res, 2500));
    }
  };
  const lat = s.latest;
  const onBranch = s.selected?.channel === "branch";
  const target = onBranch ? `${s.selected.branch} @ ${(lat?.commit || "").slice(0, 7)}` : lat?.version;
  const updCard = h("div", { class: "card", style: "max-width:720px" },
      h("div", { style: "display:flex;align-items:center;gap:14px" }, appTile("cp_update", 44),
        h("div", { style: "flex:1;min-width:0" }, h("div", { style: "font-size:16px;font-weight:600" }, `Cairnstone NAS ${s.current}`),
          buildLine(s.installed),
          s.error ? h("div", { class: "err" }, s.error)
            : s.update_available ? h("div", {}, h("span", { class: onBranch ? "pill warn" : "pill info" },
                onBranch ? `${s.switch ? t("Switch to branch") : t("New commit on")} ${s.selected.branch}: ${(lat.commit || "").slice(0, 7)}`
                  : s.switch ? `${t("Back to the stable release")} ${lat.version}` : `Version ${lat.version} is available`),
                onBranch && lat.message ? h("div", { class: "muted", translate: "no", style: "font-size:12px;margin-top:4px;overflow-wrap:anywhere" },
                  `${(lat.date || "").slice(0, 10)} · ${lat.message}`) : null)
            : h("div", { class: "muted" }, "You are up to date."))),
      s.update_available && lat && !onBranch ? h("details", { open: true }, h("summary", { class: "muted" }, `What's new in ${lat.version}`),
        h("div", { class: "release-notes" }, lat.notes || "(no release notes)")) : null,
      h("div", { class: "toolbar", style: "margin:4px 0 0" },
        s.update_available ? h("button", { class: "btn primary", disabled: s.running, onclick: async (ev) => {
          const btn = ev.currentTarget;
          const msg = onBranch
            ? `${t("Install the development build")} ${target}?\n\n${t("EXPERIMENTAL: it is NOT signed with the Cairnstone release key - it is downloaded over HTTPS from GitHub and checked to be that commit, nothing more. Settings, packages, storage pools and data are kept, and a rollback point is saved first.")}`
            : `Update Cairnstone NAS to ${lat.version}? Settings and data are kept. The web interface restarts for a moment.`;
          if (!confirm(msg)) return;
          btn.disabled = true;                       // (no second click while it runs)
          btn.textContent = t("Updating…");
          try {
            await API.post("/api/update/start", {
              channel: s.selected.channel,
              branch: s.selected.branch,
              ref: onBranch ? lat.commit : lat.tag,
            });
            toast(t("Update started"));
          } catch (e) {
            toast(e.message);
            btn.disabled = false;
            btn.textContent = onBranch ? t("Install development build") : t("Update now");
            return;
          }
          follow("/api/update/log", (r) => {
            toast(`Cairnstone NAS ${r.current} installed - reloading`);
            setTimeout(() => location.reload(), 2500);
          });
        } }, s.running ? "Updating…" : onBranch ? t("Install development build") : "Update now") : null,
        h("button", { class: "btn", onclick: reload }, "Check again")),
      logBox,
      h("div", { class: "muted", style: "font-size:12px" }, "Command line on the NAS: ", h("span", { class: "mono" }, "sudo cairnstone update")));
  const [chan, rollback, auto] = [await channelCard(s, reload), await rollbackCard(follow), await autoUpdateCard()];
  const box = h("div", { class: "muted" }, t("Checking Debian packages…"));
  const card = (...c) => h("div", { class: "card", style: "max-width:720px;margin-bottom:14px;display:grid;gap:8px" }, ...c);
  const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);
  const sec = (title) => h("h3", { class: "pc-group", style: "margin:4px 0 0" }, t(title));
  const cmd = (c, what) => h("tr", {}, h("td", { class: "mono", translate: "no", style: "white-space:nowrap;padding-right:14px" }, c), h("td", { class: "muted" }, t(what)));
  const tabs = {
    update: [t("Cairnstone NAS Update"), () => [updCard, auto, chan]],
    debian: [t("Debian Updates"), () => [card(sec("Debian system updates"),
      note(t("Security fixes and updates for the Debian system underneath Cairnstone NAS (kernel, Samba, OpenSSL…). With automatic updates switched on (tab Cairnstone NAS Update), they install along with Cairnstone NAS's.")), box)]],
    config: [t("Configuration Backup"), () => [configBackupCard()]],
    reset: [t("System Reset"), () => [
      card(sec("Locked out?"),
        note(t("These work on the NAS's own screen and keyboard, or over SSH - when the web interface can't help any more.")),
        h("table", {}, cmd("sudo cairnstone reset-password USER", "a new password for a user, e.g. a forgotten administrator password"),
          cmd("sudo cairnstone reset-2fa USER", "turn off 2-step verification for a user who lost their phone"),
          cmd("sudo cairnstone reset-network", "every network port back to DHCP, after a network change made the NAS unreachable"),
          cmd("sudo cairnstone status", "the addresses the web interface is reachable at"))),
      card(sec("Setup wizard"), note(t("Go through the first-time setup again: server name, time zone, administrator 2-step verification, HTTPS. Nothing is erased.")),
        h("div", {}, h("button", { class: "btn", onclick: runSetupWizard }, t("Run setup wizard again")))),
      card(sec("Start over completely"), note(t("Cairnstone NAS has no one-click \"erase everything\": a NAS that wipes all drives from a web page is one stolen password away from losing everything. To start over, reinstall from the Cairnstone USB installer, then delete the storage pools you no longer want in Storage Manager - that is where data is erased, one pool at a time, with its name typed to confirm.")))]],
    recovery: [t("System Recovery"), () => [rollback,
      card(sec("Restore from a backup"), note(t("Shared folders, apps and settings come back from a backup task (to another NAS, a USB drive or the cloud): open Backup, choose the task and Restore. A configuration backup (tab Configuration Backup) restores the settings alone.")))]],
  };
  const head = h("div", { class: "vmm-tabs" }), body = h("div");
  const show = (k) => {
    head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
    body.replaceChildren(...tabs[k][1]().filter(Boolean));
  };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  p.append(h("h2", {}, t("Update & Restore")), head, body);
  show("update");
  if (s.running) follow("/api/update/log", () => setTimeout(() => location.reload(), 2500));
  const deb = await API.get("/api/update/debian").catch((e) => ({ error: e.message }));
  const debLog = h("pre", { class: "mono update-log hidden" });
  box.replaceChildren(deb.error ? h("div", { class: "err" }, deb.error) : deb.count
      ? h("div", {}, h("div", { style: "color:var(--text)" }, `${deb.count} package update(s) available`,
          deb.security?.length ? h("span", { class: "pill warn", style: "margin-left:8px" }, `${deb.security.length} security`) : null),
        h("div", { style: "font-size:12px;margin:4px 0 8px" }, deb.packages.slice(0, 30).join(", ") + (deb.count > 30 ? " …" : "")),
        h("button", { class: "btn", onclick: async () => {
          await act(() => API.post("/api/update/debian/start"), "Installing Debian updates");
          debLog.classList.remove("hidden");
          for (;;) {
            const r = await API.get("/api/update/debian/log");
            debLog.textContent = r.log; debLog.scrollTop = debLog.scrollHeight;
            if (!r.running) { toast(r.reboot_required ? "Updates installed - restart the NAS to finish" : "Debian updates installed"); break; }
            await new Promise((res) => setTimeout(res, 2500));
          }
        } }, "Install Debian updates"), debLog)
      : h("div", {}, "✓ All Debian packages are up to date."));
}

// What is installed: stable signed release or a development build (channel, branch, commit)
function buildLine(i) {
  if (!i) return null;
  const commit = i.commit ? h("a", { href: `https://github.com/RusTus/cynthology/commit/${i.commit}`, target: "_blank", rel: "noopener noreferrer",
    class: "mono", translate: "no", title: i.commit }, i.commit.slice(0, 12)) : null;
  if (i.channel === "branch") return h("div", { style: "font-size:12px;margin:2px 0" },
    h("span", { class: "pill warn" }, t("Development build")), " ", t("branch"), " ", h("b", { translate: "no" }, i.branch), " · ", t("commit"), " ", commit,
    " · ", h("span", { class: "muted" }, t("not signed")));
  if (i.channel === "stable") return h("div", { style: "font-size:12px;margin:2px 0" },
    h("span", { class: "pill ok" }, t("Stable release")), " ", i.signed ? t("signature verified") : t("signature not recorded"),
    commit ? [" · ", t("commit"), " ", commit] : null);
  return h("div", { class: "muted", style: "font-size:12px" }, t("Development install (from before builds were recorded)"));
}

// Update channel: stable signed releases (default) or a development branch of RusTus/cynthology (update.py, channel)
async function channelCard(s, reload) {
  if (!s.selected) return null;                       // (the switcher isn't installed)
  let branches = null, err = "";
  try { branches = await API.get("/api/update/branches"); } catch (e) { err = e.message; }
  const f = { channel: s.selected.channel, branch: s.selected.branch || "main" };
  const names = branches ? branches.map((b) => b.name) : [];
  if (f.branch && !names.includes(f.branch)) names.unshift(f.branch);
  const warn = h("div", { class: "note warn", style: "font-size:13px" },
    h("b", {}, t("Development builds are experimental.")), " ",
    t("They are NOT signed with the Cairnstone release key: the code is downloaded over HTTPS straight from GitHub and checked to be the exact commit shown - nothing more vouches for it. They may have bugs that stable releases don't. Settings, packages, storage pools and data are kept, a rollback point is saved before every update, and you can switch back to stable here at any time."),
    " ", t("Automatic updates are paused while you follow a branch: they only ever install signed releases."));
  const branchSel = h("select", { style: "min-width:220px", disabled: !branches, onchange: (e) => (f.branch = e.target.value) },
    names.map((n) => h("option", { value: n, selected: n === f.branch, translate: "no" }, n)));
  const sync = () => { branchSel.disabled = f.channel !== "branch" || !branches; warn.style.display = f.channel === "branch" ? "" : "none"; };
  const radio = (v, label, sub) => h("label", { class: "check", style: "align-items:flex-start" },
    h("input", { type: "radio", name: "upd-channel", checked: f.channel === v, onchange: () => { f.channel = v; sync(); } }),
    h("span", {}, h("b", {}, label), h("div", { class: "muted", style: "font-size:12px" }, sub)));
  const card = h("div", { class: "card", style: "max-width:720px;margin-top:12px;display:grid;gap:10px" },
    h("b", {}, t("Update channel")),
    radio("stable", t("Stable releases (recommended)"), t("Signed by the Cairnstone release key; the signature is checked before anything is installed.")),
    radio("branch", t("Development branch"), t("Follows a branch of the RusTus/cynthology repository on GitHub - updates are found by commit, not by version number.")),
    h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-left:26px" }, branchSel,
      h("button", { class: "btn", title: t("Refresh"), onclick: async () => {
        await act(() => API.get("/api/update/branches?refresh=true")); reload();
      } }, "⟳"),
      err ? h("span", { class: "err", style: "font-size:12px" }, err) : null),
    warn,
    h("div", { class: "toolbar", style: "margin:0" }, h("button", { class: "btn primary", onclick: async () => {
      if (f.channel === "stable" && s.selected.channel === "stable") return toast(t("Already on stable releases"));
      if (f.channel === "branch" && !confirm(`${t("Follow the development branch")} ${f.branch}?\n\n${t("Development builds are NOT signed with the Cairnstone release key and may be unstable. Nothing is installed until you press Install.")}`)) return;
      await act(() => API.put("/api/update/channel", f.channel === "stable" ? { channel: "stable" } : { channel: "branch", branch: f.branch }), "Saved");
      reload();
    } }, t("Use this channel"))),
    h("div", { class: "muted", style: "font-size:12px" }, t("Command line on the NAS:"), " ",
      h("span", { class: "mono" }, "sudo cairnstone channel branch <name>"), " · ", h("span", { class: "mono" }, "sudo cairnstone channel stable"), " · ",
      h("span", { class: "mono" }, "cairnstone channel branches")));
  sync();
  return card;
}

// Going back to the version before an update (rollback points saved by the updater; update.py)
async function rollbackCard(follow) {
  const r = await API.get("/api/update/rollback").catch(() => null);
  if (!r || !r.points.length) return null;
  return h("div", { class: "card", style: "max-width:720px;margin-top:12px" },
    h("b", {}, t("Go back to an earlier version")),
    h("div", { class: "muted", style: "font-size:12px;margin:2px 0 8px" }, t("Saved automatically before each update: the version that was installed and its settings (your files are not affected). If an update doesn't start properly, Cairnstone NAS goes back by itself.")),
    h("table", { class: "kv" }, r.points.map((pt) => h("tr", {},
      h("td", {}, h("b", {}, `Cairnstone NAS ${pt.meta.from}`),
        pt.build?.channel === "branch" ? h("span", { class: "pill warn", style: "margin-left:6px", translate: "no" }, `${pt.build.branch} @ ${(pt.build.commit || "").slice(0, 7)}`) : null,
        h("div", { class: "muted", style: "font-size:12px" },
        `${t("saved before updating to")} ${pt.meta.to} · ${new Date(pt.meta.time * 1000).toLocaleString()}`)),
      h("td", { style: "text-align:right" }, h("button", { class: "btn", disabled: r.running, onclick: async () => {
        if (!confirm(t("Go back to Cairnstone NAS") + ` ${pt.meta.from}?\n\n` + t("Its settings are put back as they were when it was saved - changes made since then are undone. Your files are not affected. The web interface restarts."))) return;
        await act(() => API.post(`/api/update/rollback/${encodeURIComponent(pt.id)}`), "Going back…");
        follow("/api/update/log", (x) => { toast(`Cairnstone NAS ${x.current} - reloading`); setTimeout(() => location.reload(), 2500); });
      } }, `${t("Go back to")} ${pt.meta.from}`))))));
}

// Automatic updates (backend update.py: hourly timer, acts in the chosen window, never while busy)
async function autoUpdateCard() {
  const a = await API.get("/api/update/auto").catch(() => null);
  if (!a) return null;
  const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  const box = h("div", { class: "card", style: "max-width:720px;margin-top:12px" });
  const draw = () => box.replaceChildren(
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: a.enabled, onchange: (e) => { a.enabled = e.target.checked; draw(); } }),
      h("b", {}, t("Install Cairnstone NAS updates automatically"))),
    a.enabled ? h("div", { class: "toolbar", style: "margin:6px 0 0;flex-wrap:wrap" },
      h("select", { onchange: (e) => { a.frequency = e.target.value; draw(); } }, [["daily", "Every night"], ["weekly", "Once a week"]].map(([k, l]) => h("option", { value: k, selected: a.frequency === k }, l))),
      a.frequency === "weekly" ? h("select", { onchange: (e) => (a.day = +e.target.value) }, DAYS.map((d, i) => h("option", { value: i, selected: a.day === i }, d))) : null,
      h("span", { class: "muted" }, t("at")), h("input", { type: "time", value: a.time, onchange: (e) => (a.time = e.target.value) })) : null,
    a.enabled ? h("label", { class: "check", style: "margin-top:6px" }, h("input", { type: "checkbox", checked: a.debian, onchange: (e) => (a.debian = e.target.checked) }),
      t("Also install Debian's system updates (security fixes)")) : null,
    h("div", { class: "muted", style: "font-size:12px" }, t("Updates are checked against the release signature, and never installed while a backup, cloud sync, virus scan, RAID rebuild or open file transfer is running - it then tries again an hour later. You get a notification afterwards.")),
    a.last_check ? h("div", { class: "muted", style: "font-size:12px" }, `${t("Last check")}: ${new Date(a.last_check * 1000).toLocaleString()} - ${a.last_result}`) : null,
    h("div", { class: "toolbar", style: "margin:6px 0 0" }, h("button", { class: "btn primary", onclick: () => act(() => API.put("/api/update/auto", a), "Saved") }, "Save")));
  draw();
  return box;
}

// Let's Encrypt: a trusted certificate for a public name (renews by itself).
function leBox(reload) {
  const f = { domains: "", email: "" };
  const out = h("div");
  API.get("/api/ddns").then((d) => { if (!f.domains && d.entries[0]) { f.domains = d.entries[0].hostname; dom.value = f.domains; } }).catch(() => {});
  const dom = h("input", { placeholder: "mynas.duckdns.org  nas.example.com", oninput: (e) => (f.domains = e.target.value) });
  return h("div", { class: "form", style: "max-width:720px" },
    h("div", { class: "muted" }, "Browsers trust it without warnings. Needs a public name pointing at your internet address (see External Access → DDNS) ",
      "and your router forwarding ", h("b", {}, "port 80"), " to this NAS while the certificate is issued or renewed (automatic, every ~60 days)."),
    h("label", {}, "Name(s), separated by spaces", dom),
    h("label", {}, "Email for expiry warnings (optional)", h("input", { type: "email", oninput: (e) => (f.email = e.target.value.trim()) })),
    h("div", {}, h("button", { class: "btn primary", onclick: async (e) => {
      e.target.disabled = true;
      try {
        const r = await API.post("/api/security/cert/letsencrypt", { domains: f.domains.split(/[\s,]+/).filter(Boolean), email: f.email });
        if (r.job && await ctJob(out, r.job)) {
          out.append(h("div", { class: "note" }, "✓ Certificate installed. The web interface restarts in a few seconds - reconnecting…"));
          await new Promise((res) => setTimeout(res, 4000)); await waitForServer(); reload();
        }
      } catch (ex) { toast("Error: " + ex.message); }
      e.target.disabled = false;
    } }, "Get certificate")), out);
}

// ---------- Firewall ----------
async function cpFirewall(p, part = "all") {
  const d = await API.get("/api/firewall");
  const cfg = { enabled: d.enabled, default: d.default, rules: d.rules.map((r) => ({ ...r })),
    autoblock: { ...d.autoblock, trusted: [...d.autoblock.trusted], denied: [...(d.autoblock.denied || [])] } };
  const reload = () => { p.replaceChildren(); cpFirewall(p, part); };
  const rulesPart = part !== "protection", protPart = part !== "rules";
  const box = h("div");
  const myNet = /^\d+\.\d+\.\d+\.\d+$/.test(d.your_ip) ? d.your_ip.split(".").slice(0, 3).join(".") + ".0/24" : d.your_ip;
  const svcPick = (r) => h("div", { style: "display:flex;flex-wrap:wrap;gap:4px 12px" },
    Object.entries(d.services).map(([k, label]) => h("label", { class: "check", style: "font-size:13px" },
      h("input", { type: "checkbox", checked: r.services.includes(k), onchange: (e) => { r.services = e.target.checked ? [...r.services, k] : r.services.filter((x) => x !== k); } }), label)));
  function draw() {
    box.replaceChildren(
      rulesPart ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: cfg.enabled, onchange: (e) => { cfg.enabled = e.target.checked; draw(); } }), h("b", {}, t("Turn on the firewall"))) : null,
      rulesPart && cfg.enabled ? h("div", { class: "form", style: "margin-top:10px" },
        h("label", {}, "Traffic that no rule matches", h("select", { onchange: (e) => { cfg.default = e.target.value; draw(); } },
          h("option", { value: "allow", selected: cfg.default === "allow" }, "Allow (only the deny rules block anything)"),
          h("option", { value: "deny", selected: cfg.default === "deny" }, "Deny (only what the rules allow gets through - most secure)"))),
        h("h3", { class: "pc-group" }, "Rules (checked from top to bottom; the first match decides)"),
        ...cfg.rules.map((r, i) => h("div", { class: "card", style: "margin-bottom:10px" },
          h("div", { class: "toolbar", style: "margin:0" },
            h("label", { class: "check" }, h("input", { type: "checkbox", checked: r.enabled, onchange: (e) => (r.enabled = e.target.checked) }), "On"),
            h("select", { onchange: (e) => (r.action = e.target.value) }, h("option", { value: "allow", selected: r.action === "allow" }, "Allow"), h("option", { value: "deny", selected: r.action === "deny" }, "Deny")),
            h("input", { value: r.source, placeholder: "from: anyone (or IP / subnet, e.g. 192.168.1.0/24)", style: "flex:1;min-width:220px", oninput: (e) => (r.source = e.target.value.trim()) }),
            h("button", { class: "btn", disabled: i === 0, title: "Move up", onclick: () => { cfg.rules.splice(i - 1, 0, cfg.rules.splice(i, 1)[0]); draw(); } }, "↑"),
            h("button", { class: "btn danger", onclick: () => { cfg.rules.splice(i, 1); draw(); } }, "Remove")),
          svcPick(r),
          h("div", { class: "toolbar", style: "margin:6px 0 0" },
            h("input", { value: r.ports, placeholder: "other ports, e.g. 8080, 9000-9100", style: "flex:1", oninput: (e) => (r.ports = e.target.value) }),
            h("select", { onchange: (e) => (r.protocol = e.target.value) }, [["tcp", "TCP"], ["udp", "UDP"], ["both", "TCP + UDP"]].map(([v, l]) => h("option", { value: v, selected: r.protocol === v }, l))),
            h("input", { value: r.note || "", placeholder: "note", style: "width:160px", oninput: (e) => (r.note = e.target.value) })),
          !r.services.length && !r.ports ? h("div", { class: "muted", style: "font-size:12px" }, "No service or port selected: this rule matches all traffic from the source.") : null)),
        h("div", { class: "toolbar" },
          h("button", { class: "btn", onclick: () => { cfg.rules.push({ enabled: true, action: "allow", services: [], ports: "", protocol: "tcp", source: "", note: "" }); draw(); } }, "+ Add rule"),
          h("button", { class: "btn", onclick: () => { cfg.rules.unshift({ enabled: true, action: "allow", services: [], ports: "", protocol: "tcp", source: myNet, note: "my local network" }); draw(); } }, `+ Allow everything from my network (${myNet})`))) : null,
      protPart ? h("h3", { class: "pc-group", style: "margin-top:18px" }, t("Auto-block")) : null,
      protPart ? h("div", { class: "form" },
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: cfg.autoblock.enabled, onchange: (e) => (cfg.autoblock.enabled = e.target.checked) }),
          "Block an address completely after repeated failed sign-ins (works even with the firewall off)"),
        h("div", { class: "toolbar", style: "margin:0" },
          h("label", {}, "Failed sign-ins ", h("input", { type: "number", min: 2, value: cfg.autoblock.attempts, style: "width:70px", oninput: (e) => (cfg.autoblock.attempts = +e.target.value) })),
          h("label", {}, "within (minutes) ", h("input", { type: "number", min: 1, value: cfg.autoblock.within_minutes, style: "width:80px", oninput: (e) => (cfg.autoblock.within_minutes = +e.target.value) })),
          h("label", {}, "block for (minutes, 0 = until removed) ", h("input", { type: "number", min: 0, value: cfg.autoblock.block_minutes, style: "width:90px", oninput: (e) => (cfg.autoblock.block_minutes = +e.target.value) }))),
        h("label", {}, "Never block (addresses or subnets, separated by spaces)", h("input", { value: cfg.autoblock.trusted.join(" "), placeholder: myNet,
          oninput: (e) => (cfg.autoblock.trusted = e.target.value.split(/[\s,]+/).filter(Boolean)) })),
        d.blocked.length ? h("div", {}, h("div", { class: "muted" }, "Blocked now:"),
          h("table", {}, d.blocked.map((b) => h("tr", {}, h("td", { class: "mono" }, b.ip), h("td", { class: "muted" }, b.expires_in ? `${Math.round(b.expires_in / 60)} min left` : "until removed"),
            h("td", {}, h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/firewall/unblock", { ip: b.ip }), "Unblocked"); reload(); } }, "Unblock")))))) : null) : null,
      protPart ? h("h3", { class: "pc-group", style: "margin-top:18px" }, t("Allow and block lists")) : null,
      protPart ? h("div", { class: "form" },
        h("label", {}, t("Block list: never let these in (addresses or subnets, separated by spaces)"), h("textarea", { rows: 3, placeholder: "203.0.113.7 198.51.100.0/24",
          oninput: (e) => (cfg.autoblock.denied = e.target.value.split(/[\s,]+/).filter(Boolean)) }, cfg.autoblock.denied.join(" "))),
        h("div", { class: "muted", style: "font-size:12px" }, t("Blocked completely - every service, even with the firewall off. The allow list is \"Never block\" above: it only exempts addresses from auto-block."))) : null,
      h("div", { class: "toolbar", style: "margin-top:16px" }, h("button", { class: "btn primary", onclick: applyFw }, "Apply"), h("button", { class: "btn", onclick: reload }, "Cancel")));
  }
  async function applyFw() {
    try { await API.put("/api/firewall", cfg); } catch (e) { return toast("Error: " + e.message); }
    const overlay = h("div", { class: "wiz" }, h("div", { class: "wiz-card" }, h("h2", {}, "Applying firewall rules…"),
      h("p", { class: "muted" }, "Checking that this browser can still reach the NAS. If it can't, the previous rules come back in 90 seconds by themselves.")));
    document.body.append(overlay);
    await new Promise((r) => setTimeout(r, 3000));
    for (let i = 0; i < 20; i++) {
      try { await API.post("/api/firewall/confirm"); overlay.remove(); toast("Firewall rules saved"); return reload(); }
      catch (e) { if (/nothing to confirm/.test(e.message)) { overlay.remove(); toast("The change was rolled back"); return reload(); } }
      await new Promise((r) => setTimeout(r, 2000));
    }
    overlay.remove(); toast("Could not reach the NAS - it will restore the previous rules by itself");
  }
  p.append(part === "all" ? h("h2", {}, "Firewall") : null,
    !d.available ? h("div", { class: "note warn" }, "nftables isn't installed yet - update Cairnstone NAS (Control Panel → Update).") : null,
    d.pending ? h("div", { class: "note warn" }, "A firewall change is waiting for confirmation. ",
      h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/firewall/confirm"), "Confirmed"); reload(); } }, "Keep these rules")) : null,
    h("div", { class: "muted", style: "margin-bottom:12px" }, `You are connecting from ${d.your_ip}. Rules that would block you from this page are refused. `,
      "Container ports published by Docker are not covered by these rules."),
    box);
  draw();
}

// ---------- External Access: Tailscale (backend remote.py) ----------
async function cpRemote(box) {
  let r;
  try { r = await API.get("/api/remote"); } catch (e) { box.replaceChildren(h("div", { class: "err" }, e.message)); return; }
  const again = () => cpRemote(box);
  const jobBox = h("div", { style: "margin-top:8px" });
  const intro = h("p", { class: "muted" }, "Your phone and laptop reach the NAS from anywhere through Tailscale - also when your internet provider gives you no public address. Install the Tailscale app on them and sign in with the same account. Free for home use; or use your own Headscale server.");
  if (!r.installed) {
    box.replaceChildren(intro, h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async (e) => {
      e.target.disabled = true;
      try { const j = await API.post("/api/remote/install"); if (j.job && !(await ctJob(jobBox, j.job))) { e.target.disabled = false; return; } again(); }
      catch (err) { e.target.disabled = false; toast(err.message); }
    } }, "Install Tailscale")), jobBox);
    return;
  }
  const server = h("input", { value: r.login_server || "", placeholder: "https://headscale.example.com", style: "width:100%" });
  const key = h("input", { type: "password", placeholder: t("optional"), autocomplete: "off", style: "width:100%" });
  const trust = h("input", { type: "checkbox", checked: r.trust !== false });
  const trustRow = h("label", { class: "check" }, trust, t("Devices in your Tailscale network may use everything, like your home network (the firewall doesn't limit them)"));
  if (r.enabled && r.state === "Running") {
    trust.onchange = () => act(() => API.put("/api/remote/trust", { trust: trust.checked }), "Saved");
    box.replaceChildren(
      h("div", { class: "note" }, "✓ ", t("Connected"), r.tailnet ? h("span", {}, " · ", h("b", { translate: "no" }, r.tailnet)) : null),
      h("table", {}, h("tr", {}, h("th", {}, "Open the NAS at"), h("td", {}, (r.addresses || []).map((a) => h("div", {}, h("a", { href: a + "/", target: "_blank", rel: "noopener", translate: "no", class: "mono" }, a))))),
        h("tr", {}, h("th", {}, "Address"), h("td", { class: "mono" }, (r.ips || []).join(", ")))),
      trustRow,
      h("div", { class: "toolbar" },
        h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/remote/disconnect"), "Remote access off"); again(); } }, "Turn off"),
        h("button", { class: "btn danger", onclick: async () => { if (!confirm(t("Remove this NAS from your Tailscale network? You'll sign in again to turn it back on."))) return; await act(() => API.post("/api/remote/disconnect?logout=true"), "Signed out"); again(); } }, "Sign out")));
    return;
  }
  const waiting = r.enabled && r.auth_url;
  box.replaceChildren(intro,
    waiting ? h("div", { class: "note warn" }, t("Sign in to add this NAS to your Tailscale network:"), " ",
      h("a", { href: r.auth_url, target: "_blank", rel: "noopener noreferrer", translate: "no" }, r.auth_url)) : null,
    r.enabled && !waiting ? h("div", { class: "muted" }, t("Connecting…"), r.state ? ` (${r.state})` : "") : null,
    h("div", { class: "form", style: "margin-top:8px" },
      h("label", {}, "Login server", server, h("span", { class: "muted", style: "font-size:12px" }, "Empty: Tailscale's service. Your own Headscale: its https:// address.")),
      h("label", {}, "Auth key", key, h("span", { class: "muted", style: "font-size:12px" }, "Joins without signing in (a pre-auth key from Tailscale's admin console or Headscale).")),
      trustRow,
      h("div", { class: "toolbar" },
        h("button", { class: "btn primary", onclick: async (e) => {
          e.target.disabled = true;
          try { await API.post("/api/remote/connect", { login_server: server.value.trim(), auth_key: key.value.trim(), trust: trust.checked }); }
          catch (err) { e.target.disabled = false; toast(err.message); return; }
          for (let i = 0; i < 40; i++) {             // (the sign-in link or the connection appears within seconds)
            await new Promise((res) => setTimeout(res, 1500));
            const s = await API.get("/api/remote").catch(() => null);
            if (s && (s.auth_url || s.state === "Running")) break;
          }
          again();
        } }, waiting ? "Try again" : "Connect"),
        r.enabled ? h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/remote/disconnect"), "Remote access off"); again(); } }, "Cancel") : null)));
  if (waiting) setTimeout(() => { if (box.isConnected) again(); }, 5000);     // (picks up the sign-in when it's done)
}

// ---------- External Access: DDNS ----------
async function cpExternal(p) {
  const d = await API.get("/api/ddns");
  const reload = () => { p.replaceChildren(); cpExternal(p); };
  const when = (t) => (t ? new Date(t * 1000).toLocaleString() : "-");
  const remoteBox = h("div", {});
  cpRemote(remoteBox);
  p.append(h("h2", {}, "External Access"),
    h("div", { class: "note" }, "DDNS gives this NAS a fixed name (e.g. mynas.duckdns.org) that follows your internet connection's changing address. ",
      "To reach the NAS from outside, also forward ports on your router - only what you need (e.g. 5001 for this interface, 80 for Let's Encrypt) - and use the Firewall. ",
      "A VPN (e.g. WireGuard on your router) is safer than opening ports."),
    h("h3", { class: "pc-group", style: "margin-top:16px" }, "Remote access without opening ports (Tailscale)"),
    remoteBox,
    h("h3", { class: "pc-group", style: "margin-top:16px" }, "DDNS"),
    d.entries.length ? h("table", {},
      h("tr", {}, h("th", {}, "Host name"), h("th", {}, "Provider"), h("th", {}, "Address"), h("th", {}, "Status"), h("th", {})),
      d.entries.map((e) => h("tr", {}, h("td", {}, h("b", { translate: "no" }, e.hostname)), h("td", {}, d.providers[e.provider]),
        h("td", { class: "mono" }, e.ip || "-"),
        h("td", {}, e.last_error ? h("span", { class: "err" }, e.last_error) : h("span", { class: "pill ok" }, "Normal"),
          h("div", { class: "muted", style: "font-size:12px" }, `checked ${when(e.last_check)}`)),
        h("td", { style: "white-space:nowrap" }, h("button", { class: "btn", onclick: () => ddnsDialog(d, e, reload) }, "Edit"), " ",
          h("button", { class: "btn danger", onclick: async () => { if (!confirm(`Remove ${e.hostname}?`)) return; await act(() => API.del(`/api/ddns/${e.id}`), "Removed"); reload(); } }, "Remove")))))
      : h("p", { class: "muted" }, "No DDNS host name yet."),
    h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: () => ddnsDialog(d, null, reload) }, "+ Add"),
      d.entries.length ? h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/ddns/refresh"), "Updated"); reload(); } }, "Update now") : null));
}

function ddnsDialog(d, e, done) {
  const f = e ? { ...e, token: "", password: "" } : { provider: "duckdns", hostname: "", username: "", password: "", token: "", server: "", enabled: true };
  const err = h("div", { class: "err" });
  const fields = h("div", { class: "form", style: "padding:0" });
  const inp = (label, k, attrs = {}) => h("label", {}, label, h("input", { value: f[k] || "", oninput: (ev) => (f[k] = ev.target.value.trim()), ...attrs }));
  const draw = () => fields.replaceChildren(
    inp("Host name", "hostname", { placeholder: f.provider === "duckdns" ? "mynas.duckdns.org" : "nas.example.com" }),
    f.provider === "custom" ? inp("Update server", "server", { placeholder: "members.dyndns.org" }) : null,
    ["duckdns", "cloudflare"].includes(f.provider)
      ? inp(f.provider === "duckdns" ? "Token (from duckdns.org)" : "API token (Cloudflare: My Profile → API Tokens → Edit zone DNS)", "token",
          { type: "password", autocomplete: "off", placeholder: e?.has_token ? "(unchanged)" : "" })
      : [inp("Username", "username", { autocomplete: "off" }), inp("Password", "password", { type: "password", autocomplete: "new-password", placeholder: e?.has_password ? "(unchanged)" : "" })]);
  draw();
  const close = modal(e ? `Edit ${e.hostname}` : "Add DDNS host name", h("div", { class: "form", style: "padding:0" },
    h("label", {}, "Provider", h("select", { onchange: (ev) => { f.provider = ev.target.value; draw(); } },
      Object.entries(d.providers).map(([k, l]) => h("option", { value: k, selected: f.provider === k }, l)))),
    fields, err), [
    ["Cancel", () => close()],
    ["Save", async (ev) => {
      err.textContent = ""; ev.target.disabled = true;
      try {
        const r = await API.post("/api/ddns", f);
        if (r.last_error) { err.textContent = r.last_error; ev.target.disabled = false; done(); return; }
        close(); toast(`${r.hostname} → ${r.ip}`); done();
      } catch (ex) { err.textContent = ex.message; ev.target.disabled = false; }
    }, "primary"]]);
}

// User home service: a private "home" folder for every user (with optional size limits).
function homesBox(reload) {
  const box = h("div", { class: "muted" }, "Loading…");
  Promise.all([API.get("/api/shares/homes/status"), API.get("/api/storage/pools")]).then(([st, pools]) => {
    const f = { enabled: st.enabled, pool_id: st.pool_id || pools[0]?.id, default_user_quota_gb: st.default_user_quota_gb || 0 };
    box.className = "";
    box.replaceChildren(h("div", { class: "form" },
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: st.enabled, onchange: (e) => (f.enabled = e.target.checked) }),
        "Give every user a private home folder (\\\\NAS\\home over SMB, “home” in File Station)"),
      !st.enabled ? h("label", {}, "Location", h("select", { onchange: (e) => (f.pool_id = +e.target.value) }, pools.map((x) => h("option", { value: x.id }, x.label)))) : null,
      h("label", {}, "Default size limit per user in GB (0 = none; for new home folders)", h("input", { type: "number", min: 0, value: f.default_user_quota_gb, style: "width:140px",
        oninput: (e) => (f.default_user_quota_gb = +e.target.value || 0) })),
      h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/shares/homes", f), "Saved"); reload(); } }, "Save")),
      st.enabled ? h("table", {}, h("tr", {}, h("th", {}, "User"), h("th", {}, "Home folder used"), h("th", {}, "Limit"), h("th", {})),
        Object.entries(st.users).map(([u, x]) => h("tr", {}, h("td", { translate: "no" }, u), h("td", {}, x.usage ? fmtBytes(x.usage.used) : "-"),
          h("td", {}, x.quota_gb ? `${x.quota_gb} GB` : "none"),
          h("td", {}, h("button", { class: "btn", onclick: async () => {
            const v = prompt(`Home folder size limit for ${u} in GB (0 = none):`, String(x.quota_gb || 0)); if (v === null) return;
            await act(() => API.put(`/api/shares/homes/quota/${u}`, { quota_gb: +v || 0 }), "Limit saved"); reload();
          } }, "Set limit"))))) : null,
      h("div", { class: "muted", style: "font-size:12px" }, "Size limits apply per folder: a user's home folder, or a whole shared folder (Shared Folders → Limit). ",
        "Btrfs has no limit across all folders for one user.")));
  }).catch((e) => { box.textContent = e.message; });
  return box;
}

// ---------- Task Scheduler ----------
async function cpTasks(p) {
  const [d, disks, shares, users] = await Promise.all([API.get("/api/tasks"), API.get("/api/storage/disks"), API.get("/api/shares"), API.get("/api/users").catch(() => [])]);
  const reload = () => { p.replaceChildren(); cpTasks(p); };
  const when = (t) => (t ? new Date(t * 1000).toLocaleString() : "-");
  p.append(h("div", { class: "toolbar" }, h("h2", { style: "margin:0;flex:1" }, "Task Scheduler"),
      h("button", { class: "btn primary", onclick: () => taskEditor(p, null, { disks, shares, users, kinds: d.kinds }, reload) }, "+ Create")),
    d.tasks.length ? h("table", {},
      h("tr", {}, h("th", {}, "Task"), h("th", {}, "Type"), h("th", {}, "Schedule"), h("th", {}, "Last run"), h("th", {})),
      d.tasks.map((t) => h("tr", {},
        h("td", {}, h("b", {}, t.name), t.enabled ? null : h("span", { class: "pill", style: "margin-left:6px" }, "off")),
        h("td", {}, d.kinds[t.kind]),
        h("td", {}, t.when, t.next ? h("div", { class: "muted", style: "font-size:12px" }, `next: ${t.next}`) : null),
        h("td", {}, t.running ? h("span", { class: "pill info" }, "running…") : t.last
          ? [h("span", { class: "pill " + (t.last.exit_code === 0 ? "ok" : "bad") }, t.last.exit_code === 0 ? "OK" : `failed (${t.last.exit_code})`),
             h("div", { class: "muted", style: "font-size:12px" }, when(t.last.started))] : h("span", { class: "muted" }, "never")),
        h("td", { style: "white-space:nowrap" },
          h("button", { class: "btn", onclick: async () => { const r = await act(() => API.post(`/api/tasks/${t.id}/run`), "Task started"); setTimeout(reload, 2500); } }, "Run now"), " ",
          h("button", { class: "btn", onclick: () => taskHistory(t) }, "Results"), " ",
          h("button", { class: "btn", onclick: () => taskEditor(p, t, { disks, shares, users, kinds: d.kinds }, reload) }, "Edit"), " ",
          h("button", { class: "btn danger", onclick: async () => { if (!confirm(`Delete task ${t.name}?`)) return; await act(() => API.del(`/api/tasks/${t.id}`), "Deleted"); reload(); } }, "Delete")))))
      : h("p", { class: "muted" }, "No scheduled tasks yet. Tip: a monthly extended S.M.A.R.T. test catches failing drives early."),
    h("p", { class: "muted", style: "font-size:12px" }, "Failed runs send an alert (Control Panel → Notifications). Missed runs (NAS switched off) run at the next start."));
}

async function taskHistory(t) {
  const hs = await API.get(`/api/tasks/${t.id}/history`);
  modal(`Results: ${t.name}`, hs.length ? h("div", { style: "max-height:60vh;overflow:auto;display:grid;gap:10px" }, hs.map((e) => h("div", {},
    h("div", {}, h("span", { class: "pill " + (e.exit_code === 0 ? "ok" : "bad") }, e.exit_code === 0 ? "OK" : `exit ${e.exit_code}`), " ",
      new Date(e.started * 1000).toLocaleString(), h("span", { class: "muted" }, ` · ${e.duration}s`)),
    e.output ? h("pre", { class: "mono", style: "white-space:pre-wrap;background:var(--panel-2);padding:8px;border-radius:6px;margin:4px 0 0;font-size:12px;max-height:200px;overflow:auto" }, e.output) : null)))
    : h("p", { class: "muted" }, "Not run yet."));
}

function taskEditor(p, t, ctx, done) {
  const f = t ? JSON.parse(JSON.stringify(t)) : { name: "", kind: "smart", enabled: true, notify_on_failure: true,
    schedule: { every: "monthly", time: "03:00", days: ["sun"], day_of_month: 1 }, script: "#!/bin/bash\n", user: "root",
    test: "long", disks: [], shares: [], older_than_days: 30 };
  const err = h("div", { class: "err" });
  const body = h("div", { class: "form", style: "padding:0" });
  const sch = h("div", { class: "toolbar", style: "margin:0;flex-wrap:wrap" });
  const drawSch = () => {
    const s = f.schedule;
    sch.replaceChildren(
      h("select", { onchange: (e) => { s.every = e.target.value; drawSch(); } },
        [["hourly", "Every hour"], ["daily", "Every day"], ["weekly", "Every week"], ["monthly", "Every month"], ["boot", "At startup"]].map(([v, l]) => h("option", { value: v, selected: s.every === v }, l))),
      s.every === "weekly" ? h("span", { style: "display:flex;gap:6px" }, ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map((dd) => h("label", { class: "check", style: "font-size:13px" },
        h("input", { type: "checkbox", checked: s.days.includes(dd), onchange: (e) => { s.days = e.target.checked ? [...s.days, dd] : s.days.filter((x) => x !== dd); } }), dd.charAt(0).toUpperCase() + dd.slice(1)))) : null,
      s.every === "monthly" ? h("label", {}, "on day ", h("input", { type: "number", min: 1, max: 28, value: s.day_of_month, style: "width:70px", oninput: (e) => (s.day_of_month = +e.target.value) })) : null,
      s.every !== "boot" ? h("label", {}, s.every === "hourly" ? "at minute " : "at ", h("input", { type: "time", value: s.time, oninput: (e) => (s.time = e.target.value) })) : null);
  };
  const draw = () => {
    drawSch();
    body.replaceChildren(
      h("label", {}, "Name", h("input", { value: f.name, placeholder: f.kind === "smart" ? "Monthly drive check" : "", oninput: (e) => (f.name = e.target.value) })),
      t ? null : h("label", {}, "Type", h("select", { onchange: (e) => { f.kind = e.target.value; draw(); } },
        Object.entries(ctx.kinds).map(([k, l]) => h("option", { value: k, selected: f.kind === k }, l)))),
      h("div", {}, h("div", { class: "muted", style: "font-size:13px;margin-bottom:4px" }, "When"), sch),
      f.kind === "script" ? [
        h("label", {}, "Run as", h("select", { onchange: (e) => (f.user = e.target.value) },
          [h("option", { value: "root", selected: f.user === "root" }, "root (administrator)"), ...ctx.users.map((u) => h("option", { value: u.name, selected: f.user === u.name, translate: "no" }, u.name))])),
        h("label", {}, "Script (bash)", h("textarea", { class: "mono", rows: 8, spellcheck: "false", style: "font-size:13px", oninput: (e) => (f.script = e.target.value) }, f.script))] : null,
      f.kind === "smart" ? [
        h("label", {}, "Test", h("select", { onchange: (e) => (f.test = e.target.value) },
          h("option", { value: "short", selected: f.test === "short" }, "Short (about 2 minutes)"),
          h("option", { value: "long", selected: f.test === "long" }, "Extended (reads the whole drive - hours; the NAS stays usable)"))),
        h("div", {}, h("div", { class: "muted", style: "font-size:13px" }, "Drives (none ticked = all data drives)"),
          ctx.disks.filter((dk) => dk.serial).map((dk) => h("label", { class: "check" },
            h("input", { type: "checkbox", checked: f.disks.includes(dk.serial), onchange: (e) => { f.disks = e.target.checked ? [...f.disks, dk.serial] : f.disks.filter((x) => x !== dk.serial); } }),
            `${dk.name} - ${dk.model || "?"} (${dk.serial})`)))] : null,
      f.kind === "recycle" ? [
        h("label", {}, "Delete items that have been in the recycle bin for at least (days; 0 = everything)",
          h("input", { type: "number", min: 0, value: f.older_than_days, style: "width:100px", oninput: (e) => (f.older_than_days = +e.target.value) })),
        h("div", {}, h("div", { class: "muted", style: "font-size:13px" }, "Shared folders (none ticked = all)"),
          ctx.shares.filter((s) => s.recycle_bin).map((s) => h("label", { class: "check" },
            h("input", { type: "checkbox", checked: f.shares.includes(s.name), onchange: (e) => { f.shares = e.target.checked ? [...f.shares, s.name] : f.shares.filter((x) => x !== s.name); } }), s.name)))] : null,
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), "Enabled"),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.notify_on_failure, onchange: (e) => (f.notify_on_failure = e.target.checked) }), "Alert me when it fails"),
      err);
  };
  draw();
  const close = modal(t ? `Edit ${t.name}` : "Create task", body, [["Cancel", () => close()], ["Save", async (e) => {
    err.textContent = ""; e.target.disabled = true;
    try { await API.post("/api/tasks", f); close(); toast("Task saved"); done(); }
    catch (ex) { err.textContent = ex.message; e.target.disabled = false; }
  }, "primary"]]);
}

// Who may use a shared folder: read/write and read-only lists of users and @groups (local or domain).
async function permsDialog(s, done) {
  const [users, groups] = await Promise.all([API.get("/api/users").catch(() => []), API.get("/api/users/groups").catch(() => [])]);
  const v = { write: s.write_users.join("\n"), read: s.read_users.join("\n"), hidden: !!s.hidden, hide_unreadable: !!s.hide_unreadable };
  const err = h("div", { class: "err" });
  const wTa = h("textarea", { rows: 4, class: "mono", style: "font-size:13px", oninput: (e) => (v.write = e.target.value) }, v.write);
  const rTa = h("textarea", { rows: 3, class: "mono", style: "font-size:13px", oninput: (e) => (v.read = e.target.value) }, v.read);
  const add = (ta, key, name) => { const lines = ta.value.split("\n").map((x) => x.trim()).filter(Boolean); if (!lines.includes(name)) lines.push(name); ta.value = v[key] = lines.join("\n"); };
  const names = [...groups.filter((g) => ["users", "cairnstone-admin"].includes(g.name) || g.members.length).map((g) => "@" + g.name), ...users.map((u) => u.name)];
  const chips = (ta, key) => h("div", { style: "display:flex;gap:4px;flex-wrap:wrap" },
    names.map((n) => h("button", { class: "btn", type: "button", translate: "no", style: "padding:1px 8px;font-size:12px", onclick: () => add(ta, key, n) }, "+ " + n)));
  const close = modal(`Permissions: ${s.name}`, h("div", { class: "form", style: "padding:0" },
    h("div", { class: "muted", style: "font-size:12px" }, "One per line. A name starting with @ is a group (e.g. @users = all local users). ",
      "On a domain: CORP\\alice or @CORP\\Domain Users."),
    domainSearch((n) => add(wTa, "write", n)),
    h("label", {}, "Read/write", wTa), chips(wTa, "write"),
    h("label", {}, "Read-only", rTa), chips(rTa, "read"),
    visibilityChecks(v),
    err), [["Cancel", () => close()], ["Save", async (e) => {
      err.textContent = ""; e.target.disabled = true;
      const split = (x) => x.split("\n").map((y) => y.trim()).filter(Boolean);
      try {
        await API.put(`/api/shares/${s.name}/permissions`, { write_users: split(v.write), read_users: split(v.read) });
        await API.put(`/api/shares/${encodeURIComponent(s.name)}/visibility`, { hidden: v.hidden, hide_unreadable: v.hide_unreadable });
        close(); toast("Permissions saved"); done();
      }
      catch (ex) { err.textContent = ex.message; e.target.disabled = false; }
    }, "primary"]]);
}

// "Hide this shared folder in My Network Places" / "Hide sub-folders and files from users without permissions" (SMB)
function visibilityChecks(v) {
  return h("div", { style: "display:grid;gap:6px;margin-top:6px" },
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!v.hidden, onchange: (e) => (v.hidden = e.target.checked) }),
      t("Hide this shared folder in “My Network Places” (it still opens at \\\\NAS\\name for those allowed)")),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!v.hide_unreadable, onchange: (e) => (v.hide_unreadable = e.target.checked) }),
      t("Hide sub-folders and files from users without permissions")));
}

// Search domain users/groups (only shown when the NAS is joined to a domain); click adds to read/write.
function domainSearch(onPick) {
  const box = h("div");
  API.get("/api/directory").then((d) => {
    if (!d.joined) return;
    const res = h("div", { style: "display:flex;gap:4px;flex-wrap:wrap" });
    let timer;
    box.append(h("label", {}, `Find in domain ${d.domain}`, h("input", { placeholder: "name of a user or group", oninput: (e) => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const r = await API.get(`/api/directory/lookup?q=${encodeURIComponent(e.target.value)}`).catch(() => ({ users: [], groups: [] }));
        res.replaceChildren(...r.groups.map((g) => h("button", { class: "btn", type: "button", translate: "no", style: "padding:1px 8px;font-size:12px", onclick: () => onPick("@" + g) }, "+ @" + g)),
          ...r.users.map((u) => h("button", { class: "btn", type: "button", translate: "no", style: "padding:1px 8px;font-size:12px", onclick: () => onPick(u) }, "+ " + u)));
      }, 300);
    } })), res);
  }).catch(() => {});
  return box;
}

// ---------- Domain/LDAP ----------
async function cpDomain(p) {
  const d = await API.get("/api/directory");
  const reload = () => { p.replaceChildren(); cpDomain(p); };
  p.append(h("h2", {}, "Domain/LDAP"));
  if (!d.available) p.append(h("div", { class: "note warn" }, "The domain software isn't installed yet - update Cairnstone NAS (Control Panel → Update)."));
  if (d.joined) {
    const row = (k, v) => h("tr", {}, h("th", { style: "width:200px" }, k), h("td", {}, v));
    p.append(h("table", { class: "kv" },
        row("Domain", h("b", { translate: "no" }, d.domain)), row("NetBIOS name", h("span", { translate: "no" }, d.workgroup)),
        row("Status", h("span", { class: "pill " + (d.healthy ? "ok" : "bad") }, d.healthy ? "Connected" : "Problem")),
        d.detail && !d.healthy ? row("", h("span", { class: "err" }, d.detail)) : null,
        d.dc ? row("Domain controller", d.dc) : null,
        row("NAS administrators", h("span", { translate: "no" }, `${d.workgroup}\\${d.admin_group}`))),
      h("div", { class: "note", style: "margin-top:12px" }, "Domain users sign in here as ", h("b", { translate: "no" }, `${d.workgroup}\\name`),
        " and on Windows with their usual domain login. Give them access in Shared Folders → Permissions (e.g. ",
        h("span", { class: "mono", translate: "no" }, `@${d.workgroup}\\Domain Users`), ")."),
      h("div", { class: "toolbar", style: "margin-top:14px" }, h("button", { class: "btn danger", onclick: async () => {
        const user = prompt("Leave the domain.\n\nTo also remove this NAS's computer account from the domain, enter a domain admin user name (or leave empty):", "");
        if (user === null) return;
        const pw = user ? prompt(`Password for ${user}:`) : "";
        if (!confirm("Domain users lose access to this NAS. Continue?")) return;
        await act(() => API.post("/api/directory/leave", { username: user, password: pw || "" }), "Left the domain"); reload();
      } }, "Leave domain")));
    return;
  }
  const f = { domain: "", workgroup: "", username: "Administrator", password: "", admin_group: "Domain Admins", dns: "" };
  const err = h("div", { class: "err" });
  const inp = (label, k, attrs = {}) => h("label", {}, label, h("input", { value: f[k], oninput: (e) => (f[k] = e.target.value.trim()), ...attrs }));
  p.append(h("div", { class: "note" }, "Join an Active Directory domain (Windows Server or Samba AD) so domain users can use this NAS with their domain accounts. ",
      "This NAS's clock must be within 5 minutes of the domain controller's."),
    h("div", { class: "form", style: "max-width:600px;margin-top:12px" },
      inp("Domain (DNS name)", "domain", { placeholder: "corp.example.com" }),
      inp("NetBIOS domain name (optional)", "workgroup", { placeholder: "CORP" }),
      inp("Domain controller's IP address as DNS server (optional)", "dns", { placeholder: "192.168.1.10" }),
      inp("Domain account allowed to join computers", "username"),
      h("label", {}, "Password", h("input", { type: "password", autocomplete: "off", oninput: (e) => (f.password = e.target.value) })),
      inp("Domain group whose members administer this NAS", "admin_group"),
      err,
      h("div", {}, h("button", { class: "btn primary", onclick: async (e) => {
        err.textContent = ""; e.target.disabled = true; e.target.textContent = "Joining…";
        try { await API.post("/api/directory/join", f); toast(`Joined ${f.domain}`); reload(); }
        catch (ex) { err.textContent = ex.message; e.target.disabled = false; e.target.textContent = "Join"; }
      } }, "Join"))),
    h("p", { class: "muted", style: "font-size:12px" }, "Plain LDAP servers (without Samba support) can't provide Windows file sharing logins, so only Active Directory is offered."));
}

// ---------- VPN Server (WireGuard) ----------
function cpVpnTabs(p, tab = "server") {
  const tabs = { server: [t("VPN Server"), (b) => cpVpn(b)], client: [t("VPN Client"), (b) => cpVpnClient(b)] };
  const head = h("div", { class: "vmm-tabs" }), body = h("div");
  const show = (k) => {
    head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
    body.replaceChildren(); tabs[k][1](body);
  };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  p.append(h("h2", {}, "VPN"), head, body);
  show(tab);
}

// VPN Client (backend vpnclient.py): the NAS - or only chosen apps - through a VPN provider
async function cpVpnClient(p) {
  const d = await API.get("/api/vpnclient");
  const reload = () => { p.replaceChildren(); cpVpnClient(p); };
  const box = (...c) => h("div", { class: "card", style: "max-width:760px;margin-bottom:14px;display:grid;gap:8px" }, ...c);
  const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);
  const sec = (title) => h("h3", { class: "pc-group", style: "margin:4px 0 0" }, t(title));
  const f = { enabled: d.enabled, source: d.source, provider: d.provider, server: d.server, country: d.country, username: d.username,
    password: null, custom: null, mode: d.mode, killswitch: d.killswitch,
    packages: [...d.apps.packages], containers: [...d.apps.containers], sources: [...d.apps.sources] };
  const st = d.status;
  const ago = (ts) => { const s = Math.round(Date.now() / 1000 - ts); return s < 3600 ? `${Math.round(s / 60)} min` : s < 172800 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} ${t("days")}`; };

  const statusBox = box(sec("Status"),
    h("div", {}, !d.enabled ? h("span", { class: "muted" }, t("Off"))
      : st.connected ? h("span", { class: "pill ok" }, `${t("Connected")}${st.since ? ` · ${ago(st.since)}` : ""}`)
      : st.running ? h("span", { class: "pill warn" }, t("Connecting…")) : h("span", { class: "pill bad" }, t("Not connected")),
      d.enabled && st.connected ? [" ", h("button", { class: "btn", onclick: async (e) => {
        e.target.disabled = true;
        try { const r = await API.get("/api/vpnclient/check"); e.target.replaceWith(h("span", {}, `${t("The internet sees")}: `, h("b", { class: "mono" }, r.ip))); }
        catch (x) { toast(x.message); e.target.disabled = false; }
      } }, t("Check the address the internet sees"))] : null),
    d.enabled && !st.connected && st.log.length ? h("details", {}, h("summary", { class: "muted" }, t("Connection log")),
      h("pre", { class: "mono update-log" }, st.log.join("\n"))) : null);

  // where to connect
  const serverBox = h("div", { style: "display:grid;gap:8px" });
  let list = null;
  const drawServers = async () => {
    if (f.source !== "provider") return serverBox.replaceChildren();
    const prov = d.providers.find((x) => x.id === f.provider);
    serverBox.replaceChildren(h("span", { class: "muted" }, t("Loading the provider's server list…")));
    try { list = await API.get(`/api/vpnclient/servers/${f.provider}`); }
    catch (e) { return serverBox.replaceChildren(h("div", { class: "err" }, e.message)); }
    const byCountry = {};
    for (const s of list) (byCountry[s.country || s.place] ||= { name: s.country_name, items: [] }).items.push(s);
    if (!f.country || !byCountry[f.country]) f.country = Object.keys(byCountry).find((k) => /^(US|United States)$/.test(k)) || Object.keys(byCountry)[0];
    const srvSel = h("select");
    const drawSrv = () => {
      const items = byCountry[f.country]?.items || [];
      if (!f.server.startsWith("auto:") && !items.some((x) => x.id === f.server)) f.server = `auto:${f.country}`;
      if (f.server.startsWith("auto:")) f.server = `auto:${f.country}`;
      srvSel.replaceChildren(h("option", { value: `auto:${f.country}`, selected: f.server.startsWith("auto:") }, `${t("Automatic - any server here")} (${items.length})`),
        ...items.map((x) => h("option", { value: x.id, selected: f.server === x.id, translate: "no" }, `${x.place} - ${x.label}`)));
      srvSel.onchange = (e) => (f.server = e.target.value);
    };
    drawSrv();
    serverBox.replaceChildren(
      h("label", {}, t("Country"), h("select", { onchange: (e) => { f.country = e.target.value; drawSrv(); } },
        Object.entries(byCountry).sort((a, b) => a[1].name.localeCompare(b[1].name)).map(([k, v]) => h("option", { value: k, selected: f.country === k }, `${v.name} (${v.items.length})`)))),
      h("label", {}, t("Server"), srvSel),
      prov.free ? h("div", { class: "note warn" }, t("VPN Gate servers are run by volunteers for a university research project: free, but anyone can run one and many keep logs (the list shows how long). Fine for getting around region blocks - not for privacy.")) :
        [note(`${t("Sign in with")} ${t(prov.login)}.`), h("label", {}, t("User name"), h("input", { value: f.username, autocomplete: "off", oninput: (e) => (f.username = e.target.value) })),
         h("label", {}, `${t("Password")}${d.has_password ? ` (${t("saved - leave empty to keep it")})` : ""}`, h("input", { type: "password", autocomplete: "new-password", oninput: (e) => (f.password = e.target.value) }))]);
  };
  const customBox = h("div", { style: "display:grid;gap:8px" });
  const drawCustom = () => customBox.replaceChildren(f.source !== "custom" ? null : h("div", { style: "display:grid;gap:8px" },
    note(t("An OpenVPN file (.ovpn) or a WireGuard file (.conf) from any provider - e.g. Proton VPN, Mullvad or Windscribe, which only hand them out after you sign in to their website. Commands inside a file (up/down scripts, PostUp…) are never run.")),
    h("input", { type: "file", accept: ".ovpn,.conf,.txt", onchange: async (e) => { const file = e.target.files[0]; if (file) { f.custom = await file.text(); toast(t("File loaded - Save to use it")); } } }),
    d.has_custom ? note(`${t("A file is saved")} (${d.custom_kind === "wg" ? "WireGuard" : "OpenVPN"}).`) : null,
    h("label", {}, t("User name (OpenVPN files that ask for one)"), h("input", { value: f.username, autocomplete: "off", oninput: (e) => (f.username = e.target.value) })),
    h("label", {}, t("Password"), h("input", { type: "password", autocomplete: "new-password", oninput: (e) => (f.password = e.target.value) }))));
  const where = box(sec("Connect to"),
    h("label", {}, t("VPN provider"), h("select", { onchange: (e) => {
      const v = e.target.value; if (v === "custom") f.source = "custom"; else { f.source = "provider"; f.provider = v; f.server = ""; f.country = ""; }
      drawServers(); drawCustom();
    } }, d.providers.map((x) => h("option", { value: x.id, selected: f.source === "provider" && f.provider === x.id }, x.name)),
      h("option", { value: "custom", selected: f.source === "custom" }, t("Another provider - upload its file")))),
    serverBox, customBox);
  drawServers(); drawCustom();

  // what goes through it
  const appsBox = h("div", { style: "display:grid;gap:8px" });
  const pick = (arr, name, label) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: arr.includes(name),
    onchange: (e) => { if (e.target.checked) arr.push(name); else arr.splice(arr.indexOf(name), 1); } }), h("span", { translate: "no" }, label));
  const drawApps = () => appsBox.replaceChildren(f.mode !== "selected" ? note(t("Everything the NAS sends to the internet goes through the VPN: downloads, apps, containers, updates, backups to the cloud. Your home network is reached directly, and connections that come in from the internet - your router's port forwards and DDNS name - keep working: their answers go back the normal way."))
    : h("div", { style: "display:grid;gap:10px" },
      note(t("Only what you tick goes through the VPN; everything else - your DDNS name, web pages, remote access, updates - uses your normal internet connection. What goes through the VPN can never leave any other way: if the VPN is down, it has no internet at all.")),
      h("b", {}, t("Packages")), d.packages.length ? h("div", { style: "display:flex;flex-wrap:wrap;gap:4px 16px" }, d.packages.map((x) => pick(f.packages, x.name, x.label))) : note(t("No packages installed.")),
      h("b", {}, t("Docker containers")), d.containers.length ? h("div", { style: "display:flex;flex-wrap:wrap;gap:4px 16px" },
        d.containers.map((x) => x.host_network ? h("span", { class: "muted", title: t("Uses the NAS's own network - choose 'everything' or move it to its own network") }, `${x.name} (${t("host network")})`) : pick(f.containers, x.name, x.name))) : note(t("No containers.")),
      h("label", {}, t("Addresses of this NAS whose traffic goes through the VPN (e.g. an extra IP or a second network port - separated by spaces)"),
        h("input", { value: f.sources.join(" "), placeholder: "10.1.1.240", oninput: (e) => (f.sources = e.target.value.split(/[\s,]+/).filter(Boolean)) }))));
  drawApps();
  const what = box(sec("What goes through the VPN"),
    h("label", { class: "check" }, h("input", { type: "radio", name: "vpnmode", checked: f.mode === "all", onchange: () => { f.mode = "all"; drawApps(); ks(); } }), h("b", {}, t("Everything the NAS sends to the internet"))),
    h("label", { class: "check" }, h("input", { type: "radio", name: "vpnmode", checked: f.mode === "selected", onchange: () => { f.mode = "selected"; drawApps(); ks(); } }), h("b", {}, t("Only the apps I choose"))),
    appsBox);
  const ksBox = h("div");
  const ks = () => ksBox.replaceChildren(f.mode !== "all" ? null : h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.killswitch, onchange: (e) => (f.killswitch = e.target.checked) }),
    t("Kill switch: when the VPN is down, the NAS reaches nothing on the internet (your home network still works)")));
  ks();

  p.append(statusBox, where, what,
    box(sec("Turn on"),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), h("b", {}, t("Connect through the VPN"))),
      ksBox,
      note(t("DNS look-ups still go to your usual DNS server (your router). Inbound connections are not affected. VPN Server (the other tab) keeps working too.")),
      h("div", {}, h("button", { class: "btn primary", onclick: async (e) => {
        e.target.disabled = true;
        try { await act(() => API.put("/api/vpnclient", f), f.enabled ? t("Connecting…") : t("Saved")); setTimeout(reload, f.enabled ? 6000 : 500); }
        catch { e.target.disabled = false; }
      } }, t("Save")))));
}

async function cpVpn(p) {
  const d = await API.get("/api/vpn");
  const reload = () => { p.replaceChildren(); cpVpn(p); };
  const f = { enabled: d.enabled, subnet: d.subnet, port: d.port, endpoint: d.endpoint || d.suggested_endpoint || "", dns: d.dns || "" };
  const ago = (t) => { if (!t) return "never"; const s = Math.round(Date.now() / 1000 - t); return s < 120 ? `${s} s ago` : s < 7200 ? `${Math.round(s / 60)} min ago` : new Date(t * 1000).toLocaleString(); };
  const inp = (label, k, attrs = {}) => h("label", {}, label, h("input", { value: f[k], oninput: (e) => (f[k] = attrs.type === "number" ? +e.target.value : e.target.value.trim()), ...attrs }));
  p.append(
    !d.available ? h("div", { class: "note warn" }, "WireGuard isn't installed yet - update Cairnstone NAS (Control Panel → Update).") : null,
    h("div", { class: "note" }, "WireGuard lets your phone and laptop reach this NAS and your home network from anywhere, encrypted - ",
      "safer than opening ports for each service. On your router, forward ", h("b", {}, `UDP port ${d.port}`), " to this NAS; that is the only port needed."),
    d.firewall_warning ? h("div", { class: "note warn", style: "margin-top:8px" }, d.firewall_warning) : null,
    h("div", { class: "form", style: "max-width:640px;margin-top:12px" },
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), h("b", {}, "Turn on the VPN server"),
        d.enabled ? h("span", { class: "pill " + (d.running ? "ok" : "bad"), style: "margin-left:8px" }, d.running ? "running" : "not running") : null),
      inp("Public address devices connect to (your DDNS name or public IP)", "endpoint", { placeholder: "mynas.duckdns.org" }),
      h("div", { class: "toolbar", style: "margin:0" }, inp("UDP port", "port", { type: "number", style: "width:110px" }), inp("VPN subnet", "subnet", { style: "width:160px" })),
      inp("DNS server for devices (optional; default: the one this NAS uses)", "dns", { placeholder: "192.168.1.1" }),
      h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/vpn", f), "VPN settings saved"); reload(); } }, "Save"))),
    h("h3", { class: "pc-group", style: "margin-top:20px" }, "Devices"),
    d.peers.length ? h("table", {},
      h("tr", {}, h("th", {}, "Device"), h("th", {}, "Address"), h("th", {}, "Mode"), h("th", {}, "Last seen"), h("th", {}, "Traffic"), h("th", {})),
      d.peers.map((x) => h("tr", {},
        h("td", {}, h("b", { translate: "no" }, x.name), x.enabled ? null : h("span", { class: "pill", style: "margin-left:6px" }, "off")),
        h("td", { class: "mono" }, x.address),
        h("td", {}, x.full_tunnel ? "All traffic" : "Home network"),
        h("td", {}, x.online ? h("span", { class: "pill ok" }, "connected") : h("span", { class: "muted" }, ago(x.handshake)),
          x.endpoint && x.online ? h("div", { class: "muted mono", style: "font-size:11px" }, x.endpoint) : null),
        h("td", { class: "muted", style: "font-size:12px" }, `↓ ${fmtBytes(x.tx)} ↑ ${fmtBytes(x.rx)}`),
        h("td", { style: "white-space:nowrap" },
          h("button", { class: "btn", onclick: () => vpnConfigDialog(x.id) }, "Show config"), " ",
          h("button", { class: "btn", onclick: async () => { await act(() => API.put(`/api/vpn/peers/${x.id}`, { enabled: !x.enabled }), x.enabled ? "Device turned off" : "Device turned on"); reload(); } }, x.enabled ? "Turn off" : "Turn on"), " ",
          h("button", { class: "btn danger", onclick: async () => { if (!confirm(`Remove ${x.name}? It can't connect any more.`)) return; await act(() => API.del(`/api/vpn/peers/${x.id}`), "Device removed"); reload(); } }, "Remove")))))
      : h("p", { class: "muted" }, "No devices yet."),
    h("div", { class: "toolbar" }, h("button", { class: "btn primary", disabled: !d.enabled, onclick: () => {
      const v = { name: "", full_tunnel: false };
      const err = h("div", { class: "err" });
      const close = modal("Add a device", h("div", { class: "form", style: "padding:0" },
        h("label", {}, "Device name", h("input", { placeholder: "Alice's phone", oninput: (e) => (v.name = e.target.value) })),
        h("label", { class: "check" }, h("input", { type: "radio", name: "tun", checked: true, onchange: () => (v.full_tunnel = false) }),
          h("div", {}, h("b", {}, "Home network only"), h("div", { class: "muted" }, "Reach the NAS and devices at home; everything else uses the device's own internet."))),
        h("label", { class: "check" }, h("input", { type: "radio", name: "tun", onchange: () => (v.full_tunnel = true) }),
          h("div", {}, h("b", {}, "All traffic through home"), h("div", { class: "muted" }, "Safer on public Wi-Fi: the device browses as if it were at home."))),
        err), [["Cancel", () => close()], ["Add", async (e) => {
          err.textContent = ""; e.target.disabled = true;
          try { const r = await API.post("/api/vpn/peers", v); close(); reload(); vpnConfigDialog(r.id); }
          catch (ex) { err.textContent = ex.message; e.target.disabled = false; }
        }, "primary"]]);
    } }, "+ Add device")));
}

async function vpnConfigDialog(id) {
  const c = await API.get(`/api/vpn/peers/${id}/config`);
  modal(`VPN for ${c.name}`, h("div", { class: "form", style: "padding:0" },
    h("ol", { class: "wiz-list" },
      h("li", {}, "Install the WireGuard app (iPhone/Android: app store; Windows/Mac/Linux: wireguard.com)."),
      h("li", {}, "Phone: tap + → Scan from QR code. Computer: import the downloaded file.")),
    c.qr_svg ? h("div", { class: "qr", html: c.qr_svg, style: "background:#fff;padding:10px;border-radius:8px;width:max-content;margin:auto" }) : null,
    h("details", {}, h("summary", { class: "muted" }, "Show the configuration text"),
      h("pre", { class: "mono", style: "white-space:pre-wrap;font-size:12px;background:var(--panel-2);padding:10px;border-radius:8px", translate: "no" }, c.config)),
    h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: () => {
      const a = h("a", { href: URL.createObjectURL(new Blob([c.config], { type: "text/plain" })), download: `${c.name.replace(/[^A-Za-z0-9._-]/g, "_")}.conf` });
      document.body.append(a); a.click(); a.remove();
    } }, "Download .conf")),
    h("div", { class: "note warn" }, "This contains the device's private key - anyone with it can connect. Don't share it.")), [["Done", null, "primary"]]);
}

// Application Privileges: one rule per file service (everyone / only these / everyone except), plus networks.
async function cpPrivileges(p) {
  const [d, users, groups] = await Promise.all([API.get("/api/privileges"), API.get("/api/users"), API.get("/api/users/groups")]);
  const summary = (r) => {
    const who = [...r.users, ...r.groups.map((g) => t("group") + " " + g)].join(", ") || t("nobody");
    const base = r.mode === "all" ? t("Everyone") : r.mode === "allow" ? `${t("Only")}: ${who}` : `${t("Everyone except")}: ${who}`;
    return r.networks.length ? `${base} · ${t("from")} ${r.networks.join(", ")}` : base;
  };
  p.append(h("h2", {}, "Application Privileges"),
    h("p", { class: "muted" }, "Choose who may use each file service, and from which networks. Administrators always keep access, ",
      "so you can't lock yourself out. Shared-folder permissions still apply on top of this."),
    h("table", {}, Object.entries(d.apps).map(([k, label]) => h("tr", {},
      h("td", {}, h("b", {}, label), h("div", { class: "muted", style: "font-size:12px", translate: "no" }, summary(d.rules[k]))),
      h("td", { style: "text-align:right" }, h("button", { class: "btn", onclick: () => edit(k, label, d.rules[k]) }, "Edit"))))));

  function edit(app, label, r0) {
    const r = { ...r0, users: [...r0.users], groups: [...r0.groups] };
    const box = h("div", { class: "form" });
    const nets = h("textarea", { rows: 3, placeholder: "192.168.1.0/24\n10.8.0.0/24" }, r.networks.join("\n"));
    const pickList = (items, key) => h("div", { style: "display:flex;flex-wrap:wrap;gap:4px 14px;max-height:140px;overflow:auto" },
      items.map((n) => h("label", { class: "check", style: "font-size:13px", translate: "no" },
        h("input", { type: "checkbox", checked: r[key].includes(n), onchange: (e) => { r[key] = e.target.checked ? [...r[key], n] : r[key].filter((x) => x !== n); } }), n)));
    const draw = () => box.replaceChildren(
      h("div", { class: "disk-pick" }, [["all", "Everyone"], ["allow", "Only the users and groups below"], ["deny", "Everyone except the users and groups below"]].map(([v, l]) =>
        h("label", {}, h("input", { type: "radio", name: "privmode", checked: r.mode === v, onchange: () => { r.mode = v; draw(); } }), l))),
      r.mode !== "all" ? h("div", {}, h("div", { style: "font-size:13px;color:var(--muted);margin:4px 0" }, t("Users")),
        pickList(users.filter((u) => !u.groups.includes("cairnstone-admin")).map((u) => u.name), "users")) : null,
      r.mode !== "all" ? h("div", {}, h("div", { style: "font-size:13px;color:var(--muted);margin:4px 0" }, t("Groups")),
        pickList(groups.map((g) => g.name).filter((g) => g !== "cairnstone-admin" && !users.some((u) => u.name === g)), "groups")) : null,
      h("label", {}, "Only from these networks (one per line; empty = from anywhere)", nets),
      app === "smb" ? h("div", { class: "note warn" }, "For SMB, a network limit applies to every account, administrators included - keep your own network in the list.") : null,
      app === "sftp" ? h("div", { class: "muted", style: "font-size:12px" }, "SFTP rules apply when SFTP for users is on (Control Panel > File Services).") : null);
    draw();
    const err = h("div", { class: "err" });
    const close = modal(`${label}`, h("div", {}, box, err), [["Cancel", null], ["Save", async () => {
      try {
        await API.put(`/api/privileges/${app}`, { mode: r.mode, users: r.users, groups: r.groups, networks: nets.value.split(/[\s,]+/).filter(Boolean) });
        close(); toast(t("Saved")); p.replaceChildren(); cpPrivileges(p);
      } catch (e) { err.textContent = e.message; }
    }, "primary"]]);
  }
}

// Login Portal: the sign-in page (title, message, background), the NAS's own domain, HTTPS redirect and HSTS.
async function cpPortal(p, tab = "page") {
  const [s, ap] = await Promise.all([API.get("/api/portal/settings"), API.get("/api/portal/apps").catch(() => ({ apps: [], containers: [], nas: {} }))]);
  const v = { ...s };
  const title = h("input", { value: s.title, maxlength: 60, placeholder: "Cairnstone NAS" });
  const msg = h("textarea", { rows: 3, maxlength: 400, placeholder: t("e.g. Welcome! Sign in with your family account.") }, s.message);
  const showHost = h("input", { type: "checkbox", checked: s.show_host });
  const domain = h("input", { value: s.domain, placeholder: "nas.example.com" });
  const extPort = h("input", { type: "number", min: 0, max: 65535, value: s.external_port || "", placeholder: String(s.https_port), style: "max-width:140px" });
  const hsts = h("input", { type: "checkbox", checked: s.hsts, disabled: !s.trusted_cert });
  const redirect = h("input", { type: "checkbox", checked: s.https_redirect });
  const walls = h("div", { class: "wall-grid" });
  const fileIn = h("input", { type: "file", accept: "image/*", style: "display:none", onchange: async () => {
    const f = fileIn.files[0]; if (!f) return;
    try {
      await API.raw("PUT", "/api/portal/background", await shrinkImage(f, 2560, 1600));
      v.background = "custom"; v.has_background = true; drawWalls(); toast(t("Picture uploaded - click Save to use it"));
    } catch (e) { toast(e.message); }
  } });
  const drawWalls = () => walls.replaceChildren(
    ...Object.entries(WALLPAPERS).map(([k, bg]) => h("button", { class: "wall" + (v.background === k ? " on" : ""), title: t(k[0].toUpperCase() + k.slice(1)),
      style: `background:${bg || "linear-gradient(135deg, var(--bg1), var(--bg2))"}`, onclick: () => { v.background = k; drawWalls(); } })),
    h("button", { class: "wall add" + (v.background === "custom" ? " on" : ""), title: t("Your own picture"),
      style: v.has_background ? `background:center/cover url("/api/portal/background?${Date.now()}")` : "",
      onclick: () => (v.has_background && v.background !== "custom" ? (v.background = "custom", drawWalls()) : fileIn.click()) }, v.has_background ? "" : "+"));
  drawWalls();
  const save = async () => {
    await act(() => API.put("/api/portal/settings", { title: title.value, message: msg.value, background: v.background, show_host: showHost.checked,
      domain: domain.value.trim(), external_port: +extPort.value || 0, hsts: hsts.checked }), "Saved");
  };
  const host = location.hostname.includes(":") ? `[${location.hostname}]` : location.hostname;
  const link = (u, label) => h("a", { href: u, target: "_blank", rel: "noopener", class: "mono", translate: "no" }, label || u);
  const appsTab = () => [
    h("div", { class: "muted", style: "margin-bottom:10px" }, t("Every web app on this NAS and where to find it. The short address works from any browser that reaches the NAS: it forwards to the app's own port, so there is nothing to remember.")),
    h("div", { class: "vmm-table" }, h("table", {},
      h("tr", {}, ["Application", "Address", "Short address", "Status"].map((c) => h("th", {}, t(c)))),
      h("tr", {}, h("td", {}, h("b", {}, "Cairnstone NAS")),
        h("td", {}, link(`http://${host}:${ap.nas.http_port}/`), h("br"), link(`https://${host}:${ap.nas.https_port}/`)),
        h("td", { class: "muted" }, "-"), h("td", {}, h("span", { class: "pill ok" }, t("Running")))),
      ap.apps.map((a) => h("tr", {}, h("td", {}, h("b", {}, a.name), a.kind === "package" ? h("div", { class: "muted", style: "font-size:12px" }, t("package")) : null),
        h("td", {}, a.url ? link(a.url) : h("span", { class: "muted" }, t("no web page"))),
        h("td", {}, a.url ? link(location.origin + a.alias, `${location.host}${a.alias}`) : "-"),
        h("td", {}, h("span", { class: "pill " + (a.running ? "ok" : "warn") }, a.running ? t("Running") : t(a.status || "Stopped"))))))),
    ap.apps.length ? null : h("p", { class: "muted" }, t("No apps installed yet - Package Center > Apps has one-click apps such as Jellyfin, Immich and Home Assistant.")),
    ap.containers.length ? h("h3", { class: "pc-group", style: "margin-top:18px" }, t("Other containers with web ports")) : null,
    ap.containers.length ? h("div", { class: "vmm-table" }, h("table", {},
      h("tr", {}, ["Container", "Ports", "Status"].map((c) => h("th", {}, t(c)))),
      ap.containers.map((c) => h("tr", {}, h("td", {}, h("b", { translate: "no" }, c.name), h("div", { class: "muted", style: "font-size:12px" }, c.image)),
        h("td", {}, ...c.ports.flatMap((pt, i) => (i ? [" · ", link(`http://${host}:${pt}/`, String(pt))] : [link(`http://${host}:${pt}/`, String(pt))]))),
        h("td", {}, h("span", { class: "pill " + (c.state === "running" ? "ok" : "") }, c.state)))))) : null,
    h("div", { class: "muted", style: "font-size:12px;margin-top:10px" }, t("An app's port is part of how it was installed: change it in Container Manager (the app's project, ports). Apps that use the host network, like Jellyfin, set their port in their own settings."))];
  const pageTab = () => [
    h("h3", { class: "pc-group" }, "Sign-in page"),
    h("div", { class: "form" },
      h("label", {}, "Title", title),
      h("label", {}, "Welcome message", msg),
      h("label", { class: "check" }, showHost, t("Show the server's address under the title"))),
    h("div", { style: "font-size:13px;color:var(--muted);margin:12px 0 6px" }, t("Background")), walls, fileIn,
    h("div", { class: "toolbar", style: "margin-top:12px" }, h("button", { class: "btn primary", onclick: save }, "Save"),
      h("a", { class: "btn", href: "/", target: "_blank", rel: "noopener", onclick: (e) => { e.preventDefault(); window.open(location.origin + "/?preview-login", "_blank", "noopener"); } }, "Preview"),
      v.has_background ? h("button", { class: "btn", onclick: async () => { await act(() => API.del("/api/portal/background"), "Picture removed"); p.replaceChildren(); cpPortal(p, "page"); } }, "Remove picture") : null)];
  const advTab = () => [
    h("h3", { class: "pc-group" }, "Your domain"),
    h("div", { class: "form" },
      h("label", {}, "Domain name of this NAS", domain,
        h("span", { class: "muted", style: "font-size:12px" }, t("The name you reach the NAS by from the internet (your DDNS name or your own domain). Sharing links use it."))),
      h("label", {}, "HTTPS port people reach from outside", extPort,
        h("span", { class: "muted", style: "font-size:12px" }, t("Only if your router forwards a different port (e.g. 443 → 5001)."))),
      h("label", { class: "check" }, redirect, t("Redirect HTTP connections to HTTPS")),
      h("label", { class: "check" }, hsts, t("HSTS: browsers that visited your domain will only ever use HTTPS for it")),
      h("div", { class: "muted", style: "font-size:12px" }, s.trusted_cert
        ? t("HSTS is sent only when the NAS is opened by the domain name above. Note: it then applies to every port of that name - Web Station sites on it must also use HTTPS.")
        : t("HSTS needs a trusted certificate for your domain (Let's Encrypt or your own, Control Panel > Security).")),
      h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async () => {
        await save();
        if (redirect.checked !== s.https_redirect) {
          await act(() => API.put("/api/security", { https_redirect: redirect.checked }));
          s.https_redirect = redirect.checked;
          if (redirect.checked && location.protocol === "http:") switchToHttps(false);
        }
      } }, "Save")))];
  const tabs = { page: [t("Sign-in page"), pageTab], apps: [t("Applications"), appsTab], advanced: [t("Advanced"), advTab] };
  const head = h("div", { class: "vmm-tabs" }), body = h("div");
  const show = (k) => {
    head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
    body.replaceChildren(...tabs[k][1]().filter(Boolean));
  };
  head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => show(k) }, l)));
  p.append(h("h2", {}, t("Login Portal")), head, body);
  show(tabs[tab] ? tab : "page");
}

// SNMP: read-only status for monitoring tools (v2c community and/or v3 user).
async function cpSnmp(p) {
  const s = await API.get("/api/snmp");
  const en = h("input", { type: "checkbox", checked: s.enabled });
  const v2 = h("input", { type: "checkbox", checked: s.v2c });
  const comm = h("input", { value: s.community, placeholder: t("e.g. nas-monitor-7f3"), autocomplete: "off" });
  const v3 = h("input", { type: "checkbox", checked: s.v3 });
  const user = h("input", { value: s.user, placeholder: "monitor", autocomplete: "off" });
  const apw = h("input", { type: "password", autocomplete: "new-password", placeholder: s.has_v3_secrets ? t("(unchanged)") : "" });
  const ppw = h("input", { type: "password", autocomplete: "new-password", placeholder: s.has_v3_secrets ? t("(unchanged)") : "" });
  const nets = h("textarea", { rows: 3, placeholder: s.default_networks.join("\n") }, s.networks.join("\n"));
  const loc = h("input", { value: s.location, maxlength: 100 });
  const contact = h("input", { value: s.contact, maxlength: 100 });
  const err = h("div", { class: "err" });
  p.append(h("h2", {}, "SNMP"),
    h("p", { class: "muted" }, "Lets monitoring tools (PRTG, LibreNMS, Zabbix, Home Assistant…) read the NAS's status: CPU, memory, network, volumes. ",
      "Read-only - nothing can be changed over SNMP."),
    s.enabled ? h("div", { class: "note" + (s.running ? "" : " warn") }, s.running ? t("✓ SNMP is running (UDP port 161).") : t("SNMP is on but not running - save again to restart it.")) : null,
    h("div", { class: "form" },
      h("label", { class: "check" }, en, h("b", {}, t("Turn on SNMP"))),
      h("label", { class: "check" }, v2, t("SNMP v1/v2c (a community name - sent unencrypted, for your local network)")),
      h("label", {}, "Community", comm),
      h("label", { class: "check" }, v3, t("SNMP v3 (user name and passwords, encrypted - recommended)")),
      h("label", {}, "v3 user name", user),
      h("label", {}, "Authentication password (SHA-256)", apw),
      h("label", {}, "Encryption password (AES)", ppw),
      h("label", {}, "Who may ask (networks, one per line; empty = this NAS's local networks)", nets),
      h("label", {}, "Location", loc),
      h("label", {}, "Contact", contact), err,
      h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async (e) => {
        err.textContent = ""; e.target.disabled = true;
        try {
          await API.put("/api/snmp", { enabled: en.checked, v2c: v2.checked, community: comm.value.trim(), v3: v3.checked, user: user.value.trim(),
            auth_pw: apw.value, priv_pw: ppw.value, networks: nets.value.split(/[\s,]+/).filter(Boolean), location: loc.value, contact: contact.value });
          toast(t("Saved")); p.replaceChildren(); cpSnmp(p);
        } catch (x) { err.textContent = x.message; e.target.disabled = false; }
      } }, "Save")),
      h("div", { class: "muted", style: "font-size:12px" }, t("If the firewall is on, allow the SNMP service (UDP 161) from your monitoring server."))));
}


async function cpWall(p) {
  const s = await API.get("/api/wall");
  const f = { ...s, jellyfin_key: null, camera_ids: [...(s.camera_ids || [])], photo_albums: [...(s.photo_albums || [])] };
  const cams = await API.get("/api/surveillance").then((r) => r.cameras || []).catch(() => []);
  const albums = await API.get("/api/photos/albums").catch(() => []);
  const err = h("div", { class: "err" });
  const host = location.hostname.includes(":") ? `[${location.hostname}]` : location.hostname;
  const link = s.path ? `http://${host}:${s.port}${s.path}` : "";
  const chk = (key, label) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!f[key], onchange: (e) => (f[key] = e.target.checked) }), label);
  p.append(h("h2", {}, "Wall display"),
    h("p", { class: "muted" }, t("A read-only status page for a TV or a spare screen: health, space, CPU and temperature, what Jellyfin is playing, downloads and copies running, backup results, and which devices are connected - with a quick check whether anything looks unusual (a new device, a connection from outside, failed sign-ins). Nothing can be changed from it.")),
    s.enabled && link ? h("div", { class: "note" }, h("div", {}, t("Open this link on the TV's browser (anyone with the link can see the page):")),
      h("div", { style: "display:flex;gap:8px;align-items:center;margin-top:6px;flex-wrap:wrap" },
        h("a", { href: link, target: "_blank", rel: "noopener", class: "mono", translate: "no", style: "word-break:break-all" }, link),
        h("button", { class: "btn", onclick: () => navigator.clipboard.writeText(link).then(() => toast(t("Copied"))) }, t("Copy")),
        h("button", { class: "btn", onclick: async () => { if (confirm(t("Make a new link? Screens showing the old one go blank."))) { await API.post("/api/wall/new-link"); p.replaceChildren(); cpWall(p); } } }, t("New link")))) : null,
    h("div", { class: "form" },
      chk("enabled", h("b", {}, t("Turn on the wall display"))),
      h("div", { style: "display:flex;gap:12px;flex-wrap:wrap" },
        h("label", {}, t("Port"), h("input", { type: "number", min: 1024, max: 65535, value: f.port, style: "width:110px", oninput: (e) => (f.port = +e.target.value) })),
        h("label", { style: "flex:1;min-width:220px" }, t("Name on the screen (empty = the server name)"), h("input", { value: f.title, maxlength: 60, oninput: (e) => (f.title = e.target.value) }))),
      chk("lan_only", t("Only answer on the local network (and Tailscale)")),
      chk("show_users", t("Show user names (off: devices only - better for a screen others can see)")),
      h("label", {}, t("Jellyfin address"), h("input", { value: f.jellyfin_url, oninput: (e) => (f.jellyfin_url = e.target.value) })),
      h("label", {}, t("Jellyfin API key (Jellyfin: Dashboard › API Keys › +), for “Now playing”"),
        h("input", { type: "password", autocomplete: "new-password", placeholder: s.has_jellyfin_key ? t("(unchanged)") : "", oninput: (e) => (f.jellyfin_key = e.target.value) })),
      chk("posters", t("Show poster art for what's playing")),
      chk("frames", t("Show a still from what's playing (a new frame every 30 seconds, only while a screen is open; never saved)")),
      h("div", { style: "display:flex;gap:12px;flex-wrap:wrap;margin-left:24px" },
        h("label", {}, t("Stills only for"), h("select", { onchange: (e) => (f.frames_max_rating = e.target.value) },
          ...[["", t("Any rating")], ["pg13", t("Up to PG-13 / TV-14")], ["pg", t("Up to PG / TV-PG")], ["g", t("G / TV-G only")]]
            .map(([v, l]) => h("option", { value: v, selected: f.frames_max_rating === v }, l)))),
        h("label", { style: "flex:1;min-width:220px" }, t("Never show stills for these Jellyfin users (comma-separated)"),
          h("input", { value: (f.frames_hide_users || []).join(", "), oninput: (e) => (f.frames_hide_users = e.target.value.split(",").map((x) => x.trim()).filter(Boolean)) }))),
      h("div", { class: "muted", style: "font-size:12px;margin-left:24px" }, t("With a rating limit, titles without a rating get no still. These limits don't affect poster art.")),
      chk("recent", t("Show what was recently added to Jellyfin")),
      chk("graphs", t("Show the last 24 hours as small graphs under CPU, memory, temperature and network")),
      h("h3", { style: "margin:14px 0 4px" }, t("Cameras")),
      chk("cameras", t("Show the Surveillance cameras (a new picture every 5 seconds)")),
      cams.length ? h("div", { style: "display:flex;gap:14px;flex-wrap:wrap;margin-left:24px" }, h("span", { class: "muted" }, t("Which (none ticked: all):")),
        ...cams.map((c) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.camera_ids.includes(c.id),
          onchange: (e) => (f.camera_ids = e.target.checked ? [...f.camera_ids, c.id] : f.camera_ids.filter((x) => x !== c.id)) }), c.name)))
        : h("div", { class: "muted", style: "font-size:12px;margin-left:24px" }, t("No cameras set up in Surveillance.")),
      h("h3", { style: "margin:14px 0 4px" }, t("Photo frame")),
      chk("photo_frame", t("While nothing is playing, show photos (a new one every 20 seconds)")),
      h("div", { style: "margin-left:24px" },
        albums.length ? h("div", { style: "display:flex;gap:14px;flex-wrap:wrap" }, h("span", { class: "muted" }, t("From your albums:")),
          ...albums.map((a) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.photo_albums.includes(a.id),
            onchange: (e) => (f.photo_albums = (e.target.checked ? [...f.photo_albums, a.id] : f.photo_albums.filter((x) => x !== a.id))
              .filter((x) => albums.some((b) => b.id === x))) }), `${a.name} (${a.count})`)))
          : h("div", { class: "muted", style: "font-size:12px" }, t("Make an album in Photos to choose it here.")),
        chk("on_this_day", t("And “on this day” in earlier years, from the shared photo folders (never anyone's personal Photos)")),
        s.photo_owner && (s.photo_albums || []).length ? h("div", { class: "muted", style: "font-size:12px" }, t("Albums chosen by:") + " " + s.photo_owner) : null),
      h("h3", { style: "margin:14px 0 4px" }, t("Alerts and night")),
      chk("takeover", t("When something serious happens (a drive or volume problem, a failed backup, a power cut, the ransomware shield), fill the whole screen for a minute, then keep a red banner until it's fixed")),
      chk("dim", t("Dim the screen at night")),
      h("div", { style: "display:flex;gap:12px;margin-left:24px" },
        h("label", {}, t("From"), h("input", { type: "time", value: f.dim_from, oninput: (e) => (f.dim_from = e.target.value) })),
        h("label", {}, t("To"), h("input", { type: "time", value: f.dim_to, oninput: (e) => (f.dim_to = e.target.value) }))),
      err,
      h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async (e) => {
        err.textContent = ""; e.target.disabled = true;
        try {
          await API.put("/api/wall", { enabled: f.enabled, port: f.port, lan_only: f.lan_only, show_users: f.show_users, title: f.title,
            jellyfin_url: f.jellyfin_url, jellyfin_key: f.jellyfin_key, posters: f.posters, frames: f.frames,
            frames_max_rating: f.frames_max_rating || "", frames_hide_users: f.frames_hide_users || [],
            recent: f.recent, graphs: f.graphs, cameras: f.cameras, camera_ids: f.camera_ids, photo_frame: f.photo_frame,
            photo_albums: f.photo_albums, on_this_day: f.on_this_day, takeover: f.takeover, dim: f.dim, dim_from: f.dim_from, dim_to: f.dim_to });
          toast(t("Saved")); p.replaceChildren(); cpWall(p);
        } catch (x) { err.textContent = x.message; e.target.disabled = false; }
      } }, t("Save"))),
      h("div", { class: "muted", style: "font-size:12px" }, t("If the firewall is on, allow the “Wall display” service."))));
}


async function energyBox(box, card, toHib) {
  let d;
  try { d = await API.get("/api/energy"); } catch (e) { return box.replaceChildren(card(h("div", { class: "muted" }, t("Energy figures are not available.")))); }
  const s = { ...d.settings };
  const cur = s.currency, money = (v, dp = 2) => (/^[A-Za-z]/.test(cur) ? `${v.toFixed(dp)} ${cur}` : `${cur}${v.toFixed(dp)}`);
  const SRC = { ups: t("measured by the UPS"), estimate: t("estimated") };
  const tile = (big, small) => h("div", { class: "en-tile" }, h("div", { class: "en-big" }, big), h("div", { class: "muted" }, small));
  const days = d.days.slice(-30);
  const bars = () => {
    if (!days.length) return h("div", { class: "muted" }, t("The first day's figures appear tomorrow."));
    const W = 560, H = 110, max = Math.max(...days.map((x) => x.kwh), 0.01), bw = W / days.length;
    const top = Math.ceil(max * 10) / 10, y = (v) => H - (v / top) * H;
    const svg = `<svg viewBox="-58 -8 ${W + 64} ${H + 26}" width="${W + 64}" height="${H + 24}" role="img">
      <g stroke="var(--line)">${[0, top / 2, top].map((v) => `<line x1="0" x2="${W}" y1="${y(v)}" y2="${y(v)}"/>`).join("")}</g>
      <g fill="var(--muted)" font-size="10">${[0, top / 2, top].map((v) => `<text x="-6" y="${y(v) + 3}" text-anchor="end">${+v.toFixed(2)} kWh</text>`).join("")}
      ${days.map((x, i) => (i % 7 === days.length % 7 || i === days.length - 1) ? `<text x="${(i + 0.5) * bw}" y="${H + 14}" text-anchor="middle">${new Date(x.day + "T12:00").toLocaleDateString(undefined, { day: "numeric", month: "short" })}</text>` : "").join("")}</g>
      ${days.map((x, i) => `<rect x="${i * bw + 1.5}" y="${y(x.kwh)}" width="${Math.max(1, bw - 3)}" height="${H - y(x.kwh)}" rx="2" fill="#38bdd0" opacity="${x.complete ? 1 : 0.45}"><title>${x.day}: ${x.kwh.toFixed(2)} kWh${x.complete ? "" : " (" + t("so far") + ")"}</title></rect>`).join("")}</svg>`;
    const el = h("div", { class: "fan-chart" });
    el.innerHTML = svg;
    return el;
  };
  const now = d.now ? `${Math.round(d.now.watts)} W` : "–";
  const sleepy = d.drives.filter((x) => x.asleep_pct != null);
  const drives = card(h("b", {}, t("Drive sleep, last 7 days")),
    sleepy.length ? h("table", {}, h("tr", {}, h("th", {}, t("Drive")), h("th", {}, t("Asleep")), h("th", {}, t("Spin-ups")), h("th", {}, t("Saved"))),
      sleepy.map((x) => h("tr", {}, h("td", { translate: "no" }, h("b", {}, x.name)),
        h("td", {}, h("div", { class: "en-meter", title: `${x.asleep_pct} %` }, h("i", { style: `width:${x.asleep_pct}%` })), ` ${x.asleep_pct} %`),
        h("td", {}, `${x.spinups}`, x.spinups / 7 > 24 ? h("span", { class: "pill warn", style: "margin-left:6px", title: t("Waking up this often wears the drive more than it saves. Try a longer sleep time, or find what keeps waking it.") }, t("often")) : null),
        h("td", {}, `${x.saved_kwh} kWh`)))) :
      h("div", { class: "muted" }, t("No hard drives to report on yet.")),
    !d.hibernate_minutes && sleepy.length ? h("div", { class: "note" }, t("Drive hibernation is off, so the hard drives never sleep. Each idle drive left spinning uses about 40 kWh a year."), " ",
      h("a", { href: "#", onclick: (e) => { e.preventDefault(); toHib(); } }, t("Turn on drive hibernation"))) : null);
  const form = card(h("b", {}, t("Settings")),
    h("div", { style: "display:flex;gap:12px;flex-wrap:wrap;align-items:end" },
      h("label", { style: "display:grid;gap:4px" }, t("Price per kWh"), h("input", { type: "number", step: "0.01", min: 0, max: 10, value: s.price, style: "width:100px", oninput: (e) => (s.price = +e.target.value) })),
      h("label", { style: "display:grid;gap:4px" }, t("Currency"), h("input", { value: s.currency, maxlength: 4, style: "width:70px", oninput: (e) => (s.currency = e.target.value) })),
      h("label", { style: "display:grid;gap:4px" }, t("Base power (board, memory, fans)"), h("span", {}, h("input", { type: "number", min: 0, max: 500, value: s.base_watts, style: "width:80px", oninput: (e) => (s.base_watts = +e.target.value) }), " W"))),
    d.ups_available ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: s.source === "ups", onchange: (e) => (s.source = e.target.checked ? "ups" : "estimate") }),
      t("The NAS is the only thing plugged into the UPS: use the UPS's reading")) : null,
    h("div", { class: "muted", style: "font-size:12px" }, t("Without a UPS reading, the figure is an estimate: the processor's own energy counter where it has one, plus each hard drive by whether it is spinning (about 5.5 W) or asleep (about 0.8 W), plus the base. A plug-in power meter tells you the real base once: adjust it until the two agree.")),
    h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/energy", s), t("Energy settings saved")); energyBox(box, card, toHib); } }, t("Apply"))));
  box.replaceChildren(
    card(h("div", { class: "en-tiles" },
        tile(now, `${t("now")}, ${d.now ? SRC[d.now.source] : t("first reading within a minute")}`),
        tile(`${d.kwh_day.toFixed(2)} kWh`, t("a day, on average")),
        tile(money(d.cost_month), `${t("a month")} (${d.kwh_month} kWh)`),
        tile(money(d.cost_year, 0), t("a year"))),
      h("b", {}, t("Energy per day")), bars()),
    drives, form);
}
