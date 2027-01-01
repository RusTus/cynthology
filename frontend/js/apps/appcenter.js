const appInitial = (name) => (name || "?").replace(/[^A-Za-z0-9]/g, "").slice(0, 2) || "•";

// Package Center: SPK packages from configurable sources (SynoCommunity etc.), manual .spk
// install, install wizards, plus one-click Docker containers.
WM.register("appcenter", {
  name: "Package Center", icon: "📦", color: "#d9902a", w: 960, h: 620,
  open(body, win, arg) {
    const st = { view: "all", q: "", catalog: null };
    const side = h("nav", { class: "side" });
    const pane = h("div", { class: "pane" });
    const search = h("input", { placeholder: "Search", style: "flex:1", oninput: (e) => { st.q = e.target.value.toLowerCase(); render(); } });
    const top = h("div", { class: "pc-top" },
      h("button", { class: "btn", title: "Refresh", onclick: () => { st.catalog = null; render(); } }, "⟳"), search,
      h("button", { class: "btn", onclick: manualInstall }, "Manual Install"),
      h("button", { class: "btn", onclick: settings }, "Settings"));
    const views = { installed: "Installed", all: "All Packages", alternatives: "Synology alternatives", community: "Community", containers: "Containers" };
    const nav = () => side.replaceChildren(...Object.entries(views).map(([k, v]) =>
      h("button", { class: st.view === k ? "on" : "", onclick: () => { st.view = k; nav(); render(); } }, v,
        k === "installed" && st.updates?.length ? h("span", { class: "pc-badge" }, String(st.updates.length)) : null)));
    const refreshUpdates = () => API.get("/api/packages/updates").then((u) => { st.updates = u; nav(); }).catch(() => {});
    refreshUpdates();
    body.append(side, h("div", { style: "flex:1;display:flex;flex-direction:column;min-width:0" }, top, pane));
    // (another app sends people here for one app: {view, q} - e.g. Tape Capture for Speech to text)
    const go = (a) => { if (a?.view && views[a.view]) st.view = a.view; if (a?.q != null) { st.q = String(a.q).toLowerCase(); search.value = a.q; } nav(); render(); };
    if (win) win.navigate = go;
    if (arg) go(arg);
    nav();

    async function render() {
      pane.replaceChildren(h("p", { class: "muted" }, "Loading…"));
      if (st.view === "containers") return renderContainers();
      if (st.view === "alternatives") return renderAlternatives();
      if (st.view === "installed") return renderInstalled();
      if (!st.catalog) st.catalog = await API.get("/api/packages/catalog");
      if (!st.oneclick) st.oneclick = await API.get("/api/apps").catch(() => []);
      const { packages, errors } = st.catalog;
      const match = (p) => !st.q || (p.dname + " " + p.desc + " " + p.package).toLowerCase().includes(st.q);
      const groups = {};
      for (const p of packages.filter(match)) {
        if (st.view === "community" && !p.compatible) continue;
        (groups[p.source] ||= []).push(p);
      }
      pane.replaceChildren(
        ...errors.map((e) => h("div", { class: "note warn" }, `Source "${e.source}" unavailable: ${e.error}`)),
        ...Object.entries(groups).map(([src, list]) => h("div", {},
          h("h3", { class: "pc-group" }, src, h("span", { class: "muted" }, ` · ${list.length}`)),
          h("div", { class: "pc-grid" }, list.map(pkgTile)))));
      // (a search also finds the one-click apps, which live under Containers)
      const apps = st.q && st.view === "all" ? st.oneclick.filter(appMatch) : [];
      if (apps.length) pane.append(h("div", {}, h("h3", { class: "pc-group" }, t("Containers"), h("span", { class: "muted" }, ` · ${apps.length}`)),
        h("div", { class: "pc-grid" }, apps.map((a) => appTile(a, () => { st.oneclick = null; render(); })))));
      if (!Object.keys(groups).length && !apps.length) pane.append(h("p", { class: "muted" }, "No packages match."));
    }

    function pkgTile(p) {
      let action;
      if (p.update_available) action = h("button", { class: "pc-install", onclick: () => installFlow(() => API.post("/api/packages/prepare", { source: p.source, package: p.package })) }, `Update (${p.installed_version} → ${p.version})`);
      else if (p.installed_version) action = h("span", { class: "pill ok" }, "Installed");
      else if (!p.compatible) action = h("span", { class: "pill", title: p.why_not }, "Not compatible");
      else action = h("button", { class: "pc-install", onclick: () => installFlow(() => API.post("/api/packages/prepare", { source: p.source, package: p.package })) }, "Install");
      return h("div", { class: "pc-tile", title: p.desc },
        p.thumbnail ? h("img", { src: p.thumbnail, loading: "lazy", alt: "" }) : h("div", { class: "pc-noimg" }, "📦"),
        h("div", { style: "min-width:0" }, h("b", {}, p.dname), h("div", { class: "muted pc-desc" }, p.why_not || p.desc),
          !p.why_not && p.provided?.length ? h("div", { class: "muted", style: "font-size:11px", title: t("Synology's own packages are provided by Cairnstone NAS (Debian's PHP, Apache, Perl... and Web Station) and installed automatically") },
            "✓ " + t("Uses") + " " + p.provided.join(", ")) : null,
          h("div", { class: "muted", style: "font-size:11px" }, `v${p.version}`), action));
    }

    async function renderInstalled() {
      const [list, ups, ctApps] = await Promise.all([API.get("/api/packages/installed"), API.get("/api/packages/updates"),
        API.get("/api/apps").catch(() => [])]);
      const installedCt = ctApps.filter((a) => a.installed);
      st.updates = ups; nav();
      const upd = Object.fromEntries(ups.map((u) => [u.package, u]));
      pane.replaceChildren(h("div", { style: "display:flex;align-items:center;gap:12px" }, h("h3", { class: "pc-group" }, "Installed"),
          ups.length ? h("button", { class: "btn primary", onclick: async () => {
            pane.replaceChildren(h("p", { class: "muted" }, `Updating ${ups.length} package(s)…`));
            const res = await API.post("/api/packages/update-all").catch((e) => [{ ok: false, error: e.message }]);
            const bad = res.filter((r) => !r.ok);
            toast(bad.length ? `${bad.length} update(s) failed: ` + bad.map((b) => `${b.package}: ${b.error}`).join("; ") : `Updated ${res.length} package(s)`);
            st.catalog = null; renderInstalled();
          } }, `${t("Update all")} (${ups.length})`) : null),
        list.length ? h("div", { class: "pc-grid" }, list.map((p) => h("div", { class: "pc-tile" },
          pkgIcon(p),
          h("div", {}, h("b", {}, p.dname), h("div", { class: "muted" }, `v${p.version} · `,
            h("span", { class: "pill " + (p.running ? "ok" : "") }, p.standin ? t("Built-in") : p.startable ? (p.running ? "Running" : "Stopped") : "Tool")),
            p.standin ? h("div", { class: "muted", style: "font-size:12px" },
              p.used_by && p.used_by.length ? `${t("Used by")} ${p.used_by.join(", ")}` : t("Not used by any package - you can remove it")) : null,
            upd[p.package] ? h("div", { class: "muted", style: "font-size:12px" }, `Update available: ${upd[p.package].available}`) : null,
            h("div", { class: "toolbar", style: "margin:6px 0 0" },
              upd[p.package] ? h("button", { class: "btn primary", onclick: () => installFlow(() => API.post("/api/packages/prepare", { source: upd[p.package].source, package: p.package })) }, "Update") : null,
              p.package === "PHP8.3" && p.standin ? h("button", { class: "btn", onclick: async () => {
                const s = await API.get("/api/packages/php83");
                if (s.installed) {
                  if (!confirm(t("Remove the real PHP 8.3? Packages that asked for it go back to PHP 8.4."))) return;
                  await act(() => API.del("/api/packages/php83"), "PHP 8.3 removed"); return renderInstalled();
                }
                if (!confirm(t("Debian 13 only has PHP 8.4, which some packages (like ownCloud 11) don't work with. Install the real PHP 8.3 from packages.sury.org - the repository of Debian's own PHP maintainer? Only PHP 8.3 is taken from it; the signing key is checked.")
                  + (s.users.length ? `\n\n${t("It will be used by")}: ${s.users.join(", ")}` : ""))) return;
                toast(t("Installing PHP 8.3 - this takes a few minutes…"));
                await act(() => API.post("/api/packages/php83"), "PHP 8.3 installed"); renderInstalled();
              } }, p.php83 ? t("Remove real PHP 8.3") : t("Install real PHP 8.3")) : null,
              p.package === "MariaDB10" && p.standin ? h("button", { class: "btn", onclick: async () => {
                const m = await API.get("/api/packages/standin/MariaDB10");
                modal("MariaDB 10", h("div", { class: "form" },
                  h("table", { class: "kv", translate: "no" }, [["Server", `127.0.0.1:${m.port}`], ["Socket", m.socket], ["User", m.user], ["Password", m.password]]
                    .map(([k, v]) => h("tr", {}, h("th", {}, t(k)), h("td", {}, copyField(v))))),
                  h("p", { class: "muted" }, t(m.note))));
              } }, "Info") : null,
              p.url && p.running ? h("a", { class: "btn primary", target: "_blank", href: `${p.url.protocol}://${location.hostname}:${p.url.port}${p.url.path}` }, "Open") : null,
              /^home ?assistant/i.test(p.package) || /^home assistant/i.test(p.dname || "") ? h("button", { class: "btn", title: t("Talk to your home with the NAS's own AI"),
                onclick: () => homeAssistantAI({ running: p.running, port: p.url?.port || 8123, scheme: p.url?.protocol, path: p.url?.path }) }, "🧠 " + t("Local AI")) : null,
              p.media ? h("button", { class: "btn", onclick: () => pkgMediaFolders(p) }, t("Media folders")) : null,
              p.startable ? h("button", { class: "btn", onclick: async () => { await act(() => API.post(`/api/packages/installed/${p.package}/${p.running ? "stop" : "start"}`)); renderInstalled(); } }, p.running ? "Stop" : "Run") : null,
              p.standin && p.used_by && p.used_by.length ? null : h("button", { class: "btn danger", onclick: async () => {
                const how = await uninstallAsk(p.dname, t("Its settings and data are kept, so a later reinstall picks up where you left off."),
                  t("All of its settings and data"));
                if (!how) return;
                await uninstallRun(p.dname, () => API.del(`/api/packages/installed/${p.package}?keep_data=${how === "keep"}`));
                st.catalog = null; renderInstalled();
              } }, "Uninstall"))))))
          : installedCt.length ? null : h("p", { class: "muted" }, "Nothing installed yet."),
        // one-click container apps (installed from Containers or Synology alternatives)
        installedCt.length ? h("h3", { class: "pc-group", style: "margin-top:18px" }, "Container apps") : null,
        installedCt.length ? h("div", { class: "pc-grid" }, installedCt.map((a) => h("div", { class: "pc-tile" }, h("div", { class: "pc-noimg app-initial" }, appInitial(a.name)),
          h("div", {}, h("b", {}, a.name), " ", h("span", { class: "pill" }, t("Container")), h("div", { class: "muted pc-desc" }, a.description),
            h("div", { class: "toolbar", style: "margin:6px 0 0" }, ...containerActions(a, renderInstalled)))))) : null);
    }

    async function installFlow(prepareFn) {
      pane.replaceChildren(h("p", { class: "muted" }, "Downloading and checking package…"));
      let s;
      try { s = await prepareFn(); } catch (e) { toast("Error: " + e.message); return render(); }
      const answers = {};
      const form = h("div", { class: "form" },
        h("h2", {}, s.mode === "upgrade" ? `Update ${s.info.displayname || s.info.package}: ${s.installed_version} → ${s.info.version}`
          : `Install ${s.info.displayname || s.info.package} ${s.info.version}`),
        h("div", { class: "muted" }, s.mode === "upgrade" ? (s.info.changelog || "Settings and data are kept.") : s.info.description || ""),
        s.dependencies?.length ? h("div", { class: "note" }, "Also installs required package(s): ",
          s.dependencies.map((d) => `${d.package} ${d.version}`).join(", ")) : null,
        s.runs_as_root ? h("div", { class: "note warn" }, t("This package runs with full system (root) rights - it can do anything on this NAS. Only install it if you trust where it comes from.")) : null,
        ...s.problems.map((p) => h("div", { class: "note warn" }, p)));
      // DSM-style wizard steps from WIZARD_UIFILES/install_uifile
      for (const step of s.wizard || []) {
        form.append(h("h3", { class: "pc-group" }, step.step_title || ""));
        for (const item of step.items || []) {
          if (item.desc) form.append(h("div", { class: "muted" }, wizText(item.desc)));
          for (const sub of item.subitems || []) {
            if (item.type === "textfield" || item.type === "password" || item.type === "combobox") {
              answers[sub.key] = sub.defaultValue ?? "";
              form.append(h("label", {}, h("span", {}, wizText(sub.desc || sub.key)),
                h("input", { type: item.type === "password" ? "password" : "text", value: sub.defaultValue ?? "", oninput: (e) => (answers[sub.key] = e.target.value) })));
            } else if (item.type === "singleselect" || item.type === "multiselect") {
              answers[sub.key] = !!sub.defaultValue;
              form.append(h("label", { class: "check" }, h("input", {
                type: item.type === "singleselect" ? "radio" : "checkbox", name: step.step_title + item.desc, checked: !!sub.defaultValue,
                onchange: (e) => { if (item.type === "singleselect") item.subitems.forEach((x) => (answers[x.key] = false)); answers[sub.key] = e.target.checked; } }),
                h("span", {}, wizText(sub.desc || sub.key))));
            }
          }
        }
      }
      form.append(h("div", { class: "toolbar" },
        h("button", { class: "btn", onclick: render }, "Cancel"),
        h("button", { class: "btn primary", disabled: s.problems.length > 0, onclick: async () => {
          pane.replaceChildren(h("p", { class: "muted" }, s.mode === "upgrade" ? "Updating…" : "Installing…"));
          try { await act(() => API.post("/api/packages/install", { staging: s.staging, wizard: answers }), s.mode === "upgrade" ? "Updated" : "Installed"); refreshUpdates(); st.catalog = null; st.view = "installed"; nav(); }
          finally { render(); }
        } }, s.mode === "upgrade" ? "Update" : "Install")));
      pane.replaceChildren(form);
    }

    function manualInstall() {
      const file = h("input", { type: "file", accept: ".spk" });
      pane.replaceChildren(h("div", { class: "form" }, h("h2", {}, "Manual Install"),
        h("div", { class: "muted" }, "Upload a Synology-format .spk package built for x86-64 (or noarch)."), file,
        h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: render }, "Cancel"),
          h("button", { class: "btn primary", onclick: () => {
            if (!file.files[0]) return toast("Choose a .spk file first");
            installFlow(async () => {
              const r = await fetch("/api/packages/upload", { method: "POST", headers: { Authorization: `Bearer ${API.token}` }, body: file.files[0] });
              const d = await r.json(); if (!r.ok) throw new Error(d.detail); return d;
            });
          } }, "Next"))));
    }

    async function settings() {
      let sources = await API.get("/api/packages/sources");
      const auto = await API.get("/api/packages/auto-update").catch(() => ({ enabled: false }));
      let sel = -1;
      const tbl = h("table", { class: "pc-src" });
      const draw = () => tbl.replaceChildren(h("tr", {}, h("th", {}, "Name"), h("th", {}, "Location")),
        ...sources.map((s, i) => h("tr", { class: i === sel ? "sel" : "", onclick: () => { sel = i; draw(); } }, h("td", {}, s.name), h("td", {}, s.url))));
      const edit = (i) => {
        const cur = sources[i] || { name: "", url: "https://" };
        const name = prompt("Name", cur.name); if (!name) return;
        const url = prompt("Location", cur.url); if (!url) return;
        if (i >= 0) sources[i] = { name, url }; else sources.push({ name, url });
        draw();
      };
      draw();
      pane.replaceChildren(h("div", { class: "form", style: "max-width:720px" }, h("h2", {}, "Settings"),
        h("h3", { class: "pc-group" }, "Auto-update"),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: auto.enabled, onchange: (e) =>
          act(() => API.put("/api/packages/auto-update", { enabled: e.target.checked }), e.target.checked ? "Packages will update automatically every night" : "Automatic updates off") }),
          "Install package updates automatically (checked nightly; failures are emailed)"),
        h("h3", { class: "pc-group" }, "Package Sources"),
        h("div", { class: "toolbar" },
          h("button", { class: "btn", onclick: () => edit(-1) }, "Add"),
          h("button", { class: "btn", onclick: () => sel >= 0 && edit(sel) }, "Edit"),
          h("button", { class: "btn", onclick: () => { if (sel >= 0) { sources.splice(sel, 1); sel = -1; draw(); } } }, "Delete")),
        tbl,
        h("div", { class: "toolbar", style: "justify-content:flex-end" },
          h("button", { class: "btn", onclick: render }, "Cancel"),
          h("button", { class: "btn primary", onclick: async () => { await act(() => API.put("/api/packages/sources", sources), "Sources saved"); st.catalog = null; render(); } }, "OK"))));
    }

    // ---------- one-click container apps ----------
    const appUrl = (a) => a.port ? `${a.scheme || "http"}://${location.hostname}:${a.port}${a.path || "/"}` : null;

    // Home Assistant + the NAS's own AI (Ollama): it runs on the NAS's network, so it reaches Ollama at 127.0.0.1:11434.
    // The connecting is done in Home Assistant itself; this shows the steps, with a model that can use tools ready.
    async function homeAssistantAI(a) {
      const box = h("div", { style: "display:grid;gap:10px;max-width:640px" }, h("p", { class: "muted" }, t("Checking the AI engine…")));
      const close = modal("🧠 " + t("Home Assistant with the NAS's own AI"), box);
      let lib;
      try { lib = await API.get("/api/assistant/library"); } catch (e) { box.replaceChildren(h("div", { class: "err" }, e.message)); return; }
      const tools = lib.models.filter((m) => m.assistant);
      const have = tools.filter((m) => m.installed);
      const best = tools.find((m) => m.name === "qwen3:8b" && m.fit === "card") || tools.find((m) => m.fit === "card") || tools[0];
      const model = (have.find((m) => m.name === "qwen3:8b") || have[0] || best || {}).name || "qwen3:8b";
      const copy = (text) => h("button", { class: "btn small", onclick: async () => { try { await navigator.clipboard.writeText(text); toast(t("Copied")); } catch { prompt("", text); } } }, t("Copy"));
      const code = (text) => h("span", { style: "display:inline-flex;gap:6px;align-items:center" }, h("code", { translate: "no" }, text), copy(text));
      const engine = !lib.ollama
        ? h("div", { class: "note warn" }, t("The AI engine isn't running - in Package Center, install the 'Open WebUI + Ollama' app, or press Start if it's installed."))
        : have.length ? h("div", { class: "note" }, `${t("Ready: the AI engine is running, with a model that can control things")} (${have.map((m) => m.name).join(", ")}).`)
          : h("div", { class: "note" }, `${t("The AI engine is running, but no model that can control things is downloaded yet. Good for this NAS:")} `, h("b", { translate: "no" }, best?.name || "qwen3:8b"), " ",
            h("button", { class: "btn small primary", onclick: async (e) => {
              e.target.disabled = true;
              try { await API.post("/api/assistant/library/pull", { name: best?.name || "qwen3:8b" }); toast(t("Downloading - it takes a few minutes; Home Assistant can also download it itself in step 3.")); } catch (err) { toast(err.message); e.target.disabled = false; }
            } }, t("Download it")));
      const url = a.running ? appUrl(a) : null;
      box.replaceChildren(
        h("p", {}, t("Talk to your home in plain words - \"turn off the kitchen light\", \"is the garage door open?\", \"set the heating to 20\" - answered by the AI on this NAS, not a cloud service.")),
        engine,
        h("ol", { style: "display:grid;gap:8px;padding-left:20px;margin:0" },
          h("li", {}, url ? h("a", { href: url, target: "_blank" }, t("Open Home Assistant")) : t("Open Home Assistant"), " → ", t("Settings > Devices & services > + Add integration > Ollama.")),
          h("li", {}, t("URL:"), " ", code("http://127.0.0.1:11434"), " ", h("span", { class: "muted" }, t("(Home Assistant runs on the NAS itself, so it reaches the AI engine directly.)"))),
          h("li", {}, t("Model:"), " ", code(model), " ", t("- and under Control Home Assistant, choose Assist. Leave the rest as it is.")),
          h("li", {}, t("Settings > Voice assistants > Assist (or + Add assistant) > Conversation agent: the Ollama one you just added. Turn on \"Prefer handling commands locally\" - the everyday ones then answer instantly, and the AI handles the rest.")),
          h("li", {}, t("Settings > Voice assistants > Expose: choose which lights and devices it may see and control. Fewer is better - about 30 or less.")),
          h("li", {}, t("Try it: the Assist button (top right in Home Assistant, or the phone app) - type or say what you want."))),
        h("div", { class: "muted", style: "font-size:12px" }, t("Bigger models understand you better but answer slower. The NAS Assistant's 🧠 Models list marks the ones that can control things.")));
    }

    // an install or start still at work (it downloads several GB first): say so, show its progress, and look again
    // every few seconds until it runs - instead of a "not started" that invites a second Start on top of it
    let busyTimer = null;
    function containerActions(a, back) {
      if (a.busy) {
        clearTimeout(busyTimer);
        busyTimer = setTimeout(() => { if (pane.isConnected) back(); }, 6000);
        return [h("span", { class: "pill warn" }, "⏳ " + t(a.busy.what === "installing" ? "Installing…" : "Starting…")),
          h("button", { class: "btn", onclick: () => {
            clearTimeout(busyTimer);
            const box = h("div");
            pane.replaceChildren(h("div", { class: "form", style: "max-width:760px" }, h("h2", {}, a.name), box,
              h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: back }, t("Done")))));
            ctJob(box, a.busy.job).then((ok) => { if (ok) toast(a.name + " " + t("is running")); });
          } }, t("Show progress"))];
      }
      if (!a.installed && a.blocked) return [h("span", { class: "pill warn", title: a.blocked }, /^Needs Docker/.test(a.blocked) ? "Needs newer Docker" : t(a.blocked))];
      if (!a.installed) return [h("button", { class: "pc-install", onclick: () => containerInstall(a, back) }, "Install"),
        a.id === "openwebui" ? h("button", { class: "btn", title: t("Which models suit this NAS - before you install"), onclick: () => AIModels.open() }, "🧠 " + t("Models")) : null];
      return [
        a.running && appUrl(a) ? h("a", { class: "btn primary", href: appUrl(a), target: "_blank" }, "Open") : h("span", { class: "pill" + (a.running ? " ok" : "") }, a.running ? "Running" : (a.status || "Stopped")),
        !a.running ? h("button", { class: "btn primary", onclick: () => containerStart(a, back) }, t("Start")) : null,
        a.notes ? h("button", { class: "btn", onclick: () => modal(a.name, notesView(a.notes)) }, "Info") : null,
        a.id === "openwebui" ? h("button", { class: "btn", title: t("AI models for this NAS"), onclick: () => AIModels.open() }, "🧠 " + t("Models")) : null,
        a.id === "homeassistant" ? h("button", { class: "btn", title: t("Talk to your home with the NAS's own AI"), onclick: () => homeAssistantAI(a) }, "🧠 " + t("Local AI")) : null,
        a.media_folders ? h("button", { class: "btn", onclick: () => mediaFolders(a) }, t("Media folders")) : null,
        h("button", { class: "btn danger", onclick: async () => {
          if (a.holds_data) {
            if (!confirm(`Stop ${a.name}?\n\nIts data lives inside its container and is kept; start it again in Container Manager → Projects → ${a.project}.`)) return;
            await uninstallRun(a.name, () => API.post(`/api/apps/${a.id}/uninstall`), t("Stopping"), "stopped"); return back();
          }
          const how = await uninstallAsk(a.name, t("Its data folder is kept for a later reinstall:") + ` docker/${a.project}`,
            t("Its data folder") + ` docker/${a.project}`);
          if (!how) return;
          await uninstallRun(a.name, () => API.post(`/api/apps/${a.id}/uninstall?delete_data=${how === "erase"}`)); back();
        } }, a.holds_data ? "Stop" : "Uninstall")];
    }

    // Which shared folders a media app (Jellyfin, Plex) may see - each at its own path, read-only.
    async function mediaFolders(a) {
      const r = await API.get(`/api/apps/${a.id}/folders`);
      const on = new Set(r.chosen);
      const fixedNames = new Set(r.fixed.map((f) => f.name));
      let every = r.all;
      const allBox = h("label", { class: "check", style: "margin-top:10px" },
        h("input", { type: "checkbox", checked: every, onchange: (e) => { every = e.target.checked; list.hidden = every; } }),
        h("b", {}, t("All shared folders")), h("span", { class: "muted", style: "margin-left:6px" }, t("(new ones are added automatically)")));
      const list = h("div", { style: "display:grid;gap:6px;max-height:320px;overflow:auto;margin:10px 0", hidden: every },
        r.shares.filter((s) => !fixedNames.has(s.name)).map((s) => h("label", { class: "check" },
          h("input", { type: "checkbox", checked: on.has(s.path), onchange: (e) => e.target.checked ? on.add(s.path) : on.delete(s.path) }),
          h("span", { translate: "no" }, s.name), h("span", { class: "muted mono", style: "font-size:12px;margin-left:8px" }, s.path))));
      const close = modal(`${a.name}: ${t("Media folders")}`, h("div", {},
        h("p", { class: "muted", style: "margin:0" }, t("Tick the shared folders the app may see. Each one appears in the app at the same path as on the NAS (e.g. /volume1/Movies), read-only: the app can play the files but never change or delete them.")),
        allBox, list,
        h("p", { class: "muted", style: "font-size:12px;margin:0 0 6px" }, t("Then in the app, add a library and pick the folder or any subfolder under /volume1.")),
        r.fixed.length ? h("p", { class: "muted", style: "font-size:12px;margin:0" }, t("Always there:") + " ",
          r.fixed.map((f) => `${f.name} → ${f.inside}`).join(", ")) : null,
        h("p", { class: "muted", style: "font-size:12px" }, t("Saving restarts the app (a few seconds)."))),
        [[t("Cancel"), null, ""], [t("Save"), async () => {
          const names = r.shares.filter((s) => on.has(s.path)).map((s) => s.name);
          await act(() => API.put(`/api/apps/${a.id}/folders`, { all: every, shares: names }), t("Saved - the app is restarting"));
          close();
        }, "primary"]]);
    }

    // Which shared folders a media server package (Jellyfin...) may open, and whether it may write there - e.g. one
    // media folder read & write (subtitles, artwork, Live TV recordings), nothing else. Covers every subfolder.
    async function pkgMediaFolders(p) {
      const r = await API.get(`/api/packages/installed/${encodeURIComponent(p.package)}/folders`);
      const lv = Object.fromEntries(r.shares.map((n) => [n, r.all ? "r" : (r.levels[n] || "")]));
      let every = r.all;
      const allBox = h("label", { class: "check", style: "margin-top:10px" },
        h("input", { type: "checkbox", checked: every, onchange: (e) => { every = e.target.checked; list.hidden = every; } }),
        h("span", {}, h("b", {}, t("All shared folders, read only")), " ", h("span", { class: "muted" }, t("(new ones are added automatically)"))));
      const list = h("div", { style: "display:grid;grid-template-columns:1fr auto;gap:6px 14px;align-items:center;max-height:320px;overflow:auto;margin:10px 0", hidden: every },
        r.shares.flatMap((n) => [h("span", { translate: "no" }, n),
          h("select", { onchange: (e) => { lv[n] = e.target.value; } },
            [["", t("No access")], ["r", t("Read")], ["rw", t("Read & write")]].map(([v, l]) => h("option", { value: v, selected: lv[n] === v }, l)))]));
      const close = modal(`${p.dname}: ${t("Media folders")}`, h("div", {},
        h("p", { class: "muted", style: "margin:0" }, t("Choose the shared folders the media server may open. The level covers every subfolder inside. Read lets it play the files; Read & write also lets it save subtitles, artwork and recordings there. Other folders stay closed to it.")),
        allBox, list,
        h("p", { class: "muted", style: "font-size:12px;margin:0" }, t("Then in the app, add a library and pick the folder or any subfolder under /volume1."))),
        [[t("Cancel"), null, ""], [t("Save"), async () => {
          await act(() => API.put(`/api/packages/installed/${encodeURIComponent(p.package)}/folders`, { all: every, shares: lv }), t("Saved"));
          close();
        }, "primary"]]);
    }

    // An installed app that isn't running: start it, showing Docker's own words if it can't.
    async function containerStart(a, back) {
      const box = h("div");
      pane.replaceChildren(h("div", { class: "form", style: "max-width:760px" }, h("h2", {}, t("Starting") + " " + a.name), box,
        h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: back }, t("Done")))));
      let r;
      try { r = await API.post(`/api/apps/${a.id}/start`); } catch (e) { toast("Error: " + e.message); return back(); }
      if (r.job) { if (await ctJob(box, r.job)) toast(a.name + " " + t("is running")); }
      else box.append(h("span", { class: "pill ok" }, t("Done")));
    }

    async function containerInstall(a, back) {
      const ans = Object.fromEntries((a.fields || []).map((f) => [f.key, f.default || ""]));
      const go = async () => {
        const box = h("div");
        pane.replaceChildren(h("h2", {}, `Installing ${a.name}`), h("p", { class: "muted" }, "Preparing…"));
        let r;
        try { r = await API.post(`/api/apps/${a.id}/install`, { fields: ans }); } catch (e) { toast("Error: " + e.message); return back(); }
        pane.replaceChildren(h("div", { class: "form", style: "max-width:760px" }, h("h2", {}, `Installing ${a.name}`),
          r.notes ? h("div", { class: "note" }, h("b", {}, "Keep this: "), notesView(r.notes)) : null, box,
          h("p", { class: "muted" }, `It runs as project “${"app-" + a.id}” in Container Manager, with its data in the “docker” shared folder.`),
          h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: back }, "Done"))));
        if (r.job) { if (await ctJob(box, r.job)) toast(`${a.name} is installed`); }
        else box.append(h("span", { class: "pill ok" }, "Done"));
      };
      if (!a.fields?.length && !a.holds_data) return go();
      // hardware questions: pick the choice for the graphics card in this NAS
      const gfx = (a.fields || []).some((f) => f.gpu) ? await API.get("/api/apps/graphics").catch(() => null) : null;
      if (gfx) for (const f of a.fields) if (f.gpu) ans[f.key] = f.gpu[gfx.ready ? gfx.kind : "none"] || ans[f.key];
      pane.replaceChildren(h("div", { class: "form", style: "max-width:640px" }, h("h2", {}, `Install ${a.name}`),
        h("div", { class: "muted" }, a.description),
        a.holds_data ? h("div", { class: "note warn" }, "This app keeps its data (websites, mail, databases) inside its container, not in the docker shared folder. ",
          "Snapshots and backups of shared folders don't include it; use the app's own backup. Update it from inside the app.") : null,
        ...(a.fields || []).map((f) => {
          // a fixed list of answers (pattern "^(a|b|c)$") is a dropdown, not a box to type into
          const m = /^\^\(([\w.:\\-]+(?:\|[\w.:\\-]+)*)\)\$$/.exec(f.pattern || "");
          const opts = m ? m[1].split("|").map((v) => v.replace(/\\/g, "")) : null;
          const found = f.gpu && gfx && f === a.fields.find((x) => x.gpu) ? h("div", { class: "muted", style: "font-size:12px;margin-top:4px" },
            gfx.kind === "none" ? t("No NVIDIA graphics card found - the version without one is chosen.")
              : gfx.ready ? t("Found:") + " " + gfx.card + " - " + t("the matching version is chosen.")
                : t("Found:") + " " + gfx.card + " - " + t("install its driver in Control Panel > Hardware & Power first, then install this app to use the card.")) : null;
          return h("label", {}, h("span", {}, f.label), found, opts
            ? h("select", { onchange: (e) => (ans[f.key] = e.target.value) },
              opts.map((v) => h("option", { value: v, selected: ans[f.key] === v }, (f.options || {})[v] || v)))
            : h("input", { value: ans[f.key], oninput: (e) => (ans[f.key] = e.target.value.trim()) }));
        }),
        h("div", { class: "toolbar", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: back }, "Cancel"),
          h("button", { class: "btn primary", onclick: go }, "Install"))));
    }

    async function renderContainers() {
      const apps = (await API.get("/api/apps")).filter(appMatch);
      st.oneclick = null;
      pane.replaceChildren(h("h3", { class: "pc-group" }, "Containers (Docker)"),
        h("div", { class: "muted", style: "margin:-4px 0 12px" }, "One-click apps. Each becomes a Container Manager project with its data in the “docker” shared folder."),
        h("div", { class: "pc-grid" }, apps.map((a) => appTile(a, renderContainers))),
        apps.length ? null : h("p", { class: "muted" }, "No packages match."));
    }

    function appMatch(a) { return !st.q || (a.name + " " + a.id + " " + (a.description || "")).toLowerCase().includes(st.q); }

    function appTile(a, again) {
      return h("div", { class: "pc-tile" }, h("div", { class: "pc-noimg app-initial" }, appInitial(a.name)),
        h("div", {}, h("b", {}, a.name), h("div", { class: "muted pc-desc" }, a.blocked || a.description),
          h("div", { class: "toolbar", style: "margin:6px 0 0" }, ...containerActions(a, again))));
    }

    // ---------- Synology app alternatives ----------
    async function renderAlternatives() {
      const alts = await API.get("/api/apps/alternatives");
      const match = (a) => !st.q || JSON.stringify([a.synology, a.options.map((o) => [o.name, o.description])]).toLowerCase().includes(st.q);
      const kindLabel = { spk: "Package", container: "Container", builtin: "Built in" };
      const option = (o) => {
        let acts;
        if (o.kind === "builtin") acts = [h("button", { class: "btn primary", onclick: () => WM.open(o.open) }, "Open")];
        else if (o.kind === "container") acts = containerActions(o, renderAlternatives);
        else if (o.installed) acts = [o.url && o.running ? h("a", { class: "btn primary", target: "_blank", href: `${o.url.protocol}://${location.hostname}:${o.url.port}${o.url.path}` }, "Open")
          : h("span", { class: "pill ok" }, "Installed")];
        else if (o.available) acts = [h("button", { class: "pc-install", onclick: () => installFlow(() => API.post("/api/packages/prepare", { source: o.source, package: o.package })) }, "Install")];
        else if (o.why_not) acts = [h("span", { class: "pill", title: o.why_not }, "Not compatible")];
        else acts = [h("span", { class: "pill", title: "Add a package source that has it (Settings → Package Sources)" }, "Not in your package sources")];
        const img = o.kind === "spk" && o.thumbnail ? h("img", { src: o.thumbnail, loading: "lazy", alt: "" })
          : o.kind === "builtin" ? appTile(o.open, 48) : h("div", { class: "pc-noimg app-initial alt-img" }, appInitial(o.name));
        return h("div", { class: "alt-opt" }, img,
          h("div", { style: "min-width:0" }, h("div", {}, h("b", {}, o.name), " ", h("span", { class: "pill alt-kind" }, kindLabel[o.kind])),
            h("div", { class: "muted pc-desc" }, (o.kind === "spk" && !o.installed && o.why_not) ? o.why_not.replace("DSM-only", "Synology-only") : o.blocked || o.description || ""),
            h("div", { class: "toolbar", style: "margin:6px 0 0" }, ...acts)));
      };
      const groups = {};
      for (const a of alts.filter(match)) (groups[a.category] ||= []).push(a);
      pane.replaceChildren(
        h("div", { class: "note" }, "Open-source replacements for the apps that come with Synology DSM, ready to install here. ",
          "Packages come from your package sources, containers run in Container Manager, and some are built into Cairnstone NAS. ",
          h("span", { class: "muted" }, "Cairnstone NAS is not affiliated with Synology.")),
        ...Object.entries(groups).map(([cat, list]) => h("div", {}, h("h3", { class: "pc-group" }, cat),
          h("div", { class: "alt-list" }, list.map((a) => h("div", { class: "alt-row" },
            h("div", { class: "alt-syn" }, h("div", { class: "muted", style: "font-size:11px;text-transform:uppercase;letter-spacing:.05em" }, "Instead of"), h("b", {}, a.synology)),
            h("div", { class: "alt-opts" }, a.options.map(option))))))));
      if (!Object.keys(groups).length) pane.append(h("p", { class: "muted" }, "Nothing matches."));
    }

    render();
  },
});

// Package wizard texts come from third-party feeds: show them as plain text (line breaks kept), never as HTML.
// Uninstall: two named choices (keep the data / erase it), erasing asks once more. Resolves "keep", "erase" or null.
function uninstallAsk(name, keepText, eraseWhat) {
  return new Promise((done) => {
    let close;
    const finish = (v) => { close(); done(v); };
    const card = h("div");
    const first = () => card.replaceChildren(
      h("p", {}, h("b", {}, t("Uninstall, keep data:")), " ", keepText),
      h("p", {}, h("b", {}, t("Uninstall and erase data:")), " ", eraseWhat, " ", t("is deleted for good.")),
      h("div", { class: "toolbar", style: "justify-content:flex-end;flex-wrap:wrap;margin-top:14px" },
        h("button", { class: "btn", onclick: () => finish(null) }, t("Cancel")),
        h("button", { class: "btn danger", onclick: second }, t("Uninstall and erase data")),
        h("button", { class: "btn primary", onclick: () => finish("keep") }, t("Uninstall, keep data"))));
    const second = () => card.replaceChildren(
      h("div", { class: "note warn" }, eraseWhat, " ", t("is deleted for good. This cannot be undone.")),
      h("div", { class: "toolbar", style: "justify-content:flex-end;margin-top:14px" },
        h("button", { class: "btn", onclick: first }, t("Back")),
        h("button", { class: "btn danger", onclick: () => finish("erase") }, t("Erase everything"))));
    first();
    close = modal(t("Uninstall") + ` ${name}?`, card, []);
  });
}

// Shows "Uninstalling…" until the NAS is done, then says so.
async function uninstallRun(name, fn, doing = t("Uninstalling"), doneWord = "uninstalled") {
  const close = modal(`${doing} ${name}…`, h("p", { class: "muted" }, t("This can take a minute. Please wait.")), []);
  try { await act(fn, `${name} ${t(doneWord)}`); } finally { close(); }
}

function wizText(html) {
  const doc = new DOMParser().parseFromString(String(html).replace(/<br\s*\/?>/gi, "\n"), "text/html");
  return h("span", { style: "white-space:pre-line" }, doc.body.textContent || "");
}

// A package's own icon; packages without one get a neutral tile with their initial.
function pkgIcon(p) {
  const img = h("img", { src: `/api/packages/installed/${encodeURIComponent(p.package)}/icon`, alt: "" });
  img.onerror = () => img.replaceWith(h("div", { class: "pc-noimg app-initial" }, (p.dname || p.package).trim().charAt(0).toUpperCase()));
  return img;
}
