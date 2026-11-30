// Git Server (backend: gitserver.py): Git repositories in shared folders, pushed and pulled over SSH by the
// users an administrator allows (they get a login shell that only runs git).
WM.register("gitserver", {
  name: "Git Server", icon: "⑂", color: "#ea580c", w: 760, h: 600,
  async open(body) {
    const pane = h("div", { class: "pane", style: "display:grid;gap:14px;align-content:start" });
    body.append(pane);
    async function draw() {
      let st;
      try { st = await API.get("/api/git"); } catch (e) { return pane.replaceChildren(h("div", { class: "note warn" }, e.message)); }
      const chosen = new Set(st.users);
      const host = location.hostname;
      const who = st.users[0] || st.candidates[0] || "user";      // (in the examples: someone who may use it)
      pane.replaceChildren(
        h("h2", { style: "margin:0" }, t("Git Server")),
        h("p", { class: "muted", style: "margin:0" }, t("Keep Git repositories in your shared folders and push and pull them over SSH. The shared folders' permissions decide who may read and write each repository.")),
        !st.installed ? h("div", { class: "note" }, t("Git is installed when you save the first time.")) : null,
        h("div", { class: "card", style: "display:grid;gap:8px" },
          h("b", {}, t("Who may use Git Server")),
          h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("These users can push and pull over SSH - nothing else (no terminal). Administrators always can, with their own accounts.")),
          st.candidates.length ? h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:4px" },
            st.candidates.map((u) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: chosen.has(u), onchange: (e) => (e.target.checked ? chosen.add(u) : chosen.delete(u)) }),
              h("span", { translate: "no" }, u))))
            : h("p", { class: "muted", style: "margin:0" }, t("No other users yet - add some in Control Panel > Users.")),
          h("button", { class: "btn primary", style: "justify-self:start", onclick: async (e) => {
            e.target.disabled = true;
            try { await act(() => API.put("/api/git", { users: [...chosen] }), "Saved"); await draw(); } finally { e.target.disabled = false; }
          } }, t("Save"))),
        newRepo(st, host, who),
        h("div", { class: "card", style: "display:grid;gap:6px" },
          h("b", {}, t("Using a repository")),
          h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("From a computer with git (replace the user name and path with yours):")),
          h("pre", { class: "mono", translate: "no", style: "margin:0;white-space:pre-wrap;overflow-wrap:anywhere" },
            `git clone ssh://${who}@${host}/volume1/projects/website.git\n` +
            `git remote add nas ssh://${who}@${host}/volume1/projects/website.git`)));
    }
    function newRepo(st, host, user) {
      const f = { share: st.shares[0] || "", path: "", name: "" };
      const out = h("div");
      return h("div", { class: "card", style: "display:grid;gap:8px" },
        h("b", {}, t("New repository")),
        h("div", { class: "form", style: "grid-template-columns:repeat(auto-fit,minmax(170px,1fr))" },
          h("label", {}, t("Shared folder"), h("select", { style: "width:100%;box-sizing:border-box", onchange: (e) => (f.share = e.target.value) }, st.shares.map((n) => h("option", { value: n, translate: "no" }, n)))),
          h("label", {}, t("Folder inside it (optional)"), h("input", { placeholder: "git", translate: "no", style: "width:100%;box-sizing:border-box", oninput: (e) => (f.path = e.target.value) })),
          h("label", {}, t("Name"), h("input", { placeholder: "website", translate: "no", style: "width:100%;box-sizing:border-box", oninput: (e) => (f.name = e.target.value) }))),
        h("button", { class: "btn", style: "justify-self:start", onclick: async () => {
          const r = await act(() => API.post("/api/git/repos", f), "Created");
          out.replaceChildren(h("p", { style: "margin:0" }, t("Clone it with:")),
            h("pre", { class: "mono", translate: "no", style: "margin:0;white-space:pre-wrap;overflow-wrap:anywhere" }, `git clone ssh://${user}@${host}${r.path}`));
        } }, t("Create")), out);
    }
    draw();
  },
});
