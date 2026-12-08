import json
import os
import struct
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["CYN_DEV"] = "1"

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from cynthology import livetv  # noqa: E402


def reply(tags: bytes, ptype=livetv.T_DISCOVER_RPY) -> bytes:
    return livetv.packet(ptype, tags)


def test_discover_packet_is_libhdhomeruns():
    # type 2, 12 bytes of tags (device type = tuner, device id = any), CRC-32 little-endian
    assert livetv.discover_request().hex() == "0002000c0104000000010204ffffffff4e507f35"


def test_discover_reply_parsed_and_checked():
    url = b"http://192.168.1.50:80"
    tags = (livetv._tag(livetv.TAG_DEVICE_TYPE, struct.pack(">I", 1)) + livetv._tag(livetv.TAG_DEVICE_ID, struct.pack(">I", 0x1080ABCD))
            + livetv._tag(livetv.TAG_TUNER_COUNT, b"\x04") + livetv._tag(livetv.TAG_BASE_URL, url))
    assert livetv.parse_reply(reply(tags)) == {"id": "1080ABCD", "tuners": 4, "url": "http://192.168.1.50:80"}
    bad = bytearray(reply(tags))
    bad[-1] ^= 1
    assert livetv.parse_reply(bytes(bad)) is None                                   # (checksum)
    assert livetv.parse_reply(reply(tags, livetv.T_DISCOVER_REQ)) is None           # (a request, not a reply)
    storage = livetv._tag(livetv.TAG_DEVICE_TYPE, struct.pack(">I", 5)) + livetv._tag(livetv.TAG_DEVICE_ID, struct.pack(">I", 1))
    assert livetv.parse_reply(reply(storage)) is None                               # (an HDHomeRun storage box)
    long_tag = livetv._tag(livetv.TAG_BASE_URL, b"x" * 200)                          # (two-byte length)
    assert livetv.parse_reply(reply(livetv._tag(livetv.TAG_DEVICE_ID, b"\0\0\0\1") + long_tag))["url"] == "x" * 200
    trunc = reply(livetv._tag(livetv.TAG_DEVICE_ID, b"\0\0\0\1"))[:-4]
    trunc = trunc[:4] + trunc[4:-1]
    body = struct.pack(">HH", 3, len(trunc) - 4) + trunc[4:]
    assert livetv.parse_reply(body + struct.pack("<I", zlib.crc32(body))) is None   # (a tag cut short)


def test_only_tuners_on_the_local_network():
    assert livetv.tuner_url("192.168.1.50") == "http://192.168.1.50"
    assert livetv.tuner_url("http://10.1.1.60:80/") == "http://10.1.1.60:80"
    for bad in ("8.8.8.8", "127.0.0.1", "https://192.168.1.50", "http://user:pw@192.168.1.50", "", "http://0.0.0.0"):
        with pytest.raises(ValueError):
            livetv.tuner_url(bad)


def test_channels_sorted_and_encrypted_ones_marked():
    ch = livetv.parse_lineup([{"GuideNumber": "10.1", "GuideName": "WPLG", "HD": 1, "VideoCodec": "MPEG2"},
                              {"GuideNumber": "4.12", "GuideName": "X"}, {"GuideNumber": "4.2", "GuideName": "COZI"},
                              {"GuideNumber": "7.1", "GuideName": "WSVN 3.0", "VideoCodec": "HEVC", "DRM": 1}, {"GuideName": "no number"}, "junk"])
    assert [c["number"] for c in ch] == ["4.2", "4.12", "7.1", "10.1"]
    assert [c["drm"] for c in ch] == [False, False, True, False] and ch[2]["atsc3"] and ch[3]["hd"]


def test_tuner_status():
    st = livetv.parse_status([{"Resource": "tuner0", "VctNumber": "4.1", "VctName": "WTVJ", "SignalStrengthPercent": 80, "TargetIP": "10.1.1.9"},
                              {"Resource": "tuner1"}, {"Resource": "ir"}])
    assert st == [{"tuner": "tuner0", "busy": True, "channel": "4.1 WTVJ", "strength": 80, "quality": None, "symbols": None, "client": "10.1.1.9"},
                  {"tuner": "tuner1", "busy": False, "channel": "", "strength": None, "quality": None, "symbols": None, "client": ""}]


def test_recordings_folder_added_to_jellyfins_compose():
    from cynthology import apps
    compose = apps.fill(apps.catalog()["jellyfin"]["compose"], "s", lambda n: "/volume1/" + n)
    new = livetv.add_recordings_volume(compose, "/volume1/tv-recordings")
    assert "      - /volume1/tv-recordings:/media/recordings\n" in new
    assert new.replace("      - /volume1/tv-recordings:/media/recordings\n", "") == compose      # (nothing else changed)
    assert livetv.add_recordings_volume(new, "/volume1/tv-recordings") is None                    # (already there)
    with pytest.raises(ValueError):
        livetv.add_recordings_volume(compose, "/volume1/x\n    privileged: true")
    with pytest.raises(ValueError):
        livetv.add_recordings_volume("services:\n  jellyfin:\n    image: x\n", "/volume1/tv-recordings")


def test_recording_now_and_next():
    now = livetv._ticks("2026-12-08T20:10:00Z")
    rows = [{"Name": "News", "ChannelName": "4.1 WTVJ", "StartDate": "2026-12-08T20:00:00.0000000Z", "EndDate": "2026-12-08T20:30:00.0000000Z"},
            {"Name": "Late", "ChannelName": "6.1", "StartDate": "2026-12-08T23:00:00Z", "EndDate": "2026-12-08T23:30:00Z"},
            {"Name": "Soon", "ChannelName": "10.1", "StartDate": "2026-12-08T21:00:00Z", "EndDate": "2026-12-08T21:30:00Z"},
            {"Name": "Over", "StartDate": "2026-12-08T18:00:00Z", "EndDate": "2026-12-08T19:00:00Z"}, {"Name": "no dates"}]
    s = livetv.parse_timers(rows, now)
    assert [r["title"] for r in s["recording"]] == ["News"] and [r["title"] for r in s["next"]] == ["Soon", "Late"]
    assert livetv._ticks("2026-12-08T20:00:00.5+01:00") == livetv._ticks("2026-12-08T19:00:00Z") + 0.5


# ---------- against a pretend tuner and a pretend Jellyfin ----------

class _Srv:
    def __init__(self, handler):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()


def tuner_handler(calls):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj):
            b = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            calls.append(("GET", self.path))
            if self.path == "/discover.json":
                return self._json({"FriendlyName": "HDHomeRun FLEX QUATRO", "ModelNumber": "HDFX-4US", "FirmwareVersion": "20250623",
                                   "DeviceID": "10A1B2C3", "TunerCount": 4, "BaseURL": "http://ignored"})
            if self.path == "/lineup.json":
                return self._json([{"GuideNumber": "2.1", "GuideName": "WFOR", "HD": 1}, {"GuideNumber": "4.1", "GuideName": "WTVJ", "HD": 1}])
            if self.path == "/lineup_status.json":
                return self._json({"ScanInProgress": 0, "ScanPossible": 1, "Source": "Antenna", "SourceList": ["Antenna", "Cable"]})
            if self.path == "/redirect.json":
                self.send_response(302)
                self.send_header("Location", "http://example.com/")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            calls.append(("POST", self.path))
            self.send_response(200)
            self.end_headers()
    return H


def jellyfin_handler(state, calls):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            b = json.dumps(obj).encode() if obj is not None else b""
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b)

        def _ok(self):
            if self.headers.get("Authorization") != 'MediaBrowser Token="k3y"':
                self._json({"error": "no"}, 401)
                return False
            return True

        def do_GET(self):
            if not self._ok():
                return
            calls.append(("GET", self.path))
            if self.path == "/System/Configuration/livetv":
                return self._json(state["livetv"])
            if self.path == "/System/Configuration/encoding":
                return self._json({"HardwareAccelerationType": "qsv"})
            if self.path == "/LiveTv/Timers":
                return self._json({"Items": []})
            self._json(None, 404)

        def do_POST(self):
            if not self._ok():
                return
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
            calls.append(("POST", self.path, body))
            lt = state["livetv"]
            if self.path == "/LiveTv/TunerHosts":
                body["Id"] = f"t{len(lt['TunerHosts'])}"
                lt["TunerHosts"].append(body)
                return self._json(body)
            if self.path.startswith("/LiveTv/ListingProviders"):
                body["Id"] = f"g{len(lt['ListingProviders'])}"
                lt["ListingProviders"].append(body)
                return self._json(body)
            if self.path == "/System/Configuration/livetv":
                state["livetv"] = body
                return self._json(None, 204)
            self._json(None, 404)

        def do_DELETE(self):
            if not self._ok():
                return
            calls.append(("DELETE", self.path))
            tid = self.path.split("id=", 1)[1]
            state["livetv"]["TunerHosts"] = [t for t in state["livetv"]["TunerHosts"] if t["Id"] != tid]
            self._json(None, 204)
    return H


@pytest.fixture
def real(tmp_path, monkeypatch):
    monkeypatch.setattr(livetv, "DEV", False)
    monkeypatch.setattr(livetv, "ALLOW_LOOPBACK", True)
    monkeypatch.setattr(livetv, "CONF", str(tmp_path / "livetv.json"))
    tcalls, jcalls = [], []
    jstate = {"livetv": {"TunerHosts": [], "ListingProviders": [], "RecordingPath": "", "OtherSetting": 7}}
    tuner, jf = _Srv(tuner_handler(tcalls)), _Srv(jellyfin_handler(jstate, jcalls))
    from cynthology import wall
    monkeypatch.setattr(wall, "load", lambda: {**wall.DEFAULTS, "jellyfin_url": jf.url, "jellyfin_key": "k3y"})
    monkeypatch.setattr(livetv, "_mount_recordings", lambda cfg: None)
    yield {"tuner": tuner, "jf": jf, "tcalls": tcalls, "jcalls": jcalls, "jstate": jstate}
    tuner.close()
    jf.close()


def test_tuner_added_and_jellyfin_set_up_once(real):
    r = livetv.add_tuner(livetv.TunerBody(url=real["tuner"].url), None)
    assert r["tuner"]["id"] == "10A1B2C3" and r["tuner"]["url"] == real["tuner"].url    # (its own address, not BaseURL)
    livetv.put_settings(livetv.Settings(playlists=[livetv.Playlist(name="Pluto TV", m3u="https://example.org/pluto.m3u8",
                                                                  xmltv="https://example.org/pluto.xml.gz")]), None)
    done = livetv.post_setup(None)["done"]
    assert done == ["added the tuner HDHomeRun FLEX QUATRO", "added the channels Pluto TV", "added the guide for Pluto TV",
                    "recordings go to the tv-recordings folder"]
    lt = real["jstate"]["livetv"]
    assert [(t["Type"], t["Url"]) for t in lt["TunerHosts"]] == [("hdhomerun", real["tuner"].url), ("m3u", "https://example.org/pluto.m3u8")]
    g = lt["ListingProviders"][0]
    assert g["Type"] == "xmltv" and g["EnabledTuners"] == ["t1"] and not g["EnableAllTuners"]     # (the guide only for its playlist)
    assert lt["RecordingPath"] == "/media/recordings" and lt["OtherSetting"] == 7                # (the rest of Jellyfin's settings kept)
    assert livetv.post_setup(None)["done"] == []                                                 # (a second time: nothing to add)
    view = livetv.get_livetv(None)
    t = view["tuners"][0]
    assert t["online"] and t["channels"] == 2 and t["hd"] == 2 and t["scan"]["sources"] == ["Antenna", "Cable"]
    assert view["jellyfin"]["connected"] and view["jellyfin"]["hw"] == "qsv" and view["jellyfin"]["records_here"]
    assert view["jellyfin"]["has"] == {"tuners": ["10A1B2C3"], "playlists": ["https://example.org/pluto.m3u8"]}
    assert not view["jellyfin"]["antenna_guide"]                                                 # (the playlist's guide isn't one for the antenna)
    # taking things off here takes them off Jellyfin; nothing else there is touched
    livetv.put_settings(livetv.Settings(playlists=[]), None)
    livetv.del_tuner("10A1B2C3", None)
    assert real["jstate"]["livetv"]["TunerHosts"] == []
    assert livetv.load()["tuners"] == [] and livetv.load()["playlists"] == []


def test_scan_and_refusals(real):
    url = real["tuner"].url
    livetv.start_scan(url, "Antenna")
    assert ("POST", "/lineup.post?scan=start&source=Antenna") in real["tcalls"]
    with pytest.raises(ValueError):
        livetv.start_scan(url, "Satellite")
    with pytest.raises(Exception):
        livetv._get(url + "/redirect.json")                                     # (redirects aren't followed)
    with pytest.raises(HTTPException):
        livetv.add_tuner(livetv.TunerBody(url="8.8.8.8"), None)
    with pytest.raises(HTTPException):
        livetv.put_settings(livetv.Settings(playlists=[livetv.Playlist(name="x", m3u="file:///etc/passwd")]), None)
    with pytest.raises(HTTPException):
        livetv.put_settings(livetv.Settings(playlists=[livetv.Playlist(name="x", m3u="https://a/b.m3u"), livetv.Playlist(name="y", m3u="https://a/b.m3u")]), None)


def test_wrong_key_says_so(real, monkeypatch):
    from cynthology import wall
    monkeypatch.setattr(wall, "load", lambda: {**wall.DEFAULTS, "jellyfin_url": real["jf"].url, "jellyfin_key": "nope"})
    view = livetv.get_livetv(None)
    assert not view["jellyfin"]["connected"] and "API key" in view["jellyfin"]["error"]
    livetv.put_settings(livetv.Settings(jellyfin_key="k3y"), None)            # (this page's own key wins over the wall's)
    assert livetv.get_livetv(None)["jellyfin"]["connected"]


def test_dev_page_and_wall(tmp_path, monkeypatch):
    monkeypatch.setattr(livetv, "CONF", str(tmp_path / "livetv.json"))
    assert livetv.wall_info() is None                                           # (not set up: no tile)
    livetv.add_tuner(livetv.TunerBody(url="192.168.1.50"), None)
    w = livetv.wall_info()
    assert w["tuners_busy"] == 1 and w["tuners_total"] == 4 and w["recording"][0]["title"] == "Evening News"
    v = livetv.get_livetv(None)
    assert v["tuners"][0]["encrypted"] == 2 and v["jellyfin"]["connected"]
