# Cluster EKS : plan de contrôle géré par AWS + groupe de nœuds géré (3 × t3.medium).

# Politique de confiance commune aux rôles assumés par des pods via EKS Pod Identity.
data "aws_iam_policy_document" "confiance_pod_identity" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

# --------------------------------------------------------------------------- plan de contrôle
data "aws_iam_policy_document" "confiance_cluster" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "Service"
      identifiers = ["eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "cluster" {
  name               = "${local.nom}-eks-cluster"
  assume_role_policy = data.aws_iam_policy_document.confiance_cluster.json
}

resource "aws_iam_role_policy_attachment" "cluster" {
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy"
}

resource "aws_eks_cluster" "principal" {
  name     = local.nom
  version  = var.version_kubernetes
  role_arn = aws_iam_role.cluster.arn

  vpc_config {
    subnet_ids              = aws_subnet.public[*].id
    endpoint_public_access  = true
    endpoint_private_access = true
    public_access_cidrs     = var.acces_api_cidrs
  }

  # Accès par « access entries » (API EKS) plutôt que par la ConfigMap aws-auth.
  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = true
  }

  # Garde-fou financier : à la fin du support standard, EKS met le cluster à jour au lieu de
  # le basculer en support étendu (facturé 0,60 $/h au lieu de 0,10 $/h).
  upgrade_policy {
    support_type = "STANDARD"
  }

  # Pas de journaux du plan de contrôle : CloudWatch Logs est facturé à l'ingestion.

  depends_on = [aws_iam_role_policy_attachment.cluster]
}

# --------------------------------------------------------------------------- nœuds
data "aws_iam_policy_document" "confiance_noeuds" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "noeuds" {
  name               = "${local.nom}-eks-noeuds"
  assume_role_policy = data.aws_iam_policy_document.confiance_noeuds.json
}

resource "aws_iam_role_policy_attachment" "noeuds" {
  for_each = toset([
    "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy",
    "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy",
    "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly", # tirer les images depuis ECR
  ])

  role       = aws_iam_role.noeuds.name
  policy_arn = each.value
}

resource "aws_eks_node_group" "principal" {
  cluster_name    = aws_eks_cluster.principal.name
  node_group_name = "${local.nom}-noeuds"
  node_role_arn   = aws_iam_role.noeuds.arn
  subnet_ids      = aws_subnet.public[*].id

  ami_type       = "AL2023_x86_64_STANDARD"
  instance_types = [var.type_instance]
  capacity_type  = var.capacite_noeuds
  disk_size      = 20

  # Taille fixe : le HPA ajoute des PODS ; ajouter des NŒUDS demanderait un Cluster Autoscaler
  # ou Karpenter (hors périmètre, et plus coûteux).
  scaling_config {
    desired_size = var.nombre_noeuds
    min_size     = var.nombre_noeuds
    max_size     = var.nombre_noeuds
  }

  update_config {
    max_unavailable = 1 # mise à jour des nœuds un par un (le PDB d'etcd garde le quorum)
  }

  depends_on = [
    aws_iam_role_policy_attachment.noeuds,
    aws_eks_addon.avant_noeuds, # réseau des pods prêt avant l'arrivée des nœuds
  ]
}

# --------------------------------------------------------------------------- add-ons
# Version par défaut de chaque add-on pour la version de Kubernetes choisie : explicite dans le
# plan, et stable tant qu'on ne change pas de version de Kubernetes.
locals {
  addons_avant_noeuds = ["vpc-cni", "kube-proxy", "eks-pod-identity-agent"]
  addons_apres_noeuds = ["coredns", "aws-ebs-csi-driver"] # ont besoin de nœuds pour démarrer
}

data "aws_eks_addon_version" "defaut" {
  for_each = toset(concat(local.addons_avant_noeuds, local.addons_apres_noeuds))

  addon_name         = each.key
  kubernetes_version = aws_eks_cluster.principal.version
  most_recent        = false
}

resource "aws_eks_addon" "avant_noeuds" {
  for_each = toset(local.addons_avant_noeuds)

  cluster_name                = aws_eks_cluster.principal.name
  addon_name                  = each.key
  addon_version               = data.aws_eks_addon_version.defaut[each.key].version
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"
}

resource "aws_eks_addon" "coredns" {
  cluster_name                = aws_eks_cluster.principal.name
  addon_name                  = "coredns"
  addon_version               = data.aws_eks_addon_version.defaut["coredns"].version
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"

  depends_on = [aws_eks_node_group.principal]
}

# Pilote EBS : crée les volumes des StatefulSets (RabbitMQ, Kafka, etcd…).
resource "aws_iam_role" "ebs_csi" {
  name               = "${local.nom}-ebs-csi"
  assume_role_policy = data.aws_iam_policy_document.confiance_pod_identity.json
}

resource "aws_iam_role_policy_attachment" "ebs_csi" {
  role       = aws_iam_role.ebs_csi.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy"
}

resource "aws_eks_addon" "ebs_csi" {
  cluster_name                = aws_eks_cluster.principal.name
  addon_name                  = "aws-ebs-csi-driver"
  addon_version               = data.aws_eks_addon_version.defaut["aws-ebs-csi-driver"].version
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"

  pod_identity_association {
    service_account = "ebs-csi-controller-sa"
    role_arn        = aws_iam_role.ebs_csi.arn
  }

  depends_on = [aws_eks_node_group.principal, aws_iam_role_policy_attachment.ebs_csi]
}
