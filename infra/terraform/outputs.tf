output "jobs_table" { value = aws_dynamodb_table.jobs.name }
output "carbon_table" { value = aws_dynamodb_table.carbon.name }
output "submit_function" { value = aws_lambda_function.fn["submit"].function_name }
output "planner_function" { value = aws_lambda_function.fn["planner"].function_name }
output "batch_queues" { value = { for r, m in module.batch : r => m.job_queue } }
output "idle_demo_instance" { value = try(aws_instance.idle_demo[0].id, null) }
output "set_api_key_command" {
  value = "aws ssm put-parameter --region ${var.home_region} --name ${aws_ssm_parameter.em_key.name} --type SecureString --overwrite --value <ELECTRICITY_MAPS_ANAHTARI>"
}
