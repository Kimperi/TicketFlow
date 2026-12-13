# Infrastructure AWS de TicketFlow (démonstration à bas coût).
#
#   Internet ─▶ Load Balancer (Traefik) ─▶ EKS : 3 nœuds t3.medium dans 2 zones
#                                            ├─▶ RDS PostgreSQL (db.t4g.micro, privé)
#                                            ├─▶ S3 (billets PDF, privé, via EKS Pod Identity)
#                                            └─◀ ECR (images des services)
#   GitHub Actions ─(OIDC, sans clé)─▶ ECR + EKS
#
# Lancement : scripts/aws-up.sh (plan, confirmation, puis apply). Suppression : scripts/aws-down.sh.

provider "aws" {
  region = var.region

  # Toutes les ressources portent ces tags : on peut retrouver (et chiffrer) tout le projet.
  default_tags {
    tags = {
      Project     = var.projet
      Environment = "demo"
      ManagedBy   = "terraform"
    }
  }
}

data "aws_caller_identity" "courant" {}

data "aws_availability_zones" "disponibles" {
  state = "available"
}

locals {
  nom    = var.projet
  compte = data.aws_caller_identity.courant.account_id
  # EKS et RDS exigent des sous-réseaux dans au moins deux zones de disponibilité.
  zones = slice(data.aws_availability_zones.disponibles.names, 0, 2)

  # Une image (et donc un dépôt ECR) par service.
  services = [
    "gateway", "auth", "catalogue", "inventaire", "reservation",
    "paiement", "notification", "pont-kafka", "analytics", "frontend",
  ]

  namespace = "ticketflow"
}
