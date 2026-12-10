# Пакування функцій під час plan/apply:
#  * шар (layer) - залежності з functions/requirements.txt + CA-бандл RDS (build_layer.sh),
#  * код - уміст functions/src, один архів для всіх трьох функцій (різні handler).

locals {
  functions_dir = abspath("${path.module}/../functions")
  build_dir     = abspath("${path.module}/../build")
}

data "external" "layer" {
  program = [
    "bash", "${local.functions_dir}/build_layer.sh",
    "${local.build_dir}/layer",
    "3.12",
    var.lambda_architecture == "arm64" ? "manylinux2014_aarch64" : "manylinux2014_x86_64",
  ]
}

data "archive_file" "layer" {
  type        = "zip"
  source_dir  = data.external.layer.result.dir
  excludes    = [".hash"]
  output_path = "${local.build_dir}/layer.zip"
}

data "archive_file" "code" {
  type        = "zip"
  source_dir  = "${local.functions_dir}/src"
  excludes    = ["**/__pycache__/**", "**/*.pyc"]
  output_path = "${local.build_dir}/code.zip"
}

resource "aws_lambda_layer_version" "deps" {
  layer_name               = "${var.project_name}-deps"
  filename                 = data.archive_file.layer.output_path
  source_code_hash         = data.archive_file.layer.output_base64sha256
  compatible_runtimes      = ["python3.12"]
  compatible_architectures = [var.lambda_architecture]
}
