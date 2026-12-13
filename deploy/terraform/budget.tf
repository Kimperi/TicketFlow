# Alertes de coût. Un budget AWS ALERTE mais n'arrête rien : la vraie protection reste
# `scripts/aws-down.sh` après chaque démonstration.
#
# Le budget porte sur tout le compte (pas de filtre par tag) : un filtre sur le tag Project
# exige d'activer ce tag de répartition des coûts dans la console Facturation, sinon il ne
# correspond à rien et aucune alerte ne part. Sur un compte étudiant, c'est le total qui compte.

resource "aws_budgets_budget" "mensuel" {
  name         = "${local.nom}-mensuel"
  budget_type  = "COST"
  limit_amount = format("%.2f", var.budget_mensuel_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = var.seuil_alerte_usd
    threshold_type             = "ABSOLUTE_VALUE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.email_alertes]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = var.budget_mensuel_usd
    threshold_type             = "ABSOLUTE_VALUE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.email_alertes]
  }

  # Prévision : prévient AVANT le dépassement si le rythme actuel y mène.
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.email_alertes]
  }
}
