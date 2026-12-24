# Runtime for tools/fetch_media.sh: Python, ffmpeg, Chromaprint (fpcalc) and yt-dlp.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libchromaprint-tools ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# yt-dlp needs a JavaScript runtime for YouTube; Deno is the one it recommends
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno
RUN pip install --no-cache-dir mutagen numpy opencv-python-headless "yt-dlp[default]"
COPY fetch_media.py /app/fetch_media.py
# YouTube changes often, so update yt-dlp at the start of every run
ENTRYPOINT ["sh", "-c", "pip install -q -U --root-user-action=ignore 'yt-dlp[default]' >/dev/null 2>&1; exec python -u /app/fetch_media.py \"$@\"", "--"]
