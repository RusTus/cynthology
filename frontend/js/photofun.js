// Have fun with a photo (backend: photofun.py): change it by saying what to do, or make a picture from words - with the
// free AI models of the Image generator app (ComfyUI), on this NAS. Used by File Station, Photos and the viewer.
const PhotoFun = { watching: new Map() };
const FUN_EXT = /\.(jpe?g|png|webp|bmp|tiff?|heic|heif)$/i;

// A picture keeps being made after its window closes: say so when it's ready.
function photoFunWatch(job) {
  if (PhotoFun.watching.has(job.id)) return;
  const tick = async () => {
    let j;
    try { j = await API.get(`/api/photofun/jobs/${job.id}`); } catch { PhotoFun.watching.delete(job.id); return; }
    if (j.state === "done") {
      PhotoFun.watching.delete(job.id);
      toast(`✨ ${t(j.kind === "batch" ? "Your pictures are ready" : j.kind === "video" ? "Your video is ready" : "Your picture is ready")}: ${j.result.split("/").pop()}`);
      document.dispatchEvent(new CustomEvent("photofun-done", { detail: j }));
    } else if (j.state === "failed") {
      PhotoFun.watching.delete(job.id);
      toast(`${t("The picture didn't work out")}: ${j.error}`);
    } else if (j.state === "cancelled") {
      PhotoFun.watching.delete(job.id);
    } else PhotoFun.watching.set(job.id, setTimeout(tick, 4000));
  };
  PhotoFun.watching.set(job.id, setTimeout(tick, 4000));
}

// The AI can't say which part of a request it didn't follow - it just draws its best guess - so: how to word it.
function funTips() {
  return h("details", { class: "fun-tips", style: "font-size:12px" }, h("summary", { class: "muted" }, t("Wording tips")),
    h("ul", { style: "margin:6px 0 0;padding-left:18px;display:grid;gap:3px" },
      [t("Say exactly what and where: \"a red cowboy hat on the man's head\" works better than \"make him a cowboy\"."),
        t("One change at a time - then change the result again for the next one."),
        t("Name who you mean: \"the woman on the left\", \"the dog\"."),
        t("Say what should stay: \"keep their faces and clothes the same\"."),
        t("Not right? \"Not quite - reword it\" brings your words back to change a word or two. Qwen follows requests about people best.")]
        .map((x) => h("li", {}, x))));
}

function funTime(s) {
  if (s < 90) return `${Math.max(5, Math.round(s / 5) * 5)} ${t("seconds")}`;
  return `${Math.round(s / 60)} ${t("minutes")}`;
}

// Not ready yet (no app, app starting, no model): what to do about it. null: ready.
function photoFunSetup(d, onChange) {
  if (!d.installed) {
    return h("div", { class: "note", style: "display:grid;gap:8px" },
      h("div", {}, t("This uses the Image generator app (ComfyUI), which runs the AI on this NAS - your photos aren't sent anywhere. Install it in Package Center > Apps.")),
      d.admin ? h("div", {}, h("button", { class: "btn small", onclick: () => WM.open("appcenter") }, t("Open Package Center"))) : h("div", { class: "muted" }, t("Ask an administrator to install it.")));
  }
  const have = Object.values(d.models).some((m) => m.have);
  if (!have) {
    const rows = Object.entries(d.models).map(([k, m]) => {
      const dl = m.download || {};
      const pct = dl.total ? Math.min(100, Math.floor((dl.done / dl.total) * 100)) : 0;
      return h("div", { class: "card", style: "display:grid;gap:6px;padding:10px 12px" },
        h("div", { style: "display:flex;gap:8px;align-items:baseline;flex-wrap:wrap" }, h("b", { translate: "no" }, m.name),
          h("span", { class: "muted", style: "font-size:12px" }, `${m.gb} GB · ${m.licence}`)),
        h("div", { class: "muted", style: "font-size:12px" }, t(m.what)),
        dl.busy ? h("div", { style: "display:grid;gap:4px" }, h("div", { class: "bar" }, h("i", { style: `width:${pct}%` })),
          h("div", { class: "muted", style: "font-size:12px" }, `${t("Downloading")}… ${pct}% (${(dl.done / 1e9).toFixed(1)} / ${(dl.total / 1e9).toFixed(1)} GB)`))
        : d.admin ? h("div", {}, h("button", { class: "btn small" + (k === "klein" ? " primary" : ""), onclick: async (e) => {
            e.target.disabled = true;
            await act(() => API.post(`/api/photofun/models/${k}`), "Downloading"); onChange();
          } }, `${t("Get it")} (${m.gb} GB)`),
          dl.error ? h("div", { class: "note warn", style: "margin-top:6px" }, dl.error) : null) : null);
    });
    return h("div", { style: "display:grid;gap:8px" },
      h("div", {}, d.admin ? t("First, the AI model has to be on the NAS - a one-time download, then everything runs here with no internet needed.")
        : t("The AI model isn't on the NAS yet - ask an administrator to get it (Have fun with this photo, in File Station).")),
      ...(d.admin ? rows : []));
  }
  if (!d.running) return h("div", { class: "note" }, t("The Image generator is starting (the very first start takes a few minutes) - try again shortly."));
  return null;
}

function cardLine(d, model) {
  const m = d.models[model] || { seconds: { gpu: 20, cpu: 600 }, card_gb: 6 };
  if (!(d.card && d.card.name)) return `${t("No graphics card - it runs on the processor, so it takes a while: about")} ${funTime(m.seconds.cpu)} ${t("a picture")}`;
  return `${t("Runs on")} ${d.card.name} · ${t("about")} ${funTime(m.seconds.gpu * (d.card.gb >= m.card_gb ? 1 : 4))} ${t("a picture")}`;
}

// Pick another photo (to take something from it): folders and photos, starting next to the first one.
function pickPhoto(start) {
  return new Promise((resolve) => {
    let path = start;
    const grid = h("div", { class: "fun-pick" }), where = h("div", { class: "mono muted", style: "font-size:12px" });
    const load = async () => {
      where.textContent = "/" + path;
      const r = await API.get(`/api/files/list?path=${encodeURIComponent(path)}`).catch(() => ({ items: [] }));
      const up = path.includes("/") ? [h("button", { class: "fun-pick-item", onclick: () => { path = path.split("/").slice(0, -1).join("/"); load(); } }, "⬆", h("span", {}, ".."))] : [];
      grid.replaceChildren(...up, ...r.items.filter((it) => it.dir || FUN_EXT.test(it.name)).map((it) => {
        const p = `${path}/${it.name}`;
        if (it.dir) return h("button", { class: "fun-pick-item", onclick: () => { path = p; load(); } }, "📁", h("span", { translate: "no" }, it.name));
        const img = h("img", { alt: "" });
        thumbUrl(p, 256).then((u) => { if (u) img.src = u; });
        return h("button", { class: "fun-pick-item photo", title: it.name, onclick: () => { close(); resolve({ path: p, name: it.name }); } }, img, h("span", { translate: "no" }, it.name));
      }));
    };
    const close = modal(t("Pick the other photo"), h("div", { style: "display:grid;gap:8px" }, where, grid), [["Cancel", () => { close(); resolve(null); }]]);
    load();
  });
}

async function photoFunDialog(path, name) {
  let d;
  try { d = await API.get("/api/photofun"); } catch (e) { return toast(e.message); }
  const body = h("div", { class: "fun" });
  const wrap = h("div", { class: "wiz", onclick: (e) => { if (e.target === wrap) close(); } });
  const card = h("div", { class: "wiz-card fun-card" }, h("h2", {}, "✨ " + t("Have fun with this photo")), body);
  wrap.append(card); document.body.append(wrap);
  let timer = null, lastPrompt = "", second = null, model = d.suggested, changeVal = 100;
  const close = () => { clearTimeout(timer); wrap.remove(); };
  const orig = h("img", { class: "fun-img", alt: name });
  thumbUrl(path, 1024).then((u) => { if (u) orig.src = u; });

  const refresh = async () => { d = await API.get("/api/photofun").catch(() => d); model = model || d.suggested; form(); };
  const form = () => {
    clearTimeout(timer);
    const setup = photoFunSetup(d, refresh);
    if (setup) {
      if (Object.values(d.models).some((m) => (m.download || {}).busy)) timer = setTimeout(refresh, 3000);
      return body.replaceChildren(h("div", { class: "fun-grid" }, h("div", {}, orig), setup), h("div", { class: "toolbar", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: close }, t("Close"))));
    }
    const ask = h("textarea", { rows: 3, placeholder: t("What should change? e.g. Put a cowboy hat on him"), maxlength: 1000 }, lastPrompt);
    const ideas = h("div", { class: "fun-ideas" }, ...d.ideas.map((x) => h("button", { class: "chip", onclick: () => { ask.value = t(x); ask.focus(); } }, t(x))));
    const have = Object.entries(d.models).filter(([, m]) => m.have);
    const pickModel = have.length > 1 ? h("label", {}, t("AI model"), h("select", { onchange: (e) => { model = e.target.value; line.textContent = cardLine(d, model); } },
      ...have.map(([k, m]) => h("option", { value: k, selected: k === model }, `${m.name} - ${t(m.what)}`)))) : null;
    const line = h("div", { class: "muted", style: "font-size:12px" }, cardLine(d, model));
    const [, changeRow] = funChange(changeVal, (v) => { changeVal = v; });
    const secondLine = h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:13px" });
    const drawSecond = () => secondLine.replaceChildren(
      second ? h("span", {}, `${t("Also using")}: `, h("b", { translate: "no" }, second.name), " ",
        h("button", { class: "btn small", onclick: () => { second = null; drawSecond(); } }, "✕")) : null,
      h("button", { class: "btn small", onclick: async () => { const p = await pickPhoto(path.split("/").slice(0, -1).join("/")); if (p) { second = p; drawSecond(); } } },
        second ? t("Pick a different one…") : "＋ " + t("Add something from another photo…")),
      second ? null : h("span", { class: "muted", style: "font-size:12px" }, t("e.g. \"put the dog from picture 2 next to me\"")));
    drawSecond();
    const go = h("button", { class: "btn primary", onclick: async () => {
      if (ask.value.trim().length < 2) return ask.focus();
      go.disabled = true;
      lastPrompt = ask.value.trim();
      try {
        const j = await API.post("/api/photofun", { path, prompt: lastPrompt, path2: second ? second.path : "", model, change: changeVal / 100 });
        follow(j);
      } catch (e) { toast(e.message); go.disabled = false; }
    } }, "✨ " + t("Make it"));
    body.replaceChildren(h("div", { class: "fun-grid" }, h("div", {}, orig, h("div", { class: "muted", translate: "no", style: "font-size:12px;margin-top:4px;word-break:break-all" }, name)),
      h("div", { style: "display:grid;gap:10px;align-content:start" }, ask, funTips(), ideas, secondLine, pickModel, changeRow, line,
        h("div", { class: "muted", style: "font-size:12px" }, t("Your photo stays on the NAS and isn't changed - the result is a new picture next to it. AI makes things up: faces and small details can come out a little different.")))),
      h("div", { class: "toolbar", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: close }, t("Cancel")), go));
    ask.focus();
    ask.setSelectionRange(ask.value.length, ask.value.length);
  };

  const follow = (j) => {
    const started = Date.now();
    const status = h("div", { class: "fun-status" }), bar = h("div", { class: "bar fun-wait" }, h("i", {}));
    const stop = h("button", { class: "btn", onclick: async () => { await API.del(`/api/photofun/jobs/${j.id}`).catch(() => {}); } }, t("Stop"));
    const away = h("button", { class: "btn", onclick: () => { photoFunWatch(j); close(); } }, t("Close - it carries on"));
    body.replaceChildren(h("div", { class: "fun-grid" }, h("div", {}, orig), h("div", { style: "display:grid;gap:10px;align-content:center" },
      h("div", { class: "fun-asked" }, "“" + lastPrompt + "”"), bar, status)), h("div", { class: "toolbar", style: "justify-content:flex-end" }, stop, away));
    const tick = async () => {
      try { j = await API.get(`/api/photofun/jobs/${j.id}`); } catch { return; }
      const secs = Math.round((Date.now() - started) / 1000), clock = `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`;
      if (j.state === "waiting") status.textContent = `${t("Waiting for its turn")} (${j.ahead} ${t("ahead")}) · ${clock}`;
      else if (j.state === "starting" || j.state === "working") status.textContent = `${t("Working on it")}… ${clock} · ${t("usually about")} ${funTime(j.estimate)}`;
      else if (j.state === "done") return done(j);
      else if (j.state === "failed") return body.replaceChildren(h("div", { class: "note warn" }, `${t("That didn't work out")}: ${j.error}`),
        h("div", { class: "toolbar", style: "justify-content:flex-end" }, h("button", { class: "btn", onclick: close }, t("Close")), h("button", { class: "btn primary", onclick: form }, t("Try again"))));
      else if (j.state === "cancelled") return form();
      timer = setTimeout(tick, 1500);
    };
    tick();
  };

  const done = (j) => {
    const res = h("img", { class: "fun-img", alt: "" });
    thumbUrl(j.result, 1024).then((u) => { if (u) res.src = u; });
    document.dispatchEvent(new CustomEvent("photofun-done", { detail: j }));
    body.replaceChildren(h("div", { class: "fun-grid two" },
      h("div", {}, orig, h("div", { class: "muted", style: "font-size:12px;margin-top:4px" }, t("Before"))),
      h("div", {}, res, h("div", { class: "muted", style: "font-size:12px;margin-top:4px" }, t("After"), " · ", h("span", { translate: "no" }, j.result.split("/").pop())))),
      h("div", { class: "fun-asked" }, "“" + lastPrompt + "”"),
      h("div", { class: "toolbar", style: "justify-content:flex-end;flex-wrap:wrap" },
        h("button", { class: "btn", onclick: close }, t("Close")),
        h("button", { class: "btn", onclick: () => openViewer([{ name: j.result.split("/").pop(), path: j.result }], 0) }, t("Open")),
        h("button", { class: "btn", onclick: form, title: t("Back to the photo with your wording filled in, to change a word or two") }, "✎ " + t("Not quite - reword it")),
        h("button", { class: "btn primary", onclick: async () => {
          try { follow(await API.post("/api/photofun", { path, prompt: lastPrompt, path2: second ? second.path : "", model, change: changeVal / 100 })); } catch (e) { toast(e.message); }
        } }, "↻ " + t("Another go"))));
  };
  form();
}

async function makePictureDialog(folder) {
  let d;
  try { d = await API.get("/api/photofun"); } catch (e) { return toast(e.message); }
  const setup = photoFunSetup(d, () => {}) || (!d.models.klein.have ? h("div", { class: "note" }, t("Making pictures from words uses FLUX.2 klein - get it first (Have fun with this photo, on any photo).")) : null);
  if (setup) return modal("✨ " + t("Make a picture from words"), setup);
  const ask = h("textarea", { rows: 3, placeholder: t("Describe the picture, e.g. A cosy cabin in the snow at night, warm light in the windows"), maxlength: 1000 });
  const shape = h("select", {}, h("option", { value: "landscape" }, t("Wide")), h("option", { value: "portrait" }, t("Tall")), h("option", { value: "square" }, t("Square")));
  const close = modal("✨ " + t("Make a picture from words"), h("div", { style: "display:grid;gap:10px" }, ask,
    h("label", {}, t("Shape"), shape), h("div", { class: "muted", style: "font-size:12px" }, `${cardLine(d, "klein")} · ${t("saved in")} /${folder}`)), [
    ["Cancel", null, ""],
    ["✨ " + t("Make it"), async () => {
      if (ask.value.trim().length < 2) return ask.focus();
      try { const j = await API.post("/api/photofun/make", { folder, prompt: ask.value.trim(), shape: shape.value }); photoFunWatch(j); close(); toast(t("On its way - it'll appear in this folder")); }
      catch (e) { toast(e.message); }
    }, "primary"]]);
  ask.focus();
}

// ---------- many at once: the same change on a set of photos, or on a video frame by frame ----------

function funLong(s) {
  if (s < 3600) return funTime(s);
  const hrs = s / 3600;
  return hrs < 48 ? `${hrs < 10 ? hrs.toFixed(1) : Math.round(hrs)} ${t("hours")}` : `${Math.round(hrs / 24)} ${t("days")}`;
}

function funPerPicture(d, model) {
  const m = d.models[model] || { seconds: { gpu: 20, cpu: 600 }, card_gb: 6 };
  return d.card && d.card.name ? m.seconds.gpu * (d.card.gb >= m.card_gb ? 1 : 4) : m.seconds.cpu;
}

// 85 -> "1:25", 3725 -> "1:02:05"
function funClock(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const hh = Math.floor(sec / 3600), mm = Math.floor((sec % 3600) / 60), ss = String(sec % 60).padStart(2, "0");
  return hh ? `${hh}:${String(mm).padStart(2, "0")}:${ss}` : `${mm}:${ss}`;
}
// "1:25" / "1:02:05" / "85" / "85.5" -> seconds; empty -> 0; nonsense -> null
function funSecs(v) {
  v = String(v || "").trim().replace(",", ".");
  if (!v) return 0;
  if (!/^\d+(\.\d+)?$|^\d+(:\d{1,2}){1,2}(\.\d+)?$/.test(v)) return null;
  return v.split(":").reduce((a, x) => a * 60 + parseFloat(x), 0);
}

// Batches and videos still going - closing their window doesn't stop them, so this is the way back to Stop.
function funRunning(d, closeFirst) {
  const going = (d.jobs || []).filter((j) => (j.kind === "batch" || j.kind === "video") && ["waiting", "starting", "working"].includes(j.state));
  if (!going.length) return null;
  return h("div", { class: "note", style: "display:grid;gap:6px" }, ...going.map((j) => h("div", { style: "display:flex;gap:8px;align-items:center;justify-content:space-between" },
    h("span", {}, `${t("Still going")}: “${j.prompt}” · ${(j.done || 0).toLocaleString()} ${t("of")} ${(j.total || 0).toLocaleString()}`),
    h("button", { class: "btn small", onclick: () => { closeFirst(); photoFunProgress(j); } }, t("Watch or stop")))));
}

// what: {paths} or {folder}; label: what it is ("12 photos", "every photo in Holiday"); video: {path, name} for a video
// How much of each picture is repainted: all of it (new detail - and it can invent things) ... about a third (cleaned up,
// shapes kept). [the slider, its row]
function funChange(start, onInput) {
  const num = h("b", {}, `${start}%`);
  const range = h("input", { type: "range", min: 30, max: 100, step: 5, value: start, style: "width:100%",
    oninput: () => { num.textContent = `${range.value}%`; onInput && onInput(+range.value); } });
  return [range, h("label", { style: "display:grid;gap:4px" }, h("span", {}, t("How much to repaint"), " ", num),
    range, h("div", { class: "muted", style: "display:flex;justify-content:space-between;gap:12px;font-size:12px" },
      h("span", {}, t("Stay close to the original - cleaned up, nothing made up")), h("span", { style: "text-align:right" }, t("Repaint fully - most detail, may invent things"))))];
}

async function photoFunManyDialog(what, label, video) {
  let d, info = null;
  try { d = await API.get("/api/photofun"); } catch (e) { return toast(e.message); }
  const title = "✨ " + (video ? t("Have fun with this video, frame by frame") : t("Have fun with these photos"));
  const setup = photoFunSetup(d, () => {});
  if (setup) return modal(title, setup);
  if (video) {
    try { info = await API.get(`/api/photofun/video-info?path=${encodeURIComponent(video.path)}`); } catch (e) { return toast(e.message); }
    // the browser can play most videos as they are; ones it can't (AVI...) just get the time boxes
    const st = await API.post("/api/preview/stream", { path: video.path }).catch(() => null);
    if (st && st.url && !st.transcode) info.url = st.url;
  }
  if (what && what.folder) {
    const r = await API.get(`/api/files/list?path=${encodeURIComponent(what.folder)}`).catch(() => ({ items: [] }));
    label.count = r.items.filter((it) => !it.dir && FUN_EXT.test(it.name) && !it.name.startsWith(".")).length;
    if (!label.count) return toast(t("There are no photos in that folder"));
    label.text += ` (${label.count})`;
  }
  let model = d.suggested;
  const ask = h("textarea", { rows: 3, placeholder: t("What should change? e.g. Make it look like a watercolour painting"), maxlength: 1000 });
  const ideas = h("div", { class: "fun-ideas" }, ...d.ideas.filter((x) => !/\bhim\b|\bus\b/.test(x)).map((x) => h("button", { class: "chip", onclick: () => { ask.value = t(x); ask.focus(); } }, t(x))));
  const have = Object.entries(d.models).filter(([, m]) => m.have);
  const line = h("div", { class: "muted", style: "font-size:12px" });
  // videos: one Speed choice (which model, how carefully) instead of the model list
  let speed = "standard";
  const speeds = [];
  if (d.models.qwen?.have) speeds.push(["qwen", "finest", t("Finest - Qwen, 8 steps: cleanest detail, about twice as long (0.85 GB add-on, fetched once)")],
    ["qwen", "standard", t("Standard - Qwen, 4 steps")], ["qwen", "faster", t("Faster - Qwen at about the tape's own size: about twice as quick")]);
  if (d.models.klein?.have) speeds.push(["klein", "standard", t("Quick - FLUX.2 klein: less exact at following what you asked")],
    ["klein", "faster", t("Quickest - FLUX.2 klein at about the tape's own size")]);
  const vm = (d.video_models || {}).vace;
  if (vm?.have) speeds.push(["vace", "film", t("Film - the video model (Wan VACE): changes about 5 seconds at a time, so frames match and don't flicker")]);
  const film = () => speed === "film";
  // the video model isn't here yet: an administrator can get it from here
  const getFilm = video && vm && !vm.have && d.admin ? h("div", { class: "note" },
    t("For changes that don't flicker, there's also a video model (Wan VACE 1.3B, free): it changes about 5 seconds at a time instead of frame by frame."), " ",
    (vm.download || {}).busy ? h("span", { class: "muted" }, t("Downloading…")) : h("button", { class: "btn small", onclick: async (e) => {
      e.target.disabled = true;
      try { await API.post("/api/photofun/models/vace"); toast(t("Downloading the video model - about 11 GB. Open this again when it's done.")); } catch (err) { toast(err.message); e.target.disabled = false; }
    } }, `${t("Get it")} (${vm.gb} GB)`)) : null;
  const pickSpeed = video && speeds.length > 1 ? h("label", {}, t("Speed"), h("select", { onchange: (e) => { [model, speed] = e.target.value.split(":"); sum(); } },
    ...speeds.map(([m, sp, txt]) => h("option", { value: `${m}:${sp}`, selected: m === model && sp === "standard" }, txt)))) : null;
  const pickModel = !video && have.length > 1 ? h("label", {}, t("AI model"), h("select", { onchange: (e) => { model = e.target.value; sum(); } },
    ...have.map(([k, m]) => h("option", { value: k, selected: k === model }, `${m.name} - ${t(m.what)}`)))) : null;
  const tick = (on, text, tip) => { const c = h("input", { type: "checkbox", checked: on, onchange: () => sum() }); return [c, h("label", { style: "display:flex;gap:8px;align-items:flex-start", title: tip || "" }, c, h("span", {}, text))]; };
  const vfps = info?.fps || 0;
  const [steady, steadyRow] = tick(false, t("Keep frames alike - each frame also sees the one before it, so less flicker (about a third slower; try a few seconds first)"));
  const [deflicker, deflickerRow] = tick(true, t("Even out flicker - smooths brightness and small details that jump from frame to frame"));
  const [smooth, smoothRow] = tick(true, `${t("Smooth motion - make the in-between frames, back up to the video's own")} ${vfps ? +vfps.toFixed(2) : ""} ${t("frames a second")}`);
  const [change, changeRow] = funChange(100);
  // Film: start from the real video (the slider then says how much of it is redrawn) or redraw it from its outlines
  const realBox = h("input", { type: "checkbox", onchange: () => { change.value = realBox.checked ? 60 : 100; change.dispatchEvent(new Event("input")); sum(); } });
  const realRow = h("label", { style: "display:none;gap:8px;align-items:flex-start" }, realBox,
    h("span", {}, t("Start from the real video - keeps the real faces, places and colours and makes it cleaner, instead of redrawing it (turn the slider down to stay closer)")));
  change.addEventListener("input", () => { if (film()) realBox.checked = +change.value < 100; });
  const factor = () => (video ? ({ finest: 1.9, faster: 0.45 }[speed] || 1) * (steady.checked ? 1.3 : 1) : 1);
  // the video model: per frame, from per clip (each clip makes clip - overlap new frames)
  const filmEach = () => {
    const per = d.card && d.card.name ? vm.seconds.gpu * (d.card.gb >= vm.card_gb ? 1 : 4) : vm.seconds.cpu;
    return Math.max(1, Math.round(per / (d.film.clip - d.film.overlap)));
  };
  const each = () => (film() ? filmEach() : Math.max(1, Math.round(funPerPicture(d, model) * factor())));
  const num = (v, min, max, step) => h("input", { type: "number", value: v, min, max, step, style: "width:100%", oninput: () => sum() });
  const fps = num(8, 0.5, 60, 0.5);
  const dur = info?.duration || 0;
  const timeBox = (ph) => h("input", { type: "text", placeholder: ph, inputmode: "decimal", style: "width:100%", oninput: () => sum() });
  const from = timeBox("0:00"), to = timeBox(funClock(dur));
  // where it starts and how long it runs, from the two time boxes (empty end = to the end)
  const span = () => {
    const a = Math.min(funSecs(from.value) ?? 0, dur), b = to.value.trim() ? Math.min(funSecs(to.value) ?? dur, dur) : dur;
    return { start: a, length: Math.max(0, b - a), whole: !to.value.trim() || b >= dur };
  };
  const count = () => {
    if (!video) return label.count;
    return Math.floor(span().length * Math.max(0.5, +fps.value || 8) + 1e-6);
  };
  const sum = () => {
    if (video) {
      fps.disabled = film();
      if (film()) fps.value = d.film.fps;
      steadyRow.style.display = film() ? "none" : "flex";
      realRow.style.display = film() ? "flex" : "none";
      smoothRow.style.display = vfps && vfps > (+fps.value || 8) ? "flex" : "none";
    }
    const n = count(), per = each();
    line.textContent = `${n.toLocaleString()} ${t(video ? "frames" : "pictures")} × ${t("about")} ${funTime(per)} = ${t("about")} ${funLong(n * per)}` +
      (d.card && d.card.name ? ` · ${d.card.name}` : ` · ${t("no graphics card - on the processor")}`);
    line.style.color = n > (film() ? d.film.fps * 3 * 3600 : 20000) ? "var(--bad, #e5484d)" : "";
  };
  // a small player to find the bit you want: Set start here / Set end here
  const player = video && info.url ? h("video", { src: info.url, controls: true, preload: "metadata", class: "fun-player" }) : null;
  const here = (box) => () => { box.value = funClock(player.currentTime); sum(); };
  const marks = player ? h("div", { style: "display:flex;gap:8px;flex-wrap:wrap" },
    h("button", { class: "btn small", onclick: here(from) }, "⇤ " + t("Set start here")), h("button", { class: "btn small", onclick: here(to) }, t("Set end here") + " ⇥"),
    h("button", { class: "btn small", onclick: () => { player.currentTime = span().start; player.play(); } }, "▶ " + t("Play from the start mark"))) : null;
  const videoBits = video ? h("div", { style: "display:grid;gap:8px" }, player, marks,
    h("div", { style: "display:grid;grid-template-columns:repeat(3,1fr);gap:8px" },
      h("label", {}, t("Frames a second"), fps), h("label", {}, t("Start at"), from), h("label", {}, t("End at"), to)),
    h("div", { class: "muted", style: "font-size:12px" },
      `${t("Video length")}: ${funClock(dur)}. ${t("Times like 1:25 or 85 (seconds); leave End empty for the whole video.")} ` +
      t("Fewer frames a second: much quicker (8-12 is good) - Smooth motion below fills in the frames between. 24-30: every frame is a new picture - slow, and expect some flicker. Try a few seconds first."))) : null;
  sum();
  // Test one frame: the same settings on the frame the player is at (or the start mark), shown before / after -
  // and Start then uses the same seed, so the frames come out like the test
  let testSeed = 0, testJob = null, testTimer = null;
  const testBox = video ? h("div", { class: "fun-test" }, h("div", { class: "muted", style: "font-size:12px" },
    t("Test one frame first: pause the video where you want to look, then press Test one frame. Change the words or settings and test again until it looks right - then Start."))) : null;
  const testOptions = () => ({ path: video.path, prompt: ask.value.trim(), fps: +fps.value || 8, start: span().start, length: span().whole ? 0 : span().length,
    model: film() ? "" : model, speed, change: +change.value / 100, steady: steady.checked, deflicker: deflicker.checked, smooth: smooth.checked && vfps > (+fps.value || 8) });
  const picture = async (id, which) => {
    const r = await fetch(`/api/photofun/jobs/${id}/picture?which=${which}`, { headers: { Authorization: `Bearer ${API.token}` } });
    if (!r.ok) throw new Error(t("that test picture is gone - test again"));
    return URL.createObjectURL(await r.blob());
  };
  const runTest = async () => {
    if (ask.value.trim().length < 2) return ask.focus();
    clearTimeout(testTimer);
    if (testJob && !["done", "failed", "cancelled"].includes(testJob.state)) API.del(`/api/photofun/jobs/${testJob.id}`).catch(() => {});
    const at = player && player.currentTime > 0 ? player.currentTime : span().start;
    if (player) player.pause();
    const status = h("div", {}, t("Starting…"));
    testBox.replaceChildren(h("b", {}, `${t("Test")} · ${funClock(at)}`), status);
    const started = Date.now();
    try { testJob = await API.post("/api/photofun/video", { ...testOptions(), test_at: at, seed: testSeed }); }
    catch (e) { status.textContent = e.message; return; }
    const mine = testJob.id;
    const poll = async () => {
      if (!testBox.isConnected || !testJob || testJob.id !== mine) return;
      try { testJob = await API.get(`/api/photofun/jobs/${mine}`); } catch { testTimer = setTimeout(poll, 3000); return; }
      const secs = Math.round((Date.now() - started) / 1000), clock = `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`;
      if (testJob.state === "waiting") status.textContent = `${t("Waiting for its turn")} (${testJob.ahead} ${t("ahead")}) · ${clock}`;
      else if (testJob.state === "starting" || testJob.state === "working") status.textContent = `${t("Working on it")}… ${clock} · ${t("usually about")} ${funTime(testJob.estimate)}`;
      else if (testJob.state === "failed") { status.textContent = `${t("That didn't work out")}: ${testJob.error}`; return; }
      else if (testJob.state === "cancelled") { status.textContent = t("Stopped"); return; }
      else if (testJob.state === "done") {
        testSeed = testJob.seed || 0;
        try {
          const [before, after] = await Promise.all([picture(mine, "before"), picture(mine, "after")]);
          const pic = (src, what) => h("figure", {}, h("img", { src, alt: what, onclick: () => window.open(src, "_blank") }), h("figcaption", { class: "muted" }, what));
          testBox.replaceChildren(h("b", {}, `${t("Test")} · ${funClock(at)}`),
            h("div", { class: "fun-test-pics" }, pic(before, t("Before")), pic(after, t("After"))),
            h("div", { class: "muted", style: "font-size:12px" }, film()
              ? t("Film takes its look from this frame. Start uses the same seed, so it comes out like this. Not right? Change the words or the repaint amount and test again.")
              : t("Start uses the same seed, so the frames come out like this. Not right? Change the words or the repaint amount and test again.")));
        } catch (e) { status.textContent = e.message; }
        return;
      }
      testTimer = setTimeout(poll, 1500);
    };
    poll();
  };
  const settings = [ask, funTips(), ideas, ...(video ? [] : [videoBits]), pickSpeed, getFilm, pickModel, ...(video ? [realRow] : []), changeRow, ...(video ? [steadyRow, deflickerRow, smoothRow] : []), line,
    h("div", { class: "muted", style: "font-size:12px" }, video
      ? t("Each frame is changed the same way, then put back together with the sound: \"<video> - <what you asked>.mp4\" next to it. The frames are kept too, in a folder next to it. Stopped? Ask again with the same words - it carries on where it stopped.")
      : t("Each photo is changed the same way, into a new folder next to them (\"<what you asked> (AI)\"), with the same names. The photos aren't touched. Stopped? Ask again with the same words - it carries on where it stopped."))];
  const close = modal(title, h("div", { class: "wide-modal" + (video ? " fun-video" : ""), style: "display:grid;gap:10px" },
    funRunning(d, () => close()),
    h("div", { class: "muted", translate: "no" }, video ? video.name : label.text),
    ...(video ? [h("div", { class: "fun-cols" }, h("div", { class: "fun-left" }, videoBits, testBox), h("div", { style: "display:grid;gap:10px;align-content:start" }, ...settings))] : settings)), [
    ["Cancel", () => { clearTimeout(testTimer); if (testJob && !["done", "failed", "cancelled"].includes(testJob.state)) API.del(`/api/photofun/jobs/${testJob.id}`).catch(() => {}); close(); }, ""],
    ...(video ? [["🔍 " + t("Test one frame"), runTest, ""]] : []),
    ["✨ " + t("Start"), async () => {
      if (ask.value.trim().length < 2) return ask.focus();
      if (video && (funSecs(from.value) === null || funSecs(to.value) === null)) return toast(t("Write the times like 1:25 or 85"));
      if (video && !count()) return toast(t("The end is before the start"));
      const long = count() * each();
      if (long > 86400 && !confirm(`${t("This will take about")} ${funLong(long)}. ${t("Start it anyway? You can stop it any time.")}`)) return;
      try {
        const j = video
          ? await API.post("/api/photofun/video", { ...testOptions(), seed: testSeed })
          : await API.post("/api/photofun/many", { ...what, prompt: ask.value.trim(), model, change: +change.value / 100 });
        close();
        photoFunProgress(j);
      } catch (e) { toast(e.message); }
    }, "primary"]]);
  ask.focus();
}

// A batch or a video on its way: how far, how long left; closing it doesn't stop it.
function photoFunProgress(j) {
  const bar = h("div", { style: "width:0%;transition:width .4s" }), status = h("div", {}), note = h("div", { class: "muted", style: "font-size:12px" });
  let timer = null;
  const close = modal("✨ " + t(j.kind === "video" ? "Changing the video" : "Changing the photos"), h("div", { style: "display:grid;gap:10px;min-width:min(460px,90vw)" },
    h("div", { class: "fun-asked" }, "“" + j.prompt + "”"), h("div", { class: "bar" }, bar), status, note), [
    ["Stop", async () => { await API.del(`/api/photofun/jobs/${j.id}`).catch(() => {}); }, ""],
    ["Close - it carries on", () => { clearTimeout(timer); photoFunWatch(j); close(); }, "primary"]]);
  // Finished one way or another: no Stop, and closing is just closing.
  const ended = () => { const bs = bar.closest(".wiz-card").querySelectorAll(":scope > .toolbar button"); bs[0].remove(); bs[1].textContent = t("Close"); bs[1].onclick = () => close(); };
  const tick = async () => {
    if (!document.body.contains(bar)) return;
    try { j = await API.get(`/api/photofun/jobs/${j.id}`); } catch { return; }
    const done = j.done || 0, total = j.total || 1;
    bar.style.width = `${Math.floor((done / total) * 100)}%`;
    const what = t(j.kind === "video" ? "Frame" : "Picture");
    if (j.state === "waiting") status.textContent = `${t("Waiting for its turn")} (${j.ahead} ${t("ahead")})`;
    else if (j.step === "video" && j.state !== "done") status.textContent = t("Putting the video back together…");
    else if (j.step === "style" && j.state !== "done") status.textContent = t("Changing the first frame - the video model takes its look from it…");
    else if (j.step === "getting" && j.state !== "done") status.textContent = `${t("Getting the Finest add-on (once)")}… ${j.get_total ? Math.floor((j.got / j.get_total) * 100) : 0}%`;
    else if (j.state === "starting" || j.state === "working") status.textContent = `${what} ${Math.min(done + 1, total).toLocaleString()} ${t("of")} ${total.toLocaleString()} · ${t("about")} ${funLong((total - done) * (j.estimate || 20))} ${t("left")}`;
    note.textContent = [j.skipped ? `${j.skipped} ${t("already made - kept")}` : "", j.failed_n ? `${j.failed_n} ${t("didn't work out")}: ${j.error}` : ""].filter(Boolean).join(" · ");
    if (j.state === "done") {
      status.replaceChildren(`✓ ${t("Done")}: `, h("b", { translate: "no" }, j.result.split("/").pop()), " ",
        h("button", { class: "btn small", onclick: () => { close(); WM.open("files", { path: (j.kind === "video" ? j.result.split("/").slice(0, -1).join("/") : j.result).replace(/^\/+/, "") }); } }, t("Show")));
      document.dispatchEvent(new CustomEvent("photofun-done", { detail: j }));
      return ended();
    }
    if (j.state === "failed") { status.replaceChildren(h("div", { class: "note warn" }, `${t("That didn't work out")}: ${j.error}`)); return ended(); }
    if (j.state === "cancelled") { status.textContent = t("Stopped - ask again with the same words to carry on"); return ended(); }
    timer = setTimeout(tick, 3000);
  };
  tick();
}

// A part of a video, picked by watching it: a small player, Set start/end here, and the two time boxes.
function videoSpanPicker(url, dur, onChange) {
  const box = (ph) => h("input", { type: "text", placeholder: ph, inputmode: "decimal", style: "width:100%", oninput: () => onChange() });
  const from = box("0:00"), to = box(funClock(dur));
  const player = url ? h("video", { src: url, controls: true, preload: "metadata", style: "width:100%;max-height:220px;background:#000;border-radius:6px" }) : null;
  const span = () => {
    const a = Math.min(funSecs(from.value) ?? 0, dur), b = to.value.trim() ? Math.min(funSecs(to.value) ?? dur, dur) : dur;
    return { start: a, length: Math.max(0, b - a), whole: !to.value.trim() || b >= dur };
  };
  const here = (b) => () => { b.value = funClock(player.currentTime); onChange(); };
  const el = h("div", { style: "display:grid;gap:8px" }, player,
    player ? h("div", { style: "display:flex;gap:8px;flex-wrap:wrap" },
      h("button", { class: "btn small", onclick: here(from) }, "⇤ " + t("Set start here")), h("button", { class: "btn small", onclick: here(to) }, t("Set end here") + " ⇥"),
      h("button", { class: "btn small", onclick: () => { player.currentTime = span().start; player.play(); } }, "▶ " + t("Play from the start mark"))) : null,
    h("div", { style: "display:grid;grid-template-columns:1fr 1fr;gap:8px" }, h("label", {}, t("Start at"), from), h("label", {}, t("End at"), to)));
  return { el, span, ok: () => funSecs(from.value) !== null && funSecs(to.value) !== null };
}

// Right-click a video > Extract frames: every frame (or so many a second) as pictures, into a new folder next to it.
async function extractFramesDialog(path, name) {
  let st;
  try { st = await API.post("/api/preview/stream", { path }); } catch (e) { return toast(e.message); }
  const dur = st.duration || 0, vfps = st.fps || 0;
  const line = h("div", { class: "muted", style: "font-size:12px" });
  const pick = videoSpanPicker(st.transcode ? null : st.url, dur, () => sum());
  const every = h("input", { type: "radio", name: "frx-how", checked: true, onchange: () => sum() });
  const some = h("input", { type: "radio", name: "frx-how", onchange: () => sum() });
  const rate = h("input", { type: "number", value: 1, min: 0.1, max: 240, step: 0.5, style: "width:90px", oninput: () => { some.checked = true; sum(); } });
  const fmt = h("select", {}, h("option", { value: "png" }, t("PNG - best quality, bigger files")), h("option", { value: "jpg" }, t("JPG - much smaller files")));
  const fps = () => (some.checked ? Math.max(0.1, +rate.value || 1) : 0);
  const count = () => Math.floor(pick.span().length * (fps() || vfps || 30) + 1e-6);
  const sum = () => {
    const n = count();
    line.textContent = `${n.toLocaleString()} ${t("pictures")}` + (n > 200000 ? ` - ${t("too many: pick fewer a second, or a shorter part")}` : "");
    line.style.color = n > 200000 ? "var(--bad, #e5484d)" : "";
  };
  sum();
  const close = modal("🎞 " + t("Extract frames"), h("div", { class: "wide-modal", style: "display:grid;gap:10px" },
    h("div", { class: "muted", translate: "no" }, name), pick.el,
    h("div", { style: "display:grid;gap:6px" },
      h("label", { style: "display:flex;gap:8px;align-items:center" }, every, `${t("Every frame")}${vfps ? ` (${+vfps.toFixed(2)} ${t("a second")})` : ""}`),
      h("label", { style: "display:flex;gap:8px;align-items:center" }, some, rate, t("a second"))),
    h("label", {}, t("Save as"), fmt), line,
    h("div", { class: "muted", style: "font-size:12px" }, t("They go into a new folder next to the video (\"<video> - frames\"), numbered in order: frame_00001, frame_00002… The video isn't touched. Video length") + `: ${funClock(dur)}.`)), [
    ["Cancel", null, ""],
    ["🎞 " + t("Extract"), async () => {
      if (!pick.ok()) return toast(t("Write the times like 1:25 or 85"));
      if (!count()) return toast(t("The end is before the start"));
      const s = pick.span();
      try {
        const j = await API.post("/api/frames", { path, fps: fps(), start: s.start, length: s.whole ? 0 : s.length, fmt: fmt.value });
        close();
        framesProgress(j);
      } catch (e) { toast(e.message); }
    }, "primary"]]);
}

function framesProgress(j) {
  const bar = h("div", { style: "width:0%;transition:width .4s" }), status = h("div", {});
  let timer = null;
  const close = modal(j.kind === "video" ? "🎬 " + t("Making the video") : "🎞 " + t("Extracting frames"), h("div", { style: "display:grid;gap:10px;min-width:min(460px,90vw)" },
    h("div", { class: "muted", translate: "no" }, j.source_name), h("div", { class: "bar" }, bar), status), [
    ["Stop", async () => { await API.del(`/api/frames/${j.id}`).catch(() => {}); }, ""],
    ["Close - it carries on", () => { clearTimeout(timer); close(); }, "primary"]]);
  const ended = () => { const bs = bar.closest(".wiz-card").querySelectorAll(":scope > .toolbar button"); bs[0].remove(); bs[1].textContent = t("Close"); bs[1].onclick = () => close(); };
  const tick = async () => {
    if (!document.body.contains(bar)) return;
    try { j = await API.get(`/api/frames/${j.id}`); } catch { return; }
    bar.style.width = `${Math.min(100, Math.floor(((j.done || 0) / (j.total || 1)) * 100))}%`;
    status.textContent = `${(j.done || 0).toLocaleString()} ${t("of")} ${(j.total || 0).toLocaleString()}`;
    const show = () => h("button", { class: "btn small", onclick: () => { close(); WM.open("files", { path: (j.kind === "video" ? j.out.slice(0, j.out.lastIndexOf("/")) : j.out).replace(/^\/+/, "") }); } }, t("Show"));
    if (j.state === "done" && j.kind === "video") {
      bar.style.width = "100%";
      status.replaceChildren(`✓ ${t("Done")}: `, h("b", { translate: "no" }, j.out.split("/").pop()), " ", show());
      document.dispatchEvent(new CustomEvent("photofun-done", { detail: { result: j.out } }));
      return ended();
    }
    if (j.kind === "video" && j.state === "working" && j.done >= j.total) status.textContent = t("Putting the video together…");
    if (j.state === "done") {
      bar.style.width = "100%";
      status.replaceChildren(`✓ ${t("Done")}: ${(j.done || 0).toLocaleString()} ${t("pictures in")} `, h("b", { translate: "no" }, j.out.split("/").pop()), " ", show());
      document.dispatchEvent(new CustomEvent("photofun-done", { detail: { result: j.out } }));
      return ended();
    }
    if (j.state === "failed") { status.replaceChildren(h("div", { class: "note warn" }, `${t("That didn't work out")}: ${j.error}`)); return ended(); }
    if (j.state === "cancelled" && j.kind === "video") { status.textContent = t("Stopped"); return ended(); }
    if (j.state === "cancelled") { status.replaceChildren(`${t("Stopped")} - ${(j.done || 0).toLocaleString()} ${t("pictures kept in")} `, h("b", { translate: "no" }, (j.out || "").split("/").pop()), " ", j.out ? show() : ""); return ended(); }
    timer = setTimeout(tick, 1500);
  };
  tick();
}

// Pictures back into a video (File Station: several pictures, or a folder of them).
// what: {paths} or {folder}; count: how many; where: the folder they're in (to offer a sound from it or the one above)
async function makeVideoDialog(what, count, where) {
  // the folder's name says the rate they were taken out at ("… - frames (29.97 fps)", "… (frames, 8 fps)"): start with that
  const tag = /[( ]([\d.]+) fps\)$/.exec(where.split("/").pop() || "");
  const known = tag ? +tag[1] : 0;
  const fps = h("input", { type: "number", value: known || 24, min: 0.5, max: 120, step: 0.01, style: "width:100%", oninput: () => sum() });
  const sound = h("select", { style: "width:100%", onchange: () => sum() }, h("option", { value: "" }, t("No sound")));
  const from = h("input", { type: "text", placeholder: "0:00", style: "width:100%" });
  const line = h("div", { class: "muted", style: "font-size:12px" });
  const sum = () => {
    const n = count || 0, f = Math.max(0.5, +fps.value || 24);
    line.textContent = `${n.toLocaleString()} ${t("pictures")} ÷ ${f} ${t("a second")} = ${funClock(n / f)} ${t("of video")}`;
    from.disabled = !sound.value;
  };
  // sounds to offer: videos and music next to the pictures, and in the folder above (where the original video usually is)
  const up = where.includes("/") ? where.slice(0, where.lastIndexOf("/")) : "";
  for (const dir of [where, up].filter(Boolean)) {
    const r = await API.get(`/api/files/list?path=${encodeURIComponent(dir)}`).catch(() => ({ items: [] }));
    r.items.filter((it) => !it.dir && ["video", "audio"].includes(previewKind(it.name)) && !it.name.startsWith("."))
      .forEach((it) => sound.append(h("option", { value: `${dir}/${it.name}` }, (dir === up && where !== up ? "↑ " : "") + it.name)));
  }
  sum();
  const close = modal("🎬 " + t("Make a video from pictures"), h("div", { class: "wide-modal", style: "display:grid;gap:10px" },
    h("div", { class: "muted" }, `${(count || 0).toLocaleString()} ${t("pictures, in name order (frame_2 before frame_10)")}`),
    known ? h("div", { class: "note" }, `✓ ${t("They were taken out at")} ${known} ${t("a second (it says so on the folder) - filled in below.")}`) : null,
    h("div", { style: "display:grid;grid-template-columns:1fr 2fr 1fr;gap:8px" },
      h("label", {}, t("Frames a second"), fps), h("label", {}, t("Sound from"), sound), h("label", {}, t("Sound starts at"), from)),
    line,
    h("div", { class: "muted", style: "font-size:12px" },
      t("Tip: use the same frames a second the pictures were taken out at (Extract frames: every frame is usually 24-30; Have fun: 8 unless you changed it). The video goes next to the folder the pictures are in, named after it. Pictures of another size are fitted in, not stretched."))), [
    ["Cancel", null, ""],
    ["🎬 " + t("Make the video"), async () => {
      if (sound.value && funSecs(from.value) === null) return toast(t("Write the times like 1:25 or 85"));
      try {
        const j = await API.post("/api/frames/video", { ...what, fps: Math.max(0.5, +fps.value || 24), sound: sound.value, sound_start: funSecs(from.value) || 0 });
        close();
        framesProgress(j);
      } catch (e) { toast(e.message); }
    }, "primary"]]);
}

// Properties of a video or music file, in words: [label, value] rows.
const CODEC_NAMES = { h264: "H.264 (AVC)", hevc: "H.265 (HEVC)", av1: "AV1", vp9: "VP9", vp8: "VP8", mpeg2video: "MPEG-2", mpeg1video: "MPEG-1",
  mpeg4: "MPEG-4 Part 2 (DivX/Xvid)", msmpeg4v2: "Microsoft MPEG-4 v2", msmpeg4v3: "Microsoft MPEG-4 v3", wmv1: "Windows Media Video 7",
  wmv2: "Windows Media Video 8", wmv3: "Windows Media Video 9", vc1: "VC-1", mjpeg: "Motion JPEG", dvvideo: "DV", prores: "Apple ProRes",
  h263: "H.263", theora: "Theora", rawvideo: "Uncompressed", ffv1: "FFV1 (lossless)", huffyuv: "HuffYUV (lossless)", cinepak: "Cinepak",
  aac: "AAC", mp3: "MP3", mp2: "MPEG audio layer 2", ac3: "Dolby Digital (AC-3)", eac3: "Dolby Digital Plus (E-AC-3)", truehd: "Dolby TrueHD",
  dts: "DTS", flac: "FLAC (lossless)", alac: "Apple Lossless", opus: "Opus", vorbis: "Vorbis", wmav2: "Windows Media Audio", amr_nb: "AMR" };
function mediaRows(m) {
  const codec = (c) => (c ? CODEC_NAMES[c] || (c.startsWith("pcm_") ? `PCM (${t("uncompressed")})` : c.toUpperCase()) : "");
  const rate = (b) => (b ? (b >= 1e6 ? `${(b / 1e6).toFixed(1)} Mb/s` : `${Math.round(b / 1000)} kb/s`) : "");
  const ch = (n, layout) => (n === 1 ? t("mono") : n === 2 ? t("stereo") : n === 6 ? "5.1" : n === 8 ? "7.1" : n ? `${n} ${t("channels")}` : layout || "");
  const rows = [];
  if (m.vcodec) {
    const interlaced = m.field_order && !["progressive", "unknown"].includes(m.field_order);
    rows.push(["Video codec", [codec(m.vcodec), m.vprofile && m.vprofile !== "unknown" ? m.vprofile : ""].filter(Boolean).join(" · ")]);
    if (m.fps) rows.push(["Frame rate", `${+m.fps.toFixed(3)} ${t("frames a second")}${interlaced ? ` (${t("interlaced")})` : ""}`]);
    if (m.width) rows.push(["Picture size", `${m.width} × ${m.height}${m.aspect ? ` (${m.aspect})` : ""}`]);
    if (m.vbitrate) rows.push(["Video bit rate", rate(m.vbitrate)]);
  }
  if (m.duration) rows.push(["Length", funClock(m.duration)]);
  if (m.acodec) rows.push(["Sound", [codec(m.acodec), ch(m.channels, m.layout), m.sample_rate ? `${+(m.sample_rate / 1000).toFixed(1)} kHz` : "", rate(m.abitrate)].filter(Boolean).join(" · ")
    + (m.audio_tracks > 1 ? ` (+${m.audio_tracks - 1} ${t("more")})` : "")]);
  else if (m.vcodec) rows.push(["Sound", t("none")]);
  if (m.subtitle_tracks) rows.push(["Subtitles", `${m.subtitle_tracks} ${t(m.subtitle_tracks === 1 ? "track" : "tracks")}`]);
  if (m.bitrate) rows.push(["Total bit rate", rate(m.bitrate)]);
  if (m.container) rows.push(["Container", m.container]);
  return rows;
}
