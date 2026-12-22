# Android app

A Trusted Web Activity: the site opens full-screen in Chrome, so background playback,
lock-screen controls and offline downloads behave exactly as on the web. Any website
update appears in the app straight away; rebuild only to change the name or icon.

Build on the server (needs Docker; first run ~5-10 min, later ~1-2 min):

    cd ~/spotify-rep && bash tools/build_android.sh

- Output: `data/android/app.apk`, served at `/download/android` and listed on `/app`.
- `data/android/assetlinks.json` is served at `/.well-known/assetlinks.json`, which
  lets Android trust the app so it opens without a browser address bar.
- The signing key is created on the first build in `android-key/` (git-ignored).
  **Back it up.** A new key means installed apps can't update; people would have to
  uninstall and reinstall.
- App name and address come from `SITE_NAME` / `SITE_URL` in `.env`.
