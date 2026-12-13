"""Service notification : billet PDF + email quand une réservation est confirmée.

Consommateur idempotent de reservation.confirmee. Un email peut exceptionnellement partir
deux fois (livraison « au moins une fois ») mais le billet n'est enregistré qu'une fois.
"""
import logging
from contextlib import asynccontextmanager
from email.message import EmailMessage

import aiosmtplib
import httpx
from fastapi import Header, HTTPException
from fastapi.responses import RedirectResponse, Response
from prometheus_client import Counter

from commun.config import env, env_bool, env_int
from commun.db import creer_pool, traiter_une_fois
from commun.logs import configurer_logs, correlation_id, log
from commun.messagerie import Bus, Message
from commun.web import creer_app

from .billet import generer_pdf
from .stockage import StockageLocal, StockageS3

configurer_logs("notification")
logger = logging.getLogger("notification")

DATABASE_URL = env("DATABASE_URL", "postgresql://notification:notification@localhost:5432/notification")
RABBITMQ_URL = env("RABBITMQ_URL", "amqp://ticketflow:ticketflow@localhost:5672/")
CATALOGUE_URL = env("CATALOGUE_URL", "http://catalogue:8000")
BILLET_SECRET = env("BILLET_SECRET", env("JWT_SECRET", "changez-moi"))
SMTP_HOST = env("SMTP_HOST", "localhost")
SMTP_PORT = env_int("SMTP_PORT", 1025)
SMTP_UTILISATEUR = env("SMTP_UTILISATEUR", "")
SMTP_MOT_DE_PASSE = env("SMTP_MOT_DE_PASSE", "")
SMTP_TLS = env_bool("SMTP_TLS", False)
EXPEDITEUR = env("EXPEDITEUR", "billets@ticketflow.ma")

BILLETS = Counter("billets_emis_total", "Billets générés et envoyés")
SCHEMA = """
CREATE TABLE IF NOT EXISTS billets (
    reservation_id  TEXT PRIMARY KEY,
    utilisateur_id  TEXT NOT NULL,
    evenement_id    UUID NOT NULL,
    emplacement     TEXT NOT NULL,
    cree_a          TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
etat: dict = {}


def creer_stockage():
    if env("STOCKAGE", "local") == "s3":
        return StockageS3(env("S3_BUCKET"), env("AWS_REGION", "eu-west-3"))
    return StockageLocal(env("DOSSIER_BILLETS", "/tmp/billets"))


async def infos_evenement(evenement_id: str) -> dict:
    """Appel REST interne au catalogue. En cas d'échec, l'exception fait retraiter le message."""
    reponse = await etat["http"].get(f"/evenements/{evenement_id}",
                                     headers={"x-correlation-id": correlation_id.get()})
    reponse.raise_for_status()
    return reponse.json()


async def envoyer_email(destinataire: str, nom: str, evenement: dict, numero: int, pdf: bytes, reservation_id: str):
    message = EmailMessage()
    message["From"] = EXPEDITEUR
    message["To"] = destinataire
    message["Subject"] = f"Votre billet – {evenement.get('nom', 'TicketFlow')} – place {numero}"
    message.set_content(
        f"Bonjour {nom or ''},\n\nVotre réservation est confirmée.\n"
        f"Événement : {evenement.get('nom')}\nLieu : {evenement.get('lieu')}\nPlace : {numero}\n\n"
        f"Votre billet est en pièce jointe. Bon spectacle !\n\nL'équipe TicketFlow\n")
    message.add_attachment(pdf, maintype="application", subtype="pdf", filename=f"billet-{reservation_id}.pdf")
    await aiosmtplib.send(message, hostname=SMTP_HOST, port=SMTP_PORT, start_tls=SMTP_TLS,
                          username=SMTP_UTILISATEUR or None, password=SMTP_MOT_DE_PASSE or None, timeout=10)


async def sur_reservation_confirmee(message: Message) -> None:
    p = message.payload

    async def emettre(conn):
        evenement = await infos_evenement(p["evenement_id"])
        pdf = generer_pdf(reservation_id=p["reservation_id"], evenement=evenement, numero=p["numero_place"],
                          nom=p.get("nom", ""), montant_centimes=p["montant_centimes"], secret=BILLET_SECRET)
        emplacement = await etat["stockage"].ecrire(f"{p['reservation_id']}.pdf", pdf)
        await conn.execute(
            "INSERT INTO billets (reservation_id, utilisateur_id, evenement_id, emplacement) "
            "VALUES ($1, $2, $3::uuid, $4) ON CONFLICT DO NOTHING",
            p["reservation_id"], p["utilisateur_id"], p["evenement_id"], emplacement)
        await envoyer_email(p["email"], p.get("nom", ""), evenement, p["numero_place"], pdf, p["reservation_id"])
        BILLETS.inc()
        log(logger, logging.INFO, "billet émis et envoyé", reservation_id=p["reservation_id"], email=p["email"])

    await traiter_une_fois(etat["pool"], message.message_id, emettre)


@asynccontextmanager
async def lifespan(_app):
    etat["pool"] = await creer_pool(DATABASE_URL, SCHEMA)
    etat["stockage"] = creer_stockage()
    etat["http"] = httpx.AsyncClient(base_url=CATALOGUE_URL, timeout=3.0)
    etat["bus"] = Bus(RABBITMQ_URL, "notification")
    etat["bus"].lancer([("notification.reservations", sur_reservation_confirmee, env_int("PREFETCH", 5))])
    yield
    await etat["bus"].arreter()
    await etat["http"].aclose()
    await etat["pool"].close()


async def verifier_base():
    await etat["pool"].fetchval("SELECT 1")


app = creer_app("notification", lifespan=lifespan,
                verifications={"postgres": verifier_base},
                informations={"rabbitmq": lambda: etat["bus"].verifier()})


@app.get("/billets/{reservation_id}")
async def telecharger_billet(reservation_id: str, x_utilisateur_id: str = Header(),
                             x_utilisateur_role: str = Header("client")):
    billet = await etat["pool"].fetchrow("SELECT * FROM billets WHERE reservation_id = $1", reservation_id)
    if not billet or (billet["utilisateur_id"] != x_utilisateur_id and x_utilisateur_role != "admin"):
        raise HTTPException(404, "Billet introuvable ou encore en préparation")
    nom = f"{reservation_id}.pdf"
    url = await etat["stockage"].url_temporaire(nom)
    if url:
        return RedirectResponse(url, status_code=307)
    contenu = await etat["stockage"].lire(nom)
    if contenu is None:
        raise HTTPException(404, "Fichier du billet introuvable")
    return Response(contenu, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="billet-{reservation_id}.pdf"'})


