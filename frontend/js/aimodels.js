// AI models for this NAS (backend: assistmodels.py): a hand-picked list rated for this machine's graphics card and
// memory, with strengths, weaknesses, one-click download and delete. Shown in the Assistant and in Package Center.
const AIModels = {
  FIT: {
    card: ["⚡", "Fast - fits on the graphics card", "ok"],
    split: ["🧠", "Big but quick - partly in memory", "info"],
    slow: ["🐢", "Slow - largely in memory (a few words a second)", "warn"],
    no: ["✖", "Too big for this NAS", "bad"],
  },
  gb: (b) => `${(b / 1e9).toFixed(1)} GB`,

  // First steps, in plain words - what people otherwise spend an evening searching for.
  guide() {
    const code = (c) => h("code", { class: "aim-code", translate: "no" }, c);
    const step = (title, ...body) => h("div", { class: "aim-step" }, h("b", {}, t(title)), ...body);
    const p = (x) => h("div", {}, t(x));
    return h("details", { class: "aim-guide" }, h("summary", {}, "📘 " + t("New to this? Quick start")),
      step("1. Two places to chat",
        p("Open WebUI (Package Center > Open WebUI > Open) is a general chat, like ChatGPT: it knows nothing about this NAS or your files unless you add documents to it."),
        p("The Assistant (main menu) is for this NAS: it looks up your drives, storage, health and your files by itself, and can suggest a fix you confirm with one click.")),
      step("2. Get a model",
        p("Press Download next to a ⚡ model below - qwen2.5:14b is a good first pick with a 12 GB card, qwen2.5:7b with a smaller one. It appears in Open WebUI's model list (top left of a chat) when done.")),
      step("3. Pick and switch models",
        p("In Open WebUI: click the model name at the top of a chat. For the Assistant: Settings > Model. You can have several and switch any time; only the one in use takes memory.")),
      step("4. Chat with your documents",
        p("Open WebUI > Workspace > Knowledge > + : make a collection and add PDFs or Office files. In a chat, type # and pick the collection - answers then quote your files.")),
      step("5. Photos",
        p("With a model that sees photos (gemma3, llava), drag a picture into the Open WebUI chat box and ask about it.")),
      step("6. Good to know",
        p("Every model can make things up: check names, numbers and dates, or give it the facts (Knowledge, or the Assistant's look-ups)."),
        p("A blank answer with only \"Follow up\" suggestions under it: the model tried to use a tool - Admin Panel > Settings > Models > Advanced Params > Function Calling: Legacy (preset on new installs)."),
        p("Be specific: \"Write 3 short paragraphs for a 10-year-old\" works better than \"Explain\". You can say \"shorter\", \"as a list\" or \"try again\" afterwards.")),
      step("7. For the command line (SSH)",
        h("div", { class: "aim-cmds" },
          code("docker exec app-openwebui-ollama-1 ollama list"), h("span", { class: "muted" }, t("models on this NAS and their size")),
          code("docker exec app-openwebui-ollama-1 ollama ps"), h("span", { class: "muted" }, t("which model is loaded, and how much is on the card (GPU) or processor (CPU)")),
          code("docker exec -it app-openwebui-ollama-1 ollama pull qwen2.5:14b"), h("span", { class: "muted" }, t("download a model by name (names: ollama.com/library)")),
          code("docker exec app-openwebui-ollama-1 ollama rm qwen2.5:7b"), h("span", { class: "muted" }, t("delete a model")),
          code("docker exec -it app-openwebui-ollama-1 ollama run qwen2.5:14b"), h("span", { class: "muted" }, t("chat in the terminal (type /bye to leave)")),
          code("nvidia-smi"), h("span", { class: "muted" }, t("the graphics card: memory in use, load, temperature")))));
  },

  // A panel that keeps itself up to date while a download runs. onChange: called after a download or delete.
  panel(onChange) {
    const box = h("div", { class: "aim" });
    let timer = null, alive = true;
    const stop = () => { alive = false; clearTimeout(timer); };
    const draw = async () => {
      if (!alive) return;
      let d;
      try { d = await API.get("/api/assistant/library"); } catch (e) { box.replaceChildren(h("div", { class: "note warn" }, e.message)); return; }
      if (!box.isConnected && box.dataset.drawn) return stop();
      box.dataset.drawn = "1";
      const busy = d.models.some((m) => m.pull?.running);
      const row = (m) => {
        const [icon, label, cls] = AIModels.FIT[m.fit];
        const p = m.pull;
        let action;
        if (p?.running) {
          const pct = p.total ? Math.floor((100 * p.done) / p.total) : 0;
          action = h("div", { class: "aim-prog" }, h("div", { class: "bar" }, h("div", { style: `width:${pct}%` })),
            h("span", { class: "muted" }, p.total ? `${pct}% · ${AIModels.gb(p.done)} / ${AIModels.gb(p.total)}` : t("Starting…")));
        } else if (m.installed) {
          action = h("span", { class: "aim-acts" }, h("span", { class: "pill ok" }, `✓ ${AIModels.gb(m.size)}`),
            h("button", { class: "btn", title: t("Delete this model from the NAS"), onclick: async () => {
              if (!confirm(t("Delete {name}? You can download it again later.").replace("{name}", m.name))) return;
              await act(() => API.del(`/api/assistant/library/${encodeURIComponent(m.name)}`), t("Deleted")); draw(); onChange?.();
            } }, t("Delete")));
        } else {
          action = h("button", { class: "btn" + (m.fit === "card" ? " primary" : ""), disabled: m.fit === "no" || !d.ollama, onclick: async () => {
            await act(() => API.post("/api/assistant/library/pull", { name: m.name })); draw();
          } }, `⬇ ${t("Download")} (${Number(m.download_gb).toFixed(1)} GB)`);
        }
        return h("div", { class: "aim-row" + (m.fit === "no" ? " aim-no" : ""), "data-model": m.name },
          h("div", { class: "aim-main" },
            h("div", {}, h("b", { translate: "no" }, m.name), " ",
              m.score ? h("span", { class: "aim-score", title: t("Our rating of its answers at what it's made for - an opinion, not speed") }, "★ " + m.score.toFixed(1)) : null, " ",
              h("span", { class: `pill ${cls}`, title: t(label) }, `${icon} ${t(label)}`),
              m.assistant ? h("span", { class: "pill", title: t("Uses the NAS Assistant's look-up tools well") }, "✨ " + t("Assistant")) : null),
            m.maker ? h("div", { class: "aim-maker muted" }, t("From") + ": " + t(m.maker)) : null,
            m.use ? h("div", { class: "aim-use" }, h("b", {}, t("Best for") + ": "), t(m.use)) : null,
            h("div", { class: "aim-good" }, "＋ ", t(m.good)), h("div", { class: "aim-bad muted" }, "－ ", t(m.bad)),
            p?.error ? h("div", { class: "note warn" }, `${t("Download failed")}: ${p.error}`) : null),
          action);
      };
      const open = box.querySelector(".aim-guide")?.open;
      const g = AIModels.guide(); if (open) g.open = true;
      box.replaceChildren(g,
        h("div", { class: "muted aim-intro" },
          d.card_gb ? t("This NAS: graphics card with {card} GB, {mem} GB of memory.").replace("{card}", d.card_gb).replace("{mem}", d.memory_gb)
            : t("This NAS: no NVIDIA graphics card (or no driver yet) - models run on the processor, {mem} GB of memory.").replace("{mem}", d.memory_gb),
          " ", t("These are free, open models that run privately on this NAS - smaller relatives of the big chat apps, not the apps themselves (ChatGPT, Gemini, Claude or Grok run in their makers' data centres)."),
          " ", t("★ is our own rating out of 5 for how good its answers are at what it's made for - an opinion, not a test score, and not speed (the coloured badge shows how fast it runs here)."),
          " ", t("Start with a ⚡ one. Bigger models make fewer mistakes but answer more slowly; every model can still make things up, so check names, numbers and dates.")),
        h("div", { class: "note aim-private" }, "🔒 ", t("Private: every model here runs only on this NAS. A model is a data file, not a program - it can't send anything anywhere. The NAS goes online only to download a model (from ollama.com); your chats, documents and photos stay here. Open WebUI's usage statistics, community sharing and update check are switched off.")),
        h("div", { class: "aim-tasks" }, h("b", {}, t("Pick by what you want to do")),
          ...d.tasks.filter((x) => x.model).map((x) => h("div", { class: "aim-task" }, h("span", {}, t(x.task)), h("span", { class: "aim-arrow" }, "→"),
            h("a", { href: "#", translate: "no", onclick: (e) => { e.preventDefault(); box.querySelector(`[data-model="${x.model}"]`)?.scrollIntoView({ behavior: "smooth", block: "center" }); } }, x.model)))),
        d.ollama ? null : h("div", { class: "note warn" }, t("The AI engine isn't running - in Package Center, install the 'Open WebUI + Ollama' app, or press Start if it's installed.")),
        ...d.models.filter((m) => !m.gem).map(row),
        h("div", { class: "aim-section" }, h("b", {}, "💎 " + t("Hidden gems")), " ", h("span", { class: "muted" }, t("less known, much liked - from smaller labs and companies"))),
        ...d.models.filter((m) => m.gem).map(row),
        d.others.length ? h("div", { class: "aim-others" }, h("b", {}, t("Other models on this NAS")),
          ...d.others.map((o) => h("div", { class: "aim-row" }, h("span", { translate: "no" }, o.name),
            h("span", { class: "aim-acts" }, h("span", { class: "pill" }, AIModels.gb(o.size)),
              h("button", { class: "btn", onclick: async () => {
                if (!confirm(t("Delete {name}? You can download it again later.").replace("{name}", o.name))) return;
                await act(() => API.del(`/api/assistant/library/${encodeURIComponent(o.name)}`), t("Deleted")); draw(); onChange?.();
              } }, t("Delete")))))) : null,
        h("div", { class: "muted", style: "font-size:12px" }, t("Downloads keep going if you close this window. Models are shared with Open WebUI: what you download here appears there too.")));
      if (busy) timer = setTimeout(draw, 1500);
      else if (box.dataset.busy) onChange?.();
      box.dataset.busy = busy ? "1" : "";
    };
    draw();
    box.stop = stop;
    return box;
  },

  open(onChange) {
    const p = AIModels.panel(onChange);
    const close = modal(t("AI models for this NAS"), p, [[t("Close"), () => { p.stop(); close(); }, "primary"]]);
    const card = p.closest(".wiz-card");
    if (card) { card.style.maxWidth = "820px"; card.style.width = "calc(100vw - 32px)"; }
  },
};
