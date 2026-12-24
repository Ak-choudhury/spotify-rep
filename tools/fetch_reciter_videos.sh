#!/usr/bin/env bash
# Real-footage videos (not still images, blank pages or slideshows) for every reciter in the library.
#  1. Checks the videos already downloaded and moves still-image / slideshow ones
#     to videos/_slideshows - nothing is deleted.
#  2. Searches YouTube for each reciter and only keeps videos with real footage.
# Run inside tmux:  tmux new -s videos 'bash tools/fetch_reciter_videos.sh'
#   --dry-run          only show what it would do
#   --max-clips 100    videos per reciter (default 50 here)
#   --min-tracks 1     include reciters with only a track or two (default 3)
set -uo pipefail
cd "$(dirname "$0")/.."
bash tools/fetch_media.sh --check-videos "$@"
bash tools/fetch_media.sh --library-reciters --max-clips 50 --max-height 720 --pause 4 "$@"
case " $* " in *" --dry-run "*) ;; *) docker restart quran-app ;; esac
echo "All done. Slideshow videos are in /mnt/nas/quran/videos/_slideshows (delete them when you're happy)."
