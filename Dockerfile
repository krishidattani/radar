FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 RADAR_DATA=/data RADAR_SEED=/app/seed
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY radar ./radar
EXPOSE 8000
CMD ["python", "-m", "radar", "serve"]
