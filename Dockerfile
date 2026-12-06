# OpenTofu (MPL 2.0). Do NOT ship Terraform >= 1.6 (BSL). Pin TOFU_VERSION for production.
ARG TOFU_VERSION=1.11.0
FROM python:3.12-slim
ARG TOFU_VERSION
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TERRAFORM_BIN=tofu
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates \
 && curl -fsSL -o /tmp/tofu.zip "https://github.com/opentofu/opentofu/releases/download/v${TOFU_VERSION}/tofu_${TOFU_VERSION}_linux_amd64.zip" \
 && unzip -o /tmp/tofu.zip -d /usr/local/bin tofu \
 && chmod +x /usr/local/bin/tofu && rm /tmp/tofu.zip \
 && apt-get purge -y curl unzip && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY tests ./tests
COPY alembic.ini ./
COPY migrations ./migrations
COPY README.md TESTING.md .env.example SUBMISSION.md ./
RUN tofu version && useradd -m dora && mkdir -p /var/cache/dora-tf /var/lib/dora/graphs \
 && chmod 0700 /var/lib/dora/graphs && chown -R dora /srv /var/cache/dora-tf /var/lib/dora/graphs
USER dora
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s CMD python -c "import urllib.request as u;u.urlopen('http://localhost:8000/health')"
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
