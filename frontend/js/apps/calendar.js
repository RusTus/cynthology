// Calendar and Contacts (backend: dav.py - CalDAV/CardDAV with Radicale; the same data phones and Thunderbird sync).
const DAV = {
  tz: (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; } })(),
  pad: (n) => String(n).padStart(2, "0"),
  ymd: (d) => `${d.getFullYear()}-${DAV.pad(d.getMonth() + 1)}-${DAV.pad(d.getDate())}`,
  hm: (d) => `${DAV.pad(d.getHours())}:${DAV.pad(d.getMinutes())}`,
  // an event's start/end as local Date objects (all-day: local midnight; end is exclusive)
  span(e) {
    const p = (s) => (s.length === 10 ? new Date(s + "T00:00:00") : new Date(s));
    return [p(e.start), p(e.end)];
  },

  // "not installed" screen (admins install; everyone else waits)
  async gate(pane, title, intro, draw, win) {
    const s = await API.get("/api/dav/status");
    if (s.installed) return s;
    let loc = "";
    const vols = s.admin ? (await API.get("/api/storage/pools").catch(() => [])) : [];
    const pools = (Array.isArray(vols) ? vols : vols.pools || []).filter((p) => p.mount);
    pane.replaceChildren(h("h2", {}, title), h("div", { class: "card", style: "max-width:620px;display:grid;gap:10px" },
      h("p", {}, t(intro)),
      h("p", { class: "muted" }, t("Calendars and address books sync with iPhone/iPad and Mac (built in), Android (DAVx⁵), Thunderbird and other CalDAV/CardDAV apps. Everyone only sees their own.")),
      !s.admin ? h("p", { class: "muted" }, t("An administrator has to install it first."))
        : s.installing ? h("div", { class: "muted" }, "⏳ ", t("Installing…"))
        : h("div", { class: "toolbar" },
          pools.length > 1 ? h("label", {}, t("Volume") + " ", h("select", { onchange: (e) => (loc = e.target.value) },
            pools.map((p) => h("option", { value: p.mount, translate: "no" }, p.mount + (p.label ? ` (${p.label})` : ""))))) : null,
          h("button", { class: "btn primary", onclick: async () => {
            await act(() => API.post("/api/dav/install", { location: loc || pools[0]?.mount || "" }), "Installing");
            setTimeout(draw, 3000);
          } }, t("Install Calendar & Contacts")))));
    if (s.installing) { const tm = setTimeout(draw, 4000); win.cleanup.push(() => clearTimeout(tm)); }
    return null;
  },

  // how to connect phones and computers
  connect(s) {
    const pwBox = h("div");
    modal(t("Connect your devices"), h("div", { class: "form", style: "font-size:13px" },
      h("div", {}, t("Server address"), copyField(s.url)),
      h("div", {}, t("User name"), copyField(s.user)),
      h("p", { class: "muted", style: "margin:0" }, t("Password: an app password (recommended - and the only way for accounts with 2-step verification or passkeys).")),
      h("button", { class: "btn", onclick: async () => {
        const r = await act(() => API.post("/api/ncsync/apps", { name: "Calendar & Contacts" }));
        pwBox.replaceChildren(h("div", {}, t("App password (shown once)"), copyField(r.password)));
      } }, t("Create an app password")), pwBox,
      h("ul", { style: "margin:4px 0 0;padding-left:18px;display:grid;gap:4px" },
        h("li", {}, h("b", {}, "iPhone / iPad: "), t("Settings > Apps > Calendar (and Contacts) > Accounts > Add Account > Other > Add CalDAV (CardDAV) account. Server: the address above.")),
        h("li", {}, h("b", {}, "Mac: "), t("System Settings > Internet Accounts > Add Other Account > CalDAV / CardDAV account, type Manual.")),
        h("li", {}, h("b", {}, "Android: "), t("the free DAVx⁵ app: Login with URL and user name, then turn on the calendars and address books.")),
        h("li", {}, h("b", {}, "Thunderbird: "), t("New Calendar > On the Network, and the address book's Add CardDAV Address Book - with the address above."))),
      h("p", { class: "muted", style: "margin:0" }, t("From outside your home, the NAS has to be reachable (e.g. VPN or a forwarded port 5001) - and the device has to trust the NAS's certificate (Control Panel > Security > Certificate)."))));
  },

  // calendar / address book menu: rename + color, import, export, delete
  manage(col, after) {
    const f = { name: col.name, color: col.color || "#3b82f6" };
    const file = h("input", { type: "file", accept: col.kind === "calendar" ? ".ics,text/calendar" : ".vcf,text/vcard", style: "display:none",
      onchange: async (e) => {
        let d;
        try { d = await API.raw("POST", `/api/dav/import/${encodeURIComponent(col.id)}`, e.target.files[0]); }
        catch (x) { return toast("Error: " + x.message); }
        toast(`${t("Imported")}: ${d.added}` + (d.failed ? ` (${d.failed} ${t("failed")})` : ""));
        close(); after();
      } });
    const close = modal(col.kind === "calendar" ? t("Calendar") : t("Address book"), h("div", { class: "form" },
      h("label", {}, t("Name"), h("input", { value: f.name, translate: "no", oninput: (e) => (f.name = e.target.value) })),
      col.kind === "calendar" ? h("label", {}, t("Color"), h("input", { type: "color", value: f.color, oninput: (e) => (f.color = e.target.value) })) : null,
      h("div", { class: "toolbar" }, file,
        h("button", { class: "btn", onclick: () => file.click() }, col.kind === "calendar" ? t("Import .ics…") : t("Import .vcf…")),
        h("button", { class: "btn", onclick: async () => {
          const r = await fetch(`/api/dav/export/${encodeURIComponent(col.id)}`, { headers: { Authorization: `Bearer ${API.token}` } });
          if (!r.ok) return toast("Error: " + r.statusText);
          const a = h("a", { href: URL.createObjectURL(await r.blob()), download: `${col.name}.${col.kind === "calendar" ? "ics" : "vcf"}` });
          document.body.append(a); a.click(); a.remove();
        } }, t("Export")),
        h("button", { class: "btn danger", onclick: async () => {
          if (!confirm(t("Delete it with everything in it? This cannot be undone."))) return;
          await act(() => API.del(`/api/dav/collections/${encodeURIComponent(col.id)}`), "Deleted"); close(); after();
        } }, t("Delete")))),
      [["Cancel", null], [t("Save"), async () => {
        await act(() => API.put(`/api/dav/collections/${encodeURIComponent(col.id)}`, { kind: col.kind, name: f.name, color: col.kind === "calendar" ? f.color : "" }), "Saved");
        close(); after();
      }, "primary"]]);
  },
};

WM.register("calendar", {
  name: "Calendar", icon: "📅", color: "#ef4444", w: 1000, h: 680,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let month = new Date(); month.setDate(1);
    let selected = DAV.ymd(new Date());
    let s = null, cols = [], hidden = new Set(JSON.parse(localStorageGet("cyn-cal-hidden") || "[]")), events = [];

    async function draw() {
      s = s || await DAV.gate(pane, "Calendar", "Your calendars on the NAS - in the browser and on all your devices.", () => { s = null; draw(); }, win);
      if (!s) return;
      try { cols = (await API.get("/api/dav/collections")).filter((c) => c.kind === "calendar"); }
      catch (e) { pane.replaceChildren(h("div", { class: "err" }, e.message)); return; }
      const first = new Date(month); const wd = (first.getDay() + 6) % 7;          // (weeks start on Monday)
      const start = new Date(first); start.setDate(1 - wd);
      const end = new Date(start); end.setDate(start.getDate() + 42);
      const shown = cols.filter((c) => !hidden.has(c.id)).map((c) => c.id);
      events = shown.length ? await API.get(`/api/dav/events?start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}&calendars=${shown.join(",")}`).catch((e) => { toast("Error: " + e.message); return []; }) : [];
      const color = (id) => cols.find((c) => c.id === id)?.color || "#3b82f6";
      const compact = body.clientWidth < 640;
      const byDay = {};
      for (const e of events) {
        const [a, b] = DAV.span(e);
        const d = new Date(a.getFullYear(), a.getMonth(), a.getDate());
        let n = 0;
        do { (byDay[DAV.ymd(d)] ||= []).push(e); d.setDate(d.getDate() + 1); } while (d < b && ++n < 42);
      }
      const today = DAV.ymd(new Date());
      const label = (e) => (e.allday ? "" : DAV.hm(DAV.span(e)[0]) + " ") + (e.title || t("(no title)"));
      const cells = [];
      for (let i = 0; i < 42; i++) {
        const d = new Date(start); d.setDate(start.getDate() + i);
        const key = DAV.ymd(d), list = byDay[key] || [];
        const other = d.getMonth() !== month.getMonth();
        cells.push(h("div", { class: "cal-day" + (other ? " other" : "") + (key === today ? " today" : "") + (key === selected ? " sel" : ""),
          onclick: () => { selected = key; draw(); }, ondblclick: () => edit(null, key) },
          h("div", { class: "cal-num" }, String(d.getDate())),
          compact ? h("div", { class: "cal-dots" }, list.slice(0, 4).map((e) => h("i", { style: `background:${color(e.calendar)}` })))
            : [...list.slice(0, 3).map((e) => h("button", { class: "cal-ev", translate: "no", title: label(e), style: `--c:${color(e.calendar)}`,
                onclick: (ev) => { ev.stopPropagation(); edit(e); } }, label(e))),
               list.length > 3 ? h("div", { class: "muted", style: "font-size:11px" }, `+${list.length - 3} ${t("more")}`) : null]));
      }
      const fmtMonth = month.toLocaleDateString(undefined, { month: "long", year: "numeric" });
      const wdNames = [...Array(7)].map((_, i) => new Date(2024, 0, 1 + i).toLocaleDateString(undefined, { weekday: compact ? "narrow" : "short" }));
      const dayList = (byDay[selected] || []);
      const side = h("div", { class: "cal-side" },
        h("button", { class: "btn primary", onclick: () => edit(null, selected) }, "+ " + t("New event")),
        h("div", { style: "display:grid;gap:4px" }, cols.map((c) => h("div", { class: "cal-col" },
          h("label", { class: "check", style: "flex:1;min-width:0" }, h("input", { type: "checkbox", checked: !hidden.has(c.id), style: `accent-color:${c.color}`,
            onchange: (e) => { e.target.checked ? hidden.delete(c.id) : hidden.add(c.id); localStorageSet("cyn-cal-hidden", JSON.stringify([...hidden])); draw(); } }),
            h("span", { class: "swatch", style: `background:${c.color}` }), h("span", { translate: "no", style: "overflow:hidden;text-overflow:ellipsis" }, c.name)),
          h("button", { class: "btn icon", title: "Settings", onclick: () => DAV.manage(c, draw) }, "⋯")))),
        h("button", { class: "btn", onclick: async () => {
          const name = prompt(t("Name of the new calendar"));
          if (name) { await act(() => API.post("/api/dav/collections", { kind: "calendar", name }), "Created"); draw(); }
        } }, t("New calendar")),
        h("button", { class: "btn", onclick: () => DAV.connect(s) }, t("Connect your devices")));
      pane.replaceChildren(h("div", { class: "cal-wrap" }, side, h("div", { style: "min-width:0;display:grid;gap:8px;align-content:start" },
        h("div", { class: "toolbar" },
          h("button", { class: "btn", onclick: () => { month = new Date(); month.setDate(1); selected = today; draw(); } }, t("Today")),
          h("button", { class: "btn icon", title: "Previous month", onclick: () => { month.setMonth(month.getMonth() - 1); draw(); } }, "‹"),
          h("button", { class: "btn icon", title: "Next month", onclick: () => { month.setMonth(month.getMonth() + 1); draw(); } }, "›"),
          h("h2", { style: "margin:0", translate: "no" }, fmtMonth)),
        h("div", { class: "cal-grid" + (compact ? " compact" : "") }, wdNames.map((n) => h("div", { class: "cal-wd", translate: "no" }, n)), cells),
        h("div", { class: "card", style: "display:grid;gap:6px" },
          h("b", { translate: "no" }, new Date(selected + "T00:00:00").toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })),
          dayList.length ? dayList.map((e) => h("button", { class: "cal-item", onclick: () => edit(e) },
            h("span", { class: "swatch", style: `background:${color(e.calendar)}` }),
            h("span", { class: "muted", style: "min-width:92px" }, e.allday ? t("all day") : `${DAV.hm(DAV.span(e)[0])}–${DAV.hm(DAV.span(e)[1])}`),
            h("span", { translate: "no", style: "flex:1;min-width:0;overflow-wrap:anywhere" }, (e.title || t("(no title)")) + (e.location ? ` · ${e.location}` : "")),
            e.recurring ? h("span", { title: "Repeats" }, "↻") : null))
            : h("span", { class: "muted" }, t("Nothing planned."))))));
    }

    function edit(e, day) {
      const [a, b] = e ? DAV.span(e) : [new Date(`${day}T09:00:00`), new Date(`${day}T10:00:00`)];
      const lastDay = e && e.allday ? new Date(b.getTime() - 86400000) : b;
      const f = { calendar: e?.calendar || cols.find((c) => !hidden.has(c.id))?.id || cols[0]?.id, href: e?.href || "", title: e?.title || "",
                  location: e?.location || "", notes: e?.notes || "", allday: !!e?.allday, repeat: e?.repeat || "",
                  sd: DAV.ymd(a), st: DAV.hm(a), ed: DAV.ymd(lastDay), et: DAV.hm(b) };
      const times = h("div", { style: "display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px" });
      const drawTimes = () => times.replaceChildren(
        h("label", {}, t("Starts"), h("input", { type: "date", value: f.sd, oninput: (x) => { f.sd = x.target.value; if (f.ed < f.sd) { f.ed = f.sd; drawTimes(); } } })),
        f.allday ? h("span") : h("label", {}, t("at"), h("input", { type: "time", value: f.st, oninput: (x) => (f.st = x.target.value) })),
        h("label", {}, t("Ends"), h("input", { type: "date", value: f.ed, oninput: (x) => (f.ed = x.target.value) })),
        f.allday ? h("span") : h("label", {}, t("at"), h("input", { type: "time", value: f.et, oninput: (x) => (f.et = x.target.value) })));
      drawTimes();
      const REP = [["", "Does not repeat"], ["daily", "Every day"], ["weekly", "Every week"], ["monthly", "Every month"], ["yearly", "Every year"]];
      const buttons = [["Cancel", null], [t("Save"), async () => {
        const body = { calendar: f.calendar, href: f.href, title: f.title, location: f.location, notes: f.notes, allday: f.allday, repeat: f.repeat, tz: DAV.tz,
                       start: f.allday ? f.sd : `${f.sd}T${f.st}`, end: f.allday ? f.ed : `${f.ed}T${f.et}` };
        await act(() => API.post("/api/dav/events", body), "Saved");
        if (e && f.calendar !== e.calendar) await act(() => API.post("/api/dav/events/move", { calendar: e.calendar, href: e.href, to: f.calendar }));
        close(); selected = f.sd; draw();
      }, "primary"]];
      if (e) buttons.unshift([t("Delete"), async () => {
        if (!confirm(e.recurring ? t("Delete this event and all its repeats?") : t("Delete this event?"))) return;
        await act(() => API.del(`/api/dav/events?calendar=${encodeURIComponent(e.calendar)}&href=${encodeURIComponent(e.href)}`), "Deleted");
        close(); draw();
      }, "danger"]);
      const close = modal(e ? t("Edit event") : t("New event"), h("div", { class: "form" },
        h("input", { placeholder: "Title", value: f.title, translate: "no", style: "font-size:15px", oninput: (x) => (f.title = x.target.value) }),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.allday, onchange: (x) => { f.allday = x.target.checked; drawTimes(); } }), t("All day")),
        times,
        h("label", {}, t("Repeat"), h("select", { onchange: (x) => (f.repeat = x.target.value) }, REP.map(([v, l]) => h("option", { value: v, selected: v === f.repeat }, t(l))))),
        e?.recurring ? h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("Changes apply to every repeat of this event.")) : null,
        h("label", {}, t("Calendar"), h("select", { onchange: (x) => (f.calendar = x.target.value) },
          cols.map((c) => h("option", { value: c.id, selected: c.id === f.calendar, translate: "no" }, c.name)))),
        h("label", {}, t("Location"), h("input", { value: f.location, translate: "no", oninput: (x) => (f.location = x.target.value) })),
        h("label", {}, t("Notes"), h("textarea", { rows: 3, translate: "no", oninput: (x) => (f.notes = x.target.value) }, f.notes))), buttons);
    }

    let lastW = 0;
    const ro = new ResizeObserver(() => { const c = body.clientWidth < 640; if (lastW && c !== lastW < 640) draw(); lastW = body.clientWidth; });
    ro.observe(body); win.cleanup.push(() => ro.disconnect());
    draw();
  },
});

WM.register("contacts", {
  name: "Contacts", icon: "👥", color: "#0ea5e9", w: 900, h: 640,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let s = null, books = [], list = [], q = "", book = "";

    async function load() {
      try {
        books = (await API.get("/api/dav/collections")).filter((c) => c.kind === "addressbook");
        list = await API.get("/api/dav/contacts");
        return true;
      } catch (e) { pane.replaceChildren(h("div", { class: "err" }, e.message)); return false; }
    }
    async function draw() { if (await load()) render(); }

    const results = h("div", { style: "display:grid;gap:4px" });
    function render() {
      const ql = q.toLowerCase();
      const shown = list.filter((c) => (!book || c.book === book) && (!ql || [c.name, c.org, ...c.emails.map((x) => x.value), ...c.phones.map((x) => x.value)]
        .some((v) => (v || "").toLowerCase().includes(ql))));
      results.replaceChildren(...(shown.length ? shown.map((c) => h("button", { class: "cal-item", onclick: () => edit(c) },
        h("span", { class: "avatar" }, ((c.first || c.name || c.org || "?")[0] || "?").toUpperCase()),
        h("span", { style: "flex:1;min-width:0", translate: "no" }, h("b", {}, c.name || c.org || t("No name")),
          h("div", { class: "muted", style: "font-size:12px;overflow-wrap:anywhere" },
            [c.org && c.name ? c.org : "", c.emails[0]?.value, c.phones[0]?.value].filter(Boolean).join(" · ")))))
        : [h("p", { class: "muted" }, list.length ? t("Nothing found.") : t("No contacts yet. Add one, import a .vcf file, or connect your phone."))]));
    }

    const search = h("input", { type: "search", placeholder: "Search", style: "flex:1;min-width:160px", oninput: (e) => { q = e.target.value; render(); } });

    function edit(c) {
      const f = c ? JSON.parse(JSON.stringify(c)) : { book: book || books[0]?.id, href: "", first: "", last: "", org: "", title: "", emails: [], phones: [], addresses: [], birthday: "", notes: "" };
      const multi = (key, label, types, area) => {
        const box = h("div", { style: "display:grid;gap:6px" });
        const drawBox = () => box.replaceChildren(h("div", { class: "muted", style: "font-size:12px" }, t(label)),
          ...f[key].map((it, i) => h("div", { style: "display:flex;gap:6px;align-items:start" },
            h("select", { style: "width:96px", onchange: (e) => (it.type = e.target.value) },
              types.map(([v, l]) => h("option", { value: v, selected: (it.type || "").split(",").includes(v) }, t(l)))),
            area ? h("textarea", { rows: 2, style: "flex:1", translate: "no", oninput: (e) => (it.value = e.target.value) }, it.value)
              : h("input", { value: it.value, translate: "no", style: "flex:1;min-width:0", oninput: (e) => (it.value = e.target.value) }),
            h("button", { class: "btn icon", title: "Remove", onclick: () => { f[key].splice(i, 1); drawBox(); } }, "×"))),
          h("button", { class: "btn", style: "justify-self:start", onclick: () => { f[key].push({ type: types[0][0], value: "" }); drawBox(); } }, "+ " + t(label)));
        drawBox();
        return box;
      };
      const buttons = [["Cancel", null], [t("Save"), async () => {
        const keep = (a) => a.filter((x) => x.value.trim());
        await act(() => API.post("/api/dav/contacts", { ...f, emails: keep(f.emails), phones: keep(f.phones), addresses: keep(f.addresses) }), "Saved");
        close(); draw();
      }, "primary"]];
      if (c) buttons.unshift([t("Delete"), async () => {
        if (!confirm(t("Delete this contact?"))) return;
        await act(() => API.del(`/api/dav/contacts?book=${encodeURIComponent(c.book)}&href=${encodeURIComponent(c.href)}`), "Deleted");
        close(); draw();
      }, "danger"]);
      const inp = (k, label, attrs = {}) => h("label", {}, t(label), h("input", { value: f[k], translate: "no", oninput: (e) => (f[k] = e.target.value), ...attrs }));
      const close = modal(c ? (c.name || t("Contact")) : t("New contact"), h("div", { class: "form", style: "max-height:62vh;overflow:auto" },
        h("div", { style: "display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px" }, inp("first", "First name"), inp("last", "Last name"),
          inp("org", "Company"), inp("title", "Job title")),
        multi("phones", "Phone", [["cell", "Mobile"], ["home", "Home"], ["work", "Work"], ["", "Other"]]),
        multi("emails", "Email", [["home", "Home"], ["work", "Work"], ["", "Other"]]),
        multi("addresses", "Address", [["home", "Home"], ["work", "Work"], ["", "Other"]], true),
        inp("birthday", "Birthday", { type: "date" }),
        books.length > 1 && !c ? h("label", {}, t("Address book"), h("select", { onchange: (e) => (f.book = e.target.value) },
          books.map((b) => h("option", { value: b.id, selected: b.id === f.book, translate: "no" }, b.name)))) : null,
        h("label", {}, t("Notes"), h("textarea", { rows: 3, translate: "no", oninput: (e) => (f.notes = e.target.value) }, f.notes))), buttons);
    }

    async function frame() {
      s = s || await DAV.gate(pane, "Contacts", "Your address books on the NAS - in the browser and on all your devices.", () => { s = null; frame(); }, win);
      if (!s || !(await load())) return;
      pane.replaceChildren(h("h2", {}, "Contacts"),
        h("div", { class: "toolbar" },
          h("button", { class: "btn primary", onclick: () => edit(null) }, "+ " + t("New contact")), search,
          books.length > 1 ? h("select", { onchange: (e) => { book = e.target.value; render(); } },
            h("option", { value: "" }, t("All address books")), books.map((b) => h("option", { value: b.id, translate: "no" }, b.name))) : null,
          h("button", { class: "btn", onclick: () => {
            const pick = books.length > 1 ? books.find((b) => b.id === book) : books[0];
            if (pick) DAV.manage(pick, () => frame());
            else toast(t("Choose an address book first"));
          } }, t("Import / export")),
          h("button", { class: "btn", onclick: async () => {
            const name = prompt(t("Name of the new address book"));
            if (name) { await act(() => API.post("/api/dav/collections", { kind: "addressbook", name }), "Created"); frame(); }
          } }, t("New address book")),
          h("button", { class: "btn", onclick: () => DAV.connect(s) }, t("Connect your devices"))),
        results);
      render();
    }
    frame();
  },
});

function localStorageGet(k) { try { return localStorage.getItem(k); } catch { return null; } }
function localStorageSet(k, v) { try { localStorage.setItem(k, v); } catch { /* (private mode) */ } }
