#!/usr/bin/env bash
# Make a TikTok sample clip from your library with the code on the 'tiktok' branch,
# without changing the live site. Watch it at  https://quran.akdev.uk/admin/tiktok-sample.mp4
# (admin login), or in data/tiktok/sample.mp4.
set -e
cd "$(dirname "$0")/.."
HERE="$(pwd)"
git fetch -q origin tiktok
rm -rf ../tiktok-test
git worktree prune
git worktree add -q --force ../tiktok-test origin/tiktok
echo "Building the clip maker (a few minutes the first time)…"
docker build -q -t quran-tiktok-test ../tiktok-test >/dev/null
KEY="$(grep -E '^PIXABAY_API_KEY=' .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d "\"' ")" || true
FETCH=""
if [ -n "$KEY" ] && [ "$(ls data/tiktok/scenery 2>/dev/null | wc -l)" -lt 8 ]; then
  FETCH="--get-scenery"; echo "Downloading free scenery footage first…"
fi
echo "Choosing a recitation and making the clip (several minutes)…"
docker run --rm -v /mnt/nas/quran:/music:ro -v "$HERE/data:/app/data" -v "$HERE/thumbnails:/app/thumbnails" \
  -e DATA_PATH=/app/data -e PIXABAY_API_KEY="$KEY" quran-tiktok-test \
  python -m tools.tiktok.make_clips --sample --style "${1:-any}" $FETCH
echo
echo "Watch it: https://quran.akdev.uk/admin/tiktok-sample.mp4"
