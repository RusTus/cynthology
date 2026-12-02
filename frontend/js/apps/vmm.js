// Virtual Machine Manager (backend: vmm.py - QEMU/KVM through libvirt, installed on request).
WM.register("vmm", {
  name: "Virtual Machine Manager", icon: "🖥", color: "#0ea5e9", w: 980, h: 660,
  open(body, win) {
    const pane = h("div", { class: "pane" });
    body.append(pane);
    let timer = null;
    win.cleanup.push(() => clearTimeout(timer));
    const GB = 1024 ** 3;
    const gb = (b) => `${(b / GB).toFixed(b < 10 * GB ? 1 : 0)} GB`;
    const STATE = { running: ["ok", "Running"], "shut off": ["", "Off"], paused: ["warn", "Paused"], "in shutdown": ["warn", "Shutting down"] };

    let lastD = { ports: [], nas_port: "" };
    // where a VM "on your network" sits: Automatic (follows the NAS's own port) or a port / bond / VLAN
    const portSelect = (value, onchange) => h("select", { onchange: (e) => onchange(e.target.value) },
      h("option", { value: "", selected: !value }, `${t("Automatic - the port the NAS uses")}${lastD.nas_port ? ` (${lastD.nas_port})` : ""}`),
      (lastD.ports || []).map((p) => h("option", { value: p, selected: value === p, translate: "no" }, p)));

    async function draw() {
      clearTimeout(timer);
      const d = await API.get("/api/vms");
      lastD = d;
      if (!d.installed) return drawInstall(d);
      const act_ = (vm, a, label) => h("button", { class: "btn" + (a === "stop" ? " danger" : ""), onclick: async () => {
        if (a === "stop" && !confirm(t("Force stop? This is like pulling the power plug - unsaved work in the VM is lost."))) return;
        await act(() => API.post(`/api/vms/${encodeURIComponent(vm.name)}/${a}`), label); setTimeout(draw, 1500);
      } }, t(label));
      const rows = d.vms.map((vm) => {
        const [cls, label] = STATE[vm.state] || ["", vm.state];
        return h("div", { class: "card", style: "display:flex;gap:14px;align-items:center;flex-wrap:wrap" },
          appTile("vmm", 40),
          h("div", { style: "flex:1;min-width:220px" },
            h("div", {}, h("b", { translate: "no" }, vm.name), " ", h("span", { class: "pill " + cls }, t(label))),
            vm.error ? h("div", { class: "err" }, vm.error) : h("div", { class: "muted", style: "font-size:12px" },
              `${vm.cpus} ${t("CPU")} · ${gb(vm.memory_mb * 1024 * 1024)} ${t("memory")} · ${(vm.disks || []).map((x) => gb(x.size)).join(" + ")} ${t("disk")} · `
              + `${vm.os === "windows" ? "Windows" : vm.os === "linux" ? "Linux" : t("Other")} · ${vm.network === "lan" ? t("on your network") + (vm.port_now ? ` (${vm.port_now})` : "") : vm.network === "nat" ? t("behind the NAS (NAT)") : t("no network")}`
              + (vm.ip && vm.ip.length ? ` · ${vm.ip.join(", ")}` : "") + (vm.autostart ? ` · ${t("starts with the NAS")}` : ""))),
          h("div", { class: "toolbar", style: "margin:0;flex-wrap:wrap" },
            vm.running ? h("button", { class: "btn primary", onclick: async () => {
              const r = await API.post(`/api/vms/${encodeURIComponent(vm.name)}/console`);
              window.open(r.url, `vm-${vm.name}`, "width=1100,height=760");
            } }, t("Console")) : act_(vm, "start", "Start"),
            vm.running ? act_(vm, "shutdown", "Shut down") : null,
            vm.running ? act_(vm, "reboot", "Restart") : null,
            vm.running ? act_(vm, "stop", "Force stop") : null,
            h("button", { class: "btn", onclick: () => editVM(vm) }, t("Edit")),
            vm.snapshots_supported ? h("button", { class: "btn", onclick: () => snapsVM(vm) }, t("Snapshots")) : null,
            vm.running ? null : h("button", { class: "btn danger", onclick: async () => {
              if (!confirm(`${t("Delete the VM")} ${vm.name}? ${t("Its disks and snapshots are deleted too. This cannot be undone.")}`)) return;
              await act(() => API.del(`/api/vms/${encodeURIComponent(vm.name)}`), "Deleted"); draw();
            } }, t("Delete"))));
      });
      pane.replaceChildren(h("h2", {}, "Virtual Machine Manager"),
        d.kvm ? null : h("div", { class: "note warn" }, t("This computer's processor doesn't offer hardware virtualization to Cynthology (switched off in the BIOS/UEFI, or the NAS itself runs in a VM without nested virtualization): VMs still run, but much slower.")),
        h("div", { class: "toolbar" },
          h("button", { class: "btn primary", onclick: () => createVM(d) }, t("Create a VM")),
          h("span", { class: "muted" }, `${t("Memory free")}: ${gb(d.memory_free)} / ${gb(d.memory_total)} · ${d.cpus} ${t("processor threads")}`)),
        d.vms.length ? h("div", { style: "display:grid;gap:10px" }, rows)
          : h("p", { class: "muted" }, t("No virtual machines yet. Create one from an installer image (.iso) in a shared folder, or import a disk image from another hypervisor (VMware, VirtualBox, Hyper-V, Proxmox).")));
      if (d.vms.some((v) => ["in shutdown", "running"].includes(v.state))) timer = setTimeout(draw, 8000);
    }

    function drawInstall(d) {
      pane.replaceChildren(h("h2", {}, "Virtual Machine Manager"),
        h("div", { class: "card", style: "max-width:640px" },
          h("p", {}, t("Run Windows, Linux and other operating systems in virtual machines on the NAS, with their disks on your storage pools, snapshots, and their screen in the browser.")),
          h("p", { class: "muted" }, t("Installing downloads QEMU/KVM, libvirt, UEFI firmware and the browser console (about 300 MB).")),
          d.kvm ? null : h("div", { class: "note warn" }, t("Hardware virtualization isn't available: VMs will run, but slowly.")),
          d.installing ? h("div", { class: "muted" }, "⏳ ", t("Installing… this takes a few minutes."))
            : h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/vms/install"), "Installing"); draw(); } }, t("Install Virtual Machine Manager"))));
      if (d.installing) timer = setTimeout(draw, 5000);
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

    function createVM(d) {
      const f = { name: "", os: "linux", cpus: 2, memory_mb: 2048, disk_gb: 32, uefi: true, network: "lan", iso: "", import_image: "",
                  location: d.locations[0]?.mount || "", autostart: false, start: true };
      const isoLabel = h("span", { class: "mono", translate: "no" }, t("none"));
      const imgLabel = h("span", { class: "mono", translate: "no" }, t("none"));
      const num = (k, min, max, step = 1) => h("input", { type: "number", min, max, step, value: f[k], oninput: (e) => (f[k] = +e.target.value) });
      const sel = (k, opts) => h("select", { onchange: (e) => (f[k] = e.target.value) }, opts.map(([v, l]) => h("option", { value: v, selected: f[k] === v }, t(l))));
      f.port = "";
      const portRow = h("label", {}, t("Network port"), portSelect("", (v) => (f.port = v)),
        h("div", { class: "muted", style: "font-size:12px" }, t("A port, bond or VLAN set up in Control Panel > Network. Automatic follows the NAS when its own port changes.")));
      const form = h("div", { class: "form" },
        h("label", {}, t("Name"), h("input", { maxlength: 40, placeholder: "ubuntu-server", oninput: (e) => (f.name = e.target.value.trim()) })),
        h("label", {}, t("Operating system"), h("select", { onchange: (e) => { f.os = e.target.value; if (f.os === "windows") { f.memory_mb = Math.max(f.memory_mb, 4096); f.disk_gb = Math.max(f.disk_gb, 64); } } },
          [["linux", "Linux"], ["windows", "Windows"], ["other", "Other"]].map(([v, l]) => h("option", { value: v }, l)))),
        h("div", { style: "display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px" },
          h("label", {}, t("Processors"), num("cpus", 1, d.cpus || 64)),
          h("label", {}, t("Memory (MB)"), num("memory_mb", 256, 1048576, 256)),
          h("label", {}, t("Disk (GB)"), num("disk_gb", 1, 65536))),
        h("label", {}, t("Volume"), sel("location", d.locations.map((l) => [l.mount, `${l.label || l.mount} (${l.mount})`]))),
        h("div", {}, h("button", { class: "btn", type: "button", onclick: async () => { const p = await pickFile(t("Installer image"), [".iso", ".img"]); if (p) { f.iso = p; isoLabel.textContent = "/" + p; } } }, t("Installer image (.iso)…")), " ", isoLabel),
        h("div", {}, h("button", { class: "btn", type: "button", onclick: async () => { const p = await pickFile(t("Disk image to import"), [".qcow2", ".vmdk", ".vdi", ".vhd", ".vhdx", ".img", ".raw"]); if (p) { f.import_image = p; imgLabel.textContent = "/" + p; } } }, t("Or import a disk image…")), " ", imgLabel),
        h("label", {}, t("Network"), h("select", { onchange: (e) => { f.network = e.target.value; portRow.classList.toggle("hidden", f.network !== "lan"); } },
          [["lan", "On your network (gets its own address from your router)"], ["nat", "Behind the NAS (NAT)"], ["none", "No network"]].map(([v, l]) => h("option", { value: v, selected: f.network === v }, t(l))))),
        portRow,
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.uefi, onchange: (e) => (f.uefi = e.target.checked) }), t("UEFI firmware (needed for Windows 11; turn off for old systems that only boot with BIOS)")),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.autostart, onchange: (e) => (f.autostart = e.target.checked) }), t("Start with the NAS")),
        h("p", { class: "muted", style: "font-size:12px" }, t("Windows: the VM gets a TPM 2.0 and devices its installer knows. Linux: fast virtio devices. A VM on your network can't talk to the NAS directly (use NAT for that) - everything else on your network can reach it.")));
      let busy = false;
      const close = modal(t("Create a VM"), form, [["Cancel", null], [t("Create"), async (e) => {
        if (busy) return;                                     // (one click is enough: creating takes a while)
        if (!f.name) return toast(t("Give the VM a name"));
        const btn = e.currentTarget, label = btn.textContent;
        busy = true; btn.disabled = true;
        btn.textContent = f.iso || f.import_image ? t("Creating - copying the image…") : t("Creating…");
        try { await act(() => API.post("/api/vms", f), "VM created"); close(); draw(); }
        catch { /* (shown) */ }
        finally { busy = false; btn.disabled = false; btn.textContent = label; }
      }, "primary"]]);
    }

    function editVM(vm) {
      const f = { cpus: vm.cpus, memory_mb: vm.memory_mb, autostart: vm.autostart, port: vm.port || "" };
      let iso = null;
      const isoLabel = h("span", { class: "mono", translate: "no" }, vm.iso_loaded ? (vm.iso ? "/" + vm.iso : t("an image")) : t("none"));
      const form = h("div", { class: "form" },
        vm.running ? h("div", { class: "note" }, t("Processors, memory and disk size can be changed while the VM is off.")) : null,
        h("div", { style: "display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px" },
          h("label", {}, t("Processors"), h("input", { type: "number", min: 1, max: 64, value: f.cpus, disabled: vm.running, oninput: (e) => (f.cpus = +e.target.value) })),
          h("label", {}, t("Memory (MB)"), h("input", { type: "number", min: 256, step: 256, value: f.memory_mb, disabled: vm.running, oninput: (e) => (f.memory_mb = +e.target.value) })),
          h("label", {}, t("Grow disk to (GB)"), h("input", { type: "number", min: 1, placeholder: gb(vm.disks?.[0]?.size || 0), disabled: vm.running, oninput: (e) => (f.grow_disk_gb = +e.target.value || undefined) }))),
        h("div", {}, t("Installer image"), ": ", isoLabel, " ",
          h("button", { class: "btn", type: "button", onclick: async () => { const p = await pickFile(t("Installer image"), [".iso", ".img"]); if (p) { iso = p; isoLabel.textContent = "/" + p; } } }, t("Change…")), " ",
          h("button", { class: "btn", type: "button", onclick: () => { iso = ""; isoLabel.textContent = t("none"); } }, t("Eject"))),
        vm.network === "lan" ? h("label", {}, t("Network port"), portSelect(f.port, (v) => (f.port = v)),
          h("div", { class: "muted", style: "font-size:12px" }, vm.running ? t("Takes effect when the VM is next started (Shut down, then Start - a restart from inside the VM isn't enough).")
            : t("A port, bond or VLAN set up in Control Panel > Network. Automatic follows the NAS when its own port changes."))) : null,
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: f.autostart, onchange: (e) => (f.autostart = e.target.checked) }), t("Start with the NAS")));
      const close = modal(`${t("Edit")} ${vm.name}`, form, [["Cancel", null], ["Save", async () => {
        const body = { autostart: f.autostart, ...(iso !== null ? { iso } : {}), ...(vm.network === "lan" && f.port !== (vm.port || "") ? { port: f.port } : {}),
          ...(vm.running ? {} : { cpus: f.cpus, memory_mb: f.memory_mb, ...(f.grow_disk_gb ? { grow_disk_gb: f.grow_disk_gb } : {}) }) };
        try { await act(() => API.put(`/api/vms/${encodeURIComponent(vm.name)}`, body), "Saved"); close(); draw(); } catch { /* (shown) */ }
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

    draw();
  },
});
