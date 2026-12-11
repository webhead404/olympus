variable "arch" {
  type        = string
  default     = "x86_64"
  description = "x86_64 or aarch64."
  validation {
    condition     = contains(["x86_64", "aarch64"], var.arch)
    error_message = "The arch must be x86_64 or aarch64."
  }
}

variable "flavor" {
  type        = string
  default     = "ubuntu"
  description = "ubuntu = plain victim/redops base; elastomic = + Docker and pre-pulled Elastic images."
  validation {
    condition     = contains(["ubuntu", "elastomic"], var.flavor)
    error_message = "The flavor must be ubuntu or elastomic."
  }
}

variable "ubuntu_version" {
  type        = string
  default     = "24.04.5"
  description = "Point release of the Ubuntu LTS live-server ISO."
}

variable "elastic_version" {
  type        = string
  default     = "9.5.7"
  description = "Elastic images pre-pulled into the elastomic flavor."
}

variable "headless" {
  type    = bool
  default = true
}

variable "cpus" {
  type    = number
  default = 2
}

variable "memory" {
  type    = number
  default = 4096
}

variable "output_dir" {
  type    = string
  default = "../_output"
}

variable "box_version" {
  type    = string
  default = "0.0.0"
}

variable "qemu_efi_aarch64" {
  type    = string
  default = "/usr/share/AAVMF/AAVMF_CODE.fd"
}

variable "qemu_accelerator" {
  type    = string
  default = "kvm"
}
