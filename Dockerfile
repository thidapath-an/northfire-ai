# NorthFire-AI · container for Google Cloud Run
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080
WORKDIR /app
# rasterio's bundled GDAL needs libexpat, which python:*-slim no longer ships
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./backend/
# fail the build, not the live service, if the raster library cannot load
RUN python -c "import rasterio; print('rasterio', rasterio.__version__)"
WORKDIR /app/backend
# one worker: analysis jobs live in this process (Cloud Run is set to max 1 instance)
CMD exec uvicorn app:app --host 0.0.0.0 --port ${PORT} --workers 1 --timeout-keep-alive 75
