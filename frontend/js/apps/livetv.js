// Live TV (backend: livetv.py): HDHomeRun antenna tuners and free streaming channels, watched and recorded in Jellyfin.
WM.register("livetv", {
  name: "Live TV", icon: "📺", color: "#7c3aed", w: 1000, h: 720,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let timer = null;
    win.cleanup.push(() => clearTimeout(timer));
    const hm = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const dayhm = (ts) => new Date(ts * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" });
    const jfWeb = (d) => { try { const u = new URL(d.jellyfin.url); if (["127.0.0.1", "localhost"].includes(u.hostname)) u.hostname = location.hostname; return u.origin + "/web/"; } catch { return `http://${location.hostname}:8096/web/`; } };

    async function draw() {
      clearTimeout(timer);
      let d;
      try { d = await API.get("/api/livetv"); } catch (e) { pane.replaceChildren(h("div", { class: "note warn" }, e.message)); return; }
      if (d.tuners.some((x) => x.scan && x.scan.scanning)) timer = setTimeout(draw, 3000);
      const J = d.jellyfin;
      const head = h("div", { class: "toolbar", style: "align-items:center" },
        h("h2", { style: "margin:0;flex:1" }, "Live TV"),
        J.installed ? h("a", { class: "btn primary", href: jfWeb(d), target: "_blank", rel: "noopener" }, t("Watch in Jellyfin")) : null);
      const intro = !d.tuners.length && !d.playlists.length ? h("div", { class: "card", style: "display:grid;gap:6px" },
        h("p", { style: "margin:0" }, t("Watch and record TV in Jellyfin - on your TVs (Roku, Fire TV, Android TV, Apple TV), phones and the browser, with a channel guide.")),
        h("p", { class: "muted", style: "margin:0" }, t("Antenna TV: an HDHomeRun network tuner (plug in an antenna and a network cable) - free local channels. Free streaming channels: hundreds of ad-supported channels from the internet, no hardware needed - add a playlist below.")),
        h("p", { class: "muted", style: "margin:0" }, t("Use an HDHomeRun FLEX DUO or QUATRO for antenna TV with Jellyfin. The FLEX 4K also receives ATSC 3.0, but many of those stations are encrypted - only certified apps can play them, Jellyfin can't.")))
        : null;
      pane.replaceChildren(h("div", { style: "display:grid;gap:16px" }, head, intro, setupCard(d), recCard(d), tunersCard(d), playlistsCard(d), settingsCard(d)));
    }

    // ---- Jellyfin: what's set up, and the one button that does the rest ----
    function setupCard(d) {
      const J = d.jellyfin, any = d.tuners.length || d.playlists.length;
      const step = (ok, text, extra) => h("div", { class: "lt-step" }, h("span", { class: "lt-mark " + (ok === true ? "ok" : ok === false ? "no" : "warn") }, ok === true ? "✓" : ok === false ? "•" : "!"),
        h("div", {}, h("div", {}, t(text)), extra ? h("div", { class: "muted", style: "font-size:12px" }, extra) : null));
      if (!J.installed) return h("div", { class: "card" }, h("b", {}, "Jellyfin"), h("p", { class: "muted" }, t("Live TV plays through Jellyfin. Install it from Package Center first.")),
        h("button", { class: "btn", onclick: () => WM.open("appcenter") }, t("Open Package Center")));
      const steps = [];
      steps.push(step(J.connected, "Cairnstone NAS can talk to Jellyfin",
        J.connected ? null : J.has_key ? `${t("Jellyfin answered")}: ${J.error || t("no answer")}` : t("Add a Jellyfin API key below (Jellyfin: Dashboard › API Keys › +).")));
      if (J.connected) {
        const has = J.has || { tuners: [], playlists: [] };
        const missing = d.tuners.filter((x) => !has.tuners.includes(x.id)).length + d.playlists.filter((p) => !has.playlists.includes(p.m3u)).length;
        if (any) steps.push(step(!missing, missing ? `${missing} ${t("tuner(s) or playlist(s) not in Jellyfin yet")}` : "Tuners and playlists are in Jellyfin"));
        steps.push(step(J.records_here && J.recordings_mounted !== false, "Recordings go to the tv-recordings shared folder",
          J.recordings_mounted === null ? t("Jellyfin wasn't installed from Package Center: give it the folder yourself (Container Manager).") : null));
        if (d.tuners.length) steps.push(step(J.antenna_guide ? true : null, J.antenna_guide ? "Guide for the antenna channels" : "No guide for the antenna channels yet",
          J.antenna_guide ? null : t("In Jellyfin: Dashboard › Live TV › TV guide data providers › Schedules Direct (about $35 a year, the reliable one) or an XMLTV link.")));
        const hw = J.hw && J.hw !== "none";
        steps.push(step(hw ? true : null, hw ? `${t("Hardware transcoding is on")} (${J.hw})` : d.gpu.kind ? "Hardware transcoding is off" : "No video hardware for transcoding",
          hw ? null : d.gpu.kind ? `${d.gpu.name || d.gpu.kind}: ${t("turn it on in Jellyfin (Dashboard › Playback › Transcoding). Antenna TV is MPEG-2, which most TVs and sticks can't play directly - Jellyfin converts it, one stream per TV watching.")}`
            : t("Antenna TV is MPEG-2: Jellyfin converts it for most TVs, on the processor (about a core or two per TV watching). A graphics card (e.g. Intel Arc A310) or a processor with Intel Quick Sync takes that over.")));
      }
      const needs = J.connected && any && (steps.some((s) => s.querySelector(".lt-mark.no")));
      const out = h("pre", { class: "mono update-log hidden", style: "max-height:160px" });
      return h("div", { class: "card", style: "display:grid;gap:8px" },
        h("div", { style: "display:flex;align-items:center;gap:8px" }, h("b", { style: "flex:1" }, "Jellyfin"),
          J.connected && any ? h("button", { class: "btn " + (needs ? "primary" : ""), onclick: async (e) => {
            e.target.disabled = true;
            try {
              const r = await act(() => API.post("/api/livetv/setup"));
              modal(t("Jellyfin is set up"), h("div", {}, ...(r.done.length ? r.done : ["Nothing to change"]).map((x) => h("div", {}, "✓ ", t(x))),
                h("p", { class: "muted" }, t("Channels show up in Jellyfin's Live TV after its next guide refresh (or: Dashboard › Live TV › Refresh guide data).")), out));
              if (r.job) followJob(r.job, out, draw); else draw();
            } catch { e.target.disabled = false; }
          } }, needs ? t("Set up Jellyfin") : t("Check again")) : null),
        ...steps);
    }

    // ---- recording now / next ----
    function recCard(d) {
      const S = d.schedule || { recording: [], next: [] };
      if (!S.recording.length && !S.next.length) return null;
      return h("div", { class: "card", style: "display:grid;gap:6px" }, h("b", {}, "Recordings"),
        ...S.recording.map((r) => h("div", { class: "lt-row" }, h("span", { class: "pill bad" }, "REC"), h("span", { translate: "no", style: "flex:1" }, r.title),
          h("span", { class: "muted" }, `${r.channel} · ${t("until")} ${hm(r.end)}`))),
        ...S.next.map((r) => h("div", { class: "lt-row" }, h("span", { class: "pill" }, t("next")), h("span", { translate: "no", style: "flex:1" }, r.title),
          h("span", { class: "muted" }, `${r.channel} · ${dayhm(r.start)}`))));
    }

    // ---- HDHomeRun tuners ----
    function tunersCard(d) {
      const list = d.tuners.map((x) => {
        const sig = (v) => v === null || v === undefined ? "–" : v + "%";
        const st = x.status.map((s) => h("div", { class: "lt-row" }, h("span", { class: "mono", style: "min-width:56px" }, s.tuner),
          s.busy ? h("span", { style: "flex:1" }, h("b", { translate: "no" }, s.channel), s.client ? h("span", { class: "muted" }, ` · ${t("for")} ${s.client}`) : null)
            : h("span", { class: "muted", style: "flex:1" }, t("free")),
          s.busy ? h("span", { class: "muted", title: t("signal strength / signal quality / symbol quality") }, `${t("signal")} ${sig(s.strength)} · ${t("quality")} ${sig(s.quality)} · ${sig(s.symbols)}`) : null));
        const sc = x.scan;
        return h("div", { class: "card", style: "display:grid;gap:8px" },
          h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
            h("b", { translate: "no" }, x.name), h("span", { class: "pill " + (x.online ? "ok" : "bad") }, x.online ? t("online") : t("not answering")),
            h("span", { class: "muted", translate: "no" }, [x.model, x.firmware && `${t("firmware")} ${x.firmware}`, x.url.replace("http://", "")].filter(Boolean).join(" · ")),
            h("div", { style: "margin-left:auto;display:flex;gap:6px" },
              x.online ? h("button", { class: "btn", onclick: () => channels(x) }, t("Channels")) : null,
              x.online && sc && sc.possible ? h("button", { class: "btn", disabled: sc.scanning, onclick: () => scan(x) }, t("Scan for channels")) : null,
              h("button", { class: "btn danger", onclick: async () => {
                if (!confirm(`${t("Remove the tuner")} ${x.name}? ${t("It comes off Jellyfin too.")}`)) return;
                await act(() => API.del(`/api/livetv/tuners/${x.id}`), "Removed"); draw();
              } }, t("Remove")))),
          x.error ? h("div", { class: "note warn" }, x.error) : null,
          x.online ? h("div", {}, `${x.channels} ${t("channels")} · ${x.hd} HD`, x.encrypted ? h("span", { class: "lt-drm" }, ` · ${x.encrypted} ${t("encrypted")}`) : null) : null,
          x.encrypted ? h("div", { class: "muted", style: "font-size:12px" }, t("Encrypted channels are ATSC 3.0 stations with copy protection: only certified apps can play them, Jellyfin can't. Most of those stations also send the same programs unencrypted (ATSC 1.0) on another channel number, which works.")) : null,
          sc && sc.scanning ? h("div", { class: "note" }, "⏳ ", `${t("Scanning for channels")}: ${sc.progress}% · ${sc.found} ${t("found")}`) : null,
          st.length ? h("div", { style: "display:grid;gap:4px" }, ...st) : null);
      });
      return h("div", { style: "display:grid;gap:10px" },
        h("div", { style: "display:flex;gap:8px;align-items:center" }, h("h3", { style: "margin:0;flex:1" }, t("Antenna tuners (HDHomeRun)")),
          h("button", { class: "btn primary", onclick: find }, t("Find tuners")),
          h("button", { class: "btn", onclick: byAddress }, t("Add by address"))),
        ...(list.length ? list : [h("p", { class: "muted", style: "margin:0" }, t("No tuner yet. Plug the HDHomeRun into the same network as the NAS, then Find tuners."))]));
    }

    async function find(e) {
      e.target.disabled = true;
      let r;
      try { r = await act(() => API.post("/api/livetv/discover")); } finally { e.target.disabled = false; }
      if (!r.found.length) return modal(t("No tuner found"), h("p", {}, t("Nothing answered on this network. Is the tuner switched on and plugged into the same network (not a guest network)? You can also add it by its address - the HDHomeRun app or your router shows it.")));
      const close = modal(t("Tuners found"), h("div", { style: "display:grid;gap:8px" }, ...r.found.map((f) => h("div", { class: "lt-row" },
        h("div", { style: "flex:1" }, h("b", { translate: "no" }, f.name), h("div", { class: "muted", translate: "no" }, `${f.model} · ${f.tuners} ${t("tuners")} · ${f.url.replace("http://", "")}`)),
        f.added ? h("span", { class: "muted" }, t("added")) : h("button", { class: "btn primary", onclick: async () => {
          await act(() => API.post("/api/livetv/tuners", { url: f.url }), "Tuner added"); close(); draw();
        } }, t("Add"))))));
    }

    function byAddress() {
      const inp = h("input", { placeholder: "192.168.1.50", style: "width:100%" });
      const close = modal(t("Add a tuner by address"), h("div", { class: "form" }, h("label", {}, t("Tuner address")), inp),
        [[t("Cancel"), null, ""], [t("Add"), async () => { await act(() => API.post("/api/livetv/tuners", { url: inp.value }), "Tuner added"); close(); draw(); }, "primary"]]);
      inp.focus();
    }

    async function channels(x) {
      const r = await act(() => API.get(`/api/livetv/tuners/${x.id}/channels`));
      modal(`${x.name}: ${r.channels.length} ${t("channels")}`, h("div", { style: "max-height:420px;overflow:auto" },
        h("table", {}, h("thead", {}, h("tr", {}, ...["Channel", "Name", "", "Video", "Audio"].map((c) => h("th", {}, c ? t(c) : "")))),
          h("tbody", {}, ...r.channels.map((c) => h("tr", { class: c.drm ? "muted" : "" }, h("td", { class: "mono" }, c.number), h("td", { translate: "no" }, c.name),
            h("td", {}, c.hd ? h("span", { class: "pill" }, "HD") : null, c.drm ? h("span", { class: "pill bad", title: t("Encrypted: Jellyfin can't play this one") }, "🔒") : null),
            h("td", { class: "muted" }, c.video), h("td", { class: "muted" }, c.audio)))))));
    }

    async function scan(x) {
      const srcs = (x.scan && x.scan.sources.length ? x.scan.sources : ["Antenna"]);
      const sel = h("select", {}, ...srcs.map((s) => h("option", { value: s, selected: s === (x.scan.source || "Antenna") }, t(s))));
      const close = modal(t("Scan for channels"), h("div", { class: "form" },
        h("p", { class: "muted" }, t("The tuner looks for every channel it can receive (a few minutes). Watching and recording stop on this tuner meanwhile. Do this after moving the antenna.")),
        srcs.length > 1 ? h("label", {}, t("Source"), sel) : null),
        [[t("Cancel"), null, ""], [t("Scan"), async () => { await act(() => API.post(`/api/livetv/tuners/${x.id}/scan`, { source: sel.value }), "Scan started"); close(); draw(); }, "primary"]]);
    }

    // ---- free streaming channels (M3U + XMLTV) ----
    function playlistsCard(d) {
      const rows = d.playlists.map((p, i) => h("div", { class: "lt-row" },
        h("div", { style: "flex:1;min-width:0" }, h("b", { translate: "no" }, p.name),
          h("div", { class: "muted mono", style: "font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap", translate: "no" }, p.m3u),
          p.xmltv ? null : h("div", { class: "muted", style: "font-size:12px" }, t("no guide link - channels without a programme guide"))),
        h("button", { class: "btn danger", onclick: async () => {
          if (!confirm(`${t("Remove")} ${p.name}? ${t("It comes off Jellyfin too.")}`)) return;
          await save(d, { playlists: d.playlists.filter((_, j) => j !== i) }, "Removed");
        } }, t("Remove"))));
      return h("div", { style: "display:grid;gap:10px" },
        h("div", { style: "display:flex;gap:8px;align-items:center" }, h("h3", { style: "margin:0;flex:1" }, t("Free streaming channels")),
          h("button", { class: "btn", onclick: () => addPlaylist(d) }, t("Add channels"))),
        rows.length ? h("div", { class: "card", style: "display:grid;gap:8px" }, ...rows)
          : h("p", { class: "muted", style: "margin:0" }, t("Ad-supported channels from the internet (Pluto TV, Samsung TV Plus, Plex, Roku Channel and others): reruns, movies, news, niche channels - no local stations. Add their playlist (M3U) and guide (XMLTV) links; they show up in Jellyfin's guide next to the antenna channels.")));
    }

    function addPlaylist(d) {
      const name = h("input", { placeholder: t("e.g. Pluto TV") }), m3u = h("input", { placeholder: "https://…/playlist.m3u8" }), xml = h("input", { placeholder: "https://…/epg.xml.gz" });
      const close = modal(t("Add free streaming channels"), h("div", { class: "form" },
        h("label", {}, t("Name"), name), h("label", {}, t("Playlist link (M3U)"), m3u), h("label", {}, t("Guide link (XMLTV, optional)"), xml),
        h("p", { class: "muted", style: "font-size:12px" }, t("Community-kept playlists for the free services exist; search for the service's name with \"m3u\". Channels come and go now and then. Paid TV services can't be added this way."))),
        [[t("Cancel"), null, ""], [t("Add"), async () => {
          await save(d, { playlists: [...d.playlists, { name: name.value.trim(), m3u: m3u.value.trim(), xmltv: xml.value.trim() }] }, "Added - now Set up Jellyfin");
          close();
        }, "primary"]]);
      name.focus();
    }

    async function save(d, change, ok) {
      await act(() => API.put("/api/livetv/settings", { jellyfin_url: d.jellyfin_url_own || "", playlists: d.playlists, wall: d.wall, ...change }), ok);
      draw();
    }

    // ---- connection to Jellyfin, wall display ----
    function settingsCard(d) {
      const J = d.jellyfin;
      const url = h("input", { value: d.jellyfin_url_own || "", placeholder: "http://127.0.0.1:8096" });
      const key = h("input", { type: "password", autocomplete: "off", placeholder: J.has_key ? t("(saved - leave empty to keep)") : "" });
      const wall = h("input", { type: "checkbox", checked: d.wall });
      return h("details", { class: "card" }, h("summary", {}, h("b", {}, t("Settings"))),
        h("div", { class: "form", style: "margin-top:10px" },
          h("label", {}, t("Jellyfin address"), url),
          h("label", {}, t("Jellyfin API key"), key),
          h("p", { class: "muted", style: "font-size:12px;margin:0" }, J.has_key && !J.own_key ? t("Using the key from the TV wall display.") : t("Jellyfin: Dashboard › API Keys › + (any name, e.g. Cairnstone NAS). The TV wall display's key works too.")),
          h("label", { class: "check" }, wall, t("Show recordings on the TV wall display")),
          h("div", {}, h("button", { class: "btn primary", onclick: async () => {
            await act(() => API.put("/api/livetv/settings", { jellyfin_url: url.value, jellyfin_key: key.value ? key.value : null, playlists: d.playlists, wall: wall.checked }), "Saved");
            draw();
          } }, t("Save")))));
    }

    draw();
  },
});
