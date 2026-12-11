# frozen_string_literal: true

# Recommended for Linux power users (KVM). vagrant plugin install vagrant-libvirt
Olympus::Providers.register('libvirt') do |node, name, vm, cfg|
  node.vm.provider :libvirt do |lv, override|
    # No host shared-folder driver here: push the repo with rsync instead.
    override.vm.synced_folder '..', '/olympus', type: 'rsync', rsync__exclude: Olympus::RSYNC_EXCLUDES if vm['os'] == 'linux'
    lv.default_prefix = "#{cfg.dig('lab', 'name')}_"
    lv.memory = vm['memory']
    lv.cpus = vm['cpus']
    lv.cpu_mode = 'host-passthrough'
    if vm['os'] == 'windows'
      lv.machine_type = 'q35'
      lv.tpm_model = 'tpm-crb'
      lv.tpm_type = 'emulator'
      lv.tpm_version = '2.0'
    end
  end
end
