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
echo "Choosing a recitation and making the clip…"
docker run --rm -v /mnt/nas/quran:/music:ro -v "$HERE/data:/app/data" -v "$HERE/thumbnails:/app/thumbnails" \
  -e DATA_PATH=/app/data quran-tiktok-test python -m tools.tiktok.make_clips --sample --style "${1:-reciter}"
echo
echo "Watch it: https://quran.akdev.uk/admin/tiktok-sample.mp4"
