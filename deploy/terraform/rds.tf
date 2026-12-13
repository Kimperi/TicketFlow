# PostgreSQL managé (RDS). Une seule instance héberge les 6 bases (une par service) :
# l'isolement « une base par service » est logique (bases et rôles distincts, créés par le
# Job Helm init-bases), pas physique. C'est un compromis de coût assumé.

resource "random_password" "rds" {
  length  = 32
  special = false # entre dans des URL de connexion
}

resource "aws_db_subnet_group" "principal" {
  name       = "${local.nom}-bases"
  subnet_ids = aws_subnet.public[*].id
}

resource "aws_security_group" "rds" {
  name        = "${local.nom}-rds"
  description = "PostgreSQL : accessible uniquement depuis les pods du cluster EKS"
  vpc_id      = aws_vpc.principal.id

  ingress {
    description     = "PostgreSQL depuis les noeuds et pods EKS"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_eks_cluster.principal.vpc_config[0].cluster_security_group_id]
  }

  tags = { Name = "${local.nom}-rds" }
}

resource "aws_db_instance" "principal" {
  identifier     = "${local.nom}-postgres"
  engine         = "postgres"
  engine_version = var.version_postgres
  instance_class = var.classe_rds

  allocated_storage = 20
  storage_type      = "gp3"
  storage_encrypted = true

  username = "ticketflow_admin"
  password = random_password.rds.result

  db_subnet_group_name   = aws_db_subnet_group.principal.name
  vpc_security_group_ids = [aws_security_group.rds.id]
  publicly_accessible    = false # pas d'IP publique : joignable seulement depuis le VPC
  multi_az               = false # démo : pas de réplique de secours (moitié prix)

  # PostgreSQL ≥ 15 sur RDS impose TLS (rds.force_ssl=1) : les services se connectent avec
  # « ?sslmode=require » (values-aws.yaml).
  auto_minor_version_upgrade   = true
  backup_retention_period      = 1
  performance_insights_enabled = false
  apply_immediately            = true

  # Base jetable : supprimée sans instantané final par scripts/aws-down.sh.
  skip_final_snapshot = true
  deletion_protection = false
}
