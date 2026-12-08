import os
"""VM definitions (libvirt XML) for Windows and Linux."""
import xml.etree.ElementTree as ET

from cairnstone.vmm import VMSpec, render_xml


def test_linux_vm_on_the_lan():
    x = ET.fromstring(render_xml(VMSpec(name="web", os="linux", cpus=2, memory_mb=2048), "/volume1/@vms/web", ["disk0.qcow2"], nic="enp3s0"))
    assert x.get("type") == "kvm" and x.find("os").get("firmware") == "efi"
    assert x.find("devices/disk[@device='disk']/target").get("bus") == "virtio"
    iface = x.find("devices/interface")
    assert iface.get("type") == "direct" and iface.find("source").get("dev") == "enp3s0"
    assert x.find("devices/graphics/listen").get("type") == "socket"         # (VNC only through a private socket)
    assert "port" not in x.find("devices/graphics").attrib
    assert x.find("devices/video/model").get("type") == "vga"                 # (firmware screens visible)
    assert x.find("devices/tpm") is None


def test_windows_vm():
    x = ET.fromstring(render_xml(VMSpec(name="win", os="windows", network="nat"), "/v/@vms/win", ["disk0.qcow2"], "/v/iso/w.iso", tpm=True))
    assert x.find("devices/disk[@device='disk']/target").get("bus") == "sata"
    assert x.find("devices/interface/model").get("type") == "e1000e"
    assert x.find("devices/interface/source").get("network") == "default"
    assert x.find("devices/tpm/backend").get("version") == "2.0" and x.find("clock").get("offset") == "localtime"
    assert x.find("devices/disk[@device='cdrom']/source").get("file") == "/v/iso/w.iso"


def test_names_are_escaped_and_no_kvm_falls_back():
    x = render_xml(VMSpec(name="a", iso="x<y"), "/v/@vms/a", ["disk0.qcow2"], kvm_ok=False)
    assert "x&lt;y" in x and ET.fromstring(x).get("type") == "qemu" and "host-passthrough" not in x


def test_snapshot_names_never_collide(tmp_path, monkeypatch):
    from cairnstone import vmm
    folder = tmp_path / "vm"
    (folder / ".snapshots").mkdir(parents=True)
    monkeypatch.setattr(vmm, "folder_of", lambda n: str(folder))
    monkeypatch.setattr(vmm, "_btrfs", lambda p: True)
    monkeypatch.setattr(vmm, "_state", lambda n: "shut off")
    made = []
    monkeypatch.setattr(vmm, "run", lambda cmd, **k: (made.append(cmd[-1]), os.mkdir(cmd[-1])))
    monkeypatch.setattr(vmm.time, "strftime", lambda f, *a: "20260101-120000")
    a = vmm.take_snapshot("vm", vmm.SnapNote())["id"]
    b = vmm.take_snapshot("vm", vmm.SnapNote())["id"]
    assert a == "20260101-120000" and b == "20260101-120000-2" and vmm.SNAP_RE.fullmatch(b)


def test_quotes_in_attributes_are_escaped():
    x = render_xml(VMSpec(name="a"), "/v/@vms/a", ["disk0.qcow2"], iso_path="/v/@vms/a/x' bad='y.iso")
    assert ET.fromstring(x).find("devices/disk[@device='cdrom']/source").get("file") == "/v/@vms/a/x' bad='y.iso"


def test_vm_follows_network_port():
    from cairnstone import vmm
    xml = """<domain type='kvm'>
  <name>Sentora-Fagin</name>
  <metadata><cyn:vm xmlns:cyn="https://cynthology/vm"><cyn:os>linux</cyn:os><cyn:network>lan</cyn:network><cyn:port></cyn:port></cyn:vm></metadata>
  <devices>
    <interface type='direct'>
      <mac address='52:54:00:aa:bb:cc'/>
      <source dev='enp5s0f0' mode='bridge'/>
      <model type='virtio'/>
    </interface>
    <interface type='network'><source network='default'/></interface>
  </devices>
</domain>"""
    new = vmm.retarget(xml, "enp3s0")
    assert "<source dev='enp3s0' mode='bridge'/>" in new and "<source network='default'/>" in new
    assert new.replace("enp3s0", "enp5s0f0") == xml                       # (nothing else in the definition changes)
    assert vmm.retarget(xml, "") == xml
    vlan = vmm.retarget(xml.replace("<cyn:port></cyn:port>", "<cyn:port>enp3s0.20</cyn:port>"), "enp3s0.20")
    assert "dev='enp3s0.20'" in vlan
    assert vmm._wanted_port(xml.replace("<cyn:port></cyn:port>", "<cyn:port>bond0</cyn:port>")) == "bond0"


def test_boot_order_and_domstats():
    from cairnstone import vmm
    xml = "<domain>\n  <os firmware='efi'>\n    <type arch='x86_64' machine='q35'>hvm</type>\n    <nvram>/x</nvram>\n    <boot dev='hd'/>\n    <boot dev='cdrom'/>\n    <bootmenu enable='yes'/>\n  </os>\n</domain>"
    cd = vmm.set_boot_order(xml, "cdrom")
    assert cd.index("dev='cdrom'") < cd.index("dev='hd'") and cd.count("<boot dev=") == 2 and "<nvram>/x</nvram>" in cd
    assert vmm.set_boot_order(cd, "disk").index("dev='hd'") < vmm.set_boot_order(cd, "disk").index("dev='cdrom'")
    st = vmm.parse_domstats("Domain: 'x'\n  cpu.time=73699274000\n  balloon.current=4194304\n  balloon.rss=3145728\n")
    assert st["cpu_time"] == 73699274000 and st["mem_rss_kb"] == 3145728 and st["mem_unused_kb"] is None


def test_image_names():
    from cairnstone import vmm
    assert vmm.IMAGE_RE.fullmatch("debian-13.2.0-amd64-netinst.iso") and vmm.IMAGE_RE.fullmatch("Win11_24H2 (x64).iso")
    for bad in ("../x.iso", "a/b.iso", ".hidden.iso", "x.exe", "x.iso\n"):
        assert not vmm.IMAGE_RE.fullmatch(bad)


def test_clone_xml():
    from cairnstone.vmm import clone_xml
    xml = """<domain type='kvm'>
  <name>web</name>
  <uuid>1b4e28ba-2fa1-11d2-883f-0016d3cca427</uuid>
  <os firmware='efi'><loader/><nvram>/vol1/@vms/web/nvram.fd</nvram></os>
  <devices>
    <disk type='file' device='disk'><source file='/vol1/@vms/web/disk0.qcow2'/></disk>
    <disk type='file' device='disk'><source file='/vol1/@vms/webserver/disk0.qcow2'/></disk>
    <interface type='direct'><mac address='52:54:00:12:34:56'/><source dev='enp3s0' mode='bridge'/></interface>
  </devices>
</domain>"""
    out = clone_xml(xml, "/vol1/@vms/web", "/vol2/@vms/web-copy", "web-copy")
    assert "<name>web-copy</name>" in out and "<uuid>" not in out and "mac address" not in out
    assert "/vol2/@vms/web-copy/disk0.qcow2" in out and "/vol2/@vms/web-copy/nvram.fd" in out
    assert "/vol1/@vms/webserver/disk0.qcow2" in out          # (another VM's path that merely starts alike stays)
    assert "<source dev='enp3s0' mode='bridge'/>" in out
    # exports carry a placeholder instead of the folder
    assert "/vol1/@vms/new/disk0.qcow2" in clone_xml(xml.replace("/vol1/@vms/web/", "@VMDIR@/"), "@VMDIR@", "/vol1/@vms/new", "new")


def test_protection_schedule_and_prune():
    from cairnstone.vmm import plan_due, to_prune
    now = 1_000_000
    assert plan_due("hourly", None, now)
    assert not plan_due("off", None, now)
    assert plan_due("hourly", now - 3600 + 200, now)          # (timer a little early: still due)
    assert not plan_due("daily", now - 3600 * 20, now)
    assert plan_due("weekly", now - 7 * 86400, now)
    snaps = [{"id": f"s{i}", "time": i, "note": "scheduled"} for i in range(5)] + [{"id": "manual", "time": 0, "note": ""}]
    assert to_prune(snaps, 3) == ["s1", "s0"]
    assert to_prune(snaps, 10) == []


def test_guests_conf():
    from cairnstone.vmm import guests_conf
    t = guests_conf("shutdown", 300)
    assert "ON_BOOT=ignore\n" in t and "ON_SHUTDOWN=shutdown\n" in t and "SHUTDOWN_TIMEOUT=300\n" in t and "PARALLEL_SHUTDOWN=4" in t
    assert "PARALLEL_SHUTDOWN" not in guests_conf("suspend", 120)


def test_vm_log_and_settings(tmp_path, monkeypatch):
    from cairnstone import vmm
    monkeypatch.setattr(vmm, "LOG_FILE", str(tmp_path / "log.json"))
    monkeypatch.setattr(vmm, "GUESTS_CONF", str(tmp_path / "guests"))
    for i in range(vmm.LOG_MAX + 5):
        vmm.vm_log("web", f"e{i}", {"user": "admin"})
    log = vmm.get_log(None)
    assert len(log) == vmm.LOG_MAX and log[0]["event"] == f"e{vmm.LOG_MAX + 4}" and log[0]["user"] == "admin"
    assert vmm.get_guest_settings() == {"on_shutdown": "shutdown", "timeout": 300, "managed": False}
    vmm.settings_put(vmm.GuestSettings(on_shutdown="suspend", timeout=120), {"user": "admin"})
    assert vmm.get_guest_settings() == {"on_shutdown": "suspend", "timeout": 120, "managed": True}
