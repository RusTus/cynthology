"""Entry point: one process serving the same app on HTTP (5000) and HTTPS (5001).

    python3 -m cairnstone.serve

One process (rather than two) so that logins, caches and package state are shared.
"""
import asyncio
import logging
import os

import uvicorn

from . import settings, tls
from .main import app


# Paths after these prefixes are file paths (sync apps, media links): the access log keeps only the prefix.
FILE_PATH_PREFIXES = ("/remote.php/dav/files/", "/remote.php/dav/uploads/", "/remote.php/webdav/", "/public.php/",
                      "/api/preview/s/", "/api/office/internal/", "/dav/", "/s/",
                      "/index.php/login/v2/flow/", "/index.php/login/v2/info/")


def redact_path(path: str) -> str:
    """What the access log may show of a request: no query string (File Station sends folder and file names there)
    and no file path - the journal on the system disk must not collect names from (encrypted) folders."""
    path = path.split("?", 1)[0]
    for p in FILE_PATH_PREFIXES:
        if path.startswith(p):
            rest = path[len(p):]
            keep = rest.split("/", 1)[0] if p.startswith("/remote.php/dav/") else ""
            return p + (keep + "/" if keep else "") + ("…" if rest[len(keep):].strip("/") else "")
    return path


class _RedactAccess(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 3 and isinstance(record.args[2], str):
            record.args = (*record.args[:2], redact_path(record.args[2]), *record.args[3:])
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactAccess())


class _TlsConfig(uvicorn.Config):
    """uvicorn's HTTPS config with the TLS profile (Security > Advanced) applied to its context."""
    def load(self):
        super().load()
        if self.ssl:
            tls.apply_profile(self.ssl, settings.get("tls_profile") or "intermediate")


def configs() -> list[uvicorn.Config]:
    s = settings.get_all()
    host = os.environ.get("CYN_BIND", "0.0.0.0")
    out = [uvicorn.Config(app, host=host, port=int(os.environ.get("CYN_HTTP_PORT", s["http_port"])),
                          proxy_headers=False, log_level="info")]
    if tls.ensure_cert():
        out.append(_TlsConfig(app, host=host, port=int(os.environ.get("CYN_HTTPS_PORT", s["https_port"])),
                                  ssl_certfile=tls.CERT, ssl_keyfile=tls.KEY, proxy_headers=False,
                                  log_level="info"))
    return out


async def main() -> None:
    servers = [uvicorn.Server(c) for c in configs()]
    # only the first server installs signal handlers; the rest stop with it
    for s in servers[1:]:
        s.install_signal_handlers = lambda: None
    first = asyncio.ensure_future(servers[0].serve())
    rest = [asyncio.ensure_future(s.serve()) for s in servers[1:]]
    await first
    for s in servers[1:]:
        s.should_exit = True
    await asyncio.gather(*rest, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
