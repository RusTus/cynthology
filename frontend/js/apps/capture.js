// Tape Capture (backend: capture.py + capworker.py): digitize VHS tapes through a USB capture stick plugged into the NAS.
WM.register("capture", {
  name: "Tape Capture", icon: "📼", color: "#b45309", w: 1000, h: 700,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let timer = null, picTimer = null, keepAlive = null, url = null, src = null, form = null;
    win.cleanup.push(() => { clearTimeout(timer); clearInterval(picTimer); clearInterval(keepAlive); if (url) URL.revokeObjectURL(url); });
    const dur = (s) => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`; };
    const img = h("img", { alt: "", class: "cap-pic" });
    const wait = h("div", { class: "cap-wait muted" }, t("Starting the picture…"));
    const pic = h("div", { class: "cap-frame" }, img, wait);
    const pills = h("div", { class: "cap-pills" });

    async function refreshPic() {
      if (!img.isConnected) return;
      try {
        const r = await fetch(`/api/capture/preview.jpg?${Date.now()}`, { headers: { Authorization: "Bearer " + API.token } });
        if (r.ok) { const u = URL.createObjectURL(await r.blob()); img.src = u; if (url) URL.revokeObjectURL(url); url = u; wait.remove(); }
      } catch { /* (next second) */ }
    }
    const preview = () => src && API.post("/api/capture/preview", src).catch(() => {});

    async function draw() {
      clearTimeout(timer);
      let d;
      try { d = await API.get("/api/capture"); } catch (e) { pane.replaceChildren(h("div", { class: "note warn" }, e.message)); return; }
      const st = d.status || {}, rec = st.state === "recording" || st.state === "finishing";
      timer = setTimeout(draw, rec ? 2000 : 4000);
      pills.replaceChildren(
        st.sound === true ? h("span", { class: "pill ok" }, "🔊 " + t("sound coming in")) : st.sound === false ? h("span", { class: "pill warn" }, "🔇 " + t("no sound")) : null,
        st.blank ? h("span", { class: "pill" }, t("blank screen")) : null);
      if (!d.devices.length) {
        clearInterval(picTimer); clearInterval(keepAlive); picTimer = keepAlive = null;
        return pane.replaceChildren(head(), h("div", { class: "card", style: "display:grid;gap:8px;max-width:720px" },
          h("b", {}, t("No capture stick found")),
          h("p", { style: "margin:0" }, t("Plug a USB video capture stick (the kind with yellow, red and white plugs) into the NAS, connect the VCR's video and audio outputs to it, then open this window again.")),
          h("p", { class: "muted", style: "margin:0" }, t("Most sticks work without installing anything. If yours doesn't show up, it may need a driver Linux doesn't have.")),
          d.ffmpeg ? null : h("div", { class: "note warn" }, t("ffmpeg isn't installed on this NAS."))),
          enhanceCard(d), historyCard(d));
      }
      if (!picTimer) { picTimer = setInterval(refreshPic, 1000); refreshPic(); }
      if (!src) src = { device: d.devices[0].device, standard: "NTSC", channel: null, deinterlace: true, trim_edges: true };
      if (!rec && !keepAlive) { preview(); keepAlive = setInterval(preview, 25000); }
      if (rec && keepAlive) { clearInterval(keepAlive); keepAlive = null; }
      const left = h("div", { style: "display:grid;gap:8px;align-content:start" }, pic, pills);
      const right = rec ? recordingCard(st) : (form = form || setupForm(d));
      pane.replaceChildren(head(), st.state === "done" && st.finished > Date.now() / 1000 - 3600 ? doneNote(st) : null,
        st.state === "failed" ? h("div", { class: "note warn" }, t("The recording failed"), ": ", h("span", { class: "mono" }, st.error || "")) : null,
        h("div", { class: "cap-grid" }, left, right), enhanceCard(d), historyCard(d));
    }

    const head = () => h("div", { class: "toolbar", style: "align-items:center" }, h("h2", { style: "margin:0;flex:1" }, "Tape Capture"));

    function doneNote(st) {
      return h("div", { class: "note" + (st.error ? " warn" : "") }, "✓ ", `${t("Finished")}: `, h("b", { translate: "no" }, st.title || ""), ` · ${dur(st.seconds)} · ${fmtBytes(st.size || 0)}`,
        st.why === "end of tape" ? ` · ${t("stopped at the end of the tape")}` : "",
        st.queued ? ` · ${t("it's ready to watch now; the cleaned-up version takes its place when it's done")}` : "",
        h("div", { class: "muted", translate: "no" }, (st.files || []).join(", ")), st.error ? h("div", {}, t(st.error)) : null);
    }

    function recordingCard(st) {
      return h("div", { class: "card", style: "display:grid;gap:10px;align-content:start" },
        h("div", { class: "cap-rec" }, h("span", { class: "cap-dot" }), st.state === "finishing" ? t("Finishing - making the MP4…") : t("Recording")),
        h("b", { translate: "no", style: "font-size:18px" }, st.title || ""),
        h("div", { class: "cap-time" }, dur(st.seconds)),
        h("div", { class: "muted" }, fmtBytes(st.size || 0)),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("You can close this window - the recording carries on. It stops by itself at the end of the tape (blue screen and no sound for 30 seconds).")),
        st.state === "recording" ? h("div", {}, h("button", { class: "btn danger", onclick: async (e) => {
          e.target.disabled = true; await act(() => API.post("/api/capture/stop"), "Stopping"); draw();
        } }, "■ " + t("Stop"))) : null);
    }

    function setupForm(d) {
      const dev = h("select", { onchange: () => { src.device = dev.value; restart(); } }, ...d.devices.map((x) => h("option", { value: x.device }, x.name + (x.audio ? "" : ` (${t("no sound input")})`))));
      const input = h("select", { onchange: () => { src.channel = input.value === "" ? null : +input.value; restart(); } },
        h("option", { value: "" }, t("Automatic")), h("option", { value: "0" }, t("Composite (yellow)")), h("option", { value: "1" }, t("S-Video")));
      const std = h("select", { onchange: () => { src.standard = std.value; restart(); } }, ...[["NTSC", "NTSC (USA, Canada, Japan)"], ["PAL", "PAL (Europe, Australia)"], ["SECAM", "SECAM"]].map(([v, l]) => h("option", { value: v }, t(l))));
      const title = h("input", { placeholder: t("e.g. Christmas 1994") });
      const share = h("select", {}, ...d.shares.map((s) => h("option", { value: s, selected: s === d.default_share }, s)));
      const folder = h("input", { value: "Home Videos" });
      const quality = h("select", {}, h("option", { value: "good" }, t("Good (about 1.5 GB an hour)")), h("option", { value: "best" }, t("Best (about 2.5 GB an hour)")), h("option", { value: "small" }, t("Smaller files (about 0.8 GB an hour)")));
      const auto = h("input", { type: "checkbox", checked: true }), split = h("input", { type: "checkbox" });
      const clean = h("input", { type: "checkbox", checked: true });
      const hours = h("select", {}, ...[2, 3, 4, 6, 8].map((n) => h("option", { value: n, selected: n === 6 }, `${n} ${t("hours")}`)));
      const restart = async () => { await API.post("/api/capture/preview", src).catch(() => {}); };
      return h("div", { class: "card form", style: "align-content:start" },
        d.devices.length > 1 ? h("label", {}, t("Capture stick"), dev) : h("div", { class: "muted", translate: "no" }, d.devices[0].name + (d.devices[0].audio ? "" : ` (${t("no sound input")})`)),
        h("div", { class: "cap-two" }, h("label", {}, t("Input"), input), h("label", {}, t("TV standard"), std)),
        h("label", {}, t("Title"), title),
        h("div", { class: "cap-two" }, h("label", {}, t("Save to"), share), h("label", {}, t("Folder"), folder)),
        h("label", {}, t("Quality"), quality),
        h("label", { class: "check" }, auto, t("Stop by itself at the end of the tape")),
        h("label", { class: "check" }, split, t("Split into separate files at blank gaps (several recordings on one tape)")),
        h("label", { class: "check", style: "align-items:flex-start" }, clean, h("span", {}, t("Clean up picture and sound afterwards"),
          h("div", { class: "muted", style: "font-size:12px" }, t("Smooth 60 frames a second, less noise, a steadier picture, less tape hiss. Runs in the background after the tape - you can record the next one meanwhile. The untouched recording is kept in an Originals folder.")))),
        h("label", {}, t("Stop after at most"), hours),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("Press play on the VCR when the picture looks right, then Record. Start a little before the part you want - the blank start is cut off.")),
        h("div", {}, h("button", { class: "btn primary", onclick: async (e) => {
          e.target.disabled = true;
          try {
            await act(() => API.post("/api/capture/record", { ...src, title: title.value, share: share.value, folder: folder.value, quality: quality.value,
              auto_stop: auto.checked, split: split.checked, max_hours: +hours.value, cleanup: clean.checked }), "Recording");
            form = null; draw();
          } catch { e.target.disabled = false; }
        } }, "● " + t("Record"))));
    }

    function enhanceCard(d) {
      const en = d.enhance || {}, cur = en.current, waiting = en.waiting || [], recent = (en.recent || []).filter((x) => x.finished > Date.now() / 1000 - 7 * 86400);
      if (!cur && !waiting.length && !recent.length) return null;
      const step = { looking: "Getting ready", steadying: "Steadying the picture", cleaning: "Cleaning up picture and sound" };
      const what = (x) => [x.smooth ? t("smooth motion") : null, x.steady ? t("steadier") : null, t("less noise and hiss")].filter(Boolean).join(" · ");
      return h("div", { class: "card", style: "display:grid;gap:8px" }, h("b", {}, t("Clean-up")),
        cur ? h("div", { style: "display:grid;gap:6px" },
          h("div", { class: "lt-row" }, h("b", { translate: "no", style: "flex:1" }, cur.title || ""),
            h("span", { class: "muted" }, `${t(step[cur.step] || "Cleaning up picture and sound")} · ${cur.progress || 0}%`),
            h("button", { class: "btn small", onclick: async () => {
              if (!confirm(t("Stop cleaning up this video? Nothing changes to it."))) return;
              await act(() => API.del("/api/capture/enhance/current"), "Stopped"); draw();
            } }, t("Stop"))),
          h("div", { class: "bar" }, h("div", { style: `width:${cur.progress || 0}%` }))) : null,
        ...waiting.map((x) => h("div", { class: "lt-row" }, h("span", { translate: "no", style: "flex:1" }, x.title),
          h("span", { class: "muted" }, t("waiting")),
          h("button", { class: "btn small", title: t("Take it off the list"), onclick: async () => { await act(() => API.del(`/api/capture/enhance/${x.id}`), "Removed"); draw(); } }, "✕"))),
        ...recent.map((x) => h("div", { class: "lt-row" }, h("span", { translate: "no", style: "flex:1" }, x.title),
          x.state === "done" ? h("span", { class: "muted" }, "✓ " + what(x)) :
            h("span", { class: "pill warn", title: x.error || "" }, x.state === "cancelled" ? t("stopped - unchanged") : t("couldn't be cleaned up - unchanged")))),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("The cleaned-up video takes the original's place; the original is kept, untouched, in an Originals folder next to it (Jellyfin doesn't list it twice). To clean up a video that's already on the NAS, right-click it in File Station.")));
    }

    function historyCard(d) {
      if (!d.history.length) return null;
      return h("div", { class: "card", style: "display:grid;gap:6px" }, h("b", {}, t("Recorded tapes")),
        ...d.history.map((x) => h("div", { class: "lt-row" }, h("b", { translate: "no", style: "flex:1" }, x.title),
          h("span", { class: "muted", translate: "no" }, `${x.folder} · ${(x.files || []).length > 1 ? `${x.files.length} ${t("parts")} · ` : ""}${dur(x.seconds)} · ${fmtBytes(x.size || 0)} · ${new Date(x.finished * 1000).toLocaleDateString()}`),
          x.error ? h("span", { class: "pill warn", title: x.error }, "MKV") : null)));
    }

    draw();
  },
});
