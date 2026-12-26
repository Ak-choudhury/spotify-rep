#!/usr/bin/env bash
# Keep only genuine Quran recitations by known reciters.
#  1. Every video, and audio downloaded from YouTube: reactions, news, other religions, duas,
#     nasheeds, stories, lectures, other languages and anyone not on the reciter list are
#     moved to a _rejected folder (nothing is deleted; delete those folders yourself later).
#  2. Still-image / slideshow videos are moved to videos/_slideshows.
#  3. The site rescans.
# Preview first without changing anything:  bash tools/clean_library.sh --dry-run
# For a deeper check, first let the speech model listen to every video and YouTube mp3
# (finds duas, talks, reactions and nasheeds whatever their titles say; takes a few hours):
#   docker exec -it quran-aligner python verify.py
# Its findings are used by the next run of this script.
set -e
cd "$(dirname "$0")/.."
bash tools/fetch_media.sh --audit "$@"
bash tools/fetch_media.sh --check-videos all "$@"
if [[ " $* " != *" --dry-run "* ]]; then
  docker restart quran-app
  echo "Done. Removed files are in /mnt/nas/quran/_rejected, videos/_rejected and videos/_slideshows."
  echo "The list is in data/fetch/audit.txt."
fi
