from app.tfpolicy import validate_files, summarize_plan

GOOD = '''terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.0" }
  }
}
provider "aws" {
  region = "eu-west-1"
  default_tags { tags = { ManagedBy = "Dora" } }
}
variable "name" { type = string }
resource "aws_s3_bucket" "b" {
  bucket = "dora-${var.name}-bucket"
  tags = { module = "x", import = "y" }
}
resource "aws_security_group" "s" {
  dynamic "ingress" {
    for_each = [443]
    content {
      from_port = ingress.value
      to_port = ingress.value
      protocol = "tcp"
      cidr_blocks = ["10.0.0.0/8"]
    }
  }
}
output "arn" { value = aws_s3_bucket.b.arn }
'''

BAD = {
    "provisioner": 'resource "aws_instance" "a" {\n provisioner "local-exec" { command = "id" }\n}',
    "module": 'module "m" {\n source = "git::https://evil"\n}',
    "backend": 'terraform {\n backend "s3" {}\n}',
    "external": 'data "external" "x" {\n program = ["sh"]\n}',
    "http_bare": 'data http x {\n url = "http://169.254.169.254"\n}',
    "file": 'resource "aws_s3_bucket" "b" {\n bucket = file("/etc/passwd")\n}',
    "file_in_interp": 'resource "aws_s3_bucket" "b" {\n bucket = "${file("/proc/self/environ")}"\n}',
    "provider_creds": 'provider "aws" {\n access_key = "AKIA"\n}',
    "assume_role": 'provider "aws" {\n assume_role { role_arn = "x" }\n}',
    "bad_source": 'terraform {\n required_providers {\n aws = { source = "evil/aws" }\n }\n}',
    "evil_provider": 'terraform {\n required_providers {\n evil = { source = "evil/evil" }\n }\n}',
    "wrong_cloud": 'resource "azurerm_resource_group" "r" {\n name = "x"\n location = "x"\n}',
    "dyn_prov": 'resource "aws_instance" "a" {\n dynamic "provisioner" {\n for_each = [1]\n content {}\n }\n}',
    "top_attr": "x = 1",
    "unterminated": 'resource "aws_s3_bucket" "b" {\n bucket = "x"',
    "path_cwd": 'resource "aws_s3_bucket" "b" {\n bucket = path.cwd\n}',
    "connection": 'resource "aws_instance" "a" {\n connection { host = "x" }\n}',
    "one_line": 'resource "aws_instance" "a" { provisioner "local-exec" {} }',
}


def test_good_passes():
    assert validate_files({"main.tf": GOOD, "v.tfvars": 'name = "x"\n'}, "aws")


def test_bad_all_rejected():
    for k, v in BAD.items():
        try:
            validate_files({"main.tf": v}, "aws")
        except ValueError:
            continue
        raise AssertionError(f"not rejected: {k}")


def test_file_names_and_counts():
    for files in ({"../x.tf": GOOD}, {"main.tf.json": "{}"}, {"a.sh": "x"}, {}, {"v.tfvars": "a = 1"}):
        try:
            validate_files(files, "aws")
        except ValueError:
            continue
        raise AssertionError(f"not rejected: {list(files)}")


def test_tfvars_blocks_rejected():
    try:
        validate_files({"main.tf": GOOD, "v.tfvars": 'x { a = 1 }'}, "aws")
    except ValueError:
        return
    raise AssertionError("tfvars block accepted")


def test_summary():
    pj = {"resource_changes": [
        {"address": "aws_s3_bucket.b", "type": "aws_s3_bucket", "change": {"actions": ["create"], "after": {"acl": "public-read"}}},
        {"address": "aws_iam_role.r", "type": "aws_iam_role", "change": {"actions": ["delete", "create"], "after": {}}},
        {"address": "x", "type": "t", "change": {"actions": ["no-op"]}}]}
    changes, counts, risks = summarize_plan(pj)
    assert len(changes) == 2 and counts["create"] == 1 and counts["replace"] == 1
    assert any("public-read" in r for r in risks) and any("identity" in r for r in risks)
