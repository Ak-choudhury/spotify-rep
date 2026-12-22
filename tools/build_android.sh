#!/usr/bin/env bash
# Build the Android app (APK) on this server and publish it on the site.
#   cd ~/spotify-rep && bash tools/build_android.sh
# First run downloads the Android tools (~1 GB, 5-10 min). Later runs take ~1-2 min.
# The APK lands in data/android/ and the site serves it at /download/android.
# The signing key is created once in android-key/ - keep a backup; without it,
# future versions can't update the installed app (people would have to reinstall).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)

# Site name and address from .env (same values the website uses)
env_val() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -1 | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"; }
APP_NAME=$(env_val SITE_NAME || true);  APP_NAME=${APP_NAME:-"Mutma'innah"}
SITE_URL=$(env_val SITE_URL || true);   SITE_URL=${SITE_URL:-https://quran.akdev.uk}
HOST_NAME=$(echo "$SITE_URL" | sed -E 's#^https?://##; s#/.*$##')
VERSION_CODE=$(date -u +%Y%m%d%H)
VERSION_NAME="1.$(date -u +%Y%m%d.%H%M)"

mkdir -p android-key data/android
chmod 700 android-key

echo "== Preparing the build environment (cached after the first run)"
docker build -t quran-android-build android/

docker run --rm \
  -v "$ROOT/android:/src:ro" \
  -v "$ROOT/android-key:/key" \
  -v "$ROOT/data/android:/out" \
  -v quran-android-gradle:/root/.gradle \
  -e APP_NAME="$APP_NAME" -e HOST_NAME="$HOST_NAME" \
  -e VERSION_CODE="$VERSION_CODE" -e VERSION_NAME="$VERSION_NAME" \
  -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
  quran-android-build build-inside.sh

echo "== Live at $SITE_URL/download/android"
