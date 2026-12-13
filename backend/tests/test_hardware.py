import subprocess
import datetime
import os

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cairnstone import hardware as hw  # noqa: E402


def test_hdidle_config():
    assert "START_HD_IDLE=false" in hw.render_hdidle(0, ["sdb"])
    conf = hw.render_hdidle(20, ["sdb", "sdc"])
    assert "START_HD_IDLE=true" in conf and '-i 0 -a sdb -i 1200 -a sdc -i 1200' in conf


def test_next_time_and_units():
    tz = datetime.timezone.utc
    entries = [{"action": "shutdown", "time": "23:30", "days": [0, 1, 2, 3, 4]},
               {"action": "startup", "time": "07:00", "days": [0, 1, 2, 3, 4]},
               {"action": "startup", "time": "09:00", "days": [5, 6], "enabled": False}]
    fri_night = datetime.datetime(2026, 11, 27, 23, 45, tzinfo=tz)      # a Friday, after the shutdown
    assert hw.next_time(entries, "startup", fri_night) == datetime.datetime(2026, 11, 30, 7, 0, tzinfo=tz)   # Monday
    assert hw.next_time(entries, "shutdown", fri_night) == datetime.datetime(2026, 11, 30, 23, 30, tzinfo=tz)
    units = hw.render_shutdown_units(entries)
    assert "OnCalendar=Mon,Tue,Wed,Thu,Fri *-*-* 23:30:00" in units["cyn-power-off.timer"]
    assert hw.render_shutdown_units([e for e in entries if e["action"] == "startup"]) == {}


def test_magic_packet():
    p = hw.magic_packet("00:11:22:33:44:55")
    assert len(p) == 102 and p[:6] == b"\xff" * 6 and p[6:12] == bytes.fromhex("001122334455")
    with pytest.raises(HTTPException):
        hw.magic_packet("nope")


def test_graphics_and_nvidia_offer():
    from cairnstone import hardware as hw
    g = hw.graphics()
    assert {x["vendor"] for x in g} == {"intel", "nvidia"}
    st = hw.nvidia_state()
    assert st["cards"] == ["GeForce RTX 3060"] and st["driver"] is False
    assert "nvidia-ctk runtime configure --runtime=docker" in hw.NVIDIA_SCRIPT and "signed-by=" in hw.nvidia_script("debian")
    assert st["plan"] == "nvidia-open"


def test_nvidia_driver_for_each_card():
    from cairnstone import hardware as hw
    rtx2060, rtx3060, rtx4080, rtx5080, gtx1080 = 0x1F08, 0x2504, 0x2704, 0x2C02, 0x1B80
    for cards in ([rtx2060], [rtx3060], [rtx5080], [rtx2060, rtx5080], [rtx4080]):
        assert hw.driver_plan(cards) == "nvidia-open"                   # (one driver: swap cards freely)
    assert hw.driver_plan([gtx1080]) == "debian"
    open_s, deb_s = hw.nvidia_script("nvidia-open"), hw.nvidia_script("debian")
    assert "repos/debian13/x86_64/cuda-keyring" in open_s and "install -y -q nvidia-open" in open_s
    assert "nvidia-open nvidia-smi" not in open_s       # (NVIDIA's nvidia-driver-cuda brings nvidia-smi and conflicts with Debian's)
    assert "Pin: version 620.*" in open_s and "nvidia-driver firmware-misc-nonfree" not in open_s
    assert "nvidia-driver firmware-misc-nonfree" in deb_s and "cuda-keyring" not in deb_s
    assert "nvidia.github.io" not in open_s and "nvidia.github.io" in deb_s   # (the CUDA repository carries the toolkit)
    for sc in (open_s, deb_s):
        assert sc.startswith("set -e") and sc.rstrip().endswith("Restart the NAS to start using the NVIDIA driver.'")
        assert "nvidia-container-toolkit" in sc and "blacklist nouveau" in sc and "update-initramfs -u" in sc
    r = subprocess.run(["bash", "-n", "-c", open_s], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_memtest_entry():
    from cairnstone import hardware as hw
    cfg = """menuentry 'Debian GNU/Linux' --class debian {
}
menuentry 'Memory test (memtest86+x64.efi)' --class memtest $menuentry_id_option 'memtest86+-efi' {
}
menuentry 'Memory test (memtest86+ia32.efi)' {
}
menuentry 'Memory test (memtest86+x64.bin)' {
}
"""
    assert hw.memtest_entry(cfg, efi=True) == "Memory test (memtest86+x64.efi)"
    assert hw.memtest_entry(cfg, efi=False) == "Memory test (memtest86+x64.bin)"
    assert hw.memtest_entry("menuentry 'Debian' {\n}\n", efi=True) is None


def test_memory_compression_toggle(tmp_path, monkeypatch):
    from cairnstone import hardware
    conf = tmp_path / "zram-generator.conf"
    monkeypatch.setattr(hardware, "ZRAM_CONF", str(conf))
    assert not hardware.zram_state()["on"]
    hardware.set_zram(hardware.Zram(on=True), None)
    assert hardware.zram_state()["on"] and "zstd" in conf.read_text()
    hardware.set_zram(hardware.Zram(on=False), None)
    assert not conf.exists()
    conf.write_text("[zram0]\nzram-size = ram\n")            # (set up by hand: left alone)
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        hardware.set_zram(hardware.Zram(on=True), None)
    assert conf.read_text() == "[zram0]\nzram-size = ram\n"


def test_install_checks_the_internet_names_first():
    from cairnstone import hardware as hw

    def resolve(host, port):
        if host == "deb.debian.org":
            raise OSError("Temporary failure in name resolution")
        return [("ok",)]
    assert hw.unreachable(hw.NVIDIA_HOSTS, resolve) == ["deb.debian.org"]
    assert hw.unreachable(hw.NVIDIA_HOSTS, lambda h, p: [("ok",)]) == []


def test_nvidia_card_memory_and_load():
    from cairnstone import hardware
    c = hardware.parse_smi("NVIDIA GeForce RTX 3060, 12288, 5321, 37, 54, [N/A], 580.95.05, 00000000:01:00.0\n")
    assert c == [{"name": "NVIDIA GeForce RTX 3060", "mem_total": 12288.0, "mem_used": 5321.0, "busy": 37.0, "temp": 54.0,
                  "watts": None, "driver": "580.95.05", "slot": "0000:01:00.0"}]
    assert hardware.parse_smi("") == []


def test_system_details_parsing():
    from cairnstone import hardware
    slots = hardware.memory_slots(hardware.DEV_DMI17)
    assert [s["slot"] for s in slots] == ["DIMM_A1", "DIMM_A2", "DIMM_B1", "DIMM_B2"]
    assert slots[0] == {"slot": "DIMM_A1", "size": "16 GB", "type": "DDR4", "form": "DIMM", "speed": "2133 MT/s",
                        "rated": "3200 MT/s", "maker": "Corsair", "part": "CMK32GX4M2E3200C16"}
    assert slots[1]["size"] == "" and slots[1]["maker"] == ""
    assert all("Serial Number" not in r for r in hardware.parse_dmi(hardware.DEV_DMI17))     # (serials never shown)
    cpu = hardware.parse_lscpu({"lscpu": [
        {"field": "Model name:", "data": "Intel(R) Core(TM) i5-11400", "children": [
            {"field": "Thread(s) per core:", "data": "2"}, {"field": "Core(s) per socket:", "data": "6"},
            {"field": "Socket(s):", "data": "1"}, {"field": "CPU max MHz:", "data": "4400.0000"}]},
        {"field": "Virtualization:", "data": "VT-x"},
        {"field": "Caches (sum of all):", "data": None, "children": [{"field": "L3:", "data": "12 MiB (1 instance)"}]},
        {"field": "L2 cache:", "data": "3 MiB (6 instances)"}]})
    assert cpu["cores"] == 6 and cpu["threads"] == 12 and cpu["max_mhz"] == 4400 and cpu["virtualization"] == "VT-x"
    assert cpu["caches"] == {"L2": "3 MiB", "L3": "12 MiB"}


def test_fan_inputs_include_fans_without_control(tmp_path, monkeypatch):
    from cairnstone import fans
    a = tmp_path / "hwmon0"; a.mkdir()
    (a / "name").write_text("nct6683\n")                 # read-only chip: speeds, no pwm
    (a / "fan1_input").write_text("812\n"); (a / "fan2_input").write_text("0\n"); (a / "fan2_label").write_text("CHA_FAN1\n")
    (a / "fan10_input").write_text("640\n")
    monkeypatch.setattr(fans, "HWMON", str(tmp_path))
    got = fans.fan_inputs()
    assert [f["id"] for f in got] == ["nct6683/fan1", "nct6683/fan2", "nct6683/fan10"]
    assert got[1]["label"] == "CHA_FAN1" and fans.rpm(got[0]["path"]) == 812
    assert fans.headers() == []                          # (nothing to control)


def test_memory_by_app_groups_vms_apps_services():
    from cairnstone.memuse import classify, group
    cid = "a" * 64
    assert classify(f"/system.slice/docker-{cid}.scope", ["node"]) == ("app", cid)
    assert classify("/machine.slice/machine-qemu\\x2d3\\x2dwin11.scope/libvirt/emulator",
                    ["/usr/bin/qemu-system-x86_64", "-name", "guest=win11,debug-threads=on"]) == ("vm", "win11")
    assert classify("/machine.slice/machine-qemu\\x2d3\\x2dhome\\x2dassistant.scope/libvirt/vcpu0", []) == ("vm", "home-assistant")
    assert classify("/system.slice/smbd.service", ["smbd"]) == ("service", "File sharing (SMB)")
    assert classify("/system.slice/system-getty.slice/getty@tty1.service", []) == ("service", "getty")
    assert classify("/user.slice/user-1000.slice/session-3.scope", ["bash"]) == ("users", "Signed-in users")
    assert classify("", []) == ("system", "System")
    g = group([(f"/system.slice/docker-{cid}.scope", [], 100), (f"/system.slice/docker-{cid}.scope", [], 50),
               ("/system.slice/smbd.service", [], 10), ("/system.slice/nmbd.service", [], 5)], {cid: "immich"})
    assert g == {("app", "immich"): 150, ("service", "File sharing (SMB)"): 15}
    g = group([("/system.slice/cyn-pkg-jellyfin.service", [], 7), ("/system.slice/cairnstone-ui.service", [], 3),
               ("/system.slice/cyn-pkg-plexmediaserver.service", [], 1)], {}, {"jellyfin": "Jellyfin"})
    assert g == {("service", "Jellyfin"): 7, ("service", "Cairnstone"): 3, ("service", "Plexmediaserver"): 1}
