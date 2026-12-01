"""Reads an email message (.eml) for File Station's viewer - run by preview.py as a separate, unprivileged process
with CPU, memory and file-size limits (a crafted message can't tie up or exhaust the NAS's web service).

    python3 -m cynthology.emlworker info <fd>       -> JSON: headers, plain text, sanitized HTML, attachments
    python3 -m cynthology.emlworker part <fd> <n>   -> attachment n's bytes

HTML is rebuilt from an allowlist (tags and attributes): no scripts, styles' url()s are kept only as text for the
page's CSP to block, links always get rel="noopener noreferrer" and open in a new tab, <meta>/<base>/<link>/<form>/
embedded objects are dropped. Pictures sent inside the message (cid:) become data: URLs.
"""
import base64
import email
import html
import json
import mimetypes
import os
import re
import sys
from email import policy
from html.parser import HTMLParser

LIMIT = 25 << 20
MAX_PARTS = 1000
MAX_DEPTH = 20

ALLOWED = {"a", "abbr", "b", "blockquote", "br", "caption", "center", "cite", "code", "col", "colgroup", "dd", "del", "div",
           "dl", "dt", "em", "font", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "ins", "kbd", "li", "mark", "ol",
           "p", "pre", "q", "s", "small", "span", "strike", "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th",
           "thead", "tr", "tt", "u", "ul", "wbr", "html", "head", "body", "style", "title", "section", "article", "header",
           "footer", "nav", "main", "figure", "figcaption", "label", "big", "address"}
DROP_CONTENT = {"script", "noscript", "template", "iframe", "object", "embed", "applet", "frameset", "frame", "svg", "math",
                "form", "select", "textarea", "button", "audio", "video", "canvas", "title"}
VOID = {"br", "hr", "img", "col", "wbr"}
ATTRS = {"href", "src", "alt", "title", "width", "height", "align", "valign", "bgcolor", "color", "border", "cellpadding",
         "cellspacing", "colspan", "rowspan", "style", "class", "dir", "lang", "face", "size", "start", "type", "span",
         "nowrap", "scope", "headers", "summary", "abbr"}
URL_OK = re.compile(r"^(https?:|mailto:|tel:|#|data:image/(png|jpe?g|gif|webp);base64,)", re.I)


class Clean(HTMLParser):
    def __init__(self, cid):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.cid = [], 0, cid
        self.in_style = False

    def handle_starttag(self, tag, attrs):
        if tag in DROP_CONTENT:
            self.skip += tag not in VOID
            return
        if self.skip or tag not in ALLOWED or tag in ("html", "head", "body"):
            return
        if tag == "style":
            self.in_style = True
            self.out.append("<style>")
            return
        keep = []
        for k, v in attrs:
            k = (k or "").lower()
            v = v or ""
            if k not in ATTRS:
                continue
            if k in ("href", "src"):
                if k == "src" and v.lower().startswith("cid:"):
                    v = self.cid(v[4:]) or ""
                if not URL_OK.match(v.strip()):
                    continue
            if k == "style":
                v = re.sub(r"(?i)(expression|behavior|-moz-binding|@import)", "", v)
            keep.append(f'{k}="{html.escape(v, quote=True)}"')
        if tag == "a":
            keep += ['target="_blank"', 'rel="noopener noreferrer"']
        self.out.append(f"<{tag}{' ' if keep else ''}{' '.join(keep)}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in DROP_CONTENT:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip or tag not in ALLOWED or tag in VOID or tag in ("html", "head", "body"):
            return
        if tag == "style":
            self.in_style = False
        self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_style:                       # (CSS: no @import, no </style> breaking out - plain text otherwise)
            self.out.append(re.sub(r"(?i)@import|expression|behavior|-moz-binding|</", "", data))
        else:
            self.out.append(html.escape(data, quote=False))


def sanitize(markup: str, cid) -> str:
    c = Clean(cid)
    c.feed(markup)
    c.close()
    return "".join(c.out)


def _content(part) -> str:
    try:
        c = part.get_content()
        return c if isinstance(c, str) else c.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - (unknown charset etc.)
        return (part.get_payload(decode=True) or b"").decode("utf-8", "replace")


def parts(msg):
    """-> (text, html, attachments [(part, name)], inline {cid: part})"""
    text = markup = None
    atts, inline = [], {}
    count = [0]

    def leaves(m, depth):                   # (a forwarded message is one attachment, not opened up)
        count[0] += 1
        if count[0] > MAX_PARTS or depth > MAX_DEPTH:
            return
        if m.get_content_type() == "message/rfc822" and m is not msg:
            yield m
        elif m.is_multipart():
            for sub in m.iter_parts():
                yield from leaves(sub, depth + 1)
        else:
            yield m
    for part in leaves(msg, 0):
        ctype = part.get_content_type()
        disp = part.get_content_disposition()
        cid = (part.get("Content-ID") or "").strip().strip("<>")
        if ctype == "text/plain" and disp != "attachment" and text is None:
            text = _content(part)
        elif ctype == "text/html" and disp != "attachment" and markup is None:
            markup = _content(part)
        else:
            if cid and ctype.startswith("image/") and disp != "attachment":
                inline[cid] = part
            if ctype == "message/rfc822":
                try:
                    name = part.get_filename() or f"{(part.get_content().get('Subject') or 'message')[:80]}.eml"
                except Exception:  # noqa: BLE001
                    name = "message.eml"
            else:
                ext = (mimetypes.guess_extension(ctype) or ".bin").lstrip(".")
                name = part.get_filename() or f"{cid or 'part'}.{ext}"
            atts.append((part, name))
    return text, markup, atts, inline


def payload(p) -> bytes:
    data = p.get_payload(decode=True)
    if data is None and p.get_content_type() == "message/rfc822":
        try:
            data = p.get_content().as_bytes()
        except Exception:  # noqa: BLE001
            data = b""
    return data or b""


def _size(p) -> int:
    """About the decoded size, without decoding (from the encoded text)."""
    pl = p.get_payload()
    if not isinstance(pl, str):
        return len(payload(p))
    return len(pl) * 3 // 4 if (p.get("Content-Transfer-Encoding") or "").strip().lower() == "base64" else len(pl)


def info(msg) -> dict:
    text, markup, atts, inline = parts(msg)
    budget = [10 << 20]

    def cid(ref):
        p = inline.get(ref)
        data = p.get_payload(decode=True) if p is not None else None
        if not data or len(data) > budget[0] or p.get_content_subtype() not in ("png", "jpeg", "gif", "webp"):
            return None
        budget[0] -= len(data)
        return f"data:{p.get_content_type()};base64,{base64.b64encode(data).decode()}"
    clean = sanitize(markup[:5 << 20], cid) if markup else ""
    h = lambda k: str(msg.get(k, "") or "")[:2000]  # noqa: E731
    return {"subject": h("Subject"), "from": h("From"), "to": h("To"), "cc": h("Cc"), "date": h("Date"),
            "text": (text or "")[:2 << 20], "html": clean,
            "attachments": [{"index": i, "name": n[:300], "type": p.get_content_type(), "size": _size(p),
                             "inline": bool((p.get("Content-ID") or "").strip()) and p.get_content_disposition() != "attachment"}
                            for i, (p, n) in enumerate(atts)]}


def main(argv) -> int:
    sys.setrecursionlimit(5000)
    fd = int(argv[2])
    chunks, total = [], 0
    while total <= LIMIT:
        b = os.read(fd, 1 << 20)
        if not b:
            break
        chunks.append(b)
        total += len(b)
    if total > LIMIT:
        print("too large", file=sys.stderr)
        return 3
    raw = b"".join(chunks)
    msg = email.message_from_bytes(raw, policy=policy.default)
    if argv[1] == "info":
        sys.stdout.write(json.dumps(info(msg)))
        return 0
    if argv[1] == "part":
        atts = parts(msg)[2]
        n = int(argv[3])
        if not 0 <= n < len(atts):
            return 4
        p, name = atts[n]
        sys.stdout.buffer.write(json.dumps({"name": name}).encode() + b"\n" + payload(p))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
