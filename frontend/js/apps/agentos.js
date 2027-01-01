// Agent OS: everything AI on this NAS on one screen.
// The globe is the whole AI setup: around it, the agents and apps (and the models and skills they use), each
// with a line in to the core; inside it, what they have made (artifacts) - click one to open it.
// The sides: the clock, the agents, the smart home (Home Assistant), the AI's work today, and the newest artifacts.
WM.register("agentos", {
  name: "Agent OS", icon: "✺", color: "#ff6a2b", w: 1320, h: 820,
  open(body, win) {
    const ICON = { openwebui: "💬", hermes: "☤", n8n: "⚡", perplexica: "🔎", openhands: "🛠", homeassistant: "🏠", comfyui: "🎨", whisper: "👂", kokoro: "🗣", paperless: "📄", immich: "🖼", frigate: "📹" };
    const SRC = { Hermes: "#ffb35c", n8n: "#ff5f8f", OpenHands: "#c39bff", "Have fun": "#7cc7ff" };
    let d = null, ha = null, timer = null, raf = 0, hover = null;
    const root = h("div", { class: "aos" });
    body.append(root);
    body.style.padding = "0";
    win.el.classList.add("max");                     // (it opens filling the screen; ⛶ hides the browser too)

    // ---------- layout ----------
    const clock = h("div", { class: "aos-time" }), date = h("div", { class: "aos-date" });
    const agents = h("div", { class: "aos-list" }), home = h("div", { class: "aos-home" });
    const usage = h("div"), byModel = h("div"), arts = h("div", { class: "aos-list" }), jobs = h("div");
    const stats = h("div", { class: "aos-stats" });
    const tip = h("div", { class: "aos-tip hidden" });
    const canvas = h("canvas", { class: "aos-canvas" });
    const card = (title, extra, ...kids) => h("section", { class: "aos-card" }, h("header", {}, h("span", {}, title), extra || null), ...kids);
    root.append(
      h("div", { class: "aos-side" },
        card("◷ " + t("Now"), null, clock, date),
        card("☤ " + t("Agents & AI apps"), h("button", { class: "aos-link", onclick: () => WM.open("appcenter") }, t("+ Add")), agents),
        card("🏠 " + t("Home"), null, home)),
      h("div", { class: "aos-core" },
        h("div", { class: "aos-title" }, h("b", {}, "✺ AGENT OS"), h("span", { class: "aos-sub", translate: "no" }, location.hostname),
          h("button", { class: "aos-link aos-full", title: t("Full screen (Esc to leave)"), onclick: () => (document.fullscreenElement ? document.exitFullscreen() : root.requestFullscreen?.()) }, "⛶")),
        h("div", { class: "aos-stage" }, canvas, tip),
        stats,
        h("div", { class: "aos-legend" },
          h("span", {}, h("i", { style: "background:#ff6a2b" }), t("agents & apps")), h("span", {}, h("i", { style: "background:#8fb4ff" }), t("models")),
          h("span", {}, h("i", { style: "background:#7be0a8" }), t("skills")), h("span", {}, h("i", { style: "background:#ffb35c" }), t("artifacts - click to open")))),
      h("div", { class: "aos-side" },
        card("▦ " + t("AI at work"), null, usage, byModel),
        card("◈ " + t("Artifacts"), h("button", { class: "aos-link", onclick: () => WM.open("files", { path: "/agent" }) }, t("Folder")), arts),
        card("▶ " + t("Picture & video jobs"), null, jobs)));

    const tick = () => {
      const n = new Date();
      clock.textContent = n.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      date.textContent = n.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric", year: "numeric" });
    };
    tick();
    const clockTimer = setInterval(tick, 1000);

    // ---------- data ----------
    const appUrl = (a) => a.port ? `${a.scheme || "http"}://${location.hostname}:${a.port}${a.path || "/"}` : null;
    // (not installed or not running: Package Center opens on exactly this app - Install, or Start)
    const inPackages = (a) => WM.open("appcenter", a.via === "package" ? { view: "installed", q: "" } : { view: "containers", q: a.full });
    const openApp = (a) => {
      if (!a.installed || !a.running) return inPackages(a);
      const u = appUrl(a);
      if (u) window.open(u, "_blank", "noopener");
      else if (a.id === "hermes") toast(t("Hermes has no page of its own - talk to it in Open WebUI (the model \"hermes-agent\")."));
      else inPackages(a);
    };
    const openArt = (f) => {
      const i = f.path.lastIndexOf("/");
      WM.open("files", { path: f.path.slice(0, i) || "/", select: f.path.slice(i + 1) });
    };
    const ago = (s) => {
      const m = Math.max(0, Math.round((Date.now() / 1000 - s) / 60));
      return m < 1 ? t("just now") : m < 60 ? `${m} min` : m < 1440 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} d`;
    };
    const mins = (m) => m >= 60 ? `${(m / 60).toFixed(1)} h` : `${Math.round(m)} min`;

    async function load() {
      clearTimeout(timer);
      try { d = await API.get("/api/agentos"); } catch (e) { stats.replaceChildren(h("span", { class: "err" }, e.message)); timer = setTimeout(load, 15000); return; }
      draw();
      buildScene();
      if (d.ha.linked) loadHome();
      else drawHome();
      timer = setTimeout(load, 15000);
    }

    function draw() {
      agents.replaceChildren(...d.apps.map((a) => h("button", { class: "aos-row" + (a.installed ? "" : " off"), title: a.what, onclick: () => openApp(a) },
        h("span", { class: "aos-ico" }, ICON[a.id] || "•"),
        h("span", { class: "aos-name" }, a.name, h("small", {}, !a.installed ? `${t("not installed - click to add")}: ${a.full}` : a.running ? t(a.what) : t("installed, not running"))),
        h("span", { class: "aos-dot " + (a.running ? "on" : a.installed ? "idle" : "") }))));
      const c = d.cards[0];
      const loaded = d.loaded.map((m) => h("div", { class: "aos-kv" }, h("span", { translate: "no" }, m.name), h("b", {}, fmtBytes(m.vram || m.size))));
      usage.replaceChildren(
        c ? h("div", { class: "aos-big" }, h("b", {}, `${Math.round(c.busy || 0)}%`), h("span", {}, t("graphics card busy")),
          h("span", { class: "aos-dim", translate: "no" }, c.name.replace(/^NVIDIA (GeForce )?/, ""))) : h("div", { class: "aos-dim" }, t("No NVIDIA graphics card in use")),
        c ? meter(c.mem_used / c.mem_total, `${t("Card memory")} ${(c.mem_used / 1024).toFixed(1)} / ${(c.mem_total / 1024).toFixed(0)} GB`) : null,
        spark(d.usage.busy),
        h("div", { class: "aos-dim", style: "font-size:11px;margin:-4px 0 6px" }, t("busy % - the last 24 hours")),
        h("div", { class: "aos-sub2" }, t("Loaded now")), loaded.length ? loaded : h("div", { class: "aos-dim" }, t("no model in memory")));
      const top = Math.max(1, ...d.usage.by_model.map((m) => m.week));
      byModel.replaceChildren(
        h("div", { class: "aos-sub2" }, `${t("Thinking today")}: ${mins(d.usage.thinking_today)}` + (d.usage.other_minutes.today ? ` · ${t("pictures/video")}: ${mins(d.usage.other_minutes.today)}` : "")),
        ...d.usage.by_model.slice(0, 6).map((m) => h("div", { class: "aos-bar" }, h("span", { translate: "no" }, m.model.replace(/:latest$/, "")),
          h("i", {}, h("u", { style: `width:${(m.week / top) * 100}%` })), h("b", {}, mins(m.week)))),
        d.usage.by_model.length ? h("div", { class: "aos-dim", style: "font-size:11px" }, t("minutes each model worked - 7 days")) : h("div", { class: "aos-dim" }, t("Nothing yet - it starts counting now.")));
      arts.replaceChildren(...(d.artifacts.length ? d.artifacts.slice(0, 9).map((f) => h("button", { class: "aos-row", title: f.prompt || f.path, onclick: () => openArt(f) },
        h("span", { class: "aos-ico", style: `color:${SRC[f.source] || "#ffb35c"}` }, "◆"),
        h("span", { class: "aos-name", translate: "no" }, f.name, h("small", {}, `${f.source} · ${ago(f.mtime)}`)))) :
        [h("div", { class: "aos-dim" }, t("Nothing made yet. Hermes saves into the shared folder \"agent\", n8n into \"automation\"."))]));
      jobs.replaceChildren(...(d.jobs.length ? d.jobs.slice(0, 4).map((j) => h("div", { class: "aos-kv" },
        h("span", { title: j.prompt || "" }, (j.prompt || j.source_name || "").slice(0, 34)),
        h("b", { class: j.state === "running" ? "aos-hot" : "" }, j.state === "running" && j.total ? `${j.done || 0}/${j.total}` : t(j.state)))) :
        [h("div", { class: "aos-dim" }, t("None - Have fun… in File Station starts one."))]));
      const on = d.apps.filter((a) => a.running).length;
      stats.replaceChildren(
        stat(on, t("running")), stat(d.models.length, t("models")), stat(d.skills.length, t("skills")),
        stat(d.artifacts.length, t("artifacts")), stat(mins(d.usage.thinking_today), t("thinking today")));
    }
    const stat = (v, l) => h("div", {}, h("b", {}, String(v)), h("span", {}, l));
    const meter = (f, label) => h("div", { class: "aos-meter" }, h("i", {}, h("u", { style: `width:${Math.min(100, (f || 0) * 100)}%` })), h("span", {}, label));
    function spark(vals) {
      const w = 260, hh = 46, pts = vals.map((v, i) => [i / Math.max(1, vals.length - 1) * w, v == null ? null : hh - (v / 100) * (hh - 4) - 2]);
      let path = "", pen = false;
      for (const [x, y] of pts) { if (y == null) { pen = false; continue; } path += `${pen ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`; pen = true; }
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("viewBox", `0 0 ${w} ${hh}`); svg.setAttribute("class", "aos-spark"); svg.setAttribute("preserveAspectRatio", "none");
      svg.innerHTML = `<path d="${path}" fill="none" stroke="#ff6a2b" stroke-width="1.6"/>`;
      return svg;
    }

    // ---------- Home Assistant ----------
    async function loadHome() {
      try { ha = await API.get("/api/agentos/ha"); } catch (e) { ha = { error: e.message }; }
      drawHome();
    }
    function drawHome() {
      if (!d.ha.installed) {
        home.replaceChildren(h("div", { class: "aos-dim" }, t("Install Home Assistant (Package Center) to switch lights and ask your home things from here.")));
        return;
      }
      if (!d.ha.linked) {
        const inp = h("input", { type: "password", placeholder: t("Long-lived access token"), autocomplete: "off" });
        home.replaceChildren(
          h("div", { class: "aos-dim" }, t("Link it once: in Home Assistant, your profile (bottom left) > Security > Long-lived access tokens > Create token. Paste it here:")),
          h("div", { class: "aos-ask" }, inp, h("button", { class: "aos-btn", onclick: async () => {
            try { await API.put("/api/agentos/ha", { token: inp.value.trim() }); d.ha.linked = true; loadHome(); } catch (e) { toast(e.message); }
          } }, t("Link"))));
        return;
      }
      const said = h("div", { class: "aos-said" });
      const q = h("input", { placeholder: t("Ask your home… \"turn off the porch light\"") });
      const ask = async () => {
        if (!q.value.trim()) return;
        said.textContent = "…";
        try { said.textContent = (await API.post("/api/agentos/ha/ask", { text: q.value.trim() })).speech; q.value = ""; setTimeout(loadHome, 1200); } catch (e) { said.textContent = e.message; }
      };
      q.addEventListener("keydown", (e) => { if (e.key === "Enter") ask(); });
      const on = (s) => ["on", "open", "unlocked", "heat", "cool", "playing"].includes(s);
      home.replaceChildren(
        h("div", { class: "aos-ask" }, q, h("button", { class: "aos-btn", onclick: ask }, "↵")), said,
        ha?.error ? h("div", { class: "err" }, ha.error) :
          h("div", { class: "aos-ents" }, ...(ha?.entities || []).slice(0, 12).map((e) => h("button", { class: "aos-ent" + (on(e.state) ? " on" : ""), title: `${e.id}: ${e.state}`,
            onclick: async () => { try { await API.post("/api/agentos/ha/toggle", { entity_id: e.id }); setTimeout(loadHome, 600); } catch (err) { toast(err.message); } } },
            h("b", {}, e.name), h("span", {}, t(e.state))))),
        h("button", { class: "aos-link", style: "justify-self:start", onclick: async () => { if (confirm(t("Unlink Home Assistant?"))) { await API.put("/api/agentos/ha", { token: "" }); d.ha.linked = false; drawHome(); } } }, t("Unlink")));
    }

    // ---------- the globe ----------
    // dust: points on a sphere (Fibonacci), turning slowly; artifacts: brighter points inside it; the ring: agents/apps,
    // then models, then skills, evenly round a circle, each with a line in to a point on the sphere.
    const ctx = canvas.getContext("2d");
    let W = 0, H = 0, dpr = 1, dust = [], inner = [], ring = [], hits = [];
    const N = 1500;
    for (let i = 0; i < N; i++) {
      const y = 1 - (i / (N - 1)) * 2, r = Math.sqrt(1 - y * y), th = i * 2.39996;
      dust.push([Math.cos(th) * r, y, Math.sin(th) * r, Math.random()]);
    }
    function buildScene() {
      const items = [...d.apps.map((a) => ({ kind: "app", a, label: a.name, icon: ICON[a.id] || "•", color: a.installed ? "#ff6a2b" : "#5a3a2c" })),
        ...d.models.slice(0, 12).map((m) => ({ kind: "model", label: m.name.replace(/:latest$/, ""), icon: "◉", color: "#8fb4ff", m })),
        ...d.skills.slice(0, 14).map((s) => ({ kind: "skill", label: s, icon: "✦", color: "#7be0a8" }))];
      ring = items.map((it, i) => ({ ...it, ang: -Math.PI / 2 + (i / items.length) * Math.PI * 2 }));
      inner = d.artifacts.slice(0, 40).map((f, i) => {
        const y = 1 - ((i + 0.5) / Math.max(1, Math.min(40, d.artifacts.length))) * 2, r = Math.sqrt(1 - y * y), th = i * 2.39996;
        const k = 0.35 + 0.45 * ((i * 0.618) % 1);
        return { f, p: [Math.cos(th) * r * k, y * k, Math.sin(th) * r * k], color: SRC[f.source] || "#ffb35c" };
      });
    }
    const resize = () => {
      const r = canvas.getBoundingClientRect();
      dpr = devicePixelRatio || 1; W = r.width; H = r.height;
      canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    function frame(ts) {
      raf = requestAnimationFrame(frame);
      if (!W || !H || win.el?.classList.contains("hidden")) return;
      const busy = (d?.cards?.[0]?.busy || 0) / 100;
      const rot = ts / 1000 * (0.12 + busy * 0.5), tilt = 0.35;
      const cx = W / 2, cy = H / 2, RR = Math.min(W / 2 - 70, H / 2 - 34), R = RR * 0.6;
      const ca = Math.cos(rot), sa = Math.sin(rot), ct = Math.cos(tilt), st = Math.sin(tilt);
      const proj = ([x, y, z]) => {
        const x1 = x * ca - z * sa, z1 = x * sa + z * ca;
        const y2 = y * ct - z1 * st, z2 = y * st + z1 * ct;
        return [cx + x1 * R, cy + y2 * R, z2];
      };
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.25);
      glow.addColorStop(0, `rgba(255,120,50,${0.35 + busy * 0.4})`); glow.addColorStop(0.35, "rgba(255,90,30,.10)"); glow.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = glow; ctx.fillRect(0, 0, W, H);
      // ring circle + spokes
      ctx.strokeStyle = "rgba(255,106,43,.16)"; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(cx, cy, RR, 0, Math.PI * 2); ctx.stroke();
      hits = [];
      ring.forEach((n, i) => {
        const x = cx + Math.cos(n.ang) * RR, y = cy + Math.sin(n.ang) * RR;
        const on = n.kind !== "app" || n.a.running;
        const pulse = on ? 0.25 + 0.2 * Math.sin(ts / 600 + i) : 0.07;
        const tx = cx + Math.cos(n.ang) * R * 1.02, ty = cy + Math.sin(n.ang) * R * 1.02;
        ctx.strokeStyle = hexA(n.color, hover === n ? 0.9 : pulse); ctx.lineWidth = hover === n ? 1.6 : 1;
        ctx.setLineDash(n.kind === "app" && !n.a.installed ? [3, 4] : []);
        ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(tx, ty); ctx.stroke();
        ctx.setLineDash([]);
        if (on && n.kind === "app") {                  // (a spark running in along the line)
          const f = ((ts / 1800 + i * 0.37) % 1);
          ctx.fillStyle = hexA(n.color, 0.9 * (1 - f));
          ctx.beginPath(); ctx.arc(x + (tx - x) * f, y + (ty - y) * f, 1.8, 0, Math.PI * 2); ctx.fill();
        }
        const r = n.kind === "app" ? 17 : 11;
        ctx.fillStyle = "#0d0f12"; ctx.strokeStyle = hexA(n.color, hover === n ? 1 : on ? 0.85 : 0.35); ctx.lineWidth = 1.4;
        ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        ctx.fillStyle = on ? "#fff" : "rgba(255,255,255,.35)";
        ctx.font = `${n.kind === "app" ? 15 : 10}px system-ui, "Segoe UI Emoji", sans-serif`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText(n.kind === "app" ? n.icon : n.icon, x, y + 1);
        if (n.kind === "app") {
          ctx.font = "10px system-ui, sans-serif"; ctx.fillStyle = on ? "rgba(255,220,200,.75)" : "rgba(255,255,255,.3)";
          const c = Math.cos(n.ang);
          ctx.textAlign = c > 0.3 ? "left" : c < -0.3 ? "right" : "center";
          ctx.fillText(n.label, cx + c * (RR + 24), cy + Math.sin(n.ang) * (RR + 26));
        }
        hits.push({ x, y, r: r + 3, n });
      });
      // the globe's dust, back to front
      const pts = dust.map((p) => { const q = proj(p); return [q[0], q[1], q[2], p[3]]; }).sort((a, b) => a[2] - b[2]);
      for (const [x, y, z, s] of pts) {
        const a = 0.15 + 0.65 * ((z + 1) / 2);
        ctx.fillStyle = s > 0.93 ? `rgba(255,240,220,${a})` : `rgba(255,${110 + Math.round(s * 80)},50,${a})`;
        const size = 0.6 + ((z + 1) / 2) * 1.3;
        ctx.fillRect(x - size / 2, y - size / 2, size, size);
      }
      // artifacts inside
      const ip = inner.map((it) => ({ it, q: proj(it.p) })).sort((a, b) => a.q[2] - b.q[2]);
      for (const { it, q } of ip) {
        const [x, y, z] = q, big = hover === it;
        const r = (big ? 5 : 2.6) + (z + 1);
        const g = ctx.createRadialGradient(x, y, 0, x, y, r * 3);
        g.addColorStop(0, hexA(it.color, 0.9)); g.addColorStop(1, hexA(it.color, 0));
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, r * 3, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = "#fff"; ctx.beginPath(); ctx.arc(x, y, r * 0.45, 0, Math.PI * 2); ctx.fill();
        hits.push({ x, y, r: Math.max(7, r * 1.6), n: it });
      }
      // the core
      const core = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 0.22);
      core.addColorStop(0, "rgba(255,255,240,.95)"); core.addColorStop(0.4, `rgba(255,140,60,${0.5 + busy * 0.4})`); core.addColorStop(1, "rgba(255,90,30,0)");
      ctx.fillStyle = core; ctx.beginPath(); ctx.arc(cx, cy, R * 0.22, 0, Math.PI * 2); ctx.fill();
    }
    const hexA = (hex, a) => { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${Math.max(0, Math.min(1, a)).toFixed(3)})`; };
    const at = (e) => {
      const r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
      let best = null, bd = 1e9;
      for (const hh of hits) { const dd = Math.hypot(hh.x - x, hh.y - y); if (dd < hh.r && dd < bd) { best = hh; bd = dd; } }
      return { best, x, y };
    };
    canvas.addEventListener("mousemove", (e) => {
      const { best, x, y } = at(e);
      hover = best?.n || null;
      canvas.style.cursor = hover && (hover.f || hover.kind === "app" || hover.kind === "model") ? "pointer" : "default";
      if (!hover) { tip.classList.add("hidden"); return; }
      const n = hover;
      tip.replaceChildren(...(n.f ? [h("b", { translate: "no" }, n.f.name), h("span", {}, `${n.f.source} · ${ago(n.f.mtime)}${n.f.size ? " · " + fmtBytes(n.f.size) : ""}`), n.f.prompt ? h("i", {}, n.f.prompt.slice(0, 120)) : null]
        : n.kind === "app" ? [h("b", {}, n.a.full), h("span", {}, t(n.a.what)), h("i", {}, n.a.running ? t("running - click to open") : n.a.installed ? t("installed, not running") : t("not installed - click to add"))]
          : n.kind === "model" ? [h("b", { translate: "no" }, n.m.name), h("span", {}, fmtBytes(n.m.size)), h("i", {}, t("a model in the AI engine - click for the model list"))]
            : [h("b", { translate: "no" }, n.label), h("span", {}, t("a skill Hermes has learnt"))]));
      tip.style.left = `${Math.min(x + 14, canvas.clientWidth - 240)}px`; tip.style.top = `${y + 14}px`;
      tip.classList.remove("hidden");
    });
    canvas.addEventListener("mouseleave", () => { hover = null; tip.classList.add("hidden"); });
    canvas.addEventListener("click", (e) => {
      const n = at(e).best?.n;
      if (!n) return;
      if (n.f) openArt(n.f);
      else if (n.kind === "app") openApp(n.a);
      else if (n.kind === "model" && typeof AIModels !== "undefined") AIModels.open();
    });

    raf = requestAnimationFrame(frame);
    win.cleanup.push(() => { cancelAnimationFrame(raf); clearTimeout(timer); clearInterval(clockTimer); ro.disconnect(); });
    load();
  },
});
