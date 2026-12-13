"""Disjoncteur (circuit breaker, cours V.3).

- FERMÉ      : les appels passent ; on compte les échecs consécutifs.
- OUVERT     : au-delà du seuil, les appels échouent IMMÉDIATEMENT (pas d'attente inutile,
               pas de surcharge du service malade) pendant `delai_s`.
- SEMI-OUVERT: après le délai, quelques appels d'essai passent ;
               succès → FERMÉ, échec → OUVERT de nouveau.
"""
import time
from collections.abc import Callable
from enum import IntEnum

from prometheus_client import Gauge

# Label « cible » et non « service » : Prometheus ajoute déjà « service » (le pod mesuré, ici la gateway).
ETAT = Gauge("disjoncteur_etat", "État du disjoncteur (0=fermé, 1=semi-ouvert, 2=ouvert)", ["cible"])


class Etat(IntEnum):
    FERME = 0
    SEMI_OUVERT = 1
    OUVERT = 2


class Disjoncteur:
    def __init__(self, nom: str, seuil: int = 5, delai_s: float = 30.0, essais_semi_ouvert: int = 1,
                 horloge: Callable[[], float] = time.monotonic):
        self.nom = nom
        self.seuil = seuil
        self.delai_s = delai_s
        self.essais_semi_ouvert = essais_semi_ouvert
        self.horloge = horloge
        self.etat = Etat.FERME
        self.echecs = 0
        self.ouvert_depuis = 0.0
        self.essais_en_cours = 0
        ETAT.labels(nom).set(self.etat)

    def _changer(self, etat: Etat) -> None:
        self.etat = etat
        ETAT.labels(self.nom).set(etat)

    def autoriser(self) -> bool:
        if self.etat == Etat.OUVERT:
            if self.horloge() - self.ouvert_depuis < self.delai_s:
                return False
            self._changer(Etat.SEMI_OUVERT)
            self.essais_en_cours = 0
        if self.etat == Etat.SEMI_OUVERT:
            if self.essais_en_cours >= self.essais_semi_ouvert:
                return False
            self.essais_en_cours += 1
        return True

    def succes(self) -> None:
        self.echecs = 0
        if self.etat != Etat.FERME:
            self._changer(Etat.FERME)

    def echec(self) -> None:
        self.echecs += 1
        if self.etat == Etat.SEMI_OUVERT or self.echecs >= self.seuil:
            self.ouvert_depuis = self.horloge()
            self._changer(Etat.OUVERT)

    def secondes_avant_essai(self) -> int:
        return max(0, round(self.delai_s - (self.horloge() - self.ouvert_depuis)))
