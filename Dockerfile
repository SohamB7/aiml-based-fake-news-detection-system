FROM python:3.12-slim

WORKDIR /app

# Install dependencies first so Docker can cache this layer.
# gunicorn is the production WSGI server (not needed for local runs).
# Exact pin: 23.0.0 is the first release fixing the HTTP request
# smuggling issue in earlier versions; bump deliberately, not by drift.
COPY requirements.txt requirements-optional.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-optional.txt "gunicorn==23.0.0"

COPY . .

# Run as a non-root user.
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser

ENV FLASK_ENV=production FLASK_HOST=0.0.0.0 FLASK_PORT=5000
EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/v1/health' % os.environ.get('PORT', '5000'), timeout=4)"

# SECRET_KEY must be supplied at runtime, e.g.
#   docker run -e SECRET_KEY=<random-32+-chars> -p 5000:5000 <image>
# Bind $PORT when the host injects one (e.g. Render), else 5000.
CMD ["sh", "-c", "exec gunicorn run:app --bind 0.0.0.0:${PORT:-5000} --workers 1 --threads 4 --timeout 60"]
