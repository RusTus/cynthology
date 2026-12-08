// Mail Server (backend: mailserver.py): Postfix + Dovecot + SOGo (webmail, calendars, contacts, ActiveSync).
WM.register("mail", {
  name: "Mail Server", icon: "✉", color: "#2563eb", w: 1000, h: 700,
  open(body) {
    let show = null;
    show = sectioned({
      overview: { label: "Overview", render: (p) => mailOverview(p, (k) => show(k)) },
      settings: { label: "Settings", render: (p) => mailSettings(p, () => show("overview")) },
      aliases: { label: "Aliases", render: (p) => mailAliases(p) },
      spam: { label: "Spam & viruses", render: (p) => mailSpam(p) },
      import: { label: "Import mail", render: (p) => mailImport(p) },
      dns: { label: "DNS records", render: (p) => mailDns(p) },
    }, body);
  },
});

const MAIL_SVC = { postfix: "Postfix (sending and receiving)", dovecot: "Dovecot (mailboxes, IMAP)", opendkim: "OpenDKIM (signing)",
  memcached: "memcached", mariadb: "MariaDB (webmail's database)", sogo: "SOGo (webmail, calendars, contacts)",
  rspamd: "Rspamd (spam filter)", "cyn-mail-redis": "Redis (spam filter's memory)", "clamav-daemon": "ClamAV (virus scanner)" };

// the whole settings body as saved now (each page changes its own part)
const mailBody = (c) => ({ domain: c.domain, hostname: c.hostname, all_users: c.all_users, users: [...c.users], pool_id: c.pool_id,
  max_mb: c.max_mb, relay_host: c.relay.host, relay_port: c.relay.port, relay_user: c.relay.user, relay_password: null,
  aliases: c.aliases, webmail: c.webmail, spam: c.spam, spam_level: c.spam_level, greylist: c.greylist, virus: c.virus });

async function mailOverview(p, go) {
  let d;
  try { d = await API.get("/api/mail"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
  const c = d.config;
  if (!d.installed) {
    const out = h("pre", { class: "mono update-log hidden" });
    return p.replaceChildren(h("h2", {}, t("Mail Server")),
      h("div", { class: "card", style: "max-width:760px;display:grid;gap:10px" },
        h("p", { style: "margin:0" }, t("Email on your own domain for the NAS's users: receive and send mail, webmail, shared calendars and contacts, and phones syncing over ActiveSync. It uses Debian's Postfix, Dovecot and SOGo, set up and kept up to date here.")),
        h("div", { class: "muted", style: "font-size:13px" }, t("You need a domain whose DNS you can change, and - to receive mail - port 25 reaching this NAS from the internet. Many home connections block sending on port 25: then use a relay (Settings).")),
        h("div", {}, h("button", { class: "btn primary", onclick: async (e) => {
          e.target.disabled = true;
          const r = await act(() => API.post("/api/mail/install"), "Installing");
          if (r?.job) followJob(r.job, out, () => mailOverview(p, go));
        } }, t("Install"))), out));
  }
  const on = c.enabled;
  const host = location.hostname;
  p.replaceChildren(h("h2", {}, t("Mail Server")),
    h("div", { class: "card", style: "display:grid;gap:10px" },
      h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("span", { class: `pill ${on ? "ok" : ""}` }, on ? t("On") : t("Off")),
        c.domain ? h("b", { translate: "no" }, `@${c.domain}`) : h("span", { class: "muted" }, t("no domain yet")),
        on ? h("span", { class: "muted" }, `${d.mail_users.length} ${t("mailbox(es)")} · ${d.queue} ${t("waiting to be sent")}`) : null,
        h("div", { style: "margin-left:auto;display:flex;gap:6px" },
          !c.domain ? h("button", { class: "btn primary", onclick: () => go("settings") }, t("Set up…"))
            : h("button", { class: on ? "btn" : "btn primary", onclick: async () => {
              await act(() => API.post("/api/mail/enabled", { enabled: !on }), on ? "Mail Server turned off" : "Mail Server on"); mailOverview(p, go);
            } }, on ? t("Turn off") : t("Turn on")))),
      on ? h("div", { style: "display:grid;gap:4px" }, Object.entries(MAIL_SVC).filter(([k]) => k in d.services).map(([k, label]) => h("div", { style: "display:flex;gap:8px;align-items:center" },
        h("span", { class: `pill ${d.services[k] ? "ok" : "err"}` }, d.services[k] ? "✓" : "✗"), h("span", {}, t(label))))) : null),
    on ? h("div", { class: "card", style: "display:grid;gap:8px;margin-top:12px" },
      h("b", {}, t("For people")),
      h("div", {}, t("Webmail, calendars and contacts"), ": ", h("a", { href: `https://${host}/SOGo/`, target: "_blank", rel: "noopener", translate: "no" }, `https://${host}/SOGo/`),
        h("span", { class: "muted" }, ` - ${t("sign in with the NAS user name and password")}`)),
      h("div", { class: "muted", style: "font-size:13px" }, t("Mail apps (Outlook, Thunderbird, phones):"), " ",
        h("span", { translate: "no" }, `IMAP ${c.hostname || "mail." + c.domain}:993 (SSL) · SMTP ${c.hostname || "mail." + c.domain}:587 (STARTTLS) / 465 (SSL)`),
        " · ", t("ActiveSync (Exchange account):"), " ", h("span", { translate: "no" }, host)),
      h("div", { class: "muted", style: "font-size:13px" }, t("Calendar and contacts apps (CalDAV/CardDAV):"), " ", h("span", { translate: "no" }, `https://${host}/SOGo/dav/<user>/`))) : null,
    on ? mailTestCard() : null,
    on ? h("div", { class: "toolbar", style: "margin-top:12px" }, h("button", { class: "btn", onclick: async () => {
      const r = await API.get("/api/mail/log"); modal(t("Log"), h("pre", { class: "mono update-log", style: "max-height:60vh" }, r.log || t("(nothing yet)")));
    } }, t("Log"))) : null);
}

function mailTestCard() {
  const to = h("input", { type: "email", placeholder: "you@gmail.com", style: "min-width:260px" });
  return h("div", { class: "card", style: "display:grid;gap:8px;margin-top:12px" },
    h("b", {}, t("Send a test message")),
    h("div", { class: "muted", style: "font-size:13px" }, t("To an address elsewhere (e.g. Gmail): if it arrives and its details show \"DKIM: pass\" and \"SPF: pass\", sending works and the DNS records are right.")),
    h("div", { style: "display:flex;gap:8px;flex-wrap:wrap" }, to,
      h("button", { class: "btn", onclick: async () => { await act(() => API.post("/api/mail/test", { to: to.value }), "Test message sent"); } }, t("Send"))));
}

async function mailSettings(p, done) {
  const d = await API.get("/api/mail");
  const c = d.config;
  const f = { ...mailBody(c), pool_id: c.pool_id ?? d.pools[0]?.id ?? null };
  const field = (label, input, help) => h("label", {}, t(label), input, help ? h("div", { class: "muted", style: "font-size:12px" }, t(help)) : null);
  const inp = (k, attrs = {}) => h("input", { value: f[k] ?? "", oninput: (e) => (f[k] = attrs.type === "number" ? +e.target.value : e.target.value), ...attrs });
  const userBox = h("div", { style: "display:flex;gap:10px;flex-wrap:wrap" });
  const drawUsers = () => userBox.replaceChildren(...(f.all_users ? [] : d.users.map((u) => h("label", { class: "check" },
    h("input", { type: "checkbox", checked: f.users.includes(u), onchange: (e) => { f.users = e.target.checked ? [...f.users, u] : f.users.filter((x) => x !== u); } }),
    h("span", { translate: "no" }, u)))));
  drawUsers();
  p.replaceChildren(h("h2", {}, t("Settings")),
    h("div", { class: "card form", style: "max-width:760px" },
      field("Mail domain", inp("domain", { placeholder: "example.com", translate: "no" }), "Addresses become <user>@<domain>."),
      field("Mail server's name", inp("hostname", { placeholder: `mail.${f.domain || "example.com"}`, translate: "no" }),
        "The name in DNS that points to this NAS (MX). The NAS's certificate should cover it (Control Panel > Security > Certificate)."),
      field("Mailboxes are kept on", h("select", { onchange: (e) => (f.pool_id = +e.target.value) },
        d.pools.map((x) => h("option", { value: x.id, selected: x.id === f.pool_id }, `${x.label} (${x.mount})`))),
        "In a folder @mail on that volume, not visible as a shared folder; snapshots of the volume include it."),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.all_users, onchange: (e) => { f.all_users = e.target.checked; drawUsers(); } }),
        t("Every NAS user gets a mailbox")), userBox,
      field("Largest message (MB)", inp("max_mb", { type: "number", min: 1, max: 500 })),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.webmail, onchange: (e) => (f.webmail = e.target.checked) }),
        t("Webmail, calendars, contacts and ActiveSync (https://<NAS>/SOGo)"))),
    h("div", { class: "card form", style: "max-width:760px;margin-top:12px" },
      h("b", {}, t("Sending through a relay (optional)")),
      h("div", { class: "muted", style: "font-size:13px" }, t("If your internet provider blocks port 25 or your address is on block lists, send through your provider's or a mail service's SMTP server (e.g. SMTP2GO, Mailgun, Amazon SES).")),
      field("Relay server", inp("relay_host", { placeholder: "smtp.provider.com", translate: "no" })),
      field("Port", inp("relay_port", { type: "number", min: 1, max: 65535 })),
      field("User name", inp("relay_user", { autocomplete: "off", translate: "no" })),
      field("Password", h("input", { type: "password", autocomplete: "new-password", placeholder: c.relay.has_password ? t("(unchanged)") : "",
        oninput: (e) => (f.relay_password = e.target.value) }))),
    h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async () => {
      await act(() => API.put("/api/mail/settings", f), "Saved"); done();
    } }, t("Save"))));
}

async function mailAliases(p) {
  const d = await API.get("/api/mail");
  const c = d.config;
  const al = Object.entries(c.aliases || {}).map(([a, to]) => ({ a, to: [...to] }));
  const box = h("div", { style: "display:grid;gap:8px" });
  const draw = () => box.replaceChildren(...al.map((x, i) => h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap" },
    h("input", { value: x.a, placeholder: "info", style: "width:140px", translate: "no", oninput: (e) => (x.a = e.target.value.trim().toLowerCase()) }),
    h("span", { class: "muted", translate: "no" }, `@${c.domain} →`),
    ...d.mail_users.map((u) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: x.to.includes(u),
      onchange: (e) => { x.to = e.target.checked ? [...x.to, u] : x.to.filter((y) => y !== u); } }), h("span", { translate: "no" }, u))),
    h("button", { class: "btn", onclick: () => { al.splice(i, 1); draw(); } }, "✕"))));
  draw();
  p.replaceChildren(h("h2", {}, t("Aliases")),
    h("div", { class: "card form", style: "max-width:900px" },
      h("div", { class: "muted", style: "font-size:13px" }, t("Extra addresses that deliver to one or more people, e.g. info@ or sales@. postmaster@ and abuse@ go to the first user unless you set them here.")),
      box,
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn", onclick: () => { al.push({ a: "", to: [] }); draw(); } }, t("Add alias")),
        h("button", { class: "btn primary", onclick: async () => {
          const aliases = Object.fromEntries(al.filter((x) => x.a).map((x) => [x.a, x.to]));
          await act(() => API.put("/api/mail/settings", { ...mailBody(c), aliases }), "Saved");
        } }, t("Save")))));
}

async function mailSpam(p) {
  const d = await API.get("/api/mail");
  const c = d.config;
  if (!c.domain) return p.replaceChildren(h("h2", {}, t("Spam & viruses")), h("div", { class: "muted" }, t("Set the mail domain first (Settings).")));
  const f = mailBody(c);
  const out = h("pre", { class: "mono update-log hidden" });
  const install = (url, label) => h("button", { class: "btn primary", onclick: async (e) => {
    e.target.disabled = true;
    const r = await act(() => API.post(url), "Installing");
    if (r?.job) followJob(r.job, out, async () => { if (c.enabled) await act(() => API.put("/api/mail/settings", f), "Saved"); mailSpam(p); });
  } }, t(label));
  const st = d.spam_stats;
  const LEVELS = [["relaxed", "Relaxed - only obvious spam goes to Junk"], ["normal", "Normal"], ["strict", "Strict - more goes to Junk; check it now and then"]];
  p.replaceChildren(h("h2", {}, t("Spam & viruses")),
    h("div", { class: "card form", style: "max-width:760px" },
      h("div", { class: "muted", style: "font-size:13px" }, t("Incoming mail is checked by Rspamd. Likely spam goes to each person's Junk folder; certain spam is refused. When someone moves a message into Junk, or out of it, the filter learns from it.")),
      !d.spam_installed ? h("div", { class: "note warn" }, t("The spam filter isn't installed yet (Mail Server installed by an earlier version)."), " ",
        install("/api/mail/spam/install", "Install spam filter")) : null,
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.spam, onchange: (e) => (f.spam = e.target.checked) }), t("Filter spam")),
      h("label", {}, t("How strict"), h("select", { onchange: (e) => (f.spam_level = e.target.value) },
        LEVELS.map(([v, l]) => h("option", { value: v, selected: f.spam_level === v }, t(l))))),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.greylist, onchange: (e) => (f.greylist = e.target.checked) }),
        t("Greylisting: ask doubtful senders to try again a few minutes later (real servers do; many spam senders don't)")),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.virus, disabled: !d.virus_installed, onchange: (e) => (f.virus = e.target.checked) }),
        t("Scan attachments for viruses (ClamAV) and refuse infected mail")),
      !d.virus_installed ? h("div", { class: "muted", style: "font-size:13px" }, t("ClamAV keeps its virus list in memory: it needs about 1 GB of RAM."), " ",
        install("/api/mail/virus/install", "Install ClamAV")) : null,
      out,
      h("div", { class: "toolbar", style: "margin:0" }, h("button", { class: "btn primary", onclick: async () => {
        await act(() => API.put("/api/mail/settings", f), "Saved"); mailSpam(p);
      } }, t("Save")))),
    st ? h("div", { class: "card", style: "max-width:760px;margin-top:12px;display:grid;gap:4px" },
      h("b", {}, t("What the filter has seen")),
      h("div", {}, `${t("Checked")}: ${st.scanned ?? 0} · ${t("Refused")}: ${st.refused ?? 0} · ${t("To Junk")}: ${st.junk ?? 0} · ${t("Greylisted")}: ${st.greylisted ?? 0}`),
      h("div", { class: "muted", style: "font-size:13px" }, `${t("Learned")}: ${st.learned_spam ?? 0} ${t("spam")}, ${st.learned_ham ?? 0} ${t("good mail")}`),
      h("div", { class: "muted", style: "font-size:12px" }, t("The filter starts judging by what it learned after about 200 spam and 200 good messages; until then it uses its built-in rules."))) : null);
}

async function mailImport(p) {
  const d = await API.get("/api/mail");
  if (!d.config.enabled) return p.replaceChildren(h("h2", {}, t("Import mail")), h("div", { class: "muted" }, t("Turn the Mail Server on first.")));
  const f = { host: "", port: 993, security: "ssl", accounts: [{ login: "", password: "", user: d.mail_users[0] || "" }] };
  const rows = h("div", { style: "display:grid;gap:8px" });
  const draw = () => rows.replaceChildren(...f.accounts.map((a, i) => h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap" },
    h("input", { value: a.login, placeholder: t("user name there"), autocomplete: "off", translate: "no", style: "width:220px", oninput: (e) => (a.login = e.target.value.trim()) }),
    h("input", { type: "password", value: a.password, placeholder: t("password there"), autocomplete: "new-password", style: "width:180px", oninput: (e) => (a.password = e.target.value) }),
    h("span", { class: "muted" }, "→"),
    h("select", { onchange: (e) => (a.user = e.target.value) }, d.mail_users.map((u) => h("option", { value: u, selected: u === a.user, translate: "no" }, u))),
    f.accounts.length > 1 ? h("button", { class: "btn", onclick: () => { f.accounts.splice(i, 1); draw(); } }, "✕") : null)));
  draw();
  const stat = h("div");
  const portIn = h("input", { type: "number", value: 993, style: "width:100px", oninput: (e) => (f.port = +e.target.value) });
  const showStatus = async () => {
    let st;
    try { st = await API.get("/api/mail/import"); } catch { return; }
    if (!st.state) return stat.replaceChildren();
    const live = st.running;
    stat.replaceChildren(h("div", { class: "card", style: "max-width:900px;margin-top:12px;display:grid;gap:8px" },
      h("div", { style: "display:flex;gap:10px;align-items:center" }, h("b", {}, live ? t("Importing…") : st.state === "stopped" ? t("Stopped - start it again to continue where it left off")
          : `${(st.accounts || []).filter((a) => a.state === "done").length} / ${(st.accounts || []).length} ${t("mailbox(es) brought over")}`),
        live ? h("button", { class: "btn", style: "margin-left:auto", onclick: async () => { await act(() => API.post("/api/mail/import/stop"), "Stopped"); showStatus(); } }, t("Stop")) : null),
      (st.accounts || []).map((a) => h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
        h("span", { class: `pill ${a.state === "done" ? "ok" : a.state === "failed" ? "err" : ""}` }, t(a.state)),
        h("span", { translate: "no" }, `${a.login} → ${a.user}`),
        h("span", { class: "muted" }, a.total != null ? `${a.done} / ${a.total}` : `${a.done}`),
        a.error ? h("span", { class: "muted", style: "color:var(--err,#f87171)" }, a.error) : null)),
      (st.log || []).length ? h("pre", { class: "mono update-log", style: "max-height:220px" }, st.log.join("\n")) : null));
    if (live && p.isConnected) setTimeout(showStatus, 3000);
  };
  p.replaceChildren(h("h2", {}, t("Import mail")),
    h("div", { class: "card form", style: "max-width:900px" },
      h("div", { class: "muted", style: "font-size:13px" }, t("Bring mailboxes over from another mail server (your hosting provider, Gmail, Microsoft 365, a Synology with MailPlus...) over IMAP: all folders, read and flagged state and dates. Running it again later only brings new mail, so you can import once now and again just before switching the MX record.")),
      h("label", {}, t("Other server (IMAP)"), h("input", { placeholder: "imap.example.com", translate: "no", oninput: (e) => (f.host = e.target.value.trim()) })),
      h("div", { style: "display:flex;gap:10px;flex-wrap:wrap" },
        h("label", {}, t("Port"), portIn),
        h("label", {}, t("Security"), h("select", { onchange: (e) => { f.security = e.target.value; f.port = portIn.value = e.target.value === "ssl" ? 993 : 143; } },
          h("option", { value: "ssl" }, "SSL/TLS (993)"), h("option", { value: "starttls" }, "STARTTLS (143)")))),
      h("div", { class: "muted", style: "font-size:12px" }, t("Gmail and Microsoft 365: use an app password. The other server needs a valid certificate.")),
      h("b", {}, t("Mailboxes")), rows,
      h("div", { class: "toolbar", style: "margin:0" },
        h("button", { class: "btn", onclick: () => { f.accounts.push({ login: "", password: "", user: d.mail_users[0] || "" }); draw(); } }, t("Add mailbox")),
        h("button", { class: "btn primary", onclick: async () => {
          const r = await act(() => API.post("/api/mail/import", f), "Import started");
          if (r) showStatus();
        } }, t("Start import"))),
      h("div", { class: "muted", style: "font-size:12px" }, t("Passwords are only kept while the import runs."))),
    stat);
  showStatus();
}

async function mailDns(p) {
  const r = await API.get("/api/mail/dns");
  p.replaceChildren(h("h2", {}, t("DNS records")),
    r.records.length ? h("div", {},
      h("p", { class: "muted", style: "font-size:13px" }, t("Add these at your domain's DNS provider. Without them other servers won't deliver to you, or will treat your mail as spam.")),
      h("table", { class: "fs-table" },
        h("tr", {}, ...["Type", "Name", "Value", ""].map((x) => h("th", {}, x ? t(x) : ""))),
        r.records.map((x) => h("tr", {},
          h("td", { translate: "no" }, x.type), h("td", { translate: "no", class: "mono", style: "font-size:12px" }, x.name),
          h("td", { translate: "no", class: "mono", style: "font-size:12px;word-break:break-all;max-width:420px;white-space:normal;overflow:visible" }, x.value),
          h("td", { class: "muted", style: "font-size:12px;white-space:normal;overflow:visible;min-width:200px" }, t(x.why),
            " ", h("button", { class: "btn", style: "padding:2px 8px", onclick: () => navigator.clipboard?.writeText(x.value).then(() => toast(t("Copied"))) }, "⧉"))))))
      : h("div", { class: "muted" }, t("Set the mail domain first (Settings).")));
}

// follow an install job's log (containers.py start_job)
function followJob(job, out, after) {
  out.classList.remove("hidden");
  const tick = async () => {
    try {
      const r = await API.get(`/api/containers/jobs/${job}`);
      out.textContent = (r.log || []).join("\n");
      out.scrollTop = out.scrollHeight;
      if (r.state !== "running") return after(r);
    } catch { /* (keep trying) */ }
    if (out.isConnected) setTimeout(tick, 2000);
  };
  tick();
}

// My Mail: each person's own mailbox (any user with one)
WM.register("mymail", {
  name: "My Mail", icon: "✉", color: "#2563eb", w: 760, h: 640,
  async open(body) {
    let d;
    try { d = await API.get("/api/mail/me"); } catch (e) { return body.replaceChildren(h("div", { class: "note warn" }, e.message)); }
    if (!d.mailbox) return body.replaceChildren(h("div", { class: "pad" }, h("div", { class: "muted" }, t("You don't have a mailbox on this NAS. Ask your administrator."))));
    const web = d.web_host || location.hostname;
    const row = (k, v) => h("div", { style: "display:flex;gap:10px;flex-wrap:wrap" }, h("span", { class: "muted", style: "min-width:170px" }, t(k)), h("span", { translate: "no", class: "mono", style: "font-size:13px" }, v));
    body.replaceChildren(h("div", { class: "pad", style: "display:grid;gap:12px;overflow:auto" },
      h("div", { class: "card", style: "display:grid;gap:8px" },
        h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
          h("b", { translate: "no", style: "font-size:18px" }, d.address),
          h("div", { style: "margin-left:auto;display:flex;gap:6px" },
            d.webmail ? h("a", { class: "btn primary", href: `https://${web}/SOGo/`, target: "_blank", rel: "noopener" }, t("Open webmail")) : null)),
        d.aliases.length ? h("div", { class: "muted", style: "font-size:13px" }, t("Mail to these addresses comes to you too:"), " ", h("span", { translate: "no" }, d.aliases.join(", "))) : null,
        d.size != null ? h("div", { class: "muted", style: "font-size:13px" }, `${t("Mailbox size")}: ${fmtBytes(d.size)}`) : null),
      d.webmail ? h("div", { class: "card", style: "display:grid;gap:6px" },
        h("b", {}, t("Out of office, forwarding and filters")),
        h("div", { class: "muted", style: "font-size:13px" }, t("Set an automatic reply while you're away, forward your mail to another address, or sort mail into folders: in webmail, under Preferences > Mail.")),
        h("div", {}, h("a", { class: "btn", href: `https://${web}/SOGo/so/${encodeURIComponent(d.user)}/Preferences`, target: "_blank", rel: "noopener" }, t("Open mail preferences")))) : null,
      d.spam ? h("div", { class: "card", style: "display:grid;gap:6px" },
        h("b", {}, t("Spam")),
        h("div", { class: "muted", style: "font-size:13px" }, t("Likely spam goes to your Junk folder. Move spam that got through into Junk, and good mail that landed there back to your inbox: the filter learns from both."))) : null,
      h("div", { class: "card", style: "display:grid;gap:6px" },
        h("b", {}, t("Mail apps (Outlook, Thunderbird, phones)")),
        row("User name", d.user), row("Password", t("your NAS password")),
        row("Incoming (IMAP)", `${d.mail_host} · 993 · SSL/TLS`),
        row("Outgoing (SMTP)", `${d.mail_host} · 587 · STARTTLS`),
        d.webmail ? row("Exchange / ActiveSync", web) : null,
        d.webmail ? row("Calendars and contacts", `https://${web}/SOGo/dav/${d.user}/`) : null,
        h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px" },
          h("button", { class: "btn", onclick: async () => {
            const r = await fetch("/api/mail/me/apple-profile", { headers: { Authorization: `Bearer ${API.token}` } });
            if (!r.ok) return toast(t("Couldn't make the file"));
            const a = h("a", { href: URL.createObjectURL(await r.blob()), download: `mail-${d.user}.mobileconfig` });
            document.body.append(a); a.click(); a.remove();
          } }, t("iPhone, iPad and Mac set-up file")),
          h("span", { class: "muted", style: "font-size:12px" }, t("Open it on the device, then install it in Settings > General > VPN & Device Management. It asks for your password; it doesn't contain it.")))),
      ));
  },
});
