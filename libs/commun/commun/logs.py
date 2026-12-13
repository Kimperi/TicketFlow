"""Logs JSON structurés avec correlation_id (observabilité, cours V.1).

Le correlation_id suit une requête à travers tous les services : il est lu dans
l'en-tête HTTP X-Correlation-Id, dans les métadonnées gRPC et dans les messages
RabbitMQ / Kafka, puis recopié dans chaque ligne de log.
"""
import contextvars
import json
import logging
import sys
import uuid
from datetime import datetime, timezone

correlation_id: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")
_SERVICE = "ticketflow"


def nouveau_correlation_id() -> str:
    return uuid.uuid4().hex


class FormateurJson(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ligne = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "niveau": record.levelname,
            "service": _SERVICE,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": correlation_id.get(),
        }
        extra = getattr(record, "extra_champs", None)
        if extra:
            ligne.update(extra)
        if record.exc_info:
            ligne["exception"] = self.formatException(record.exc_info)
        return json.dumps(ligne, ensure_ascii=False, default=str)


def configurer_logs(service: str, niveau: str = "INFO") -> None:
    global _SERVICE
    _SERVICE = service
    gestionnaire = logging.StreamHandler(sys.stdout)
    gestionnaire.setFormatter(FormateurJson())
    racine = logging.getLogger()
    racine.handlers = [gestionnaire]
    racine.setLevel(niveau)
    # Les logs d'accès d'uvicorn feraient doublon avec notre middleware.
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("aio_pika").setLevel("WARNING")
    logging.getLogger("aiormq").setLevel("WARNING")
    logging.getLogger("aiokafka").setLevel("WARNING")
    logging.getLogger("httpx").setLevel("WARNING")


def log(logger: logging.Logger, niveau: int, message: str, **champs) -> None:
    logger.log(niveau, message, extra={"extra_champs": champs})
