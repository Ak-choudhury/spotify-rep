# TikTok clips

The site can turn synced recitations into vertical TikTok clips, keep them in a bank,
send them to TikTok and track their stats. Everything is in **Admin → TikTok**.

## What a clip looks like
- 10–58 seconds: one to a few consecutive ayat by one reciter, cut exactly at ayah boundaries.
- Background: real footage of that reciter (from the video library) or scenery, darkened so the text reads well.
  Falls back to the recitation's picture, blurred and slowly zooming.
- The Arabic, highlighted word by word as it is recited (gold), with the English meaning (Saheeh International).
- Surah, ayat and reciter above TikTok's caption area, a progress bar, and the site at the top.
- Caption: the meaning as a hook, surah/ayat/reciter, the link to that exact recitation (`/t/<id>`) and hashtags.
  You can edit it before posting.

Only recitations the aligner has synced word by word can be used, so the bank grows as syncing progresses.

## Making clips
- Admin → TikTok → Bank → **Make clips** (choose how many, and reciter footage or scenery).
- Or from the server: `docker exec quran-app python -m tools.tiktok.make_clips --count 5`
  (`--style reciter|scenery|any`, `--reciter NAME`, `--surah N`, `--track ID`).
- Automatic: Setup → "Automatic clips" makes that many every day.
- Each clip takes about 30–60 s to make at low priority.

### Scenery
Put `.mp4` files in `data/tiktok/scenery/`, or get a free Pixabay API key (pixabay.com/api/docs), add
`PIXABAY_API_KEY=...` to `.env`, rebuild, and press **Download free scenery** in Setup.
The Pixabay licence allows free use and editing without attribution (not reposting a clip unchanged).

## Posting to TikTok
You can always post by hand: **Download** (or open it on your phone), upload in the TikTok app,
press **Copy caption** and paste it, then **I uploaded it** and paste the video's link
so it moves to *Uploaded* with stats.

To send clips from the admin panel, create a TikTok developer app:
1. Go to developers.tiktok.com → Manage apps → Connect an app.
2. Add the products **Login Kit** and **Content Posting API** (turn on *Direct Post*).
3. Scopes: `user.info.basic`, `video.upload`, `video.publish`, `video.list`.
4. Redirect URI: `https://quran.akdev.uk/admin/tiktok/callback` (shown in Setup).
5. Fill in the app details: website `https://quran.akdev.uk`, terms `https://quran.akdev.uk/terms`,
   privacy `https://quran.akdev.uk/privacy`.
6. Put the keys in `.env` on web-vm and rebuild:
   ```
   TIKTOK_CLIENT_KEY=...
   TIKTOK_CLIENT_SECRET=...
   ```
7. Admin → TikTok → Setup → **Connect TikTok account**.

Then:
- **Send to TikTok** puts the clip in your TikTok inbox as a draft and copies the caption. Open TikTok,
  tap the notification, paste the caption and post. It's found automatically afterwards
  (by the surah:ayah in the caption) and moves to *Uploaded*; or paste its link.
- **Post now** posts straight from the admin panel. Until TikTok approves your app (its review),
  TikTok only allows these posts on a *private* account and as *Only me*. After approval, tick
  "My TikTok app has passed TikTok's review" in Setup. The Post now screen already follows TikTok's
  required layout (account name, privacy with no default, comment/duet/stitch off, music consent), which the review checks.

Stats (views, likes, comments, shares) refresh when you open *Uploaded* (at most every 30 minutes per video)
and once a day.
