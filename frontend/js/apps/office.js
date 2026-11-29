// Office documents from File Station: opened in ONLYOFFICE Docs in a new tab (backend office.py).
// The editor runs on its own address (https://<nas>:5002) so that nothing in it can reach this page's sign-in.
const OFFICE = {
  TYPES: ["docx", "odt", "doc", "rtf", "xlsx", "ods", "xls", "csv", "pptx", "odp", "ppt"],
  isDoc(name) { const m = /\.([^.]+)$/.exec(name || ""); return !!m && OFFICE.TYPES.includes(m[1].toLowerCase()); },
  _state: null,
  async state(refresh) {
    if (!OFFICE._state || refresh) OFFICE._state = await API.get("/api/office/status").catch(() => ({ installed: false, configured: false }));
    return OFFICE._state;
  },
  // Returns false when the editor isn't set up (the caller then just downloads the file).
  async open(path) {
    const s = await OFFICE.state();
    if (!s.configured) {
      const me = await API.get("/api/auth/me").catch(() => ({}));
      if (me.admin) OFFICE.setupDialog();
      else toast(t("Editing documents in the browser isn't set up - ask an administrator. Downloading instead."));
      return !!me.admin;
    }
    const tab = window.open("", "_blank");          // (opened right away, or the browser blocks it as a pop-up)
    try {
      const r = await API.post("/api/office/open", { path, lang: typeof LANG === "string" ? LANG : "en" });
      const url = `${r.editor}/cynthology/editor.html#${encodeURIComponent(JSON.stringify(r.config))}`;
      if (tab) { tab.opener = null; tab.location = url; }
      else modal(t("Open document"), h("p", {}, h("a", { href: url, target: "_blank", rel: "noopener" }, t("Open the editor"))));
      if (!r.write) toast(t("Opened read-only"));
    } catch (e) { if (tab) tab.close(); toast(e.message); }
    return true;
  },
  async setupDialog() {
    const s = await OFFICE.state(true);
    const box = h("div", { style: "margin-top:10px" });
    const body = h("div", {},
      h("p", {}, t("Edit Word, Excel and PowerPoint (and OpenDocument) files from File Station in the browser - several people at once. Changes are saved into the shared folder.")),
      h("p", { class: "muted" }, t("This installs ONLYOFFICE Docs (a container, about 3 GB, needs 2 GB of memory) and opens the editor on port 5002 of this NAS. If you use the firewall or a router port forward, allow that port too.")),
      s.configured ? h("div", { class: "note" }, "✓ " + t("Office editing is set up.")) : null,
      box);
    const close = modal(t("Office documents"), body, [
      [s.configured ? t("Repair / update") : t("Set up"), async (e) => {
        e.target.disabled = true;
        try {
          const r = await API.post("/api/office/setup");
          if (r.job && !(await ctJob(box, r.job))) { e.target.disabled = false; return; }
          await OFFICE.state(true);
          toast(t("Office editing is ready"));
        } catch (err) { e.target.disabled = false; toast(err.message); }
      }, "primary"],
      [t("Close"), null]]);
    return close;
  },
};
