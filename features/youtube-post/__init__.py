"""Post to YouTube, a Recap Studio feature plugin: a project's video, and its Shorts if you like, posted to your channel
through YouTube's own API — always after you see and confirm the full post's preview (title, description, thumbnail,
tags, visibility); a project can only ask to be marked ready when its video is made, nothing uploads by itself.

Google lets a program upload to a channel only through an OAuth client of its own, so each member makes one (a free
Google Cloud project with the YouTube Data API; Settings → YouTube says how) and connects their channel once. The
sign-in happens in the browser, on Google's own page, and comes back to a one-time address on this PC (127.0.0.1); only
the refresh token is kept, in token.json. On a server (Recap Studio 0.4's --server), that address is on the server,
not the member's computer: their browser then shows the address it couldn't open, and they paste it into Settings
(POST /connect/paste), which finishes the sign-in the same way. Until that Google project passes YouTube's API audit, YouTube keeps the
videos uploaded through it private.

What's posted, per project:
- each part of the video, with the project's YouTube title ("(Part 2)" when there are parts), its description —
  the saved series text first, then the episode's from Publish with its chapter timestamps (in the template) —
  its tags and its thumbnail; every description ends with the saved copyright note, within YouTube's limits
  (recap/youtube.py: fit_description, fit_tags, full_description, disclaimer);
- its Shorts, apart from the video: only the ones ticked and confirmed in the Shorts tab (Upload to YouTube…), all at
  once or one a day at a time you choose. They wait in shorts.json until they're up. Only portrait ones: YouTube takes
  a landscape one as an ordinary video (the Shorts tab always makes portrait ones).
A file posted once isn't posted again (posted.json), unless it was made again since and you ask. Posting runs as a job
("Posting to YouTube") with progress, Pause and Cancel; uploads go up in pieces and a broken one carries on where it
stopped. When YouTube's daily quota is used up (about 6 uploads a day for a Google project), the rest go up the next
day.

It also gives Publish -> Search packaging what YouTube's search shows now (evidence): the videos found for the series
and its kind, how fast they gather views, and their tags and hashtags. That's 3 of the 100 searches a day YouTube
allows a Google project, kept six hours.

The Google addresses can be pointed elsewhere for tests (RECAP_YT_AUTH, RECAP_YT_TOKEN, RECAP_YT_API).
"""
import base64
import hashlib
import http.server
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime, timedelta, timezone
from glob import escape as glob_escape
from pathlib import Path

import requests
from fastapi import Body, HTTPException

from recap import pipeline, store, youtube

AUTH_URL = os.environ.get("RECAP_YT_AUTH") or "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = os.environ.get("RECAP_YT_TOKEN") or "https://oauth2.googleapis.com/token"
REVOKE_URL = TOKEN_URL.rsplit("/", 1)[0] + "/revoke"
API = os.environ.get("RECAP_YT_API") or "https://www.googleapis.com"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
MORE_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"  # playlists and subtitles: manage your videos
CHUNK = 8 << 20                # an upload goes up in pieces this big (a multiple of 256 KB)
TRIES = 6                      # tries for a piece before giving up (2, 4, 8... seconds apart)
QUOTA = {"quotaExceeded", "uploadLimitExceeded", "rateLimitExceeded", "dailyLimitExceeded"}
NO_API = "Turn on the YouTube Data API v3 in your Google Cloud project (APIs & Services → Library), then connect again"
FEWER = "Google wasn't given every permission: connect again and tick them all"
HINTS = {  # YouTube's reasons that need you to do something, in plain words
    "youtubeSignupRequired": "That Google account has no YouTube channel. Connect again and pick the account the channel "
                             "is on (a channel on a Brand Account: pick the Brand Account), or make the channel on youtube.com",
    "accessNotConfigured": NO_API, "SERVICE_DISABLED": NO_API,
    "insufficientPermissions": FEWER, "ACCESS_TOKEN_SCOPE_INSUFFICIENT": FEWER}
TITLE = 100  # YouTube's limit, in characters
DEFAULT_CHOICE = {"when": "off", "privacy": "private", "shorts": "none", "daily_at": "18:00", "title": "",
                  "description": "", "tags": "", "publish_at": "", "subtitles": False, "playlist": "",
                  "playlist_shorts": False, "shorts_title": "", "shorts_privacy": "",  # (shorts_privacy "": as the video)
                  "shorts_tags": ""}
DEFAULT_SETTINGS = {"description": "{description}", "category": "1",
                    "shorts_description": "{title}\n\nWatch the full recap: {video}\nSubscribe for the next part!\n\n#Shorts {hashtags}",
                    "tags": "", "more": ""}  # more: "yes" asks for the wider permission (playlists, subtitles)
_lock = threading.Lock()
_session = requests.Session()
_plugin = None
_connect = {"state": "idle", "error": "", "url": ""}  # the sign-in under way


class PostError(Exception):
    """Something to show as it is."""


class QuotaError(PostError):
    """YouTube's daily quota is used up: the rest go up tomorrow."""


# ---- the plugin's own files ----------------------------------------------------------------------------------------

def _read_json(path):
    """A JSON file, whole, or None when there's none. A read that lands as _write_json swaps the file in (refused
    for a moment on Windows) is tried again, rather than taken for no file."""
    for attempt in range(10):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            time.sleep(0.02 * (attempt + 1))
    return None


def _write_json(path, data) -> None:
    """Written whole or not at all: to a file of its own beside it, then swapped in, as the app's store does, so a
    read at the same moment never gets half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    for attempt in range(20):  # (Windows refuses the swap while something has the file open for a moment)
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 19:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (attempt + 1))


def _read(name: str, default):
    found = _read_json(_plugin.data_dir / name)
    return default if found is None else found


def _write(name: str, data) -> None:
    _write_json(_plugin.data_dir / name, data)


def _settings() -> dict:
    s = {**DEFAULT_SETTINGS, **_read("settings.json", {})}
    if s["description"].strip() == "{chapters}":  # (the default before 1.3.0, which left the description out)
        s["description"] = DEFAULT_SETTINGS["description"]
    if s["shorts_description"].strip() == "{title}\n\n#Shorts":  # (before 1.5.0, without the full recap's link)
        s["shorts_description"] = DEFAULT_SETTINGS["shorts_description"]
    return s


def _choice(pid: str) -> dict:
    return {**DEFAULT_CHOICE, **_read("projects.json", {}).get(pid, {})}


def _posted(pid: str) -> dict:
    return _read("posted.json", {}).get(pid, {})


def _record(pid: str, file: str, rec: dict) -> None:
    with _lock:
        posted = _read("posted.json", {})
        posted.setdefault(pid, {})[file] = rec
        _write("posted.json", posted)


# ---- signing in with Google (OAuth for desktop apps: a loopback address and PKCE) ----------------------------------

def _client() -> dict:
    c = _read("client.json", {})
    if not c.get("client_id") or not c.get("client_secret"):
        raise PostError("Add your Google OAuth client first (Settings → YouTube)")
    return c


def _token_request(data: dict) -> dict:
    r = requests.post(TOKEN_URL, data=data, timeout=30)
    try:
        found = r.json()
    except ValueError:
        found = {}
    if r.status_code != 200 or "access_token" not in found:
        raise PostError(f"Google didn't give a sign-in: {found.get('error_description') or found.get('error') or r.status_code}")
    return found


def _save_token(found: dict, keep_refresh: str = "") -> dict:
    token = _read("token.json", {})
    token.update(access_token=found["access_token"], expires=time.time() + int(found.get("expires_in", 3600)) - 60,
                 refresh_token=found.get("refresh_token") or keep_refresh or token.get("refresh_token", ""),
                 scope=found.get("scope") or token.get("scope", ""))
    _write("token.json", token)
    return token


def _access() -> str:
    """A working access token, refreshed when it's about to run out."""
    token = _read("token.json", {})
    if not token.get("refresh_token"):
        raise PostError("No YouTube channel is connected (Settings → YouTube)")
    if token.get("access_token") and time.time() < token.get("expires", 0):
        return token["access_token"]
    c = _client()
    try:
        found = _token_request({"client_id": c["client_id"], "client_secret": c["client_secret"],
                                "refresh_token": token["refresh_token"], "grant_type": "refresh_token"})
    except PostError as e:
        raise PostError(f"{e}. Connect the channel again (Settings → YouTube).")
    return _save_token(found, token["refresh_token"])["access_token"]


def _auth() -> dict:
    return {"Authorization": f"Bearer {_access()}"}


def _channel() -> dict:
    r = _session.get(f"{API}/youtube/v3/channels", params={"part": "snippet", "mine": "true"}, headers=_auth(), timeout=30)
    _check_reply(r)
    items = r.json().get("items") or []
    if not items:
        raise PostError("That Google account has no YouTube channel yet")
    return {"id": items[0]["id"], "title": items[0]["snippet"]["title"]}


def on_server() -> bool:
    """Whether Recap Studio runs as a server (0.4 and later): Google's answer then can't reach it by itself."""
    try:
        from recap import system
    except ImportError:
        return False
    return bool(getattr(system, "SERVER", False))


_pending: dict = {}  # the sign-in under way: its state, verifier and one-time address


def finish_connect(query: dict) -> str:
    """Google's answer (the one-time address's query, parsed): the tokens kept, and the channel looked up. Returns
    what to tell the member; raises PostError when it didn't work."""
    c = _client()
    try:
        if query.get("error"):
            raise PostError(f"Google said: {query['error'][0]}")
        if not _pending or query.get("state", [""])[0] != _pending["state"] or not query.get("code"):
            raise PostError("That answer wasn't for this sign-in: press Connect again")
        found = _token_request({"client_id": c["client_id"], "client_secret": c["client_secret"],
                                "code": query["code"][0], "code_verifier": _pending["verifier"],
                                "redirect_uri": _pending["redirect"], "grant_type": "authorization_code"})
        if not found.get("refresh_token"):
            raise PostError("Google gave no lasting sign-in: remove Recap Studio's access from your Google "
                            "account (Security → Third-party access) and connect again")
        _save_token(found)
        token = _read("token.json", {})
        try:
            token["channel"] = _channel()
        except (PostError, requests.RequestException):
            (_plugin.data_dir / "token.json").unlink(missing_ok=True)  # (no channel: not connected after all)
            raise
        _write("token.json", token)
        _connect.update(state="done", error="")
        _pending.clear()
        return f"Connected to {token['channel']['title']}. You can close this tab and go back to Recap Studio."
    except requests.RequestException as e:
        _connect.update(state="error", error=str(e))
        raise PostError(str(e)) from e
    except PostError as e:
        _connect.update(state="error", error=str(e))
        raise


def paste_answer(address: str) -> dict:
    """A server's sign-in: the address the member's browser couldn't open (Google's answer), pasted."""
    parsed = urllib.parse.urlparse((address or "").strip())
    if parsed.path != "/oauth" or not parsed.query:
        raise PostError("That isn't the address Google sent you to: it starts with http://127.0.0.1 and has "
                        "code= in it")
    listener = _pending.get("server")
    finish_connect(urllib.parse.parse_qs(parsed.query))
    if listener:  # (Google's answer came this way: the one-time address isn't waited on any more)
        threading.Thread(target=listener.shutdown, daemon=True).start()
    return dict(_connect)


def start_connect() -> dict:
    """Open Google's sign-in page in the browser; its answer comes back to a one-time address on this PC. On a
    server, the page opens it (its "url") in the member's own browser, and the answer is pasted (paste_answer)."""
    c = _client()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)

    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if urllib.parse.urlparse(self.path).path != "/oauth":
                self.send_response(404)
                self.end_headers()
                return
            ok = False
            try:
                text, ok = finish_connect(q), True
            except PostError as e:
                text = f"Not connected: {e}"
            body = (f'<!doctype html><meta charset="utf-8"><title>Recap Studio</title><body style="font:16px system-ui;'
                    f'padding:32px"><h3>{"✓ " if ok else ""}Recap Studio</h3><p>{text}</p>').encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
            threading.Thread(target=server.shutdown, daemon=True).start()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Answer)
    redirect = f"http://127.0.0.1:{server.server_address[1]}/oauth"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code",
        "scope": SCOPES + (" " + MORE_SCOPE if _settings()["more"] else ""), "include_granted_scopes": "true",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "access_type": "offline", "prompt": "consent"})

    def serve():
        timer = threading.Timer(600, server.shutdown)  # ten minutes to sign in
        timer.start()
        server.serve_forever()
        timer.cancel()
        server.server_close()
        if _connect["state"] == "waiting":
            _connect.update(state="error", error="The sign-in wasn't finished in ten minutes")

    _pending.clear()
    _pending.update(state=state, verifier=verifier, redirect=redirect, server=server)
    _connect.update(state="waiting", error="", url=url)
    threading.Thread(target=serve, daemon=True, name="youtube-signin").start()
    if on_server():
        return {**_connect, "server": True}  # (the page opens it: the server's own browser is nobody's)
    webbrowser.open(url)
    return dict(_connect)


def disconnect() -> None:
    token = _read("token.json", {})
    if token.get("refresh_token"):
        try:
            requests.post(REVOKE_URL, params={"token": token["refresh_token"]}, timeout=15)
        except requests.RequestException:
            pass  # forgotten here either way
    (_plugin.data_dir / "token.json").unlink(missing_ok=True)


# ---- what a project posts --------------------------------------------------------------------------------------------

def _fit(title: str, suffix: str = "") -> str:
    title = re.sub(r"[<>]", "", title).strip()  # (YouTube refuses < and > in titles)
    room = TITLE - len(suffix)
    if len(title) > room:
        bar = title.rfind("|")
        if 0 < bar <= room and len(title) - bar <= 30:  # the "| Manga Recap" ending is what doesn't fit: left out
            title = title[:bar].rstrip(" -–—:|")
        else:  # after a whole word
            space = title.rfind(" ", 0, room)
            title = title[:space if space > 0 else room - 1].rstrip(" ,;:-–—|") + "…"
    return title + suffix


def _text(template: str, settings: dict, **fields) -> str:
    out = template
    for k, v in fields.items():
        out = out.replace("{" + k + "}", v)
    return youtube.fit_description(out, settings)


def _upright(p: dict) -> bool:
    """Whether the project's Shorts are in portrait: made by the Shorts tab, or cut from a portrait video."""
    return bool((p.get("output") or {}).get("shorts_portrait")) or p["settings"].get("orientation") == "portrait"


def plan(p: dict, choice: dict) -> list[dict]:
    """What Publish posts, in order: each part of the video. Its Shorts are the Shorts tab's (shorts)."""
    d = store.project_dir(p["id"])
    parts = [x for x in ((p.get("output") or {}).get("parts") or []) if (d / x["video"]).is_file()]
    title = (choice.get("title") or (p.get("youtube") or {}).get("title") or p["name"]).strip()
    s = _settings()
    yt = p.get("youtube") or {}
    tags = youtube.fit_tags(str(choice.get("tags") or "").split(",")) \
        or youtube.fit_tags([*(yt.get("tags") or []), *s["tags"].split(",")])
    out = []
    listed = p["settings"].get("youtube_chapters", True)  # (an app from before the choice: always listed)
    full = youtube.full_description(p)
    if not listed:
        full = youtube.without_chapters(full)
    for n, part in enumerate(parts, 1):
        chapters = ""
        if listed and part.get("chapters") and (d / part["chapters"]).is_file():
            chapters = (d / part["chapters"]).read_text(encoding="utf-8").strip()
        name = _fit(title, f" (Part {n})" if len(parts) > 1 else "")
        out.append({"file": part["video"], "kind": "video", "title": name, "thumbnail": True, "srt": part.get("srt"),
                    "tags": tags,
                    "description": _text(choice.get("description") or s["description"], p["settings"],
                                         title=name, series=p["name"],
                                         chapters=chapters, part=str(n),
                                         description=youtube.with_chapters(full, chapters))})
    return out


def shorts(p: dict, choice: dict) -> list[dict]:
    """The project's Shorts, in order, as they'd be posted (none when they're landscape)."""
    if not _upright(p):
        return []
    d, s, yt = store.project_dir(p["id"]), _settings(), p.get("youtube") or {}
    title = (choice.get("shorts_title") or choice.get("title") or yt.get("title") or p["name"]).strip()
    own = [t.strip() for t in str(choice.get("shorts_tags") or "").split(",") if t.strip()]
    tags = youtube.fit_tags([*own, *str(choice.get("tags") or "").split(",")]) \
        or youtube.fit_tags([*own, *(yt.get("tags") or []), *s["tags"].split(",")])
    hashtags = " ".join("#" + re.sub(r"\s+", "", t) for t in own[:8])
    link = next((rec.get("url", "") for rec in _posted(p["id"]).values() if rec.get("kind") == "video"), "")
    out = []
    for part in (p.get("output") or {}).get("parts") or []:
        video = d / part["video"]
        for f in sorted((video.parent / "shorts").glob(f"{glob_escape(video.stem)} - Short *.mp4")):
            k = len(out) + 1
            name = _fit(title, f" (Part {k})")
            desc = "\n".join(line for line in s["shorts_description"].split("\n") if "{video}" not in line or link)
            out.append({"file": f.relative_to(d).as_posix(), "kind": "short", "n": k, "title": name, "tags": tags,
                        "description": _text(desc, p["settings"], title=name, series=p["name"],
                                             video=link, hashtags=hashtags,
                                             chapters="", description="", part=str(k)).strip()})
    return out


def _stamp(path: Path) -> list:
    st = path.stat()
    return [st.st_size, int(st.st_mtime)]


def _next_at(hhmm: str, after: float) -> float:
    h, m = (int(x) for x in hhmm.split(":"))
    t = datetime.fromtimestamp(after).replace(hour=h, minute=m, second=0, microsecond=0)
    return (t if t.timestamp() > after else t + timedelta(days=1)).timestamp()


def status(pid: str) -> dict:
    """For the page: each thing the project posts, and where it stands."""
    p = store.load(pid)
    choice, posted = _choice(pid), _posted(pid)
    d = store.project_dir(pid)
    items = []
    for it in plan(p, choice):
        rec = posted.get(it["file"])
        state = "new" if not rec else "posted" if rec.get("stamp") == _stamp(d / it["file"]) else "changed"
        items.append({"file": it["file"], "kind": it["kind"], "title": it["title"], "state": state,
                      "url": (rec or {}).get("url"), "at": (rec or {}).get("at"),
                      "subtitles": bool((rec or {}).get("subtitles")), "playlist": bool((rec or {}).get("playlist"))})
    token = _read("token.json", {})
    return {"choice": choice, "items": items,
            "title": ((p.get("youtube") or {}).get("title") or p["name"]).strip(),
            "series_desc": (p.get("series_desc") or "").strip(),
            "channel": (token.get("channel") or {}).get("title") if token.get("refresh_token") else None,
            "ready": bool(_read("ready.json", {}).get(pid)),
            "blocked_until": _blocked_until(), "settings": _settings(), "more": _more()}


def shorts_status(pid: str) -> dict:
    """For the Shorts tab's window: each Short as it'd be posted, where it stands, and what's waiting to go up."""
    p = store.load(pid)
    choice, posted, d = _choice(pid), _posted(pid), store.project_dir(pid)
    queue = _queue(pid)
    waiting = queue.get("files") or []
    items = []
    hold = _video_at(choice)  # a scheduled video goes public first; the Shorts wait for it
    for it in shorts(p, choice):
        rec = posted.get(it["file"]) or {}
        state = "new" if not rec else "posted" if rec.get("stamp") == _stamp(d / it["file"]) else "changed"
        due = None
        if it["file"] in waiting:
            state = "waiting"
            if queue["mode"] == "daily":
                at = max(queue["first"], hold) + waiting.index(it["file"]) * 86400
                due = datetime.fromtimestamp(at).strftime("%d %b %H:%M")
        items.append({**it, "state": state, "due": due, "url": rec.get("url"), "at": rec.get("at")})
    token = _read("token.json", {})
    return {"choice": {**choice, "shorts_privacy": choice["shorts_privacy"] or choice["privacy"]}, "items": items,
            "landscape": not items and bool((p.get("output") or {}).get("shorts")), "waiting": len(waiting),
            "title": (choice["title"] or (p.get("youtube") or {}).get("title") or p["name"]).strip(),
            "channel": (token.get("channel") or {}).get("title") if token.get("refresh_token") else None,
            "video_at": datetime.fromtimestamp(hold).strftime("%d %b %H:%M") if hold else None,
            "video_up": any(rec.get("kind") == "video" for rec in posted.values()),
            "blocked_until": _blocked_until(), "more": _more()}


def _queue(pid: str) -> dict:
    """The Shorts confirmed and not up yet: {"files", "mode" ("all" or "daily"), "first" (when the next one of a
    daily queue goes up), "after" (not tried again before, after a failure)}."""
    return _read("shorts.json", {}).get(pid) or {}


def _set_queue(pid: str, queue: dict | None) -> None:
    with _lock:
        queues = _read("shorts.json", {})
        if queue and queue.get("files"):
            queues[pid] = queue
        else:
            queues.pop(pid, None)
        _write("shorts.json", queues)


def _video_at(choice: dict) -> float:
    """When the video goes public on YouTube, if it's scheduled for later (0: nothing scheduled ahead)."""
    try:
        t = datetime.fromisoformat(choice.get("publish_at") or "").timestamp()
    except (TypeError, ValueError):
        return 0.0
    return t if t > time.time() else 0.0


def _due_shorts(pid: str, now: float) -> list[str]:
    """The confirmed Shorts to post now."""
    q = _queue(pid)
    if not q or q.get("after", 0) > now or _video_at(_choice(pid)) > now:  # (the video goes public first)
        return []
    if q["mode"] == "daily":
        return q["files"][:1] if q["first"] <= now else []
    return q["files"]


def _blocked_until() -> str | None:
    until = _read("quota.json", {}).get("until", 0)
    return datetime.fromtimestamp(until).strftime("%d %b %H:%M") if until > time.time() else None


# ---- what YouTube's search shows now (Publish -> Search packaging) ---------------------------------------------------

EVIDENCE_KEEP = 6 * 3600
_evidence: dict = {}  # (channel, queries): (time, what was found)


def _get(path: str, **params) -> dict:
    r = _session.get(f"{API}/youtube/v3/{path}", params=params, headers=_auth(), timeout=30)
    _check_reply(r)
    return r.json()


def _line(text, most: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:most]


def _top(videos: list[dict], key: str, most: int) -> str:
    """The words the videos carry under key, by the views a day of the videos that carry them; those on two or more."""
    score, seen = {}, {}
    for v in videos:
        for w in {x.lower() for x in v[key]}:
            score[w], seen[w] = score.get(w, 0) + v["pace"], seen.get(w, 0) + 1
    best = sorted((w for w in score if seen[w] > 1), key=lambda w: -score[w])[:most]
    return ", ".join(f"{w} ({seen[w]})" for w in best) or "(none shared)"


def evidence(p: dict) -> dict | None:
    """The videos YouTube finds for the series and its kind of recap, fastest first, with the tags and hashtags they
    share: {"text", "videos", "queries"}. None when no channel is connected."""
    token = _read("token.json", {})
    if not token.get("refresh_token"):
        return None
    s, code = p["settings"], youtube.language_code(p["settings"])
    lang = re.split(r"[\s(]", (s.get("narration_language") or "English").strip())[0]
    comic = "manhwa" if s.get("layout") == "webtoon" else "manga"
    now = datetime.now(timezone.utc)
    recent = (now - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    asks = [(f"{p['name']} recap", {}), (f"{p['name']} {lang}", {}),
            (f"{comic} recap in {lang}", {"order": "viewCount", "publishedAfter": recent,
                                               "videoDuration": "long"})]  # (not Shorts, which drown out recaps)
    queries = [q for q, _ in asks]
    key = ((token.get("channel") or {}).get("id"), *queries)
    kept = _evidence.get(key)
    if kept and time.time() - kept[0] < EVIDENCE_KEEP:
        return kept[1]
    found: dict = {}  # video id: the searches it's in
    for q, more in asks:
        for x in _get("search", part="snippet", type="video", q=q, maxResults=20, safeSearch="moderate",
                      **({"relevanceLanguage": code} if code else {}), **more).get("items") or []:
            if (x.get("id") or {}).get("videoId"):
                found.setdefault(x["id"]["videoId"], []).append(q)
    ids, videos = list(found), []
    for k in range(0, len(ids), 50):
        for x in _get("videos", part="snippet,statistics", id=",".join(ids[k:k + 50])).get("items") or []:
            sn = x["snippet"]
            views = int((x.get("statistics") or {}).get("viewCount") or 0)
            age = max(1, (now - datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))).days)
            desc = sn.get("description") or ""
            videos.append({"title": _line(sn.get("title"), 100), "views": views, "age": age, "pace": views / age,
                           "start": _line(desc, 160), "tags": [_line(t, 60) for t in sn.get("tags") or []],
                           "hashtags": re.findall(r"(?<!\S)#[^\s#]{2,40}", f"{sn.get('title')} {desc}"),
                           "for": found.get(x["id"], [])})
    if not videos:
        return None
    videos.sort(key=lambda v: -v["pace"])
    lines = []
    for q in queries:  # each search's own, so the kind's biggest don't push the series' out
        lines += [f"Found for '{q}', the fastest first (views a day since posted):"]
        lines += [f"- {v['title']} | {round(v['pace'])} a day, {v['views']} views in {v['age']} days | description "
                  f"starts: {v['start']}" for v in [v for v in videos if q in v["for"]][:8]] + [""]
    text = "\n".join([*lines, f"Tags they share (how many videos): {_top(videos, 'tags', 40)}",
                      f"Hashtags they share: {_top(videos, 'hashtags', 15)}"])
    out = {"text": text, "videos": len(videos), "queries": queries}
    _evidence[key] = (time.time(), out)
    return out


# ---- uploading ---------------------------------------------------------------------------------------------------------

def _check_reply(r: requests.Response) -> None:
    if r.status_code < 400:
        return
    try:
        err = r.json().get("error") or {}
    except ValueError:
        err = {}
    reasons = [e.get("reason") for e in (err.get("errors") or []) + (err.get("details") or []) if isinstance(e, dict)]
    message = err.get("message") or r.reason or str(r.status_code)
    if set(reasons) & QUOTA:
        raise QuotaError(f"YouTube's daily limit is used up ({message})")
    hint = next((HINTS[x] for x in reasons if x in HINTS), "")
    if hint:
        raise PostError(f"YouTube said: {message}. {hint}")
    raise PostError(f"YouTube said: {message}" + (f" ({reasons[0]})" if reasons and reasons[0] else ""))


def _wait(job, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        pipeline._check(job)
        time.sleep(0.2)


def _upload(job, path: Path, meta: dict, report) -> dict:
    """One video, in pieces (YouTube's resumable upload); a piece that fails is asked about and sent again."""
    size = path.stat().st_size
    r = _session.post(f"{API}/upload/youtube/v3/videos", params={"uploadType": "resumable", "part": "snippet,status"},
                      headers={**_auth(), "Content-Type": "application/json; charset=UTF-8",
                               "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
                      data=json.dumps(meta), timeout=60)
    _check_reply(r)
    session, sent, tries = r.headers["Location"], 0, 0
    with open(path, "rb") as f:
        while True:
            pipeline._check(job)
            f.seek(sent)
            piece = f.read(CHUNK)
            headers = {**_auth(), "Content-Range": f"bytes {sent}-{sent + len(piece) - 1}/{size}" if piece
                       else f"bytes */{size}"}
            try:
                r = _session.put(session, data=piece, headers=headers, timeout=600)
            except requests.RequestException:
                r = None
            if r is not None and r.status_code in (200, 201):
                return r.json()
            if r is not None and r.status_code == 308:
                got = re.search(r"bytes=\d+-(\d+)", r.headers.get("Range", ""))
                sent, tries = (int(got.group(1)) + 1 if got else 0), 0
                report(sent / size)
                continue
            if r is not None and r.status_code not in (401, 500, 502, 503, 504):
                _check_reply(r)
            tries += 1
            if tries >= TRIES:
                raise PostError("The upload kept failing: try again later")
            _wait(job, 2 ** tries)
            if r is not None and r.status_code == 401:
                _save_token({"access_token": "", "expires_in": 0})  # (refreshed on the next piece)
            try:  # where did it get to?
                q = _session.put(session, headers={**_auth(), "Content-Range": f"bytes */{size}"}, timeout=60)
                if q.status_code in (200, 201):
                    return q.json()
                got = re.search(r"bytes=\d+-(\d+)", q.headers.get("Range", "")) if q.status_code == 308 else None
                sent = int(got.group(1)) + 1 if got else 0 if q.status_code == 308 else sent
            except requests.RequestException:
                pass


def _thumbnail(video_id: str, p: dict) -> str:
    """Set the video's thumbnail; a note when YouTube won't take it (custom thumbnails need a verified channel)."""
    src = store.project_dir(p["id"]) / ((p.get("youtube") or {}).get("file") or "output/thumbnail.jpg")
    if not src.is_file():
        return "no thumbnail made yet"
    data = src.read_bytes()
    if len(data) > 2 << 20:  # YouTube takes up to 2 MB
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
    r = _session.post(f"{API}/upload/youtube/v3/thumbnails/set", params={"videoId": video_id, "uploadType": "media"},
                      headers={**_auth(), "Content-Type": "image/jpeg"}, data=data, timeout=120)
    try:
        _check_reply(r)
    except QuotaError:
        raise
    except PostError as e:
        return f"thumbnail not set: {e}"
    return ""


def _subtitles(video_id: str, srt: Path, language: str) -> None:
    """The video's subtitles (the .srt the app made), as captions in the narration's language."""
    boundary = secrets.token_hex(16)
    meta = json.dumps({"snippet": {"videoId": video_id, "language": language or "en", "name": "", "isDraft": False}})
    body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
            f"--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n").encode() + srt.read_bytes() \
        + f"\r\n--{boundary}--\r\n".encode()
    r = _session.post(f"{API}/upload/youtube/v3/captions", params={"part": "snippet", "uploadType": "multipart"},
                      headers={**_auth(), "Content-Type": f"multipart/related; boundary={boundary}"}, data=body, timeout=120)
    _check_reply(r)


def playlists() -> list[dict]:
    """The channel's playlists: [{"id", "title"}]."""
    out, page = [], ""
    for _ in range(4):  # (up to 200)
        r = _session.get(f"{API}/youtube/v3/playlists", params={"part": "snippet", "mine": "true", "maxResults": 50,
                                                                 **({"pageToken": page} if page else {})},
                         headers=_auth(), timeout=30)
        _check_reply(r)
        found = r.json()
        out += [{"id": x["id"], "title": x["snippet"]["title"]} for x in found.get("items") or []]
        page = found.get("nextPageToken")
        if not page:
            break
    return out


def _playlist_for(p: dict, choice: dict) -> str:
    """The playlist the project's videos go in: the one chosen, or the one named after the series (made the first time,
    and remembered)."""
    if choice["playlist"] != "new":
        return choice["playlist"]
    title = _fit(p["name"])
    found = next((x["id"] for x in playlists() if x["title"] == title), None)
    if not found:
        privacy = choice["privacy"] if choice["privacy"] in ("public", "unlisted") else "private"
        r = _session.post(f"{API}/youtube/v3/playlists", params={"part": "snippet,status"}, headers=_auth(),
                          json={"snippet": {"title": title}, "status": {"privacyStatus": privacy}}, timeout=30)
        _check_reply(r)
        found = r.json()["id"]
    with _lock:
        choices = _read("projects.json", {})
        choices.setdefault(p["id"], {})["playlist"] = found
        _write("projects.json", choices)
    choice["playlist"] = found
    return found


def _add_to_playlist(video_id: str, playlist_id: str) -> None:
    r = _session.post(f"{API}/youtube/v3/playlistItems", params={"part": "snippet"}, headers=_auth(),
                      json={"snippet": {"playlistId": playlist_id,
                                        "resourceId": {"kind": "youtube#video", "videoId": video_id}}}, timeout=30)
    _check_reply(r)


def _more() -> bool:
    """Whether the channel was connected with the wider permission playlists and subtitles need."""
    return MORE_SCOPE in (_read("token.json", {}).get("scope") or "").split()


def _stop_for_quota(pid: str | None) -> str:
    tomorrow = datetime.now(timezone.utc).replace(hour=8, minute=5, second=0, microsecond=0)  # midnight Pacific
    if tomorrow.timestamp() <= time.time():
        tomorrow += timedelta(days=1)
    _write("quota.json", {"until": tomorrow.timestamp()})
    if pid:  # (the video's posting; Shorts wait in their own queue)
        _set_pending(pid, True)
    return f"YouTube's daily limit is used up: the rest go up after {_blocked_until()}"


def post(job) -> None:
    """The job step: post what the project hasn't posted yet (and what's due), then its subtitles and playlist, for
    what's posted without them."""
    pid = job["project"]
    p, choice, now = store.load(pid), _choice(pid), time.time()
    if not _read("token.json", {}).get("refresh_token"):
        raise PostError("No YouTube channel is connected (Settings → YouTube)")
    if _read("quota.json", {}).get("until", 0) > now:
        job["note"] = f"YouTube's daily limit is used up: the rest go up after {_blocked_until()}"
        return
    language = youtube.language_code(p["settings"])
    again = bool((job.get("options") or {}).get("again"))
    d, posted, s = store.project_dir(pid), _posted(pid), _settings()
    wants = {"subtitles": bool(choice["subtitles"]), "playlist": bool(choice["playlist"])}
    more = _more()
    notes, n, extras = [], 0, 0
    if any(wants.values()) and not more:
        notes.append("subtitles and playlists need the wider permission: Settings → YouTube → Connect again")
    items = []
    for it in plan(p, choice):
        rec = posted.get(it["file"])
        upload = not rec or (again and rec.get("stamp") != _stamp(d / it["file"]))
        items.append((it, upload))
    sizes = [(d / it["file"]).stat().st_size if upload else 0 for it, upload in items]
    done_bytes = 0
    try:
        for (it, upload), size in zip(items, sizes):
            rec = posted.get(it["file"])
            if upload:
                def report(fraction, it=it, base=done_bytes, size=size):
                    job["progress"] = min(0.99, (base + fraction * size) / max(1, sum(sizes)))
                    job["message"] = f"Posting to YouTube: {it['title']} ({round(fraction * 100)}%)"
                report(0)
                privacy = choice["privacy"] if choice["privacy"] in ("private", "unlisted", "public") else "private"
                status_ = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
                if choice.get("publish_at") and privacy == "private":
                    at = datetime.fromisoformat(choice["publish_at"]).astimezone(timezone.utc)
                    if at.timestamp() > now:
                        status_["publishAt"] = at.strftime("%Y-%m-%dT%H:%M:%SZ")
                meta = {"snippet": {"title": it["title"], "description": it["description"], "categoryId": s["category"],
                                    "tags": it["tags"], **({"defaultAudioLanguage": language} if language else {})},
                        "status": status_}
                vid = _upload(job, d / it["file"], meta, report)["id"]
                rec = {"video_id": vid, "stamp": _stamp(d / it["file"]), "kind": it["kind"], "title": it["title"],
                       "url": f"https://youtu.be/{vid}",
                       "at": datetime.now().strftime("%d %b %H:%M"), "privacy": privacy}
                _record(pid, it["file"], rec)
                _ready(pid, False)  # (then the library's line says "posted to YouTube")
                store.update(pid, lambda p, at=rec["at"]: p.setdefault("posted", {}).update({"YouTube": at}))
                n += 1
                done_bytes += size
                if it.get("thumbnail"):
                    note = _thumbnail(vid, p)
                    if note:
                        notes.append(note)
            if not more:
                continue
            vid = rec["video_id"]
            if (wants["subtitles"] and not rec.get("subtitles")
                    and it.get("srt") and (d / it["srt"]).is_file()):
                job["message"] = f"Posting to YouTube: the subtitles of {it['title']}"
                try:
                    _subtitles(vid, d / it["srt"], language)
                    rec["subtitles"] = True
                    _record(pid, it["file"], rec)
                    extras += 1
                except QuotaError:
                    raise
                except PostError as e:
                    notes.append(f"subtitles not added: {e}")
            if wants["playlist"]:
                job["message"] = f"Posting to YouTube: adding {it['title']} to the playlist"
                try:
                    playlist = _playlist_for(p, choice)
                    if rec.get("playlist") != playlist:
                        _add_to_playlist(vid, playlist)
                        rec["playlist"] = playlist
                        _record(pid, it["file"], rec)
                        extras += 1
                except QuotaError:
                    raise
                except PostError as e:
                    notes.append(f"not added to the playlist: {e}")
    except QuotaError:
        notes.append(_stop_for_quota(pid))
    else:
        _set_pending(pid, False)  # (everything that was due went up)
    if not n and not extras and not notes:
        job["note"] = "Nothing new to post"
        return
    what = [x for x in (f"posted {n} to YouTube" if n else "",
                        f"{extras} subtitles or playlist additions" if extras else "") if x]
    note = "; ".join(what) or "nothing posted"
    job["note"] = note[:1].upper() + note[1:] + (f" ({'; '.join(notes)})" if notes else "")


def post_shorts(job) -> None:
    """The Shorts tab's job step: post the confirmed Shorts that are due (_queue), each leaving the queue once it's up."""
    pid = job["project"]
    if not _read("token.json", {}).get("refresh_token"):
        raise PostError("No YouTube channel is connected (Settings → YouTube)")
    p, choice, s = store.load(pid), _choice(pid), _settings()
    d, language = store.project_dir(pid), youtube.language_code(p["settings"])
    privacy = choice["shorts_privacy"] or choice["privacy"]
    have = {it["file"]: it for it in shorts(p, choice)}
    due = _due_shorts(pid, time.time())
    n, notes = 0, []

    def leave(file):  # (read again each time: Stop may have emptied it)
        q = _queue(pid)
        if q:
            q["files"] = [f for f in q["files"] if f != file]
            if q["mode"] == "daily":  # one a day, also after days with the app closed
                q["first"] = _next_at(choice["daily_at"], time.time())
            _set_queue(pid, q)
    try:
        for k, file in enumerate(due):
            if file not in _queue(pid).get("files", []):
                continue
            it = have.get(file)
            if not it or (_posted(pid).get(file) or {}).get("stamp") == _stamp(d / file):
                leave(file)  # (not there any more, or up already)
                continue

            def report(fraction, it=it, k=k):
                job["progress"] = min(0.99, (k + fraction) / len(due))
                job["message"] = f"Posting Shorts to YouTube: {k + 1} of {len(due)}, {it['title']} ({round(fraction * 100)}%)"
            report(0)
            meta = {"snippet": {"title": it["title"], "description": it["description"], "categoryId": s["category"],
                                "tags": it["tags"], **({"defaultAudioLanguage": language} if language else {})},
                    "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}}
            stamp = _stamp(d / file)
            vid = _upload(job, d / file, meta, report)["id"]
            rec = {"video_id": vid, "stamp": stamp, "kind": "short", "title": it["title"], "privacy": privacy,
                   "url": f"https://youtube.com/shorts/{vid}", "at": datetime.now().strftime("%d %b %H:%M")}
            _record(pid, file, rec)
            leave(file)
            n += 1
            if choice["playlist"] and choice["playlist_shorts"] and _more():
                try:
                    _add_to_playlist(vid, _playlist_for(p, choice))
                    _record(pid, file, {**rec, "playlist": choice["playlist"]})
                except QuotaError:
                    raise
                except PostError as e:
                    notes.append(f"not added to the playlist: {e}")
    except QuotaError:
        notes.append(_stop_for_quota(None))
    except pipeline.Cancelled:
        _set_queue(pid, None)  # (or it would start again within a minute)
        raise
    except Exception:
        q = _queue(pid)
        if q:
            _set_queue(pid, {**q, "after": time.time() + 3600})
        raise
    left = len(_queue(pid).get("files") or [])
    if left:
        notes.append(f"{left} still to go up")
    job["note"] = f"Posted {n} Short{'s' if n != 1 else ''} to YouTube" + (f" ({'; '.join(dict.fromkeys(notes))})" if notes else "")


# ---- when it posts by itself ---------------------------------------------------------------------------------------

def _ready(pid: str, on: bool) -> None:
    """A video made that waits for its owner's look: Post to YouTube… shows it ready. Nothing uploads by itself —
    posting always goes through the preview's Confirm."""
    with _lock:
        ready = _read("ready.json", {})
        if on:
            ready[pid] = time.time()
        else:
            ready.pop(pid, None)
        _write("ready.json", ready)


def _after_job(job: dict) -> None:
    """When a project's video is made and it asked to be told (when: "auto"): mark it ready — the post dialog
    shows it for review and confirmation. It never uploads by itself."""
    if job["status"] != "done" or "video" not in job["steps"]:
        return
    pid = job["project"]
    if _choice(pid)["when"] == "auto" and _read("token.json", {}).get("refresh_token"):
        _ready(pid, True)


def _look() -> None:
    """Every minute: the confirmed Shorts that are due, and a video's posting that stopped at the daily quota — both
    already confirmed by the member. Nothing else goes up by itself: a video only after its preview's Confirm."""
    _old_schedule()
    if not _read("token.json", {}).get("refresh_token") or _read("quota.json", {}).get("until", 0) > time.time():
        return
    pending, now = _read("pending.json", {}), time.time()
    for pid in sorted(set(pending) | set(_read("shorts.json", {}))):
        try:
            p = store.load(pid)
        except Exception:
            continue
        choice, mine = _choice(pid), _posted(pid)
        step = "post" if pid in pending and any(it["file"] not in mine for it in plan(p, choice)) else None
        if pid in pending and not step:
            _set_pending(pid, False)
        step = step or ("shorts" if _due_shorts(pid, now) else None)
        if not step:
            continue
        job = _plugin.job(pid)
        if job and job["status"] in pipeline.ACTIVE:
            continue
        try:
            _plugin.run(pid, step)
        except Exception as e:
            print("Post to YouTube:", e)


def _old_schedule() -> None:
    """Shorts being posted one a day by a version before 1.5.0 (schedule.json) go on in the queue."""
    old = _read("schedule.json", {})
    if not old:
        return
    for pid in old:
        try:
            p = store.load(pid)
        except Exception:
            continue
        choice, mine = _choice(pid), _posted(pid)
        files = [it["file"] for it in shorts(p, choice) if it["file"] not in mine]
        if choice["shorts"] == "daily" and files and not _queue(pid):
            _set_queue(pid, {"files": files, "mode": "daily", "first": _next_at(choice["daily_at"], time.time())})
    _write("schedule.json", {})


def _set_pending(pid: str, on: bool) -> None:
    """A project whose posting stopped at the daily quota (carried on by _look the next day)."""
    with _lock:
        pending = _read("pending.json", {})
        if on:
            pending[pid] = True
        else:
            pending.pop(pid, None)
        _write("pending.json", pending)


# ---- the plugin's API --------------------------------------------------------------------------------------------------

def setup(plugin):
    global _plugin
    _plugin = plugin
    plugin.step("post", "Posting to YouTube", post)
    plugin.step("shorts", "Posting Shorts to YouTube", post_shorts)
    plugin.on("job_done", _after_job)
    plugin.every(60, _look)
    plugin.packaging_evidence(evidence)

    def safely(fn, *args):
        try:
            return fn(*args)
        except PostError as e:
            raise HTTPException(400, str(e))
        except requests.RequestException as e:
            raise HTTPException(502, f"Google didn't answer: {e}")

    @plugin.router.get("/account")
    def account():
        c, token = _read("client.json", {}), _read("token.json", {})
        return {"client": bool(c.get("client_id") and c.get("client_secret")),
                "client_id": c.get("client_id", "")[:24] + ("…" if len(c.get("client_id", "")) > 24 else ""),
                "channel": (token.get("channel") or {}).get("title") if token.get("refresh_token") else None,
                "connect": {k: _connect[k] for k in ("state", "error")}, "blocked_until": _blocked_until(),
                "server": on_server(),
                "settings": _settings(), "more": _more()}

    @plugin.router.put("/client")
    def set_client(client_id: str = Body(..., embed=True), client_secret: str = Body(..., embed=True)):
        client_id, client_secret = client_id.strip(), client_secret.strip()
        if not client_id.endswith(".apps.googleusercontent.com") or not client_secret:
            raise HTTPException(400, "That isn't a Google OAuth client (its ID ends in .apps.googleusercontent.com)")
        _write("client.json", {"client_id": client_id, "client_secret": client_secret})
        return account()

    @plugin.router.put("/settings")
    def set_settings(settings: dict = Body(..., embed=True)):
        clean = {k: str(settings[k]) for k in DEFAULT_SETTINGS if k in settings}
        _write("settings.json", {**_settings(), **clean})
        return account()

    @plugin.router.post("/connect")
    def connect():
        return safely(start_connect)

    @plugin.router.post("/connect/paste")
    def connect_paste(address: str = Body(..., embed=True)):
        return safely(lambda: paste_answer(address))

    @plugin.router.post("/disconnect")
    def drop():
        disconnect()
        return account()

    @plugin.router.get("/playlists")
    def channel_playlists():
        return {"playlists": safely(playlists)}

    @plugin.router.get("/projects/{pid}")
    def project_status(pid: str):
        try:
            return status(pid)
        except KeyError:
            raise HTTPException(404, "No such project")

    @plugin.router.put("/projects/{pid}")
    def set_choice(pid: str, choice: dict = Body(..., embed=True)):
        store.load(pid)
        clean = {k: choice[k] for k in DEFAULT_CHOICE if k in choice}
        for k, allowed in (("when", ("off", "auto")), ("privacy", ("private", "unlisted", "public")),
                           ("shorts", ("none", "all", "daily")),
                           ("shorts_privacy", ("", "private", "unlisted", "public"))):
            if k in clean and clean[k] not in allowed:
                raise HTTPException(400, f"{k} can't be {clean[k]}")
        if clean.get("daily_at") and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", clean["daily_at"]):
            raise HTTPException(400, "The time for Shorts is hh:mm")
        if "playlist" in clean and not re.fullmatch(r"|new|[\w-]{2,64}", str(clean["playlist"])):
            raise HTTPException(400, "That isn't a playlist")
        for k in ("subtitles", "playlist_shorts"):
            if k in clean:
                clean[k] = bool(clean[k])
        with _lock:
            choices = _read("projects.json", {})
            choices[pid] = {**DEFAULT_CHOICE, **choices.get(pid, {}), **clean}
            _write("projects.json", choices)
        return status(pid)

    @plugin.router.post("/projects/{pid}/preview")
    def preview(pid: str, choice: dict = Body({}, embed=True)):
        """The post as YouTube would take it, for the dialog's preview page: each item's title, description and
        tags exactly as plan() will send them, the thumbnail that goes up, the channel and YouTube's limits.
        Nothing is saved or posted here."""
        p = store.load(pid)
        c = {**DEFAULT_CHOICE, **_choice(pid), **{k: choice[k] for k in DEFAULT_CHOICE if k in choice}}
        items = plan(p, c)
        d = store.project_dir(pid)
        yt = p.get("youtube") or {}
        thumb = yt.get("file") or "output/thumbnail.jpg"  # (the one in use, and the one _thumbnail sends)
        token = _read("token.json", {})
        return {"items": items, "series_desc": (p.get("series_desc") or "").strip(),
                "thumbnail": f"/files/{pid}/{urllib.parse.quote(thumb)}" if (d / thumb).is_file() else None,
                "channel": (token.get("channel") or {}).get("title") if token.get("refresh_token") else None,
                "limits": [youtube.limits(it["title"], it["description"], it["tags"]) for it in items]}

    @plugin.router.get("/projects/{pid}/shorts")
    def project_shorts(pid: str):
        try:
            return shorts_status(pid)
        except KeyError:
            raise HTTPException(404, "No such project")

    @plugin.router.post("/projects/{pid}/shorts/post")
    def post_shorts_now(pid: str, files: list[str] = Body(..., embed=True), mode: str = Body("all", embed=True)):
        """The Shorts tab's Upload: these Shorts are confirmed, to post now or one a day (in place of any waiting)."""
        store.load(pid)
        if not _read("token.json", {}).get("refresh_token"):
            raise HTTPException(400, "Connect your YouTube channel first (Settings → YouTube)")
        if mode not in ("all", "daily"):
            raise HTTPException(400, f"Shorts can't be posted {mode}")
        want = set(files)
        chosen = [it["file"] for it in shorts_status(pid)["items"] if it["file"] in want and it["state"] != "posted"]
        if not chosen:
            raise HTTPException(400, "Tick at least one Short that isn't on YouTube yet")
        job = pipeline.latest_for(pid)
        if job and job["status"] in pipeline.ACTIVE:
            raise HTTPException(409, "A job is already running for this project")
        first = max(_next_at(_choice(pid)["daily_at"], time.time()), _video_at(_choice(pid)))
        _set_queue(pid, {"files": chosen, "mode": mode, "first": first})
        if mode == "all" and not _blocked_until() and not _video_at(_choice(pid)):
            _plugin.run(pid, "shorts")
        return shorts_status(pid)

    @plugin.router.post("/projects/{pid}/shorts/stop")
    def stop_shorts(pid: str):
        """Take the waiting Shorts off the queue (one going up now finishes)."""
        store.load(pid)
        _set_queue(pid, None)
        return shorts_status(pid)

    @plugin.router.post("/projects/{pid}/post")
    def post_now(pid: str, again: bool = Body(False, embed=True)):
        store.load(pid)
        if not _read("token.json", {}).get("refresh_token"):
            raise HTTPException(400, "Connect your YouTube channel first (Settings → YouTube)")
        job = pipeline.latest_for(pid)
        if job and job["status"] in pipeline.ACTIVE:
            raise HTTPException(409, "A job is already running for this project")
        return pipeline.public(pipeline.submit(pid, [f"{plugin.id}.post"], options={"again": again}))
