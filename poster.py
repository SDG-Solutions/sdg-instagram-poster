#!/usr/bin/env python3
"""Post scheduled Reels to Instagram using the official Instagram API (Instagram Login).

No third-party packages: standard library only.

Commands:
  python poster.py post [--dry-run] [--max N]   post any reels that are due
  python poster.py status                       show the schedule and what has been posted
  python poster.py check                        check the token, account and publishing limit
  python poster.py refresh-token --out FILE     get a fresh 60-day token and write it to FILE

Environment:
  IG_ACCESS_TOKEN   long-lived Instagram user access token (required for API calls)
  PAGES_BASE_URL    public base URL where the videos are hosted, e.g. https://you.github.io/repo
                    (in GitHub Actions this is worked out from GITHUB_REPOSITORY if not set)
  IG_USER_ID        Instagram account ID. Needed with a system-user token (Meta "Unified login").
                    When set, the API host defaults to https://graph.facebook.com
  IG_API_HOST       default https://graph.facebook.com if IG_USER_ID is set, else https://graph.instagram.com
  IG_API_VERSION    default v26.0
  POLL_SECONDS      seconds between status checks (default 30)
  POLL_TRIES        status checks before giving up on one run (default 20)
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
SCHEDULE_PATH = os.path.join(ROOT, "schedule.json")
STATE_PATH = os.path.join(ROOT, "state", "posted.json")
MAX_ATTEMPTS = 3


class ApiError(Exception):
    pass


def _cfg(name, default):
    return os.environ.get(name) or default


def _redact(text, token):
    text = str(text)
    if token:
        text = text.replace(token, "***")
        text = text.replace(urllib.parse.quote(token, safe=""), "***")
    return text


def api(method, path, params=None, token=None, versioned=True):
    """Call the Instagram API. Returns parsed JSON. Never puts the token in error text."""
    default_host = "https://graph.facebook.com" if os.environ.get("IG_USER_ID") else "https://graph.instagram.com"
    host = _cfg("IG_API_HOST", default_host).rstrip("/")
    version = _cfg("IG_API_VERSION", "v26.0")
    url = f"{host}/{version}/{path.lstrip('/')}" if versioned else f"{host}/{path.lstrip('/')}"
    params = dict(params or {})
    if token:
        params["access_token"] = token
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read().decode() or "{}"
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        try:
            err = json.loads(detail).get("error", {})
            detail = f"{err.get('message', detail)} (code {err.get('code')}, subcode {err.get('error_subcode')})"
        except (ValueError, AttributeError):
            pass
        raise ApiError(_redact(f"{method} {path} failed: HTTP {e.code}: {detail}", token)) from None
    except urllib.error.URLError as e:
        raise ApiError(_redact(f"{method} {path} failed: {e.reason}", token)) from None
    return json.loads(body)


# ---------- schedule and state ----------

def parse_time(value):
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError(f"publish_at must include a timezone offset, e.g. 2026-12-01T19:30:00+11:00 (got {value})")
    return t


def load_schedule(path=SCHEDULE_PATH):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    posts = data["posts"]
    seen = set()
    for p in posts:
        for key in ("id", "video", "caption", "publish_at"):
            if not p.get(key):
                raise ValueError(f"post {p.get('id', '?')} is missing '{key}'")
        if p["id"] in seen:
            raise ValueError(f"duplicate post id {p['id']}")
        seen.add(p["id"])
        p["_time"] = parse_time(p["publish_at"])
        if len(p["caption"]) > 2200:
            raise ValueError(f"post {p['id']}: caption is over Instagram's 2,200 character limit")
        if p["caption"].count("#") > 30:
            raise ValueError(f"post {p['id']}: more than 30 hashtags")
    return data.get("defaults", {}), posts


def load_state(path=STATE_PATH):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_state(state, path=STATE_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def due_posts(posts, state, now):
    out = []
    for p in posts:
        s = state.get(p["id"], {})
        if s.get("status") == "published":
            continue
        if s.get("status") == "failed" and s.get("attempts", 0) >= MAX_ATTEMPTS:
            continue
        if p["_time"] <= now:
            out.append(p)
    return sorted(out, key=lambda p: p["_time"])


def base_url():
    url = os.environ.get("PAGES_BASE_URL")
    if not url and os.environ.get("GITHUB_REPOSITORY"):
        owner, repo = os.environ["GITHUB_REPOSITORY"].split("/", 1)
        url = f"https://{owner.lower()}.github.io/{repo}"
    if not url:
        raise SystemExit("PAGES_BASE_URL is not set")
    return url.rstrip("/")


def check_video_url(url):
    req = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            ctype = r.headers.get("Content-Type", "")
    except urllib.error.URLError as e:
        raise ApiError(f"video is not reachable at {url}: {e}") from None
    if "video" not in ctype:
        raise ApiError(f"video at {url} is served as '{ctype}', not a video type")


# ---------- publishing ----------

def get_user_id(token):
    uid = os.environ.get("IG_USER_ID")
    if uid:
        info = api("GET", uid, {"fields": "username"}, token)
        return uid, info.get("username", "?")
    me = api("GET", "me", {"fields": "user_id,username"}, token)
    return me.get("user_id") or me["id"], me.get("username", "?")


def create_container(user_id, video_url, post, defaults, token):
    params = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": post["caption"],
        "share_to_feed": "true" if post.get("share_to_feed", defaults.get("share_to_feed", True)) else "false",
    }
    thumb = post.get("thumb_offset_ms", defaults.get("thumb_offset_ms"))
    if thumb is not None:
        params["thumb_offset"] = str(int(thumb))
    return api("POST", f"{user_id}/media", params, token)["id"]


def wait_until_ready(container_id, token):
    pause = float(_cfg("POLL_SECONDS", "30"))
    tries = int(_cfg("POLL_TRIES", "20"))
    status = "?"
    for _ in range(tries):
        r = api("GET", container_id, {"fields": "status_code,status"}, token)
        status = r.get("status_code", "?")
        if status in ("FINISHED", "PUBLISHED"):
            return status
        if status in ("ERROR", "EXPIRED"):
            raise ApiError(f"Instagram could not process the video ({status}): {r.get('status', 'no details')}")
        time.sleep(pause)
    raise ApiError(f"video still processing after {tries} checks (last status {status})")


def publish(user_id, container_id, token):
    media_id = api("POST", f"{user_id}/media_publish", {"creation_id": container_id}, token)["id"]
    link = ""
    try:
        link = api("GET", media_id, {"fields": "permalink"}, token).get("permalink", "")
    except ApiError:
        pass
    return media_id, link


def cmd_post(args):
    defaults, posts = load_schedule()
    state = load_state()
    now = datetime.now(timezone.utc)
    due = due_posts(posts, state, now)
    if not due:
        print("Nothing due.")
        return 0
    due = due[: args.max]
    if args.dry_run:
        for p in due:
            print(f"[dry run] would post {p['id']} ({p['video']}) scheduled {p['publish_at']}")
        return 0
    token = os.environ.get("IG_ACCESS_TOKEN")
    if not token:
        raise SystemExit("IG_ACCESS_TOKEN is not set")
    user_id, username = get_user_id(token)
    root = base_url()
    failures = 0
    for p in due:
        video_url = f"{root}/{p['video'].lstrip('/')}"
        print(f"Posting {p['id']} to @{username} from {video_url}")
        prev = state.get(p["id"], {})
        try:
            check_video_url(video_url)
            cid = create_container(user_id, video_url, p, defaults, token)
            wait_until_ready(cid, token)
            media_id, link = publish(user_id, cid, token)
            state[p["id"]] = {"status": "published", "media_id": media_id, "permalink": link,
                              "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            print(f"  Published: {link or media_id}")
        except ApiError as e:
            failures += 1
            attempts = prev.get("attempts", 0) + 1
            state[p["id"]] = {"status": "failed", "attempts": attempts, "error": str(e),
                              "last_try": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            left = MAX_ATTEMPTS - attempts
            print(f"  FAILED ({attempts}/{MAX_ATTEMPTS}): {e}" + (" -> will retry next run." if left > 0 else " -> giving up on this one."), file=sys.stderr)
        save_state(state)
    return 1 if failures else 0


def cmd_status(_args):
    _, posts = load_schedule()
    state = load_state()
    for p in sorted(posts, key=lambda p: p["_time"]):
        s = state.get(p["id"], {})
        mark = s.get("status", "scheduled")
        extra = s.get("permalink") or s.get("error", "")
        print(f"{p['publish_at']}  {p['id']:<38} {mark:<10} {extra}")
    return 0


def cmd_check(_args):
    token = os.environ.get("IG_ACCESS_TOKEN")
    if not token:
        raise SystemExit("IG_ACCESS_TOKEN is not set")
    user_id, username = get_user_id(token)
    print(f"Token works for @{username} (user id {user_id})")
    try:
        lim = api("GET", f"{user_id}/content_publishing_limit", {"fields": "quota_usage,config"}, token)
        print("Publishing limit:", json.dumps(lim.get("data", lim)))
    except ApiError as e:
        print("Could not read publishing limit:", e)
    try:
        print("Videos hosted at:", base_url())
    except SystemExit as e:
        print(e)
    return 0


def cmd_refresh(args):
    if os.environ.get("IG_USER_ID"):
        print("System-user tokens don't expire, so there is nothing to refresh.")
        return 0
    token = os.environ.get("IG_ACCESS_TOKEN")
    if not token:
        raise SystemExit("IG_ACCESS_TOKEN is not set")
    r = api("GET", "refresh_access_token", {"grant_type": "ig_refresh_token"}, token, versioned=False)
    new = r["access_token"]
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(new)
    days = int(r.get("expires_in", 0)) // 86400
    print(f"Fresh token written to {args.out} (valid about {days} days). The token itself is not printed.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("post")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--max", type=int, default=1, help="most reels to post in one run (default 1)")
    sub.add_parser("status")
    sub.add_parser("check")
    r = sub.add_parser("refresh-token")
    r.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    return {"post": cmd_post, "status": cmd_status, "check": cmd_check, "refresh-token": cmd_refresh}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
