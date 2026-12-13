"""Stockage des billets : dossier local (développement) ou stockage objet S3 (cloud, PaaS).

Même interface pour les deux : le code métier ne sait pas où vont les fichiers
(transparence de localisation, cours I.1).
"""
import asyncio
from pathlib import Path


class StockageLocal:
    def __init__(self, dossier: str):
        self.dossier = Path(dossier)
        self.dossier.mkdir(parents=True, exist_ok=True)

    async def ecrire(self, nom: str, contenu: bytes) -> str:
        chemin = self.dossier / nom
        await asyncio.to_thread(chemin.write_bytes, contenu)
        return str(chemin)

    async def lire(self, nom: str) -> bytes | None:
        chemin = self.dossier / nom
        return await asyncio.to_thread(chemin.read_bytes) if chemin.exists() else None

    async def url_temporaire(self, nom: str) -> str | None:
        return None  # servi directement par le service


class StockageS3:
    def __init__(self, bucket: str, region: str):
        import boto3  # importé seulement en mode cloud
        self.bucket = bucket
        # Identifiants : rôle IAM du pod (EKS Pod Identity), jamais de clé dans le code.
        self.client = boto3.client("s3", region_name=region)

    async def ecrire(self, nom: str, contenu: bytes) -> str:
        await asyncio.to_thread(self.client.put_object, Bucket=self.bucket, Key=f"billets/{nom}", Body=contenu,
                                ContentType="application/pdf", ServerSideEncryption="AES256")
        return f"s3://{self.bucket}/billets/{nom}"

    async def lire(self, nom: str) -> bytes | None:
        return None

    async def url_temporaire(self, nom: str) -> str | None:
        """URL pré-signée valable 5 minutes : le navigateur télécharge directement depuis S3."""
        return await asyncio.to_thread(self.client.generate_presigned_url, "get_object",
                                       Params={"Bucket": self.bucket, "Key": f"billets/{nom}"}, ExpiresIn=300)
