// Virtual Machine Manager (backend: vmm.py - QEMU/KVM through libvirt, installed on request).
// Sections like a hypervisor console: Overview, Virtual Machines (table + details), Storage, Network, Images.
WM.register("vmm", {
  name: "Virtual Machine Manager", icon: "🖥", color: "#0ea5e9", w: 1100, h: 700,
  open(body, win) {
    let timer = null;
    win.cleanup.push(() => clearTimeout(timer));
    const GB = 1024 ** 3;
    const gb = (b) => `${(b / GB).toFixed(b < 10 * GB ? 1 : 0)} GB`;
    const STATE = { running: ["ok", "Running"], "shut off": ["", "Off"], paused: ["warn", "Paused"], "in shutdown": ["warn", "Shutting down"] };
    const enc = encodeURIComponent;
    let lastD = { ports: [], nas_port: "", vms: [], locations: [] };
    let selected = null;                 // the VM picked in the table
    const cpuPrev = {};                  // name -> {t, cpu_time} (CPU % from two readings)

    const portSelect = (value, onchange) => h("select", { onchange: (e) => onchange(e.target.value) },
      h("option", { value: "", selected: !value }, `${t("Automatic - the port the NAS uses")}${lastD.nas_port ? ` (${lastD.nas_port})` : ""}`),
      (lastD.ports || []).map((p) => h("option", { value: p, selected: value === p, translate: "no" }, p)));
    const netLabel = (vm) => vm.network === "lan" ? `${t("on your network")}${vm.port_now ? ` · ${vm.port_now}` : ""}`
      : vm.network === "nat" ? t("behind the NAS (NAT)") : t("no network");
    const bar = (pct, cls = "") => h("div", { class: "bar " + cls, style: "flex:1" }, h("div", { style: `width:${Math.max(0, Math.min(100, pct))}%` }));
    const statCard = (icon, title, big, sub, ok = true, onclick) => h("button", { class: "card vmm-stat" + (ok ? "" : " warn"), onclick },
      h("div", { class: "vmm-stat-head" }, svgIcon(icon, 16), h("span", {}, t(title))),
      h("div", { class: "vmm-stat-big" }, String(big)), h("div", { class: "vmm-stat-sub" }, sub));
    const stop = () => clearTimeout(timer);

    async function cpuPct(vm) {
      if (!vm.running) return null;
      try {
        const s = await API.get(`/api/vms/${enc(vm.name)}/stats`);
        const p = cpuPrev[vm.name]; cpuPrev[vm.name] = s;
        if (!p || !s.cpu_time || !p.cpu_time) return null;
        return Math.max(0, Math.min(100, ((s.cpu_time - p.cpu_time) / 1e9) / (s.t - p.t) / (s.vcpus || vm.cpus || 1) * 100));
      } catch { return null; }
    }

    // ---------- Overview ----------
    async function overview(p) {
      stop();
      const [d, stats, nets, stor] = await Promise.all([API.get("/api/vms"), API.get("/api/system/stats"),
        API.get("/api/vms/networks").catch(() => ({ networks: [] })), API.get("/api/vms/storage").catch(() => ({ pools: [] }))]);
      lastD = d;
      if (!d.installed) return drawInstall(p, d);
      const running = d.vms.filter((v) => v.running).length;
      const down = (nets.networks || []).filter((n) => n.vms.length && !n.up && n.kind !== "nat");
      const healthy = d.kvm && !down.length;
      p.replaceChildren(
        h("div", { class: "w-health " + (healthy ? "ok" : "warn"), style: "margin-bottom:14px" },
          h("div", { class: "w-health-icon" }, healthy ? "✓" : "!"),
          h("div", {}, h("div", { class: "w-health-title" }, healthy ? t("Healthy") : t("Attention needed")),
            h("div", { class: "muted", style: "font-size:13px" }, healthy ? t("Your virtual machines are running well.")
              : !d.kvm ? t("Hardware virtualization is off: VMs run, but slowly (turn on VT-x / AMD-V in the BIOS).")
              : `${t("A network your VMs use has no connection")}: ${down.map((n) => n.name).join(", ")}`))),
        h("div", { class: "vmm-stats" },
          statCard("vmm", "Virtual machines", `${running} / ${d.vms.length}`, t("running"), true, () => show("vms")),
          statCard("storage", "Storage", (stor.pools || []).length, gb((stor.pools || []).reduce((a, x) => a + x.vms.reduce((b, v) => b + v.used, 0), 0)) + " " + t("used by VMs"), true, () => show("storage")),
          statCard("cp_network", "Networks", (nets.networks || []).filter((n) => n.kind !== "nat").length, down.length ? t("one has no connection") : t("connected"), !down.length, () => show("network"))),
        h("div", { class: "card", style: "display:grid;grid-template-columns:auto 1fr 1fr;gap:14px;align-items:center;margin-top:12px" },
          h("b", {}, t("This NAS")),
          h("div", { style: "display:flex;gap:8px;align-items:center" }, h("span", { class: "muted" }, "CPU"), bar(stats.cpu), h("span", {}, `${stats.cpu.toFixed(0)}%`)),
          h("div", { style: "display:flex;gap:8px;align-items:center" }, h("span", { class: "muted" }, "RAM"), bar(stats.mem.percent),
            h("span", {}, `${gb(d.memory_total - d.memory_free)} / ${gb(d.memory_total)}`))),
        h("p", { class: "muted", style: "font-size:12px;margin-top:10px" }, `${d.cpus} ${t("processor threads")} · ${gb(d.memory_free)} ${t("memory free for VMs")}`));
      timer = setTimeout(() => p.isConnected && overview(p), 10000);
    }

    // ---------- Virtual machines: table + details ----------
    async function vmsView(p) {
      stop();
      const d = await API.get("/api/vms");
      lastD = d;
      if (!d.installed) return drawInstall(p, d);
      if (selected && !d.vms.some((v) => v.name === selected)) selected = null;
      if (!selected && d.vms.length) selected = d.vms[0].name;
      const cpu = Object.fromEntries(await Promise.all(d.vms.map(async (v) => [v.name, await cpuPct(v)])));
      const vm = d.vms.find((v) => v.name === selected);
      const doAct = async (a, label) => { await act(() => API.post(`/api/vms/${enc(vm.name)}/${a}`), label); setTimeout(() => vmsView(p), 1500); };
      const menu = h("div", { class: "vmm-menu hidden" });
      const menuItem = (label, fn, cls = "", disabled = false) => h("button", { class: cls, disabled, onclick: () => { menu.classList.add("hidden"); fn(); } }, t(label));
      if (vm) menu.append(
        menuItem("Edit", () => editVM(vm, () => vmsView(p))),
        vm.snapshots_supported ? menuItem("Snapshots", () => snapsVM(vm)) : null,
        menuItem("Clone", () => cloneVM(vm, () => vmsView(p))),
        menuItem("Export", () => exportVM(vm)),
        vm.running ? menuItem("Restart", () => doAct("reboot", "Restarting")) : null,
        vm.running ? menuItem("Force stop", () => { if (confirm(t("Force stop? This is like pulling the power plug - unsaved work in the VM is lost."))) doAct("stop", "Stopped"); }, "danger") : null,
        h("hr"),
        menuItem("Delete", async () => {
          if (!confirm(`${t("Delete the VM")} ${vm.name}? ${t("Its disks and snapshots are deleted too. This cannot be undone.")}`)) return;
          await act(() => API.del(`/api/vms/${enc(vm.name)}`), "Deleted"); selected = null; vmsView(p);
        }, "danger", vm.running));
      const toolbar = h("div", { class: "toolbar", style: "position:relative" },
        h("button", { class: "btn primary", onclick: () => createVM(d, () => vmsView(p)) }, t("Create")),
        h("button", { class: "btn", onclick: () => importVM(d, () => vmsView(p)) }, t("Import")),
        h("button", { class: "btn", disabled: !vm?.running, onclick: async () => {
          const r = await API.post(`/api/vms/${enc(vm.name)}/console`); window.open(r.url, `vm-${vm.name}`, "width=1100,height=760");
        } }, t("Console")),
        vm && !vm.running ? h("button", { class: "btn", onclick: () => doAct("start", "Starting") }, t("Start"))
          : h("button", { class: "btn", disabled: !vm, onclick: () => doAct("shutdown", "Shutting down") }, t("Shut down")),
        h("button", { class: "btn", disabled: !vm, onclick: (e) => { e.stopPropagation(); menu.classList.toggle("hidden"); } }, t("Action"), " ▾"),
        menu,
        h("span", { class: "muted", style: "margin-left:auto;font-size:12px" }, `${t("Memory free")}: ${gb(d.memory_free)} / ${gb(d.memory_total)}`));
      p.onclick = () => menu.classList.add("hidden");
      // the address to reach the VM at, in full (click copies it); any others as "+N" with all of them on hover
      const ipCell = (ips) => {
        ips = ips.filter((ip) => !/^(127\.|169\.254\.)/.test(ip));
        if (!ips.length) return "-";
        return h("span", { title: ips.join("\n") + "\n\n" + t("Click to copy") },
          h("a", { href: "#", onclick: (e) => { e.preventDefault(); e.stopPropagation(); navigator.clipboard?.writeText(ips[0]).then(() => toast(t("Copied") + ": " + ips[0]), () => {}); } }, ips[0]),
          ips.length > 1 ? h("span", { class: "muted" }, ` +${ips.length - 1}`) : null);
      };
      const row = (v) => {
        const [cls, label] = STATE[v.state] || ["", v.state];
        return h("tr", { class: v.name === selected ? "on" : "", style: "cursor:pointer", onclick: () => { selected = v.name; vmsView(p); } },
          h("td", { translate: "no" }, h("b", {}, v.name)), h("td", {}, h("span", { class: "pill " + cls }, t(label))),
          h("td", { translate: "no", style: "white-space:nowrap" }, ipCell(v.ip || [])), h("td", {}, netLabel(v)),
          h("td", {}, cpu[v.name] == null ? "-" : `${cpu[v.name].toFixed(1)}%`),
          h("td", {}, `${v.cpus} CPU · ${gb(v.memory_mb * 1024 * 1024)}`));
      };
      const table = d.vms.length ? h("div", { class: "vmm-table" }, h("table", { class: "fs-table" },
          h("tr", {}, ...["Name", "Status", "IP", "Network", "CPU", "Size"].map((x) => h("th", {}, t(x)))), d.vms.map(row)))
        : h("p", { class: "muted" }, t("No virtual machines yet. Create one from an installer image (.iso) in a shared folder, or import a disk image from another hypervisor (VMware, VirtualBox, Hyper-V, Proxmox)."));
      p.replaceChildren(d.kvm ? h("span") : h("div", { class: "note warn" }, t("This computer's processor doesn't offer hardware virtualization to Cairnstone NAS (switched off in the BIOS/UEFI, or the NAS itself runs in a VM without nested virtualization): VMs still run, but much slower.")),
        toolbar, table, vm ? details(vm, cpu[vm.name]) : null);
      if (d.vms.some((v) => ["in shutdown", "running"].includes(v.state))) timer = setTimeout(() => p.isConnected && vmsView(p), 5000);
    }

    function details(vm, cpu) {
      const box = h("div");
      const tabs = { general: t("General"), disks: t("Virtual disks"), network: t("Network") };
      const kv = (k, v) => h("tr", {}, h("td", { class: "muted", style: "width:180px" }, t(k)), h("td", {}, v));
      const show_ = (k) => {
        head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
        box.replaceChildren(k === "general" ? h("table", { class: "kv" },
            kv("Name", vm.name), vm.desc ? kv("Description", vm.desc) : null,
            kv("Operating system", vm.os === "windows" ? "Windows" : vm.os === "linux" ? "Linux" : t("Other")),
            vm.running ? kv("IP address", (vm.ip || []).filter((ip) => !/^(127\.|169\.254\.)/.test(ip)).join(", ") || t("not known yet (install the guest agent for it)")) : null,
            kv("Processors", String(vm.cpus)), kv("Memory", gb(vm.memory_mb * 1024 * 1024)),
            kv("Firmware", vm.uefi ? "UEFI" : t("BIOS (legacy)")), kv("Boots from", vm.boot_from === "cdrom" ? t("installer image first") : t("virtual disk first")),
            kv("Installer image", vm.iso_loaded ? (vm.iso || t("an image")).replace(/^lib:.*\//, "") : t("none")),
            kv("Starts with the NAS", vm.autostart ? t("Yes") : t("No")), kv("Stored on", vm.location || "-"))
          : k === "disks" ? h("table", { class: "kv" }, (vm.disks || []).map((x, i) => kv(`${t("Virtual disk")} ${i + 1}`, `${gb(x.size)} · ${x.file}`)))
          : h("table", { class: "kv" }, kv("Connection", netLabel(vm)), kv("Network port setting", vm.port || t("Automatic")),
              kv("Adapter", vm.nic_model || "-"), kv("IP address", (vm.ip || []).join(", ") || (vm.running ? t("not known yet (install the guest agent for it)") : "-"))));
      };
      const head = h("div", { class: "vmm-tabs" }, Object.entries(tabs).map(([k, l]) => h("button", { "data-k": k, onclick: () => show_(k) }, l)));
      const meters = vm.running ? h("div", { class: "vmm-meters" },
        h("div", {}, h("div", { class: "muted", style: "font-size:12px" }, t("CPU")), h("div", { style: "display:flex;gap:8px;align-items:center" }, bar(cpu || 0), h("span", {}, cpu == null ? "…" : `${cpu.toFixed(1)}%`))),
        h("div", {}, h("div", { class: "muted", style: "font-size:12px" }, t("Memory")), h("div", { style: "display:flex;gap:8px;align-items:center" }, bar(100), h("span", {}, gb(vm.memory_mb * 1024 * 1024))))) : null;
      show_("general");
      return h("div", { class: "card vmm-details" }, head, h("div", { class: "vmm-details-body" }, box, meters));
    }

    // ---------- Storage ----------
    async function storageView(p) {
      stop();
      const s = await API.get("/api/vms/storage");
      p.replaceChildren(h("h3", { class: "section-title" }, t("Storage pools")),
        h("table", { class: "fs-table" }, h("tr", {}, ...["Pool", "Free", "Capacity", "VMs", "VM disks (allocated)", "VM disks (used)"].map((x) => h("th", {}, t(x)))),
          s.pools.map((x) => h("tr", {}, h("td", {}, h("b", {}, x.label)), h("td", {}, gb(x.free)), h("td", {}, gb(x.total)), h("td", {}, String(x.vms.length)),
            h("td", {}, gb(x.vms.reduce((a, v) => a + v.allocated, 0))), h("td", {}, gb(x.vms.reduce((a, v) => a + v.used, 0)))))),
        ...s.pools.filter((x) => x.vms.length).map((x) => h("div", { class: "card", style: "margin-top:12px" }, h("b", {}, x.label),
          h("table", { class: "kv" }, x.vms.map((v) => h("tr", {}, h("td", { translate: "no" }, v.name), h("td", { class: "muted" }, `${gb(v.used)} ${t("used of")} ${gb(v.allocated)}`)))))),
        h("p", { class: "muted", style: "font-size:12px" }, t("A VM's disk takes space only for what it has written (allocated = its full size). Pools on SSDs or NVMe make VMs much faster than hard drives.")));
    }

    // ---------- Network ----------
    const netPrev = {};
    async function networkView(p) {
      stop();
      const r = await API.get("/api/vms/networks"), now = Date.now() / 1000;
      const rate = (n, k) => { const pv = netPrev[n.name]; return pv ? (n[k] - pv[k]) / Math.max(1, now - pv.t) : null; };
      const kinds = { port: t("Network port"), bond: t("Link aggregation (bond)"), vlan: "VLAN", nat: t("Behind the NAS (NAT)") };
      p.replaceChildren(
        h("div", { class: "toolbar" }, h("button", { class: "btn", onclick: () => openControl("network") }, t("Ports, bonds and VLANs…")),
          h("span", { class: "muted", style: "font-size:12px" }, t("VLANs and bonds made in Control Panel > Network show up here for VMs. A VLAN only for VMs can be left without an IPv4 address for the NAS."))),
        h("table", { class: "fs-table" }, h("tr", {}, ...["Network", "Type", "Status", "Speed", "Received", "Sent", "VMs"].map((x) => h("th", {}, t(x)))),
          r.networks.map((n) => h("tr", {},
            h("td", { translate: "no" }, h("b", {}, n.name), n.nas ? h("span", { class: "muted" }, ` · ${t("the NAS")}`) : null),
            h("td", {}, kinds[n.kind] || n.kind),
            h("td", {}, h("span", { class: "pill " + (n.up ? "ok" : n.vms.length ? "bad" : "") }, n.up ? t("Connected") : t("No cable"))),
            h("td", {}, n.speed_mbps ? (n.speed_mbps >= 1000 ? `${n.speed_mbps / 1000} Gbps` : `${n.speed_mbps} Mbps`) : "-"),
            h("td", {}, rate(n, "rx") == null || n.kind === "nat" ? "-" : `${fmtBytes(rate(n, "rx"))}/s`),
            h("td", {}, rate(n, "tx") == null || n.kind === "nat" ? "-" : `${fmtBytes(rate(n, "tx"))}/s`),
            h("td", { translate: "no", style: "white-space:normal" }, n.vms.join(", ") || "-")))));
      for (const n of r.networks) netPrev[n.name] = { rx: n.rx, tx: n.tx, t: now };
      timer = setTimeout(() => p.isConnected && networkView(p), 3000);
    }

    // ---------- Images (installer image library) ----------
    async function imagesView(p) {
      stop();
      const [r, d] = await Promise.all([API.get("/api/vms/images"), API.get("/api/vms")]);
      lastD = d;
      const prog = h("div", { class: "muted", style: "font-size:13px" });
      const poolSel = h("select", {}, d.locations.map((l) => h("option", { value: l.mount }, `${l.label || l.mount}`)));
      const fileIn = h("input", { type: "file", accept: ".iso,.img", class: "hidden", onchange: () => {
        const f = fileIn.files[0]; if (!f) return;
        const x = new XMLHttpRequest();
        x.open("POST", `/api/vms/images/upload?pool=${enc(poolSel.value)}&name=${enc(f.name)}`);
        x.setRequestHeader("Authorization", `Bearer ${API.token}`);
        x.upload.onprogress = (e) => { prog.textContent = `${t("Uploading")} ${f.name}: ${Math.round(e.loaded / e.total * 100)}% (${fmtBytes(e.loaded)} / ${fmtBytes(e.total)})`; };
        x.onload = () => { prog.textContent = ""; if (x.status < 300) { toast(t("Added to the library")); imagesView(p); } else toast("Error: " + (JSON.parse(x.responseText || "{}").detail || x.statusText)); };
        x.onerror = () => { prog.textContent = ""; toast(t("The upload failed")); };
        x.send(f);
      } });
      p.replaceChildren(
        h("div", { class: "toolbar" },
          h("button", { class: "btn primary", onclick: () => fileIn.click() }, t("Upload from this computer")),
          h("button", { class: "btn", onclick: async () => {
            const path = await pickFile(t("Installer image"), [".iso", ".img"]); if (!path) return;
            await act(() => API.post("/api/vms/images/import", { path, pool: poolSel.value }), "Added to the library"); imagesView(p);
          } }, t("Add from a shared folder…")),
          h("label", { style: "display:flex;gap:6px;align-items:center;margin-left:auto" }, h("span", { class: "muted" }, t("Keep on")), poolSel), fileIn),
        prog,
        r.images.length ? h("table", { class: "fs-table" }, h("tr", {}, ...[["Image", "44%"], ["Pool", ""], ["Size", ""], ["Used by", ""], ["", "110px"]].map(([x, w]) => h("th", { style: w ? `width:${w}` : "" }, x ? t(x) : ""))),
          r.images.map((im) => h("tr", {}, h("td", { translate: "no" }, "💿 ", im.name), h("td", {}, im.pool), h("td", {}, fmtBytes(im.size)),
            h("td", { translate: "no" }, im.used_by.join(", ") || "-"),
            h("td", { style: "text-align:right" }, h("button", { class: "btn danger", disabled: im.used_by.length > 0, title: im.used_by.length ? t("Eject it from these VMs first") : "",
              onclick: async () => { if (!confirm(`${t("Delete")} ${im.name}?`)) return; await act(() => API.del(`/api/vms/images?ref=${enc(im.ref)}`), "Deleted"); imagesView(p); } }, t("Delete"))))))
          : h("p", { class: "muted" }, t("No images yet. Add the installers you use (Windows, Debian, Ubuntu…): they're kept on a pool for VMs and picked by name when you create one. Keep them on the pool where your VMs live - then using one is instant.")));
    }

    function drawInstall(p, d) {
      p.replaceChildren(h("h2", {}, "Virtual Machine Manager"),
        h("div", { class: "card", style: "max-width:640px" },
          h("p", {}, t("Run Windows, Linux and other operating systems in virtual machines on the NAS, with their disks on your storage pools, snapshots, and their screen in the browser.")),
          h("p", { class: "muted" }, t("Installing downloads QEMU/KVM, libvirt, UEFI firmware and the browser console (about 300 MB).")),
          d.kvm ? null : h("div", { class: "note warn" }, t("Hardware virtualization isn't available: VMs will run, but slowly.")),
          d.installing ? h("div", { class: "muted" }, "⏳ ", t("Installing… this takes a few minutes."))
            : h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/vms/install"), "Installing"); overview(p); } }, t("Install Virtual Machine Manager"))));
      if (d.installing) timer = setTimeout(() => p.isConnected && overview(p), 5000);
    }

    // a file in a shared folder (installer image or disk image)
    async function pickFile(title, exts) {
      let cur = "";
      const list = h("div", { class: "fs-picker", style: "max-height:340px;overflow:auto" });
      const label = h("div", { class: "mono muted", style: "font-size:12px;margin-top:8px" });
      let chosen = null;
      const show = async (path) => {
        cur = path; label.textContent = "/" + path;
        const items = path ? (await API.get(`/api/files/list?path=${encodeURIComponent(path)}`).catch(() => ({ items: [] }))).items
          : (await API.get("/api/files/shares")).map((s) => ({ name: s.name, dir: true }));
        list.replaceChildren(
          path ? h("button", { class: "fs-node", onclick: () => show(path.split("/").slice(0, -1).join("/")) }, "⬑ ..") : null,
          ...items.filter((it) => it.dir || exts.some((x) => it.name.toLowerCase().endsWith(x))).map((it) => {
            const p = path ? `${path}/${it.name}` : it.name;
            return h("button", { class: "fs-node", translate: "no", onclick: () => {
              if (it.dir) return show(p);
              chosen = p; label.textContent = "/" + p;
              list.querySelectorAll(".fs-node").forEach((b) => b.classList.toggle("on", b.textContent.endsWith(it.name)));
            } }, it.dir ? "📁 " : "💿 ", it.name);
          }));
      };
      await show("");
      return new Promise((resolve) => {
        const close = modal(title, h("div", {}, list, label), [["Cancel", () => { close(); resolve(null); }],
          ["Choose", () => { close(); resolve(chosen); }, "primary"]]);
      });
    }


    // the installer image: one from the library, or a file in a shared folder
    async function isoChooser(f, key, label) {
      const lib = (await API.get("/api/vms/images").catch(() => ({ images: [] }))).images;
      const sel = h("select", { onchange: async (e) => {
        if (e.target.value === "__share") {
          const pth = await pickFile(t("Installer image"), [".iso", ".img"]);
          if (pth) { f[key] = pth; sel.insertBefore(h("option", { value: pth, selected: true }, "/" + pth), sel.lastChild); } else sel.value = f[key] || "";
        } else f[key] = e.target.value;
      } },
        h("option", { value: "" }, t("none")),
        lib.map((im) => h("option", { value: im.ref, selected: f[key] === im.ref, translate: "no" }, `💿 ${im.name} (${im.pool})`)),
        h("option", { value: "__share" }, t("From a shared folder…")));
      return h("label", {}, t(label), sel);
    }

    async function createVM(d, done) {
      const f = { name: "", os: "linux", cpus: 2, memory_mb: 2048, disk_gb: 32, uefi: true, network: "lan", iso: "", import_image: "",
                  location: d.locations[0]?.mount || "", autostart: false, start: true, port: "" };
      const imgLabel = h("span", { class: "mono", translate: "no" }, t("none"));
      const num = (k, min, max, step = 1) => h("input", { type: "number", min, max, step, value: f[k], oninput: (e) => (f[k] = +e.target.value) });
      const sel = (k, opts) => h("select", { onchange: (e) => (f[k] = e.target.value) }, opts.map(([v, l]) => h("option", { value: v, selected: f[k] === v }, t(l))));
      const portRow = h("label", {}, t("Network port"), portSelect("", (v) => (f.port = v)),
        h("div", { class: "muted", style: "font-size:12px" }, t("A port, bond or VLAN set up in Control Panel > Network. Automatic follows the NAS when its own port changes.")));
      const form = h("div", { class: "form" },
        h("label", {}, t("Name"), h("input", { oninput: (e) => (f.name = e.target.value.trim()), placeholder: "win11" })),
        h("label", {}, t("Operating system"), sel("os", [["linux", "Linux"], ["windows", "Windows"], ["other", "Other"]])),
        h("div", { style: "display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px" },
          h("label", {}, t("Processors"), num("cpus", 1, d.cpus || 64)), h("label", {}, t("Memory (MB)"), num("memory_mb", 256, 1048576, 256)),
          h("label", {}, t("Disk (GB)"), num("disk_gb", 1, 65536))),
        h("label", {}, t("Volume"), sel("location", d.locations.map((l) => [l.mount, `${l.label || l.mount} (${l.mount})`]))),
        await isoChooser(f, "iso", "Installer image"),
        h("div", {}, h("button", { class: "btn", type: "button", onclick: async () => { const pth = await pickFile(t("Disk image to import"), [".qcow2", ".vmdk", ".vdi", ".vhd", ".vhdx", ".img", ".raw"]); if (pth) { f.import_image = pth; imgLabel.textContent = "/" + pth; } } }, t("Or import a disk image…")), " ", imgLabel),
        h("label", {}, t("Network"), h("select", { onchange: (e) => { f.network = e.target.value; portRow.classList.toggle("hidden", f.network !== "lan"); } },
          [["lan", "On your network (gets its own address from your router)"], ["nat", "Behind the NAS (NAT)"], ["none", "No network"]].map(([v, l]) => h("option", { value: v, selected: f.network === v }, t(l))))),
        portRow,
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.uefi, onchange: (e) => (f.uefi = e.target.checked) }), t("UEFI firmware (needed for Windows 11; turn off for old systems that only boot with BIOS)")),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.autostart, onchange: (e) => (f.autostart = e.target.checked) }), t("Start with the NAS")),
        h("p", { class: "muted", style: "font-size:12px" }, t("Windows: the VM gets a TPM 2.0 and devices its installer knows. Linux: fast virtio devices. A VM on your network can't talk to the NAS directly (use NAT for that) - everything else on your network can reach it.")));
      let busy = false;
      const close = modal(t("Create a VM"), form, [["Cancel", null], [t("Create"), async (e) => {
        if (busy) return;
        if (!f.name) return toast(t("Give the VM a name"));
        const btn = e.currentTarget, label = btn.textContent;
        busy = true; btn.disabled = true;
        btn.textContent = (f.iso && !f.iso.startsWith("lib:")) || f.import_image ? t("Creating - copying the image…") : t("Creating…");
        try { await act(() => API.post("/api/vms", f), "VM created"); selected = f.name; close(); done(); }
        catch { /* (shown) */ }
        finally { busy = false; btn.disabled = false; btn.textContent = label; }
      }, "primary"]]);
    }

    async function editVM(vm, done) {
      const f = { cpus: vm.cpus, memory_mb: vm.memory_mb, autostart: vm.autostart, port: vm.port || "", desc: vm.desc || "",
                  boot_from: vm.boot_from || "disk", iso: vm.iso_loaded ? (vm.iso || "") : "" };
      const isoBefore = f.iso;
      const off = !vm.running;
      const note = (txt) => h("div", { class: "muted", style: "font-size:12px" }, txt);
      const tabs = {
        general: [t("General"), h("div", { class: "form" },
          h("label", {}, t("Description"), h("textarea", { rows: 2, oninput: (e) => (f.desc = e.target.value) }, f.desc)),
          h("div", { style: "display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px" },
            h("label", {}, t("Processors"), h("input", { type: "number", min: 1, max: 64, value: f.cpus, disabled: !off, oninput: (e) => (f.cpus = +e.target.value) })),
            h("label", {}, t("Memory (MB)"), h("input", { type: "number", min: 256, step: 256, value: f.memory_mb, disabled: !off, oninput: (e) => (f.memory_mb = +e.target.value) }))),
          off ? null : note(t("Processors, memory and disks can be changed while the VM is off.")))],
        storage: [t("Storage"), h("div", { class: "form" },
          (vm.disks || []).map((x, i) => h("div", {}, h("b", {}, `${t("Virtual disk")} ${i + 1}`), " ", h("span", { class: "muted" }, `${gb(x.size)} · ${x.file}`))),
          h("label", {}, t("Grow the first disk to (GB)"), h("input", { type: "number", min: 1, placeholder: gb(vm.disks?.[0]?.size || 0), disabled: !off, oninput: (e) => (f.grow_disk_gb = +e.target.value || undefined) })),
          h("label", {}, t("Add a disk (GB)"), h("input", { type: "number", min: 1, placeholder: "e.g. 100", disabled: !off, oninput: (e) => (f.add_disk_gb = +e.target.value || undefined) })),
          note(t("A disk can only grow; inside the VM, extend its partition afterwards. A new disk appears in the VM as an empty drive to format.")))],
        network: [t("Network"), h("div", { class: "form" },
          h("div", {}, t("Connection"), ": ", h("b", {}, netLabel(vm))),
          vm.network === "lan" ? h("label", {}, t("Network port"), portSelect(f.port, (v) => (f.port = v))) : null,
          note(vm.network === "lan" ? (vm.running ? t("Takes effect when the VM is next started (Shut down, then Start - a restart from inside the VM isn't enough).")
            : t("A port, bond or VLAN set up in Control Panel > Network. Automatic follows the NAS when its own port changes.")) : t("This VM isn't on your network directly.")))],
        others: [t("Others"), h("div", { class: "form" },
          await isoChooser(f, "iso", "Installer image"),
          h("label", {}, t("Boot from"), h("select", { onchange: (e) => (f.boot_from = e.target.value) },
            [["disk", "Virtual disk first"], ["cdrom", "Installer image first"]].map(([v, l]) => h("option", { value: v, selected: f.boot_from === v }, t(l))))),
          h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.autostart, onchange: (e) => (f.autostart = e.target.checked) }), t("Start with the NAS")),
          note(`${t("Firmware")}: ${vm.uefi ? "UEFI" : t("BIOS (legacy)")}`))],
      };
      const body_ = h("div"), head = h("div", { class: "vmm-tabs" });
      const showTab = (k) => { head.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === k)); body_.replaceChildren(tabs[k][1]); };
      head.append(...Object.entries(tabs).map(([k, [l]]) => h("button", { "data-k": k, onclick: () => showTab(k) }, l)));
      showTab("general");
      const close = modal(`${t("Edit")} ${vm.name}`, h("div", {}, head, body_), [["Cancel", null], ["Save", async () => {
        const b = { autostart: f.autostart, boot_from: f.boot_from, description: f.desc,
          ...(f.iso !== isoBefore ? { iso: f.iso } : {}), ...(vm.network === "lan" && f.port !== (vm.port || "") ? { port: f.port } : {}),
          ...(off ? { cpus: f.cpus, memory_mb: f.memory_mb, ...(f.grow_disk_gb ? { grow_disk_gb: f.grow_disk_gb } : {}), ...(f.add_disk_gb ? { add_disk_gb: f.add_disk_gb } : {}) } : {}) };
        try { await act(() => API.put(`/api/vms/${enc(vm.name)}`, b), "Saved"); close(); done(); } catch { /* (shown) */ }
      }, "primary"]]);
    }

    async function snapsVM(vm) {
      const box = h("div");
      const n = encodeURIComponent(vm.name);
      const redraw = async () => {
        const list = await API.get(`/api/vms/${n}/snapshots`);
        box.replaceChildren(
          h("p", { class: "muted", style: "font-size:12px" }, t("A snapshot keeps the VM's disks and UEFI settings as they are now (instant, takes space only for what changes later). Taken while the VM runs, it's like pulling the plug at that moment - the guest's agent, if installed, makes it cleaner.")),
          h("div", { class: "toolbar" }, h("button", { class: "btn primary", onclick: async () => {
            const note = prompt(t("Note (optional)"), "") ?? null; if (note === null) return;
            await act(() => API.post(`/api/vms/${n}/snapshots`, { note }), "Snapshot taken"); redraw();
          } }, t("Take snapshot"))),
          list.length ? h("table", { class: "kv" }, list.map((s) => h("tr", {},
            h("td", {}, new Date(s.time * 1000).toLocaleString(), s.note ? h("div", { class: "muted", style: "font-size:12px" }, s.note) : null),
            h("td", { style: "text-align:right;white-space:nowrap" },
              h("button", { class: "btn", disabled: vm.running, title: vm.running ? t("Shut the VM down first") : "", onclick: async () => {
                if (!confirm(t("Go back to this snapshot? The current state is saved as a snapshot first."))) return;
                await act(() => API.post(`/api/vms/${n}/snapshots/${s.id}/revert`), "Done"); redraw();
              } }, t("Go back")), " ",
              h("button", { class: "btn danger", onclick: async () => {
                if (!confirm(t("Delete this snapshot?"))) return;
                await act(() => API.del(`/api/vms/${n}/snapshots/${s.id}`), "Deleted"); redraw();
              } }, t("Delete")))))) : h("p", { class: "muted" }, t("No snapshots yet.")));
      };
      await redraw();
      modal(`${t("Snapshots")}: ${vm.name}`, box);
    }

    // ---------- clone / export / import (background jobs) ----------
    async function followJob(key, label, done) {
      toast(`${t(label)}…`);
      for (let i = 0; i < 2400; i++) {
        await new Promise((r) => setTimeout(r, 1500));
        const j = (await API.get("/api/vms/jobs").catch(() => ({})))[key];
        if (!j || j.state === "running") continue;
        if (j.state === "done") toast(`${t(label)}: ${t("done")}`); else toast(`${t(label)}: ${j.detail || t("failed")}`);
        return done && done();
      }
    }

    function cloneVM(vm, done) {
      const f = { new_name: `${vm.name}-copy`, location: "" };
      const content = h("div", { class: "form" },
        h("p", { class: "muted", style: "font-size:13px" }, vm.running
          ? t("The VM keeps running: the copy is taken from a snapshot of this moment (like pulling the plug). It gets its own network address (new MAC).")
          : t("A full copy with its own name and network address (new MAC). On the same Btrfs volume it is instant and takes no extra space until the two differ.")),
        h("label", {}, t("Name of the copy"), h("input", { value: f.new_name, oninput: (e) => (f.new_name = e.target.value.trim()) })),
        (lastD.locations || []).length > 1 ? h("label", {}, t("Stored on"), h("select", { onchange: (e) => (f.location = e.target.value) },
          h("option", { value: "" }, t("Same volume as the original")), lastD.locations.map((l) => h("option", { value: l.mount }, l.label || l.mount)))) : null);
      const close = modal(`${t("Clone")}: ${vm.name}`, content, [[t("Cancel")], [t("Clone"), async () => {
        const r = await act(() => API.post(`/api/vms/${enc(vm.name)}/clone`, f));
        if (r?.job) { close(); followJob(r.job, "Cloning", done); }
      }, "primary"]]);
    }

    async function exportVM(vm) {
      const shares = (await API.get("/api/shares")).filter((s) => !s.usb);
      const f = { share: shares[0]?.name || "" };
      const content = h("div", { class: "form" },
        h("p", { class: "muted", style: "font-size:13px" }, t("A copy of the VM - its disks, UEFI settings and definition - goes into the folder \"VM exports\" of a shared folder. Import it again here or on another Cairnstone NAS; the .qcow2 disks also work in Proxmox, virt-manager and others.")),
        h("label", {}, t("Shared folder"), h("select", { onchange: (e) => (f.share = e.target.value) }, shares.map((s) => h("option", { value: s.name }, s.name)))),
        vm.running ? h("p", { class: "muted", style: "font-size:12px" }, t("The VM keeps running: the export is taken from a snapshot of this moment.")) : null);
      const close = modal(`${t("Export")}: ${vm.name}`, content, [[t("Cancel")], [t("Export"), async () => {
        const r = await act(() => API.post(`/api/vms/${enc(vm.name)}/export`, f));
        if (r?.job) { close(); followJob(r.job, "Exporting"); }
      }, "primary"]]);
    }

    async function importVM(d, done) {
      const ex = await API.get("/api/vms/exports").catch(() => []);
      if (!ex.length) return modal(t("Import"), h("p", { class: "muted" }, t("No VM exports found. Export a VM first (Action > Export): it lands in \"VM exports\" in a shared folder, and shows up here. To bring in a disk from VMware, VirtualBox, Hyper-V or Proxmox, use Create > import a disk image.")));
      const f = { pick: 0, name: ex[0].folder.replace(/-\d{8}-\d{6}$/, ""), location: d.locations?.[0]?.mount || "" };
      const nameIn = h("input", { value: f.name, oninput: (e) => (f.name = e.target.value.trim()) });
      const content = h("div", { class: "form" },
        h("label", {}, t("Export"), h("select", { onchange: (e) => { f.pick = +e.target.value; nameIn.value = f.name = ex[f.pick].folder.replace(/-\d{8}-\d{6}$/, ""); } },
          ex.map((x, i) => h("option", { value: i }, `${x.share} / ${x.folder}`)))),
        h("label", {}, t("Name"), nameIn),
        (d.locations || []).length > 1 ? h("label", {}, t("Stored on"), h("select", { onchange: (e) => (f.location = e.target.value) },
          d.locations.map((l) => h("option", { value: l.mount }, l.label || l.mount)))) : null);
      const close = modal(t("Import a VM"), content, [[t("Cancel")], [t("Import"), async () => {
        const r = await act(() => API.post("/api/vms/import-vm", { share: ex[f.pick].share, folder: ex[f.pick].folder, name: f.name, location: f.location }));
        if (r?.job) { close(); followJob(r.job, "Importing", done); }
      }, "primary"]]);
    }

    // ---------- Protection: scheduled snapshots ----------
    const SCHED = [["off", "Off"], ["hourly", "Every hour"], ["6h", "Every 6 hours"], ["daily", "Every day"], ["weekly", "Every week"]];
    async function protectionView(p) {
      stop();
      const list = await API.get("/api/vms/protection");
      const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString() : "-");
      p.replaceChildren(
        h("p", { class: "muted", style: "font-size:13px" }, t("Scheduled snapshots of each VM's disks and UEFI settings, kept for as many as you choose. Going back to one (Virtual machines > Action > Snapshots) takes seconds. Snapshots live on the same volume - for a copy elsewhere, use Export or Backup.")),
        list.length ? h("div", { class: "vmm-table" }, h("table", { class: "fs-table" },
          h("tr", {}, ["Name", "Schedule", "Keep", "Snapshots", "Latest", ""].map((x) => h("th", {}, x ? t(x) : ""))),
          list.map((v) => {
            const f = { schedule: v.schedule, keep: v.keep };
            return h("tr", {},
              h("td", { translate: "no" }, h("b", {}, v.name)),
              h("td", {}, v.supported ? h("select", { onchange: (e) => (f.schedule = e.target.value) }, SCHED.map(([k, l]) => h("option", { value: k, selected: f.schedule === k }, t(l))))
                : h("span", { class: "muted", style: "font-size:12px" }, t("needs a Btrfs volume"))),
              h("td", {}, v.supported ? h("input", { type: "number", min: 1, max: 500, value: f.keep, style: "width:70px", oninput: (e) => (f.keep = +e.target.value) }) : "-"),
              h("td", {}, `${v.snapshots}`, v.scheduled ? h("span", { class: "muted" }, ` (${v.scheduled} ${t("scheduled")})`) : null),
              h("td", { class: "muted" }, when(v.last)),
              h("td", {}, v.supported ? h("button", { class: "btn", onclick: async () => { await act(() => API.put(`/api/vms/${enc(v.name)}/protection`, f), "Saved"); protectionView(p); } }, t("Save")) : null));
          }))) : h("p", { class: "muted" }, t("No virtual machines yet.")),
        h("p", { class: "muted", style: "font-size:12px" }, t("Only scheduled snapshots are removed when there are more than the number to keep - the ones you take yourself stay until you delete them.")));
    }

    // ---------- Log ----------
    async function logView(p) {
      stop();
      const log = await API.get("/api/vms/log");
      p.replaceChildren(log.length ? h("div", { class: "vmm-table", style: "max-height:70vh" }, h("table", { class: "fs-table" },
        h("tr", {}, ["Time", "Virtual machine", "Event", "By"].map((x) => h("th", {}, t(x)))),
        log.map((e) => h("tr", {}, h("td", { class: "muted", style: "white-space:nowrap" }, new Date(e.t * 1000).toLocaleString()),
          h("td", { translate: "no" }, e.vm === "-" ? h("span", { class: "muted" }, t("all")) : e.vm),
          h("td", {}, e.level === "error" ? h("span", { class: "err" }, e.event) : e.event),
          h("td", { class: "muted", translate: "no" }, e.user)))))
        : h("p", { class: "muted" }, t("Nothing yet: starting, stopping, snapshots, clones and exports are recorded here.")));
    }

    // ---------- Settings ----------
    async function settingsView(p) {
      stop();
      const s = await API.get("/api/vms/settings");
      const f = { on_shutdown: s.on_shutdown, timeout: s.timeout };
      const radio = (v, label, help) => h("div", {}, h("label", { class: "check" }, h("input", { type: "radio", name: "vmshut", checked: f.on_shutdown === v, onchange: () => (f.on_shutdown = v) }), h("b", {}, t(label))),
        h("div", { class: "muted", style: "font-size:12px;margin-left:26px" }, t(help)));
      p.replaceChildren(h("div", { class: "card", style: "max-width:720px;display:grid;gap:10px" },
        h("h3", { class: "pc-group", style: "margin:0" }, t("When the NAS shuts down or restarts")),
        radio("shutdown", "Shut the VMs down", "Each VM is asked to shut down like pressing its power button, and the NAS waits for it. Recommended."),
        radio("suspend", "Save their state", "Each VM's memory is written to the system drive and it continues exactly where it was after the restart. Needs free space on the system drive as large as the VMs' memory."),
        f.on_shutdown === "suspend" || s.system_free != null ? h("div", { class: "muted", style: "font-size:12px" }, `${t("Free on the system drive")}: ${s.system_free != null ? gb(s.system_free) : "?"}`) : null,
        h("label", {}, t("Wait at most (seconds) before forcing a VM off"), h("input", { type: "number", min: 30, max: 3600, value: f.timeout, style: "width:110px", oninput: (e) => (f.timeout = +e.target.value) })),
        h("p", { class: "muted", style: "font-size:12px" }, t("VMs set to \"Starts with the NAS\" (Edit > General) start again after a restart. A UPS gives VMs time to shut down cleanly during a power cut.")),
        h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/vms/settings", f), "Saved"); settingsView(p); } }, t("Save")))));
    }


    const show = sectioned({
      overview: { label: t("Overview"), render: overview },
      vms: { label: t("Virtual machines"), render: vmsView },
      storage: { label: t("Storage"), render: storageView },
      network: { label: t("Network"), render: networkView },
      images: { label: t("Images"), render: imagesView },
      protection: { label: t("Protection"), render: protectionView },
      log: { label: t("Log"), render: logView },
      settings: { label: t("Settings"), render: settingsView },
    }, body);
  },
});
