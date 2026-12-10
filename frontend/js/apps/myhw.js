// Control Panel > My hardware: the owner's photos of the motherboard, case and drive bays, with pins on them -
// a pin per SATA port, fan or sensor - that show live values and light up when something is wrong.
let CP_FOCUS = null;          // (a port to light up when the page opens, e.g. "sata:9" from a drive's details)

const MYHW_KIND = { sata: "SATA port", card: "Card port", nvme: "M.2 slot", fan: "Fan", temp: "Temperature", note: "Note" };

function myhwPortKey(port) {
  if (!port || port.n == null) return null;
  const k = { sata: "sata", sas: "card", scsi: "card", nvme: "nvme" }[port.kind];
  return k ? `${k}:${port.n}` : null;
}

function myhwShort(key) {
  const [k, n] = String(key || "").split(":");
  return { sata: `SATA ${n}`, card: `${t("Card")} ${n}`, nvme: `M.2 ${n}` }[k] || key;
}

async function myhwShrink(file) {
  // Big phone photos are resized (longest side 2400 px) and saved as JPEG: quicker to show, and the
  // camera's hidden details (location, phone model) are left behind.
  const img = await createImageBitmap(file).catch(() => null);
  if (!img) return file;
  const s = Math.min(1, 2400 / Math.max(img.width, img.height));
  const c = h("canvas", { width: Math.round(img.width * s), height: Math.round(img.height * s) });
  c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
  return await new Promise((res) => c.toBlob((b) => res(b || file), "image/jpeg", 0.88));
}

async function cpMyHardware(p) {
  let data = await API.get("/api/myhardware");
  let cur = data.photos.find((x) => x.has && CP_FOCUS && x.pins.some((q) => q.bind === CP_FOCUS))?.id
    || data.photos.find((x) => x.has)?.id || "board";
  let focus = CP_FOCUS;
  CP_FOCUS = null;
  let editing = false, picked = null;
  const urls = {};
  const root = h("div", { class: "myhw" });
  p.append(root);

  const photo = () => data.photos.find((x) => x.id === cur);
  const savePins = async () => {
    const r = await API.put(`/api/myhardware/photos/${cur}/pins`, { pins: photo().pins });
    photo().pins = r.pins;
  };
  const imgUrl = async (ph) => {
    const key = `${ph.id}:${ph.v}`;
    if (!urls[key]) {
      const r = await fetch(`/api/myhardware/photos/${ph.id}?v=${ph.v}`, { headers: { Authorization: `Bearer ${API.token}` } });
      urls[key] = r.ok ? URL.createObjectURL(await r.blob()) : "";
    }
    return urls[key];
  };

  // What a pin shows now: {state: ok|warn|bad|empty|idle, value, lines}
  const reading = (pin) => {
    const L = data.live;
    if (["sata", "card", "nvme"].includes(pin.kind)) {
      const d = L.ports[pin.bind];
      if (!d) return { state: "empty", value: t("empty"), lines: [t("No drive on this port")] };
      const val = d.asleep ? t("asleep") : d.temp != null ? `${d.temp}°` : d.drive;
      return { state: d.status === "ok" ? "ok" : d.status, value: val,
        lines: [`${d.drive} · ${d.model || ""} · ${fmtBytes(d.size)}`, ...(d.alerts || [])] };
    }
    if (pin.kind === "fan") {
      const f = L.fans[pin.bind];
      if (!f) return { state: "idle", value: "-", lines: [t("This fan isn't reported any more")] };
      return { state: f.rpm === 0 ? "warn" : "ok", value: f.rpm == null ? "-" : `${f.rpm} rpm`, lines: [f.label] };
    }
    if (pin.kind === "temp") {
      const v = pin.bind === "drive" ? L.temps.drive : L.temps.cpu;
      return { state: v == null ? "idle" : v >= 85 ? "bad" : v >= 75 ? "warn" : "ok", value: v == null ? "-" : `${Math.round(v)}°C`,
        lines: [pin.bind === "drive" ? t("Hottest drive") : t("Processor")] };
    }
    return { state: "note", value: "", lines: [] };
  };
  const name = (pin) => pin.label || (["sata", "card", "nvme"].includes(pin.kind) ? myhwShort(pin.bind) : t(MYHW_KIND[pin.kind]));

  // The choices for "what's here?" when a pin is placed: the ports with drives found, then fans, sensors.
  const choices = () => {
    const used = new Set(photo().pins.map((q) => q.bind));
    const ports = Object.entries(data.live.ports).sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }))
      .map(([k, d]) => ({ kind: k.split(":")[0], bind: k, text: `${myhwShort(k)} - ${d.drive}, ${d.model || ""} ${fmtBytes(d.size)}`, used: used.has(k) }));
    const fans = Object.entries(data.live.fans).map(([k, f]) => ({ kind: "fan", bind: k,
      text: `${t("Fan")}: ${f.label}${f.rpm != null ? ` (${f.rpm ? `${f.rpm} rpm` : t("not turning")})` : ""}`, used: used.has(k) }));
    return [...ports, ...fans, { kind: "temp", bind: "cpu", text: t("Processor temperature") }, { kind: "temp", bind: "drive", text: t("Hottest drive temperature") },
      { kind: "sata", bind: "", text: t("An empty SATA port (number)…") }, { kind: "note", bind: "", text: t("Just a label") }];
  };

  const editor = (pin, onDone) => {
    const opts = choices();
    const cur0 = opts.findIndex((o) => o.kind === pin.kind && o.bind === pin.bind && o.bind);
    let sel = cur0 >= 0 ? cur0 : opts.findIndex((o) => !o.used);
    const num = h("input", { type: "number", min: 0, max: 999, style: "width:90px", value: pin.bind?.split(":")[1] || "" });
    const label = h("input", { maxlength: 40, placeholder: t("As printed on the board, e.g. SATA6G_3"), value: pin.label || "" });
    const numRow = h("label", {}, t("Port number (as the NAS counts them)"), num);
    const sync = () => { numRow.hidden = !(opts[sel].kind === "sata" && !opts[sel].bind); };
    const box = h("div", { class: "myhw-pop" },
      h("label", {}, t("What's here?"), h("select", { onchange: (e) => { sel = +e.target.value; sync(); } },
        opts.map((o, i) => h("option", { value: i, selected: i === sel, translate: "no" }, (o.used && i !== cur0 ? "✓ " : "") + o.text)))),
      numRow, h("label", {}, t("Name on the photo (optional)"), label),
      Object.keys(data.live.fans).length ? null : findFans(async () => {
        data = await API.get("/api/myhardware");
        const again = editor(pin, onDone);
        again.style.cssText = box.style.cssText;
        box.replaceWith(again);
        drawSide();
      }),
      h("div", { style: "display:flex;gap:8px;justify-content:space-between" },
        h("button", { class: "btn danger", onclick: () => onDone("delete") }, t("Remove pin")),
        h("span", { style: "display:flex;gap:8px" },
          h("button", { class: "btn", onclick: () => onDone(null) }, t("Cancel")),
          h("button", { class: "btn primary", onclick: () => {
            const o = opts[sel];
            const bind = o.kind === "sata" && !o.bind ? (num.value ? `sata:${+num.value}` : "") : o.bind;
            if (o.kind === "sata" && !bind) return toast(t("Enter the port number"));
            onDone({ ...pin, kind: o.kind, bind, label: label.value.trim() });
          } }, t("Save")))));
    sync();
    return box;
  };

  const stage = h("div", { class: "myhw-stage" });
  const side = h("div", { class: "myhw-side" });

  const drawStage = async () => {
    const ph = photo();
    if (!ph.has) {
      const input = h("input", { type: "file", accept: "image/*", hidden: true, onchange: (e) => upload(e.target.files[0]) });
      const zone = h("div", { class: "myhw-drop", onclick: () => input.click(),
        ondragover: (e) => { e.preventDefault(); zone.classList.add("over"); }, ondragleave: () => zone.classList.remove("over"),
        ondrop: (e) => { e.preventDefault(); zone.classList.remove("over"); upload(e.dataTransfer.files[0]); } },
        svgIcon("cp_myhw", 46),
        h("b", {}, t(`Add a photo of your ${ph.name.toLowerCase()}`)),
        h("span", {}, t("Take it straight on, in good light, with the ports in view. Then place a pin on each port, so an alert can show you exactly which one it means.")),
        h("span", { class: "btn primary" }, t("Choose a photo")), input);
      stage.replaceChildren(zone);
      return;
    }
    const img = h("img", { src: await imgUrl(ph), alt: "", draggable: false });
    const layer = h("div", { class: "myhw-pins" });
    const frame = h("div", { class: "myhw-frame" + (editing ? " editing" : "") }, img, layer);
    frame.addEventListener("click", (e) => {
      if (!editing || e.target.closest(".myhw-pin, .myhw-pop")) return;
      const r = img.getBoundingClientRect();
      const pin = { id: "", x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height, kind: "sata", bind: "", label: "" };
      openEditor(pin, true);
    });
    const openEditor = (pin, isNew) => {
      frame.querySelector(".myhw-pop")?.remove();
      const box = editor(pin, async (res) => {
        box.remove();
        if (res === null) return;
        if (res === "delete") ph.pins = ph.pins.filter((q) => q !== pin);
        else if (isNew) ph.pins.push(res);
        else Object.assign(pin, res);
        await act(savePins);
        draw();
      });
      if (pin.x > 0.5) box.style.right = `${Math.max(0, 100 - pin.x * 100 - 2)}%`; else box.style.left = `${Math.max(0, pin.x * 100 - 2)}%`;
      if (pin.y > 0.5) box.style.bottom = `${100 - pin.y * 100 + 3}%`; else box.style.top = `${pin.y * 100 + 3}%`;
      frame.append(box);
      box.querySelector("select").focus();
    };
    for (const pin of ph.pins) {
      const rd = reading(pin);
      const hot = focus && pin.bind === focus;
      // Ports often sit side by side: a crowded pin shows its label only when it matters (a problem, hovered, picked).
      const crowd = ph.pins.some((q) => q !== pin && Math.abs(q.x - pin.x) < 0.14 && Math.abs(q.y - pin.y) < 0.05);
      const cls = `myhw-pin s-${rd.state}${hot ? " focus" : ""}${picked === pin.id ? " picked" : ""}${crowd ? " crowd" : ""}${pin.x > 0.6 ? " left" : ""}`;
      const el = h("div", { class: cls, "data-id": pin.id,
        style: `left:${pin.x * 100}%;top:${pin.y * 100}%`, title: [name(pin), ...rd.lines].join("\n") },
        h("i"), h("span", { class: "tag", translate: "no" }, h("b", {}, name(pin)), rd.value ? h("em", {}, rd.value) : null));
      el.addEventListener("pointerdown", (e) => {
        if (!editing) return;
        e.preventDefault(); e.stopPropagation();
        const r = img.getBoundingClientRect();
        let moved = false;
        const mv = (ev) => {
          moved = true;
          pin.x = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width));
          pin.y = Math.min(1, Math.max(0, (ev.clientY - r.top) / r.height));
          el.style.left = `${pin.x * 100}%`; el.style.top = `${pin.y * 100}%`;
        };
        const up = async () => {
          removeEventListener("pointermove", mv); removeEventListener("pointerup", up);
          if (moved) await act(savePins); else openEditor(pin, false);
        };
        addEventListener("pointermove", mv); addEventListener("pointerup", up);
      });
      el.addEventListener("click", (e) => { e.stopPropagation(); if (!editing) { picked = picked === pin.id ? null : pin.id; draw(); } });
      layer.append(el);
    }
    stage.replaceChildren(frame);
    if (focus) setTimeout(() => frame.querySelector(".myhw-pin.focus")?.scrollIntoView({ block: "center", behavior: "smooth" }), 100);
  };

  const drawSide = () => {
    const ph = photo();
    const order = { bad: 0, warn: 1, ok: 2, empty: 3, idle: 4, note: 5 };
    const rows = ph.pins.map((pin) => [pin, reading(pin)]).sort((a, b) => order[a[1].state] - order[b[1].state]);
    const pinned = new Set(data.photos.flatMap((x) => x.pins.map((q) => q.bind)));
    const loose = Object.entries(data.live.ports).filter(([k]) => !pinned.has(k));
    side.replaceChildren(
      h("div", { class: "myhw-side-title" }, t(ph.has ? "On this photo" : "Found in this NAS")),
      ...(ph.has && !rows.length ? [h("p", { class: "muted" }, t("No pins yet. Choose Place pins, then click the photo where each port is."))] : []),
      ...rows.map(([pin, rd]) => h("button", { class: `myhw-row s-${rd.state}${picked === pin.id || (focus && pin.bind === focus) ? " on" : ""}`,
          onmouseenter: () => stage.querySelector(`.myhw-pin[data-id="${pin.id}"]`)?.classList.add("hover"),
          onmouseleave: () => stage.querySelector(`.myhw-pin[data-id="${pin.id}"]`)?.classList.remove("hover"),
          onclick: () => { picked = picked === pin.id ? null : pin.id; draw(); } },
        h("i"), h("span", {}, h("b", { translate: "no" }, name(pin)), h("small", { translate: "no" }, rd.lines[0] || t(MYHW_KIND[pin.kind]))),
        h("em", { translate: "no" }, rd.value),
        picked === pin.id && rd.lines.length > 1 ? h("div", { class: "myhw-alerts" }, rd.lines.slice(1).map((x) => h("div", {}, x))) : null)),
      loose.length ? h("div", { class: "myhw-side-title", style: "margin-top:14px" }, t("Drives not on a photo yet")) : null,
      ...loose.map(([k, d]) => h("div", { class: `myhw-row loose s-${d.status}` }, h("i"),
        h("span", {}, h("b", { translate: "no" }, myhwShort(k)), h("small", { translate: "no" }, `${d.drive} · ${d.model || ""} · ${fmtBytes(d.size)}`)),
        h("em", { translate: "no" }, d.temp != null ? `${d.temp}°` : ""))),
      loose.length ? h("p", { class: "muted", style: "font-size:12px;margin:8px 2px" },
        t("Not sure which port is which? Storage Manager > Drives > Find this drive makes one drive busy, so you can see or hear it.")) : null);
  };

  const upload = async (file) => {
    if (!file) return;
    if (!file.type.startsWith("image/")) return toast(t("Choose a picture (JPEG, PNG or WebP)"));
    await act(async () => API.raw("PUT", `/api/myhardware/photos/${cur}`, await myhwShrink(file)), t("Photo saved"));
    data = await API.get("/api/myhardware");
    editing = !photo().pins.length;
    draw();
  };

  const draw = () => {
    const ph = photo();
    const fileIn = h("input", { type: "file", accept: "image/*", hidden: true, onchange: (e) => upload(e.target.files[0]) });
    const look = data.board ? h("a", { href: `https://www.google.com/search?tbm=isch&q=${encodeURIComponent(data.board + " motherboard")}`, target: "_blank", rel: "noopener noreferrer" }, t("Look it up") + " ↗") : null;
    const bad = data.photos.flatMap((x) => x.pins).filter((q) => ["bad", "warn"].includes(reading(q).state)).length;
    root.replaceChildren(
      h("div", { class: "myhw-head" },
        h("div", {}, h("h2", { style: "margin:0" }, t("My hardware")),
          h("div", { class: "muted", style: "font-size:12px" }, data.board ? [t("Motherboard") + ": ", h("span", { translate: "no" }, data.board), "  ", look] : t("Your own photos, with a pin on each port"))),
        h("div", { class: "myhw-seg" }, data.photos.map((x) => h("button", { class: x.id === cur ? "on" : "", onclick: () => { cur = x.id; editing = false; picked = null; draw(); } },
          t(x.name), x.pins.some((q) => ["bad", "warn"].includes(reading(q).state)) ? h("i", { class: "dot-bad" }) : null)))),
      h("div", { class: "myhw-tools" },
        ph.has ? h("button", { class: "btn" + (editing ? " primary" : ""), onclick: () => { editing = !editing; draw(); } }, editing ? t("Done") : t("Place pins")) : null,
        ph.has ? h("button", { class: "btn", onclick: () => fileIn.click() }, t("Replace photo")) : null,
        ph.has ? h("button", { class: "btn", onclick: async () => {
          if (!confirm(t("Remove this photo and its pins?"))) return;
          await act(() => API.del(`/api/myhardware/photos/${cur}`), t("Removed"));
          data = await API.get("/api/myhardware"); draw();
        } }, t("Remove")) : null,
        editing ? h("span", { class: "muted", style: "font-size:12px" }, t("Click the photo to place a pin. Drag a pin to move it, click it to change it.")) : null,
        !editing && bad ? h("span", { class: "pill bad" }, `${bad} ${t("need attention")}`) : null, fileIn),
      h("div", { class: "myhw-body" }, stage, side));
    drawStage();
    drawSide();
  };
  draw();

  const tick = setInterval(async () => {
    if (!root.isConnected) { clearInterval(tick); Object.values(urls).forEach((u) => u && URL.revokeObjectURL(u)); return; }
    if (editing || document.hidden) return;
    try { data.live = await API.get("/api/myhardware/live"); } catch { return; }
    drawSide();
    for (const pin of photo().pins) {
      const el = stage.querySelector(`.myhw-pin[data-id="${pin.id}"]`);
      if (!el) continue;
      const rd = reading(pin);
      el.className = el.className.replace(/s-\w+/, `s-${rd.state}`);
      const em = el.querySelector("em");
      if (em) em.textContent = rd.value;
    }
  }, 10000);
  setTimeout(() => { focus = null; }, 15000);
}


// Linux leaves most mainboards' sensor chips alone until asked: try the usual drivers (on request only).
function findFans(after) {
  const msg = h("span", { class: "muted", style: "font-size:12px" }, t("No fans found yet - their sensor needs a driver."));
  const btn = h("button", { class: "btn", onclick: async () => {
    if (!confirm(t("This loads the usual mainboard sensor drivers (Nuvoton, ITE) to find the fans. It is safe on almost every board, but on a rare one it can freeze the NAS - a restart then fixes it, and nothing is changed. Do it when the NAS isn't busy. Look now?"))) return;
    btn.disabled = true; msg.replaceChildren(h("span", { class: "spinner" }), " ", t("Looking…"));
    const r = await API.post("/api/hardware/fans/sensors", {}).catch((e) => ({ error: e.message }));
    btn.disabled = false;
    if (r.error) return msg.replaceChildren(h("span", { class: "err" }, r.error));
    if (r.found && r.fans) { toast(`${t("Found")} ${r.fans} ${t("fan readings")}`); return after(); }
    msg.replaceChildren(h("span", { class: "err" }, r.hint || t("No fan sensors found. Some boards only report fans in the BIOS.")));
  } }, "🌀 " + t("Look for fan sensors"));
  return h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap" }, btn, msg);
}
