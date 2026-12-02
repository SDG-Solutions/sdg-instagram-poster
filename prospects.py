#!/usr/bin/env python3
"""Daily prospect list: Claude searches the web for local trade businesses on Instagram,
drafts a friendly opener for each, and sends the list to your Telegram.
You follow and comment yourself. Nothing here follows, likes or comments automatically.

Commands:
  python prospects.py run       find today's prospects and send them to Telegram
  python prospects.py daily     same, but only once per Sydney day from 7 am (used by the 10-minute tick)
  python prospects.py probe     check which Instagram API lookups this account may use

Settings live in prospects.json (trades, areas, how many per day).
"""
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

import poster
import responder

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, "prospects.json")
STATE_PATH = os.path.join(ROOT, "state", "prospects.json")
IG_URL = re.compile(r"^https?://(www\.)?instagram\.com/([A-Za-z0-9_.]{2,30})/?(\?.*)?$")
NOT_PROFILES = {"p", "reel", "reels", "explore", "stories", "accounts", "tv", "about", "legal", "developer"}

SYSTEM = """You find prospects for SDG Solutions, a small Sydney business that sells a $19 PDF helping tradies
use free AI apps for quotes, invoices and customer messages.

Use web search to find SMALL, LOCAL, owner-run trade businesses (not franchises, big chains, suppliers or
directories) in the given area and trades that have a public Instagram account. Only include an account if you
actually saw its instagram.com profile URL in a search result. Never guess or invent a handle.

For each, write a short, genuine opener the owner of SDG Solutions could comment on one of their posts:
friendly Aussie tone, about their work, no selling, no links, no mention of AI or the kit.

Reply ONLY with JSON: {"prospects": [{"name": "...", "trade": "...", "suburb": "...",
"instagram_url": "https://www.instagram.com/handle/", "why": "one short reason they're a fit",
"opener": "..."}]}"""


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def todays_focus(cfg, day=None):
    day = day if day is not None else datetime.now(timezone.utc).timetuple().tm_yday
    trades, areas = cfg["trades"], cfg["areas"]
    per = cfg.get("trades_per_day", 2)
    picked = [trades[(day * per + i) % len(trades)] for i in range(per)]
    return picked, areas[day % len(areas)]


def ask_claude(trades, area, exclude, count):
    key = os.environ["ANTHROPIC_API_KEY"]
    url = os.environ.get("ANTHROPIC_API_URL", "https://api.anthropic.com/v1/messages")
    messages = [{"role": "user", "content":
                 f"Area: {area}\nTrades: {', '.join(trades)}\nFind up to {count} prospects.\n"
                 f"Skip these handles, already sent before: {', '.join(sorted(exclude)[-200:]) or 'none'}"}]
    body = {"model": os.environ.get("PROSPECT_MODEL", "claude-haiku-5-5"), "max_tokens": 3000, "system": SYSTEM,
            "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 6}],
            "messages": messages}
    for _ in range(4):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                              "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                out = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            raise poster.ApiError(f"Claude API failed: HTTP {e.code}: {e.read().decode(errors='replace')[:400]}") from None
        if out.get("stop_reason") == "pause_turn":
            messages.append({"role": "assistant", "content": out["content"]})
            continue
        text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
        m = re.search(r"\{.*\}", text, re.S)
        try:
            return json.loads(m.group(0)).get("prospects", []) if m else []
        except ValueError:
            return []
    return []


def clean(prospects, exclude, count, bad_words=()):
    out, seen = [], set(exclude)
    for p in prospects:
        blob = f"{p.get('name', '')} {p.get('instagram_url', '')}".lower()
        if any(w.lower() in blob for w in bad_words):
            continue
        m = IG_URL.match((p.get("instagram_url") or "").strip())
        if not m:
            continue
        handle = m.group(2).lower().rstrip(".")
        if handle in NOT_PROFILES or handle in seen:
            continue
        seen.add(handle)
        p["handle"] = handle
        p["instagram_url"] = f"https://www.instagram.com/{handle}/"
        p["opener"] = re.sub(r"https?://\S+", "", p.get("opener") or "").strip()[:220]
        out.append(p)
        if len(out) >= count:
            break
    return out


def message(prospects, trades, area):
    e = html.escape
    lines = [f"🎯 <b>Today's prospects</b>: {e(' & '.join(t.title() + 's' for t in trades))}, {e(area)}",
             "Follow them, then comment on a recent job post. Tweak the opener so it fits the post.", ""]
    for i, p in enumerate(prospects, 1):
        lines += [f"<b>{i}. {e(p.get('name') or p['handle'])}</b> ({e(p.get('suburb') or area)})",
                  f'<a href="{e(p["instagram_url"])}">@{e(p["handle"])}</a> · {e(p.get("why", ""))}',
                  f"💬 <i>{e(p.get('opener', ''))}</i>", ""]
    lines.append("Tip: one real comment beats ten follows.")
    return "\n".join(lines)


def run():
    if not (os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")):
        raise SystemExit("Telegram secrets are not set")
    cfg = load_json(CONFIG_PATH, {})
    state = load_json(STATE_PATH, {"sent": {}})
    count = int(cfg.get("per_day", 8))
    trades, area = todays_focus(cfg)
    found = clean(ask_claude(trades, area, state["sent"].keys(), count), state["sent"].keys(), count,
                  cfg.get("exclude_words", []))
    tg = responder.Tg()
    if not found:
        tg.send(f"🎯 No new prospects found today for {html.escape(area)}. I'll try a different area tomorrow.")
        print("No prospects found.")
        return 0
    tg.send(message(found, trades, area))
    today = datetime.now(timezone.utc).date().isoformat()
    for p in found:
        state["sent"][p["handle"]] = {"date": today, "name": p.get("name", ""), "trade": p.get("trade", "")}
    poster.save_state(state, STATE_PATH)
    print(f"Sent {len(found)} prospects ({', '.join(trades)} in {area}).")
    return 0


def daily():
    """Send today's list once per Sydney day, from 7 am. Safe to call often."""
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Australia/Sydney"))
    state = load_json(STATE_PATH, {"sent": {}})
    if now.hour < 7 or state.get("last_run") == now.date().isoformat():
        print("Prospect list: not due yet.")
        return 0
    # Mark today as done before running, so a failure can't make it retry (and spend credit) every 10 minutes.
    state["last_run"] = now.date().isoformat()
    poster.save_state(state, STATE_PATH)
    return run()


def probe():
    token = os.environ["IG_ACCESS_TOKEN"]
    uid = os.environ["IG_USER_ID"]
    for label, path, params in [
            ("Hashtag search", "ig_hashtag_search", {"user_id": uid, "q": "sydneyplumber"}),
            ("Business account lookup", uid, {"fields": "business_discovery.username(bunnings){username}"})]:
        try:
            poster.api("GET", path, params, token)
            print(f"{label}: OK")
        except poster.ApiError as e:
            print(f"{label}: NOT AVAILABLE ({e})")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "run":
        sys.exit(run())
    if cmd == "probe":
        sys.exit(probe())
    if cmd == "daily":
        sys.exit(daily())
    print(__doc__)
