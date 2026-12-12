FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements-runtime-lock.txt .
RUN pip install --require-hashes -r requirements-runtime-lock.txt
COPY . .
RUN useradd --create-home --uid 10001 partpilot && mkdir -p state data/raw data_clean reports && chown -R partpilot /app
USER partpilot
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')"
# first run: generate the seeded data, clean it, create the demo accounts; then start the web UI
CMD ["sh", "-c", "python -m partpilot.bootstrap && exec streamlit run streamlit_app.py --server.address 0.0.0.0 --server.port 8501 --server.headless true --browser.gatherUsageStats false"]
