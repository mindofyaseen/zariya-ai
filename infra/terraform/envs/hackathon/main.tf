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
  # browser uploads (presigned PUT) only from the app's own domain
  allowed_origins = ["https://${module.web.domain}", "http://localhost:8787"]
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

module "ai" {
  source      = "../../modules/ai"
  name        = var.name
  kms_key_arn = module.security.kms_key_arn
}

module "api" {
  # literal URLs: the web modules depend on the API, so their outputs cannot flow back here
  front_doors   = "amplify=https://main.dmu9vgoho7rgs.amplifyapp.com,cloudfront=https://d226znrby6i946.cloudfront.net"
  source        = "../../modules/api"
  name          = var.name
  zip_path      = "${path.root}/../../../../build/lambda.zip"
  table_name    = module.data.table_name
  table_arn     = module.data.table_arn
  bucket        = module.storage.bucket
  bucket_arn    = module.storage.bucket_arn
  kms_key_arn   = module.security.kms_key_arn
  tenant_id     = var.demo_tenant_id
  models_strong = var.models_strong
  models_fast   = var.models_fast
  default_erps  = "odoo,erpnext"
  own_business  = "Al-Noor Traders" # demo tenant profile (fictional)
  guardrails = {
    user_id      = module.ai.user_guardrail_id
    user_version = module.ai.user_guardrail_version
    user_arn     = module.ai.user_guardrail_arn
    data_id      = module.ai.data_guardrail_id
    data_version = module.ai.data_guardrail_version
    data_arn     = module.ai.data_guardrail_arn
  }
}

module "workflow" {
  source      = "../../modules/workflow"
  name        = var.name
  worker_arn  = module.api.worker_arn
  kms_key_arn = module.security.kms_key_arn
}

module "web" {
  source       = "../../modules/web"
  name         = var.name
  web_dir      = "${path.root}/../../../../web"
  api_endpoint = module.api.api_endpoint
}

module "web_amplify" {
  source       = "../../modules/web_amplify"
  name         = var.name
  api_endpoint = module.api.api_endpoint
}

module "observability" {
  source            = "../../modules/observability"
  name              = var.name
  api_function      = module.api.api_function
  worker_function   = module.api.worker_function
  state_machine_arn = module.workflow.state_machine_arn
}

module "backup" { # disaster recovery: daily ERP host snapshots (see docs/DISASTER_RECOVERY.md)
  source            = "../../modules/backup"
  name              = var.name
  instance_name_tag = "${var.name}-erp-host"
}
