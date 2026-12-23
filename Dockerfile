FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY condominio ./condominio
COPY migrations ./migrations
COPY wsgi.py startup.sh ./
RUN useradd -m app && mkdir -p /app/instance /data && chown app /app/instance /data
USER app
ENV PORT=8080 SESSION_COOKIE_SECURE=1 TRUST_PROXY=1 DATABASE_URL=sqlite:////data/condominio.db
VOLUME ["/data"]
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz')"
CMD ["sh", "startup.sh"]
