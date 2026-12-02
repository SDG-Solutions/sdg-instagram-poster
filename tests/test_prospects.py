"""Tests for the prospect list against fake Claude and Telegram APIs."""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import prospects  # noqa: E402


class F:
    claude_text = ""
    pause_first = False
    claude_calls = []
    sent = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode() or "{}")
        if self.path == "/claude":
            F.claude_calls.append(body)
            if F.pause_first and len(F.claude_calls) == 1:
                return self._send({"stop_reason": "pause_turn", "content": [{"type": "server_tool_use", "id": "x"}]})
            return self._send({"stop_reason": "end_turn", "content": [
                {"type": "web_search_tool_result", "content": []},
                {"type": "text", "text": F.claude_text}]})
        if self.path.startswith("/tg/botBOT/sendMessage"):
            F.sent.append(body)
            return self._send({"ok": True, "result": {"message_id": 1}})
        self._send({"ok": True, "result": True})


def claude_json(items):
    return "Here you go:\n" + json.dumps({"prospects": items})


class ProspectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        F.claude_calls, F.sent, F.pause_first = [], [], False
        self.dir = tempfile.mkdtemp()
        self._paths = (prospects.CONFIG_PATH, prospects.STATE_PATH)
        prospects.CONFIG_PATH = os.path.join(self.dir, "prospects.json")
        prospects.STATE_PATH = os.path.join(self.dir, "state", "prospects.json")
        with open(prospects.CONFIG_PATH, "w") as f:
            json.dump({"per_day": 3, "trades_per_day": 2, "trades": ["plumber", "electrician", "tiler"],
                       "areas": ["Sutherland Shire", "St George"]}, f)
        os.environ.update({"ANTHROPIC_API_KEY": "k", "ANTHROPIC_API_URL": self.base + "/claude",
                           "TELEGRAM_BOT_TOKEN": "BOT", "TELEGRAM_CHAT_ID": "555", "TELEGRAM_API_URL": self.base + "/tg"})

    def tearDown(self):
        prospects.CONFIG_PATH, prospects.STATE_PATH = self._paths
        shutil.rmtree(self.dir)
        for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_API_URL"):
            os.environ.pop(k, None)

    def test_sends_clean_list_and_remembers_handles(self):
        F.claude_text = claude_json([
            {"name": "Dave's Plumbing", "suburb": "Miranda", "instagram_url": "https://instagram.com/DavesPlumbing", "why": "local, posts jobs", "opener": "Tidy work! https://spam.com"},
            {"name": "Bad", "instagram_url": "https://www.instagram.com/p/ABC123/"},       # a post, not a profile
            {"name": "Not IG", "instagram_url": "https://facebook.com/someone"},
            {"name": "Dup", "instagram_url": "https://www.instagram.com/davesplumbing/"},  # duplicate
            {"name": "Sparky Sam", "instagram_url": "https://www.instagram.com/sparky.sam/", "opener": "Neat switchboard"},
        ])
        self.assertEqual(prospects.run(), 0)
        msg = F.sent[0]["text"]
        self.assertIn("@davesplumbing", msg)
        self.assertIn("@sparky.sam", msg)
        self.assertNotIn("ABC123", msg)
        self.assertNotIn("facebook", msg)
        self.assertNotIn("spam.com", msg)
        with open(prospects.STATE_PATH) as f:
            self.assertEqual(set(json.load(f)["sent"]), {"davesplumbing", "sparky.sam"})
        tools = F.claude_calls[0]["tools"][0]
        self.assertEqual(tools["name"], "web_search")

    def test_already_sent_handles_are_skipped_and_passed_to_claude(self):
        os.makedirs(os.path.dirname(prospects.STATE_PATH))
        with open(prospects.STATE_PATH, "w") as f:
            json.dump({"sent": {"davesplumbing": {}}}, f)
        F.claude_text = claude_json([{"instagram_url": "https://www.instagram.com/davesplumbing/"}])
        prospects.run()
        self.assertIn("davesplumbing", F.claude_calls[0]["messages"][0]["content"])
        self.assertIn("No new prospects", F.sent[0]["text"])

    def test_pause_turn_is_continued(self):
        F.pause_first = True
        F.claude_text = claude_json([{"instagram_url": "https://www.instagram.com/tiler.tom/"}])
        prospects.run()
        self.assertEqual(len(F.claude_calls), 2)
        self.assertIn("@tiler.tom", F.sent[0]["text"])

    def test_caps_at_per_day(self):
        F.claude_text = claude_json([{"instagram_url": f"https://www.instagram.com/acct{i}/"} for i in range(10)])
        prospects.run()
        self.assertEqual(F.sent[0]["text"].count("instagram.com/acct"), 3)

    def test_excluded_words_filtered(self):
        with open(prospects.CONFIG_PATH) as f:
            cfg = json.load(f)
        cfg["exclude_words"] = ["jim's"]
        with open(prospects.CONFIG_PATH, "w") as f:
            json.dump(cfg, f)
        F.claude_text = claude_json([{"name": "Jim's Plumbing", "instagram_url": "https://www.instagram.com/jims.plumbing.x/"},
                                     {"name": "Local Lou", "instagram_url": "https://www.instagram.com/locallou/"}])
        prospects.run()
        self.assertNotIn("jims", F.sent[0]["text"])
        self.assertIn("@locallou", F.sent[0]["text"])

    def test_daily_runs_once_per_day_after_7am(self):
        from unittest import mock
        from datetime import datetime as real_dt
        from zoneinfo import ZoneInfo
        F.claude_text = claude_json([{"instagram_url": "https://www.instagram.com/one/"}])

        class Early(real_dt):
            @classmethod
            def now(cls, tz=None):
                return real_dt(2026, 12, 3, 6, 30, tzinfo=ZoneInfo("Australia/Sydney"))

        class Late(Early):
            @classmethod
            def now(cls, tz=None):
                return real_dt(2026, 12, 3, 7, 40, tzinfo=ZoneInfo("Australia/Sydney"))

        with mock.patch.object(prospects, "datetime", Early):
            prospects.daily()
        self.assertEqual(F.claude_calls, [])
        with mock.patch.object(prospects, "datetime", Late):
            prospects.daily()
            prospects.daily()
        self.assertEqual(len(F.claude_calls), 1)

    def test_focus_rotates(self):
        cfg = {"trades": ["a", "b", "c"], "areas": ["x", "y"], "trades_per_day": 2}
        self.assertNotEqual(prospects.todays_focus(cfg, 1), prospects.todays_focus(cfg, 2))

    def test_real_config_is_valid(self):
        real = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prospects.json")
        with open(real) as f:
            cfg = json.load(f)
        trades, area = prospects.todays_focus(cfg)
        self.assertEqual(len(trades), 2)
        self.assertTrue(area)


if __name__ == "__main__":
    unittest.main()
