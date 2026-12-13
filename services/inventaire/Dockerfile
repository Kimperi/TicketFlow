# Contexte de build : racine du dépôt (docker build -f services/inventaire/Dockerfile .)
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
# 1) Ce qui change rarement d'abord : couches mises en cache (cours V.1).
COPY libs/commun /opt/commun
RUN pip install /opt/commun
COPY services/inventaire/requirements.txt .
RUN pip install -r requirements.txt
# 2) Le code ensuite : il change souvent.
COPY services/inventaire/app ./app
# 3) Ne jamais tourner en root.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin ticketflow
USER 10001
EXPOSE 8000 50051
CMD ["python", "-m", "app.main"]
