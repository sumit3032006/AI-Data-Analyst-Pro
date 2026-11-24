FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STREAMLIT_SERVER_HEADLESS=true \
    ADAP_ROOT=/app

WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY ai_data_analyst_pro.py ./
COPY .streamlit ./.streamlit

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p config data/uploads data/processed data/workspace data/sample_data \
                exports/excel exports/pdf exports/html exports/csv exports/powerbi_tableau \
                reports/history storage logs temp assets/icons assets/images assets/styles \
    && chown -R appuser:appuser /app

USER appuser
EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=6s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4).status == 200 else 1)"]

CMD ["streamlit", "run", "ai_data_analyst_pro.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.maxUploadSize=1024", "--browser.gatherUsageStats=false"]
