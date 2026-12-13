"""Patterns de résilience (cours V.3)."""
import random


def attente_avec_gigue(tentative: int, base: float = 0.1, maximum: float = 5.0) -> float:
    """Attente exponentielle avec gigue complète : aléatoire(0, base × 2^tentative).

    Sans gigue, des milliers de clients réessaieraient au même instant
    (« tempête de tentatives »).
    """
    plafond = min(maximum, base * (2 ** tentative))
    return random.uniform(0, plafond)
