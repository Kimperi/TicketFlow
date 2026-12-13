# Billets PDF : bucket S3 PRIVÉ. Le service notification y écrit avec un rôle IAM obtenu par
# EKS Pod Identity (aucune clé d'accès dans le code, l'image ou les Secrets), puis le
# navigateur les télécharge par une URL pré-signée valable 5 minutes.

resource "random_id" "bucket" {
  byte_length = 4 # les noms de bucket sont uniques au monde
}

resource "aws_s3_bucket" "billets" {
  bucket        = "${local.nom}-billets-${random_id.bucket.hex}"
  force_destroy = true # démo : `terraform destroy` vide le bucket
}

resource "aws_s3_bucket_public_access_block" "billets" {
  bucket = aws_s3_bucket.billets.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "billets" {
  bucket = aws_s3_bucket.billets.id

  rule {
    object_ownership = "BucketOwnerEnforced" # ACL désactivées
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "billets" {
  bucket = aws_s3_bucket.billets.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "billets" {
  bucket = aws_s3_bucket.billets.id

  rule {
    id     = "expiration-billets"
    status = "Enabled"

    filter {}

    expiration {
      days = 30
    }
  }
}

# --------------------------------------------------------------------------- accès du service notification
resource "aws_iam_role" "notification" {
  name               = "${local.nom}-notification"
  assume_role_policy = data.aws_iam_policy_document.confiance_pod_identity.json
}

# Moindre privilège : écrire et lire les billets, rien d'autre (ni liste, ni suppression).
data "aws_iam_policy_document" "notification" {
  statement {
    actions   = ["s3:PutObject", "s3:GetObject"]
    resources = ["${aws_s3_bucket.billets.arn}/billets/*"]
  }
}

resource "aws_iam_role_policy" "notification" {
  name   = "billets-s3"
  role   = aws_iam_role.notification.id
  policy = data.aws_iam_policy_document.notification.json
}

# Le pod qui utilise le ServiceAccount « notification » du namespace reçoit ce rôle.
resource "aws_eks_pod_identity_association" "notification" {
  cluster_name    = aws_eks_cluster.principal.name
  namespace       = local.namespace
  service_account = "notification"
  role_arn        = aws_iam_role.notification.arn

  depends_on = [aws_eks_addon.avant_noeuds] # agent Pod Identity installé
}
