variable "arch" {
  type        = string
  default     = "x86_64"
  description = "x86_64 or aarch64."
  validation {
    condition     = contains(["x86_64", "aarch64"], var.arch)
    error_message = "The arch must be x86_64 or aarch64."
  }
}

variable "rocky_major" {
  type        = string
  default     = "9"
  description = "Rocky Linux major release; the -latest boot ISO and CHECKSUM track its newest point release."
}

variable "flavor" {
  type        = string
  default     = "rocky9"
  description = "rocky9 = plain victim/redops base; elastomic = + Docker and pre-pulled Elastic images."
  validation {
    condition     = contains(["rocky9", "elastomic"], var.flavor)
    error_message = "The flavor must be rocky9 or elastomic."
  }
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
