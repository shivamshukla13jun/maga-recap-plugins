"""Post to YouTube against a stand-in for Google (fake_google.py), on a scratch data folder: the client, connecting
(PKCE, the one-time address), posting when the video is made (title, description with chapters, privacy, pieces, a
dropped piece, an expired sign-in, the thumbnail), Shorts one a day, the daily quota, posting again, subtitles and
playlists with the wider permission, and disconnecting; on a server, the address Google sends the browser to is
pasted. Nothing reaches Google."""
import hashlib
import json
import os
import time
import urllib.parse

import cv2
import numpy as np
import requests

import fake_google
from helpers import App, check, done, until

google = fake_google.start()


def _answers(url: str) -> bool:
    try:
        requests.get(url, timeout=2)
        return True
    except requests.RequestException:
        return False


G = f"http://127.0.0.1:{google.server_address[1]}"
app = App(plugins=["youtube-post"], env={"RECAP_YT_AUTH": f"{G}/auth", "RECAP_YT_TOKEN": f"{G}/token", "RECAP_YT_API": G})
pipeline, plugins, store, DATA = app.pipeline, app.plugins, app.store, app.data
B = f"{app.base}/api/plugins/youtube-post"
yt = app.module("youtube-post")
check("plugin loaded", app.loaded("youtube-post"), plugins.loaded.get("youtube-post"))
opened = []
yt.webbrowser.open = lambda url: opened.append(url) or True  # (the test is the browser)

# ---- a project with a made video: 20 MB (three pieces of 8 MB), chapters, a thumbnail, three Shorts ----
pid = store.create("Give My Regards to Black Jack", {**store.new_project_settings(), "orientation": "portrait", "shorts": 60})["id"]
store.update(pid, lambda p: p["settings"].update(youtube_chapters=True))
d = store.project_dir(pid)
(d / "output" / "shorts").mkdir(parents=True, exist_ok=True)
video = os.urandom(20 << 20)
(d / "output" / "recap.mp4").write_bytes(video)
(d / "output" / "recap - YouTube chapters.txt").write_text("0:00 Ep.01 Night of the Intern\n", encoding="utf-8")
SRT = "1\n00:00:00,000 --> 00:00:03,200\nEijiro Saito starts his first night shift.\n"
(d / "output" / "recap.srt").write_text(SRT, encoding="utf-8", newline="\n")
cv2.imwrite(str(d / "output" / "thumbnail.jpg"), np.full((720, 1280, 3), 120, np.uint8))
for k in (1, 2, 3):
    (d / "output" / "shorts" / f"recap - Short {k:02}.mp4").write_bytes(os.urandom(300_000 + k))
store.update(pid, lambda p: p.update(
    output={"video": "output/recap.mp4", "parts": [{"video": "output/recap.mp4", "srt": "output/recap.srt",
                                                     "chapters": "output/recap - YouTube chapters.txt", "seconds": 673.6}]},
    youtube={"title": "I Made 2x My Salary in ONE Night… Then They Left Me Alone With a Dying Patient | Manga Recap",
             "description": "कहानी " * 900 + "\nChapter list:\n{chapters}\n\n#manhwa #recap",
             "tags": ["Black Jack recap", "#manhwa", "manhwa", *(f"a long tag number {k}" for k in range(60))],
             "file": "output/thumbnail.jpg"}))

# ---- the client and connecting ----
r = requests.post(f"{B}/projects/{pid}/post", json={})
check("posting refused before connecting", r.status_code == 400 and "Connect" in r.json()["detail"], r.text)
r = requests.put(f"{B}/client", json={"client_id": "not-a-client", "client_secret": "x"})
check("a wrong client ID refused", r.status_code == 400, r.text)
r = requests.put(f"{B}/client", json={"client_id": "1234-abc.apps.googleusercontent.com", "client_secret": "GOCSPX-test"})
check("client saved, secret not shown", r.status_code == 200 and r.json()["client"] and "GOCSPX" not in r.text, r.text)
r = requests.post(f"{B}/connect")
url = urllib.parse.urlparse(opened[-1])
q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
check("browser opened on the sign-in page", url.geturl().startswith(f"{G}/auth") and q["code_challenge_method"] == "S256"
      and q["redirect_uri"].startswith("http://127.0.0.1:") and q["access_type"] == "offline"
      and "youtube.upload" in q["scope"], q)
fake_google.SEEN["challenge"] = q["code_challenge"]
page = requests.get(q["redirect_uri"], params={"code": "good-code", "state": "someone-else"}).text
check("an answer for another sign-in is refused", "wasn't for this sign-in" in page, page[-200:])
requests.post(f"{B}/connect")
url = urllib.parse.urlparse(opened[-1])
q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
fake_google.SEEN.update(challenge=q["code_challenge"], scope=q["scope"])  # (Google grants what was asked)
check("only upload and read asked for, at first", "youtube.force-ssl" not in q["scope"], q["scope"])
page = requests.get(q["redirect_uri"], params={"code": "good-code", "state": q["state"]}).text
check("signed in (PKCE checked by Google)", "Connected to Test Channel" in page and fake_google.SEEN["verifier_ok"], page[-200:])
a = requests.get(f"{B}/account").json()
check("channel shown", a["channel"] == "Test Channel" and a["connect"]["state"] == "done", a)
token = json.loads((DATA / "plugin-data" / "youtube-post" / "token.json").read_text())
check("only the token is kept, with a refresh token", token["refresh_token"] == "rt-1", token)

# ---- New project's choice, then the video is made ----
r = requests.put(f"{B}/projects/{pid}", json={"choice": {"when": "auto", "privacy": "unlisted", "shorts": "daily", "daily_at": "18:00"}})
check("choice saved", r.status_code == 200 and r.json()["choice"]["when"] == "auto", r.text)
check("bad choice refused", requests.put(f"{B}/projects/{pid}", json={"choice": {"privacy": "everyone"}}).status_code == 400)
items = r.json()["items"]
check("Publish posts the video only, whatever was chosen for its Shorts", [(i["kind"], i["state"]) for i in items] == [("video", "new")], items)
fake_google.CONFIG.update(fail_piece_once=2, expire_after_pieces=None)
yt._after_job({"status": "done", "steps": ["panels", "video"], "project": pid})  # (as when Make the recap finishes)
check("a made video is marked ready, never posted by itself", not fake_google.SEEN["uploads"]
      and json.loads((DATA / "plugin-data" / "youtube-post" / "ready.json").read_text()).get(pid),
      list((DATA / "plugin-data" / "youtube-post").iterdir()))
check("and the project's status says so", requests.get(f"{B}/projects/{pid}").json()["ready"] is True)
r = requests.post(f"{B}/projects/{pid}/preview", json={"choice": {"privacy": "unlisted"}})
pv = r.json()
check("the preview is the post as YouTube would take it, nothing sent",
      r.status_code == 200 and pv["items"][0]["title"].startswith("I Made 2x My Salary")
      and pv["items"][0]["description"].endswith("corrected or removed.") and pv["thumbnail"]
      and pv["channel"] == "Test Channel" and pv["limits"][0]["title"][1] == 100
      and not fake_google.SEEN["uploads"], r.text[:300])
requests.post(f"{B}/projects/{pid}/post", json={})
check("confirmed: posting job ran", until(lambda: (pipeline.latest_for(pid) or {}).get("status") == "done", 60),
      pipeline.latest_for(pid))
check("the ready flag is cleared once it went up", not json.loads(
    (DATA / "plugin-data" / "youtube-post" / "ready.json").read_text()).get(pid))
job = pipeline.latest_for(pid)
up = fake_google.SEEN["uploads"]
check("one upload: the video", len(up) == 1, len(up))
m = up[0]["meta"]
check("whole and exact, through a dropped piece", up[0]["sha"] == hashlib.sha256(video).hexdigest() and fake_google.SEEN["failed_once"])
check("title, privacy, not for kids", m["snippet"]["title"].startswith("I Made 2x My Salary") and m["status"]["privacyStatus"] == "unlisted"
      and m["status"]["selfDeclaredMadeForKids"] is False, m)
desc = m["snippet"]["description"]
check("a description too long: within 5000 bytes, its hashtags and the copyright note whole at its end",
      len(desc.encode("utf-8")) <= 5000 and desc.startswith("कहानी") and "#manhwa #recap\n\nCopyright notice" in desc
      and desc.endswith("corrected or removed."), desc[-500:])
tags = m["snippet"]["tags"]
check("the project's tags, no # or repeats, within 500 characters", tags[:2] == ["Black Jack recap", "manhwa"]
      and tags.count("manhwa") == 1 and sum(len(t) + 2 * (" " in t) for t in tags) + len(tags) - 1 <= 500, tags)
check("the narration's language said", m["snippet"]["defaultAudioLanguage"] == "hi", m["snippet"])
yt._write("settings.json", {**yt._settings(), "description": "{chapters}"})  # (as 1.2.1 saved it)
store.update(pid, lambda p: p["youtube"].update(description="Doctors.\n\nChapter list:\n{chapters}\n\n#manhwa"))
desc = yt.plan(store.load(pid), yt._choice(pid))[0]["description"]
check("description: the project's, with the chapter times, though 1.2.1's template was saved",
      desc.startswith("Doctors.\n\nChapter list:\n0:00 Ep.01 Night of the Intern\n\n#manhwa\n\nCopyright notice"), desc)

store.update(pid, lambda p: p["settings"].update(youtube_chapters=False))
desc = yt.plan(store.load(pid), yt._choice(pid))[0]["description"]
check("no chapter list when the project wants none", "hapter list" not in desc and "0:00" not in desc
      and desc.startswith("Doctors.\n\n#manhwa"), desc)

# ---- what YouTube's search shows, for Search packaging ----
from recap import seo, youtube  # noqa: E402
market, problem = seo._evidence(store.load(pid))
check("search looked at: fastest first, shared tags and hashtags only", market and market["videos"] == 2 and not problem
      and market["text"].index("Fast Recap") < market["text"].index("Slow Recap")
      and "manhwa recap (2)" in market["text"] and "only fast" not in market["text"] and "#manhwa (2)" in market["text"], market)
n = len(fake_google.SEEN["searches"])
seo._evidence(store.load(pid))
check("three searches, kept for the next time", n == 3 == len(fake_google.SEEN["searches"]), n)
yt._evidence.clear()
fake_google.CONFIG["search_quota"] = True
check("no searches left: said, not raised", seo._evidence(store.load(pid))[0] is None
      and "daily limit" in seo._evidence(store.load(pid))[1] and not yt._blocked_until())
fake_google.CONFIG["search_quota"] = False
(d / "panels").mkdir(exist_ok=True)
cv2.imwrite(str(d / "panels" / "p0001.jpg"), np.full((400, 600, 3), 200, np.uint8))
store.update(pid, lambda p: (p["chapters"] or p["chapters"].append({"id": "c0001", "name": "Chapter 1",
                                                                    "summary": "An intern survives his first night shift."}),
                             p["panels"].append({"id": "p1", "file": "p0001.jpg", "chapter": p["chapters"][0]["id"],
                                                 "narration": "He works his first night shift.", "enabled": True,
                                                 "text": ""})))
sent = []
seo.searches = lambda p: []  # (nothing reaches YouTube)
packed = youtube.suggest(store.load(pid), ask=lambda i, b: sent.append(b) or {
    "title": "T", "alternatives": ["A", "B", "C"], "pictures": [1],
    "marks": [{"kind": "label", "picture": 1, "who": "x", "where": "left", "text": "MC"}],
    "thumbnail_text": "HE WORKS", "description": "D", "tags": ["a b", "a b"],
    "research": {"title": "T2", "concept": "c", "keywords": ["k"], "hashtags": ["#Black Jack", "manhwa"], "notes": ""}})
check("one request answers both: the suggestion and the research", packed["title"] == "T"
      and packed["seo"]["title"] == "T2" and packed["seo"]["market"]["videos"] == 2, packed)
check("the research gets the market, its hashtags before the copyright note",
      "Fast Recap" in sent[0][-1]["text"] and packed["seo"]["description"].startswith("D\n\n#BlackJack #manhwa\n\nCopyright notice")
      and packed["seo"]["tags"] == ["a b"], packed["seo"])
check("thumbnail set", fake_google.SEEN["thumbs"] and fake_google.SEEN["thumbs"][0]["video"] == up[0]["id"])
check("job says so", "Posted 1 to YouTube" in job.get("message", ""), job.get("message"))
st = requests.get(f"{B}/projects/{pid}").json()
check("video posted with its link", st["items"][0]["state"] == "posted" and st["items"][0]["url"] == f"https://youtu.be/{up[0]['id']}", st["items"])
yt._look()
time.sleep(0.5)
check("its Shorts don't go up with it, or by themselves", len(up) == 1 and not yt._queue(pid))

# ---- the Shorts tab: one a day ----
ss = requests.get(f"{B}/projects/{pid}/shorts").json()
names = [i["file"] for i in ss["items"]]
check("the Shorts tab lists them", [i["state"] for i in ss["items"]] == ["new"] * 3 and ss["choice"]["shorts_privacy"] == "unlisted", ss)
check("nothing ticked, or not a Short: refused", all(requests.post(f"{B}/projects/{pid}/shorts/post", json={"files": f}).status_code == 400
      for f in ([], ["output/recap.mp4"], ["../x"])))
r = requests.post(f"{B}/projects/{pid}/shorts/post", json={"files": names, "mode": "daily"})
check("one a day: from the next 18:00, none sent yet", [i["state"] for i in r.json()["items"]] == ["waiting"] * 3
      and r.json()["items"][0]["due"].endswith("18:00") and len(up) == 1, r.text)

# ---- Shorts one a day: the first comes due ----
yt._set_queue(pid, {**yt._queue(pid), "first": time.time() - 3 * 86400})  # (as if 18:00 came, days ago)
fake_google.CONFIG.update(expire_after_pieces=fake_google.SEEN["pieces"])  # (the sign-in runs out on the next piece)
yt._look()
check("first Short posted when due, through an expired sign-in", until(lambda: len(fake_google.SEEN["uploads"]) == 2
      and pipeline.latest_for(pid)["status"] == "done", 30) and fake_google.SEEN["refreshes"] >= 1, len(fake_google.SEEN["uploads"]))
sm = fake_google.SEEN["uploads"][1]["meta"]
check("the Short's title and description", sm["snippet"]["title"].endswith("(Part 1)") and "#Shorts" in sm["snippet"]["description"], sm)
check("a title that only fits without its | Manga Recap: that left out, not cut partway",
      sm["snippet"]["title"] == "I Made 2x My Salary in ONE Night… Then They Left Me Alone With a Dying Patient (Part 1)",
      sm["snippet"]["title"])
long = "They Laughed at His BROKEN Maid… Until She Solo'd An Entire SSS-Rank GUILD and Then the Whole Kingdom Bowed"
check("a long title without one: cut after a whole word", yt._fit(long, " (Part 2)")
      == "They Laughed at His BROKEN Maid… Until She Solo'd An Entire SSS-Rank GUILD and Then the… (Part 2)",
      yt._fit(long, " (Part 2)"))
yt._look()
time.sleep(1)
check("the second waits for its day, even after days closed", len(fake_google.SEEN["uploads"]) == 2 and yt._queue(pid)["files"] == names[1:]
      and yt._queue(pid)["first"] > time.time(), yt._queue(pid))
r = requests.post(f"{B}/projects/{pid}/shorts/stop").json()
check("stopped: none waiting", r["waiting"] == 0 and [i["state"] for i in r["items"]] == ["posted", "new", "new"], r)

# ---- the daily quota ----
fake_google.CONFIG["quota"] = True
requests.put(f"{B}/projects/{pid}", json={"choice": {"shorts_title": "Night Shift", "shorts_privacy": "private"}})
requests.post(f"{B}/projects/{pid}/shorts/post", json={"files": names})  # (all: the one that's up isn't sent again)
until(lambda: pipeline.latest_for(pid)["status"] == "done", 30)
qfile = DATA / "plugin-data" / "youtube-post" / "quota.json"
check("quota used up: stops, says when it carries on", qfile.exists() and "daily limit" in pipeline.latest_for(pid)["message"]
      and yt._queue(pid)["files"] == names[1:] and not yt._read("pending.json", {}), pipeline.latest_for(pid)["message"])
before = pipeline.latest_for(pid)["id"]
yt._look()
time.sleep(1)
check("nothing tried while the quota is used up", pipeline.latest_for(pid)["id"] == before)
fake_google.CONFIG["quota"] = False
qfile.unlink()  # (the next day)
yt._look()
check("the rest go up the next day", until(lambda: len(fake_google.SEEN["uploads"]) == 4 and pipeline.latest_for(pid)["status"] == "done", 30),
      len(fake_google.SEEN["uploads"]))
sm = fake_google.SEEN["uploads"][-1]["meta"]
check("with the Shorts' own title and visibility", sm["snippet"]["title"] == "Night Shift (Part 3)" and sm["status"]["privacyStatus"] == "private", sm)
check("nothing waiting after", not yt._queue(pid))
yt._set_queue(pid, {"files": names, "mode": "all", "first": 0})
held, yt._posted = yt._posted, lambda p_: {}
real, yt._upload = yt._upload, lambda *a: (_ for _ in ()).throw(pipeline.Cancelled())
try:
    yt.post_shorts({"project": pid})
except pipeline.Cancelled:
    pass
check("cancelled: it doesn't start again by itself", not yt._queue(pid))
yt._set_queue(pid, {"files": names, "mode": "all", "first": 0})
yt._upload = lambda *a: (_ for _ in ()).throw(yt.PostError("no"))
try:
    yt.post_shorts({"project": pid})
except yt.PostError:
    pass
check("failed: kept, and tried again later, not every minute", yt._queue(pid)["files"] == names and not yt._due_shorts(pid, time.time())
      and yt._due_shorts(pid, time.time() + 3700) == names)
yt._posted, yt._upload = held, real
yt._set_queue(pid, None)
yt._record(pid, names[2], {**yt._posted(pid)[names[2]], "stamp": [0, 0]})
only = yt._read("posted.json", {})
yt._write("posted.json", {pid: {k: v for k, v in only[pid].items() if k != names[1]}})
yt._write("schedule.json", {pid: 1})
yt._old_schedule()
check("one a day begun by an older version goes on", yt._queue(pid)["files"] == [names[1]] and not yt._read("schedule.json", {}), yt._queue(pid))
yt._set_queue(pid, None)
yt._write("posted.json", only)
check("one made again since says so", [i["state"] for i in requests.get(f"{B}/projects/{pid}/shorts").json()["items"]][2] == "changed")

# ---- posting again, the thumbnail refused, landscape ----
r = requests.post(f"{B}/projects/{pid}/post", json={})
until(lambda: pipeline.latest_for(pid)["status"] == "done", 20)
check("nothing posted twice", len(fake_google.SEEN["uploads"]) == 4 and "Nothing new" in pipeline.latest_for(pid)["message"],
      pipeline.latest_for(pid)["message"])
time.sleep(1.1)
(d / "output" / "recap.mp4").write_bytes(video[: 9 << 20])  # (the video made again)
st = requests.get(f"{B}/projects/{pid}").json()
check("made again since it was posted", st["items"][0]["state"] == "changed", st["items"][0])
fake_google.CONFIG["thumb_forbidden"] = True
requests.post(f"{B}/projects/{pid}/post", json={"again": True})
until(lambda: pipeline.latest_for(pid)["status"] == "done", 30)
check("posted again when asked; a refused thumbnail is a note", len(fake_google.SEEN["uploads"]) == 5
      and "thumbnail not set" in pipeline.latest_for(pid)["message"], pipeline.latest_for(pid)["message"])
store.update(pid, lambda p: (p["settings"].update(orientation="landscape"), p["output"].update(shorts=["output/shorts/recap - Short 01.mp4"])))
ss = requests.get(f"{B}/projects/{pid}/shorts").json()
check("landscape Shorts aren't posted", not ss["items"] and ss["landscape"], ss)
store.update(pid, lambda p: p["output"].update(shorts_portrait=True))
ss = requests.get(f"{B}/projects/{pid}/shorts").json()
check("a landscape video's portrait Shorts are", len(ss["items"]) == 3 and not ss["landscape"], ss)
yt._after_job({"status": "error", "steps": ["video"], "project": pid})
time.sleep(0.5)
check("a failed render posts nothing", pipeline.latest_for(pid)["status"] == "done" and len(fake_google.SEEN["uploads"]) == 5)

# ---- subtitles and playlists ----
store.update(pid, lambda p: p["settings"].update(orientation="portrait"))
r = requests.put(f"{B}/projects/{pid}", json={"choice": {"subtitles": True, "playlist": "new", "playlist_shorts": True}})
check("subtitles and playlist chosen", r.status_code == 200 and r.json()["choice"]["playlist"] == "new", r.text)
check("a bad playlist refused", requests.put(f"{B}/projects/{pid}", json={"choice": {"playlist": "../x"}}).status_code == 400)
requests.post(f"{B}/projects/{pid}/post", json={})
until(lambda: pipeline.latest_for(pid)["status"] == "done", 20)
msg = pipeline.latest_for(pid)["message"]
check("without the wider permission: says so, adds nothing", "wider permission" in msg and not fake_google.SEEN["captions"]
      and not fake_google.SEEN["playlist_items"], msg)
a = requests.put(f"{B}/settings", json={"settings": {"more": "yes"}}).json()
check("switched on, not granted yet", a["settings"]["more"] == "yes" and a["more"] is False, a)
requests.post(f"{B}/connect")
url = urllib.parse.urlparse(opened[-1])
q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
check("connecting again asks for it too", "youtube.force-ssl" in q["scope"] and q["include_granted_scopes"] == "true", q["scope"])
fake_google.SEEN.update(challenge=q["code_challenge"], scope=q["scope"])
requests.get(q["redirect_uri"], params={"code": "good-code", "state": q["state"]})
check("granted", requests.get(f"{B}/account").json()["more"] is True)
lists = requests.get(f"{B}/playlists").json()["playlists"]
check("the channel's playlists listed", lists == [{"id": "PL-old", "title": "Old stuff"}], lists)
requests.post(f"{B}/projects/{pid}/post", json={})
until(lambda: pipeline.latest_for(pid)["status"] == "done", 30)
msg = pipeline.latest_for(pid)["message"]
video_id = fake_google.SEEN["uploads"][-1]["id"]
caps = fake_google.SEEN["captions"]
check("subtitles uploaded for the posted video, word for word", len(caps) == 1 and caps[0]["meta"]["snippet"]["videoId"] == video_id
      and caps[0]["meta"]["snippet"]["language"] == "hi" and caps[0]["srt"] == SRT.strip("\n"), caps)
made = fake_google.SEEN.get("playlists_made") or []
check("a playlist named after the series, made once", len(made) == 1 and made[0]["snippet"]["title"] == "Give My Regards to Black Jack", made)
items = fake_google.SEEN["playlist_items"]
check("the video added to it", items == [(made[0]["id"], video_id)], items)
check("no new uploads for that", len(fake_google.SEEN["uploads"]) == 5)
st = requests.get(f"{B}/projects/{pid}").json()
check("each one says so", st["items"][0]["subtitles"] and all(i["playlist"] for i in st["items"]) and st["choice"]["playlist"] == made[0]["id"],
      st["items"])
requests.post(f"{B}/projects/{pid}/post", json={})
until(lambda: pipeline.latest_for(pid)["status"] == "done", 20)
check("nothing done twice", len(fake_google.SEEN["captions"]) == 1 and len(fake_google.SEEN["playlist_items"]) == 1
      and "Nothing new" in pipeline.latest_for(pid)["message"], pipeline.latest_for(pid)["message"])
requests.post(f"{B}/projects/{pid}/shorts/post", json={"files": [names[2]]})
until(lambda: pipeline.latest_for(pid)["status"] == "done" and not yt._queue(pid), 30)
check("one ticked Short: sent again as it was made again, and in the playlist", len(fake_google.SEEN["uploads"]) == 6
      and fake_google.SEEN["playlist_items"][-1] == (made[0]["id"], fake_google.SEEN["uploads"][-1]["id"]), pipeline.latest_for(pid)["message"])

# ---- the Shorts' description: the full recap's link, the subscribe line, their tags as hashtags ----
requests.put(f"{B}/projects/{pid}", json={"choice": {"shorts_tags": "manga recap, black jack, action scenes"}})
items = yt.shorts(store.load(pid), yt._choice(pid))
desc = items[0]["description"]
check("it links the full recap and asks for the subscription",
      "Watch the full recap: https://youtu.be/" in desc and "Subscribe for the next part!" in desc, desc)
check("the tags as hashtags in the description, and whole in the upload's tags",
      "#Shorts #mangarecap #blackjack #actionscenes" in desc
      and items[0]["tags"][:3] == ["manga recap", "black jack", "action scenes"], (desc, items[0]["tags"]))
held2, yt._posted = yt._posted, lambda p_: {}
desc2 = yt.shorts(store.load(pid), yt._choice(pid))[0]["description"]
check("before the video is up, its line is left out", "Watch the full recap" not in desc2 and "Subscribe" in desc2, desc2)
yt._posted = held2
saved = yt._read("settings.json", {})
yt._write("settings.json", {**saved, "shorts_description": "{title}\n\n#Shorts"})
check("a 1.4 template moves on to the one with the link", "Subscribe" in yt._settings()["shorts_description"])
yt._write("settings.json", saved)

# ---- a video scheduled for later: the Shorts wait until it's public ----
from datetime import datetime, timedelta
for n in names:
    (d / n).write_bytes(os.urandom(320_000))  # (the Shorts made again, so they're not as posted)
future = (datetime.now() + timedelta(hours=5)).isoformat()
requests.put(f"{B}/projects/{pid}", json={"choice": {"publish_at": future}})
before = len(fake_google.SEEN["uploads"])
job_before = pipeline.latest_for(pid)["id"]
r = requests.post(f"{B}/projects/{pid}/shorts/post", json={"files": names})
assert r.status_code == 200, r.text
time.sleep(0.5)
check("all, with the video scheduled: queued, not started", yt._queue(pid)["files"] == names and pipeline.latest_for(pid)["id"] == job_before)
yt._look()
time.sleep(0.5)
check("and the minute's look doesn't start it either", len(fake_google.SEEN["uploads"]) == before and not yt._due_shorts(pid, time.time()))
ss = requests.get(f"{B}/projects/{pid}/shorts").json()
check("the window says when the video goes public", ss["video_at"] and ss["waiting"] == 3, ss.get("video_at"))
requests.put(f"{B}/projects/{pid}", json={"choice": {"publish_at": (datetime.now() - timedelta(hours=1)).isoformat()}})
check("once that time has passed, they're due", yt._due_shorts(pid, time.time()) == names)
requests.post(f"{B}/projects/{pid}/shorts/stop")
requests.put(f"{B}/projects/{pid}", json={"choice": {"publish_at": ""}})

# ---- disconnecting ----
a = requests.post(f"{B}/disconnect").json()
check("disconnected and access taken back", a["channel"] is None and "rt-1" in fake_google.SEEN["revoked"], a)

# ---- a Google account with no YouTube channel (YouTube: 401 Unauthorized, youtubeSignupRequired) ----
fake_google.CONFIG["no_channel"] = True
requests.post(f"{B}/connect")
url = urllib.parse.urlparse(opened[-1])
q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
fake_google.SEEN.update(challenge=q["code_challenge"], scope=q["scope"])
page = requests.get(q["redirect_uri"], params={"code": "good-code", "state": q["state"]}).text
check("no channel: said in plain words", "Unauthorized. That Google account has no YouTube channel" in page
      and "Brand Account" in page, page[-300:])
a = requests.get(f"{B}/account").json()
check("no channel: not connected, and no sign-in kept", a["channel"] is None and a["connect"]["state"] == "error"
      and not (DATA / "plugin-data" / "youtube-post" / "token.json").exists(), a)
fake_google.CONFIG.update(no_channel=False, api_off=True)
requests.post(f"{B}/connect")
url = urllib.parse.urlparse(opened[-1])
q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
fake_google.SEEN.update(challenge=q["code_challenge"], scope=q["scope"])
page = requests.get(q["redirect_uri"], params={"code": "good-code", "state": q["state"]}).text
check("the API not turned on: said what to turn on", "Turn on the YouTube Data API v3" in page, page[-300:])
fake_google.CONFIG["api_off"] = False

# ---- on a server: the page opens Google's sign-in, and the address the browser couldn't open is pasted ----
yt.on_server = lambda: True
before = len(opened)
r = requests.post(f"{B}/connect").json()
check("on a server: the page opens the sign-in, not the server's own browser", r.get("server") is True
      and r["url"].startswith(f"{G}/auth") and len(opened) == before, r)
q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(r["url"]).query).items()}
fake_google.SEEN.update(challenge=q["code_challenge"], scope=q["scope"])
check("... the account says so while it waits", requests.get(f"{B}/account").json()["server"] is True)
r = requests.post(f"{B}/connect/paste", json={"address": "https://example.com/somewhere"})
check("... an address that isn't Google's answer: said", r.status_code == 400 and "127.0.0.1" in r.json()["detail"], r.text)
r = requests.post(f"{B}/connect/paste", json={"address": f"{q['redirect_uri']}?state=someone-else&code=good-code"})
check("... nor one for another sign-in", r.status_code == 400 and "wasn't for this sign-in" in r.json()["detail"], r.text)
r = requests.post(f"{B}/connect/paste", json={"address": f"{q['redirect_uri']}?state={q['state']}&code=good-code&scope=x"})
a = requests.get(f"{B}/account").json()
check("... the right one pasted: connected", r.ok and a["channel"] == "Test Channel" and a["connect"]["state"] == "done",
      (r.text, a))
check("... and the one-time address closed", until(lambda: not _answers(q["redirect_uri"]), 10))
done()
