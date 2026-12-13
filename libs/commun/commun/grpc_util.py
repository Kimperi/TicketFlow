"""Outils gRPC partagés : propagation du correlation_id dans les métadonnées."""
from commun.logs import correlation_id

CLE_CORRELATION = "x-correlation-id"


def metadonnees() -> tuple[tuple[str, str], ...]:
    return ((CLE_CORRELATION, correlation_id.get()),)
