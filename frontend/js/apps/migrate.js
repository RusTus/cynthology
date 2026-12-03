// Migration Assistant (backend: migrate.py - shared folders, users, groups and home folders from a Synology or another NAS, over SSH + rsync).
WM.register("migrate", {
  name: "Migration Assistant", icon: "⇄", color: "#0ea5e9", w: 900, h: 680,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let timer = null, src = { host: "", port: 22, user: "admin", password: "", base: "/volume[0-9]*" }, found = null, perms = null;
    win.cleanup.push(() => clearTimeout(timer));

    async function draw() {
      clearTimeout(timer);
      const s = await API.get("/api/migrate/status").catch((e) => ({ error: e.message }));
      if (s.error) return pane.replaceChildren(h("div", { class: "err" }, s.error));
      if (s.jobs?.length) return progress(s);
      connectForm();
    }

    function connectForm() {
      const f = src;
      const inp = (k, label, attrs = {}) => h("label", {}, t(label), h("input", { value: f[k], translate: "no", oninput: (e) => (f[k] = attrs.type === "number" ? +e.target.value : e.target.value), ...attrs }));
      pane.replaceChildren(h("h2", {}, "Migration Assistant"),
        h("p", { class: "muted", style: "max-width:680px" }, t("Bring shared folders, users, groups and home folders over from your Synology (or another NAS). Nothing on the old NAS is changed - you can keep using it until everything is here, then copy once more what changed.")),
        h("div", { class: "card form", style: "max-width:620px;display:grid;gap:10px" },
          h("b", {}, t("1. Connect to the old NAS")),
          h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("On a Synology: turn on Control Panel > Terminal & SNMP > Enable SSH service, and use an account in the administrators group.")),
          h("div", { style: "display:grid;grid-template-columns:minmax(0,3fr) minmax(0,1fr);gap:8px" }, inp("host", "Address (name or IP)", { placeholder: "192.168.1.20" }), inp("port", "SSH port", { type: "number", min: 1, max: 65535 })),
          h("div", { style: "display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px" }, inp("user", "User name"), inp("password", "Password", { type: "password", autocomplete: "off" })),
          h("details", {}, h("summary", { class: "muted" }, t("Advanced")), inp("base", "Where the shared folders are", { class: "mono" })),
          h("button", { class: "btn primary", style: "justify-self:start", onclick: connect }, t("Connect"))));
    }

    async function connect() {
      let r;
      try { r = await act(() => API.post("/api/migrate/connect", { ...src, fingerprint: "" })); } catch { return; }
      const fps = r.confirm || [];
      const close = modal(t("Is this your old NAS?"), h("div", { class: "form" },
        h("p", { style: "margin:0" }, t("Its SSH key fingerprint is:")),
        ...fps.map((fp) => h("div", { class: "mono", translate: "no", style: "overflow-wrap:anywhere;font-size:13px" }, fp)),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("To check it, sign in to the old NAS with SSH from a computer you trust: it shows the same fingerprint the first time. Continue only if it matches - otherwise someone could be in between."))),
        [["Cancel", null], [t("It matches - continue"), async () => {
          close();
          try { found = await act(() => API.post("/api/migrate/connect", { ...src, fingerprint: fps[0] }), "Connected"); } catch { return; }
          choose();
        }, "primary"]]);
    }

    async function choose() {
      const pools = await API.get("/api/storage/pools").catch(() => []);
      const plist = (Array.isArray(pools) ? pools : pools.pools || []);
      const sel = { pool: plist[0]?.id, shares: {}, users: new Set(found.users.filter((u) => !u.exists).map((u) => u.name)),
                    groups: new Set(found.groups.map((g) => g.name)), homes: true };
      for (const s of found.shares) sel.shares[s.name] = { on: true, name: s.name, access: perms?.[s.name] ? "dsm" : "users" };
      const ACC = [["users", "Every user may read and write"], ["admins", "Administrators only (set later)"], ["dsm", "As on the old NAS"]];
      const shareRows = found.shares.map((s) => {
        const c = sel.shares[s.name];
        return h("tr", {},
          h("td", {}, h("input", { type: "checkbox", checked: c.on, onchange: (e) => (c.on = e.target.checked) })),
          h("td", { translate: "no", style: "overflow-wrap:anywhere" }, s.name, h("div", { class: "muted", style: "font-size:11px" }, s.path)),
          h("td", {}, h("input", { value: c.name, translate: "no", style: "width:100%;min-width:100px", oninput: (e) => (c.name = e.target.value) })),
          h("td", {}, h("select", { onchange: (e) => (c.access = e.target.value) },
            ACC.filter(([v]) => v !== "dsm" || perms).map(([v, l]) => h("option", { value: v, selected: c.access === v }, t(l))))));
      });
      const userRows = found.users.map((u) => h("label", { class: "check", title: u.exists ? "Already exists here" : "" },
        h("input", { type: "checkbox", checked: sel.users.has(u.name), disabled: u.exists, onchange: (e) => (e.target.checked ? sel.users.add(u.name) : sel.users.delete(u.name)) }),
        h("span", { translate: "no" }, u.name + (u.full_name ? ` (${u.full_name})` : "")), u.exists ? h("span", { class: "pill" }, t("exists")) : null,
        u.home ? h("span", { class: "muted", style: "font-size:11px" }, "🏠") : null));
      pane.replaceChildren(h("h2", {}, "Migration Assistant"),
        h("p", { class: "muted" }, `${t("Connected to")} `, h("b", { translate: "no" }, `${src.host}`), found.system ? h("span", { translate: "no" }, ` · ${found.system}`) : null),
        h("div", { class: "card", style: "display:grid;gap:10px" },
          h("b", {}, t("2. Shared folders")),
          h("div", { style: "overflow:auto" }, h("table", { class: "fs-table" },
            h("tr", {}, h("th", {}), h("th", {}, t("On the old NAS")), h("th", {}, t("Name here")), h("th", {}, t("Who may use it"))), shareRows)),
          h("div", { class: "toolbar" },
            plist.length > 1 ? h("label", {}, t("Volume") + " ", h("select", { onchange: (e) => (sel.pool = +e.target.value) },
              plist.map((p) => h("option", { value: p.id, translate: "no" }, `${p.mount}${p.label ? ` (${p.label})` : ""}`)))) : null,
            perms ? h("span", { class: "pill ok" }, t("Permissions read from DSM")) : h("button", { class: "btn", onclick: dsm }, t("Read permissions from DSM…")))),
        h("div", { class: "card", style: "display:grid;gap:8px" },
          h("b", {}, t("3. Users")),
          h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("Passwords can't be carried over (the old NAS only keeps them scrambled): each new user gets a new password, shown once at the start. Users who already exist here are left as they are.")),
          found.users.length ? h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:4px" }, userRows) : h("p", { class: "muted" }, t("No users found.")),
          found.groups.length ? [h("div", { class: "muted", style: "font-size:12px" }, t("Groups")),
            h("div", { class: "toolbar" }, found.groups.map((g) => h("label", { class: "check" },
              h("input", { type: "checkbox", checked: true, onchange: (e) => (e.target.checked ? sel.groups.add(g.name) : sel.groups.delete(g.name)) }),
              h("span", { translate: "no" }, `${g.name} (${g.members.length})`))))] : null,
          h("label", { class: "check" }, h("input", { type: "checkbox", checked: sel.homes, onchange: (e) => (sel.homes = e.target.checked) }),
            t("Also copy their home folders (needs the user home service: Control Panel > Users & Groups)"))),
        h("div", { class: "toolbar" },
          h("button", { class: "btn", onclick: () => { found = null; perms = null; connectForm(); } }, t("Back")),
          h("button", { class: "btn primary", onclick: async () => {
            const shares = Object.entries(sel.shares).filter(([, c]) => c.on).map(([source, c]) => ({ source, name: c.name.trim(), access: c.access }));
            if (!shares.length && !sel.users.size) return toast(t("Choose something to bring over"));
            if (!confirm(t("Start? Users and shared folders are created now, then the copy runs in the background - you can close this window."))) return;
            let r;
            try { r = await act(() => API.post("/api/migrate/start", { password: src.password, pool_id: sel.pool, shares, users: [...sel.users], groups: [...sel.groups], homes: sel.homes }), "Started"); }
            catch { return; }
            if (r.users.length) passwords(r.users);
            draw();
          } }, t("4. Start"))));
    }

    async function dsm() {
      let port = 5001, otp = "", fp = "";
      try { fp = (await act(() => API.post("/api/migrate/dsm-certificate", { port }))).fingerprint; } catch { return; }
      const close = modal(t("Read permissions from DSM"), h("div", { class: "form" },
        h("p", { style: "margin:0" }, t("DSM's certificate fingerprint (SHA-256):")),
        h("div", { class: "mono", translate: "no", style: "overflow-wrap:anywhere;font-size:12px" }, fp),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("Your browser shows the same when you open DSM and look at the certificate (the padlock). The same user name and password are used.")),
        h("label", {}, t("2-step code (if the account uses one)"), h("input", { inputmode: "numeric", autocomplete: "one-time-code", oninput: (e) => (otp = e.target.value) }))),
        [["Cancel", null], [t("It matches - read them"), async () => {
          try { perms = await act(() => API.post("/api/migrate/dsm-permissions", { port, fingerprint: fp, password: src.password, otp }), "Permissions read"); }
          catch { return; }
          close(); choose();
        }, "primary"]]);
    }

    function passwords(list) {
      const csv = "user,password\n" + list.map((u) => `${u.name},${u.password}`).join("\n") + "\n";
      modal(t("New passwords - shown only now"), h("div", { class: "form" },
        h("p", { class: "muted", style: "margin:0" }, t("Give each person their password; they can change it in Personal settings after signing in.")),
        h("div", { style: "display:grid;gap:6px;max-height:50vh;overflow:auto" }, list.map((u) => h("div", {}, h("b", { translate: "no" }, u.name), copyField(u.password)))),
        h("button", { class: "btn", style: "justify-self:start", onclick: () => {
          const a = h("a", { href: URL.createObjectURL(new Blob([csv], { type: "text/csv" })), download: "new-passwords.csv" });
          document.body.append(a); a.click(); a.remove();
        } }, t("Download as a list (.csv)"))), [[t("I've noted them"), null, "primary"]]);
    }

    function progress(s) {
      const ST = { waiting: ["", "Waiting"], copying: ["info", "Copying"], done: ["ok", "Done"], partly: ["warn", "Done, some files skipped"],
                   failed: ["bad", "Failed"], stopped: ["", "Stopped"] };
      pane.replaceChildren(h("h2", {}, "Migration Assistant"),
        h("p", { class: "muted" }, `${t("From")} `, h("b", { translate: "no" }, s.source?.host || "?"),
          s.running ? ` · ${s.jobs.some((j) => ["verifying", "waiting"].includes(j.verify?.status)) ? t("checking now - you can close this window") : t("copying now - you can close this window")}` : s.finished ? ` · ${t("finished")} ${new Date(s.finished * 1000).toLocaleString()}` : ""),
        h("div", { style: "display:grid;gap:8px" }, s.jobs.map((j) => {
          const st = ST[j.status] || ["", j.status];
          return h("div", { class: "card", style: "display:grid;gap:6px" },
            h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
              h("b", { translate: "no", style: "flex:1;min-width:160px;overflow-wrap:anywhere" }, j.label), h("span", { class: "pill " + st[0] }, t(st[1]))),
            j.status === "copying" ? h("div", { style: "height:6px;background:var(--panel-2);border-radius:3px;overflow:hidden" },
              h("div", { style: `height:100%;width:${j.percent}%;background:var(--accent)` })) : null,
            h("div", { class: "muted", style: "font-size:12px" }, `${fmtBytes(j.bytes)}${j.status === "copying" ? ` · ${j.percent}%` : ""}`),
            j.error ? h("div", { class: "err" }, j.error) : null,
            j.verify ? verifyBox(j.verify, s.jobs.indexOf(j)) : null);
        })),
        h("div", { class: "toolbar" },
          s.running ? h("button", { class: "btn danger", onclick: async () => { await act(() => API.post("/api/migrate/stop"), "Stopped"); draw(); } }, t("Stop"))
            : [h("button", { class: "btn primary", onclick: syncAgain }, t("Copy what changed")),
               h("button", { class: "btn", onclick: verifyAll }, t("Check the copy")),
               h("button", { class: "btn", onclick: async () => {
                 if (!confirm(t("Start over? The list here is forgotten - everything already copied stays."))) return;
                 await act(() => API.post("/api/migrate/reset")); found = null; perms = null; draw();
               } }, t("Start over"))]),
        s.log ? h("details", {}, h("summary", { class: "muted" }, t("Log")), h("pre", { class: "mono", translate: "no", style: "white-space:pre-wrap;font-size:11px;max-height:260px;overflow:auto" }, s.log)) : null);
      if (s.running) timer = setTimeout(draw, 3000);
    }

    function verifyBox(v, i) {
      const VS = { waiting: ["", "Check waiting"], verifying: ["info", "Checking…"], verified: ["ok", "Identical to the old NAS"],
                   differences: ["warn", "Differences found"], failed: ["bad", "Check failed"], stopped: ["", "Check stopped"] };
      const st = VS[v.status] || ["", v.status];
      const list = (label, items, n) => n ? h("details", {}, h("summary", { class: "muted", style: "font-size:12px" }, `${t(label)}: ${n}`),
        h("div", { class: "mono", translate: "no", style: "font-size:11px;max-height:180px;overflow:auto;white-space:pre-wrap" },
          items.join("\n") + (n > items.length ? `\n… ${n - items.length} ${t("more - download the full list")}` : ""))) : null;
      const download = async () => {
        const res = await fetch(`/api/migrate/verify/${i}/list`, { headers: { Authorization: `Bearer ${API.token}` } });
        if (!res.ok) return toast(t("No list yet"));
        const a = h("a", { href: URL.createObjectURL(await res.blob()), download: `migration-check-${i}.txt` });
        document.body.append(a); a.click(); a.remove();
      };
      const done = ["verified", "differences"].includes(v.status);
      return h("div", { style: "display:grid;gap:4px;border-top:1px solid var(--line);padding-top:6px" },
        h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap" }, h("span", { class: "pill " + st[0] }, t(st[1])),
          done ? h("span", { class: "muted", style: "font-size:12px" },
            `${v.checked ?? "?"} ${t("files compared")} · ${new Date(v.finished * 1000).toLocaleString()}`) : null),
        v.error ? h("div", { class: "err" }, v.error) : null,
        done ? h("div", { style: "display:grid;gap:2px" },
          list("Missing here", v.samples?.missing || [], v.missing),
          list("Different contents", v.samples?.differ || [], v.differ),
          v.newer_here ? h("div", { class: "muted", style: "font-size:12px" }, `${v.newer_here} ${t("of the different files were changed here after the copy - expected if people already work on this NAS.")}`) : null,
          list("Only on this NAS", v.samples?.extra || [], v.extra),
          v.missing || v.differ || v.extra ? h("div", {}, h("button", { class: "btn", style: "padding:2px 10px;font-size:12px", onclick: download }, t("Download the full list"))) : null) : null);
    }

    function verifyAll() {
      let pw = "";
      const close = modal(t("Check the copy"), h("div", { class: "form" },
        h("p", { class: "muted", style: "margin:0" }, t("Every file is read on both NAS boxes and the contents compared - not just names and sizes. Nothing is changed on either side. This takes about as long as reading all the data once; you can close this window meanwhile and you get a notification when it's done.")),
        h("label", {}, t("Password of the old NAS"), h("input", { type: "password", autocomplete: "off", oninput: (e) => (pw = e.target.value) }))),
        [["Cancel", null], [t("Check"), async () => {
          if (!pw) return toast(t("Enter the password"));
          try { await act(() => API.post("/api/migrate/verify", { password: pw }), t("Check started")); } catch { return; }
          close(); draw();
        }, "primary"]]);
    }

    function syncAgain() {
      let pw = "", del = false;
      const close = modal(t("Copy what changed"), h("div", { class: "form" },
        h("p", { class: "muted", style: "margin:0" }, t("Only new and changed files are copied. Do this once more just before you switch over.")),
        h("label", {}, t("Password of the old NAS"), h("input", { type: "password", autocomplete: "off", oninput: (e) => (pw = e.target.value) })),
        h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (e) => (del = e.target.checked) }),
          t("Also delete here what was deleted on the old NAS"))),
        [["Cancel", null], [t("Copy"), async () => {
          if (!pw) return toast(t("Enter the password"));
          try { await act(() => API.post("/api/migrate/sync", { password: pw, delete: del }), "Started"); } catch { return; }
          close(); draw();
        }, "primary"]]);
    }

    draw();
  },
});
