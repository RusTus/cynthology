"""Checking VMware backups (VMware Backup > Overview > Check backups).

- Integrity: every piece the backups use is read again and its SHA-256 compared with its name - a damaged disk or
  a changed file in the shared folder is found before a restore needs it. Reports which VMs' versions are affected.
- Boot test: the newest backup of a VM is started with Instant Recovery (network disconnected), and it counts as good
  when VMware Tools in the guest report back (or, without VMware Tools, when the VM keeps running for the wait time);
  a screenshot of its console is kept as proof. Then the test VM is removed again.
Results in status.json ("verify", "boottests"); screenshots in the state folder.
"""
import hashlib
import json
import os
import re
import sys
import time

from .util import STATE_DIR

DIR = os.path.join(STATE_DIR, "vmware")
SHOTS = os.path.join(DIR, "boottest")
LOG = os.path.join(DIR, "verify.log")


def check_pieces(repo, log=print, progress=lambda done, total: None) -> dict:
    """-> {"pieces", "bad": [names], "missing": [names], "affected": [{"vm", "version"}], "bytes"}."""
    from . import safepath
    used: dict[str, list[tuple[str, str]]] = {}
    for uuid, vers in repo.backups().items():
        for ver, m in vers:
            for f in m.get("files", []):
                for h in f.get("chunks", []):
                    if not h.startswith("0:"):
                        used.setdefault(h, []).append((m.get("vm", uuid), ver))
    bad, missing, total = [], [], 0
    for i, h in enumerate(sorted(used)):
        if not re.fullmatch(r"[0-9a-f]{64}", h):
            bad.append(h)
            continue
        if repo.crypto:                                  # (encrypted: decrypting checks it)
            from .vmware import VMError
            try:
                total += len(repo.get(h))
            except VMError:
                bad.append(h)
            except Exception:  # noqa: BLE001 - (gone, or a link: missing either way)
                missing.append(h)
            if i % 200 == 0:
                progress(i, len(used))
            continue
        path = os.path.join(repo.root, repo.base, "chunks", h[:2], h)
        try:
            fd = safepath.open_file(repo.root, path, os.O_RDONLY | os.O_NONBLOCK)
        except Exception:  # noqa: BLE001 - (gone, or a link: missing either way)
            missing.append(h)
            continue
        try:
            sha = hashlib.sha256()
            n = 0
            while True:
                b = os.read(fd, 1 << 20)
                if not b:
                    break
                sha.update(b)
                n += len(b)
                if n > (4 << 20):
                    break
            total += n
            if sha.hexdigest() != h:
                bad.append(h)
        finally:
            os.close(fd)
        if i % 200 == 0:
            progress(i, len(used))
    affected = sorted({x for h in bad + missing for x in used.get(h, [])})
    for vm, ver in affected:
        log(f"damaged: {vm} {ver}")
    return {"pieces": len(used), "bad": bad[:50], "missing": missing[:50], "bad_count": len(bad), "missing_count": len(missing),
            "affected": [{"vm": vm, "version": ver} for vm, ver in affected], "bytes": total}


def boot_test(vs, repo, uuid: str, version: str, host: str, vm_name: str, wait: int = 600, log=print, settle: int = 150) -> dict:
    """Start the version with Instant Recovery, wait for the guest, keep a screenshot, remove it again."""
    from . import instant
    name = f"{vm_name}-boottest"[:80]
    s = instant.new_session({"uuid": uuid, "version": version, "vm": vm_name, "name": name, "host": host, "boottest": True})
    res = {"vm": vm_name, "version": version, "started": int(time.time()), "ok": False, "detail": "", "shot": ""}
    try:
        st = instant.start({"id": s["id"], "uuid": uuid, "version": version, "name": name, "host": host, "network": False, "power_on": True},
                           vs=vs, repo=repo, log=log)
        if st.get("state") != "running":
            res["detail"] = st.get("error") or "it didn't start"
            return res
        vm_id = st["vm_id"]
        log(f"{name} is running - waiting up to {wait // 60} minutes for the guest to start (VMware Tools answering)")
        deadline = time.time() + wait
        try:
            instant._update(s["id"], test_until=int(deadline))
        except Exception:  # noqa: BLE001 - (only shown on the Instant recovery card)
            pass
        tools = None
        while time.time() < deadline:
            d = vs._props(vs._vm(vm_id), ["guest.toolsRunningStatus", "guestHeartbeatStatus", "runtime.powerState"])
            if d.get("runtime.powerState") != "poweredOn":
                res["detail"] = "the VM switched itself off"
                break
            tools = d.get("guest.toolsRunningStatus")
            if tools == "guestToolsRunning" and d.get("guestHeartbeatStatus") in ("green", "yellow"):
                res["ok"] = True
                res["detail"] = "the guest started and VMware Tools answered"
                # (VMware Tools start early - give the rest of the boot time to finish, so the screenshot shows the end of it;
                #  without a network, many Linux guests wait up to 2 minutes for one)
                time.sleep(max(0, min(settle, deadline - time.time())))
                break
            time.sleep(10)
        else:
            if tools != "guestToolsRunning":
                res["ok"] = True
                res["detail"] = f"still running after {wait // 60} minutes (no VMware Tools in it to answer)"
            else:
                res["detail"] = "VMware Tools didn't report the guest as healthy in time"
        try:
            res["shot"] = _screenshot(vs, vm_id, s["id"])
        except Exception as e:  # noqa: BLE001 - (a missing screenshot doesn't fail the test)
            log(f"{name}: no screenshot ({e})")
        return res
    except Exception as e:  # noqa: BLE001
        res["detail"] = _why(e)
        return res
    finally:
        try:
            instant.stop(s["id"], vs=vs, repo=repo, log=log)
        except Exception as e:  # noqa: BLE001
            log(f"{name}: removing the test VM: {e}")
        res["finished"] = int(time.time())
        log(f"boot test {vm_name} {version}: {'ok' if res['ok'] else 'FAILED'} - {res['detail']}")


def _why(e) -> str:
    """A readable reason (vSphere faults print as a whole object dump)."""
    msg = getattr(e, "detail", None) or getattr(e, "msg", None)
    if msg:
        return str(msg)
    if hasattr(e, "faultMessage") or type(e).__module__.startswith("pyVmomi"):
        name = getattr(e, "name", "") or ""
        return f"vSphere: {type(e).__name__.split('.')[-1]}{' (' + str(name) + ')' if name else ''}"
    return str(e)


def _screenshot(vs, vm_id: str, sid: str) -> str:
    """The console as a PNG (vSphere writes it to the VM's datastore folder; it's fetched from there)."""
    path = vs._wait(vs._vm(vm_id).CreateScreenshot_Task(), "screenshot")
    _, dcp = vs.vm_datacenter(vm_id)
    os.makedirs(SHOTS, mode=0o700, exist_ok=True)
    out = os.path.join(SHOTS, f"{sid}.png")
    buf = bytearray()
    vs.download(path, dcp, buf.extend)
    if not buf.startswith(b"\x89PNG") or len(buf) > 20 << 20:
        raise RuntimeError("not a PNG")
    with open(out, "wb") as f:
        f.write(buf)
    return os.path.basename(out)


def run_checks(what: str = "pieces", job_id: str | None = None, vs=None, repo=None, log=None) -> dict:
    """what: "pieces" (integrity) or "boot" (boot test of each VM's newest backup in the job, or of every job)."""
    from . import vmware
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    with open(LOG, "a") as lf:
        def say(msg):
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", file=lf, flush=True)
            if log:
                log(msg)
        own_repo, own_vs = repo is None, vs is None
        try:
            repo = repo or vmware.open_repo()
            if what == "pieces":
                vmware._write_status(verify={"state": "running", "started": int(time.time())})
                r = check_pieces(repo, say, lambda d, t: vmware._write_status(verify={"state": "running", "done": d, "total": t,
                                                                                       "started": int(time.time())}))
                state = "ok" if not (r["bad_count"] or r["missing_count"]) else "damaged"
                say(f"integrity: {r['pieces']} piece(s) checked - {state}")
                return vmware._write_status(verify={**r, "state": state, "finished": int(time.time())})
            c = vmware.config()
            vs = vs or vmware.connect(c)
            hosts = [h for h in vs.hosts() if h.get("state") == "connected"]
            host = next((h for h in hosts if h["id"] == c.get("boot_host")), None)
            if host is None and c.get("boot_host"):
                raise RuntimeError("the host chosen for boot tests isn't connected (or is gone) - choose another under Checks > Boot test")
            host = host or (hosts[0] if hosts else None)
            if host is None:
                raise RuntimeError("no connected host to start the test VMs on")
            wanted = {v for j in c["jobs"] if job_id in (None, j["id"]) for v in j["vms"]}
            results = []
            todo = [(uuid, vers[-1]) for uuid, vers in repo.backups().items() if vers[-1][1].get("id") in wanted]
            for uuid, (ver, m) in todo:
                say(f"boot test: {m['vm']} ({ver}) on host {host['name']} - starting it from the NAS, network disconnected")
                vmware._write_status(boottests={"state": "running", "results": results, "current": m["vm"], "host": host["name"],
                                                "total": len(todo), "started": int(time.time())})
                results.append(boot_test(vs, repo, uuid, ver, host["id"], m["vm"], log=say))
            state = "ok" if all(r["ok"] for r in results) else "failed"
            st = vmware._write_status(boottests={"state": state, "results": results, "host": host["name"], "finished": int(time.time())})
            if state == "failed":
                from .notify import notify
                notify("warning", "VMware backup boot test failed",
                       "; ".join(f"{r['vm']}: {r['detail']}" for r in results if not r["ok"])[:500], event="backup")
            return st
        except Exception as e:  # noqa: BLE001
            msg = str(getattr(e, "detail", None) or e)
            say(f"failed: {msg}")
            key = "verify" if what == "pieces" else "boottests"
            return vmware._write_status(**{key: {"state": "failed", "error": msg[:500], "finished": int(time.time())}})
        finally:
            if own_repo and repo is not None:
                repo.close()
            if own_vs and vs is not None:
                vs.close()


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "pieces"
    st = run_checks(what, sys.argv[2] if len(sys.argv) > 2 else None)
    if what == "pieces" and (st.get("verify") or {}).get("state") == "damaged":
        from .notify import notify
        v = st["verify"]
        notify("warning", "VMware backups: damaged pieces found",
               f"{v['bad_count']} damaged, {v['missing_count']} missing; affected: "
               + ", ".join(f"{a['vm']} {a['version']}" for a in v["affected"][:10]), event="backup")
    print(json.dumps({k: v for k, v in st.items() if k in ("verify", "boottests")})[:2000])
