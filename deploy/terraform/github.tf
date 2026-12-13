# Déploiement depuis GitHub Actions SANS clé d'accès AWS : le workflow présente un jeton OIDC
# signé par GitHub, échangé contre des identifiants temporaires (1 h) du rôle ci-dessous.
# Seul le dépôt `github_depot`, et seulement dans l'environnement GitHub « aws », peut l'assumer.

locals {
  github = var.github_depot != ""
}

resource "aws_iam_openid_connect_provider" "github" {
  count = local.github && var.creer_fournisseur_oidc ? 1 : 0

  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_openid_connect_provider" "github" {
  count = local.github && !var.creer_fournisseur_oidc ? 1 : 0

  url = "https://token.actions.githubusercontent.com"
}

locals {
  oidc_github_arn = !local.github ? "" : (
    var.creer_fournisseur_oidc ? aws_iam_openid_connect_provider.github[0].arn : data.aws_iam_openid_connect_provider.github[0].arn
  )
}

data "aws_iam_policy_document" "confiance_github" {
  count = local.github ? 1 : 0

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.oidc_github_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    # « sub » = dépôt + environnement GitHub : un fork ou une autre branche sans
    # l'environnement « aws » ne peut pas assumer le rôle.
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:${var.github_depot}:environment:aws"]
    }
  }
}

resource "aws_iam_role" "github" {
  count = local.github ? 1 : 0

  name                 = "${local.nom}-github-deploiement"
  assume_role_policy   = data.aws_iam_policy_document.confiance_github[0].json
  max_session_duration = 3600
}

# Moindre privilège : pousser dans les dépôts ECR du projet et lire la description du cluster.
data "aws_iam_policy_document" "github" {
  count = local.github ? 1 : 0

  statement {
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # cette action ne se restreint pas par ressource
  }
  statement {
    actions = [
      "ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:CompleteLayerUpload",
      "ecr:DescribeImages", "ecr:GetDownloadUrlForLayer", "ecr:InitiateLayerUpload",
      "ecr:PutImage", "ecr:UploadLayerPart",
    ]
    resources = [for depot in aws_ecr_repository.services : depot.arn]
  }
  statement {
    actions   = ["eks:DescribeCluster"]
    resources = [aws_eks_cluster.principal.arn]
  }
}

resource "aws_iam_role_policy" "github" {
  count = local.github ? 1 : 0

  name   = "deploiement-ticketflow"
  role   = aws_iam_role.github[0].id
  policy = data.aws_iam_policy_document.github[0].json
}

# Dans Kubernetes : administrateur du SEUL namespace ticketflow (pas du cluster).
resource "aws_eks_access_entry" "github" {
  count = local.github ? 1 : 0

  cluster_name  = aws_eks_cluster.principal.name
  principal_arn = aws_iam_role.github[0].arn
  type          = "STANDARD"
}

resource "aws_eks_access_policy_association" "github" {
  count = local.github ? 1 : 0

  cluster_name  = aws_eks_cluster.principal.name
  principal_arn = aws_iam_role.github[0].arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSAdminPolicy"

  access_scope {
    type       = "namespace"
    namespaces = [local.namespace]
  }

  depends_on = [aws_eks_access_entry.github]
}
