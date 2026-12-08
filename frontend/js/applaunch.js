// Installed apps (one-click containers and packages) in the main menu. Each opens a small window:
// Open the app, Start / Stop, Info, and where to manage it - or, if you tick it, the app itself straight away.
const AppLaunch = {
  apps: [],
  admin: false,
  DIRECT: "cyn-open-direct",
  COLORS: ["#0ea5e9", "#8b5cf6", "#10b981", "#f59e0b", "#ef4444", "#14b8a6", "#6366f1", "#ec4899"],

  wid: (a) => "ext-" + a.id,
  direct() { try { return JSON.parse(localStorage.getItem(this.DIRECT) || "[]"); } catch { return []; } },
  setDirect(id, on) {
    const s = new Set(this.direct()); on ? s.add(id) : s.delete(id);
    try { localStorage.setItem(this.DIRECT, JSON.stringify([...s])); } catch { }
  },
  color(name) { let n = 0; for (const c of name) n = (n * 31 + c.charCodeAt(0)) >>> 0; return this.COLORS[n % this.COLORS.length]; },

  // Fetches the list and (re)builds its part of the menu - called at sign-in and each time the menu opens.
  async refresh() {
    let r;
    try { r = await API.get("/api/portal/launchers"); } catch { return; }
    this.apps = r.apps; this.admin = r.admin;
    const menu = document.getElementById("menu");
    menu.querySelectorAll(".launch.ext").forEach((b) => b.remove());
    for (const a of this.apps) {
      const id = this.wid(a);
      WM.register(id, { name: a.name, short: a.name.replace(/\s*\([^)]*\)\s*$/, ""),       // (the menu: without the "(…)")
                        icon: a.name.trim().charAt(0).toUpperCase(), color: this.color(a.name), w: 560, h: 370, ext: true,
                        tile: (size) => this.tile(a, size),
                        launch: () => {
                          const cur = this.apps.find((x) => x.id === a.id) || a;
                          if (cur.url && cur.running && this.direct().includes(a.id)) window.open(cur.url, "_blank", "noopener");
                          else WM.open(id);
                        },
                        open: (body, win) => this.window(a.id, body, win) });
      menu.append(launcher(id));
    }
    if (typeof Pins !== "undefined") Pins.render();
    if (typeof sortMenu === "function") sortMenu();
    if (typeof fitMenu === "function") fitMenu();
  },

  tile(a, size) {
    const t = appTile(this.wid(a), size);
    if (a.kind === "package" && a.package) {        // the package's own icon, when it has one
      const img = h("img", { src: `/api/packages/installed/${encodeURIComponent(a.package)}/icon`, alt: "",
                             style: `width:${size}px;height:${size}px;border-radius:${Math.round(size * 0.27)}px;object-fit:cover` });
      img.onerror = () => img.replaceWith(appTile(this.wid(a), size));
      return img;
    }
    return t;
  },

  window(appId, body, win) {
    let timer = null;
    win.cleanup.push(() => clearTimeout(timer));
    const draw = async (msg) => {
      await this.refresh();
      const a = this.apps.find((x) => x.id === appId);
      if (!a) return body.replaceChildren(h("div", { class: "pane" }, h("p", { class: "muted" }, t("This app is no longer installed."))));
      let notes = null;
      if (this.admin && a.kind === "app") {
        try { notes = (await API.get("/api/apps")).find((x) => x.id === a.id)?.notes || null; } catch { }
      }
      const busy = (label) => { timer && clearTimeout(timer); draw(label); };
      const startStop = async (on) => {
        try {
          if (a.kind === "package") await API.post(`/api/packages/installed/${encodeURIComponent(a.package)}/${on ? "start" : "stop"}`);
          else await API.post(`/api/containers/projects/${encodeURIComponent(a.project)}/${on ? "up" : "down"}`);
        } catch (e) { return toast(t("Error") + ": " + e.message); }
        let tries = 0;
        const poll = async () => {             // until it is (or isn't) running - containers take a few seconds
          await this.refresh();
          const now = this.apps.find((x) => x.id === appId);
          if (now && now.running !== on && ++tries < 40) { timer = setTimeout(poll, 2000); return; }
          draw();
        };
        busy(on ? t("Starting…") : t("Stopping…"));
        timer = setTimeout(poll, 1500);
      };
      const direct = h("input", { type: "checkbox", checked: this.direct().includes(a.id), onchange: (e) => this.setDirect(a.id, e.target.checked) });
      body.replaceChildren(h("div", { class: "pane applaunch" },
        h("div", { class: "al-head" }, this.tile(a, 56),
          h("div", {}, h("h2", { style: "margin:0" }, a.name),
            h("div", { class: "muted" }, a.kind === "package" ? t("Package") : t("One-click app (container)"), " · ",
              msg ? h("span", { class: "pill" }, msg)
                : h("span", { class: "pill" + (a.running ? " ok" : "") }, a.running ? t("Running") : t("Stopped"))))),
        a.url ? h("div", { class: "muted al-url" }, h("span", { translate: "no" }, a.url)) : h("div", { class: "muted" }, t("This app has no web page.")),
        h("div", { class: "toolbar" },
          a.url ? h("a", { class: "btn primary" + (a.running ? "" : " disabled"), href: a.url, target: "_blank", rel: "noopener",
                          onclick: (e) => { if (!a.running) e.preventDefault(); } }, "↗ " + t("Open")) : null,
          this.admin && !msg ? h("button", { class: "btn", onclick: () => startStop(!a.running) }, a.running ? "■ " + t("Stop") : "▶ " + t("Start")) : null,
          notes ? h("button", { class: "btn", onclick: () => modal(a.name, notesView(notes)) }, "ⓘ " + t("Info")) : null,
          this.admin && a.id === "openwebui" && typeof AIModels !== "undefined"
            ? h("button", { class: "btn", title: t("AI models for this NAS"), onclick: () => AIModels.open() }, "🧠 " + t("Models")) : null),
        !a.running && !this.admin ? h("p", { class: "muted" }, t("It's stopped - an administrator can start it.")) : null,
        a.url ? h("label", { class: "al-direct" }, direct, " ", t("Open the app directly from the menu next time (in this browser)")) : null,
        h("div", { class: "al-direct" },
          h("label", {}, h("input", { type: "checkbox", checked: Pins.has("desktop", this.wid(a)), onchange: () => Pins.toggle("desktop", this.wid(a)) }), " ", t("Pin to desktop")),
          h("label", {}, h("input", { type: "checkbox", checked: Pins.has("taskbar", this.wid(a)), onchange: () => Pins.toggle("taskbar", this.wid(a)) }), " ", t("Pin to taskbar"))),
        this.admin ? h("div", { class: "al-more" }, h("span", { class: "muted" }, t("Manage:")), " ",
          h("button", { class: "linkbtn", onclick: () => WM.open("appcenter") }, t("Package Center")),
          a.project ? [" · ", h("button", { class: "linkbtn", onclick: () => WM.open("containers") }, t("Container Manager")),
                       h("span", { class: "muted", translate: "no" }, ` (${a.project})`)] : null) : null));
    };
    draw();
  },
};
