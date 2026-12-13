# SPANDAN v2 application image. The models run in the separate ollama service (docker-compose.yml).
FROM python:3.13-slim-bookworm

# LibreOffice converts old .doc FIRs; Tesseract + Poppler give the OCR fallback for scans.
# Build with --build-arg WITH_OFFICE=0 for a smaller image that accepts .docx/.pdf/.txt only.
ARG WITH_OFFICE=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-eng tesseract-ocr-guj tesseract-ocr-hin poppler-utils \
      $( [ "$WITH_OFFICE" = "1" ] && echo libreoffice-writer-nogui ) \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt requirements.lock ./
RUN pip install -r requirements.lock

COPY spandan ./spandan
COPY kb ./kb
COPY demo ./demo
COPY output/pdf ./output/pdf

RUN useradd --create-home --uid 1000 spandan \
 && mkdir -p /data /models \
 && chown -R spandan:spandan /data /models
USER spandan

# Case data and the small NLI model live in volumes, not in the image.
ENV SPANDAN_HOST=0.0.0.0 \
    SPANDAN_PORT=8765 \
    SPANDAN_DATA_DIR=/data \
    SPANDAN_NLI_DIR=/models/nli \
    SPANDAN_CACHE_DIR=/models/retrieval-cache \
    SPANDAN_OLLAMA_URL=http://ollama:11434 \
    SPANDAN_ALLOWED_MODEL_HOSTS=ollama \
    SPANDAN_EGRESS_GUARD=1

EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/', timeout=4)"
CMD ["python", "-m", "spandan"]
