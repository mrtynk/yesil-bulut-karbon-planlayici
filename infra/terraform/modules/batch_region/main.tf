# Tek bir AWS bölgesinde AWS Batch (Fargate) kurulumu.
# AWS provider 6.x'teki kaynak düzeyindeki "region" argümanı sayesinde aynı modül
# for_each ile birden fazla bölgeye kurulur (bölge başına ayrı provider tanımı gerekmez).

variable "region" { type = string }
variable "name" { type = string }
variable "execution_role_arn" { type = string }
variable "job_source_b64" { type = string }
variable "max_vcpus" {
  type    = number
  default = 4
}

data "aws_vpc" "default" {
  region  = var.region
  default = true
}

data "aws_subnets" "default" {
  region = var.region
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

# İşler dışarıdan bağlantı kabul etmez; sadece imaj çekmek ve log yazmak için çıkış izni.
resource "aws_security_group" "batch" {
  region      = var.region
  name        = "${var.name}-batch"
  description = "Green scheduler Fargate isleri (sadece cikis)"
  vpc_id      = data.aws_vpc.default.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_cloudwatch_log_group" "jobs" {
  region            = var.region
  name              = "/aws/batch/${var.name}"
  retention_in_days = 7
}

resource "aws_batch_compute_environment" "fargate" {
  region = var.region
  name   = "${var.name}-fargate"
  type   = "MANAGED"

  compute_resources {
    type               = "FARGATE"
    max_vcpus          = var.max_vcpus # maliyet tavanı: aynı anda en fazla bu kadar vCPU
    subnets            = data.aws_subnets.default.ids
    security_group_ids = [aws_security_group.batch.id]
  }
}

resource "aws_batch_job_queue" "queue" {
  region   = var.region
  name     = "${var.name}-queue"
  state    = "ENABLED"
  priority = 1

  compute_environment_order {
    order               = 1
    compute_environment = aws_batch_compute_environment.fargate.arn
  }
}

resource "aws_batch_job_definition" "job" {
  region                = var.region
  name                  = "${var.name}-job"
  type                  = "container"
  platform_capabilities = ["FARGATE"]

  container_properties = jsonencode({
    # Herkese açık resmi Python imajı (ECR Public): ayrı imaj derlemeye gerek yok.
    image = "public.ecr.aws/docker/library/python:3.12-slim"
    # İş kodu (workload/job.py) ortam değişkeninde base64 olarak gelir.
    command = ["python", "-c", "import base64,os;exec(base64.b64decode(os.environ['JOB_SRC']))"]
    environment = [
      { name = "JOB_SRC", value = var.job_source_b64 },
      { name = "WORK_SECONDS", value = "300" },
    ]
    resourceRequirements = [
      { type = "VCPU", value = "1" },
      { type = "MEMORY", value = "2048" },
    ]
    executionRoleArn             = var.execution_role_arn
    networkConfiguration         = { assignPublicIp = "ENABLED" }
    fargatePlatformConfiguration = { platformVersion = "LATEST" }
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.jobs.name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "job"
      }
    }
  })

  retry_strategy {
    attempts = 1
  }

  timeout {
    attempt_duration_seconds = 3600
  }
}

output "job_queue" { value = aws_batch_job_queue.queue.name }
output "job_definition" { value = aws_batch_job_definition.job.name }
