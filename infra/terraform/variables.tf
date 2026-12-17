variable "home_region" {
  description = "Planlayıcının ve karşılaştırma senaryosunun (tek bölge) bölgesi"
  type        = string
  default     = "eu-central-1"
}

variable "regions" {
  description = "İşlerin çalışabileceği aday bölgeler (src/green_scheduler/regions.py ile aynı olmalı)"
  type        = list(string)
  default     = ["eu-central-1", "eu-north-1", "eu-west-3", "eu-west-1"]
}

variable "owner" {
  description = "Kaynak etiketi (ör. öğrenci numarası)"
  type        = string
  default     = "231118070"
}

variable "alert_email" {
  description = "Bütçe ve sistem uyarılarının gideceği e-posta"
  type        = string
}

variable "budget_usd" {
  description = "Aylık bütçe uyarı sınırı (USD)"
  type        = string
  default     = "5"
}

variable "max_vcpus_per_region" {
  type    = number
  default = 4
}

variable "planner_every_minutes" {
  type    = number
  default = 5
}

variable "idle_minutes" {
  type    = number
  default = 30
}

variable "reaper_dry_run" {
  description = "true: boşta makineleri sadece raporla, kapatma"
  type        = bool
  default     = false
}

variable "create_idle_demo_vm" {
  description = "Boşta kaynak tespitini göstermek için bir EC2 makinesi aç"
  type        = bool
  default     = true
}

variable "idle_demo_vm_type" {
  type    = string
  default = "t3.small"
}

variable "idle_demo_vm_on_idle" {
  description = "stop veya downsize"
  type        = string
  default     = "downsize"
}
