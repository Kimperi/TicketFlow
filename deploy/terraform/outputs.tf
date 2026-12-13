# Valeurs lues par scripts/aws-up.sh pour configurer kubectl et la release Helm.

output "region" {
  value = var.region
}

output "cluster" {
  value = aws_eks_cluster.principal.name
}

output "registre_ecr" {
  description = "Préfixe des images (avec le / final), à passer à image.registre"
  value       = "${local.compte}.dkr.ecr.${var.region}.amazonaws.com/"
}

output "rds_hote" {
  value = aws_db_instance.principal.address
}

output "rds_utilisateur" {
  value = aws_db_instance.principal.username
}

output "rds_mot_de_passe" {
  value     = random_password.rds.result
  sensitive = true
}

output "bucket_billets" {
  value = aws_s3_bucket.billets.bucket
}

output "role_github" {
  description = "ARN à enregistrer dans la variable AWS_ROLE_ARN du dépôt GitHub"
  value       = local.github ? aws_iam_role.github[0].arn : ""
}

output "commande_kubeconfig" {
  value = "aws eks update-kubeconfig --region ${var.region} --name ${aws_eks_cluster.principal.name} --alias ticketflow-aws"
}
