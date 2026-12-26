FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN apt-get update && apt-get install -y ffmpeg libfribidi0 libharfbuzz0b tesseract-ocr tesseract-ocr-ara && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Create default dirs (db + thumbs)
RUN mkdir -p /app/data /app/thumbnails

EXPOSE 5000

# Use gunicorn (better than python run.py in Docker)
RUN pip install --no-cache-dir gunicorn
CMD ["gunicorn", "-b", "0.0.0.0:5000", "--worker-class", "gevent", "--workers", "4", "--timeout", "300", "run:app"]
