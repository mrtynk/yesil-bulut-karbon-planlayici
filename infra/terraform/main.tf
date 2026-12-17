terraform {
  required_version = ">= 1.6"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.4" }
  }
}

# Ev bölgesi: planlayıcı, DynamoDB, SNS ve Lambda'lar burada. Batch her aday bölgede.
provider "aws" {
  region = var.home_region
  default_tags {
    tags = { Project = "green-scheduler", Owner = var.owner }
  }
}

data "aws_caller_identity" "me" {}

locals {
  name       = "green"
  account_id = data.aws_caller_identity.me.account_id
  regions    = join(",", var.regions)
}

# ---------------------------------------------------------------- Batch (çok bölge)
resource "aws_iam_role" "batch_exec" {
  name = "${local.name}-batch-exec"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "batch_exec" {
  role       = aws_iam_role.batch_exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

module "batch" {
  source             = "./modules/batch_region"
  for_each           = toset(var.regions)
  region             = each.value
  name               = local.name
  execution_role_arn = aws_iam_role.batch_exec.arn
  job_source_b64     = filebase64("${path.module}/../../workload/job.py")
  max_vcpus          = var.max_vcpus_per_region
}

# ---------------------------------------------------------------- Veri
resource "aws_dynamodb_table" "jobs" {
  name         = "${local.name}-jobs"
  billing_mode = "PAY_PER_REQUEST" # boşta ücret yok
  hash_key     = "job_id"

  attribute {
    name = "job_id"
    type = "S"
  }
  attribute {
    name = "status"
    type = "S"
  }
  attribute {
    name = "created_at"
    type = "S"
  }

  global_secondary_index {
    name            = "status-index"
    projection_type = "ALL"
    key_schema {
      attribute_name = "status"
      key_type       = "HASH"
    }
    key_schema {
      attribute_name = "created_at"
      key_type       = "RANGE"
    }
  }
}

resource "aws_dynamodb_table" "carbon" {
  name         = "${local.name}-carbon-log"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "region"
  range_key    = "ts"

  attribute {
    name = "region"
    type = "S"
  }
  attribute {
    name = "ts"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
}

# API anahtarı kodda/Terraform'da değil, SSM'de saklanır. Değeri sonradan CLI ile girilir:
#   aws ssm put-parameter --name /green/electricitymaps-key --type SecureString --overwrite --value <ANAHTAR>
resource "aws_ssm_parameter" "em_key" {
  name  = "/${local.name}/electricitymaps-key"
  type  = "SecureString"
  value = "CHANGE_ME"
  lifecycle {
    ignore_changes = [value]
  }
}

# ---------------------------------------------------------------- Bildirim ve bütçe
resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_budgets_budget" "monthly" {
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = var.budget_usd
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}

# ---------------------------------------------------------------- Lambda'lar
data "archive_file" "src" {
  type        = "zip"
  source_dir  = "${path.module}/../../src"
  output_path = "${path.module}/build/src.zip"
  excludes    = ["**/__pycache__/**"]
}

resource "aws_iam_role" "lambda" {
  name = "${local.name}-lambda"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "lambda_logs" {
  role       = aws_iam_role.lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

# En az yetki: sadece bu projenin tablolarına, kuyruklarına ve etiketli makinelerine erişim.
resource "aws_iam_role_policy" "lambda" {
  role = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:GetItem", "dynamodb:Query", "dynamodb:Scan"]
        Resource = [aws_dynamodb_table.jobs.arn, "${aws_dynamodb_table.jobs.arn}/index/*", aws_dynamodb_table.carbon.arn]
      },
      {
        Effect = "Allow"
        Action = ["batch:SubmitJob", "batch:TagResource"]
        Resource = [
          "arn:aws:batch:*:${local.account_id}:job-queue/${local.name}-queue",
          "arn:aws:batch:*:${local.account_id}:job-definition/${local.name}-job*",
          "arn:aws:batch:*:${local.account_id}:job/*",
        ]
      },
      { Effect = "Allow", Action = ["batch:DescribeJobs"], Resource = "*" },
      { Effect = "Allow", Action = ["ssm:GetParameter"], Resource = aws_ssm_parameter.em_key.arn },
      { Effect = "Allow", Action = ["sns:Publish"], Resource = aws_sns_topic.alerts.arn },
      { Effect = "Allow", Action = ["ec2:DescribeInstances", "cloudwatch:GetMetricStatistics"], Resource = "*" },
      {
        Effect    = "Allow"
        Action    = ["ec2:StopInstances", "ec2:StartInstances", "ec2:ModifyInstanceAttribute"]
        Resource  = "arn:aws:ec2:*:${local.account_id}:instance/*"
        Condition = { StringEquals = { "aws:ResourceTag/GreenScheduler" = "managed" } }
      },
    ]
  })
}

locals {
  common_env = {
    JOBS_TABLE     = aws_dynamodb_table.jobs.name
    CARBON_TABLE   = aws_dynamodb_table.carbon.name
    REGIONS        = local.regions
    SHADOW_REGIONS = join(",", var.shadow_regions)
    HOME_REGION    = var.home_region
    SNS_TOPIC_ARN  = aws_sns_topic.alerts.arn
    JOB_QUEUE      = "${local.name}-queue"
    JOB_DEFINITION = "${local.name}-job"
  }
  functions = {
    submit = { handler = "green_scheduler.handlers.submit.handler", timeout = 30, env = {} }
    planner = {
      handler = "green_scheduler.handlers.planner.handler", timeout = 120
      env = {
        EM_API_KEY_PARAM = aws_ssm_parameter.em_key.name
        TICK_MINUTES     = tostring(var.planner_every_minutes)
        TOLERANCE        = "0.05"
        MIN_SAVING_G     = tostring(var.min_saving_g)
      }
    }
    reaper = {
      handler = "green_scheduler.handlers.reaper.handler", timeout = 600
      env = {
        REAPER_REGIONS   = local.regions
        IDLE_MINUTES     = tostring(var.idle_minutes)
        IDLE_CPU_PERCENT = "5"
        DRY_RUN          = tostring(var.reaper_dry_run)
      }
    }
  }
}

resource "aws_lambda_function" "fn" {
  for_each         = local.functions
  function_name    = "${local.name}-${each.key}"
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.12"
  handler          = each.value.handler
  filename         = data.archive_file.src.output_path
  source_code_hash = data.archive_file.src.output_base64sha256
  timeout          = each.value.timeout
  memory_size      = 256
  environment {
    variables = merge(local.common_env, each.value.env)
  }
}

resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.functions
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 14
}

# ---------------------------------------------------------------- Zamanlayıcı (EventBridge Scheduler)
resource "aws_iam_role" "scheduler" {
  name = "${local.name}-scheduler"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "scheduler.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = [aws_lambda_function.fn["planner"].arn, aws_lambda_function.fn["reaper"].arn] }]
  })
}

resource "aws_scheduler_schedule" "planner" {
  name                = "${local.name}-planner"
  schedule_expression = "rate(${var.planner_every_minutes} minutes)"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.fn["planner"].arn
    role_arn = aws_iam_role.scheduler.arn
  }
}

resource "aws_scheduler_schedule" "reaper" {
  name                = "${local.name}-reaper"
  schedule_expression = "rate(15 minutes)"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.fn["reaper"].arn
    role_arn = aws_iam_role.scheduler.arn
  }
}

# ---------------------------------------------------------------- Demo: kasıtlı boşta bırakılan VM
data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_instance" "idle_demo" {
  count         = var.create_idle_demo_vm ? 1 : 0
  ami           = data.aws_ssm_parameter.al2023.value
  instance_type = var.idle_demo_vm_type
  tags = {
    Name                    = "${local.name}-idle-demo"
    GreenScheduler          = "managed"
    "GreenScheduler:OnIdle" = var.idle_demo_vm_on_idle
  }
}
