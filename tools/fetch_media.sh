#!/usr/bin/env bash
# Download recitations into the library without duplicates. Run on web-vm:
#   bash tools/fetch_media.sh --artist "Reciter Name" "https://www.youtube.com/playlist?list=..."
#   bash tools/fetch_media.sh --find-mp3quran "alafasy"      # list full-Qur'an recitations
#   bash tools/fetch_media.sh --mp3quran 123                  # download one, surah by surah
#   bash tools/fetch_media.sh --help
# Library: $LIBRARY (default /mnt/nas/quran). Progress is remembered in data/fetch/,
# so you can stop it (Ctrl+C) and run the same command again to carry on.
set -euo pipefail
cd "$(dirname "$0")/.."
LIBRARY=${LIBRARY:-/mnt/nas/quran}
mkdir -p data/fetch
docker build -q -t quran-fetch tools/fetch/ > /dev/null
exec docker run --rm -it \
  -v "$LIBRARY:/music" \
  -v "$(pwd)/data/fetch:/state" \
  -v "$(pwd)/app/static/quran/meta.json:/meta.json:ro" \
  quran-fetch "$@"
