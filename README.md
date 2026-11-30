# SDG Solutions – Instagram Reel poster

Posts your scheduled Reels to Instagram automatically, using Instagram's official API.
Free to run: GitHub hosts the videos and runs the posting job.

**How it works**

1. The `videos/` folder is published to GitHub Pages, so each video has a public link (Instagram's API fetches videos from a link; it can't take a file upload on this login type).
2. `schedule.json` says what to post and when (Sydney time).
3. Every 30 minutes, GitHub Actions runs `poster.py`. If a reel is due, it creates the Reel on Instagram, waits for Instagram to process it, publishes it, and records the link in `state/posted.json`.
4. Nothing is ever posted twice. If a post fails, it retries on the next two runs, then gives up and GitHub emails you.

---

## One-time setup (about 30 minutes)

### 1. GitHub repo
- Optional but tidy: create a free GitHub **organisation** called something like `sdgsolutions-au`, so the repo and video links don't show your personal GitHub name.
- Create a **public** repo called `sdg-instagram-poster` (GitHub Pages is free for public repos). Upload these files to it.
- **Settings → Pages → Build and deployment → Source: GitHub Actions.**
- **Actions** tab → enable workflows if asked → run **Publish videos to GitHub Pages**.
- Check a video opens in your browser:
  `https://<owner>.github.io/sdg-instagram-poster/01-quote-in-20-seconds.mp4`

### 2. Meta developer app (your own account only, so no App Review is needed)
1. Your Instagram must be a **public professional (Business) account**.
2. developers.facebook.com → **My Apps → Create app** → use case **Manage messaging & content on Instagram**.
3. Create a free **business portfolio** (SDG Solutions) and add the Instagram account to it.
4. In the use case → **API setup with Unified login**:
   - **Step 1 → Create new configuration** (System-user access token, Instagram account as the asset).
     Keep the permissions to `instagram_basic`, `instagram_content_publish` and `instagram_manage_comments` if it lets you choose.
   - **Step 2 → Generate access tokens → Generate token** for the business account, then copy it.
   This system-user token **never expires**.

### 3. Store the token in GitHub (never in chat, email or a file)
- Repo **Settings → Secrets and variables → Actions → New repository secret**
- Name: `IG_ACCESS_TOKEN` · Value: the token you copied

The Instagram account ID (`IG_USER_ID`) is already set in the workflow files. It isn't secret.

### 4. Test it
- **Actions → Check Instagram connection → Run workflow.** It should say `Token works for @sdgsolutions.au`.
- **Actions → Post due reels → Run workflow** with *dry run* ticked. It lists what it would post.
- That's it. From now on it runs by itself every 30 minutes.

---

## Day to day

**Add a reel:** put the `.mp4` in `videos/`, then add a block to `schedule.json`:

```json
{
  "id": "11-my-new-reel",
  "video": "11-my-new-reel.mp4",
  "caption": "Your caption here.\n\n#tradies #smallbusiness",
  "publish_at": "2026-12-11T19:30:00+11:00"
}
```

Use `+11:00` during Sydney daylight saving (Oct–Apr) and `+10:00` the rest of the year.

**See what's been posted:** `state/posted.json` lists every posted reel with its link. Or run **Check Instagram connection**, which also prints the schedule.

**Pause everything:** Actions → Post due reels → ••• → **Disable workflow**.

---

## Comment replies (approve first)

Every 30 minutes, `responder.py` checks your posted reels for new comments. For each one it drafts a reply with Claude and opens a **GitHub issue** containing the comment and the draft.

Reply on the issue (the GitHub phone app works) with:
- `/approve` to post the draft as it is
- `/reply your own words` to post your version instead
- `/skip` to not reply

Complaints and refund requests are **never drafted**. They're opened with a **needs-you** label so you can handle them yourself. Spam is ignored. If you reply in the Instagram app instead, the issue closes by itself. Only you (the repo owner or org members) can approve: commands from anyone else are ignored.

**Setup:**
1. Get a Claude API key at console.anthropic.com and add a few dollars of credit.
2. Add it as a repo secret named `ANTHROPIC_API_KEY`.
3. In the GitHub app, open this repo → **Watch → Custom → Issues** so you get a notification for each new draft.

Note: the repo is public, so these issues are too. They only contain comments that are already public on Instagram.

To change the brand voice or facts the drafts use, edit `BRAND` at the top of `responder.py`.

## Good to know
- Posts go out within about 30 minutes of the scheduled time. GitHub can occasionally run scheduled jobs late at busy times.
- At most one reel is posted per run, so if posting was paused for a few days, it catches up gradually and doesn't flood your feed.
- Music comes from the video file itself. Use royalty-free tracks (Pixabay, Meta Sound Collection).
- The cover frame is taken 2.4 seconds into each video (`thumb_offset_ms` in `schedule.json`). Change it per post if you like.
- Instagram allows up to 100 API posts per 24 hours, far more than you need.
- Videos: MP4 (H.264 + AAC), vertical 9:16, 3 seconds to 15 minutes. The ones made for you already fit.

## Run the tests
```
python -m unittest -v
```
The tests use a fake Instagram API on your computer, so they don't post anything.
