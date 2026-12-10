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
      toast(`✨ ${t("Your picture is ready")}: ${j.result.split("/").pop()}`);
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
  let timer = null, lastPrompt = "", second = null, model = d.suggested;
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
        const j = await API.post("/api/photofun", { path, prompt: lastPrompt, path2: second ? second.path : "", model });
        follow(j);
      } catch (e) { toast(e.message); go.disabled = false; }
    } }, "✨ " + t("Make it"));
    body.replaceChildren(h("div", { class: "fun-grid" }, h("div", {}, orig, h("div", { class: "muted", translate: "no", style: "font-size:12px;margin-top:4px;word-break:break-all" }, name)),
      h("div", { style: "display:grid;gap:10px;align-content:start" }, ask, funTips(), ideas, secondLine, pickModel, line,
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
          try { follow(await API.post("/api/photofun", { path, prompt: lastPrompt, path2: second ? second.path : "", model })); } catch (e) { toast(e.message); }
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
