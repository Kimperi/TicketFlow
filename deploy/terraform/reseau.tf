# Réseau : un VPC, deux sous-réseaux PUBLICS, pas de NAT Gateway.
#
# Choix de coût : une NAT Gateway coûte environ 0,05 $/h (plus de 35 $/mois) avant même le
# moindre trafic. Ici les nœuds ont une IP publique et sortent directement par l'Internet
# Gateway (gratuite). Ce qui reste protégé :
#   - les nœuds n'acceptent aucune connexion entrante depuis Internet (groupe de sécurité du cluster) ;
#   - RDS n'a pas d'IP publique et n'accepte que le groupe de sécurité du cluster ;
#   - seul le Load Balancer est exposé.
# En production, on placerait nœuds et base dans des sous-réseaux privés derrière une NAT.

resource "aws_vpc" "principal" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = "${local.nom}-vpc" }
}

resource "aws_internet_gateway" "principal" {
  vpc_id = aws_vpc.principal.id

  tags = { Name = "${local.nom}-igw" }
}

resource "aws_subnet" "public" {
  count = length(local.zones)

  vpc_id                  = aws_vpc.principal.id
  cidr_block              = cidrsubnet(aws_vpc.principal.cidr_block, 4, count.index) # 10.20.0.0/20, 10.20.16.0/20
  availability_zone       = local.zones[count.index]
  map_public_ip_on_launch = true

  tags = {
    Name = "${local.nom}-public-${local.zones[count.index]}"
    # Indique à Kubernetes où créer les Load Balancers publics.
    "kubernetes.io/role/elb"             = "1"
    "kubernetes.io/cluster/${local.nom}" = "shared"
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.principal.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.principal.id
  }

  tags = { Name = "${local.nom}-public" }
}

resource "aws_route_table_association" "public" {
  count = length(aws_subnet.public)

  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}
