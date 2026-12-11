# One EC2 host running Odoo 18 (Community) and ERPNext v16 in Docker, fronted by Caddy
# with automatic Let's Encrypt TLS on sslip.io hostnames. No SSH: access via SSM.
variable "name" { type = string }
variable "vpc_id" { type = string }
variable "subnet_id" { type = string }
variable "instance_type" { type = string }
variable "bootstrap_secret_arn" { type = string }
variable "kms_key_arn" { type = string }

data "aws_region" "r" {}

data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_security_group" "erp" {
  name        = "${var.name}-erp-host"
  description = "ERP host: HTTPS (and HTTP for ACME/redirect) only"
  vpc_id      = var.vpc_id
  ingress {
    description = "HTTPS"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    description = "HTTP for ACME challenge and redirect"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_iam_role" "erp" {
  name = "${var.name}-erp-host"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}
resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.erp.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}
resource "aws_iam_role_policy" "secret" {
  role = aws_iam_role.erp.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "secretsmanager:GetSecretValue", Resource = var.bootstrap_secret_arn },
      { Effect = "Allow", Action = "kms:Decrypt", Resource = var.kms_key_arn }
    ]
  })
}
resource "aws_iam_instance_profile" "erp" {
  name = "${var.name}-erp-host"
  role = aws_iam_role.erp.name
}

resource "aws_eip" "erp" {
  domain = "vpc"
  tags   = { Name = "${var.name}-erp" }
}

locals {
  dashed        = replace(aws_eip.erp.public_ip, ".", "-")
  odoo_host     = "odoo-${local.dashed}.sslip.io"
  erpnext_host  = "erpnext-${local.dashed}.sslip.io"
  dolibarr_host = "dolibarr-${local.dashed}.sslip.io"
}

resource "aws_instance" "erp" {
  ami                         = data.aws_ssm_parameter.al2023.value
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_id
  vpc_security_group_ids      = [aws_security_group.erp.id]
  iam_instance_profile        = aws_iam_instance_profile.erp.name
  associate_public_ip_address = true
  metadata_options {
    http_tokens = "required"
  }
  root_block_device {
    volume_size = 60
    volume_type = "gp3"
    encrypted   = true
  }
  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    region        = data.aws_region.r.region
    secret_arn    = var.bootstrap_secret_arn
    odoo_host     = local.odoo_host
    erpnext_host  = local.erpnext_host
    dolibarr_host = local.dolibarr_host
  })
  user_data_replace_on_change = false
  tags                        = { Name = "${var.name}-erp-host" }
  # user_data only runs on a fresh host; on the running host new ERPs (Dolibarr) are added with
  # scripts/erp_host/*.sh over SSM, so a template change must not stop/start the instance.
  lifecycle { ignore_changes = [ami, user_data] }
}

resource "aws_eip_association" "erp" {
  instance_id   = aws_instance.erp.id
  allocation_id = aws_eip.erp.id
}

output "odoo_url" { value = "https://${local.odoo_host}" }
output "erpnext_url" { value = "https://${local.erpnext_host}" }
output "dolibarr_url" { value = "https://${local.dolibarr_host}" }
output "instance_id" { value = aws_instance.erp.id }
output "public_ip" { value = aws_eip.erp.public_ip }
