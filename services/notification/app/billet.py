"""Génération du billet PDF avec QR code signé (reportlab, sans dépendance d'image)."""
import hashlib
import hmac
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A5, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas


def contenu_qr(reservation_id: str, evenement_id: str, numero: int, secret: str) -> str:
    """Le QR contient une signature HMAC : un billet modifié est détecté au contrôle d'accès."""
    donnees = f"TICKETFLOW|{reservation_id}|{evenement_id}|{numero}"
    signature = hmac.new(secret.encode(), donnees.encode(), hashlib.sha256).hexdigest()[:16]
    return f"{donnees}|{signature}"


def generer_pdf(*, reservation_id: str, evenement: dict, numero: int, nom: str, montant_centimes: int,
                secret: str) -> bytes:
    tampon = BytesIO()
    largeur, hauteur = landscape(A5)
    c = canvas.Canvas(tampon, pagesize=(largeur, hauteur))
    c.setTitle(f"Billet TicketFlow {reservation_id}")

    c.setFillColor(colors.HexColor("#1F3B57"))
    c.rect(0, hauteur - 28 * mm, largeur, 28 * mm, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 22)
    c.drawString(12 * mm, hauteur - 18 * mm, "TicketFlow")
    c.setFont("Helvetica", 11)
    c.drawRightString(largeur - 12 * mm, hauteur - 18 * mm, "Billet électronique")

    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(12 * mm, hauteur - 45 * mm, evenement.get("nom", "Événement"))
    c.setFont("Helvetica", 12)
    date = evenement.get("date_evenement")
    if date:
        date = datetime.fromisoformat(date).astimezone(ZoneInfo("Africa/Casablanca")).strftime("%d/%m/%Y à %H:%M")
    lignes = [
        f"Lieu : {evenement.get('lieu', '-')}",
        f"Date : {date or '-'}",
        f"Place n° {numero}",
        f"Titulaire : {nom or '-'}",
        f"Prix : {montant_centimes / 100:.2f} DH",
        f"Réservation : {reservation_id}",
    ]
    for i, ligne in enumerate(lignes):
        c.drawString(12 * mm, hauteur - (56 + 8 * i) * mm, ligne)

    widget = QrCodeWidget(contenu_qr(reservation_id, evenement.get("id", ""), numero, secret))
    x0, y0, x1, y1 = widget.getBounds()
    taille = 55 * mm
    dessin = Drawing(taille, taille, transform=[taille / (x1 - x0), 0, 0, taille / (y1 - y0), 0, 0])
    dessin.add(widget)
    renderPDF.draw(dessin, c, largeur - taille - 12 * mm, 14 * mm)

    c.setFont("Helvetica-Oblique", 8)
    c.setFillColor(colors.grey)
    c.drawString(12 * mm, 8 * mm, "Présentez ce QR code à l'entrée. Billet nominatif, non échangeable.")
    c.showPage()
    c.save()
    return tampon.getvalue()
