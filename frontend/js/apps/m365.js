// Microsoft 365 Backup (backend: m365.py): users' mail, OneDrive, calendars, contacts and SharePoint, backed up to a
// shared folder - and "My Microsoft 365 Backup", where each person browses and downloads their own.
WM.register("m365", {
  name: "Microsoft 365 Backup", icon: "☁", color: "#2563eb", w: 1000, h: 680,
  open(body) {
    let show = null;
    show = sectioned({
      overview: { label: "Overview", render: (p) => m365Overview(p, (k) => show(k)) },
      settings: { label: "Settings", render: (p) => m365Settings(p, () => show("overview")) },
    }, body);
  },
});

const M365 = {
  state: { ok: ["ok", "Backed up"], partial: ["warn", "Finished with problems"], failed: ["err", "Failed"],
    running: ["info", "Backing up…"], stopped: ["warn", "Stopped"] },
  when: (t) => (t ? new Date(t * 1000).toLocaleString() : "-"),
};

async function m365Overview(p, go) {
  let d;
  try { d = await API.get("/api/m365"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  const c = d.config, st = d.status;
  if (!c.has_secret || !c.share) {
    return p.replaceChildren(h("h2", {}, t("Microsoft 365 Backup")),
      h("div", { class: "card", style: "max-width:720px;display:grid;gap:10px" },
        h("p", { style: "margin:0" }, t("Back up your organisation's Exchange mail, OneDrive files, calendars, contacts and SharePoint libraries to this NAS - incrementally, on a schedule. Messages are kept as .eml files, calendars as .ics and contacts as .vcf - standard files any mail or calendar app opens.")),
        h("p", { class: "muted", style: "margin:0" }, t("To start, connect your Microsoft 365 tenant: it takes about ten minutes in the Microsoft Entra admin center, once.")),
        h("button", { class: "btn primary", style: "justify-self:start", onclick: () => go("settings") }, t("Connect Microsoft 365"))));
  }
  const running = st.running;
  const [cls, label] = M365.state[running ? "running" : st.state] || ["", t("Not backed up yet")];
  const sum = st.summary;
  const logBox = h("pre", { class: "mono update-log hidden" });
  p.replaceChildren(h("h2", {}, t("Microsoft 365 Backup")),
    h("div", { class: "card", style: "display:grid;gap:8px" },
      h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("span", { class: `pill ${cls}` }, t(label)),
        h("span", { class: "muted" }, `${t("Last run")}: ${M365.when(st.finished || st.started)}`),
        c.enabled ? h("span", { class: "muted" }, `· ${t("every")} ${c.interval >= 60 ? `${c.interval / 60} h` : `${c.interval} min`}`)
          : h("span", { class: "pill warn" }, t("Schedule off"))),
      running && st.progress ? m365Progress(st.progress) : null,
      sum && !running ? h("div", { class: "muted", style: "font-size:13px" },
        `${sum.users} ${t("user(s)")} · ${sum.mail_new} ${t("new message(s)")} · ${sum.files_new} ${t("new or changed file(s)")} · ${fmtBytes(sum.bytes)}`
        + (sum.sites ? ` · ${sum.sites} ${t("SharePoint site(s)")}` : "")) : null,
      st.error ? h("div", { class: "err", style: "font-size:13px;white-space:pre-wrap" }, st.error) : null,
      st.restore ? h("div", { style: "font-size:13px" }, h("b", {}, t("Restore") + ": "),
        st.restore.state === "running" ? `${t("running")} - ${st.restore.user || ""} ${st.restore.path || ""}`
          : st.restore.state === "failed" ? h("span", { class: "err" }, st.restore.error || t("Failed"))
            : `${st.restore.user} → "${st.restore.label}": ${st.restore.mail || 0} ${t("message(s)")}, ${st.restore.files || 0} ${t("file(s)")}, ${st.restore.events || 0} ${t("event(s)")}, ${st.restore.contacts || 0} ${t("contact(s)")}${(st.restore.errors || []).length ? ` - ${st.restore.errors.length} ${t("problem(s)")}` : ""}`,
        " ", h("a", { href: "#", onclick: async (e) => { e.preventDefault(); const r = await API.get("/api/m365/restore-log"); modal(t("Restore log"), h("pre", { class: "mono update-log" }, r.log || "-")); } }, t("Log"))) : null,
      h("div", { class: "muted", style: "font-size:12px" }, t("Saved to"), " ", h("span", { class: "mono", translate: "no" }, d.path)),
      h("div", { class: "toolbar", style: "margin:0" },
        running ? h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/m365/stop"), "Stopped"); m365Overview(p, go); } }, t("Stop"))
          : h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/m365/run"), "Backup started"); setTimeout(() => m365Overview(p, go), 1500); } }, t("Back up now")),
        h("button", { class: "btn", onclick: async () => {
          logBox.classList.toggle("hidden");
          if (!logBox.classList.contains("hidden")) logBox.textContent = (await API.get("/api/m365/log")).log || t("(nothing yet)");
        } }, t("Log")),
        h("button", { class: "btn", onclick: () => WM.open("files", { path: d.path }) }, t("Open in File Station")),
        h("button", { class: "btn", onclick: () => m365Overview(p, go) }, "⟳")),
      logBox),
    d.share_open_to_users ? h("div", { class: "note warn", style: "margin-top:10px" },
      t("Everyone who may open this shared folder can read every backed-up mailbox and OneDrive. Choose a shared folder only administrators can open (Settings).")) : null,
    h("h3", { class: "section-title" }, t("Users")),
    d.users.length ? h("table", { class: "fs-table" },
      h("tr", {}, ...["User", "Messages", "Files", "Events", "Contacts", "Size", "Last good backup", ""].map((x) => h("th", {}, x ? t(x) : ""))),
      d.users.map((u) => h("tr", {},
        h("td", {}, h("div", { translate: "no" }, u.name), h("div", { class: "muted", style: "font-size:12px", translate: "no" }, u.upn)),
        h("td", {}, String(u.mail)), h("td", {}, String(u.files)), h("td", {}, String(u.events || 0)), h("td", {}, String(u.contacts || 0)),
        h("td", {}, fmtBytes(u.bytes)),
        h("td", {}, M365.when(u.last_ok)),
        h("td", {}, u.error ? h("span", { class: "pill err", title: u.error }, t("problem")) : null,
          h("button", { class: "btn", style: "margin-left:6px", onclick: () => m365RestoreDialog(u, !!(c.restore_client_id && c.has_restore_secret), () => m365Overview(p, go)) }, t("Restore…"))))))
      : h("p", { class: "muted" }, running ? t("The first backup is running - users appear as they're done.") : t("No backups yet - press Back up now.")),
    d.sites?.length ? [h("h3", { class: "section-title" }, "SharePoint"),
      h("table", { class: "fs-table" },
        h("tr", {}, ...["Site", "Files", "Size", "Last good backup", ""].map((x) => h("th", {}, x ? t(x) : ""))),
        d.sites.map((s) => h("tr", {},
          h("td", {}, h("div", { translate: "no" }, s.name), h("div", { class: "muted", style: "font-size:12px", translate: "no" }, s.url)),
          h("td", {}, String(s.files)), h("td", {}, fmtBytes(s.bytes)), h("td", {}, M365.when(s.last_ok)),
          h("td", {}, s.error ? h("span", { class: "pill err", title: s.error }, t("problem")) : null))))] : null,
    h("p", { class: "muted", style: "font-size:12px;margin-top:12px" },
      t("Earlier versions: turn on snapshots for the shared folder (Snapshots app) - each snapshot keeps the mailboxes and files as they were then.")));
  if (running) {
    const tick = async () => {
      if (!p.isConnected) return;
      if (logBox.classList.contains("hidden")) return m365Overview(p, go);
      try { const r = await API.get("/api/m365/log"); logBox.textContent = r.log; logBox.scrollTop = logBox.scrollHeight; if (!r.running) return m365Overview(p, go); } catch {}
      setTimeout(tick, 4000);          // (the log is open: keep it open, just follow it)
    };
    setTimeout(tick, 4000);
  }
}

// what the running backup is doing right now (written by the backup every few seconds)
function m365Progress(g) {
  const where = [{ Mail: t("Mail"), Calendar: t("Calendar"), Contacts: t("Contacts"), starting: t("Starting…") }[g.part] || g.part || "",
    g.folder ? g.folder.replace(/\//g, " › ") : ""].filter(Boolean).join(" › ");
  return h("div", { style: "font-size:13px;display:grid;gap:2px" },
    h("div", {}, h("span", { class: "muted" }, t("Now") + ": "), h("b", { translate: "no" }, g.user || ""),
      g.of ? h("span", { class: "muted" }, ` (${t("user")} ${g.index} ${t("of")} ${g.of})`) : null,
      where ? [h("span", { class: "muted" }, " · "), h("span", { translate: "no" }, where)] : null),
    h("div", { class: "muted" }, `${(g.mail_new || 0).toLocaleString()} ${t("new message(s)")} · ${(g.files_new || 0).toLocaleString()} ${t("new or changed file(s)")} · ${fmtBytes(g.bytes || 0)} ${t("so far")}`));
}

async function m365Settings(p, done) {
  let d;
  try { d = await API.get("/api/m365"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  const c = d.config;
  const f = { ...c, secret: null, exclude: (c.exclude || []).join("\n"), only: (c.only || []).join("\n"), sites: (c.sites || []).join("\n"),
    portal_map: Object.entries(c.portal_map || {}).map(([k, v]) => `${k} = ${v}`).join("\n") };
  const testOut = h("div");
  const field = (label, input, help) => h("label", {}, t(label), input, help ? h("div", { class: "muted", style: "font-size:12px" }, help) : null);
  const step = (n, ...kids) => h("li", { style: "margin-bottom:6px" }, ...kids);
  const body = () => ({ ...f, exclude: f.exclude.split(/[\s,;]+/).filter(Boolean), only: f.only.split(/[\s,;]+/).filter(Boolean), secret: f.secret,
    sites: f.sites.split("\n").map((x) => x.trim()).filter(Boolean),
    portal_map: Object.fromEntries(f.portal_map.split("\n").map((l) => l.split(/[=\t]|\s{2,}/).map((x) => x.trim())).filter((x) => x[0]).map((x) => [x[0], x[1] || ""])) });
  const check = (key, label) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: f[key], onchange: (e) => (f[key] = e.target.checked) }), t(label));
  p.replaceChildren(h("h2", {}, t("Settings")),
    h("details", { class: "card", open: !c.has_secret, style: "max-width:760px" },
      h("summary", {}, h("b", {}, t("How to connect (Microsoft Entra admin center)"))),
      h("ol", { style: "margin:8px 0 0;padding-left:20px;font-size:13px" },
        step(1, t("Open"), " ", h("a", { href: "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade", target: "_blank", rel: "noopener noreferrer" }, "entra.microsoft.com → App registrations"), " → ", h("b", {}, t("New registration")), ". ",
          t("Name it e.g. 'Cynthology Backup', 'Accounts in this organizational directory only', no redirect URI.")),
        step(2, h("b", {}, t("API permissions")), " → ", t("Add a permission → Microsoft Graph → Application permissions:"), " ",
          ...d.permissions.map((x, i) => [i ? ", " : "", h("span", { class: "mono", translate: "no" }, x)]), ". ", t("Then"), " ", h("b", {}, t("Grant admin consent")), "."),
        step(3, h("b", {}, t("Certificates & secrets")), " → ", t("New client secret. Copy its Value (shown only once)."),
          " ", t("Note when it expires - the backup stops then until you enter a new one.")),
        step(4, h("b", {}, t("Overview")), ": ", t("copy the Directory (tenant) ID and the Application (client) ID.")))),
    h("div", { class: "card form", style: "max-width:760px;margin-top:12px" },
      h("b", {}, t("Tenant")),
      field("Directory (tenant) ID", h("input", { class: "mono", value: f.tenant, placeholder: "contoso.onmicrosoft.com", translate: "no", oninput: (e) => (f.tenant = e.target.value.trim()) })),
      field("Application (client) ID", h("input", { class: "mono", value: f.client_id, placeholder: "1a2b3c4d-…", translate: "no", oninput: (e) => (f.client_id = e.target.value.trim()) })),
      field("Client secret", h("input", { type: "password", autocomplete: "new-password", placeholder: c.has_secret ? t("(saved - leave empty to keep it)") : "", oninput: (e) => (f.secret = e.target.value || null) })),
      h("div", { style: "display:flex;gap:8px;align-items:center" }, h("button", { class: "btn", onclick: async (e) => {
        e.target.disabled = true;
        try {
          const r = await API.post("/api/m365/test", body());
          testOut.replaceChildren(h("div", { class: r.ok ? "note" : "note warn" },
            h("b", {}, r.ok ? "✓ " + t("Connected") : t("Something is missing")),
            r.checks.map((x) => h("div", { style: "font-size:13px", class: x.needed === false && x.ok !== true ? "muted" : "" },
              `${x.ok === true ? "✓" : x.ok === false ? "✗" : "?"} `,
              h("span", { class: "mono", translate: "no" }, x.permission), ` - ${x.detail}`,
              x.needed === false && x.ok !== true ? ` (${t("not needed with these settings")})` : ""))));
        } catch (ex) { testOut.replaceChildren(h("div", { class: "note warn" }, ex.message)); }
        e.target.disabled = false;
      } }, t("Test connection"))), testOut),
    h("div", { class: "card form", style: "max-width:760px;margin-top:12px" },
      h("b", {}, t("Where and what")),
      field("Shared folder", h("select", { onchange: (e) => (f.share = e.target.value) },
        h("option", { value: "" }, "-"), d.shares.map((n) => h("option", { value: n, selected: n === f.share, translate: "no" }, n))),
        t("Choose a shared folder only administrators can open: the backups hold every user's mail.")),
      field("Folder inside it", h("input", { value: f.folder, translate: "no", oninput: (e) => (f.folder = e.target.value) })),
      check("mail", "Exchange mail"), check("onedrive", "OneDrive files"), check("calendars", "Calendars (.ics)"), check("contacts", "Contacts (.vcf)"),
      check("sharepoint", "SharePoint document libraries"),
      field("Only these SharePoint sites (name or address, one per line - empty: all)", h("textarea", { rows: 2, class: "mono", translate: "no", placeholder: "https://contoso.sharepoint.com/sites/sales", oninput: (e) => (f.sites = e.target.value) }, f.sites),
        t("Saved to the SharePoint folder next to the users' folders.")),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.keep_deleted, onchange: (e) => (f.keep_deleted = e.target.checked) }),
        t("Keep items that were deleted in Microsoft 365")),
      field("Only these users (one address per line - empty: everyone)", h("textarea", { rows: 2, class: "mono", translate: "no", placeholder: "alice@contoso.com", oninput: (e) => (f.only = e.target.value) }, f.only),
        t("Handy to try it on one mailbox first. Users removed from this list keep what was backed up.")),
      field("Users to leave out (one address per line)", h("textarea", { rows: 3, class: "mono", translate: "no", oninput: (e) => (f.exclude = e.target.value) }, f.exclude)),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), t("Back up automatically")),
      field("How often", h("select", { onchange: (e) => (f.interval = +e.target.value) },
        d.intervals.map((m) => h("option", { value: m, selected: m === f.interval }, m < 60 ? `${t("every")} ${m} min` : m === 1440 ? t("once a day") : `${t("every")} ${m / 60} h`))))),
    h("div", { class: "card form", style: "max-width:760px;margin-top:12px" },
      h("b", {}, t("People's own backups")),
      h("div", { class: "muted", style: "font-size:13px" }, t("Lets each person open My Microsoft 365 Backup and browse and download their own mail, files, calendars and contacts - nobody else's. You decide who is who: the email address people enter in their own profile is not used.")),
      check("portal", "Let people browse and download their own backup"),
      check("portal_match", "Match by user name (NAS user name = the part of the Microsoft 365 address before @)"),
      field("Or link them yourself (one per line: NAS user = Microsoft 365 address)", h("textarea", { rows: 3, class: "mono", translate: "no", placeholder: "jsmith = john.smith@contoso.com", oninput: (e) => (f.portal_map = e.target.value) }, f.portal_map),
        t("A line here wins over matching by name. A name that matches addresses in two of your domains matches no one.")),
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/m365/settings", body()), "Saved"); done(); } }, t("Save")),
        c.has_secret ? h("button", { class: "btn danger", onclick: async () => {
          if (!confirm(t("Disconnect Microsoft 365? The tenant details are removed from the NAS. The backed-up mail and files stay in the shared folder."))) return;
          await act(() => API.post("/api/m365/forget"), "Disconnected"); done();
        } }, t("Disconnect")) : null)),
    m365RestoreCard(d, done));
}

// restoring into Microsoft 365: its own app registration (write rights), so the backup's app stays read-only
function m365RestoreCard(d, done) {
  const c = d.config;
  const r = { client_id: c.restore_client_id || "", secret: null, portal_restore: !!c.portal_restore };
  const out = h("div");
  return h("div", { class: "card form", style: "max-width:760px;margin-top:12px" },
    h("b", {}, t("Restoring into Microsoft 365")),
    h("div", { class: "muted", style: "font-size:13px" }, t("Restores use a second app registration with write permissions, so the backup's own app stays read-only. Nothing is overwritten: everything goes into new folders, calendars and contact folders named \"Restored from NAS <date>\".")),
    h("ol", { style: "margin:0;padding-left:20px;font-size:13px" },
      h("li", {}, t("In Microsoft Entra: App registrations > New registration (e.g. 'Cynthology Restore').")),
      h("li", {}, t("API permissions > Add a permission > Microsoft Graph > Application permissions:"), " ",
        ...d.restore_permissions.map((x, i) => [i ? ", " : "", h("span", { class: "mono", translate: "no" }, x)]), ". ", t("Then"), " ", h("b", {}, t("Grant admin consent")), "."),
      h("li", {}, t("Certificates & secrets > New client secret; enter it here with the Application (client) ID."))),
    h("label", {}, t("Application (client) ID"), h("input", { class: "mono", value: r.client_id, translate: "no", placeholder: "1a2b3c4d-…", oninput: (e) => (r.client_id = e.target.value.trim()) })),
    h("label", {}, t("Client secret"), h("input", { type: "password", autocomplete: "new-password", placeholder: c.has_restore_secret ? t("(saved - leave empty to keep it)") : "", oninput: (e) => (r.secret = e.target.value || null) })),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: r.portal_restore, onchange: (e) => (r.portal_restore = e.target.checked) }),
      t("People may restore their own backup into their own account (My Microsoft 365 Backup)")),
    h("div", { class: "toolbar", style: "margin:0" },
      h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/m365/restore-settings", r), "Saved"); done(); } }, t("Save")),
      c.restore_client_id ? h("button", { class: "btn", onclick: async (e) => {
        e.target.disabled = true;
        try {
          const x = await API.post("/api/m365/restore-test");
          out.replaceChildren(h("div", { class: x.ok ? "note" : "note warn" }, h("b", {}, x.ok ? "✓ " + t("Ready to restore") : t("Something is missing")),
            x.checks.map((k) => h("div", { style: "font-size:13px" }, `${k.ok ? "✓" : "✗"} `, h("span", { class: "mono", translate: "no" }, k.permission)))));
        } catch (ex) { out.replaceChildren(h("div", { class: "note warn" }, ex.message)); }
        e.target.disabled = false;
      } }, t("Test")) : null),
    out);
}

// what to restore of one person's backup (admin)
function m365RestoreDialog(u, canRestore, refresh) {
  if (!canRestore) return toast(t("Connect the restore app first (Settings > Restoring into Microsoft 365)"));
  const f = { part: "", sub: "" };
  const form = h("div", { class: "form" },
    h("label", {}, t("What"), h("select", { onchange: (e) => (f.part = e.target.value) },
      [["", "Everything"], ["Mail", "Mail"], ["OneDrive", "OneDrive files"], ["Calendar", "Calendars"], ["Contacts", "Contacts"]].map(([v, l]) => h("option", { value: v }, t(l))))),
    h("label", {}, t("Only this folder or file inside it (optional)"), h("input", { class: "mono", translate: "no", placeholder: "Inbox/Projects", oninput: (e) => (f.sub = e.target.value.trim()) })),
    h("div", { class: "muted", style: "font-size:12px" }, t("Everything goes into new places named \"Restored from NAS <date>\" in this person's account - nothing is overwritten. Calendar attendees aren't invited again.")));
  const close = modal(`${t("Restore")}: ${u.name}`, form, [["Cancel", null], [t("Restore"), async () => {
    const path = f.part ? [f.part, ...f.sub.split("/").filter(Boolean)].join("/") : "";
    try { await API.post("/api/m365/restore", { user: u.id, path }); toast(t("Restore started")); close(); setTimeout(refresh, 1500); }
    catch (e) { toast(e.message); }
  }, "primary"]]);
}

// ---------- My Microsoft 365 Backup: a person's own backed-up mail, files, calendars and contacts ----------
WM.register("m365me", {
  name: "My Microsoft 365 Backup", icon: "☁", color: "#2563eb", w: 860, h: 600,
  open(body) { m365Me(body, ""); },
});

async function m365Me(body, path) {
  let me;
  try { me = await API.get("/api/m365/me"); } catch (e) { return body.replaceChildren(h("div", { class: "note warn", style: "margin:16px" }, e.message)); }
  if (!me.enabled || !me.linked) {
    return body.replaceChildren(h("div", { class: "card", style: "margin:16px;max-width:560px" },
      h("p", { style: "margin:0" }, !me.enabled ? t("Your administrator hasn't turned on access to Microsoft 365 backups.")
        : t("There is no Microsoft 365 backup linked to your account yet. Ask your administrator to link it (Microsoft 365 Backup → Settings → People's own backups)."))));
  }
  const download = async (rel) => {
    const r = await API.post("/api/m365/me/download", { path: rel });
    const a = h("a", { href: r.url, download: "" }); document.body.append(a); a.click(); a.remove();
  };
  const list = h("div");
  const parts = path ? path.split("/") : [];
  const crumbs = h("div", { style: "display:flex;gap:2px;flex-wrap:wrap;align-items:center;min-width:0" },
    h("button", { class: "fs-crumb", onclick: () => m365Me(body, "") }, t("My backup")),
    ...parts.map((x, i) => [h("span", { class: "muted" }, "›"),
      h("button", { class: "fs-crumb", translate: "no", onclick: () => m365Me(body, parts.slice(0, i + 1).join("/")) }, x)]));
  body.replaceChildren(h("div", { style: "padding:16px;display:grid;gap:10px;overflow:auto;height:100%;box-sizing:border-box;align-content:start" },
    h("div", { class: "card", style: "display:grid;gap:4px" },
      h("div", {}, h("b", { translate: "no" }, me.name || me.upn), " ", h("span", { class: "muted", translate: "no" }, me.upn)),
      h("div", { class: "muted", style: "font-size:13px" },
        `${me.mail} ${t("messages")} · ${me.files} ${t("files")} · ${me.events || 0} ${t("events")} · ${me.contacts || 0} ${t("contacts")} · ${fmtBytes(me.bytes)} · ${t("Last good backup")}: ${M365.when(me.last_ok)}`),
      h("div", { class: "muted", style: "font-size:12px" }, t("Messages are .eml files (open them with Outlook, Thunderbird or Apple Mail), calendars .ics and contacts .vcf - import them into any calendar or address book."))),
    h("div", { class: "toolbar", style: "margin:0;justify-content:space-between" }, crumbs,
      h("div", { style: "display:flex;gap:6px" },
        me.can_restore && path ? h("button", { class: "btn", onclick: async () => {
          if (!confirm(`${t("Restore")} "${path}" ${t("into your Microsoft 365 account? It goes into new folders named \"Restored from NAS <date>\" - nothing is overwritten.")}`)) return;
          try { await API.post("/api/m365/me/restore", { path }); toast(t("Restore started - it can take a while")); } catch (e) { toast(e.message); }
        } }, t("Restore to Microsoft 365")) : null,
        h("button", { class: "btn", onclick: () => { download(path); toast(t("Downloading as a .zip file")); } }, t("Download this folder")))),
    list));
  let offset = 0;
  const more = async () => {
    const r = await API.get(`/api/m365/me/list?path=${encodeURIComponent(path)}&offset=${offset}&limit=300`);
    offset += r.items.length;
    list.querySelector(".m365-more")?.remove();
    const table = list.querySelector("table") || list.appendChild(h("table", { class: "fs-table" },
      h("tr", {}, h("th", {}, t("Name")), h("th", { style: "width:90px" }, t("Size")), h("th", { style: "width:150px" }, t("Date")), h("th", { style: "width:60px" }, ""))));
    if (!r.total) list.replaceChildren(h("p", { class: "muted" }, t("Nothing here yet.")));
    for (const it of r.items) {
      const rel = path ? `${path}/${it.name}` : it.name;
      // (a click opens a folder or downloads a file)
      table.append(h("tr", { style: "cursor:pointer", title: it.name, onclick: (e) => { if (!e.target.closest("button")) (it.dir ? m365Me(body, rel) : download(rel)); } },
        h("td", {}, h("div", { style: "display:flex;gap:8px;align-items:center;min-width:0" }, fsIcon(it, 18),
          h("span", { translate: "no", style: "overflow:hidden;text-overflow:ellipsis" }, it.name))),
        h("td", { class: "muted" }, it.dir ? "" : fmtBytes(it.size)),
        h("td", { class: "muted" }, DATE_FMT.format(new Date(it.mtime * 1000))),
        h("td", {}, h("button", { class: "btn icon", title: it.dir ? t("Download as .zip") : t("Download"), onclick: () => download(rel) }, "⤓"))));
    }
    if (offset < r.total) list.append(h("button", { class: "btn m365-more", onclick: more }, `${t("Show more")} (${r.total - offset})`));
  };
  try { await more(); } catch (e) { list.replaceChildren(h("div", { class: "note warn" }, e.message)); }
}
