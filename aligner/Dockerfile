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
# GPU=1 adds NVIDIA's CUDA libraries (cuBLAS + cuDNN 9) for a GeForce card such as the GTX 1650
ARG GPU=0
RUN pip install --no-cache-dir "faster-whisper>=1.0,<2" \
 && if [ "$GPU" = "1" ]; then pip install --no-cache-dir "nvidia-cublas-cu12" "nvidia-cudnn-cu12>=9,<10"; fi
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.11/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.11/site-packages/nvidia/cudnn/lib
# Forced alignment fallback (fa.py): Meta's MMS aligner on the CPU + uroman romaniser.
# The model (~1.2 GB) is downloaded once here; if that fails the aligner simply skips it.
ENV TORCH_HOME=/fa
RUN pip install --no-cache-dir torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir "uroman>=1.3,<2" \
 && (python -c "import torchaudio; torchaudio.pipelines.MMS_FA.get_model(with_star=True); print('MMS_FA model ready')" \
     || echo "!! Forced-alignment model download failed - that fallback will be skipped")
WORKDIR /app
COPY --from=convert /model /model
COPY app/static/quran /quran
COPY app/services/quran_service.py .
COPY aligner/align.py aligner/fa.py aligner/verify.py ./
ENV PYTHONUNBUFFERED=1 QURAN_DIR=/quran QURAN_META=/quran/meta.json DB_PATH=/data/music.db
CMD ["python", "align.py"]
