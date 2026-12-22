#!/usr/bin/env bash
# Runs inside the build container. /src = android project (read-only),
# /key = signing key folder (kept on the server), /out = where the APK goes.
set -euo pipefail

KS=/key/release.jks
PROPS=/key/key.properties

if [ ! -f "$KS" ]; then
  echo "== First build: creating the app's signing key in android-key/ (back this folder up!)"
  PW=$(od -An -N18 -tx1 /dev/urandom | tr -d ' \n')
  keytool -genkeypair -noprompt -keystore "$KS" -storetype PKCS12 \
    -storepass "$PW" -keypass "$PW" -alias app -keyalg RSA -keysize 2048 -validity 20000 \
    -dname "CN=akdev.uk, O=akdev.uk, C=GB"
  printf 'storePassword=%s\n' "$PW" > "$PROPS"
  chmod 600 "$KS" "$PROPS"
fi
PW=$(sed -n 's/^storePassword=//p' "$PROPS")

rm -rf /work/app && mkdir -p /work/app && cp -r /src/. /work/app/ && cd /work/app
rm -rf app/build build .gradle

echo "== Building ${APP_NAME} for ${HOST_NAME} (version ${VERSION_NAME}, code ${VERSION_CODE})"
ANDROID_KEYSTORE="$KS" ANDROID_KEYSTORE_PASSWORD="$PW" \
gradle --no-daemon -q \
  -PappName="$APP_NAME" -PhostName="$HOST_NAME" \
  -PversionCode="$VERSION_CODE" -PversionName="$VERSION_NAME" \
  assembleRelease

APK=app/build/outputs/apk/release/app-release.apk
[ -f "$APK" ] || { echo "Build finished but no signed APK found"; ls -R app/build/outputs || true; exit 1; }
"$ANDROID_HOME/build-tools/35.0.0/apksigner" verify "$APK"

FP=$(keytool -list -v -keystore "$KS" -storepass "$PW" -alias app | awk '/SHA256:/{print $2; exit}')
cp "$APK" /out/app.apk.tmp && mv /out/app.apk.tmp /out/app.apk
cat > /out/assetlinks.json <<JSON
[{"relation": ["delegate_permission/common.handle_all_urls"],
  "target": {"namespace": "android_app", "package_name": "uk.akdev.quran",
             "sha256_cert_fingerprints": ["${FP}"]}}]
JSON
cat > /out/app.json <<JSON
{"version": "${VERSION_NAME}", "code": ${VERSION_CODE}, "size": $(stat -c %s /out/app.apk), "built": "$(date -u +%Y-%m-%dT%H:%M:%SZ)", "sha256_cert": "${FP}"}
JSON
chown -R "${HOST_UID}:${HOST_GID}" /out
echo "== Done: data/android/app.apk ($(du -h /out/app.apk | cut -f1)), signing fingerprint ${FP}"
