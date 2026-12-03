// Cynthology Assistant: chat about the NAS and your files, answered by a model running on this NAS (assistant.py).
WM.register("assistant", {
  name: "Assistant", icon: "✨", color: "#8b5cf6", w: 760, h: 640,
  async open(body) {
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
    async function send() {
      const text = input.value.trim();
      if (!text || busy) return;
      busy = true; sendBtn.disabled = true; input.value = "";
      msgs.push({ role: "user", content: text }); save(); draw();
      const wait = h("div", { class: "asst-msg assistant" }, h("div", { class: "asst-text muted" }, t("Thinking… (on this NAS's processor this can take a little while)")));
      log.append(wait); log.scrollTop = log.scrollHeight;
      try {
        const r = await API.post("/api/assistant/chat", { messages: msgs.map(({ role, content }) => ({ role, content })) });
        msgs.push({ role: "assistant", content: r.reply || (r.proposals?.length ? "" : t("(no answer)")), used: r.used || [], proposals: r.proposals || [] });
      } catch (e) { msgs.push({ role: "assistant", content: `⚠ ${e.message}`, used: [] }); }
      save(); busy = false; sendBtn.disabled = false; draw(); input.focus();
    }
    sendBtn.onclick = send;
    input.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };

    const settings = () => {
      const f = { enabled: st.switched_on, model: st.model, everyone: st.everyone };
      const content = h("div", { class: "form" },
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.enabled, onchange: (e) => (f.enabled = e.target.checked) }), t("Assistant switched on")),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.everyone, onchange: (e) => (f.everyone = e.target.checked) }), t("For everyone (off: administrators only)")),
        h("label", {}, t("Model"), st.models.length ? h("select", { onchange: (e) => (f.model = e.target.value) }, st.models.map((m) => h("option", { value: m, selected: m === f.model, translate: "no" }, m)))
          : h("div", { class: "muted" }, t("No models yet - they are downloaded in Open WebUI (Admin Panel > Settings > Models)."))),
        h("div", { class: "muted", style: "font-size:12px" }, t("Models that are good at using tools work best: qwen2.5 (7b or 14b) or llama3.1. Bigger models answer better but more slowly.")));
      const close = modal(t("Assistant settings"), content, [[t("Cancel")], [t("Save"), async () => {
        await act(() => API.put("/api/assistant/settings", f), t("Saved")); close(); WM.open("assistant");
      }, "primary"]]);
    };
    const head = h("div", { class: "asst-head" },
      h("span", { class: "muted", style: "font-size:12px" }, st.model ? `${t("Model")}: ${st.model} · ${t("on this NAS")}` : ""),
      h("span", { style: "margin-left:auto;display:flex;gap:6px" },
        msgs.length ? h("button", { class: "btn", onclick: () => { msgs = []; save(); draw(); } }, t("New chat")) : null,
        st.admin ? h("button", { class: "btn", onclick: settings }, t("Settings")) : null));
    if (!st.enabled) {
      return body.replaceChildren(h("div", { class: "pane" }, head, h("div", { class: "card", style: "max-width:560px" },
        h("b", {}, t("The assistant is switched off")), h("p", { class: "muted" }, st.admin ? t("Switch it on in Settings.") : t("An administrator can switch it on.")))));
    }
    if (!st.models.length) {
      return body.replaceChildren(h("div", { class: "pane" }, head, h("div", { class: "card", style: "max-width:600px;display:grid;gap:8px" },
        h("b", {}, t("No AI model on this NAS yet")),
        h("p", { class: "muted", style: "margin:0" }, st.ollama ? t("The AI engine is running, but no model has been downloaded yet - the first one is still downloading, or add one in Open WebUI (Admin Panel > Settings > Models).")
          : t("The assistant uses the AI engine of the 'Open WebUI + Ollama' app. Install it in Package Center > Apps; its first model downloads by itself.")),
        st.admin && !st.ollama ? h("div", {}, h("button", { class: "btn primary", onclick: () => WM.open("appcenter") }, t("Open Package Center"))) : null)));
    }
    body.replaceChildren(h("div", { class: "asst" }, head, log, h("div", { class: "asst-bar" }, input, sendBtn)));
    draw(); input.focus();
  },
});
