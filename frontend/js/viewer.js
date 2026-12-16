// File viewer: photos (swipe / arrow keys), video and music, PDF (Debian's pdf.js, served by
// the NAS itself), and text files with editing. Used by File Station.
const PREVIEW_KIND = (() => {
  const m = {};
  "jpg jpeg png gif webp bmp tif tiff heic heif avif".split(" ").forEach((e) => (m[e] = "image"));
  "mp4 m4v mov mkv webm avi wmv mpg mpeg 3gp ts mts m2ts".split(" ").forEach((e) => (m[e] = "video"));
  "mp3 m4a aac flac ogg oga opus wav".split(" ").forEach((e) => (m[e] = "audio"));
  m.pdf = "pdf";
  m.eml = "email";
  "txt md log csv json xml yml yaml ini conf cfg sh py js css html htm srt nfo toml env sql c h cpp java go rs".split(" ").forEach((e) => (m[e] = "text"));
  return m;
})();
const previewKind = (name) => PREVIEW_KIND[(name.split(".").pop() || "").toLowerCase()] || null;
const THUMBABLE = new Set(["image", "video", "pdf"]);

// authenticated fetch -> object URL (cached per path+size for this page)
const _thumbCache = new Map();
const _thumbQueue = [];
let _thumbBusy = 0;
function thumbUrl(path, size = 256) {
  const key = size + "|" + path;
  if (_thumbCache.has(key)) return _thumbCache.get(key);
  const p = new Promise((resolve) => {
    _thumbQueue.push(async () => {
      try {
        const r = await fetch(`/api/preview/thumb?size=${size}&path=${encodeURIComponent(path)}`, { headers: { Authorization: `Bearer ${API.token}` } });
        resolve(r.ok ? URL.createObjectURL(await r.blob()) : null);
      } catch { resolve(null); }
    });
    _pumpThumbs();
  });
  _thumbCache.set(key, p);
  return p;
}
function _pumpThumbs() {
  while (_thumbBusy < 4 && _thumbQueue.length) {
    const job = _thumbQueue.shift();
    _thumbBusy++;
    job().finally(() => { _thumbBusy--; _pumpThumbs(); });
  }
}
// show a thumbnail in `el` once it scrolls into view
const _thumbObserver = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
  for (const e of entries) {
    if (!e.isIntersecting) continue;
    _thumbObserver.unobserve(e.target);
    const el = e.target;
    thumbUrl(el.dataset.thumb, 256).then((u) => {
      if (!u) return;
      el.replaceChildren(h("img", { src: u, alt: "", class: "fs-thumb", loading: "lazy", draggable: "false" }));
    });
  }
}, { rootMargin: "200px" }) : null;
function lazyThumb(path, fallback) {
  const box = h("div", { class: "fs-thumb-box", "data-thumb": path }, fallback);
  if (_thumbObserver) _thumbObserver.observe(box);
  return box;
}

// items: [{ name, path, size, writable }], index: which to show first
function openViewer(items, index) {
  let i = index;
  const stage = h("div", { class: "viewer-stage" });
  const title = h("div", { class: "viewer-title", translate: "no" });
  const count = h("span", { class: "viewer-count" });
  const prevB = h("button", { class: "viewer-nav prev", title: "Previous", onclick: (e) => { e.stopPropagation(); go(-1); } }, "‹");
  const nextB = h("button", { class: "viewer-nav next", title: "Next", onclick: (e) => { e.stopPropagation(); go(1); } }, "›");
  const dl = h("button", { class: "btn", onclick: () => download(items[i]) }, "Download");
  const fun = h("button", { class: "btn hidden", title: t("Change it by saying what to do - on this NAS"), onclick: () => photoFunDialog(items[i].path, items[i].name) }, "✨ " + t("Have fun"));
  const wrap = h("div", { class: "viewer", tabindex: 0 },
    h("div", { class: "viewer-bar" }, title, count, h("span", { style: "flex:1" }), fun, dl,
      h("button", { class: "btn", title: "Close (Esc)", onclick: () => close() }, "✕")),
    stage, prevB, nextB);
  let cleanup = [], step = null;           // step: a video's one-frame-back/forward, while one is showing
  const close = () => { cleanup.forEach((f) => f()); wrap.remove(); document.removeEventListener("keydown", key); };
  const key = (e) => {
    if (e.target.tagName === "TEXTAREA") { if (e.key === "Escape") close(); return; }
    if (e.key === "Escape") close();
    else if (step && (e.key === "," || e.key === ".")) step(e.key === "," ? -1 : 1);
    else if (e.key === "ArrowLeft") go(-1);
    else if (e.key === "ArrowRight") go(1);
  };
  document.addEventListener("keydown", key);
  // swipe on phones
  let sx = null;
  stage.addEventListener("pointerdown", (e) => { if (e.pointerType === "touch") sx = e.clientX; });
  stage.addEventListener("pointerup", (e) => {
    if (sx == null) return;
    const dx = e.clientX - sx; sx = null;
    if (Math.abs(dx) > 60) go(dx < 0 ? 1 : -1);
  });
  async function download(it) {
    const r = await API.post("/api/files/ticket", { path: it.path });
    const a = h("a", { href: r.url, download: "" }); document.body.append(a); a.click(); a.remove();
  }
  function go(d) {
    const n = i + d;
    if (n < 0 || n >= items.length) return;
    i = n; show();
  }
  async function show() {
    cleanup.forEach((f) => f()); cleanup = [];
    const it = items[i];
    title.textContent = it.name;
    fun.classList.toggle("hidden", !(typeof FUN_EXT !== "undefined" && FUN_EXT.test(it.name) && it.writable !== false));
    count.textContent = items.length > 1 ? `${i + 1} / ${items.length}` : "";
    prevB.style.visibility = i > 0 ? "visible" : "hidden";
    nextB.style.visibility = i < items.length - 1 ? "visible" : "hidden";
    const kind = previewKind(it.name);
    stage.replaceChildren(h("div", { class: "muted" }, t("Loading…")));
    try {
      if (kind === "image") {
        const u = await thumbUrl(it.path, 1600);
        if (items[i] !== it) return;
        stage.replaceChildren(u ? h("img", { src: u, class: "viewer-img", alt: it.name, draggable: "false" }) : noPreview(it));
        // preload neighbours so swiping feels instant
        [items[i + 1], items[i - 1]].forEach((n) => n && previewKind(n.name) === "image" && thumbUrl(n.path, 1600));
      } else if (kind === "video" || kind === "audio") {
        const { url, subs, subs_en, tc, transcode, duration, fps } = await API.post("/api/preview/stream", { path: it.path });
        if (items[i] !== it) return;
        const tracks = () => [subs && kind === "video" ? h("track", { kind: "subtitles", src: subs, default: true, label: t("Subtitles") }) : null,
          subs_en && kind === "video" ? h("track", { kind: "subtitles", src: subs_en, srclang: "en", label: "English" }) : null];
        // 📷: that moment, full size, saved as a picture next to the video (by the NAS, from the file itself)
        const shot = async (at, btn) => {
          btn.disabled = true;
          try { const r = await API.post("/api/preview/frame", { path: it.path, t: Math.max(0, at) }); toast(`📷 ${t("Saved next to the video")}: ${r.name}`); document.dispatchEvent(new CustomEvent("photofun-done", { detail: { result: r.path } })); }
          catch (e) { toast(e.message); } finally { btn.disabled = false; }
        };
        const shotBtn = (now) => { const b = h("button", { class: "btn small", title: t("Save this moment as a picture, next to the video") }, "📷 " + t("Screenshot")); b.onclick = () => shot(now(), b); return b; };
        const direct = () => {
          const el = h(kind, { src: url, controls: true, autoplay: true, class: "viewer-media", playsinline: true }, ...tracks());
          if (kind === "video") {
            const f = 1 / (fps || 30);
            step = (d) => { el.pause(); el.currentTime = Math.max(0, Math.min(el.duration || 1e9, el.currentTime + d * f)); };
            const tools = h("div", { class: "viewer-tc-controls", style: "justify-content:center" },
              h("button", { class: "btn small", title: t("One frame back") + " (,)", onclick: () => step(-1) }, "◀ " + t("Frame")),
              h("button", { class: "btn small", title: t("One frame forward") + " (.)", onclick: () => step(1) }, t("Frame") + " ▶"),
              shotBtn(() => el.currentTime));
            stage.replaceChildren(h("div", { class: "viewer-tc-wrap" }, el, tools));
            cleanup.push(() => { step = null; });
          } else stage.replaceChildren(el);
          if (it.t) el.addEventListener("loadedmetadata", () => { el.currentTime = it.t; }, { once: true });  // (a search result: that moment)
          // (the browser couldn't play it after all: let the NAS convert it)
          el.addEventListener("error", () => tc ? converted() : stage.replaceChildren(noPreview(it, "Your browser can't play this format. Download it and use a player like VLC.")));
          cleanup.push(() => { el.pause(); el.removeAttribute("src"); el.load(); });
        };
        // AVI, WMV, MPEG-2...: the NAS converts it while it plays. The player can't seek in such a stream, so
        // our own position bar asks the NAS to start again from there.
        const converted = () => {
          let offset = Math.max(0, it.t || 0), dragging = false;
          const el = h(kind, { controls: true, autoplay: true, class: "viewer-media viewer-tc", playsinline: true }, ...tracks());
          const fmt = (s) => { s = Math.max(0, Math.floor(s)); const hh = Math.floor(s / 3600), mm = Math.floor(s / 60) % 60, ss = String(s % 60).padStart(2, "0"); return hh ? `${hh}:${String(mm).padStart(2, "0")}:${ss}` : `${mm}:${ss}`; };
          const pos = h("span", { class: "viewer-tc-time" }, "0:00");
          const bar = h("input", { type: "range", min: 0, max: duration || 0, step: 1, value: offset, class: "viewer-tc-bar", disabled: !duration });
          const play = (t0) => { offset = t0; el.src = `${tc}?t=${Math.floor(t0)}`; el.play().catch(() => {}); };
          el.addEventListener("timeupdate", () => {
            const now = offset + el.currentTime;
            if (!dragging) bar.value = now;
            pos.textContent = fmt(now) + (duration ? " / " + fmt(duration) : "");
          });
          bar.addEventListener("input", () => { dragging = true; pos.textContent = fmt(+bar.value) + (duration ? " / " + fmt(duration) : ""); });
          bar.addEventListener("change", () => { dragging = false; play(+bar.value); });
          el.addEventListener("error", () => stage.replaceChildren(noPreview(it, "This file couldn't be played. Download it and use a player like VLC.")));
          stage.replaceChildren(h("div", { class: "viewer-tc-wrap" }, el,
            h("div", { class: "viewer-tc-controls" }, bar, pos, kind === "video" ? shotBtn(() => offset + el.currentTime) : null),
            h("div", { class: "muted viewer-tc-note" }, t("Converted on the NAS while it plays - drag the bar above to jump."))));
          play(offset);
          cleanup.push(() => { el.pause(); el.removeAttribute("src"); el.load(); });
        };
        transcode ? converted() : direct();
      } else if (kind === "pdf") {
        await showPdf(it);
      } else if (kind === "text") {
        await showText(it);
      } else if (kind === "email") {
        await showEml(it);
      } else {
        stage.replaceChildren(noPreview(it));
      }
    } catch (e) {
      stage.replaceChildren(noPreview(it, e.message));
    }
  }
  function noPreview(it, why) {
    return h("div", { class: "viewer-none" }, h("div", { style: "font-size:48px" }, "📄"), h("div", { translate: "no" }, it.name),
      h("div", { class: "muted" }, why || t("No preview for this kind of file.")),
      h("button", { class: "btn primary", onclick: () => download(it) }, "Download"));
  }
  async function showPdf(it) {
    if (!window.pdfjsLib) {
      await new Promise((ok, fail) => { const s = h("script", { src: "/vendor/pdfjs/build/pdf.js" }); s.onload = ok; s.onerror = () => fail(new Error(t("The PDF viewer isn't installed - update Cairnstone NAS."))); document.head.append(s); });
      pdfjsLib.GlobalWorkerOptions.workerSrc = "/vendor/pdfjs/build/pdf.worker.js";
    }
    const { url } = await API.post("/api/preview/stream", { path: it.path });
    // (scripts inside the PDF never run: pdf.js only draws it)
    const doc = await pdfjsLib.getDocument({ url, isEvalSupported: false, enableScripting: false }).promise;
    const pages = h("div", { class: "viewer-pdf" });
    stage.replaceChildren(pages);
    const width = Math.min(stage.clientWidth - 24, 1000);
    for (let n = 1; n <= Math.min(doc.numPages, 200); n++) {
      if (items[i] !== it) return;
      const page = await doc.getPage(n);
      const vp0 = page.getViewport({ scale: 1 });
      const scale = (width / vp0.width) * (devicePixelRatio || 1);
      const vp = page.getViewport({ scale });
      const cv = h("canvas", { width: vp.width, height: vp.height, style: `width:${width}px` });
      pages.append(cv);
      await page.render({ canvasContext: cv.getContext("2d"), viewport: vp }).promise;
    }
    if (doc.numPages > 200) pages.append(h("div", { class: "muted" }, t("Only the first 200 pages are shown - download the file for the rest.")));
    cleanup.push(() => doc.destroy());
  }
  // an email message: headers, the message (HTML in a sandboxed frame: no scripts; remote pictures only when asked),
  // attachments to download
  async function showEml(it) {
    const m = await API.get(`/api/preview/eml?path=${encodeURIComponent(it.path)}`);
    if (items[i] !== it) return;
    let remote = false;
    const frameBox = h("div", { class: "eml-body" });
    const draw = () => {
      if (m.html) {
        const csp = `default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:${remote ? " https: http:" : ""}`;
        const doc = `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${csp}">` +
          `<style>body{font-family:system-ui,sans-serif;margin:12px;color:#111;background:#fff;word-wrap:break-word}img{max-width:100%;height:auto}</style></head><body>${m.html}</body></html>`;
        // (sandbox without allow-scripts / allow-same-origin: nothing in the message runs or reaches the NAS)
        frameBox.replaceChildren(h("iframe", { sandbox: "allow-popups allow-popups-to-escape-sandbox", referrerpolicy: "no-referrer", srcdoc: doc, class: "eml-frame" }));
        // (links: the NAS rebuilt the HTML - every link has target=_blank rel="noopener noreferrer", nothing else gets through)
      } else {
        frameBox.replaceChildren(h("pre", { class: "eml-text" }, m.text || t("(no text)")));
      }
    };
    const hasRemote = /\bsrc\s*=\s*["']?https?:/i.test(m.html || "");
    const head = (k, v) => v ? h("div", { class: "eml-h" }, h("span", { class: "muted" }, t(k) + ": "), h("span", { translate: "no" }, v)) : null;
    const save = async (a) => {
      const r = await fetch(`/api/preview/eml-part?path=${encodeURIComponent(it.path)}&index=${a.index}`, { headers: { Authorization: `Bearer ${API.token}` } });
      if (!r.ok) return toast(t("Couldn't download it"));
      const u = URL.createObjectURL(await r.blob());
      const el = h("a", { href: u, download: a.name }); document.body.append(el); el.click(); el.remove();
      setTimeout(() => URL.revokeObjectURL(u), 10000);
    };
    const atts = m.attachments.filter((a) => !a.inline);
    const imgBtn = hasRemote ? h("button", { class: "btn", onclick: () => { remote = true; imgBtn.remove(); draw(); } }, t("Show images from the internet")) : null;
    stage.replaceChildren(h("div", { class: "eml" },
      h("div", { class: "eml-head" },
        h("div", { class: "eml-subject", translate: "no" }, m.subject || t("(no subject)")),
        head("From", m.from), head("To", m.to), head("Cc", m.cc), head("Date", m.date ? new Date(m.date).toLocaleString() : ""),
        atts.length ? h("div", { class: "eml-atts" }, atts.map((a) => h("button", { class: "btn", title: a.type, onclick: () => save(a) },
          `📎 ${a.name} (${fmtBytes(a.size)})`))) : null,
        imgBtn ? h("div", { class: "muted", style: "font-size:12px;display:flex;gap:8px;align-items:center" },
          t("Pictures from the internet are blocked (they can tell the sender you opened it)."), imgBtn) : null),
      frameBox));
    draw();
  }
  async function showText(it) {
    const d = await API.get(`/api/preview/text?path=${encodeURIComponent(it.path)}`);
    const ta = h("textarea", { class: "viewer-text mono", spellcheck: "false", readonly: !d.writable || d.truncated });
    ta.value = d.text;
    const save = h("button", { class: "btn primary", disabled: true, onclick: async () => {
      const folder = it.path.split("/").slice(0, -1).join("/");
      const res = await fetch(`/api/files/upload?path=${encodeURIComponent(folder)}&name=${encodeURIComponent(it.name)}&overwrite=true`, {
        method: "POST", headers: { Authorization: `Bearer ${API.token}` }, body: new Blob([ta.value], { type: "text/plain" }) });
      if (!res.ok) return toast("Error: " + ((await res.json().catch(() => ({}))).detail || res.statusText));
      save.disabled = true; toast(t("Saved"));
    } }, "Save");
    ta.addEventListener("input", () => (save.disabled = false));
    stage.replaceChildren(h("div", { class: "viewer-textbox" }, ta,
      h("div", { class: "toolbar" }, d.writable && !d.truncated ? save : null,
        d.truncated ? h("span", { class: "muted" }, t("Only the first 1 MB is shown (read-only).")) : !d.writable ? h("span", { class: "muted" }, t("Read-only for you.")) : null)));
  }
  document.body.append(wrap);
  wrap.focus();
  show();
  return close;
}
