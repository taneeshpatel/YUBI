FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY aegis ./aegis
COPY tests ./tests
COPY models ./models
COPY benchmarks ./benchmarks
COPY scripts ./scripts
COPY Makefile README.md SUBMISSION.md AI_AUDIT_LOG.md ./
ENV AEGIS_MARKET=auto AEGIS_REPLAY_START=2025-01-01 AEGIS_REPLAY_END=2026-12-04 PYTHONUNBUFFERED=1
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health')" || exit 1
CMD ["python","-m","uvicorn","aegis.web:create_app","--factory","--host","0.0.0.0","--port","8765"]
