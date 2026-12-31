"""Cairnstone management API + static web desktop.

Run (dev, no root, mocked disks):  CYN_DEV=1 uvicorn cairnstone.main:app --reload --port 5000
Login in dev mode: admin / admin
"""
import os
import time

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import memuse, capture, livetv, archive, fileops, logfwd, wall, diskerrors, protection, energy, fans, webpush, buddy, space, forecast, shield, settingshistory, indexing, vpnclient, clonezilla, assistant, assistmodels, assistvoice, office, remote, sharecrypt, dav, photos, migrate, account, advisor, antivirus, vmm, pcbackup, downloads, surveillance, search, cloudsync, digest, ncsync, versions, passkeys, portal, privileges, snmp, apps, hardware, preview, auth, configbackup, vault, fileservices, metrics, notify, sharelinks, ddns, directory, logcenter, tasks, vpn, firewall, san, webstation, backup, containers, files, health, network, repl, services, settings, setup, shares, snapshots, spk, storage, sysinfo, tls, twofa, ups, update, usb, users
from . import gitserver, m365, pbs, vmware, mailserver, photofun, myhw, tcrypt, frames, firstacct, agentos  # noqa: E402
from .util import DEV

app = FastAPI(title="Cairnstone NAS", version="0.1.0", docs_url="/api/docs" if DEV else None)
for r in (memuse.router, capture.router, livetv.router, archive.router, archive.crouter, fileops.router, logfwd.router, wall.router, diskerrors.router, protection.router, energy.router, fans.router, webpush.router, buddy.router, space.router, office.router, remote.router, sharecrypt.router, dav.router, photos.router, migrate.router, auth.router, account.router, antivirus.router, vmm.router, vmm.public, pcbackup.router, pcbackup.public, downloads.router, surveillance.router, search.router, cloudsync.router, digest.router, versions.router, ncsync.router, ncsync.api, passkeys.router, passkeys.public, portal.router, portal.go, settingshistory.router, shield.router, forecast.router, indexing.router, vpnclient.router, clonezilla.router, assistant.router, assistmodels.router, assistvoice.router, privileges.router, snmp.router, sysinfo.router, storage.router, shares.router, users.router, services.router, apps.router, spk.router,
          tls.router, setup.router, files.router, snapshots.router, health.router, backup.router, ups.router, twofa.router, repl.router, containers.router, usb.router, network.router, update.router, webstation.router, san.router, firewall.router, ddns.router, tasks.router, directory.router, vpn.router, logcenter.router, fileservices.router, notify.router, metrics.router, sharelinks.router, sharelinks.public, configbackup.router, vault.router, advisor.router, hardware.router, preview.router, gitserver.router, m365.router, vmware.router, pbs.router, mailserver.router, photofun.router, myhw.router, tcrypt.router, frames.router, firstacct.router, agentos.router):
    app.include_router(r)


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",                       # no clickjacking of the admin UI
    "Referrer-Policy": "same-origin",
    # scripts only from the NAS's own files: no inline script, no javascript: links - so text that slipped into a
    # page (a file name, a package's description...) can never run
    "Content-Security-Policy": "script-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'",
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=()",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        if k not in resp.headers:                  # (file downloads set their own, stricter CSP)
            resp.headers[k] = v
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    else:
        # the interface's own files: always asked again (a quick "not modified" when unchanged) - otherwise a
        # browser can keep running the old Control Panel after an update
        resp.headers.setdefault("Cache-Control", "no-cache")
    hsts = portal.hsts_header(request)          # (Control Panel > Login Portal)
    if hsts:
        resp.headers["Strict-Transport-Security"] = hsts
    return resp


@app.middleware("http")
async def settings_history(request: Request, call_next):
    """Control Panel > Settings History: note what each changing request did to the settings."""
    if not settingshistory.wanted(request.method, request.url.path):
        return await call_next(request)
    from starlette.concurrency import run_in_threadpool
    rid = id(request)
    answered = False
    try:
        await run_in_threadpool(settingshistory.before_request, rid)
        resp = await call_next(request)
        await run_in_threadpool(settingshistory.after_request, request, resp.status_code, rid)
        answered = True
        return resp
    finally:
        if not answered:
            settingshistory.done(rid)


@app.middleware("http")
async def https_redirect(request: Request, call_next):
    """With 'redirect HTTP to HTTPS' on, plain-HTTP requests are sent to the HTTPS port."""
    # (/api/pcbackup/agent/: the PCs' setup scripts download restic over plain HTTP on your network - they don't
    # trust the NAS's own certificate yet - and check its SHA-256)
    # (/api/office/internal/: the Office editor container fetches and saves files over the Docker network - token,
    # JWT and source address checked in office.py)
    if request.url.scheme == "http" and not (request.method == "GET" and request.url.path in pcbackup.AGENT_PATHS) \
            and not request.url.path.startswith("/api/office/internal/"):
        s = settings.get_all()
        if s["https_redirect"] and os.path.exists(tls.CERT):
            host = request.url.hostname or "localhost"
            if ":" in host:  # IPv6 literal
                host = f"[{host}]"
            url = f"https://{host}:{s['https_port']}{request.url.path}"
            if request.url.query:
                url += "?" + request.url.query
            return RedirectResponse(url, status_code=307 if request.method != "GET" else 302)
    return await call_next(request)


@app.on_event("startup")
def settings_history_start():
    settingshistory.before_request()     # changes made while the web interface was down: recorded as "system"


@app.on_event("startup")
def start_metrics():
    metrics.start()                 # Resource Monitor history sampler
    agentos.start()                 # Agent OS: how busy the graphics card / AI has been
    try:
        wall.boot()                 # Wall display (its own port), when switched on
    except Exception as e:  # noqa: BLE001
        print("wall display:", e)
    if DEV:
        energy.dev_history()
    energy.start()                  # Energy: a sample a minute
    capture.start()                 # Tape Capture: the clean-up queue
    try:
        tcrypt.prune()              # (TrueCrypt/VeraCrypt volumes open before a restart are closed: drop their shares)
    except Exception as e:  # noqa: BLE001
        print("tcrypt:", e)
    try:
        fans.recover_probe()        # (a fan test cut off by a restart: hand those fans back to the BIOS)
    except Exception:  # noqa: BLE001
        pass


@app.on_event("startup")
def regenerate_share_configs():
    """After an upgrade, rewrite smb.conf/exports from shares.json so new share templates apply - in the
    background: the web interface answers right away (what this rewrites is already there from the last run)."""
    if DEV:
        return
    import threading
    threading.Thread(target=_regenerate, name="startup-regenerate", daemon=True).start()


_regen_started = False


def _regenerate() -> None:
    global _regen_started
    if _regen_started:          # (the HTTP and HTTPS servers share this process: startup runs twice)
        return
    _regen_started = True
    try:
        for p in storage.load_pools():   # keep each volume's own record up to date (used when importing it later)
            storage.write_pool_meta(p)
        if storage.load_pools():         # clean ARRAY lines with stable names (older versions could write warnings)
            storage._save_mdadm_conf()
        if shares.load():
            shares.write_configs(shares.load())
        from . import containers
        containers.secure_projects_share()
        spk.ensure_media_access()        # (media server packages may use the video hardware)
        from . import vault
        if os.path.isdir(vault.DIR):      # (older versions gave its settings folder to the service account)
            try:
                vault._root_dirs()
            except (KeyError, OSError) as e:
                print("vault folder:", e)
        update.after_restart()           # (report how an automatic update went)
        def _sync_perms():   # older versions left folders writable for all users / readable for all accounts on disk
            for sh in shares.load():
                if not sh.get("homes") and not sh.get("usb") and not (sh.get("encrypted") and not shares.unlocked(sh)):
                    try:
                        shares.sync_group_perms(sh["path"], sh, force=False)
                    except Exception as e:
                        print(f"permissions of {sh['name']}:", e)
        import threading      # (in the background: a big folder takes a while, and the web interface must start now)
        threading.Thread(target=_sync_perms, daemon=True).start()

        def _private():       # (files rewritten with a fresh mode get root-only again soon after)
            from .util import private_state
            while True:
                private_state()
                time.sleep(600)
        threading.Thread(target=_private, name="private-state", daemon=True).start()
    except Exception as e:
        print("could not regenerate share configs:", e)
    try:
        vmm.migrate_graphics()           # (VM screens on a private socket, not a local TCP port)
    except Exception as e:
        print("could not update VM screens:", e)
    try:
        if downloads.installed():
            downloads.apply()            # (the downloader's unit and firewall as this version writes them)
    except Exception as e:
        print("could not update Download Station:", e)
    try:
        from . import pkgweb
        pkgweb.isolate_existing()        # (package web folders: readable by the web server, not by other packages)
    except Exception as e:
        print("could not update package web folder permissions:", e)


FRONTEND = os.path.abspath(os.environ.get("CYN_WEB", os.path.join(os.path.dirname(__file__), "..", "..", "frontend")))
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
app.add_api_route("/.well-known/caldav", dav.well_known, methods=["GET", "PROPFIND", "HEAD"], include_in_schema=False)
app.add_api_route("/.well-known/carddav", dav.well_known, methods=["GET", "PROPFIND", "HEAD"], include_in_schema=False)
app.mount("/dav", dav.dav_app)                     # CalDAV / CardDAV (dav.py)
app.mount("/remote.php", ncsync.dav_app)          # Nextcloud apps (ncsync.py)
PDFJS = "/usr/share/javascript/pdf"          # Debian's libjs-pdf: the PDF viewer, served from the NAS itself
if os.path.isdir(PDFJS):
    app.mount("/vendor/pdfjs", StaticFiles(directory=PDFJS), name="pdfjs")


@app.get("/")
def index():
    return FileResponse(os.path.join(FRONTEND, "index.html"))


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    """The app's service worker (alerts while the app is closed, installable): served from the root so it covers it."""
    return FileResponse(os.path.join(FRONTEND, "js", "sw.js"), media_type="text/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    """Install the web interface as an app (phone home screen, desktop)."""
    import socket
    from fastapi.responses import JSONResponse
    name = socket.gethostname()
    return JSONResponse({
        "name": f"{name} - Cairnstone NAS", "short_name": name[:12], "id": "/", "start_url": "/", "scope": "/",
        "display": "standalone", "background_color": "#0a1018", "theme_color": "#0a1018",
        "description": "Your Cairnstone NAS",
        "icons": [{"src": "/static/img/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/static/img/icon-512.png", "sizes": "512x512", "type": "image/png"},
                  {"src": "/static/img/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]},
        media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})
