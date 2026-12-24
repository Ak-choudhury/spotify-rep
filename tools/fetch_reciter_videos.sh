#!/usr/bin/env bash
# Real-footage videos (the reciter leading prayer, reciting on camera, a mosque - not still
# images, blank pages or slideshows) for every reciter in the library, old and new.
#  1. Searches YouTube for each reciter (taraweeh, qiyam, tahajjud, filmed recitations)
#     and only downloads videos with real footage.
#  2. Then checks EVERY video in the video section and lists the still-image / slideshow
#     ones, and asks before deleting them (type 'delete'; anything else moves them to
#     videos/_slideshows instead). Their mp3s are kept.
# Run inside tmux:  tmux new -s videos 'bash tools/fetch_reciter_videos.sh'
#   --dry-run          only show what it would do
#   --max-clips 100    videos per reciter (default 50 here)
#   --min-tracks 1     include reciters with a single track (default 2 here)
set -uo pipefail
cd "$(dirname "$0")/.."
bash tools/fetch_media.sh --library-reciters --min-tracks 2 --max-clips 50 --max-height 720 --pause 4 "$@"
bash tools/fetch_media.sh --check-videos all --remove "$@"
case " $* " in *" --dry-run "*) ;; *) docker restart quran-app ;; esac
echo "All done."
