import os
"""VM definitions (libvirt XML) for Windows and Linux."""
import xml.etree.ElementTree as ET

from cynthology.vmm import VMSpec, render_xml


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
    from cynthology import vmm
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
    from cynthology import vmm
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
    from cynthology import vmm
    xml = "<domain>\n  <os firmware='efi'>\n    <type arch='x86_64' machine='q35'>hvm</type>\n    <nvram>/x</nvram>\n    <boot dev='hd'/>\n    <boot dev='cdrom'/>\n    <bootmenu enable='yes'/>\n  </os>\n</domain>"
    cd = vmm.set_boot_order(xml, "cdrom")
    assert cd.index("dev='cdrom'") < cd.index("dev='hd'") and cd.count("<boot dev=") == 2 and "<nvram>/x</nvram>" in cd
    assert vmm.set_boot_order(cd, "disk").index("dev='hd'") < vmm.set_boot_order(cd, "disk").index("dev='cdrom'")
    st = vmm.parse_domstats("Domain: 'x'\n  cpu.time=73699274000\n  balloon.current=4194304\n  balloon.rss=3145728\n")
    assert st["cpu_time"] == 73699274000 and st["mem_rss_kb"] == 3145728 and st["mem_unused_kb"] is None


def test_image_names():
    from cynthology import vmm
    assert vmm.IMAGE_RE.fullmatch("debian-13.2.0-amd64-netinst.iso") and vmm.IMAGE_RE.fullmatch("Win11_24H2 (x64).iso")
    for bad in ("../x.iso", "a/b.iso", ".hidden.iso", "x.exe", "x.iso\n"):
        assert not vmm.IMAGE_RE.fullmatch(bad)
