// Surveillance (backend: surveillance.py - IP cameras recorded by ffmpeg into the "surveillance" shared folder).
WM.register("surveillance", {
  name: "Surveillance", icon: "📹", color: "#ef4444", w: 1040, h: 700,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let timer = null;
    const urls = [];
    win.cleanup.push(() => { clearTimeout(timer); urls.forEach((u) => URL.revokeObjectURL(u)); });

    async function draw() {
      clearTimeout(timer);
      const d = await API.get("/api/surveillance");
      const tiles = d.cameras.map((c) => {
        const img = h("img", { alt: "", style: "width:100%;aspect-ratio:16/9;object-fit:cover;background:#000;border-radius:8px;display:block;color:transparent" });
        const wait = h("div", { class: "muted", style: "position:absolute;inset:0;display:grid;place-items:center;font-size:12px" }, t("Waiting for the picture…"));
        const frame = h("div", { style: "position:relative" }, img, wait);
        const refresh = async () => {
          if (!frame.isConnected) return;
          try {
            const r = await fetch(`/api/surveillance/cameras/${c.id}/live.jpg?${Date.now()}`, { headers: { Authorization: "Bearer " + API.token } });
            if (r.ok) { const u = URL.createObjectURL(await r.blob()); const old = img.src; img.src = u; urls.push(u); wait.remove(); if (old.startsWith("blob:")) URL.revokeObjectURL(old); }
          } catch { /* (next time) */ }
          setTimeout(refresh, 2000);
        };
        if (c.enabled) refresh();
        const [cls, label] = !c.enabled ? ["", "Off"] : c.recording ? ["ok", "Recording"] : c.running ? ["warn", "Connecting…"] : ["bad", "Not recording"];
        return h("div", { class: "card", style: "display:grid;gap:8px" },
          c.enabled ? frame : h("div", { style: "aspect-ratio:16/9;background:var(--panel-2);border-radius:8px;display:grid;place-items:center" }, t("Off")),
          h("div", { style: "display:flex;gap:8px;align-items:center" }, h("b", { translate: "no", style: "flex:1" }, c.name), h("span", { class: "pill " + cls }, t(label))),
          h("div", { class: "muted", style: "font-size:12px" }, `${fmtBytes(c.size)} · ${t("keep")} ${c.keep_days} ${t("days")}` + (c.max_gb ? ` / ${c.max_gb} GB` : "")),
          h("div", { class: "toolbar", style: "margin:0" },
            h("button", { class: "btn", onclick: () => playback(c) }, t("Recordings")),
            h("button", { class: "btn", onclick: () => camForm(c) }, t("Edit")),
            h("button", { class: "btn danger", onclick: async () => {
              if (!confirm(`${t("Remove camera")} ${c.name}?`)) return;
              const del = confirm(t("Also delete its recordings? (OK = delete, Cancel = keep them in the surveillance folder)"));
              await act(() => API.del(`/api/surveillance/cameras/${c.id}?delete_recordings=${del}`), "Removed"); draw();
            } }, t("Remove"))));
      });
      pane.replaceChildren(h("h2", {}, "Surveillance"),
        h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: () => camForm(null) }, t("Add a camera")),
          d.share ? h("span", { class: "muted" }, `${t("Recordings")}: /${d.share}`) : null),
        tiles.length ? h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px" }, tiles)
          : h("p", { class: "muted" }, t("No cameras yet. Add an IP camera by its stream address (RTSP) - it records around the clock into the 'surveillance' shared folder, which only administrators can open.")));
      timer = setTimeout(draw, 60000);
    }

    function camForm(c) {
      const f = c ? { url: c.url, enabled: c.enabled, keep_days: c.keep_days, max_gb: c.max_gb } : { name: "", url: "", enabled: true, keep_days: 14, max_gb: 0 };
      const info = h("div", { class: "muted", style: "font-size:12px" });
      const form = h("div", { class: "form" },
        c ? null : h("label", {}, t("Name"), h("input", { maxlength: 40, placeholder: t("Front door"), oninput: (e) => (f.name = e.target.value.trim()) })),
        h("label", {}, t("Stream address"), h("input", { class: "mono", value: f.url, placeholder: "rtsp://admin:password@192.168.1.20:554/stream1", oninput: (e) => (f.url = e.target.value.trim()) })),
        h("p", { class: "muted", style: "font-size:12px" }, t("Find it in the camera's manual or settings (often called RTSP URL). H.264 plays in every browser.")),
        h("div", {}, h("button", { class: "btn", type: "button", onclick: async () => {
          info.textContent = t("Trying…");
          try {
            const r = await API.post("/api/surveillance/test", { name: c?.name || f.name || "test", url: f.url });
            info.textContent = `✓ ${r.codec} ${r.width}×${r.height}` + (r.note ? ` - ${t(r.note)}` : "");
          } catch (e) { info.textContent = "✗ " + e.message; }
        } }, t("Test")), " ", info),
        h("div", { style: "display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px" },
          h("label", {}, t("Keep recordings (days)"), h("input", { type: "number", min: 1, value: f.keep_days, oninput: (e) => (f.keep_days = +e.target.value) })),
          h("label", {}, t("At most (GB, 0 = no limit)"), h("input", { type: "number", min: 0, value: f.max_gb, oninput: (e) => (f.max_gb = +e.target.value) }))),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), t("Record")));
      const close = modal(c ? `${t("Edit")} ${c.name}` : t("Add a camera"), form, [["Cancel", null], ["Save", async () => {
        try {
          await act(() => c ? API.put(`/api/surveillance/cameras/${c.id}`, f) : API.post("/api/surveillance/cameras", f), "Saved");
          close(); draw();
        } catch { /* (shown) */ }
      }, "primary"]]);
    }

    async function playback(c) {
      const days = await API.get(`/api/surveillance/cameras/${c.id}/recordings`);
      const video = h("video", { controls: true, style: "width:100%;max-height:420px;background:#000;border-radius:8px" });
      const list = h("div", { style: "display:flex;flex-wrap:wrap;gap:6px;max-height:140px;overflow:auto" });
      const showDay = async (day) => {
        const recs = await API.get(`/api/surveillance/cameras/${c.id}/recordings?day=${day}`);
        list.replaceChildren(...recs.map((r) => h("button", { class: "btn", onclick: async () => {
          const s = await API.post("/api/preview/stream", { path: r.path });
          video.src = s.url; video.play().catch(() => {});
        } }, r.time.slice(0, 5))));
        if (!recs.length) list.append(h("span", { class: "muted" }, t("No recordings this day.")));
      };
      const daySel = h("select", { onchange: (e) => showDay(e.target.value) }, days.map((d) => h("option", { value: d }, d)));
      if (days.length) showDay(days[0]);
      modal(`${c.name}: ${t("recordings")}`, h("div", { style: "display:grid;gap:10px;min-width:min(760px,80vw)" },
        days.length ? h("label", {}, t("Day"), " ", daySel) : h("p", { class: "muted" }, t("No recordings yet.")), video, list,
        h("p", { class: "muted", style: "font-size:12px" }, t("5-minute files; also in File Station under /surveillance, to download or keep."))));
    }

    draw();
  },
});
