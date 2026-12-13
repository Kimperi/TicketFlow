# Registre d'images : un dépôt ECR par service, nommé « ticketflow/<service> ».

resource "aws_ecr_repository" "services" {
  for_each = toset(local.services)

  name                 = "${local.nom}/${each.key}"
  image_tag_mutability = "IMMUTABLE" # un tag (SHA du commit) désigne toujours la même image
  force_delete         = true        # démo : `terraform destroy` supprime aussi les images

  image_scanning_configuration {
    scan_on_push = true # analyse des vulnérabilités connues (gratuite)
  }
}

# Stockage facturé au Go : on ne garde que les 5 dernières images de chaque service.
resource "aws_ecr_lifecycle_policy" "services" {
  for_each = aws_ecr_repository.services

  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Garder les 5 images les plus recentes"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 5
      }
      action = { type = "expire" }
    }]
  })
}
