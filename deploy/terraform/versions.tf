# Versions figées : un `terraform init` donne le même résultat aujourd'hui et dans six mois.
terraform {
  required_version = ">= 1.9.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.75.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "= 3.9.1"
    }
  }

  # État LOCAL (terraform.tfstate, ignoré par git) : suffisant pour un projet individuel.
  # Il contient le mot de passe RDS : ne jamais le committer ni le partager.
  # En équipe, on utiliserait un backend S3 avec verrouillage :
  # backend "s3" { bucket = "…-tfstate", key = "ticketflow.tfstate", region = "eu-west-3", use_lockfile = true }
}
