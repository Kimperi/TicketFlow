# Contexte de build : racine du dépôt (docker build -f services/notification/Dockerfile .)
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
# 1) Ce qui change rarement d'abord : couches mises en cache (cours V.1).
COPY libs/commun /opt/commun
RUN pip install /opt/commun
COPY services/notification/requirements.txt .
RUN pip install -r requirements.txt
# 2) Le code ensuite : il change souvent.
COPY services/notification/app ./app
# 3) Ne jamais tourner en root.
RUN mkdir -p /data/billets && chown 10001 /data/billets && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin ticketflow
USER 10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
