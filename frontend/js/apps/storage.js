// Storage Manager: overview, volumes (RAID 0/1/5/6/10, SHR, SHR-2), disks + SMART.
const TIER_COLORS = ["#1f7a8c", "#3a9fb0", "#6bbac6", "#9bd0d8"];

WM.register("storage", {
  name: "Storage Manager", icon: "🗄️", color: "#1f7a8c", w: 1000, h: 640,
  open(body, win) {
    const side = h("nav", { class: "side tree" });
    const pane = h("div", { class: "pane" });
    body.append(side, pane);
    let current = "overview";
    const item = (key, label, opts = {}) => h("button", { "data-k": key, class: (current === key ? "on " : "") + (opts.sub ? "sub" : ""), onclick: () => go(key) },
      opts.icon ? svgIcon(opts.icon, 16) : null, h("span", { style: "flex:1" }, t(label)),
      opts.dot ? h("span", { class: "dot-status " + opts.dot }) : null);
    async function drawSide() {
      let pools = [];
      try { pools = await API.get("/api/storage/pools"); } catch { /* keep going */ }
      side.replaceChildren(
        item("overview", "Overview", { icon: "cp_info" }),
        item("pools", "Storage", { icon: "storage" }),
        ...pools.map((x) => item(`pool:${x.id}`, x.label, { sub: true, dot: statusClass(x.status) })),
        item("drives", "Drives", { icon: "hdd" }));
    }
    function go(key) {
      current = key;
      const box = h("div");
      pane.replaceChildren(box);
      drawSide();
      if (key === "overview") storageOverview(box, go);
      else if (key === "pools") storagePools(box);
      else if (key === "drives") storageDisks(box, go);
      else if (key.startsWith("pool:")) poolDetail(box, +key.split(":")[1], go);
    }
    win.show = (k) => go({ volumes: "pools", disks: "drives" }[k] || k);
    win.show.pane = pane;
    go("overview");
  },
});

// Erase drives that hold data from elsewhere (an earlier installation, another NAS...).
async function eraseDrives(names, after) {
  const typed = prompt(`Erase ${names.join(", ")}?\n\nEverything on ${names.length > 1 ? "these drives" : "this drive"} is permanently deleted ` +
    `(including any storage pool on ${names.length > 1 ? "them" : "it"}).\n\nType ERASE to confirm:`);
  if (typed === null) return;
  if (typed.trim() !== "ERASE") return toast("Not erased - you need to type ERASE");
  toast(`Erasing ${names.join(", ")}…`);
  await act(() => API.post("/api/storage/disks/erase", { disks: names, confirm: "ERASE" }), `${names.join(", ")} erased - ready for a new storage pool`);
  after();
}

// Pools found on the drives that this installation doesn't know yet (reinstall, drives moved from another box).
function foreignCard(f, go) {
  return h("div", { class: "health-hero warn", style: "margin-bottom:14px;align-items:flex-start" },
    h("div", { class: "hero-icon" }, svgIcon("storage", 26)),
    h("div", { style: "flex:1;display:grid;gap:6px" },
      h("div", { class: "hero-title" }, `Existing storage pool found: ${f.label}`),
      h("div", { class: "muted" }, `${(RAID_LABEL[f.raid] || f.raid)} · ${fmtBytes(f.size)} · ${f.fs || "unknown file system"} · drives ${f.disks.join(", ")}`,
        f.status !== "healthy" ? h("span", { class: "pill warn", style: "margin-left:8px" }, f.status) : null),
      h("div", {}, f.importable
        ? "These drives hold a storage pool from an earlier Cairnstone NAS installation. Import it to get its data and shared folders back, or erase the drives to start fresh."
        : `It can't be imported: ${f.why_not}. You can erase the drives to use them again.`),
      h("div", { class: "toolbar", style: "margin:4px 0 0" },
        f.importable ? h("button", { class: "btn primary", onclick: async (e) => {
          e.target.disabled = true; e.target.textContent = "Importing…";
          try {
            const r = await API.post(`/api/storage/foreign/${f.vg}/import`);
            toast(`Imported ${r.pool.label}` + (r.shares.length ? ` with shared folder(s): ${r.shares.join(", ")}` : ""));
            go("overview");
          } catch (ex) { toast("Error: " + ex.message); e.target.disabled = false; e.target.textContent = "Import"; }
        } }, "Import") : null,
        h("button", { class: "btn danger", onclick: () => eraseDrives(f.disks, () => go("overview")) }, "Erase drives"))));
}

// A volume from a Synology (or another Linux NAS): look inside read-only, then take it over.
function otherCard(v, go) {
  const syno = v.kind === "synology";
  return h("div", { class: "health-hero warn", style: "margin-bottom:14px;align-items:flex-start" },
    h("div", { class: "hero-icon" }, svgIcon("storage", 26)),
    h("div", { style: "flex:1;display:grid;gap:6px" },
      h("div", { class: "hero-title" }, `${syno ? t("Synology volume found") : v.kind === "qnap" ? t("QNAP volume found") : t("Volume from another NAS found")}: ${v.label}`),
      h("div", { class: "muted" }, `${(RAID_LABEL[v.raid] || v.raid)} · ${fmtBytes(v.size)} · ${v.fs || t("unknown file system")} · ${t("drives")} ${v.disks.join(", ")}`,
        v.status !== "healthy" ? h("span", { class: "pill warn", style: "margin-left:8px" }, t(v.status)) : null),
      v.importable ? h("div", {}, t("Its data can be used here as it is, without copying: first look inside (read-only - nothing on the drives changes), then take it over."))
        : h("div", {}, `${t("It can't be opened")}: ${v.why_not}.`),
      v.kind === "qnap" ? h("div", { class: "note", style: "margin:0;font-size:13px" },
        t("Its drives are only read here - nothing is written to them, so they still work in the QNAP afterwards. Volumes in a QNAP storage pool use QNAP's own format, which ordinary Linux can't always open; if it doesn't open, nothing was changed.")) : null,
      v.kind === "qnap" ? null : h("div", { class: "note warn", style: "margin:0;font-size:13px" },
        h("b", {}, t("Before moving drives from a Synology:")), " ",
        t("remove any SSD cache in DSM first (Storage Manager > SSD Cache > Remove) - a read-write cache holds data that isn't on the hard drives yet, and without it the volume can be damaged. Keep a backup: this is the only copy.")),
      v.ssd_cache ? h("div", { class: "err", style: "font-size:13px" }, t("These drives are SSDs - if this was a Synology SSD cache, don't take it over.")) : null,
      h("div", { class: "toolbar", style: "margin:4px 0 0" },
        v.importable ? h("button", { class: "btn primary", onclick: () => otherLook(v, go) }, t("Look inside (read-only)…")) : null)));
}

async function otherLook(v, go) {
  let r;
  try { r = await act(() => API.post(`/api/storage/other/${encodeURIComponent(v.id)}/look`), "Opened read-only"); } catch { return; }
  if (!r) return;
  const pick = new Set(r.folders.filter((f) => f.valid && !f.exists).map((f) => f.name));
  const conf = h("input", { placeholder: "TAKE OVER", autocomplete: "off" });
  const close = modal(`${v.label}`, h("div", { class: "form" },
    h("div", { class: "muted", style: "font-size:13px" }, `${v.fs} ${r.fs_label ? `"${r.fs_label}"` : ""} · ${fmtBytes(r.used)} ${t("used of")} ${fmtBytes(r.size)}`),
    r.how ? h("div", { class: "note warn", style: "margin:0;font-size:13px" }, t("It only opened in a recovery mode (its file system isn't quite consistent) - it can be looked at, but not taken over. Copy what you need from the Synology itself, e.g. with the Migration Assistant.")) : null,
    h("b", {}, t("Folders on it - ticked ones become shared folders")),
    r.folders.length ? h("div", { style: "display:grid;gap:4px;max-height:220px;overflow:auto" }, r.folders.map((f) => h("label", { class: "check" },
      h("input", { type: "checkbox", checked: pick.has(f.name), disabled: !f.valid || f.exists, onchange: (e) => (e.target.checked ? pick.add(f.name) : pick.delete(f.name)) }),
      h("span", { translate: "no" }, f.name), !f.valid ? h("span", { class: "muted" }, ` - ${t("name not usable for a shared folder")}`)
        : f.exists ? h("span", { class: "muted" }, ` - ${t("a shared folder with this name exists")}`) : null)))
      : h("div", { class: "muted" }, t("No folders at the top.")),
    r.system.length ? h("div", { class: "muted", style: "font-size:12px" }, `${t("DSM's own folders stay as they are, not shared")}: ${r.system.join(", ")}`) : null,
    h("div", { class: "note", style: "margin:0;font-size:13px" },
      h("b", {}, t("Taking over")), " ", t("gives its RAID arrays and volume group this NAS's names and mounts it as a volume here; the data stays where it is. The drives won't work in the Synology as they were afterwards. DSM's permissions don't carry over: the shared folders get this NAS's (admins only, until you add users), set in the background. Adding or replacing drives isn't supported for such a volume yet; the RAID repairs itself as usual.")),
    h("label", {}, t("Type TAKE OVER to confirm"), conf)),
    [["Cancel", null], [t("Take over"), async () => {
      try {
        const x = await API.post(`/api/storage/other/${encodeURIComponent(v.id)}/import`, { shares: [...pick], confirm: conf.value });
        toast(`${x.pool.mount}: ${x.shares.length ? x.shares.join(", ") : t("no shared folders")}`);
        close(); go("overview");
      } catch (e) { toast(e.message); }
    }, "danger"]]);
}

async function storageOverview(p, go) {
  const [pools, disks, foreign, other, perms, fc] = await Promise.all([API.get("/api/storage/pools"), API.get("/api/storage/disks"),
    API.get("/api/storage/foreign").catch(() => []), API.get("/api/storage/other").catch(() => []), API.get("/api/storage/other-permissions").catch(() => ({})),
    API.get("/api/forecast").catch(() => null)]);
  p.append(...foreign.map((f) => foreignCard(f, go)), ...other.map((v) => otherCard(v, go)));
  if (perms.state === "running") {
    p.append(h("div", { class: "note", style: "margin-bottom:14px" }, `${t("Setting this NAS's permissions on the folders taken over")} (${(perms.shares || []).join(", ")}) - ${perms.files || 0} ${t("files so far")}`));
    setTimeout(() => p.isConnected && go("overview"), 5000);
  }
  const loose = disks.filter((d) => d.usage === "foreign" && !foreign.some((f) => f.disks.includes(d.name)) && !other.some((v) => v.disks.includes(d.name)));
  if (loose.length) p.append(h("div", { class: "note warn", style: "margin-bottom:14px" },
    `${loose.map((d) => d.name).join(", ")} contain${loose.length > 1 ? "" : "s"} data from another system. Erase ${loose.length > 1 ? "them" : "it"} under Drives to use ${loose.length > 1 ? "them" : "it"} in a storage pool. `,
    h("button", { class: "btn", onclick: () => go("drives") }, "Go to Drives")));
  const bad = pools.filter((x) => statusClass(x.status) === "bad" || statusClass(x.status) === "warn");
  const total = pools.reduce((a, x) => a + (x.total || 0), 0), used = pools.reduce((a, x) => a + (x.used || 0), 0);
  p.append(h("div", { class: "health-hero " + (bad.length ? "warn" : pools.length ? "ok" : "") },
      h("div", { class: "hero-icon" }, bad.length ? "!" : "✓"),
      h("div", {}, h("div", { class: "hero-title" }, bad.length ? "Attention needed" : pools.length ? "Healthy" : "No storage yet"),
        h("div", { class: "muted" }, bad.length ? `${bad.length} storage pool(s) need attention.` : pools.length ? "All storage pools and drives are working well." : "Create a storage pool to start using your drives."))),
    pools.length ? h("div", { class: "stat-row" },
      h("div", { class: "stat" }, h("div", { class: "stat-num" }, fmtBytes(total)), h("div", { class: "muted" }, "total capacity")),
      h("div", { class: "stat" }, h("div", { class: "stat-num" }, fmtBytes(used)), h("div", { class: "muted" }, "used")),
      h("div", { class: "stat" }, h("div", { class: "stat-num" }, String(pools.length)), h("div", { class: "muted" }, "storage pool(s)")),
      h("div", { class: "stat" }, h("div", { class: "stat-num" }, String(disks.filter((d) => !d.system).length)), h("div", { class: "muted" }, "data drive(s)"))) : null,
    h("div", { class: "cards", style: "margin-top:14px" }, pools.map((x) => poolCard(x, fc && fc.volumes.find((v) => v.id === x.id || v.label === x.label), go))),
    h("div", { class: "sm-two" }, bayPanel(disks, pools, go), upcomingPanel(go)),
    fc ? forecastCard(fc, go) : null);
}

// ---------- overview: a picture of the NAS with a light per drive (or the owner's own photo with live pins) ----------

// Each drive's role and light: pool member (the pool's state), hot spare, failed, not used...
function driveRoles(disks, pools) {
  const role = {};
  for (const x of pools) {
    const c = statusClass(x.status);
    x.disks.forEach((d) => (role[d] = { text: x.label, cls: c === "bad" ? "bad" : c === "warn" ? "warn" : "ok" }));
    (x.spares || []).forEach((d) => (role[d] = { text: `${t("Hot spare")} · ${x.label}`, cls: "info" }));
    (x.failed || []).forEach((d) => (role[d] = { text: `${t("Failed")} · ${x.label}`, cls: "bad" }));
  }
  for (const d of disks) {
    if (role[d.name]) continue;
    role[d.name] = d.system ? { text: t("System drive"), cls: "info" }
      : d.usage === "zoned" ? { text: t("Host-managed SMR drive"), cls: "idle" }
      : d.usage === "foreign" ? { text: t("Holds data from another system"), cls: "warn" }
      : { text: t("Not used"), cls: "idle" };
  }
  return role;
}

let SM_PICK = null;     // the drive to open when the Drives page draws (clicked on the overview picture)

function bayPanel(disks, pools, go) {
  const panel = h("div", { class: "card sm-panel" }, h("div", { class: "sm-panel-head" }, h("b", {}, t("Drives in this NAS"))));
  const open = (d) => { SM_PICK = d.name; go("drives"); };
  const role = driveRoles(disks, pools);
  const isM2 = (d) => d.port?.kind === "nvme" || d.name.startsWith("nvme");
  const bays = disks.filter((d) => !isM2(d) && !d.system).sort((a, b) => (a.port?.n ?? 99) - (b.port?.n ?? 99) || a.name.localeCompare(b.name));
  const m2 = disks.filter(isM2).sort((a, b) => (a.port?.n ?? 99) - (b.port?.n ?? 99));
  const temps = {};
  const tip = (d) => [`${d.name} · ${d.model || t("Unknown model")} · ${fmtBytes(d.size)}`, role[d.name].text, d.port ? d.port.label : ""].filter(Boolean).join("\n");
  const bay = (d, i) => {
    const tt = h("span", { class: "sm-bay-temp" });
    temps[d.name] = tt;
    return h("button", { class: `sm-bay s-${role[d.name].cls}`, title: tip(d), onclick: () => open(d) },
      h("i", { class: "sm-led" }), h("span", { class: "sm-bay-grip" }), h("b", {}, d.port ? portShort(d.port).replace(/^SATA /, "") : String(i + 1)), tt);
  };
  const drawn = h("div", { class: "sm-picture" },
    bays.length ? h("div", { class: "sm-chassis" },
      h("div", { class: "sm-chassis-name", id: "sm-host" }, t("This NAS")),
      h("div", { class: "sm-bays", style: `grid-template-columns:repeat(${Math.min(bays.length, 8)}, 1fr)` }, bays.map(bay)),
      h("div", { class: "sm-feet" }, h("span"), h("span"))) : h("p", { class: "muted" }, t("No data drives yet.")),
    m2.length ? h("div", { class: "sm-m2" }, h("div", { class: "sm-chassis-name" }, t("M.2 slots")),
      h("div", { class: "sm-m2-board" }, m2.map((d, i) => h("button", { class: `sm-stick s-${role[d.name].cls}`, title: tip(d), onclick: () => open(d) },
        h("i", { class: "sm-led" }), h("b", {}, String(d.port?.n ?? i + 1)))))) : null);
  const legend = h("div", { class: "sm-legend muted" },
    [["ok", "In a healthy pool"], ["warn", "Needs attention"], ["bad", "Failed"], ["info", "Spare or system"], ["idle", "Not used"]]
      .map(([c, l]) => h("span", {}, h("i", { class: `sm-dot s-${c}` }), t(l))));
  const body = h("div", {}, drawn, legend);
  panel.append(body);
  API.get("/api/system/info").then((i) => { const el = panel.querySelector("#sm-host"); if (el && i.hostname) el.textContent = i.hostname; }).catch(() => {});
  for (const d of bays) {
    API.get(`/api/storage/disks/${d.name}/smart?let_sleep=true`).then((s) => {
      temps[d.name].textContent = s.asleep ? "💤" : s.temperature != null ? `${s.temperature}°` : "";
      if (s.temperature >= 55) temps[d.name].classList.add("hot");
    }).catch(() => {});
  }
  // Their own photo, when they have put one in My hardware (drive bays first, then the case, then the board)
  API.get("/api/myhardware").then(async (m) => {
    const ph = ["bays", "case", "board"].map((k) => m.photos.find((x) => x.id === k && x.has && x.pins.some((q) => ["sata", "card", "nvme"].includes(q.kind)))).find(Boolean);
    if (!ph) return;
    const r = await fetch(`/api/myhardware/photos/${ph.id}?v=${ph.v}`, { headers: { Authorization: `Bearer ${API.token}` } });
    if (!r.ok) return;
    const img = h("img", { src: URL.createObjectURL(await r.blob()), alt: "", draggable: false });
    const layer = h("div", { class: "myhw-pins" });
    for (const pin of ph.pins) {
      const dr = m.live.ports[pin.bind];
      const drive = ["sata", "card", "nvme"].includes(pin.kind);
      if (!drive && pin.kind !== "fan") continue;
      const f = pin.kind === "fan" ? m.live.fans[pin.bind] : null;
      const st = drive ? (dr ? dr.status : "empty") : (!f ? "idle" : f.rpm === 0 ? "warn" : "ok");
      const val = drive ? (dr ? (dr.asleep ? t("asleep") : dr.temp != null ? `${dr.temp}°` : dr.drive) : t("empty")) : f?.rpm != null ? `${f.rpm} rpm` : "-";
      const label = pin.label || (drive ? myhwShort(pin.bind) : f?.label || t("Fan"));
      const crowd = ph.pins.some((q) => q !== pin && Math.abs(q.x - pin.x) < 0.14 && Math.abs(q.y - pin.y) < 0.05);
      const d = dr && disks.find((x) => x.name === dr.drive);
      layer.append(h("div", { class: `myhw-pin s-${st}${crowd ? " crowd" : ""}${pin.x > 0.6 ? " left" : ""}`, style: `left:${pin.x * 100}%;top:${pin.y * 100}%`,
        title: [label, ...(dr ? [`${dr.drive} · ${dr.model || ""} · ${fmtBytes(dr.size)}`, ...(dr.alerts || [])] : [])].join("\n"),
        onclick: () => (d ? open(d) : openControl("myhw")) },
        h("i"), h("span", { class: "tag", translate: "no" }, h("b", {}, label), h("em", {}, val))));
    }
    const photo = h("div", { class: "sm-photo" }, h("div", { class: "myhw-frame" }, img, layer));
    let showPhoto = true;
    try { showPhoto = localStorage.getItem("sm-picture") !== "drawn"; } catch { /* (private window) */ }
    const flip = h("button", { class: "btn small" });
    const apply = () => {
      body.replaceChildren(showPhoto ? photo : drawn, showPhoto ? null : legend);
      flip.textContent = showPhoto ? t("Show drawing") : t("Show my photo");
    };
    flip.onclick = () => { showPhoto = !showPhoto; try { localStorage.setItem("sm-picture", showPhoto ? "photo" : "drawn"); } catch { /* */ } apply(); };
    panel.querySelector(".sm-panel-head").append(flip, h("button", { class: "btn small", onclick: () => openControl("myhw") }, t("Edit pins")));
    apply();
  }).catch(() => {});
  return panel;
}

// ---------- overview: when the routine checks run next ----------
function whenText(ts) {
  const days = Math.round((ts * 1000 - Date.now()) / 86400000);
  const date = new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return days <= 0 ? t("today or tomorrow") : days === 1 ? `${t("tomorrow")} (${date})` : `${t("in")} ${days} ${t("days")} (${date})`;
}

function upcomingPanel(go) {
  const list = h("div", { class: "sm-upcoming" }, h("span", { class: "muted" }, t("Loading…")));
  const panel = h("div", { class: "card sm-panel" }, h("div", { class: "sm-panel-head" }, h("b", {}, t("Coming up"))), list,
    h("div", { class: "muted", style: "font-size:12px;margin-top:10px" },
      t("Both run on their own, at low priority, and the NAS stays usable. Change them on a pool's page and on Drives.")));
  API.get("/api/storage/upcoming").then((u) => {
    const row = (icon, what, when, off, key) => h("button", { class: "sm-up-row" + (off ? " off" : ""), onclick: () => go(key) },
      h("span", { class: "sm-up-icon" }, icon), h("span", { style: "flex:1" }, h("b", {}, what), h("div", { class: "muted" }, when)));
    const rows = [];
    if (u.scrub_schedule === "off") rows.push(row("🧹", t("Data scrubbing"), t("Off"), true, "pools"));
    for (const s of u.scrub) rows.push(row("🧹", `${t("Data scrubbing")} · ${s.label}`,
      s.running ? t("Running now") : `${whenText(s.next)} · ${t(u.scrub_schedule === "quarterly" ? "every 3 months" : "every month")}`, false, `pool:${s.pool}`));
    if (!u.smart_on) rows.push(row("🩺", t("Drive self-tests"), t("Off"), true, "drives"));
    else {
      rows.push(row("🩺", t("Quick self-test, every drive"), `${whenText(u.short)} · ${t("every week")}`, false, "drives"));
      rows.push(row("🔬", t("Full self-test, every drive"), `${whenText(u.long)} · ${t("every month")}`, false, "drives"));
    }
    list.replaceChildren(...(rows.length ? rows : [h("span", { class: "muted" }, t("Nothing scheduled."))]));
  }).catch(() => list.replaceChildren(h("span", { class: "muted" }, "-")));
  return panel;
}

// Forecasts (forecast.py): when each volume fills up, drives whose warning signs are rising.
function fcWhen(v) {
  if (!v) return null;
  if (v.full_at) {
    const d = new Date(v.full_at * 1000);
    const when = v.days_left < 60 ? `${Math.round(v.days_left)} ${t("days")}` : d.toLocaleDateString(undefined, { month: "long", year: "numeric" });
    const young = (v.days_of_history || 0) < 14;     // (forecast.SETTLED_DAYS: maybe just the first big copy)
    return h("div", { class: "fc-line " + (v.days_left < 14 && !young ? "bad" : v.days_left < 60 ? "warn" : "") },
      "📈 ", t("Full in about"), " ", h("b", {}, when), ` · ${t("growing")} ${fmtBytes(v.per_day)}/${t("day")}`,
      young && v.days_left < 60 ? h("div", { class: "fc-hint" }, t("Just copied a lot on? This settles by itself after about a week of normal use.")) : null);
  }
  return h("div", { class: "fc-line muted" }, "📈 ", v.note === "not filling up" ? t("Steady - not filling up") + (v.per_day ? ` (${fmtBytes(Math.max(v.per_day, 0))}/${t("day")})` : "")
    : `${t("Forecast after a week of history")} (${v.days_of_history} ${t("days so far")})`);
}

function forecastCard(fc, go) {
  const flagged = fc.drives.filter((d) => d.findings.length);
  const days = Math.max(0, ...fc.drives.map((d) => d.days));
  return h("div", { class: "card fc-card", style: "margin-top:14px" },
    h("div", { style: "display:flex;align-items:center;gap:8px" }, h("b", {}, t("Drive trends")),
      h("span", { class: "pill " + (flagged.length ? (flagged.some((d) => d.findings.some((f) => f.level === "critical")) ? "bad" : "warn") : "ok") },
        flagged.length ? `${flagged.length} ${t("to watch")}` : t("nothing worrying"))),
    h("div", { class: "muted", style: "font-size:12px" }, t("Every drive's warning signs (bad sectors, read errors, cable errors, SSD wear) are noted each day. A count that keeps rising says more than one that is merely not zero - you hear about it before the drive gives up."),
      " ", days < 7 ? `(${days} ${t("days of history so far")})` : ""),
    flagged.length ? h("div", { style: "display:grid;gap:8px" }, flagged.map((d) => h("div", { class: "fc-drive" },
      h("div", {}, h("b", {}, d.name), h("span", { class: "muted" }, `  ${d.model} · ${d.serial}`)),
      d.findings.map((f) => h("div", { class: "fc-finding " + f.level }, h("b", {}, f.title[0].toUpperCase() + f.title.slice(1)), " - ", f.detail)),
      fcSpark(d)))) : null,
    h("div", {}, h("button", { class: "btn", onclick: () => go("drives") }, t("All drives"))));
}

function fcSpark(d) {
  // the counter that triggered, last 90 days, as a small line
  const key = (d.findings[0] || {}).key;
  const ser = key === "wear" ? d.series.percentage_used : d.series[key] || [];
  if (!ser || ser.length < 2) return null;
  const xs = ser.map((p) => p[0]), ys = ser.map((p) => p[1] ?? 0);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y1 = Math.max(...ys, 1);
  const pts = ser.map((p) => `${((p[0] - x0) / Math.max(x1 - x0, 1) * 300).toFixed(1)},${(40 - (p[1] ?? 0) / y1 * 36).toFixed(1)}`).join(" ");
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 300 42"); svg.setAttribute("class", "fc-spark");
  const pl = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  pl.setAttribute("points", pts); svg.append(pl);
  return h("div", { style: "display:flex;gap:8px;align-items:center" }, svg, h("span", { class: "muted", style: "font-size:11px" }, `${ys[0]} → ${ys[ys.length - 1]}`));
}

// Btrfs's error counters per device, and recent kernel I/O errors. "Mark as seen" keeps a baseline (the counters stay).
const ERR_LABEL = { write_io_errs: "Write errors", read_io_errs: "Read errors", flush_io_errs: "Flush errors",
  corruption_errs: "Checksum errors", generation_errs: "Lost writes" };
function errorsSection(e, id, reload) {
  const devs = Object.entries(e.devices || {});
  const anyNew = Object.keys(e.new || {}).length > 0 || (e.kernel || []).length > 0;
  return [
    h("h3", { class: "section-title" }, "Disk errors"),
    devs.length ? h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, t("Device")), Object.values(ERR_LABEL).map((l) => h("th", {}, t(l))))),
      h("tbody", {}, devs.map(([dev, c]) => h("tr", {}, h("td", { class: "mono" }, dev.replace("/dev/", "")),
        Object.keys(ERR_LABEL).map((k) => {
          const up = (e.new?.[dev] || {})[k];
          return h("td", {}, up ? h("span", { class: "pill " + (["read_io_errs", "flush_io_errs"].includes(k) ? "warn" : "bad") },
            `${c[k] || 0} (+${up})`) : String(c[k] || 0));
        }))))) : h("div", { class: "muted" }, t("No error counters yet.")),
    (e.kernel || []).length ? [h("div", { style: "margin-top:8px" }, h("b", {}, t("Kernel messages in the last 24 hours"))),
      h("pre", { class: "mono", style: "white-space:pre-wrap;font-size:12px;max-height:200px;overflow:auto;background:var(--panel-2);padding:10px;border-radius:8px" }, e.kernel.map((k) => `${new Date(k.t * 1000).toLocaleString()}  ${k.line}`).join("\n"))] : null,
    h("div", { class: "toolbar", style: "margin:6px 0" },
      h("button", { class: "btn", disabled: !anyNew, onclick: async () => { await act(() => API.post(`/api/storage/pools/${id}/errors/seen`), "Marked as seen"); reload(); } }, t("Mark as seen"))),
    h("div", { class: "muted", style: "font-size:12px" }, t("Btrfs counts every read, write and checksum error per drive for the life of the pool. New errors raise an alert; Mark as seen keeps today's numbers as the starting point.")),
  ];
}

// One storage pool: summary, info, data scrubbing, drives.
async function poolDetail(p, id, go) {
  const [pools, disks] = await Promise.all([API.get("/api/storage/pools"), API.get("/api/storage/disks")]);
  const x = pools.find((q) => q.id === id);
  if (!x) return p.append(h("p", { class: "muted" }, "This storage pool no longer exists."));
  const scrub = await API.get(`/api/storage/pools/${id}/scrub`).catch(() => ({ supported: false }));
  const parity = await API.get(`/api/storage/pools/${id}/parity`).catch(() => ({ supported: false }));
  const errs = await API.get(`/api/storage/pools/${id}/errors`).catch(() => ({ supported: false }));
  const raidSpeed = (await API.get("/api/storage/raid-sync-speed").catch(() => ({ speed: "low" }))).speed;
  // unused space on bigger drives (after replacing drives): offer to put it to work
  const expandBanner = h("div");
  API.get(`/api/storage/pools/${id}/expansion`).then((e) => {
    if (!e.gain) return;
    expandBanner.replaceChildren(h("div", { class: "note", style: "margin-bottom:12px" },
      h("b", {}, `${fmtBytes(e.gain)} ${t("of unused space can be added to this pool")}`), " ",
      t("- the drives are bigger than the pool uses. Growing runs in the background; the volume stays usable."), " ",
      h("button", { class: "btn primary", disabled: !!e.busy, title: e.busy ? t("Wait until the rebuild/reshape has finished") : "", onclick: async () => {
        if (!confirm(t("Grow the pool into the unused space now?"))) return;
        await act(() => API.post(`/api/storage/pools/${id}/expand`), "Expanding - this runs in the background"); reload();
      } }, "Expand")));
  }).catch(() => {});
  // the pool didn't start at boot: say why, and offer to start it
  const startBanner = h("div");
  if (x.status === "not available") API.get(`/api/storage/pools/${id}/start-check`).then((c) => {
    const behind = c.arrays.flatMap((a) => a.behind.filter((b) => b.close).map((b) => `${b.dev.replace("/dev/", "")}: ${Math.max(1, Math.round(b.secs / 60))} min`));
    const missing = Math.max(0, ...c.arrays.map((a) => a.missing));
    const text = c.how === "no"
      ? t("Some of this pool's drives aren't detected, so it can't start. Check that every drive is seated and its cable and power are connected, then restart the NAS. Nothing has been changed on the drives.")
      : c.how === "force"
        ? `${t("This pool didn't start because some drives are a little behind the others - usually a drive was taken out and put back, or dropped off its cable for a moment. Bringing it back online takes them back in.")} (${behind.join(", ")})`
        : t("This pool's drives are all here but it didn't start by itself.");
    startBanner.replaceChildren(h("div", { class: "note warn", style: "margin-bottom:12px" },
      h("b", {}, t("Volume not available")), " ", text,
      missing && c.how !== "no" ? " " + t("It runs without protection until the missing drive is replaced - use Repair afterwards.") : "",
      c.how === "no" ? null : h("div", { style: "margin-top:8px" }, h("button", { class: "btn primary", onclick: async () => {
        if (c.how === "force" && !confirm(t("Take the drives that are a little behind back in and start the pool? Files written in the last minutes before they dropped out may need checking - run Data scrubbing afterwards."))) return;
        if (await act(() => API.post(`/api/storage/pools/${id}/start`, { force: c.how === "force" }), "Volume is back online")) reload();
      } }, t("Bring back online")))));
  }).catch(() => {});
  const pct = x.total ? Math.round((x.used / x.total) * 100) : 0;
  const cls = statusClass(x.status);
  const tol = { basic: "none", raid0: "none", raid1: "all but one drive", raid5: "1 drive", raid6: "2 drives", raid10: "1 drive per mirror pair", shr: "1 drive", shr2: "2 drives" }[x.raid];
  const byName = Object.fromEntries(disks.map((d) => [d.name, d]));
  const rows = [...x.disks.map((d) => [d, "Member"]), ...(x.spares || []).map((d) => [d, "Hot spare"]), ...(x.failed || []).map((d) => [d, "Failed"])];
  const reload = () => go(`pool:${id}`);
  const row = (k, v) => h("tr", {}, h("th", { style: "width:200px" }, k), h("td", {}, v));
  const scrubText = !scrub.supported ? "Not available (ext4)" : scrub.state === "running" ? `Running… ${scrub.rate || ""}` :
    scrub.state === "finished" ? `Finished ${scrub.started || ""} · ${scrub.errors || ""}` : scrub.state === "aborted" ? "Stopped before finishing" : "Never run";
  p.append(
    h("div", { class: "pool-head" },
      h("div", { class: "pool-icon " + cls }, appTile("storage", 44)),
      h("div", { style: "flex:1;min-width:0" },
        h("div", {}, h("b", { style: "font-size:17px" }, x.label), "  ", h("span", { class: "pill " + cls }, x.status)),
        h("div", { class: "muted" }, `${x.zoned ? t("Archive pool (SMR drive)") : RAID_LABEL[x.raid]} · ${(x.fs || "btrfs").toUpperCase()} · ${x.mount}`),
        h("div", { class: "bar", style: "margin-top:8px" }, h("div", { style: `width:${pct}%` })),
        h("div", { class: "muted", style: "font-size:12px;margin-top:4px" }, `${fmtBytes(x.used)} used of ${fmtBytes(x.total)} (${pct}%)`))),
    h("div", { class: "toolbar", style: "margin:14px 0" },
      x.zoned ? null : h("button", { class: "btn" + (x.status === "degraded" ? " primary" : ""), onclick: () => addDiskDialog(p, x) }, x.status === "degraded" ? "Repair" : "Add drive"),
      ["raid0", "basic"].includes(x.raid) ? null : h("button", { class: "btn", onclick: () => addDiskDialog(p, x, true) }, "Add hot spare"),
      x.failed?.length ? h("button", { class: "btn", onclick: async () => { await act(() => API.post(`/api/storage/pools/${id}/remove-failed`), "Failed drive detached - you can pull it now"); reload(); } }, "Detach failed drive") : null,
      (x.raid === "raid1" && x.disks.length === 2) || x.raid === "raid5" ? h("button", { class: "btn", onclick: () => changeRaidDialog(x, disks, reload) }, "Change RAID type") : null,
      h("span", { style: "flex:1" }),
      h("button", { class: "btn danger", onclick: () => {
        const name = h("input", { placeholder: x.label });
        const close = modal(t("Remove storage pool") + " " + x.label, h("div", { class: "form" },
          h("div", { class: "note warn" }, t("Everything on this pool is erased and its drives become empty. This can't be undone. (Not possible while shared folders, LUNs, the Backup Vault or Docker still use it.)")),
          h("label", {}, t("Type the pool's name to confirm"), name)), [["Cancel", null, ""], ["Remove pool", async () => {
            await act(() => API.call("DELETE", `/api/storage/pools/${id}`, { confirm: name.value }), "Storage pool removed");
            close(); go("overview");
          }, "danger"]]);
      } }, "Remove pool")),
    startBanner,
    expandBanner,
    h("h3", { class: "section-title" }, "Info"),
    h("table", { class: "kv" },
      row("RAID type", x.zoned ? t("Archive pool - one host-managed SMR drive, no second copy. Keep a backup of what matters elsewhere.") : `${RAID_LABEL[x.raid]} - survives ${tol} failing`),
      row("File system", (x.fs || "btrfs") === "btrfs" ? "Btrfs (snapshots, checksums, compression)" : "ext4"),
      row("Capacity", `${fmtBytes(x.total)} (${fmtBytes(x.total - x.used)} free)`),
      row("Location", h("span", { class: "mono" }, x.mount))),
    h("h3", { class: "section-title" }, "SSD cache"),
    x.zoned ? h("p", { class: "muted" }, t("Not for an archive pool on an SMR drive.")) : cacheSection(x, disks, reload),
    h("h3", { class: "section-title" }, "Data scrubbing"),
    h("table", { class: "kv" },
      row("Status", scrubText),
      scrub.duration ? row("Duration", scrub.duration) : null,
      scrub.supported ? row("Schedule", h("select", { onchange: (e) => act(() => API.put("/api/storage/scrub-schedule", { schedule: e.target.value }), "Schedule saved") },
        [["off", "Off"], ["monthly", "Every month (recommended)"], ["quarterly", "Every 3 months"]].map(([v, l]) => h("option", { value: v, selected: scrub.schedule === v }, l)))) : null,
      scrub.supported ? row("", h("button", { class: "btn", disabled: scrub.state === "running", onclick: async () => { await act(() => API.post(`/api/storage/pools/${id}/scrub`), "Data scrubbing started"); reload(); } }, "Run now")) : null),
    h("div", { class: "muted", style: "font-size:12px" }, "Scrubbing reads all data and repairs silent corruption from the RAID redundancy."),
    errs.supported ? errorsSection(errs, id, reload) : null,
    parity.supported ? [
      h("h3", { class: "section-title" }, "RAID consistency check"),
      h("table", { class: "kv" }, parity.arrays.map((a) => row(h("span", { translate: "no" }, `${a.md} (${a.level})`),
        a.action === "check" ? `${t("Checking…")} ${a.progress != null ? Math.round(a.progress * 100) + "%" : ""}`
          : a.action !== "idle" ? `${t("Busy")}: ${a.action}${a.progress != null ? " " + Math.round(a.progress * 100) + "%" : ""}`
          : a.mismatch ? h("span", { class: "pill warn" }, `${a.mismatch} ${t("sectors didn't match - run Data scrubbing")}`)
          : a.last ? `${t("Consistent")} · ${t("last checked")} ${new Date(a.last).toLocaleString()}` : t("Not checked yet")))),
      h("div", { class: "toolbar", style: "margin:4px 0" },
        parity.arrays.some((a) => a.action === "check")
          ? h("button", { class: "btn", onclick: async () => { await act(() => API.del(`/api/storage/pools/${id}/parity`), "Check stopped"); reload(); } }, t("Stop check"))
          : h("button", { class: "btn", disabled: parity.arrays.some((a) => a.action !== "idle"), onclick: async () => { await act(() => API.post(`/api/storage/pools/${id}/parity`), "Check started"); reload(); } }, t("Check now"))),
      h("div", { class: "muted", style: "font-size:12px" }, "Reads every drive and compares each block with its RAID parity or mirror copy - it changes nothing. Debian also runs it once a month. Data scrubbing (above) checks the files themselves."),
      h("table", { class: "kv", style: "margin-top:8px" }, row(t("RAID sync speed"), h("select", { onchange: (e) => act(() => API.put("/api/storage/raid-sync-speed", { speed: e.target.value }), "Saved") },
        [["low", t("Lower impact on the NAS (recommended)")], ["fast", t("As fast as possible")]].map(([v, l]) => h("option", { value: v, selected: raidSpeed === v }, l))))),
      h("div", { class: "muted", style: "font-size:12px" }, t("For a new pool's first sync and for checks: at full speed they can stall VMs and programs that write in small pieces. A rebuild after a failed drive always runs at full speed (the pool is unprotected until it finishes)."))] : null,
    h("h3", { class: "section-title" }, "Drives"),
    h("table", {},
      h("tr", {}, h("th", {}, "Drive"), h("th", {}, "Model"), h("th", {}, "Size"), h("th", {}, "Role"), h("th", {}, "")),
      rows.map(([d, role]) => h("tr", {},
        h("td", {}, h("span", { style: "display:inline-flex;gap:8px;align-items:center" }, svgIcon(byName[d]?.rota === false ? "ssd" : "hdd", 18), h("b", {}, d))),
        h("td", { class: "muted" }, byName[d]?.model || ""),
        h("td", {}, byName[d] ? fmtBytes(byName[d].size) : ""),
        h("td", {}, h("span", { class: "pill " + (role === "Failed" ? "bad" : role === "Hot spare" ? "info" : "ok") }, role)),
        h("td", {}, role === "Hot spare" ? h("button", { class: "btn", onclick: async () => {
          if (!confirm(`Remove hot spare ${d}?`)) return;
          await act(() => API.post(`/api/storage/pools/${id}/spare/remove`, { disk: d }), "Hot spare removed"); reload();
        } }, "Remove") : role === "Member" && !["raid0", "basic"].includes(x.raid) ? h("button", { class: "btn", title: t("Swap this drive for another (e.g. bigger) one without losing protection"),
          onclick: () => replaceDialog(x, d, disks, reload) }, "Replace") : null)))));
}

// Replace a working drive (hot replace: the pool stays protected while it copies).
function replaceDialog(pool, old, disks, reload) {
  const oldSize = disks.find((d) => d.name === old)?.size || 0;
  const free = disks.filter((d) => d.usage === "free" && !d.system && d.size >= oldSize);
  if (!free.length) return toast(t("Connect a free drive at least as large as") + ` ${old} (${fmtBytes(oldSize)})`);
  const sel = h("select", {}, free.map((d) => h("option", { value: d.name }, `${d.name} - ${d.model || ""} (${fmtBytes(d.size)})`)));
  const close = modal(t("Replace") + " " + old, h("div", { class: "form" },
    h("div", { class: "muted", style: "font-size:13px" }, t("Everything on the new drive is erased. The data is copied over while the pool stays fully protected; then the old drive is free to remove. If all drives get bigger, use Expand afterwards to use the extra space.")),
    h("label", {}, "New drive", sel)), [["Cancel", null, ""], ["Replace", async () => {
      const r = await act(() => API.post(`/api/storage/pools/${pool.id}/replace`, { old, new: sel.value }));
      close(); if (r) toast(r.note); reload();
    }, "primary"]]);
}

function changeRaidDialog(pool, disks, reload) {
  const target = pool.raid === "raid1" ? "raid5" : "raid6";
  const big = Math.max(...pool.disks.map((n) => disks.find((d) => d.name === n)?.size || 0));
  const free = disks.filter((d) => d.usage === "free" && !d.system && d.size >= big);
  const text = target === "raid5" ? t("RAID 1 → RAID 5: a third drive is added and the pool grows by one drive's capacity. It still survives one failing drive.")
    : t("RAID 5 → RAID 6: one more drive is added; the pool then survives two failing drives (capacity stays the same).");
  if (!free.length) return toast(t("Connect a free drive at least as large as the pool's largest drive"));
  const sel = h("select", {}, free.map((d) => h("option", { value: d.name }, `${d.name} - ${d.model || ""} (${fmtBytes(d.size)})`)));
  const close = modal(t("Change RAID type"), h("div", { class: "form" }, h("div", { class: "muted", style: "font-size:13px" }, text,
    " ", t("The conversion runs in the background and can take many hours; the volume stays usable.")), h("label", {}, "Drive to add", sel)), [
    ["Cancel", null, ""], ["Convert", async () => {
      const r = await act(() => API.post(`/api/storage/pools/${pool.id}/change-raid`, { level: target, disk: sel.value }));
      close(); if (r) toast(r.note); reload();
    }, "primary"]]);
}

// SSD cache: read-only (1-4 drives, safe) or read-write (2 mirrored drives).
function cacheSection(x, disks, reload) {
  const c = x.cache;
  const row = (k, v) => h("tr", {}, h("th", { style: "width:200px" }, k), h("td", {}, v));
  if (c) {
    return h("div", {}, h("table", { class: "kv" },
      row("Mode", c.mode === "writeback" ? "Read-write" : "Read-only"),
      row("Layout", c.disks.length < 2 ? "Single drive" : c.level === "0" ? "Striped (RAID 0) - no redundancy" : "Mirrored (RAID 1) - redundant"),
      row("Drives", c.disks.join(", ")),
      row("Size", fmtBytes(c.size || 0)),
      row("Cache in use", `${c.used_pct ?? 0}%`),
      row("Read hit rate", c.hit_rate == null ? "no reads yet" : `${c.hit_rate}%`),
      c.mode === "writeback" ? row("Not yet written to drives", c.dirty ? `${c.dirty} block(s)` : "nothing") : null,
      row("", h("button", { class: "btn danger", onclick: async (e) => {
        if (!confirm(`Remove the SSD cache from ${x.label}?` + (c.mode === "writeback" ? "\n\nCached writes are first copied to the drives; this can take a few minutes." : ""))) return;
        e.target.disabled = true; e.target.textContent = "Removing…";
        const r = await act(() => API.del(`/api/storage/pools/${x.id}/cache`), "SSD cache removed");
        if (r?.warning) toast(r.warning);
        reload();
      } }, "Remove SSD cache"))));
  }
  const free = disks.filter((d) => d.usage === "free");
  return h("div", {}, h("p", { class: "muted", style: "margin:0 0 8px" },
      "An SSD cache keeps frequently used data on fast drives, which speeds up random reads (databases, virtual machines, many small files)."),
    h("button", { class: "btn", disabled: !free.length, title: free.length ? "" : "No unused drives", onclick: () => cacheWizard(x, free, reload) }, "Create SSD cache"));
}

function cacheWizard(x, free, reload) {
  const st = { mode: "readonly", mirror: true, disks: new Set(free.filter((d) => !d.rota).slice(0, 1).map((d) => d.name)) };
  const err = h("div", { class: "err" });
  const box = h("div", { class: "form" });
  const draw = () => {
    const n = st.disks.size;
    const chosen = free.filter((d) => st.disks.has(d.name));
    const mirrored = st.mode === "readwrite" || st.mirror || n < 2;
    const size = mirrored ? Math.min(...chosen.map((d) => d.size)) : chosen.reduce((a, d) => a + d.size, 0);
    box.replaceChildren(
      h("label", { class: "check" }, h("input", { type: "radio", name: "cm", checked: st.mode === "readonly", onchange: () => { st.mode = "readonly"; draw(); } }),
        h("div", {}, h("b", {}, "Read-only cache"), h("div", { class: "muted" }, "Speeds up reads. All data also stays on the pool's drives, so a failing SSD never loses data. 1–4 drives; mirror them to keep the cache running when one fails."))),
      h("label", { class: "check" }, h("input", { type: "radio", name: "cm", checked: st.mode === "readwrite", onchange: () => { st.mode = "readwrite"; draw(); } }),
        h("div", {}, h("b", {}, "Read-write cache"), h("div", { class: "muted" }, "Speeds up reads and writes. Needs exactly 2 drives, mirrored, because writes live on the SSDs until they are copied to the pool."))),
      h("div", { class: "muted" }, "Drives (everything on them is erased):"),
      h("div", { class: "disk-pick" }, free.map((d) => h("label", {},
        h("input", { type: "checkbox", checked: st.disks.has(d.name), onchange: (e) => { e.target.checked ? st.disks.add(d.name) : st.disks.delete(d.name); draw(); } }),
        h("span", {}, `${d.name} – ${d.model || "Unknown"}`), h("span", { class: "muted" }, fmtBytes(d.size)),
        h("span", { class: "pill" + (d.rota ? " warn" : " ok") }, d.rota ? "HDD" : "SSD")))),
      chosen.some((d) => d.rota) ? h("div", { class: "note warn" }, "A hard drive as cache gives little or no speed-up. (Virtual disks in VMware often report as HDD even on an SSD; that's fine for testing.)") : null,
      st.mode === "readwrite" && n !== 2 ? h("div", { class: "note warn" }, "Choose exactly 2 drives for a read-write cache.") : null,
      st.mode === "readonly" && n >= 2 ? h("div", {},
        h("label", { class: "check" }, h("input", { type: "radio", name: "cl", checked: st.mirror, onchange: () => { st.mirror = true; draw(); } }),
          h("div", {}, h("b", {}, "Mirror (RAID 1)"), h("div", { class: "muted" }, "Redundant: the cache keeps working if an SSD fails. Size of one drive."))),
        h("label", { class: "check" }, h("input", { type: "radio", name: "cl", checked: !st.mirror, onchange: () => { st.mirror = false; draw(); } }),
          h("div", {}, h("b", {}, "Stripe (RAID 0)"), h("div", { class: "muted" }, "More cache space (all drives added up), no redundancy. If an SSD fails, the pool can show read errors until you remove the cache; no data is lost.")))) : null,
      st.mode === "readwrite" ? h("div", { class: "muted" }, "Layout: mirrored (RAID 1) - required for a read-write cache.") : null,
      n ? h("div", {}, `Cache size: `, h("b", {}, fmtBytes(size))) : null);
  };
  draw();
  modal(`Create SSD cache for ${x.label}`, h("div", {}, box, err), [
    ["Cancel", null],
    ["Create", async (e) => {
      err.textContent = "";
      if (!st.disks.size) return (err.textContent = "Choose at least one drive.");
      if (!confirm(`Erase ${[...st.disks].join(", ")} and use ${st.disks.size > 1 ? "them" : "it"} as SSD cache for ${x.label}?`)) return;
      e.target.disabled = true; e.target.textContent = "Creating…";
      try {
        await API.post(`/api/storage/pools/${x.id}/cache`, { disks: [...st.disks], mode: st.mode, mirror: st.mirror });
        document.querySelectorAll(".wiz").forEach((w) => w.remove());
        toast("SSD cache created"); reload();
      } catch (ex) { err.textContent = ex.message; e.target.disabled = false; e.target.textContent = "Create"; }
    }, "primary"]]);
}

function poolCard(x, fcv, go) {
  const pct = x.total ? Math.round((x.used / x.total) * 100) : 0;
  const cls = statusClass(x.status);
  return h("div", { class: "card sm-vol" + (go ? " click" : ""), onclick: go ? () => go(`pool:${x.id}`) : null },
    h("div", { class: "sm-vol-icon" }, svgIcon("storage", 22), h("span", { class: "dot-status " + cls })),
    h("div", { style: "flex:1;min-width:0" },
      h("div", {}, h("b", {}, x.label), " ", h("span", { class: "pill " + cls }, x.status)),
      h("div", { class: "muted", style: "font-size:12px" }, `${x.mount} · ${RAID_LABEL[x.raid] || x.raid} · ${(x.fs || "btrfs").toUpperCase()} · ${x.disks.length} ${t(x.disks.length === 1 ? "drive" : "drives")}`),
      h("div", { class: "bar", style: "margin:8px 0 4px" }, h("div", { style: `width:${pct}%` })),
      h("div", { style: "font-size:13px" }, h("span", { class: "sm-used" }, fmtBytes(x.used)), h("span", { class: "muted" }, ` ${t("used")}  |  ${fmtBytes(Math.max(0, x.total - x.used))} ${t("free")}`)),
      fcWhen(fcv),
      x.spares?.length ? h("div", { class: "muted", style: "font-size:12px" }, `${t("Hot spare")}: ${x.spares.join(", ")}`) : null,
      x.failed?.length ? h("div", { class: "err" }, `${t("Failed")}: ${x.failed.join(", ")}`) : null));
}

const RAID_LABEL = { basic: "Basic", raid0: "RAID 0", raid1: "RAID 1", raid5: "RAID 5", raid6: "RAID 6", raid10: "RAID 10", shr: "SHR", shr2: "SHR-2" };
const RAID_HELP = {
  shr: "Mixes drive sizes efficiently. Survives 1 drive failure. Recommended.",
  shr2: "Mixes drive sizes. Survives 2 drive failures. 4+ drives.",
  basic: "No protection. One drive, or drives joined end to end.",
  raid0: "Fastest, no protection. Any failure loses everything.",
  raid1: "Mirror. Survives all but one drive failing.",
  raid5: "Survives 1 drive failure. 3+ drives.",
  raid6: "Survives 2 drive failures. 4+ drives.",
  raid10: "Striped mirrors. Fast, survives 1 failure per mirror pair.",
};

async function storagePools(p) {
  const [pools, disks] = await Promise.all([API.get("/api/storage/pools"), API.get("/api/storage/disks").catch(() => [])]);
  const reload = () => { p.replaceChildren(); storagePools(p); };
  const byName = Object.fromEntries(disks.map((d) => [d.name, d]));
  const role = driveRoles(disks, pools);
  p.append(h("div", { style: "display:flex;align-items:center;gap:10px" }, h("h2", { style: "flex:1" }, t("Storage Pools")),
    h("button", { class: "btn primary", onclick: () => createPoolWizard(p) }, "+ " + t("Create"))),
    pools.length ? h("div", { class: "sm-pools" }, pools.map((x) => {
      const pct = x.total ? Math.round((x.used / x.total) * 100) : 0;
      const cls = statusClass(x.status);
      const members = [...x.disks.map((d) => [d, t("Data")]), ...(x.spares || []).map((d) => [d, t("Hot spare")]), ...(x.failed || []).map((d) => [d, t("Failed")])];
      const drv = (name, what) => {
        const d = byName[name] || { name };
        const r = role[name] || { cls: "idle" };
        return h("tr", {},
          h("td", {}, h("span", { class: `sm-dot s-${r.cls}` }), " ", h("b", {}, name)),
          h("td", { class: "muted" }, d.port ? portShort(d.port) : "-"),
          h("td", {}, d.model || "-"), h("td", {}, d.size ? fmtBytes(d.size) : "-"),
          h("td", {}, what === t("Hot spare") ? h("span", {}, what, " ", h("a", { href: "#", title: t("Remove hot spare"), onclick: async (e) => {
            e.preventDefault();
            if (!confirm(`Remove hot spare ${name} from ${x.label}?`)) return;
            await act(() => API.post(`/api/storage/pools/${x.id}/spare/remove`, { disk: name }), "Hot spare removed"); reload();
          } }, "✕")) : what === t("Failed") ? h("span", { class: "err" }, what, " ", h("a", { href: "#", onclick: async (e) => {
            e.preventDefault(); await act(() => API.post(`/api/storage/pools/${x.id}/remove-failed`), "Failed drive detached - you can pull it now"); reload();
          } }, t("Detach"))) : what));
      };
      return h("div", { class: "card sm-pool" },
        h("div", { class: "sm-pool-head" },
          h("div", { class: "sm-vol-icon" }, svgIcon("storage", 22), h("span", { class: "dot-status " + cls })),
          h("div", { style: "flex:1;min-width:0" },
            h("div", {}, h("a", { href: "#", class: "sm-pool-name", onclick: (e) => { e.preventDefault(); p.closest(".window")?.querySelector(`.side [data-k="pool:${x.id}"]`)?.click(); } }, x.label),
              " ", h("span", { class: "pill " + cls }, x.status)),
            h("div", { class: "muted", style: "font-size:12px" }, `${x.mount} · ${RAID_LABEL[x.raid] || x.raid} · ${(x.fs || "btrfs").toUpperCase()}`),
            x.status.startsWith("optimizing") ? h("div", { class: "muted", style: "font-size:12px" }, t("first sync - the pool is ready to use")) : null,
            x.status.startsWith("expanding") ? h("div", { class: "muted", style: "font-size:12px" }, t("growing onto the new drive - usable meanwhile")) : null),
          h("div", { class: "sm-pool-use" },
            h("div", { style: "font-size:13px" }, h("span", { class: "sm-used" }, fmtBytes(x.used)), h("span", { class: "muted" }, ` ${t("used")}  |  ${fmtBytes(Math.max(0, x.total - x.used))} ${t("free")}`)),
            h("div", { class: "bar", style: "margin-top:6px" }, h("div", { style: `width:${pct}%` })))),
        h("table", { class: "sm-drive-table" },
          h("tr", {}, h("th", {}, t("Drive")), h("th", {}, t("Port")), h("th", {}, t("Model")), h("th", {}, t("Size")), h("th", {}, t("Role"))),
          members.map(([n, w]) => drv(n, w))),
        h("div", { class: "toolbar", style: "margin:10px 0 0" },
          h("button", { class: "btn", onclick: () => addDiskDialog(p, x) }, x.status === "degraded" ? t("Repair") : t("Add drive")),
          ["raid0", "basic"].includes(x.raid) ? null : h("button", { class: "btn", onclick: () => addDiskDialog(p, x, true) }, t("Add hot spare")),
          x.fs !== "ext4" ? h("button", { class: "btn", onclick: () => act(() => API.post(`/api/storage/pools/${x.id}/scrub`), "Data scrub started") }, t("Scrub now")) : null));
    }))
      : h("p", { class: "muted" }, "No storage pools yet. Click Create to set up your drives."));
}

async function addDiskDialog(p, pool, spare = false) {
  const disks = (await API.get("/api/storage/disks")).filter((d) => !d.in_use && !d.system);
  p.replaceChildren(h("h2", {}, spare ? `Add hot spare to ${pool.label}` : `Add drive to ${pool.label}`));
  if (!disks.length) { p.append(h("p", { class: "muted" }, "No unused drives found.")); return; }
  const sel = h("select", {}, disks.map((d) => h("option", { value: d.name }, `${d.name} – ${d.model} (${fmtBytes(d.size)})`)));
  p.append(h("div", { class: "form" },
    h("div", { class: "note" }, spare
      ? "The drive stands by unused. If a drive in the pool fails, the pool automatically rebuilds onto it - no action needed. It must be at least as large as the pool's largest drive."
      : pool.status === "degraded"
      ? "The new drive replaces the failed one and the pool rebuilds onto it."
      : "The pool grows onto the new drive. This runs in the background and can take many hours; the volume stays usable."),
    h("label", {}, "Drive", sel),
    h("div", { class: "toolbar" },
      h("button", { class: "btn", onclick: () => { p.replaceChildren(); storagePools(p); } }, "Cancel"),
      h("button", { class: "btn primary", onclick: async () => {
        await act(() => API.post(`/api/storage/pools/${pool.id}/${spare ? "spare" : "add-disk"}`, { disk: sel.value }), spare ? "Hot spare added" : "Drive added");
        p.replaceChildren(); storagePools(p);
      } }, spare ? "Add hot spare" : "Add drive"))));
}

async function createPoolWizard(p) {
  const disks = await API.get("/api/storage/disks");
  const free = disks.filter((d) => !d.in_use && !d.system && d.usage !== "zoned");
  const leftover = disks.filter((d) => d.usage === "foreign");
  const zoned = disks.filter((d) => d.usage === "zoned");
  const state = { raid: "shr", disks: new Set(free.map((d) => d.name)), fs: "btrfs", label: "" };
  const raidBox = h("div", { class: "raid-opts" });
  const preview = h("div");

  const refresh = async () => {
    const r = await API.post("/api/storage/plan", { raid: state.raid, disks: [...state.disks] });
    raidBox.replaceChildren(...r.compare.map((c) => h("label", { class: "raid-opt" + (c.ok ? "" : " bad") },
      h("input", { type: "radio", name: "raid", value: c.layout, checked: c.layout === state.raid, disabled: !c.ok,
        onchange: () => { state.raid = c.layout; refresh(); } }),
      h("div", {}, h("b", {}, RAID_LABEL[c.layout]), h("div", { class: "muted" }, c.ok ? RAID_HELP[c.layout] : c.error)),
      h("span", { class: "cap" }, c.ok ? fmtBytes(c.usable) : "–"))));
    preview.replaceChildren();
    if (r.plan) {
      const total = r.plan.raw || 1;
      preview.append(
        h("div", { class: "muted" }, `Usable ${fmtBytes(r.plan.usable)} of ${fmtBytes(r.plan.raw)} raw · survives ${r.plan.tolerance} drive failure(s)`),
        r.plan.tiers.length > 1 ? h("div", {}, h("div", { class: "muted" }, "SHR layout (one RAID array per drive-size tier, joined with LVM):"),
          h("div", { class: "tiers" }, r.plan.tiers.map((t, i) => h("div", {
            style: `flex:${t.usable / total};background:${TIER_COLORS[i % 4]}`,
            title: t.members.join(", ") }, `${t.level === "1" ? "mirror" : "RAID " + t.level} · ${fmtBytes(t.usable)}`)))) : null,
        ...r.plan.warnings.map((w) => h("div", { class: "note warn" }, w)));
    }
  };

  p.replaceChildren(h("h2", {}, "Create storage pool"),
    h("div", { class: "form" },
      h("label", {}, "Name", h("input", { placeholder: "Volume 1", oninput: (e) => (state.label = e.target.value) })),
      h("div", {}, h("div", { class: "muted" }, "Drives (all data on selected drives will be erased)"),
        h("div", { class: "disk-pick" }, free.length ? free.map((d) => h("label", {},
          h("input", { type: "checkbox", checked: true, onchange: (e) => { e.target.checked ? state.disks.add(d.name) : state.disks.delete(d.name); refresh(); } }),
          h("span", {}, `${d.name} – ${d.model || "Unknown"}`), h("span", { class: "muted" }, fmtBytes(d.size)),
          h("span", { class: "pill" }, d.rota ? "HDD" : "SSD"))) : h("p", { class: "muted" }, "No unused drives.")),
        ...zoned.map((d) => h("div", { class: "note", style: "margin-top:8px" },
          h("b", {}, `${d.name}${d.model ? ` (${d.model})` : ""} · ${fmtBytes(d.size)}`), " - ",
          t("a host-managed SMR drive: it only takes writes in strict order, so it can't join a RAID with other drives. It can be an archive pool on its own - good for backups, finished videos and photos; slow for VMs, Docker or lots of small changes."), " ",
          h("button", { class: "btn", style: "margin-top:6px", onclick: async () => {
            if (!confirm(t("Erase {name} and make it an archive pool?").replace("{name}", d.name))) return;
            let r;
            try { r = await API.post("/api/storage/pools", { raid: "basic", disks: [d.name], label: state.label, fs: "btrfs" }); }
            catch (e) { return toast("Error: " + e.message); }
            poolProgress(p, r.job, `${t("Archive pool")} on ${d.name}`);
          } }, t("Make it an archive pool")))),
        leftover.length ? h("div", { class: "note warn", style: "margin-top:8px" },
          `${leftover.map((d) => d.name).join(", ")} still hold${leftover.length > 1 ? "" : "s"} data (e.g. a storage pool from an earlier installation). `,
          "To keep that data, import the pool on the Overview page. To use the drive(s) here, erase them first. ",
          h("button", { class: "btn danger", onclick: () => eraseDrives(leftover.map((d) => d.name), () => createPoolWizard(p)) }, "Erase " + leftover.map((d) => d.name).join(", "))) : null),
      h("div", {}, h("div", { class: "muted" }, "RAID type (usable capacity shown for the selected drives)"), raidBox),
      preview,
      h("label", {}, "File system", h("select", { onchange: (e) => (state.fs = e.target.value) },
        h("option", { value: "btrfs" }, "Btrfs (recommended: snapshots, checksums, compression)"),
        h("option", { value: "ext4" }, "ext4"))),
      h("div", { class: "toolbar" },
        h("button", { class: "btn", onclick: () => { p.replaceChildren(); storagePools(p); } }, "Cancel"),
        h("button", { class: "btn primary", onclick: async () => {
          if (!confirm(`Erase ${[...state.disks].join(", ")} and create ${RAID_LABEL[state.raid]}?`)) return;
          let r;
          try { r = await API.post("/api/storage/pools", { raid: state.raid, disks: [...state.disks], label: state.label, fs: state.fs }); }
          catch (e) { return toast("Error: " + e.message); }
          poolProgress(p, r.job, `${RAID_LABEL[state.raid]} on ${[...state.disks].join(", ")}`);
        } }, "Create"))));
  refresh();
}

async function storageDisks(p, go) {
  const [disks, pools] = await Promise.all([API.get("/api/storage/disks"), API.get("/api/storage/pools")]);
  const selftest = await API.get("/api/storage/smart-schedule").catch(() => null);
  const role = {};
  for (const x of pools) {
    x.disks.forEach((d) => (role[d] = [`${x.label}`, "ok"]));
    (x.spares || []).forEach((d) => (role[d] = [`Hot spare · ${x.label}`, "info"]));
    (x.failed || []).forEach((d) => (role[d] = [`Failed · ${x.label}`, "bad"]));
  }
  p.append(h("div", { style: "display:flex;align-items:center;gap:10px" }, h("h2", { style: "flex:1" }, "Drives"),
    h("button", { class: "btn", onclick: () => printDriveLabels(disks, role) }, t("Print drive labels"))), selftest ? h("label", { class: "check", style: "display:flex;gap:8px;align-items:center;margin:0 0 4px" },
    h("input", { type: "checkbox", checked: selftest.enabled, onchange: (e) => act(() => API.put("/api/storage/smart-schedule", { enabled: e.target.checked }), "Saved") }),
    t("Automatic self-tests: a short test every week and a long one every month")) : null,
    selftest ? h("div", { class: "muted", style: "font-size:12px;margin-bottom:12px" }, t("The drive tests itself in the background and stays usable. A drive that fails a test raises an alert.")) : null,
    h("div", { class: "drive-list" }, disks.map((d) => {
    const [r, cls] = d.system ? ["System drive", "info"] : role[d.name] || (d.usage === "pool" ? [d.pool, "ok"]
      : d.usage === "zoned" ? [t("Host-managed SMR drive - can be an archive pool on its own (Create)"), "warn"]
      : d.usage === "foreign" ? ["Contains data from another system or an earlier installation", "warn"] : ["Not used - available for a pool", ""]);
    const details = h("div", { class: "drive-details hidden" });
    const rowEl = h("div", { class: "drive-row" },
      h("div", { class: "drive-main", onclick: async () => {
        details.classList.toggle("hidden");
        if (details.dataset.loaded) return;
        details.dataset.loaded = 1;
        details.replaceChildren(h("span", { class: "muted" }, "Reading health data…"));
        const s = await API.get(`/api/storage/disks/${d.name}/smart`).catch(() => ({ supported: false }));
        const kv = (k, ...v) => h("div", {}, h("span", { class: "muted" }, k + ": "), ...v);
        details.replaceChildren(kv("Device", h("span", { class: "mono" }, d.path)), kv("Serial", d.serial || "-"), kv("Type", d.rota ? "Hard drive" : "SSD"),
          kv(t("Plugged into"), d.port ? d.port.label : t("not known"), myhwPortKey(d.port) ? h("a", { href: "#", style: "margin-left:10px",
            onclick: (e) => { e.preventDefault(); openControl("myhw", myhwPortKey(d.port)); } }, t("Show on my photo")) : null), locateRow(d), speedRow(d),
          s.supported ? [kv("SMART", h("span", { class: "pill " + (s.passed ? "ok" : "bad") }, s.passed ? "Passed" : "FAILING")),
            kv("Temperature", s.temperature != null ? `${s.temperature} °C` : "-"), kv("Power-on hours", s.power_on_hours ?? "-"),
            kv("Reallocated sectors", s.reallocated ?? "-"),
            kv("Last self-test", s.test_running_remaining_pct != null ? `running (${100 - s.test_running_remaining_pct}% done)`
              : s.last_test ? h("span", { class: s.last_test.passed ? "" : "err" }, `${s.last_test.type}: ${s.last_test.result}${s.last_test.hours ? ` (at ${s.last_test.hours} h)` : ""}`) : "never"),
            h("div", { class: "toolbar", style: "margin:6px 0 0" },
              h("button", { class: "btn", onclick: async (e) => { e.stopPropagation(); const r = await act(() => API.post(`/api/storage/disks/${d.name}/smart-test`, { test: "short" })); if (r) toast(r.message); } }, "Run short test"),
              h("button", { class: "btn", onclick: async (e) => { e.stopPropagation(); const r = await act(() => API.post(`/api/storage/disks/${d.name}/smart-test`, { test: "long" })); if (r) toast(r.message); } }, "Run extended test"),
              h("span", { class: "muted", style: "font-size:12px" }, "Schedule them in Control Panel → Task Scheduler"))]
            : kv("SMART", "not available (virtual disks and some USB enclosures don't report health)"));
      } },
        h("div", { class: "drive-icon" }, svgIcon(d.rota ? "hdd" : "ssd", 26), h("span", { class: "dot-status " + (cls || "none") })),
        h("div", { style: "flex:1;min-width:0" },
          h("div", {}, h("b", {}, d.name), h("span", { class: "muted" }, `  ${d.model || "Unknown model"}  ·  ${fmtBytes(d.size)}`),
            d.port ? h("span", { class: "port-tag" }, portShort(d.port)) : null),
          h("div", { class: cls === "bad" ? "err" : "muted", style: "font-size:13px" }, r)),
        driveVitals(d),
        d.usage === "foreign" ? h("button", { class: "btn danger", onclick: (e) => { e.stopPropagation(); eraseDrives([d.name], () => go("drives")); } }, "Erase") : null,
        h("span", { class: "muted" }, "⌄")),
      details);
    if (SM_PICK === d.name) setTimeout(() => { rowEl.querySelector(".drive-main").click(); rowEl.scrollIntoView({ block: "center" }); rowEl.classList.add("picked"); }, 50);
    return rowEl;
  })));
  SM_PICK = null;
}

// Read speed: start, middle and end of the drive (hard drives are fastest at the start), plus small random reads.
function speedRow(d) {
  const out = h("div", { class: "sm-speed" });
  const show = (r) => {
    if (r.state === "running") {
      const left = Math.max(0, Math.round(r.started + r.seconds - Date.now() / 1000));
      out.replaceChildren(h("span", { class: "spinner" }), ` ${t("Reading from")} ${d.name}… ${left} s`);
      setTimeout(() => API.get(`/api/storage/disks/${d.name}/speedtest`).then(show).catch(() => {}), 1500);
      return;
    }
    if (r.state === "failed") return out.replaceChildren(h("span", { class: "err" }, r.error || t("The test failed")));
    if (r.state !== "done") return out.replaceChildren();
    const top = Math.max(r.start, r.middle, r.end, 1);
    const bar = (label, v) => h("div", { class: "sm-speed-row" }, h("span", { class: "muted" }, label),
      h("div", { class: "bar" }, h("div", { style: `width:${Math.round((v / top) * 100)}%` })), h("b", {}, `${Math.round(v)} MB/s`));
    out.replaceChildren(bar(t("Start of the drive"), r.start), bar(t("Middle"), r.middle), bar(t("End"), r.end),
      h("div", { class: "muted", style: "font-size:12px" }, `${t("Small random reads")}: ${r.random.toLocaleString()} ${t("per second")}`
        + (d.rota ? ` · ${t("hard drives slow down toward the end and do about 80-200 random reads a second - that's normal")}` : "")));
  };
  API.get(`/api/storage/disks/${d.name}/speedtest`).then(show).catch(() => {});
  return h("div", { style: "grid-column:1/-1", onclick: (e) => e.stopPropagation() },
    h("div", { class: "toolbar", style: "margin:6px 0" },
      h("button", { class: "btn", onclick: async () => { const r = await act(() => API.post(`/api/storage/disks/${d.name}/speedtest`, {})); if (r) show(r); } }, "⏱ " + t("Speed test")),
      h("span", { class: "muted", style: "font-size:12px" }, t("About 16 seconds of reading only - nothing is written. The pool is a little slower meanwhile."))), out);
}

// Where a drive is plugged in, short: "SATA 5", "Card 2", "M.2"
function portShort(p) {
  return p.kind === "sata" ? `SATA ${p.n}` : p.kind === "sas" ? `${t("Card")} ${p.n}` : p.kind === "nvme" ? `M.2 ${p.n}` : `${t("Port")} ${p.n}`;
}

// "Find this drive": the NAS reads from it (never writes) for a minute - its light flickers, you can feel and hear it.
function locateRow(d) {
  const msg = h("span", { class: "muted", style: "font-size:12px" },
    t("Reads from this drive only (nothing is written) for a minute: its activity light flickers, and you can feel it vibrate and hear it seek."));
  let timer = null;
  const stopBtn = h("button", { class: "btn hidden", onclick: async (e) => {
    e.stopPropagation(); clearInterval(timer);
    await API.del(`/api/storage/disks/${d.name}/locate`).catch(() => null);
    stopBtn.classList.add("hidden"); findBtn.classList.remove("hidden"); msg.textContent = t("Stopped.");
  } }, t("Stop"));
  const findBtn = h("button", { class: "btn primary", onclick: async (e) => {
    e.stopPropagation();
    const r = await act(() => API.post(`/api/storage/disks/${d.name}/locate?seconds=60`, {}));
    if (!r) return;
    findBtn.classList.add("hidden"); stopBtn.classList.remove("hidden");
    const tick = () => {
      const left = Math.max(0, Math.round(r.until - Date.now() / 1000));
      msg.replaceChildren(h("span", { class: "spinner" }), " ", `${t("Reading from")} ${d.name}${d.port ? ` (${portShort(d.port)})` : ""} · ${left} s`);
      if (!left) { clearInterval(timer); stopBtn.classList.add("hidden"); findBtn.classList.remove("hidden"); msg.textContent = t("Done."); }
    };
    tick(); timer = setInterval(tick, 1000);
  } }, "🔍 " + t("Find this drive"));
  return h("div", { class: "toolbar", style: "margin:6px 0;grid-column:1/-1", onclick: (e) => e.stopPropagation() }, findBtn, stopBtn, msg);
}

// A page to print: one row per drive (port, model, size, serial) and stickers with the serial's last 4 characters.
function printDriveLabels(disks, role) {
  const esc = (x) => String(x ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const order = (d) => [d.port ? { sata: 0, sas: 1, nvme: 2 }[d.port.kind] ?? 3 : 4, d.port ? d.port.pci : "", d.port ? d.port.n : 0];
  const list = [...disks].sort((a, b) => { const x = order(a), y = order(b); return x[0] - y[0] || String(x[1]).localeCompare(String(y[1])) || x[2] - y[2]; });
  const host = (window.SYS && SYS.hostname) || location.hostname;
  const rows = list.map((d) => `<tr><td class="b">${esc(d.port ? portShort(d.port) : "?")}</td><td>${esc(d.port ? d.port.controller : "")}</td>
    <td>${esc(d.model)}</td><td>${esc(fmtBytes(d.size))}</td><td class="m">${esc(d.serial || "")}</td><td>${esc(d.system ? "System drive" : (role[d.name] || [d.pool || ""])[0])}</td></tr>`).join("");
  const stickers = list.map((d) => `<div class="st"><div class="p">${esc(d.port ? portShort(d.port) : d.name)}</div>
    <div class="s">${esc((d.serial || "").slice(-4) || "----")}</div><div class="x">${esc(d.model)} · ${esc(fmtBytes(d.size))}</div></div>`).join("");
  const w = window.open("", "_blank");
  if (!w) { toast(t("Allow pop-ups for this page to print the labels")); return; }
  w.document.write(`<!doctype html><meta charset="utf-8"><title>${esc(host)} - drive labels</title><style>
    body{font:13px system-ui,sans-serif;color:#111;margin:24px}h1{font-size:18px;margin:0 0 4px}.sub{color:#555;margin:0 0 14px}
    table{border-collapse:collapse;width:100%;margin-bottom:22px}td,th{border:1px solid #bbb;padding:5px 8px;text-align:left}th{background:#eee}
    .b{font-weight:700}.m{font-family:ui-monospace,monospace}.sts{display:flex;flex-wrap:wrap;gap:6px}
    .st{border:1px dashed #888;width:150px;padding:8px;text-align:center;break-inside:avoid}.st .p{font-weight:700;font-size:15px}
    .st .s{font:700 26px ui-monospace,monospace;letter-spacing:2px;margin:2px 0}.st .x{font-size:10px;color:#444}
    @media print{button{display:none}body{margin:10mm}}</style>
    <button onclick="print()" style="float:right;padding:6px 14px">Print</button>
    <h1>${esc(host)}: drive map</h1><p class="sub">Printed ${esc(new Date().toLocaleString())}. Cut out the stickers and put each on its drive or tray; the big number is the end of the drive's serial number (also on the drive's own label).</p>
    <table><tr><th>Port</th><th>Controller</th><th>Model</th><th>Size</th><th>Serial</th><th>Used for</th></tr>${rows}</table>
    <div class="sts">${stickers}</div>`);
  w.document.close();
}

// Used by the setup wizard: jump straight to "Create storage pool".
function openCreatePool() {
  WM.open("storage");
  const w = WM.wins.storage;
  w.show("volumes");
  createPoolWizard(w.show.pane);
}

// healthy = green, optimizing/expanding = normal background work, rebuilding = warning, else = problem
function statusClass(s) {
  if (s === "healthy") return "ok";
  if (s.startsWith("optimizing") || s.startsWith("expanding")) return "info";
  if (s.startsWith("rebuilding") || s.includes("cache")) return "warn";
  return "bad";
}

// Step-by-step progress while a pool is being built (it takes a few minutes).
async function poolProgress(p, jobId, what) {
  const list = h("div", { class: "steps" });
  const note = h("div", { class: "muted" }, "This takes a few minutes. You can close this window - building continues.");
  p.replaceChildren(h("h2", {}, "Creating storage pool"), h("div", { class: "muted", style: "margin-bottom:12px" }, what), list, note);
  for (;;) {
    let j;
    try { j = await API.get(`/api/storage/jobs/${jobId}`); } catch { await new Promise((r) => setTimeout(r, 2000)); continue; }
    const secs = Math.round((Date.now() / 1000) - j.started);
    list.replaceChildren(...j.steps.map((s, i) => h("div", { class: "step " + (i < j.step ? "done" : i === j.step && j.state === "running" ? "now" : i === j.step && j.state === "failed" ? "fail" : "") },
      h("span", { class: "dot" }, i < j.step ? "✓" : i === j.step && j.state === "failed" ? "✕" : ""), s,
      i === j.step && j.state === "running" ? h("span", { class: "muted" }, `  ${secs}s`) : null)));
    if (j.state === "done") {
      note.replaceChildren(h("div", { class: "note" }, "✓ Storage pool created. It now runs a first background sync (“optimizing”) - you can already use it.",
          h("div", { style: "margin-top:6px" }, t("This sync is a one-time step: on large drives it takes hours, often a day or more. Until it finishes the NAS can feel slower - virtual machines especially. Its progress and the time left show in the System Health widget on the desktop."))),
        h("div", { class: "toolbar", style: "margin-top:10px" },
          h("button", { class: "btn primary", onclick: () => { p.replaceChildren(); storagePools(p); } }, "Show storage pools"),
          h("button", { class: "btn", onclick: () => { WM.open("control"); } }, "Create a shared folder")));
      toast("Storage pool created");
      return;
    }
    if (j.state === "failed") {
      note.replaceChildren(h("div", { class: "note warn" }, "Creating the pool failed: ", h("span", { class: "mono" }, j.error || "unknown error")),
        h("div", { class: "toolbar", style: "margin-top:10px" }, h("button", { class: "btn", onclick: () => { p.replaceChildren(); storagePools(p); } }, "Back")));
      return;
    }
    await new Promise((r) => setTimeout(r, 1500));
  }
}

// temperature and power-on hours in the drive list (never wakes a sleeping drive)
function driveVitals(d) {
  const box = h("span", { class: "muted drive-vitals", style: "font-size:12px;white-space:nowrap" });
  if (d.system && !d.rota) return box;
  API.get(`/api/storage/disks/${d.name}/smart?let_sleep=true`).then((s) => {
    if (s.asleep) return box.replaceChildren("💤 " + t("sleeping"));
    if (!s.supported) return;
    const parts = [];
    if (s.temperature != null) parts.push(h("span", { class: s.temperature >= 55 ? "err" : "" }, `${s.temperature} °C`));
    if (s.power_on_hours != null) {
      const hrs = s.power_on_hours;
      parts.push(" · " + (hrs < 48 ? `${hrs} h` : hrs < 24 * 365 ? `${Math.round(hrs / 24)} ${t("days")}` : `${(hrs / 24 / 365).toFixed(1)} ${t("years")}`) + " " + t("in use"));
    }
    box.replaceChildren(...parts);
  }).catch(() => {});
  return box;
}
