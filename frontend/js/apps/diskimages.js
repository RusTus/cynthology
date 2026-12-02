// Disk Images: Clonezilla images in shared folders - browse their files, or turn a disk into a virtual machine
// (backend clonezilla.py; the disk is rebuilt once as a sparse file, then attached read-only or converted).
WM.register("diskimages", {
  name: "Disk Images", icon: "💽", color: "#0891b2", w: 1040, h: 680,
  open(body, win) {
    let timer = null;
    win.cleanup.push(() => clearTimeout(timer));
    const enc = encodeURIComponent;
    const note = (...c) => h("div", { class: "muted", style: "font-size:12px" }, ...c);

    async function images(p) {
      clearTimeout(timer);
      let d;
      try { d = await API.get("/api/clonezilla"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
      const busy = d.images.some((im) => im.disks.some((x) => x.job?.state === "running"));
      p.replaceChildren(
        h("p", { class: "muted", style: "margin-top:0" }, t("Clonezilla images found in your shared folders. Open one to take single files out, or turn the whole disk into a virtual machine that boots as the computer did. The image itself is never changed.")),
        d.images.length ? null : h("div", { class: "card", style: "max-width:720px" },
          h("b", {}, t("No Clonezilla images found")),
          note(t("Copy the image folder (the one with files like sda1.ntfs-ptcl-img.zst.aa, 'disk' and 'parts' inside) into any shared folder - it is found up to four folders deep."))),
        ...d.images.map((im) => h("div", { class: "card", style: "max-width:900px;margin-bottom:12px;display:grid;gap:8px" },
          h("div", { style: "display:flex;gap:10px;align-items:baseline;flex-wrap:wrap" }, h("b", { translate: "no" }, im.name),
            h("span", { class: "muted mono", translate: "no", style: "font-size:12px" }, `${im.share}/${im.rel}`), im.date ? h("span", { class: "muted" }, im.date) : null),
          im.encrypted ? h("div", { class: "note warn" }, t("This image is encrypted (Clonezilla's ecryptfs option) - not supported yet.")) : null,
          im.problem ? h("div", { class: "note warn" }, im.problem) : null,
          ...im.disks.map((dk) => {
            const j = dk.job;
            const running = j?.state === "running";
            return h("div", { style: "border-top:1px solid var(--line);padding-top:8px;display:grid;gap:6px" },
              h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
                h("b", { translate: "no" }, dk.name), h("span", { class: "muted" }, `${fmtBytes(dk.size)} · ${dk.uefi ? "GPT / UEFI" : "MBR / BIOS"}`),
                dk.prepared ? h("span", { class: "pill ok" }, `${t("prepared")} · ${fmtBytes(dk.prepared_size)} ${t("on disk")}`) : null,
                running ? h("span", { class: "pill info" }, `${t("Working")}: ${j.step}`) : null,
                j?.state === "failed" ? h("span", { class: "pill bad", title: j.step }, t("failed")) : null),
              j?.state === "failed" ? note(j.step) : null,
              h("table", { class: "fs-table" }, h("tr", {}, ["Partition", "File system", "Stored"].map((x) => h("th", {}, t(x)))),
                dk.parts.map((pt) => h("tr", {}, h("td", { translate: "no" }, pt.name), h("td", {}, pt.fs === "dd" ? t("raw copy") : pt.fs), h("td", { class: "muted" }, fmtBytes(pt.stored))))),
              im.encrypted ? null : h("div", { class: "toolbar", style: "margin:0" },
                h("button", { class: "btn primary", disabled: running, onclick: async () => {
                  const pick = { share: im.share, rel: im.rel, disk: dk.name };
                  if (!dk.prepared) {
                    await act(() => API.post("/api/clonezilla/prepare", pick), t("Preparing the disk - this takes a while for a big image"));
                    return images(p);
                  }
                  try { await API.post("/api/clonezilla/open", pick); show("files"); } catch (e) { toast(e.message); }
                } }, dk.prepared ? t("Browse files") : t("Prepare to browse")),
                h("button", { class: "btn", disabled: running, onclick: () => makeVM(im, dk, () => images(p)) }, t("Make a virtual machine")),
                dk.prepared ? h("button", { class: "btn", disabled: running, onclick: async () => {
                  if (!confirm(t("Remove the prepared copy? It is made again when needed. The Clonezilla image stays as it is."))) return;
                  await act(() => API.del(`/api/clonezilla/prepared/${dk.key}`), t("Removed")); images(p);
                } }, t("Remove prepared copy")) : null),
              !dk.prepared && !running ? note(t("Preparing restores the image once into a file on the same volume (only the used space is taken). After that, browsing opens in seconds.")) : null);
          }))));
      if (busy) timer = setTimeout(() => p.isConnected && images(p), 4000);
    }

    async function makeVM(im, dk, done) {
      const f = { share: im.share, rel: im.rel, disk: dk.name, name: im.name.replace(/[^A-Za-z0-9_-]/g, "-").replace(/-+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "restored",
        os: dk.parts.some((x) => x.fs === "ntfs") ? "windows" : "linux", cpus: 2, memory_mb: 4096, network: "lan" };
      const content = h("div", { class: "form" },
        h("p", { class: "muted", style: "margin:0;font-size:13px" }, t("The disk is rebuilt from the image (if not prepared yet) and becomes a new VM in Virtual Machine Manager - it starts as the computer did. The image itself isn't changed.")),
        h("label", {}, t("Name"), h("input", { value: f.name, oninput: (e) => (f.name = e.target.value.trim()) })),
        h("label", {}, t("Operating system"), h("select", { onchange: (e) => (f.os = e.target.value) },
          [["windows", "Windows"], ["linux", "Linux"], ["other", t("Other")]].map(([v, l]) => h("option", { value: v, selected: f.os === v }, l)))),
        h("div", { style: "display:flex;gap:10px" },
          h("label", {}, t("Processors"), h("input", { type: "number", min: 1, max: 64, value: f.cpus, style: "width:90px", oninput: (e) => (f.cpus = +e.target.value) })),
          h("label", {}, t("Memory (MB)"), h("input", { type: "number", min: 256, step: 256, value: f.memory_mb, style: "width:120px", oninput: (e) => (f.memory_mb = +e.target.value) }))),
        h("label", {}, t("Network"), h("select", { onchange: (e) => (f.network = e.target.value) },
          [["lan", t("On your network")], ["nat", t("Behind the NAS (NAT)")], ["none", t("No network (safest for a first look)")]].map(([v, l]) => h("option", { value: v, selected: f.network === v }, l)))),
        note(`${dk.uefi ? t("Boots with UEFI (the disk has a GPT partition table).") : t("Boots with BIOS (the disk has an MBR partition table).")} ${t("A Windows VM gets a SATA disk and an Intel network card - hardware Windows has drivers for - so it starts without extra drivers. Windows may ask to be activated again on the new (virtual) hardware.")}`));
      const close = modal(`${t("Make a virtual machine")}: ${dk.name}`, content, [[t("Cancel")], [t("Create"), async () => {
        const r = await act(() => API.post("/api/clonezilla/vm", f), t("Creating the virtual machine - this takes a while for a big image"));
        if (r) { close(); done(); }
      }, "primary"]]);
    }

    async function files(p, part = null, path = "") {
      let d;
      try { d = await API.get("/api/clonezilla"); } catch (e) { return p.replaceChildren(h("div", { class: "note warn" }, e.message)); }
      const s = d.open;
      if (!s) return p.replaceChildren(h("div", { class: "card", style: "max-width:680px" }, h("p", { style: "margin:0" }, t("No disk is open. In Images, choose Browse files on one of the disks."))));
      const parts = s.parts.filter((x) => x.open);
      part = part || parts[0]?.name || null;
      const head = h("div", { class: "card", style: "display:grid;gap:8px" },
        h("div", { style: "display:flex;gap:10px;align-items:center;flex-wrap:wrap" },
          h("b", { translate: "no" }, `${s.name} · ${s.disk}`),
          h("button", { class: "btn", style: "margin-left:auto", onclick: async () => { await act(() => API.post("/api/clonezilla/close"), t("Closed")); files(p); } }, t("Close disk"))),
        h("div", { style: "display:flex;gap:6px;flex-wrap:wrap" },
          s.parts.map((x) => h("button", { class: `btn ${x.name === part ? "on" : ""}`, disabled: !x.open, title: x.error || "",
            onclick: () => files(p, x.name, "") }, `${t("Partition")} ${x.name}: ${x.fs || "?"}${x.label ? ` (${x.label})` : ""} · ${fmtBytes(x.size || 0)}${x.open ? "" : " - " + (x.error || "")}`))));
      if (!part) return p.replaceChildren(head, h("p", { class: "muted" }, t("None of this disk's partitions could be opened.")));
      const crumbs = path ? path.split("/") : [];
      const list = h("div");
      const sel = new Set();
      const dl = async (paths) => {
        const x = await API.post("/api/clonezilla/browse/download", { part, paths });
        const a = h("a", { href: x.url, download: "" }); document.body.append(a); a.click(); a.remove();
        if (paths.length > 1) toast(t("Downloading as a .zip file"));
      };
      p.replaceChildren(head,
        h("div", { class: "toolbar", style: "margin:10px 0;justify-content:space-between" },
          h("div", { style: "display:flex;gap:2px;flex-wrap:wrap;align-items:center" },
            h("button", { class: "fs-crumb", onclick: () => files(p, part, "") }, "/"),
            crumbs.map((c, i) => [h("span", { class: "muted" }, "›"), h("button", { class: "fs-crumb", translate: "no", onclick: () => files(p, part, crumbs.slice(0, i + 1).join("/")) }, c)])),
          h("button", { class: "btn primary", onclick: () => (sel.size ? dl([...sel]) : dl([path || "/"])) }, t("Download"))),
        note(t("Tick files or folders to download them; with nothing ticked, the whole folder is downloaded (folders as .zip).")),
        list);
      try {
        const r2 = await API.get(`/api/clonezilla/browse/list?part=${enc(part)}&path=${enc(path)}`);
        list.append(h("table", { class: "fs-table" },
          h("tr", {}, h("th", { style: "width:44px" }, ""), h("th", {}, t("Name")), h("th", { style: "width:100px" }, t("Size")), h("th", { style: "width:160px" }, t("Date"))),
          r2.items.map((it) => {
            const rel = path ? `${path}/${it.name}` : it.name;
            return h("tr", {},
              h("td", {}, it.kind === "dir" || it.kind === "file" ? h("input", { type: "checkbox", onchange: (e) => (e.target.checked ? sel.add(rel) : sel.delete(rel)) }) : null),
              h("td", {}, h("div", { style: "display:flex;gap:8px;align-items:center;min-width:0" }, fsIcon(it, 18),
                it.dir ? h("button", { class: "fs-crumb", translate: "no", onclick: () => files(p, part, rel) }, it.name)
                  : h("span", { translate: "no", class: it.kind === "file" ? "" : "muted" }, it.name))),
              h("td", { class: "muted" }, it.kind === "file" ? fmtBytes(it.size) : ""),
              h("td", { class: "muted" }, DATE_FMT.format(new Date(it.mtime * 1000))));
          })),
          r2.total > r2.items.length ? h("p", { class: "muted" }, `${r2.total - r2.items.length} ${t("more not shown - download the folder")}`) : null);
      } catch (e) { list.replaceChildren(h("div", { class: "note warn" }, e.message)); }
    }

    const show = sectioned({
      images: { label: t("Clonezilla images"), render: images },
      files: { label: t("Files"), render: (p) => files(p) },
    }, body);
  },
});
