terraform {
  required_version = ">= 1.10"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.0" }
    random  = { source = "hashicorp/random", version = "~> 3.6" }
    archive = { source = "hashicorp/archive", version = "~> 2.6" }
  }
  backend "s3" {
    bucket       = "unseen-tfstate-237657481511"
    key          = "envs/hackathon/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { project = "unseen", env = "hackathon", owner = "yaseen" }
  }
}

module "network" {
  source = "../../modules/network"
  name   = var.name
  cidr   = "10.60.0.0/16"
}

module "security" {
  source    = "../../modules/security"
  name      = var.name
  tenant_id = var.demo_tenant_id
  saas_erps = var.saas_erps
}

module "storage" {
  source      = "../../modules/storage"
  name        = var.name
  kms_key_arn = module.security.kms_key_arn
}

module "data" {
  source      = "../../modules/data"
  name        = var.name
  kms_key_arn = module.security.kms_key_arn
}

module "compute_erp" {
  source               = "../../modules/compute_erp"
  name                 = var.name
  vpc_id               = module.network.vpc_id
  subnet_id            = module.network.public_subnet_ids[0]
  instance_type        = var.erp_instance_type
  bootstrap_secret_arn = module.security.erp_bootstrap_secret_arn
  kms_key_arn          = module.security.kms_key_arn
}
