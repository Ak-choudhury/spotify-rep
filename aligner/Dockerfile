# Automatic ayah syncing worker. Built from the repo root:
#   docker compose --profile align up -d --build aligner
# ── Stage 1: convert the Qur'an-trained Whisper model to CTranslate2 (int8) ──
FROM python:3.11-slim AS convert
ARG MODEL_ID=tarteel-ai/whisper-base-ar-quran
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir "transformers>=4.40,<5" "ctranslate2>=4.3" sentencepiece
RUN mkdir -p /model && ( \
      ct2-transformers-converter --model "$MODEL_ID" --output_dir /model --quantization int8 --force \
      && python -c "import sys; from transformers import AutoTokenizer, AutoFeatureExtractor; m=sys.argv[1]; AutoTokenizer.from_pretrained(m).save_pretrained('/tmp/tok'); AutoFeatureExtractor.from_pretrained(m).save_pretrained('/model')" "$MODEL_ID" \
      && cp /tmp/tok/tokenizer.json /model/ \
    ) || ( echo "!! Model conversion failed - the aligner will use standard Whisper small instead"; rm -rf /model; mkdir -p /model )

# ── Stage 2: small runtime image ──
FROM python:3.11-slim
RUN pip install --no-cache-dir "faster-whisper>=1.0,<2"
WORKDIR /app
COPY --from=convert /model /model
COPY app/static/quran /quran
COPY aligner/align.py .
ENV PYTHONUNBUFFERED=1 QURAN_DIR=/quran DB_PATH=/data/music.db
CMD ["python", "align.py"]
