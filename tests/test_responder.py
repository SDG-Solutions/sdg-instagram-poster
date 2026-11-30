"""Tests for the comment agent against fake Instagram, Claude and GitHub APIs."""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import poster  # noqa: E402
import responder  # noqa: E402

TOKEN = "IG-TOKEN-xyz"


class W:
    calls = []
    comments = []
    claude_reply = {"category": "question", "reply": "Cheers! It's $19, link in bio."}
    issue_no = 0


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return self.rfile.read(n).decode()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        W.calls.append(("GET", u.path, q))
        if u.path == "/v26.0/17841":
            return self._send({"username": "sdgsolutions.au"})
        if u.path == "/v26.0/m1/comments":
            return self._send({"data": W.comments})
        self._send({"error": {"message": "nope"}}, 404)

    def do_POST(self):
        body = self._body()
        W.calls.append(("POST", self.path, body))
        if self.path == "/claude":
            return self._send({"content": [{"type": "text", "text": json.dumps(W.claude_reply)}]})
        if self.path == "/gh/repos/o/r/issues":
            W.issue_no += 1
            return self._send({"number": W.issue_no})
        if self.path.startswith("/gh/repos/o/r/issues/") and self.path.endswith("/comments"):
            return self._send({"id": 1})
        if self.path.startswith("/v26.0/") and self.path.endswith("/replies"):
            q = dict(urllib.parse.parse_qsl(body))
            if q.get("access_token") != TOKEN:
                return self._send({"error": {"message": "bad token"}}, 400)
            return self._send({"id": "r9"})
        self._send({"error": {"message": "nope"}}, 404)

    def do_PATCH(self):
        W.calls.append(("PATCH", self.path, self._body()))
        self._send({})


class ResponderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        W.calls, W.issue_no = [], 0
        W.claude_reply = {"category": "question", "reply": "Cheers! It's $19, link in bio."}
        W.comments = [
            {"id": "c1", "text": "how much is it?", "username": "sparky_dave", "replies": {"data": []}},
            {"id": "c2", "text": "thanks!", "username": "sdgsolutions.au"},
            {"id": "c3", "text": "nice", "username": "chippy", "replies": {"data": [{"username": "sdgsolutions.au"}]}},
        ]
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "state"))
        posted = os.path.join(self.dir, "state", "posted.json")
        with open(posted, "w") as f:
            json.dump({"01": {"status": "published", "media_id": "m1", "permalink": "https://ig/r/1",
                              "published_at": datetime.now(timezone.utc).isoformat()}}, f)
        sched = os.path.join(self.dir, "schedule.json")
        with open(sched, "w") as f:
            json.dump({"posts": [{"id": "01", "video": "a.mp4", "caption": "cap", "publish_at": "2026-11-30T14:50:00+11:00"}]}, f)
        self._saved = (poster.load_state.__defaults__, poster.load_schedule.__defaults__, responder.COMMENTS_PATH)
        poster.load_state.__defaults__ = (posted,)
        poster.load_schedule.__defaults__ = (sched,)
        responder.COMMENTS_PATH = os.path.join(self.dir, "state", "comments.json")
        os.environ.update({"IG_ACCESS_TOKEN": TOKEN, "IG_USER_ID": "17841", "IG_API_HOST": self.base,
                           "IG_API_VERSION": "v26.0", "ANTHROPIC_API_KEY": "k", "ANTHROPIC_API_URL": self.base + "/claude",
                           "GITHUB_API_URL": self.base + "/gh", "GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "g"})

    def tearDown(self):
        poster.load_state.__defaults__, poster.load_schedule.__defaults__, responder.COMMENTS_PATH = self._saved
        shutil.rmtree(self.dir)
        for k in ("GITHUB_REPOSITORY", "IG_USER_ID", "ISSUE_BODY", "ISSUE_NUMBER", "COMMAND_TEXT"):
            os.environ.pop(k, None)

    def state(self):
        with open(responder.COMMENTS_PATH) as f:
            return json.load(f)

    def issues(self):
        return [json.loads(c[2]) for c in W.calls if c[0] == "POST" and c[1] == "/gh/repos/o/r/issues"]

    def test_scan_drafts_only_new_comments_from_others(self):
        self.assertEqual(responder.cmd_scan(), 0)
        iss = self.issues()
        self.assertEqual(len(iss), 1)  # c2 is ours, c3 already answered
        self.assertIn("sparky_dave", iss[0]["title"])
        self.assertIn("Cheers! It's $19, link in bio.", iss[0]["body"])
        self.assertEqual(iss[0]["labels"], ["comment-reply"])
        self.assertEqual(self.state()["c1"]["status"], "drafted")
        # running again does not open a duplicate
        responder.cmd_scan()
        self.assertEqual(len(self.issues()), 1)

    def test_complaint_gets_no_draft_and_needs_you_label(self):
        W.claude_reply = {"category": "complaint", "reply": "Sorry about that!"}
        responder.cmd_scan()
        iss = self.issues()[0]
        self.assertIn("needs-you", iss["labels"])
        self.assertIn("Needs you", iss["body"])
        meta = json.loads(responder.META_RE.search(iss["body"]).group(1))
        self.assertEqual(meta["draft"], "")

    def test_spam_is_ignored_without_issue(self):
        W.claude_reply = {"category": "spam", "reply": "x"}
        responder.cmd_scan()
        self.assertEqual(self.issues(), [])
        self.assertEqual(self.state()["c1"]["status"], "spam")

    def test_links_are_stripped_from_drafts(self):
        W.claude_reply = {"category": "buying", "reply": "Grab it at https://payhip.com/x today"}
        responder.cmd_scan()
        self.assertIn("Grab it at link in bio today", self.issues()[0]["body"])

    def _issue_env(self, command):
        responder.cmd_scan()
        os.environ.update({"ISSUE_BODY": self.issues()[0]["body"], "ISSUE_NUMBER": "1", "COMMAND_TEXT": command})

    def test_approve_posts_the_draft_and_closes_issue(self):
        self._issue_env("/approve")
        self.assertEqual(responder.cmd_act(), 0)
        post = [c for c in W.calls if c[1] == "/v26.0/c1/replies"][0]
        self.assertEqual(dict(urllib.parse.parse_qsl(post[2]))["message"], "Cheers! It's $19, link in bio.")
        self.assertTrue([c for c in W.calls if c[0] == "PATCH" and "closed" in c[2]])
        self.assertEqual(self.state()["c1"]["status"], "replied")
        # a second /approve does not post twice
        W.calls = []
        responder.cmd_act()
        self.assertFalse([c for c in W.calls if c[1].endswith("/replies")])

    def test_reply_posts_your_own_words(self):
        self._issue_env("/reply Good on ya mate")
        responder.cmd_act()
        post = [c for c in W.calls if c[1] == "/v26.0/c1/replies"][0]
        self.assertEqual(dict(urllib.parse.parse_qsl(post[2]))["message"], "Good on ya mate")

    def test_skip_posts_nothing(self):
        self._issue_env("/skip")
        responder.cmd_act()
        self.assertFalse([c for c in W.calls if c[1].endswith("/replies")])
        self.assertEqual(self.state()["c1"]["status"], "skipped")

    def test_replied_in_app_closes_issue(self):
        responder.cmd_scan()
        W.comments[0]["replies"] = {"data": [{"username": "sdgsolutions.au"}]}
        W.calls = []
        responder.cmd_scan()
        self.assertTrue([c for c in W.calls if c[0] == "PATCH"])
        self.assertEqual(self.state()["c1"]["status"], "replied_elsewhere")


if __name__ == "__main__":
    unittest.main()
