// Cairnstone Assistant: chat about the NAS and your files, answered by a model running on this NAS (assistant.py).
WM.register("assistant", {
  name: "Assistant", icon: "✨", color: "#8b5cf6", w: 760, h: 640,
  async open(body, win) {
    const KEY = "cyn-assistant-chat";
    let msgs = [];
    try { msgs = JSON.parse(sessionStorage.getItem(KEY) || "[]"); } catch {}
    const save = () => { try { sessionStorage.setItem(KEY, JSON.stringify(msgs.slice(-40))); } catch {} };
    let st;
    try { st = await API.get("/api/assistant"); } catch (e) { return body.replaceChildren(h("div", { class: "pane" }, h("div", { class: "note warn" }, e.message))); }
    const log = h("div", { class: "asst-log" });
    const input = h("textarea", { class: "asst-input", rows: 2, placeholder: t("Ask about your files or the NAS - e.g. \"Where is my lease?\" or \"Is my storage healthy?\"") });
    const sendBtn = h("button", { class: "btn primary" }, t("Send"));
    const fmt = (text) => {                         // (plain text; paths and **bold** made readable, nothing else interpreted)
      const out = h("div", { class: "asst-text" });
      for (const line of text.split("\n")) {
        const p = h("div");
        for (const part of line.split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
          if (/^\*\*.+\*\*$/.test(part)) p.append(h("b", {}, part.slice(2, -2)));
          else if (/^`.+`$/.test(part)) p.append(h("code", { translate: "no" }, part.slice(1, -1)));
          else p.append(part);
        }
        out.append(p);
      }
      return out;
    };
    const TOOL = { search_files: "searched your files", read_file: "read", list_folder: "looked in", nas_status: "checked the NAS" };
    const draw = () => {
      log.replaceChildren(...(msgs.length ? msgs.map((m) => h("div", { class: "asst-msg " + m.role },
        m.role === "assistant" && m.used?.some((u) => u.tool !== "propose_action") ? h("div", { class: "asst-used" }, m.used.filter((u) => u.tool !== "propose_action").map((u) => h("span", { class: "pill" + (u.ok ? "" : " warn") },
          `${t(TOOL[u.tool] || u.tool)}${u.args.path ? ": " + u.args.path : u.args.query ? ": " + u.args.query : ""}`))) : null,
        m.role === "assistant" ? fmt(m.content) : h("div", { class: "asst-text" }, m.content),
        ...(m.proposals || []).map(card)))
        : [h("div", { class: "asst-empty" }, h("div", { style: "font-size:34px" }, "✨"), h("b", {}, t("Ask me about your NAS and your files")),
            h("div", { class: "muted", style: "font-size:13px;max-width:460px" }, st.admin
              ? t("Answers come from a model running on this NAS - nothing is sent to the internet. I can search and read the files you may open and look at the NAS's state. I can suggest a few safe changes - they only happen when you click Confirm, and can be undone.")
              : t("Answers come from a model running on this NAS - nothing is sent to the internet. I can search and read the files you may open, and look at the NAS's state; I can't change or delete anything.")),
            h("div", { style: "display:flex;flex-wrap:wrap;gap:6px;justify-content:center;margin-top:8px" },
              [t("Is my storage healthy?"), st.admin ? t("Is my data protected well enough?") : t("Find my most recent tax documents"), t("What's in my Documents folder?"), t("Summarize the newest PDF in Documents")]
                .map((q) => h("button", { class: "btn", onclick: () => { input.value = q; send(); } }, q))))]));
      log.scrollTop = log.scrollHeight;
    };
    // a suggested change: what changes, from what to what; happens only on Confirm (assistactions.py)
    function card(p) {
      const foot = h("div", { class: "asst-act-foot" });
      const paint = () => {
        if (p.state === "done") {
          foot.replaceChildren(h("span", { class: "pill ok" }, "✓ " + t("Done")),
            p.undoId ? h("button", { class: "btn small", onclick: async () => {
              await act(() => API.post(`/api/assistant/undo/${p.undoId}`, {}), t("Undone"));
              p.state = "undone"; save(); paint();
            } }, "↶ " + t("Undo")) : null);
        } else if (p.state === "undone") foot.replaceChildren(h("span", { class: "pill" }, t("Undone")));
        else if (p.state === "dismissed") foot.replaceChildren(h("span", { class: "muted" }, t("Not done")));
        else if (p.state === "error") foot.replaceChildren(h("span", { class: "pill warn" }, "⚠ " + p.error));
        else foot.replaceChildren(
          h("button", { class: "btn primary small", onclick: async (e) => {
            e.target.disabled = true;
            try {
              const r = await API.post(`/api/assistant/actions/${p.id}`, {});
              p.state = "done"; p.undoId = r.undo;
            } catch (err) { p.state = "error"; p.error = err.message; }
            save(); paint();
          } }, t("Confirm")),
          h("button", { class: "btn small", onclick: () => { p.state = "dismissed"; save(); paint(); } }, t("No thanks")),
          h("span", { class: "muted", style: "font-size:12px" }, p.undo ? t("You can undo it afterwards.") : t("A one-off job - it changes no settings.")));
      };
      paint();
      return h("div", { class: "asst-act" },
        h("div", {}, h("b", {}, "✨ " + t("Suggested") + ": " + p.title)),
        p.why ? h("div", { class: "muted", style: "font-size:13px" }, p.why) : null,
        h("table", {}, p.changes.map((c) => h("tr", {}, h("td", { class: "muted" }, c.what),
          h("td", {}, c.from ? [h("s", { class: "muted" }, c.from), " → "] : null, h("b", {}, c.to))))),
        foot);
    }

    let busy = false;
    async function ask(text) {                    // (typed or spoken) -> the answer, added to the chat
      busy = true; sendBtn.disabled = true;
      msgs.push({ role: "user", content: text }); save(); draw();
      const wait = h("div", { class: "asst-msg assistant" }, h("div", { class: "asst-text muted" }, t("Thinking… (on this NAS's processor this can take a little while)")));
      log.append(wait); log.scrollTop = log.scrollHeight;
      let m;
      try {
        const r = await API.post("/api/assistant/chat", { messages: msgs.map(({ role, content }) => ({ role, content })) });
        m = { role: "assistant", content: r.reply || (r.proposals?.length ? "" : t("(no answer)")), used: r.used || [], proposals: r.proposals || [] };
      } catch (e) { m = { role: "assistant", content: `⚠ ${e.message}`, used: [], failed: true }; }
      msgs.push(m); save(); busy = false; sendBtn.disabled = false; draw();
      return m;
    }
    async function send() {
      const text = input.value.trim();
      if (!text || busy) return;
      input.value = "";
      await ask(text);
      input.focus();
    }

    // ---------- talking: listen -> Whisper -> the assistant -> read the answer out -> listen again ----------
    const VKEY = "cyn-assistant-voice";
    const vpref = () => { try { return JSON.parse(localStorage.getItem(VKEY) || "{}"); } catch { return {}; } };
    let talk = null;                              // (the running conversation, or null)
    const micBtn = h("button", { class: "btn asst-mic", title: t("Talk - hands-free, back and forth"), onclick: () => (talk ? talk.end() : startTalk()) }, "🎙");
    function localVoice(lang) {                   // (only voices on this computer - never one that sends text away)
      const vs = (window.speechSynthesis?.getVoices() || []).filter((v) => v.localService);
      const l = (lang || "en").slice(0, 2).toLowerCase();
      return vs.find((v) => v.lang.toLowerCase().startsWith(l) && v.default) || vs.find((v) => v.lang.toLowerCase().startsWith(l)) || null;
    }
    async function startTalk() {
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        const https = "https://" + location.hostname + "/";
        return modal(t("Talking needs the secure address"), h("div", { class: "form" },
          h("p", {}, t("Browsers only let a page use the microphone over HTTPS. Open the NAS at its https:// address and try again:")),
          h("p", {}, h("a", { href: https, translate: "no" }, https))), [[t("Close")]]);
      }
      let vs;
      try { vs = await API.get("/api/assistant/voice"); } catch (e) { return toast(e.message); }
      if (!vs.hear) {
        return modal(t("Talking needs the Speech to text app"), h("div", { class: "form" },
          h("p", {}, t("To understand what you say, the Assistant uses the Speech to text (Whisper) app - it runs on this NAS, nothing is sent anywhere. For a natural voice answering back, add the Voice (Kokoro) app too.")),
          st.admin ? h("div", {}, h("button", { class: "btn primary", onclick: () => WM.open("appcenter") }, t("Open Package Center"))) : h("p", { class: "muted" }, t("Ask an administrator to install it."))),
          [[t("Close")]]);
      }
      let stream;
      try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }); }
      catch (e) { return toast(t("The microphone isn't available") + ": " + e.message); }
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const an = ctx.createAnalyser(); an.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(an);
      const buf = new Float32Array(an.fftSize);
      const orb = h("button", { class: "asst-orb", title: t("Tap to interrupt") });
      const said = h("div", { class: "asst-said" });
      const state = h("div", { class: "asst-state" });
      const panel = h("div", { class: "asst-voice" }, orb, h("div", { style: "display:grid;gap:4px;min-width:0" }, state, said),
        h("button", { class: "btn", onclick: () => talk.end() }, t("Stop talking")));
      bar.before(panel);
      micBtn.classList.add("on");
      let rec = null, chunks = [], timer = null, audio = null, ended = false, floor = 0.004, mode = "";
      const set = (m, text) => { mode = m; panel.dataset.mode = m; state.textContent = text; };
      const level = () => { an.getFloatTimeDomainData(buf); let s = 0; for (const x of buf) s += x * x; return Math.sqrt(s / buf.length); };
      const listen = () => {
        if (ended) return;
        set("listening", t("Listening… just talk"));
        chunks = [];
        rec = new MediaRecorder(stream);
        rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
        rec.start(250);
        let speaking = false, loud = 0, quiet = 0, since = Date.now(), calib = Date.now();
        clearInterval(timer);
        timer = setInterval(() => {
          const v = level();
          if (Date.now() - calib < 600 && !speaking) { floor = Math.max(0.003, floor * 0.8 + v * 0.2); return; }
          const on = v > Math.max(0.012, floor * 3);
          if (!speaking) {
            loud = on ? loud + 1 : 0;
            if (!on) floor = floor * 0.98 + v * 0.02;
            if (loud >= 3) { speaking = true; set("hearing", t("Hearing you…")); since = Date.now(); }
            else if (Date.now() - since > 45000) { rec.onstop = null; rec.stop(); listen(); }        // (nothing said: start fresh)
          } else {
            quiet = on ? 0 : quiet + 1;
            if (quiet >= 24 || Date.now() - since > 30000) heard();                                   // (1.2 s of quiet, or 30 s)
          }
        }, 50);
      };
      const heard = () => {
        clearInterval(timer);
        rec.onstop = async () => {
          if (ended) return;
          const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
          set("thinking", t("Writing down what you said…"));
          let r;
          try { r = await API.raw("POST", "/api/assistant/voice/hear", blob); }
          catch (e) { toast(e.message); return listen(); }
          const text = (r.text || "").trim();
          if (text.replace(/[^\p{L}\p{N}]/gu, "").length < 2) return listen();                       // (a cough, a door)
          said.textContent = "“" + text + "”";
          if (/^(stop|goodbye|bye|that'?s all|stop talking|end)[.!]*$/i.test(text)) return talk.end();
          set("thinking", t("Thinking…"));
          const m = await ask(text);
          if (ended) return;
          await speak(m.failed ? t("Sorry, that didn't work.") : (m.content || (m.proposals?.length ? t("I've suggested a change - it's on the screen.") : "")), r.language);
          listen();
        };
        rec.stop();
      };
      const speak = async (text, lang) => {
        if (!text || ended) return;
        set("speaking", t("Speaking… tap the circle to interrupt"));
        const p = vpref();
        if (vs.speak) {
          try {
            const res = await fetch("/api/assistant/voice/say", { method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${API.token}` },
              body: JSON.stringify({ text, language: lang || "en", voice: p.voice || "", speed: p.speed || 1 }) });
            if (res.ok) {
              audio = new Audio(URL.createObjectURL(await res.blob()));
              await new Promise((ok) => { audio.onended = ok; audio.onerror = ok; audio.onpause = ok; audio.play().catch(ok); });
              URL.revokeObjectURL(audio.src); audio = null;
              return;
            }
          } catch {}
        }
        const v = localVoice(lang);
        if (!v || !window.speechSynthesis) return;                                                    // (no voice here: it's on the screen)
        const u = new SpeechSynthesisUtterance(text.replace(/\*\*|`/g, "").slice(0, 3000));
        u.voice = v; u.lang = v.lang; u.rate = p.speed || 1;
        await new Promise((ok) => { u.onend = ok; u.onerror = ok; speechSynthesis.speak(u); });
      };
      orb.onclick = () => {                       // interrupt: stop reading, listen again
        if (mode === "speaking") { if (audio) audio.pause(); window.speechSynthesis?.cancel(); }
        else if (mode === "hearing") heard();
      };
      talk = {
        end() {
          ended = true; clearInterval(timer);
          try { rec && rec.state !== "inactive" && (rec.onstop = null, rec.stop()); } catch {}
          if (audio) audio.pause(); window.speechSynthesis?.cancel();
          stream.getTracks().forEach((tr) => tr.stop()); ctx.close().catch(() => {});
          panel.remove(); micBtn.classList.remove("on"); talk = null;
        },
      };
      win?.cleanup?.push(() => talk && talk.end());
      listen();
    }
    sendBtn.onclick = send;
    input.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };

    const settings = () => {
      const f = { enabled: st.switched_on, model: st.model, everyone: st.everyone };
      const content = h("div", { class: "form" },
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), t("Assistant switched on")),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.everyone, onchange: (e) => (f.everyone = e.target.checked) }), t("For everyone (off: administrators only)")),
        h("label", {}, t("Model"), st.models.length ? h("select", { onchange: (e) => (f.model = e.target.value) }, st.models.map((m) => h("option", { value: m, selected: m === f.model, translate: "no" }, m)))
          : h("div", { class: "muted" }, t("No models yet."))),
        h("div", { class: "muted", style: "font-size:12px" }, t("Models marked ✨ Assistant use its look-up tools best, e.g. qwen2.5 (7b or 14b). Bigger models answer better but more slowly.")),
        h("div", {}, h("button", { class: "btn", onclick: () => AIModels.open(() => WM.open("assistant")) }, "⬇ " + t("Get more models…"))));
      const close = modal(t("Assistant settings"), content, [[t("Cancel")], [t("Save"), async () => {
        await act(() => API.put("/api/assistant/settings", f), t("Saved")); close(); WM.open("assistant");
      }, "primary"]]);
    };
    async function voiceSettings() {           // (each person's own choice, kept in this browser)
      let vs = { voices: [], speak: false, hear: false };
      try { vs = await API.get("/api/assistant/voice"); } catch {}
      const p = { voice: "", speed: 1, ...vpref() };
      const NAMES = { a: "American English", b: "British English", e: "Spanish", f: "French", h: "Hindi", i: "Italian", j: "Japanese", p: "Portuguese", z: "Chinese" };
      const label = (v) => `${v.split("_").slice(1).join(" ").replace(/^./, (c) => c.toUpperCase())} - ${t(NAMES[v[0]] || "")}${v[1] === "f" ? " ♀" : v[1] === "m" ? " ♂" : ""}`;
      const tryIt = h("button", { class: "btn", onclick: async () => {
        tryIt.disabled = true;
        try {
          const res = await fetch("/api/assistant/voice/say", { method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${API.token}` },
            body: JSON.stringify({ text: t("Hello! This is how I sound. Ask me anything about your NAS."), language: ({ a: "en", b: "en", e: "es", f: "fr", h: "hi", i: "it", j: "ja", p: "pt", z: "zh" })[p.voice[0]] || "en", voice: p.voice, speed: p.speed }) });
          if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || res.statusText);
          const a = new Audio(URL.createObjectURL(await res.blob())); await a.play();
        } catch (e) { toast(e.message); }
        tryIt.disabled = false;
      } }, "▶ " + t("Try it"));
      const content = h("div", { class: "form" },
        vs.speak ? h("label", {}, t("Voice"), h("select", { onchange: (e) => (p.voice = e.target.value) },
          h("option", { value: "" }, t("Automatic")), vs.voices.filter((v) => /^[a-z]{2}_/.test(v)).map((v) => h("option", { value: v, selected: v === p.voice, translate: "no" }, label(v)))))
          : h("div", { class: "note" }, t("For a natural voice, add the Voice (Kokoro) app in Package Center. Until then answers are read with this computer's own voice.")),
        h("label", {}, t("Speed"), h("select", { onchange: (e) => (p.speed = +e.target.value) },
          [[0.85, "Slower"], [1, "Normal"], [1.15, "Faster"], [1.3, "Fast"]].map(([v, l]) => h("option", { value: v, selected: v === p.speed }, t(l))))),
        vs.speak ? h("div", {}, tryIt) : null,
        h("div", { class: "muted", style: "font-size:12px" }, vs.hear
          ? t("Press 🎙 and just talk: it listens, answers and reads the answer out, back and forth. Tap the circle to interrupt; say \"stop\" or press Stop talking to finish. Everything stays on this NAS.")
          : t("Talking also needs the Speech to text (Whisper) app on this NAS.")));
      const close = modal(t("Voice"), content, [[t("Cancel")], [t("Save"), () => { try { localStorage.setItem(VKEY, JSON.stringify(p)); } catch {} close(); }, "primary"]]);
    }
    const head = h("div", { class: "asst-head" },
      h("span", { class: "muted", style: "font-size:12px" }, st.model ? `${t("Model")}: ${st.model} · ${t("on this NAS")}` : ""),
      h("span", { style: "margin-left:auto;display:flex;gap:6px" },
        msgs.length ? h("button", { class: "btn", onclick: () => { msgs = []; save(); draw(); } }, t("New chat")) : null,
        h("button", { class: "btn", title: t("How the Assistant talks"), onclick: voiceSettings }, "🔊 " + t("Voice")),
        st.admin ? h("button", { class: "btn", title: t("AI models for this NAS"), onclick: () => AIModels.open() }, "🧠 " + t("Models")) : null,
        st.admin ? h("button", { class: "btn", onclick: settings }, t("Settings")) : null));
    if (!st.enabled) {
      return body.replaceChildren(h("div", { class: "pane" }, head, h("div", { class: "card", style: "max-width:560px" },
        h("b", {}, t("The assistant is switched off")), h("p", { class: "muted" }, st.admin ? t("Switch it on in Settings.") : t("An administrator can switch it on.")))));
    }
    if (!st.models.length) {
      return body.replaceChildren(h("div", { class: "pane" }, head, h("div", { class: "card", style: "max-width:600px;display:grid;gap:8px" },
        h("b", {}, t("No AI model on this NAS yet")),
        h("p", { class: "muted", style: "margin:0" }, st.ollama ? t("The AI engine is running, but no model has been downloaded yet - the first one may still be downloading.")
          : t("The assistant uses the AI engine of the 'Open WebUI + Ollama' app, and it isn't running. In Package Center > Apps, install it - or press Start if it's installed. Its first model downloads by itself.")),
        st.admin && !st.ollama ? h("div", {}, h("button", { class: "btn primary", onclick: () => WM.open("appcenter") }, t("Open Package Center"))) : null,
        st.admin && st.ollama ? h("div", {}, h("button", { class: "btn primary", onclick: () => AIModels.open(() => WM.open("assistant")) }, "⬇ " + t("Choose a model to download"))) : null)));
    }
    const bar = h("div", { class: "asst-bar" }, input, micBtn, sendBtn);
    body.replaceChildren(h("div", { class: "asst" }, head, log, bar));
    draw(); input.focus();
  },
});
