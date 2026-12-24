variable "arch" {
  type        = string
  default     = "x86_64"
  description = "x86_64 or aarch64 (ARM64 Windows 11 for Apple Silicon via VMware Fusion)."
  validation {
    condition     = contains(["x86_64", "aarch64"], var.arch)
    error_message = "The arch must be x86_64 or aarch64."
  }
}

# Microsoft does not publish a stable direct URL/checksum for the Windows 11 Enterprise Evaluation
# ISO. Download it from https://www.microsoft.com/evalcenter/evaluate-windows-11-enterprise (x64)
# or build an ARM64 ISO (see packer/README.md), drop it in packer/_iso/, and set the checksum.
variable "iso_url" {
  type    = string
  default = "../_iso/windows11-enterprise-eval-x86_64.iso"
}

variable "iso_checksum" {
  type        = string
  default     = "none"
  description = "sha256:<hash> of the ISO. 'none' skips verification — set it for reproducible builds."
}

variable "image_index" {
  type        = number
  default     = 1
  description = "Index of the edition inside install.wim (1 on the single-edition Evaluation ISO)."
}

variable "windows_update" {
  type        = bool
  default     = false
  description = "Install pending Windows updates during the build (adds 30-90 min)."
}

variable "elastic_version" {
  type        = string
  default     = null
  description = "Unused here; declared so the shared olympus.pkrvars.hcl applies cleanly."
}

variable "qemu_efi_aarch64" {
  type        = string
  default     = null
  description = "Unused here (the QEMU Windows build is x86_64 only); declared for the shared var file."
}

variable "qemu_accelerator" {
  type        = string
  default     = null
  description = "QEMU accelerator: kvm (Linux), hvf (macOS) or tcg (emulation, slow)."
}

variable "qemu_efi_x86_64_code" {
  type        = string
  default     = "/usr/share/OVMF/OVMF_CODE_4M.fd"
  description = "OVMF firmware code (no Secure Boot) for the QEMU build."
}

variable "qemu_efi_x86_64_vars" {
  type        = string
  default     = "/usr/share/OVMF/OVMF_VARS_4M.fd"
  description = "OVMF variable store template for the QEMU build."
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

variable "disk_size" {
  type    = number
  default = 81920
}

variable "output_dir" {
  type    = string
  default = "../_output"
}

variable "box_version" {
  type    = string
  default = "0.0.0"
}
