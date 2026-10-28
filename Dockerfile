FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-gpu.txt ./
RUN pip install -r requirements.txt
ARG WITH_GPU=1
RUN if [ "$WITH_GPU" = "1" ]; then pip install -r requirements-gpu.txt; fi
# cuDNN/cuBLAS from the pip wheels, for faster-whisper (CTranslate2).
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.11/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.11/site-packages/nvidia/cudnn/lib

COPY . .
RUN useradd --create-home --uid 1000 pipeline && chown -R pipeline /app
USER pipeline
CMD ["python", "-m", "pipeline", "serve"]
