#!/usr/bin/env bash
# Everything in one go: your two playlists, the full recitations, then the clips.
# Takes many hours, so start it inside tmux:  tmux new -s fetch 'bash tools/fetch_all.sh'
# Safe to stop (Ctrl+C) and run again; finished items are skipped.
set -uo pipefail
cd "$(dirname "$0")/.."
bash tools/fetch_media.sh "https://www.youtube.com/playlist?list=PL3GfSMTdVV9eLn9kvwu7aqHnYp1IJrqyi" "$@"
bash tools/fetch_media.sh "https://www.youtube.com/playlist?list=PLe8nhtO6LZqbDizegtCoLZg57BXzPTs7a" "$@"
bash tools/fetch_reciters.sh "$@"
bash tools/fetch_clips.sh "$@"
case " $* " in *" --dry-run "*) ;; *) docker restart quran-app ;; esac
echo "All done."
