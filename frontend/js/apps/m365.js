// Microsoft 365 Backup (backend: m365.py): users' Exchange mail and OneDrive, backed up to a shared folder.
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
        h("p", { style: "margin:0" }, t("Back up your organisation's Exchange mail and OneDrive files to this NAS - incrementally, on a schedule. Each message is kept as an .eml file any mail app opens, and the files as they are.")),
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
        `${sum.users} ${t("user(s)")} · ${sum.mail_new} ${t("new message(s)")} · ${sum.files_new} ${t("new or changed file(s)")} · ${fmtBytes(sum.bytes)}`) : null,
      st.error ? h("div", { class: "err", style: "font-size:13px;white-space:pre-wrap" }, st.error) : null,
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
      h("tr", {}, ...["User", "Messages", "Files", "Size", "Last good backup", ""].map((x) => h("th", {}, x ? t(x) : ""))),
      d.users.map((u) => h("tr", {},
        h("td", {}, h("div", { translate: "no" }, u.name), h("div", { class: "muted", style: "font-size:12px", translate: "no" }, u.upn)),
        h("td", {}, String(u.mail)), h("td", {}, String(u.files)), h("td", {}, fmtBytes(u.bytes)),
        h("td", {}, M365.when(u.last_ok)),
        h("td", {}, u.error ? h("span", { class: "pill err", title: u.error }, t("problem")) : null))))
      : h("p", { class: "muted" }, running ? t("The first backup is running - users appear as they're done.") : t("No backups yet - press Back up now.")),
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
  const where = [g.part === "Mail" ? t("Mail") : g.part === "OneDrive" ? "OneDrive" : g.part === "starting" ? t("Starting…") : "",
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
  const f = { ...c, secret: null, exclude: (c.exclude || []).join("\n"), only: (c.only || []).join("\n") };
  const testOut = h("div");
  const field = (label, input, help) => h("label", {}, t(label), input, help ? h("div", { class: "muted", style: "font-size:12px" }, help) : null);
  const step = (n, ...kids) => h("li", { style: "margin-bottom:6px" }, ...kids);
  const body = () => ({ ...f, exclude: f.exclude.split(/[\s,;]+/).filter(Boolean), only: f.only.split(/[\s,;]+/).filter(Boolean), secret: f.secret });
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
            r.checks.map((x) => h("div", { style: "font-size:13px" }, `${x.ok === true ? "✓" : x.ok === false ? "✗" : "?"} `,
              h("span", { class: "mono", translate: "no" }, x.permission), ` - ${x.detail}`))));
        } catch (ex) { testOut.replaceChildren(h("div", { class: "note warn" }, ex.message)); }
        e.target.disabled = false;
      } }, t("Test connection"))), testOut),
    h("div", { class: "card form", style: "max-width:760px;margin-top:12px" },
      h("b", {}, t("Where and what")),
      field("Shared folder", h("select", { onchange: (e) => (f.share = e.target.value) },
        h("option", { value: "" }, "-"), d.shares.map((n) => h("option", { value: n, selected: n === f.share, translate: "no" }, n))),
        t("Choose a shared folder only administrators can open: the backups hold every user's mail.")),
      field("Folder inside it", h("input", { value: f.folder, translate: "no", oninput: (e) => (f.folder = e.target.value) })),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.mail, onchange: (e) => (f.mail = e.target.checked) }), t("Exchange mail")),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.onedrive, onchange: (e) => (f.onedrive = e.target.checked) }), t("OneDrive files")),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.keep_deleted, onchange: (e) => (f.keep_deleted = e.target.checked) }),
        t("Keep items that were deleted in Microsoft 365")),
      field("Only these users (one address per line - empty: everyone)", h("textarea", { rows: 2, class: "mono", translate: "no", placeholder: "alice@contoso.com", oninput: (e) => (f.only = e.target.value) }, f.only),
        t("Handy to try it on one mailbox first. Users removed from this list keep what was backed up.")),
      field("Users to leave out (one address per line)", h("textarea", { rows: 3, class: "mono", translate: "no", oninput: (e) => (f.exclude = e.target.value) }, f.exclude)),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), t("Back up automatically")),
      field("How often", h("select", { onchange: (e) => (f.interval = +e.target.value) },
        d.intervals.map((m) => h("option", { value: m, selected: m === f.interval }, m < 60 ? `${t("every")} ${m} min` : m === 1440 ? t("once a day") : `${t("every")} ${m / 60} h`)))),
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/m365/settings", body()), "Saved"); done(); } }, t("Save")),
        c.has_secret ? h("button", { class: "btn danger", onclick: async () => {
          if (!confirm(t("Disconnect Microsoft 365? The tenant details are removed from the NAS. The backed-up mail and files stay in the shared folder."))) return;
          await act(() => API.post("/api/m365/forget"), "Disconnected"); done();
        } }, t("Disconnect")) : null)));
}
