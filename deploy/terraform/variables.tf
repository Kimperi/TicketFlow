variable "region" {
  description = "Région AWS (Paris : latence faible depuis le Maroc)"
  type        = string
  default     = "eu-west-3"
}

variable "projet" {
  description = "Nom du projet : préfixe des ressources et valeur du tag Project"
  type        = string
  default     = "ticketflow"
}

variable "email_alertes" {
  description = "Adresse qui reçoit les alertes AWS Budgets"
  type        = string

  validation {
    condition     = can(regex("^[^@ ]+@[^@ ]+\\.[^@ ]+$", var.email_alertes))
    error_message = "email_alertes doit être une adresse e-mail valide."
  }
}

variable "seuil_alerte_usd" {
  description = "Première alerte budgétaire (dépenses réelles du mois, en dollars)"
  type        = number
  default     = 5
}

variable "budget_mensuel_usd" {
  description = "Budget mensuel : alerte quand il est dépassé ou prévu d'être dépassé"
  type        = number
  default     = 10
}

# --------------------------------------------------------------------------- EKS
variable "version_kubernetes" {
  description = "Version EKS. En choisir une en support STANDARD (le support étendu coûte 6 fois plus cher)"
  type        = string
  default     = "1.36"
}

variable "acces_api_cidrs" {
  description = "Adresses autorisées à joindre l'API Kubernetes. Conseillé : votre IP publique en /32"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "type_instance" {
  description = "Type des nœuds (t3.medium : 2 vCPU, 4 Gio, 17 pods maximum par nœud)"
  type        = string
  default     = "t3.medium"
}

variable "nombre_noeuds" {
  description = "Nombre de nœuds (3 : un membre etcd par nœud)"
  type        = number
  default     = 3
}

variable "capacite_noeuds" {
  description = "ON_DEMAND, ou SPOT (environ 60 % moins cher, mais AWS peut reprendre un nœud)"
  type        = string
  default     = "ON_DEMAND"

  validation {
    condition     = contains(["ON_DEMAND", "SPOT"], var.capacite_noeuds)
    error_message = "capacite_noeuds vaut ON_DEMAND ou SPOT."
  }
}

# --------------------------------------------------------------------------- RDS
variable "classe_rds" {
  description = "Classe de l'instance PostgreSQL (db.t4g.micro : éligible à l'offre gratuite)"
  type        = string
  default     = "db.t4g.micro"
}

variable "version_postgres" {
  description = "Version majeure de PostgreSQL ; RDS applique les correctifs mineurs"
  type        = string
  default     = "16"
}

# --------------------------------------------------------------------------- GitHub Actions
variable "github_depot" {
  description = "Dépôt autorisé à déployer, ex. « mon-compte/ticketflow ». Vide : pas de déploiement par la CI"
  type        = string
  default     = ""

  validation {
    condition     = var.github_depot == "" || can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_depot))
    error_message = "github_depot est de la forme « propriétaire/dépôt »."
  }
}

variable "creer_fournisseur_oidc" {
  description = "false si le compte AWS a déjà un fournisseur OIDC token.actions.githubusercontent.com"
  type        = bool
  default     = true
}
