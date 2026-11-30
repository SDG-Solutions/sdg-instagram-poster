"""Tests against a fake Instagram API running on localhost. Run: python -m unittest -v"""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import poster  # noqa: E402

TOKEN = "SECRET-TOKEN-abc123"


class Fake:
    calls = []
    status_sequence = ["IN_PROGRESS", "FINISHED"]
    fail_create = False
    video_type = "video/mp4"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj, ctype="application/json"):
        body = json.dumps(obj).encode() if not isinstance(obj, bytes) else obj
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        if self.path.startswith("/site/"):
            return self._send(200, b"x", Fake.video_type)
        self._send(404, b"", "text/plain")

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        Fake.calls.append(("GET", u.path, q))
        if q.get("access_token") != TOKEN:
            return self._send(400, {"error": {"message": "Invalid OAuth access token", "code": 190}})
        if u.path == "/v26.0/17841":
            return self._send(200, {"username": "sdgsolutions.au", "id": "17841"})
        if u.path == "/v26.0/me":
            return self._send(200, {"user_id": "17841", "username": "sdgsolutions.au"})
        if u.path == "/v26.0/c1":
            st = Fake.status_sequence.pop(0) if len(Fake.status_sequence) > 1 else Fake.status_sequence[0]
            return self._send(200, {"status_code": st, "status": "Error: bad video" if st == "ERROR" else ""})
        if u.path == "/v26.0/m1":
            return self._send(200, {"permalink": "https://www.instagram.com/reel/ABC/"})
        if u.path == "/refresh_access_token":
            return self._send(200, {"access_token": "NEW-TOKEN", "expires_in": 5184000})
        if u.path == "/v26.0/17841/content_publishing_limit":
            return self._send(200, {"data": [{"quota_usage": 0}]})
        self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        q = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
        Fake.calls.append(("POST", self.path, q))
        if q.get("access_token") != TOKEN:
            return self._send(400, {"error": {"message": "Invalid OAuth access token", "code": 190}})
        if self.path == "/v26.0/17841/media":
            if Fake.fail_create:
                return self._send(400, {"error": {"message": "Media upload failed", "code": 9004, "error_subcode": 2207052}})
            return self._send(200, {"id": "c1"})
        if self.path == "/v26.0/17841/media_publish":
            return self._send(200, {"id": "m1"})
        self._send(404, {"error": {"message": "not found"}})


class PosterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        Fake.calls = []
        Fake.status_sequence = ["IN_PROGRESS", "FINISHED"]
        Fake.fail_create = False
        Fake.video_type = "video/mp4"
        self.dir = tempfile.mkdtemp()
        self.sched = os.path.join(self.dir, "schedule.json")
        self.state = os.path.join(self.dir, "state", "posted.json")
        now = datetime.now(timezone(timedelta(hours=11)))
        posts = [
            {"id": "a", "video": "a.mp4", "caption": "first #one", "publish_at": (now - timedelta(hours=2)).isoformat()},
            {"id": "b", "video": "b.mp4", "caption": "second", "publish_at": (now - timedelta(hours=1)).isoformat()},
            {"id": "c", "video": "c.mp4", "caption": "later", "publish_at": (now + timedelta(days=1)).isoformat()},
        ]
        with open(self.sched, "w") as f:
            json.dump({"defaults": {"share_to_feed": True, "thumb_offset_ms": 2400}, "posts": posts}, f)
        poster.SCHEDULE_PATH = self.sched
        poster.STATE_PATH = self.state
        self._fn_defaults = (poster.load_schedule.__defaults__, poster.load_state.__defaults__, poster.save_state.__defaults__)
        poster.load_schedule.__defaults__ = (self.sched,)
        poster.load_state.__defaults__ = (self.state,)
        poster.save_state.__defaults__ = (self.state,)
        os.environ.update({"IG_API_HOST": self.base, "IG_API_VERSION": "v26.0", "IG_ACCESS_TOKEN": TOKEN,
                           "PAGES_BASE_URL": self.base + "/site", "POLL_SECONDS": "0", "POLL_TRIES": "5"})

    def tearDown(self):
        (poster.load_schedule.__defaults__, poster.load_state.__defaults__, poster.save_state.__defaults__) = self._fn_defaults
        shutil.rmtree(self.dir)

    def read_state(self):
        with open(self.state) as f:
            return json.load(f)

    def test_posts_oldest_due_one_per_run(self):
        self.assertEqual(poster.main(["post"]), 0)
        st = self.read_state()
        self.assertEqual(st["a"]["status"], "published")
        self.assertEqual(st["a"]["permalink"], "https://www.instagram.com/reel/ABC/")
        self.assertNotIn("b", st)
        create = [c for c in Fake.calls if c[1] == "/v26.0/17841/media"][0][2]
        self.assertEqual(create["media_type"], "REELS")
        self.assertEqual(create["video_url"], self.base + "/site/a.mp4")
        self.assertEqual(create["caption"], "first #one")
        self.assertEqual(create["share_to_feed"], "true")
        self.assertEqual(create["thumb_offset"], "2400")

    def test_second_run_posts_next_and_never_repeats(self):
        poster.main(["post"])
        Fake.status_sequence = ["FINISHED"]
        poster.main(["post"])
        st = self.read_state()
        self.assertEqual(st["b"]["status"], "published")
        Fake.calls = []
        self.assertEqual(poster.main(["post"]), 0)  # c is in the future
        self.assertFalse([c for c in Fake.calls if c[0] == "POST"])

    def test_dry_run_makes_no_calls(self):
        self.assertEqual(poster.main(["post", "--dry-run", "--max", "5"]), 0)
        self.assertEqual(Fake.calls, [])
        self.assertFalse(os.path.exists(self.state))

    def test_processing_error_recorded_and_retried_then_given_up(self):
        Fake.status_sequence = ["ERROR"]
        for attempt in range(1, 4):
            self.assertEqual(poster.main(["post"]), 1)
            self.assertEqual(self.read_state()["a"]["attempts"], attempt)
        # after 3 failures 'a' is skipped and 'b' is tried
        Fake.status_sequence = ["FINISHED"]
        self.assertEqual(poster.main(["post"]), 0)
        st = self.read_state()
        self.assertEqual(st["a"]["status"], "failed")
        self.assertEqual(st["b"]["status"], "published")

    def test_api_error_message_has_no_token(self):
        Fake.fail_create = True
        self.assertEqual(poster.main(["post"]), 1)
        err = self.read_state()["a"]["error"]
        self.assertIn("Media upload failed", err)
        self.assertNotIn(TOKEN, err)

    def test_bad_token_error_is_redacted(self):
        os.environ["IG_ACCESS_TOKEN"] = "WRONG-TOKEN-zzz"
        with self.assertRaises(poster.ApiError) as cm:
            poster.main(["post"])
        self.assertNotIn("WRONG-TOKEN-zzz", str(cm.exception))
        self.assertIn("Invalid OAuth", str(cm.exception))

    def test_video_served_with_wrong_type_is_caught_before_upload(self):
        Fake.video_type = "text/html"
        self.assertEqual(poster.main(["post"]), 1)
        self.assertFalse([c for c in Fake.calls if c[1].endswith("/media")])

    def test_refresh_token_writes_file_not_stdout(self):
        out = os.path.join(self.dir, "tok")
        self.assertEqual(poster.main(["refresh-token", "--out", out]), 0)
        with open(out) as f:
            self.assertEqual(f.read(), "NEW-TOKEN")
        self.assertEqual(oct(os.stat(out).st_mode & 0o777), "0o600")

    def test_schedule_requires_timezone(self):
        with open(self.sched, "w") as f:
            json.dump({"posts": [{"id": "x", "video": "x.mp4", "caption": "c", "publish_at": "2026-12-01T19:30:00"}]}, f)
        with self.assertRaises(ValueError):
            poster.load_schedule(self.sched)

    def test_real_schedule_is_valid(self):
        real = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schedule.json")
        _, posts = poster.load_schedule(real)
        self.assertEqual(len(posts), 10)
        vids = os.path.join(os.path.dirname(real), "videos")
        for p in posts:
            self.assertTrue(os.path.exists(os.path.join(vids, p["video"])), p["video"])

    def test_system_user_token_uses_ig_user_id(self):
        os.environ["IG_USER_ID"] = "17841"
        try:
            self.assertEqual(poster.main(["post"]), 0)
            self.assertFalse([c for c in Fake.calls if c[1] == "/v26.0/me"])
            self.assertEqual(self.read_state()["a"]["status"], "published")
            out = os.path.join(self.dir, "tok")
            self.assertEqual(poster.main(["refresh-token", "--out", out]), 0)
            self.assertFalse(os.path.exists(out))
        finally:
            os.environ.pop("IG_USER_ID")

    def test_default_host_switches_with_user_id(self):
        os.environ.pop("IG_API_HOST")
        seen = []
        orig = poster.urllib.request.urlopen
        def fake(req, timeout=0):
            seen.append(req.full_url)
            raise poster.urllib.error.URLError("stop")
        poster.urllib.request.urlopen = fake
        try:
            with self.assertRaises(poster.ApiError):
                poster.api("GET", "me", token=TOKEN)
            os.environ["IG_USER_ID"] = "17841"
            with self.assertRaises(poster.ApiError):
                poster.api("GET", "17841", token=TOKEN)
        finally:
            poster.urllib.request.urlopen = orig
            os.environ.pop("IG_USER_ID", None)
            os.environ["IG_API_HOST"] = self.base
        self.assertTrue(seen[0].startswith("https://graph.instagram.com/"))
        self.assertTrue(seen[1].startswith("https://graph.facebook.com/"))

    def test_pages_url_from_github_repository(self):
        os.environ.pop("PAGES_BASE_URL")
        os.environ["GITHUB_REPOSITORY"] = "SomeOwner/sdg-instagram-poster"
        try:
            self.assertEqual(poster.base_url(), "https://someowner.github.io/sdg-instagram-poster")
        finally:
            os.environ.pop("GITHUB_REPOSITORY")


if __name__ == "__main__":
    unittest.main()
