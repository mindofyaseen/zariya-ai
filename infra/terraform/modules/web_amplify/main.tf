# Web app on AWS Amplify Hosting (manual deploys, no Git connection: scripts/deploy_web.py uploads web/).
# /api/<*> is a 200 rewrite to the HTTP API (Amplify reverse proxy), so the browser sees one origin and no CORS
# is needed. HTTPS and the CDN are managed by Amplify.
variable "name" { type = string }
variable "api_endpoint" { type = string } # https://<id>.execute-api.<region>.amazonaws.com

resource "aws_amplify_app" "web" {
  name     = "${var.name}-zariya-web"
  platform = "WEB"
  custom_rule {
    source = "/api/<*>"
    target = "${var.api_endpoint}/api/<*>"
    status = "200"
  }
  custom_rule {
    source = "/<*>"
    target = "/index.html"
    status = "404-200"
  }
}

resource "aws_amplify_branch" "main" {
  app_id      = aws_amplify_app.web.id
  branch_name = "main"
  stage       = "PRODUCTION"
}

output "app_id" { value = aws_amplify_app.web.id }
output "branch" { value = aws_amplify_branch.main.branch_name }
output "url" { value = "https://${aws_amplify_branch.main.branch_name}.${aws_amplify_app.web.default_domain}" }
