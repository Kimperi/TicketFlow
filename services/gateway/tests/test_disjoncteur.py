from app.disjoncteur import Disjoncteur, Etat


class Horloge:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_ouvre_apres_le_seuil_puis_echoue_vite():
    h = Horloge()
    d = Disjoncteur("test", seuil=3, delai_s=30, horloge=h)
    for _ in range(3):
        assert d.autoriser()
        d.echec()
    assert d.etat == Etat.OUVERT
    assert not d.autoriser()  # échec immédiat, sans appeler le service


def test_semi_ouvert_puis_referme_sur_succes():
    h = Horloge()
    d = Disjoncteur("test", seuil=1, delai_s=30, horloge=h)
    d.echec()
    h.t = 31
    assert d.autoriser()          # appel d'essai autorisé
    assert d.etat == Etat.SEMI_OUVERT
    assert not d.autoriser()      # un seul essai à la fois
    d.succes()
    assert d.etat == Etat.FERME
    assert d.autoriser()


def test_semi_ouvert_reouvre_sur_echec():
    h = Horloge()
    d = Disjoncteur("test", seuil=1, delai_s=30, horloge=h)
    d.echec()
    h.t = 31
    assert d.autoriser()
    d.echec()
    assert d.etat == Etat.OUVERT
    assert d.secondes_avant_essai() == 30


def test_un_succes_remet_le_compteur_a_zero():
    d = Disjoncteur("test", seuil=3, delai_s=30, horloge=Horloge())
    for action in (d.echec, d.echec, d.succes, d.echec, d.echec):
        action()
    assert d.etat == Etat.FERME
