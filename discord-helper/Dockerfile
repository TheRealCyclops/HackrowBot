FROM python:3.12-slim
WORKDIR /app
COPY worker.py discord_manifest.json ./
CMD ["python", "-u", "worker.py", "--loop"]
