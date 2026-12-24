# Runtime for tools/fetch_media.sh: Python, ffmpeg, Chromaprint (fpcalc) and yt-dlp.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libchromaprint-tools ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# yt-dlp needs a JavaScript runtime for YouTube; Deno is the one it recommends
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno
RUN pip install --no-cache-dir mutagen numpy opencv-python-headless "yt-dlp[default]"
# Face detector (OpenCV Zoo, YuNet) used to keep only videos with the reciter on camera
ADD https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx /app/face_detection_yunet.onnx
RUN echo "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4  /app/face_detection_yunet.onnx" | sha256sum -c -
COPY fetch_media.py /app/fetch_media.py
# YouTube changes often, so update yt-dlp at the start of every run
ENTRYPOINT ["sh", "-c", "pip install -q -U --root-user-action=ignore 'yt-dlp[default]' >/dev/null 2>&1; exec python -u /app/fetch_media.py \"$@\"", "--"]
