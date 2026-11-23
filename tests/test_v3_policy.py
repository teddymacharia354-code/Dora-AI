"""v3: sandboxed assets, archive provider, region binding. Pure logic, no cloud."""
import pytest
from app.tfpolicy import validate_files

A = {"assets/user-data.sh": b"#!/bin/bash\necho hi\n", "assets/site/index.html": b"<h1>hi</h1>",
     "assets/lambda/handler.py": b"def handler(e, c):\n    return 1\n"}

EC2 = '''resource "aws_instance" "web" {
  ami           = "ami-123"
  instance_type = "t3.micro"
  user_data     = file("${path.module}/assets/user-data.sh")
}
'''
LAMBDA = '''data "archive_file" "fn" {
  type        = "zip"
  source_dir  = "${path.module}/assets/lambda"
  output_path = "${path.module}/build/fn.zip"
}
resource "aws_lambda_function" "f" {
  filename         = data.archive_file.fn.output_path
  source_code_hash = data.archive_file.fn.output_base64sha256
  function_name    = "x"
  role             = "arn:aws:iam::1:role/r"
  handler          = "handler.handler"
  runtime          = "python3.12"
}
'''
S3SITE = '''resource "aws_s3_object" "i" {
  bucket       = "b"
  key          = "index.html"
  content_type = "text/html"
  source       = "assets/site/index.html"
  etag         = filemd5("assets/site/index.html")
}
'''


def test_assets_ok():
    for t in (EC2, LAMBDA, S3SITE):
        assert validate_files({"main.tf": t}, "aws", assets=A, region="us-east-1")


@pytest.mark.parametrize("body", [
    'user_data = file("/etc/passwd")',
    'user_data = file("../secrets.txt")',
    'user_data = file("assets/../../x")',
    'user_data = file("${path.module}/../x")',
    'user_data = file(var.p)',
    'user_data = file("assets/missing.sh")',
    'user_data = "${file(var.p)}"',
    'user_data = fileset("assets", "*")',
    'user_data = file(path.cwd)',
    'user_data = filebase64("assets//x")',
    'user_data = file("assets/user-data.sh/../../../etc/passwd")',
])
def test_file_escapes_rejected(body):
    t = f'resource "aws_instance" "w" {{\n  {body}\n}}\n'
    with pytest.raises(ValueError):
        validate_files({"main.tf": t}, "aws", assets=A, region="us-east-1")


def test_archive_escape_rejected():
    for src in ('"/etc"', '"${path.module}/.."', '"assets/../.."', 'var.x'):
        t = f'data "archive_file" "a" {{\n type = "zip"\n source_dir = {src}\n output_path = "b/a.zip"\n}}\n'
        with pytest.raises(ValueError):
            validate_files({"main.tf": t}, "aws", assets=A)
    for out in ('"/tmp/x.zip"', '"../x.zip"', 'var.o'):
        t = f'data "archive_file" "a" {{\n type = "zip"\n source_dir = "assets/lambda"\n output_path = {out}\n}}\n'
        with pytest.raises(ValueError):
            validate_files({"main.tf": t}, "aws", assets=A)


def test_still_banned():
    for bad in ('terraform {\n backend "s3" {}\n}', 'data "http" "x" {\n url = "http://x"\n}',
                'import {\n to = aws_s3_bucket.b\n id = "x"\n}', 'module "m" {\n source = "./x"\n}',
                'resource "aws_instance" "a" {\n provisioner "local-exec" {\n command = "id"\n }\n}',
                'provider "aws" {\n secret_key = "x"\n}', 'data "external" "e" {\n program = ["sh"]\n}',
                'resource "local_file" "f" {\n filename = "x"\n}'):
        with pytest.raises(ValueError):
            validate_files({"main.tf": bad}, "aws", assets=A)


def test_template_cannot_escape():
    t = 'resource "aws_instance" "w" {\n user_data = templatefile("assets/tpl.sh", {})\n}\n'
    a = {**A, "assets/tpl.sh": b"echo ${file(\"/etc/passwd\")}"}
    with pytest.raises(ValueError):
        validate_files({"main.tf": t}, "aws", assets=a)
    a["assets/tpl.sh"] = b"echo ${name}"
    assert validate_files({"main.tf": t}, "aws", assets=a)


def test_region_binding():
    ok = 'provider "aws" {\n region = "eu-west-1"\n}\nresource "aws_s3_bucket" "b" {\n bucket = "x"\n}\n'
    assert validate_files({"main.tf": ok}, "aws", region="eu-west-1")
    with pytest.raises(ValueError):
        validate_files({"main.tf": ok}, "aws", region="us-east-1")
    var = 'variable "dora_region" {\n type = string\n}\nprovider "aws" {\n region = var.dora_region\n}\n'
    assert validate_files({"main.tf": var}, "aws", region="ap-south-1")
    res = 'resource "aws_s3_bucket" "b" {\n bucket = "x"\n region = "us-west-2"\n}\n'
    with pytest.raises(ValueError):
        validate_files({"main.tf": res}, "aws", region="us-east-1")
    cf = 'provider "aws" {\n alias = "cf"\n region = "us-east-1"\n}\n'
    assert validate_files({"main.tf": cf}, "aws", region="eu-west-1")
    bad = 'provider "aws" {\n region = "us-east-1"\n}\n'  # un-aliased override of the bound region
    with pytest.raises(ValueError):
        validate_files({"main.tf": bad}, "aws", region="eu-west-1")
    az = 'resource "azurerm_resource_group" "r" {\n name = "r"\n location = "West Europe"\n}\n'
    assert validate_files({"main.tf": az}, "azure", region="westeurope")
    with pytest.raises(ValueError):
        validate_files({"main.tf": az}, "azure", region="eastus")
    gz = 'resource "google_compute_instance" "i" {\n zone = "europe-west1-b"\n}\n'
    assert validate_files({"main.tf": gz}, "gcp", region="europe-west1")
    with pytest.raises(ValueError):
        validate_files({"main.tf": gz}, "gcp", region="us-central1")


def test_provider_account_binding_in_policy():
    with pytest.raises(ValueError):
        validate_files({"main.tf": 'resource "azurerm_resource_group" "r" {\n name="r"\n}\n'}, "aws")
    with pytest.raises(ValueError):
        validate_files({"main.tf": 'resource "aws_s3_bucket" "b" {\n bucket="x"\n}\n'}, "azure")
