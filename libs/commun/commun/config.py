"""Lecture de la configuration depuis l'environnement (12-factor : aucun secret dans le code)."""
import os


def env(nom: str, defaut: str | None = None) -> str:
    valeur = os.getenv(nom, defaut)
    if valeur is None:
        raise RuntimeError(f"Variable d'environnement manquante : {nom}")
    return valeur


def env_int(nom: str, defaut: int) -> int:
    return int(os.getenv(nom, str(defaut)))


def env_float(nom: str, defaut: float) -> float:
    return float(os.getenv(nom, str(defaut)))


def env_bool(nom: str, defaut: bool = False) -> bool:
    return os.getenv(nom, str(defaut)).lower() in {"1", "true", "oui", "yes"}
