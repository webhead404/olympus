# Shared values for every box. Each build directory declares the variables it uses; pass this file
# to any of them:  packer build -var-file=../common/olympus.pkrvars.hcl -only='vmware-iso.*' .
# (Packer only warns about values here that a given directory does not declare.)

arch            = "x86_64" # x86_64 | aarch64  (aarch64 = native Apple Silicon / ARM hosts)
headless        = true
output_dir      = "../_output"
box_version     = "2026.12.0"
elastic_version = "9.5.7" # elastomic pre-pulls these images; keep in step with deploy/config.yml

# QEMU on ARM needs UEFI firmware. Homebrew: /opt/homebrew/share/qemu/edk2-aarch64-code.fd
qemu_efi_aarch64 = "/usr/share/AAVMF/AAVMF_CODE.fd"
qemu_accelerator = "kvm" # kvm (Linux) | hvf (macOS) | tcg (emulation, slow)
