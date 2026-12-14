// Tape Capture (backend: capture.py + capworker.py): digitize VHS tapes through a USB capture stick plugged into the NAS.
// Subtitles: which language is spoken (or let Whisper work it out), and English ones as well. (Also File Station's Enhance.)
const SUB_LANGS = ["en", "de", "fr", "es", "it", "pt", "nl", "no", "sv", "da", "fi", "is", "pl", "cs", "sk", "hu", "ro", "bg", "el",
  "ru", "uk", "be", "sr", "hr", "sl", "lt", "lv", "et", "tr", "ar", "he", "fa", "hi", "ur", "bn", "ta", "vi", "th", "id", "ms", "tl",
  "zh", "ja", "ko", "sw", "af", "cy", "ga"];
function subtitlePicker() {
  let names;
  try { names = new Intl.DisplayNames([document.documentElement.lang || "en", "en"], { type: "language" }); } catch { names = null; }
  const name = (c) => (names && names.of(c)) || c;
  const lang = h("select", {}, h("option", { value: "" }, t("Automatic (it works it out)")),
    ...SUB_LANGS.map((c) => [c, name(c)]).sort((a, b) => a[1].localeCompare(b[1])).map(([c, n]) => h("option", { value: c }, n)));
  const english = h("input", { type: "checkbox" });
  const el = h("div", { style: "display:grid;gap:6px" },
    h("label", {}, t("Language spoken (for the subtitles)"), lang),
    h("label", { class: "check", style: "align-items:flex-start" }, english, h("span", {}, t("Also English subtitles"),
      h("div", { class: "muted", style: "font-size:12px" }, t("For a tape in another language: English subtitles as well, translated on the NAS. You pick which to show in Jellyfin or the player. Takes about twice as long.")))));
  return { el, value: () => ({ language: lang.value, english: english.checked }) };
}

WM.register("capture", {
  name: "Tape Capture", icon: "📼", color: "#b45309", w: 1000, h: 700,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let timer = null, picTimer = null, keepAlive = null, url = null, src = null, form = null, lastState = null, saidEl = null;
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
      // (someone typing a title or a search, or choosing in a list: don't pull the page out from under them)
      const ae = document.activeElement, typing = ae && pane.contains(ae) && ["INPUT", "SELECT", "TEXTAREA"].includes(ae.tagName);
      if (typing && st.state === lastState) return;
      lastState = st.state;
      // (and if it does have to redraw, the search box is the same box: put the cursor back where it was)
      if (typing) { const sel = [ae.selectionStart, ae.selectionEnd]; queueMicrotask(() => { if (ae.isConnected) { ae.focus(); try { ae.setSelectionRange(...sel); } catch { /* (a list) */ } } }); }
      if (!d.devices.length) {
        clearInterval(picTimer); clearInterval(keepAlive); picTimer = keepAlive = null;
        return pane.replaceChildren(head(), h("div", { class: "card", style: "display:grid;gap:8px;max-width:720px" },
          h("b", {}, t("No capture stick found")),
          h("p", { style: "margin:0" }, t("Plug a USB video capture stick (the kind with yellow, red and white plugs) into the NAS, connect the VCR's video and audio outputs to it, then open this window again.")),
          h("p", { class: "muted", style: "margin:0" }, t("Most sticks work without installing anything. If yours doesn't show up, it may need a driver Linux doesn't have.")),
          d.ffmpeg ? null : h("div", { class: "note warn" }, t("ffmpeg isn't installed on this NAS."))),
          enhanceCard(d), saidCard(d), historyCard(d));
      }
      if (!picTimer) { picTimer = setInterval(refreshPic, 1000); refreshPic(); }
      if (!src) src = { device: d.devices[0].device, standard: "NTSC", channel: null, deinterlace: true, trim_edges: true };
      if (!rec && !keepAlive) { preview(); keepAlive = setInterval(preview, 25000); }
      if (rec && keepAlive) { clearInterval(keepAlive); keepAlive = null; }
      const left = h("div", { style: "display:grid;gap:8px;align-content:start" }, pic, pills);
      const right = rec ? recordingCard(st) : (form = form || setupForm(d));
      pane.replaceChildren(head(), st.state === "done" && st.finished > Date.now() / 1000 - 3600 ? doneNote(st) : null,
        st.state === "failed" ? h("div", { class: "note warn" }, t("The recording failed"), ": ", h("span", { class: "mono" }, st.error || "")) : null,
        h("div", { class: "cap-grid" }, left, right), enhanceCard(d), saidCard(d), historyCard(d));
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
      const subs = subtitlePicker();
      subs.el.style.marginLeft = "26px";
      clean.addEventListener("change", () => { subs.el.style.display = clean.checked ? "grid" : "none"; });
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
          h("div", { class: "muted", style: "font-size:12px" }, t("Smooth 60 frames a second, less noise, a steadier picture, less tape hiss, and a chapter at every scene. Runs in the background after the tape - you can record the next one meanwhile. The untouched recording is kept in an Originals folder.")))),
        d.speech ? subs.el : null,
        h("label", {}, t("Stop after at most"), hours),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("Press play on the VCR when the picture looks right, then Record. Start a little before the part you want - the blank start is cut off.")),
        h("div", {}, h("button", { class: "btn primary", onclick: async (e) => {
          e.target.disabled = true;
          try {
            await act(() => API.post("/api/capture/record", { ...src, title: title.value, share: share.value, folder: folder.value, quality: quality.value,
              auto_stop: auto.checked, split: split.checked, max_hours: +hours.value, cleanup: clean.checked, ...subs.value() }), "Recording");
            form = null; draw();
          } catch { e.target.disabled = false; }
        } }, "● " + t("Record"))));
    }

    function enhanceCard(d) {
      const en = d.enhance || {}, cur = en.current, waiting = en.waiting || [], recent = (en.recent || []).filter((x) => x.finished > Date.now() / 1000 - 7 * 86400);
      if (!cur && !waiting.length && !recent.length) return null;
      const step = { looking: "Getting ready", steadying: "Steadying the picture", scenes: "Finding the scenes", cleaning: "Cleaning up picture and sound",
        subtitles: "Writing down what was said (subtitles)", english: "Making the English subtitles" };
      const what = (x) => x.subs_only ? [t("subtitles only"), x.subs_en ? t("English subtitles") : null].filter(Boolean).join(" · ") : [x.smooth ? t("smooth motion") : null, x.steady ? t("steadier") : null, t("less noise and hiss"),
        x.chapters ? `${x.chapters} ${t("scenes")}` : null, x.said ? t("subtitles") : null, x.subs_en ? t("English subtitles") : null].filter(Boolean).join(" · ");
      return h("div", { class: "card", style: "display:grid;gap:8px" },
        h("div", { style: "display:flex;align-items:center;gap:8px" }, h("b", { style: "flex:1" }, t("Clean-up")),
          recent.length ? h("button", { class: "btn small", onclick: async () => {
            if (!confirm(t("Clear the list? Everything on it also leaves Search what was said. The videos and their subtitles stay as they are."))) return;
            await act(() => API.del("/api/capture/enhance/history"), t("Cleared")); draw(); } }, t("Clear list")) : null),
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
        ...recent.flatMap((x) => [h("div", { class: "lt-row" }, h("span", { translate: "no", style: "flex:1" }, x.title),
          x.state === "done" ? h("span", { class: "muted" }, "✓ " + what(x)) :
            h("span", { class: "pill warn", title: x.error || "" }, x.state === "cancelled" ? t("stopped - unchanged") : x.subs_only ? t("no subtitles - unchanged") : t("couldn't be cleaned up - unchanged")),
          x.nosearch ? h("span", { class: "muted", style: "font-size:12px", title: t("Not in Search what was said") }, "🚫🔍") : null,
          x.state === "done" && x.path ? shareBtn(x.path, x.title) : null,
          // (off the list and out of the search - the video and its subtitles stay)
          x.finished ? h("button", { class: "btn small", title: t("Forget it: off this list and out of Search what was said (the video and its subtitles stay)"), onclick: async () => {
            await act(() => API.del(`/api/capture/enhance/history/${x.finished}`), t("Forgotten")); draw(); } }, "✕") : null),
          // (why it failed, in full - ffmpeg's own words)
          x.state === "failed" && x.error ? h("pre", { class: "cap-err", translate: "no" }, x.error) : null,
          // (cleaned up, but no subtitles: say why - no talking in it, or Speech to text didn't answer)
          x.state === "done" && !x.said && x.subs_error ? h("div", { class: "muted", style: "font-size:12px;margin:-4px 0 4px" }, t("No subtitles") + ": " + x.subs_error) : null]),
        d.speech ? speechLine(d.speech_state || {}) : h("div", { class: "note", style: "display:flex;gap:10px;align-items:center" },
          h("span", { style: "flex:1" }, t("Want subtitles too, so you can search what was said? Add the free Speech to text (Whisper) app - Package Center > Containers. It runs on the NAS - nothing is sent anywhere. Videos cleaned up after that get subtitles.")),
          h("button", { class: "btn small", onclick: () => WM.open("appcenter", { view: "containers", q: "whisper" }) }, t("Get Speech to text"))),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("A recorded tape: the cleaned-up video takes its place and the untouched recording is kept in an Originals folder (Jellyfin doesn't list it twice). A video already on the NAS (right-click it in File Station > Enhance): it stays as it is, and the cleaned-up one is saved next to it as \"... (enhanced).mp4\", with its subtitles (.srt).")));
    }

    function speechLine(sp) {
      if (sp.offline) return h("div", { class: "muted", style: "font-size:12px" }, "🔒 " + t("Speech to text is ready and works offline - it never goes on the internet; nothing leaves the NAS."),
        sp.model ? h("div", { style: "margin-top:2px" }, t("Model") + ": ", h("b", { translate: "no" }, sp.model),
          sp.model_stored ? " - " + t("stored on the NAS ✓") : h("span", { class: "pill warn", style: "margin-left:6px" }, t("not found on the NAS")),
          " · " + (sp.gpu ? t("runs on the graphics card") : t("runs on the processor"))) : null);
      return h("div", { class: sp.error ? "note warn" : "muted", style: "font-size:12px" },
        "⏳ " + t("Speech to text is getting its model - this needs the internet once (a few minutes). After that it's switched to offline for good."),
        sp.error ? h("div", { class: "mono", style: "margin-top:4px" }, `${t("Trying again in a few minutes")}: ${sp.error}`) : null);
    }

    function shareBtn(path, title) {
      return h("button", { class: "btn small", title: t("Share with family"), onclick: () => familyShare(path, title) }, "🔗 " + t("Share"));
    }

    async function familyShare(path, title) {
      let days = 0;
      const close = modal(`${t("Share with family")}: ${title}`, h("div", { class: "form", style: "max-width:460px" },
        h("p", { style: "margin:0" }, t("Makes a link anyone can open in a web browser to watch this video - with its subtitles and scenes - or download it. No account needed.")),
        h("label", {}, t("Link expires"), h("select", { onchange: (e) => (days = +e.target.value) },
          [[0, "never"], [365, "after a year"], [90, "after 90 days"], [30, "after 30 days"]].map(([v, l]) => h("option", { value: v }, t(l)))))),
      [["Cancel", null, ""], [t("Create link"), async () => {
        const link = await act(() => API.post("/api/sharelinks", { path, expires_days: days, password: "", max_downloads: 0 }));
        const a = await API.get("/api/sharelinks/addresses").catch(() => ({ names: [] }));
        const base = a.preferred || location.origin;
        close();
        const url = h("input", { readonly: true, value: base + link.url, style: "width:100%", onfocus: (e) => e.target.select() });
        const local = /:\/\/(192\.168\.|10\.|172\.|localhost)/.test(base);
        modal(`${t("Link for")} ${title}`, h("div", { class: "form", style: "max-width:520px" }, url,
          h("div", {}, h("button", { class: "btn primary", onclick: async () => {
            try { await navigator.clipboard.writeText(url.value); toast(t("Link copied")); } catch { url.select(); document.execCommand("copy"); toast(t("Link copied")); }
          } }, t("Copy link"))),
          h("div", { class: "muted", style: "font-size:12px" }, local
            ? t("This address only works in your home network. For family elsewhere, set up External Access (DDNS + Let's Encrypt) first.")
            : t("Send it by text or email. You can switch it off any time in File Station > Shared links."))));
      }, "primary"]]);
    }

    let saidRes = null;
    function saidCard(d) {
      const recent = (d.enhance || {}).recent || [];
      if (!d.speech && !recent.some((x) => x.said)) return null;
      if (saidEl) return saidEl;
      const out = h("div", { style: "display:grid;gap:4px" });
      const paint = () => out.replaceChildren(...(saidRes === null ? [] : !saidRes.length ? [h("div", { class: "muted" }, t("Nothing found."))] :
        saidRes.map((r) => h("a", { href: "#", class: "lt-row", style: "text-decoration:none;color:inherit", onclick: (e) => {
          e.preventDefault();
          if (r.path) openViewer([{ name: r.path.split("/").pop(), path: r.path, t: r.t }], 0);
        } }, h("b", { translate: "no", style: "min-width:160px" }, r.title), h("span", { class: "muted mono" }, dur(r.t)), h("span", { style: "flex:1" }, `“${r.text}”`)))));
      const q = h("input", { placeholder: t("e.g. fishing trip"), style: "flex:1" });
      const go = async () => { const v = q.value.trim(); if (!v) { saidRes = null; return paint(); } saidRes = (await API.get(`/api/capture/said?q=${encodeURIComponent(v)}`)).results; paint(); };
      q.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
      paint();
      return saidEl = h("div", { class: "card", style: "display:grid;gap:8px" }, h("b", {}, t("Search what was said")),
        h("div", { style: "display:flex;gap:8px" }, q, h("button", { class: "btn", onclick: go }, t("Search"))), out);
    }

    function historyCard(d) {
      if (!d.history.length) return null;
      return h("div", { class: "card", style: "display:grid;gap:6px" }, h("b", {}, t("Recorded tapes")),
        ...d.history.map((x) => h("div", { class: "lt-row" }, h("b", { translate: "no", style: "flex:1" }, x.title),
          h("span", { class: "muted", translate: "no" }, `${x.folder} · ${(x.files || []).length > 1 ? `${x.files.length} ${t("parts")} · ` : ""}${dur(x.seconds)} · ${fmtBytes(x.size || 0)} · ${new Date(x.finished * 1000).toLocaleDateString()}`),
          x.error ? h("span", { class: "pill warn", title: x.error }, "MKV") : null,
          x.share_dir && (x.files || []).length === 1 && !x.error ? shareBtn(`${x.share_dir}/${x.files[0]}`, x.title) : null)));
    }

    draw();
  },
});
