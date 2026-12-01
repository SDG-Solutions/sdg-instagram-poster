#!/usr/bin/env python3
"""Daily prospect list: find tradie posts, draft a genuine comment, send to Telegram.
You follow and comment yourself. Nothing here follows, likes or comments automatically.

Commands:
  python prospects.py probe     check which Instagram lookups this account is allowed to use
"""
import os
import sys

import poster


def probe():
    token = os.environ["IG_ACCESS_TOKEN"]
    uid = os.environ["IG_USER_ID"]
    print("Hashtag search:")
    try:
        r = poster.api("GET", "ig_hashtag_search", {"user_id": uid, "q": "sydneyplumber"}, token)
        hid = r["data"][0]["id"]
        m = poster.api("GET", f"{hid}/recent_media", {"user_id": uid, "fields": "id,permalink,timestamp,caption", "limit": "5"}, token)
        print(f"  OK: found #sydneyplumber with {len(m.get('data', []))} recent posts")
    except (poster.ApiError, KeyError, IndexError) as e:
        print(f"  NOT AVAILABLE: {e}")
    print("Business account lookup:")
    try:
        r = poster.api("GET", uid, {"fields": "business_discovery.username(bunnings){username,followers_count,media_count,media.limit(1){permalink}}"}, token)
        bd = r.get("business_discovery", {})
        print(f"  OK: looked up @{bd.get('username')} ({bd.get('followers_count')} followers)")
    except poster.ApiError as e:
        print(f"  NOT AVAILABLE: {e}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "probe":
        sys.exit(probe())
    print(__doc__)
