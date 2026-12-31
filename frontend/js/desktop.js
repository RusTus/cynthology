// Login, desktop icons, main menu, widgets, clock.
const DESKTOP_APPS = ["files", "storage", "control", "appcenter", "containers", "backup", "monitor"];

async function boot() {
  // session handed over from the HTTP origin by the setup wizard (see setup.js)
  const frag = new URLSearchParams(location.hash.slice(1));
  if (frag.get("token")) {
    history.replaceState(null, "", location.pathname);
    // Only the setup wizard / network change hand a session over like this. A link from anywhere else
    // could sign you in to someone else's account (and your uploads would land there): ask first.
    let ok = false;
    try { ok = !!document.referrer && new URL(document.referrer).hostname === location.hostname; } catch { }
    if (!ok) {
      const prev = API.token; API.token = frag.get("token");
      let who = null, movedBy = null;
      try { who = (await API.get("/api/auth/me")).user; } catch { }
      // a network change moving the NAS to a new address: the same person's own session, coming to confirm it
      if (who && frag.get("net-confirm")) { try { movedBy = (await API.get("/api/network")).status.pending?.by; } catch { } }
      API.token = prev;
      ok = !!who && (movedBy === who || confirm(t("A link wants to sign you in as") + ` "${who}". ` + t("Continue only if you opened this link yourself from your NAS.")));
    }
    if (!ok) { frag.delete("open"); frag.delete("net-confirm"); }
    else { API.token = frag.get("token"); sessionStorage.setItem("cyn-token", API.token); }
    if (frag.get("open") === "create-pool") boot.after = () => openCreatePool();
    if (frag.get("net-confirm")) boot.after = () => act(() => API.post("/api/network/confirm"), "Network settings saved - you are on the new address");
  }
  if (API.token) {
    try { const me = await API.get("/api/auth/me"); return startDesktop(me); } catch { /* fall through to login */ }
  }
  translatePage();
  document.getElementById("login-host").textContent = location.hostname;
  applyPortal();
  if (await firstAccount()) return;
  let ticket = null;
  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = document.getElementById("login-err");
    err.textContent = "";
    try {
      let r;
      if (!ticket) {
        r = await API.post("/api/auth/login", {
          username: document.getElementById("login-user").value,
          password: document.getElementById("login-pass").value,
        });
        if (r.need_otp || r.need_passkey) {   // password OK - now the 2nd step (code, or passkey)
          ticket = r.ticket;
          document.getElementById("login-step1").classList.add("hidden");
          const step2 = document.getElementById("login-step2");
          step2.classList.remove("hidden");
          document.getElementById("pk-login")?.classList.add("hidden");
          if (r.need_passkey) passkeyStep(step2, r.passkey_hosts || []);
          else document.getElementById("login-code").focus();
          return;
        }
      } else {
        try { r = await API.post("/api/auth/otp", { ticket, code: document.getElementById("login-code").value }); }
        catch (ex) {
          if (/expired|Too many/.test(ex.message)) { ticket = null; document.getElementById("login-step2").classList.add("hidden"); document.getElementById("login-step1").classList.remove("hidden"); }
          document.getElementById("login-code").value = "";
          throw ex;
        }
      }
      API.token = r.token;
      sessionStorage.setItem("cyn-token", r.token);
      startDesktop(r);
    } catch (ex) { err.textContent = ex.message; }
  });
  // Passkeys: sign in without a password - or use one instead of the 6-digit code
  if (window.PublicKeyCredential && window.isSecureContext && !/^[0-9.]+$|:/.test(location.hostname)) {
    const viaPasskey = async () => {
      const err = document.getElementById("login-err");
      err.textContent = "";
      try {
        const r = await passkeySignIn(ticket);
        API.token = r.token;
        sessionStorage.setItem("cyn-token", r.token);
        startDesktop(r);
      } catch (ex) { if (ex.name !== "NotAllowedError") err.textContent = ex.message; }
    };
    const b1 = h("button", { type: "button", id: "pk-login", class: "login-alt", onclick: viaPasskey }, t("Sign in with a passkey"));
    const b2 = h("button", { type: "button", class: "login-alt", onclick: viaPasskey }, t("Use a passkey instead"));
    document.querySelector("#login-form button[type=submit]").after(b1);
    document.getElementById("login-step2").append(b2);
  }
}


// A ready-to-boot image's first start: no account yet - make the administrator here (then the setup wizard).
async function firstAccount() {
  let open = false;
  try { open = (await API.get("/api/first-account")).open; } catch { }
  if (!open) return false;
  const form = document.getElementById("login-form");
  const user = h("input", { placeholder: t("User name"), autocomplete: "username", required: true, autocapitalize: "none", spellcheck: "false" });
  const pass = h("input", { type: "password", placeholder: t("Password"), autocomplete: "new-password", required: true });
  const again = h("input", { type: "password", placeholder: t("Password again"), autocomplete: "new-password", required: true });
  const err = h("div", { class: "err" });
  const card = h("form", { class: "login-card" },
    form.querySelector(".logo").cloneNode(true),
    h("div", { style: "font-weight:600" }, t("Welcome! Create your administrator account")),
    h("div", { class: "muted", style: "font-size:12px" }, t("This NAS is new. The account you make now runs it - you can add more people later in Control Panel.")),
    user, pass, again,
    h("button", { type: "submit" }, t("Create account")), err);
  card.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    if (pass.value !== again.value) { err.textContent = t("The two passwords are different"); return; }
    try {
      const r = await API.post("/api/first-account", { username: user.value.trim().toLowerCase(), password: pass.value });
      if (!r.token) return location.reload();
      API.token = r.token;
      sessionStorage.setItem("cyn-token", r.token);
      card.remove(); form.classList.remove("hidden");
      startDesktop(r);
    } catch (ex) { err.textContent = ex.message; }
  });
  form.classList.add("hidden");
  form.after(card);
  user.focus();
  return true;
}


// The account's 2nd step is a passkey (no authenticator app): no code field - the passkey button, or,
// where passkeys can't work (an IP address, another name), where to open the NAS instead.
function passkeyStep(step2, hosts) {
  for (const el of [...step2.children]) if (!el.classList.contains("login-alt")) el.classList.add("hidden");
  document.querySelector("#login-form button[type=submit]").classList.add("hidden");
  const here = step2.querySelector(".login-alt") && (!hosts.length || hosts.includes(location.hostname));
  if (here) {
    step2.prepend(h("div", {}, t("Confirm it's you with your passkey.")));
    step2.querySelector(".login-alt").textContent = t("Use your passkey");
    step2.querySelector(".login-alt").focus();
    return;
  }
  step2.querySelector(".login-alt")?.classList.add("hidden");
  step2.prepend(h("div", {}, t("Your account signs in with a passkey, which only works at the address it was made for. Open:"),
    ...hosts.map(x => h("div", {}, h("a", { href: `https://${x}${location.port ? ":" + location.port : ""}/`, translate: "no" }, `https://${x}`)))));
}


// Control Panel > Login Portal: title, welcome message and background of the sign-in page.
async function applyPortal() {
  let p;
  try { p = await (await fetch("/api/portal")).json(); } catch { return; }
  try {                     // the NAS's default language for people who haven't chosen one: applies from now on
    const before = localStorage.getItem("cyn-lang-default") || "auto";
    if (p.lang && p.lang !== before) {
      localStorage.setItem("cyn-lang-default", p.lang);
      if ((localStorage.getItem("cyn-lang") || "auto") === "auto" && !sessionStorage.getItem("cyn-lang-reloaded")) {
        sessionStorage.setItem("cyn-lang-reloaded", "1"); return location.reload();
      }
    }
  } catch { /* (storage blocked) */ }
  const card = document.querySelector("#login .login-card");
  if (p.title) card.querySelector(".logo").lastChild.textContent = " " + p.title;
  if (!p.show_host) document.getElementById("login-host").textContent = "";
  if (p.server_name) document.title = `${p.server_name} - Cairnstone NAS`;
  if (p.message) {
    const m = document.createElement("div");
    m.className = "login-msg";
    m.textContent = p.message;                       // (text only - never HTML)
    card.querySelector(".logo").after(m);
  }
  const login = document.getElementById("login");
  if (p.background === "custom" && p.has_background) login.style.background = 'center / cover no-repeat url("/api/portal/background")';
  else if (WALLPAPERS[p.background]) login.style.background = WALLPAPERS[p.background];
}

function launcher(id, size = 48, label = true) {
  const a = WM.apps[id];
  const go = () => { document.getElementById("menu").classList.add("hidden"); a.launch ? a.launch() : WM.open(id); };
  return h("button", { class: "launch" + (a.ext ? " ext" : ""), "data-app": id, title: label ? null : a.name, onclick: go },
    a.tile ? a.tile(size) : appTile(id, size), label ? (a.short || a.name) : null);
}

// Pinned apps: on the desktop and on the taskbar. Every app is in the main menu; right-click one (anywhere) to pin it.
// Saved with the account, so the same pins show in every browser.
const Pins = {
  list(kind) { return kind === "desktop" ? (PREFS.desktop || DESKTOP_APPS) : (PREFS.taskbar || []); },
  has(kind, id) { return this.list(kind).includes(id); },
  // shown only if the app is in this person's menu (apps they can't use are left out of it)
  usable(id) { return !!WM.apps[id] && !!document.querySelector(`#menu .launch[data-app="${CSS.escape(id)}"]`); },
  async toggle(kind, id) {
    const l = this.list(kind).filter((x) => x !== id);
    if (!this.has(kind, id)) l.push(id);
    PREFS[kind] = l;
    this.render();
    try { await API.put("/api/account", { prefs: { [kind]: l } }); } catch (e) { toast("Error: " + e.message); }
  },
  render() {
    const icons = document.getElementById("icons"), pins = document.getElementById("pins");
    if (!icons || !pins) return;
    icons.replaceChildren(...this.list("desktop").filter((id) => this.usable(id)).map((id) => launcher(id)));
    pins.replaceChildren(...this.list("taskbar").filter((id) => this.usable(id)).map((id) => launcher(id, 22, false)));
  },
  // right-click menu for an app icon
  menu(e) {
    const b = e.target.closest(".launch[data-app]");
    if (!b) return;
    e.preventDefault(); e.stopPropagation();
    const id = b.dataset.app;
    document.querySelectorAll(".pin-menu").forEach((m) => m.remove());
    const item = (kind, on, off) => h("button", { onclick: () => { m.remove(); this.toggle(kind, id); } }, this.has(kind, id) ? t(off) : t(on));
    const m = h("div", { class: "pin-menu" },
      h("button", { onclick: () => { m.remove(); b.click(); } }, t("Open")),
      item("desktop", "📌 Pin to desktop", "Remove from desktop"),
      item("taskbar", "📌 Pin to taskbar", "Remove from taskbar"));
    m.style.left = Math.min(e.clientX, innerWidth - 200) + "px";
    m.style.top = Math.min(e.clientY, innerHeight - 130) + "px";
    document.body.append(m);
    setTimeout(() => document.addEventListener("click", () => m.remove(), { once: true }));
  },
};

// The app menu lists every app A-Z by the name shown (in the person's language), built-in and installed alike.
function sortMenu() {
  const m = document.getElementById("menu");
  const coll = new Intl.Collator(document.documentElement.lang || undefined, { sensitivity: "base", numeric: true });
  const items = [...m.querySelectorAll(":scope > .launch")];
  const label = (b) => b.lastChild.textContent.trim();    // (the label, not the tile's letter)
  const sorted = [...items].sort((a, b) => coll.compare(label(a), label(b)));
  if (sorted.some((b, i) => b !== items[i])) m.append(...sorted);
}

// The app menu grows sideways (more columns) rather than down past the bottom of the screen.
function fitMenu() {
  const m = document.getElementById("menu");
  if (m.classList.contains("hidden")) return;
  if (matchMedia("(max-width: 700px)").matches) { m.style.gridTemplateColumns = ""; return; }
  const n = m.querySelectorAll(".launch").length;
  const rowH = Math.max(80, ...[...m.querySelectorAll(".launch")].map((b) => b.offsetHeight)) + 8;   // (tallest label: 3 lines)
  const rows = Math.max(1, Math.floor((window.innerHeight - 46 - 12 - 28 + 8) / rowH));
  const most = Math.max(4, Math.floor((window.innerWidth - 12 - 28 + 8) / 104));
  m.style.gridTemplateColumns = `repeat(${Math.min(most, Math.max(4, Math.ceil(n / rows)))}, 96px)`;
}

function startDesktop(me) {
  document.getElementById("login").classList.add("hidden");
  if (me.enroll_required) return requiredTwoFactor(me);
  if (me.pw_change_required) return requiredPasswordChange(me);
  document.getElementById("desktop").classList.remove("hidden");
  document.getElementById("user-btn").replaceChildren(svgIcon("user", 18), h("span", { class: "user-name" }, me.user));
  document.getElementById("menu-btn").replaceChildren(svgIcon("menu", 18));
  document.getElementById("usb-btn").replaceChildren(svgIcon("eject", 18));
  document.getElementById("search-btn").replaceChildren(svgIcon("search", 18));
  document.getElementById("search-btn").onclick = () => WM.open("search");
  document.getElementById("menu").append(...Object.keys(WM.apps).map((id) => launcher(id)));
  sortMenu();
  Pins.render();
  AppLaunch.refresh();                                   // installed apps and packages, after the built-in ones
  for (const where of ["menu", "icons", "pins"]) document.getElementById(where).addEventListener("contextmenu", (e) => Pins.menu(e));
  let pinT = null;                                       // apps taken out of the menu later (rights) leave the pins too
  new MutationObserver(() => { clearTimeout(pinT); pinT = setTimeout(() => Pins.render(), 100); })
    .observe(document.getElementById("menu"), { childList: true });

  const toggle = (id) => (e) => { e.stopPropagation(); document.getElementById(id).classList.toggle("hidden"); };
  document.getElementById("menu-btn").onclick = (e) => {
    toggle("menu")(e); fitMenu();
    if (!document.getElementById("menu").classList.contains("hidden")) AppLaunch.refresh();   // (installed since)
  };
  window.addEventListener("resize", fitMenu);
  document.getElementById("user-btn").onclick = toggle("user-menu");
  document.addEventListener("click", () => document.querySelectorAll(".menu").forEach((m) => m.classList.add("hidden")));
  document.getElementById("user-menu").onclick = async (e) => {
    const a = e.target.dataset.act;
    if (a === "personal") WM.open("personal");
    else if (a === "logout") { await API.post("/api/auth/logout"); sessionStorage.removeItem("cyn-token"); location.reload(); }
    else if (a && confirm(`Really ${a === "reboot" ? "restart" : "shut down"} the server?`)) act(() => API.post(`/api/system/power/${a}`), "Command sent");
  };

  if (me.idle_logout_minutes > 0) idleLogout(me.idle_logout_minutes);
  const clock = () => (document.getElementById("clock").textContent = new Date().toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }));
  clock(); setInterval(clock, 15000);
  widgets(); setInterval(widgets, 5000);
  usbIndicator(); setInterval(usbIndicator, 5000);
  document.getElementById("usb-btn").onclick = toggle("usb-menu");
  if (!me.admin) document.querySelectorAll('.launch[data-app="gitserver"], .launch[data-app="m365"], .launch[data-app="vmware"], .launch[data-app="pbs"], .launch[data-app="mail"], .launch[data-app="diskimages"], .launch[data-app="space"], .launch[data-app="agentos"], .launch[data-app="livetv"], .launch[data-app="capture"]').forEach((b) => b.remove());
  API.get("/api/mail/me").then((m) => { if (!m.mailbox) document.querySelectorAll('.launch[data-app="mymail"]').forEach((b) => b.remove()); })
    .catch(() => document.querySelectorAll('.launch[data-app="mymail"]').forEach((b) => b.remove()));
  API.get("/api/m365/me").then((m) => { if (!m.linked) document.querySelectorAll('.launch[data-app="m365me"]').forEach((b) => b.remove()); })
    .catch(() => document.querySelectorAll('.launch[data-app="m365me"]').forEach((b) => b.remove()));
  if (!me.admin) API.get("/api/privileges/mine").then((m) => {      // (Control Panel > Application Privileges)
    if (!m.files) document.querySelectorAll('.launch[data-app="files"]').forEach((b) => b.remove());
    if (m.photos === false) document.querySelectorAll('.launch[data-app="photos"]').forEach((b) => b.remove());
    if (m.dav === false) document.querySelectorAll('.launch[data-app="calendar"], .launch[data-app="contacts"]').forEach((b) => b.remove());
  }).catch(() => {});
  Pins.render();                                          // (without the apps just left out above)
  API.get("/api/account").then(async (a) => { await applyPrefs(a.prefs); if (!boot.after) reopenWindows(); }).catch(() => {});
  if (boot.after) boot.after();
  else if (me.admin) API.get("/api/setup/status").then((s) => s.needs_setup && runSetupWizard());
}

const NET_HIST = { last: null, rx: [], tx: [] };
const UPDATE_INFO = { available: false, checked: 0 };

function openControl(section, focus) {
  if (focus) CP_FOCUS = focus;
  WM.open("control");
  setTimeout(() => document.querySelector(`.cp-item[data-k="${section}"]`)?.click(), 50);
}

const PROTECTION = { checked: 0, rows: null };

// Data protection at a glance: shared folders without a backup, or with gaps (Backup > Protection overview).
function protectionWidget() {
  const rows = (PROTECTION.rows || []).filter((r) => ["exposed", "partial", "good"].includes(r.level));   // (backup stores and "no backup needed" don't count)
  if (!rows.length) return null;
  const bad = rows.filter((r) => r.level === "exposed"), gaps = rows.filter((r) => r.level === "partial");
  const open = (e) => { e.preventDefault(); WM.open("backup", "protection"); };
  const cls = bad.length ? "bad" : gaps.length ? "warn" : "ok";
  return h("div", { class: "widget" }, h("h4", {}, t("Data protection")),
    h("a", { href: "#", class: "w-health " + cls, style: "text-decoration:none;color:inherit", onclick: open },
      h("div", { class: "w-health-icon" }, bad.length || gaps.length ? "!" : "✓"),
      h("div", {}, h("div", { class: "w-health-title" }, bad.length ? `${bad.length} ${t("not backed up")}` : gaps.length ? `${gaps.length} ${t("with gaps")}` : t("All protected")),
        h("div", { class: "muted", style: "font-size:12px" }, `${rows.length - bad.length - gaps.length} ${t("of")} ${rows.length} ${t("shared folders fully protected")}`))),
    ...[...bad, ...gaps].slice(0, 3).map((r) => h("div", { class: "w-issue", title: r.reasons.map((x) => t(x)).join("\n") },
      (r.level === "exposed" ? "⛔ " : "⚠️ ") + r.share + " - " + t(r.reasons[0] || ""))));
}

// VPN Client on: a line in System Health saying whether it's connected, and for the whole NAS or which apps.
const VPNB = { checked: 0, data: null };
function vpnLine() {
  const v = VPNB.data;
  if (!v || !v.enabled) return null;
  const scope = v.mode === "selected" ? (v.apps.length ? v.apps.join(", ") : t("no apps chosen")) : t("whole NAS");
  const via = [v.via, v.where].filter(Boolean).join(" · ");
  const state = v.connected ? t("connected") : v.killswitch ? t("not connected - internet blocked") : t("not connected");
  return h("a", { href: "#", class: "w-vpn " + (v.connected ? "ok" : "warn"), title: `${t("VPN Client")}: ${via}`,
    onclick: (e) => { e.preventDefault(); openControl("vpn"); } },
    h("span", { class: "w-vpn-icon" }, v.connected ? "🔒" : "⚠️"),
    h("span", {}, h("b", {}, `VPN ${state}`), h("span", { class: "muted" }, ` - ${scope}`),
      h("div", { class: "w-vpn-kv" },
        via ? [h("span", { class: "muted" }, t("Provider")), h("span", {}, via)] : null,
        v.public_ip ? [h("span", { class: "muted" }, t("Public IP")), h("span", {}, v.public_ip)] : null,
        v.server ? [h("span", { class: "muted" }, t("Server")), h("span", { title: v.server }, v.server)] : null,
        v.kind ? [h("span", { class: "muted" }, t("Type")), h("span", {}, v.kind)] : null)));
}

// Memory by app: one coloured bar split by VM / Docker app / service, then the biggest ones by name.
const MEMUSE = { checked: 0, data: null };
const MEM_KIND = { vm: ["🖥", "#8b5cf6", "Virtual machine"], app: ["📦", "#0ea5b7", "Docker app"],
  service: ["⚙", "#3b82f6", "Service"], users: ["👤", "#f59e0b", "Signed-in users"], system: ["🐧", "#64748b", "System"] };
function memoryWidget() {
  const m = memUseData();
  if (!m) return null;
  const gb = (b) => b >= 1 << 30 ? `${(b / 2 ** 30).toFixed(1)} GB` : `${Math.round(b / 2 ** 20)} MB`;
  const pct = (b) => (100 * b) / m.total;
  const top = m.rows.slice(0, 6), rest = m.rows.slice(6).reduce((s, r) => s + r.bytes, 0) + m.other;
  const segs = [...top.map((r) => [MEM_KIND[r.kind]?.[1] || "#64748b", r.bytes, r.name]), ["#94a3b8", rest, t("Other (system and small programs)")],
    ["rgba(148,163,184,.25)", m.cache, t("Disk cache - given back whenever something needs it")]];
  return h("div", { class: "widget" }, h("h4", {}, t("Memory by app")),
    h("div", { class: "w-membar" }, segs.map(([c, b, n]) => h("div", { style: `width:${pct(b)}%;background:${c}`, title: `${n}: ${gb(b)}` }))),
    h("div", { class: "muted", style: "font-size:12px;margin:4px 0 6px" }, `${gb(m.used)} ${t("in use of")} ${gb(m.total)} · ${gb(m.cache)} ${t("cache")}`),
    ...top.map((r) => h("div", { class: "w-memrow", title: t(MEM_KIND[r.kind]?.[2] || "") },
      h("span", { class: "w-memdot", style: `background:${MEM_KIND[r.kind]?.[1] || "#64748b"}` }),
      h("span", { class: "w-memname" }, `${MEM_KIND[r.kind]?.[0] || ""} ${r.name}`), h("span", {}, gb(r.bytes)))),
    rest >= 16 << 20 ? h("div", { class: "w-memrow muted" }, h("span", { class: "w-memdot", style: "background:#94a3b8" }),
      h("span", { class: "w-memname" }, t("Other")), h("span", {}, gb(rest))) : null);
}
const memUseData = () => MEMUSE.data && MEMUSE.data.total ? MEMUSE.data : null;

async function widgets() {
  const [info, stats, pools, health] = await Promise.all([API.get("/api/system/info"), API.get("/api/system/stats"), API.get("/api/storage/pools"), API.get("/api/health")]);
  if (info.hostname) document.title = `${info.hostname} - Cairnstone NAS`;      // (like DSM: the NAS's name in the browser tab)
  const bad = health.status !== "healthy";
  // network rate history for the sparkline
  if (NET_HIST.last) {
    const dt = Math.max(1, stats.t - NET_HIST.last.t);
    NET_HIST.rx.push((stats.net.recv - NET_HIST.last.net.recv) / dt); NET_HIST.tx.push((stats.net.sent - NET_HIST.last.net.sent) / dt);
    if (NET_HIST.rx.length > 36) { NET_HIST.rx.shift(); NET_HIST.tx.shift(); }
  }
  NET_HIST.last = stats;
  if (Date.now() - UPDATE_INFO.checked > 3600e3) {     // check hourly (the server caches GitHub too)
    UPDATE_INFO.checked = Date.now();
    API.get("/api/update").then((u) => { UPDATE_INFO.available = !!u.update_available; UPDATE_INFO.version = u.latest?.version; }).catch(() => {});
  }
  if (Date.now() - VPNB.checked > 15e3) {               // (VPN Client badge; administrators only)
    VPNB.checked = Date.now();
    API.get("/api/vpnclient/badge").then((r) => { VPNB.data = r; }).catch(() => { VPNB.data = null; });
  }
  if (Date.now() - MEMUSE.checked > 15e3) {             // (every 15 s; administrators only - others get 403)
    MEMUSE.checked = Date.now();
    API.get("/api/system/memory").then((r) => { MEMUSE.data = r; }).catch(() => { MEMUSE.data = null; });
  }
  if (Date.now() - PROTECTION.checked > 300e3) {        // (every 5 minutes; administrators only - others get 403)
    PROTECTION.checked = Date.now();
    API.get("/api/protection").then((r) => { PROTECTION.rows = r; }).catch(() => { PROTECTION.rows = null; });
  }
  const meter = (label, pct) => h("div", { class: "w-meter" }, h("span", {}, label), h("div", { class: "bar" }, h("div", { style: `width:${pct}%` })), h("span", {}, `${pct.toFixed(0)}%`));
  const spark = h("canvas", { class: "w-spark", width: 248, height: 54 });
  const ctx = spark.getContext("2d"), max = Math.max(1024, ...NET_HIST.rx, ...NET_HIST.tx);
  for (const [series, color] of [[NET_HIST.rx, "#0ea5b7"], [NET_HIST.tx, "#3b82f6"]]) {
    ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = 1.6;
    series.forEach((v, i) => { const x = (i / 35) * 248, y = 52 - (v / max) * 48; i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
  }
  const kv = (k, v) => h("div", { class: "w-kv" }, h("span", { class: "muted" }, k), h("span", {}, v));
  document.getElementById("widgets").replaceChildren(
    h("div", { class: "widget" }, h("h4", {}, "System Health"),
      h("div", { class: "w-health " + (health.status === "critical" ? "bad" : bad ? "warn" : "ok") },
        h("div", { class: "w-health-icon" }, bad ? "!" : "✓"),
        h("div", {}, h("div", { class: "w-health-title" }, bad ? "Attention needed" : "Healthy"),
          h("div", { class: "muted", style: "font-size:12px" }, bad ? `${health.issues.length} issue(s)` : "Your NAS is working well."))),
      ...health.issues.slice(0, 3).map((i) => h("div", { class: "w-issue", title: i.detail }, (i.level === "critical" ? "⛔ " : "⚠️ ") + i.title)),
      // a pool still doing its first sync (or growing): not a problem, but the NAS is slower meanwhile
      ...(pools || []).filter((p) => /^(optimizing|expanding)/.test(p.status || "")).map((p) => {
        const pct = (p.status.match(/\(([^)]*)\)/) || [])[1] || "";            // ("69.6%, 6 h left")
        const what = p.status.startsWith("expanding") ? t("expanding") : t("first sync");
        return h("div", { class: "w-issue", style: "color:var(--muted, #9aa4b2)", title: t("The pool can be used normally meanwhile. Writes - VMs especially - are slower until it finishes (Storage Manager > RAID sync speed).") },
          `🔄 ${p.label}: ${what} ${pct} - ${t("the NAS may be slower until it finishes")}`);
      }),
      kv("Server name", info.hostname), kv("LAN", (info.ips || [])[0] || "-"), kv("Uptime", fmtUptime(info.uptime)),
      vpnLine(),
      UPDATE_INFO.available ? h("a", { href: "#", class: "w-update", onclick: (e) => { e.preventDefault(); openControl("update"); } },
        `⬆ Update ${UPDATE_INFO.version} available`) : null),
    h("div", { class: "widget" }, h("h4", {}, "Resource Monitor"), meter("CPU", stats.cpu), meter("RAM", stats.mem.percent),
      h("div", { class: "w-kv" }, h("span", { style: "color:#3b82f6" }, `↑ ${fmtBytes(NET_HIST.tx.at(-1) || 0)}/s`), h("span", { style: "color:#0ea5b7" }, `↓ ${fmtBytes(NET_HIST.rx.at(-1) || 0)}/s`)),
      spark),
    memoryWidget(),
    protectionWidget(),
    h("div", { class: "widget" }, h("h4", {}, "Storage"),
      pools.length ? pools.map((p) => meter(p.label, p.total ? (100 * p.used) / p.total : 0))
        : h("div", { class: "muted", style: "font-size:12px" }, "No storage pools yet")));
}

boot();

// Taskbar eject button: visible while external drives are connected.
async function usbIndicator() {
  let disks = [];
  try { disks = await API.get("/api/usb"); } catch { return; }
  const btn = document.getElementById("usb-btn"), menu = document.getElementById("usb-menu");
  btn.classList.toggle("hidden", !disks.length);
  if (!disks.length) menu.classList.add("hidden");
  menu.replaceChildren(h("div", { class: "muted", style: "padding:6px 12px;font-size:12px" }, "External devices"),
    ...disks.map((dk) => h("div", { style: "display:flex;align-items:center;gap:8px;padding:6px 12px" },
      h("div", { style: "flex:1" }, h("div", {}, dk.model || dk.name), h("div", { class: "muted", style: "font-size:12px" },
        dk.volumes.filter((v) => v.share).map((v) => v.share).join(", ") || (dk.size ? t("not mounted") : t("empty - no card")))),
      dk.volumes.some((v) => v.share) ? h("button", { class: "btn", onclick: async (e) => {
        e.stopPropagation();
        await act(() => API.post(`/api/usb/${dk.name}/eject`), "Ejected - safe to unplug"); usbIndicator();
      } }, "Eject") : null)));
}

// Control Panel > Security > sign-out timer: no mouse or keyboard activity for this long signs the page out
// (across tabs of this browser: activity in one counts for all)
function idleLogout(minutes) {
  const key = "cyn-last-activity";
  const touch = () => { try { localStorage.setItem(key, String(Date.now())); } catch {} };
  let last = Date.now();
  const mark = () => { if (Date.now() - last > 5000) { last = Date.now(); touch(); } };
  for (const ev of ["mousemove", "mousedown", "keydown", "wheel", "touchstart"]) document.addEventListener(ev, mark, { passive: true });
  touch();
  setInterval(async () => {
    let seen = last;
    try { seen = Math.max(seen, +localStorage.getItem(key) || 0); } catch {}
    if (Date.now() - seen > minutes * 60000) {
      try { await API.post("/api/auth/logout"); } catch {}
      sessionStorage.removeItem("cyn-token");
      location.reload();
    }
  }, 30000);
}

// The app: installable (manifest + service worker) and alerts while closed (sw.js, webpush.py). Only on the secure
// address - browsers refuse a service worker on http:// or with a certificate they don't trust (then: no harm).
window.cynInstall = null;
addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); window.cynInstall = e; });
if (window.isSecureContext && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
}
