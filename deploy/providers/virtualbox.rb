# frozen_string_literal: true

# x86 compatibility fallback. No plugin needed. VirtualBox 7.1+ also runs on Apple Silicon,
# but only with arm64 guests — Olympus treats VMware as the primary path there.
Olympus::Providers.register('virtualbox') do |node, name, vm, cfg|
  node.vm.provider :virtualbox do |vb|
    vb.name = "#{cfg.dig('lab', 'name')}.#{name}"
    vb.memory = vm['memory']
    vb.cpus = vm['cpus']
    vb.gui = !cfg.dig('provider', 'headless')
    vb.linked_clone = cfg.dig('provider', 'linked_clones')
    vb.customize ['modifyvm', :id, '--cableconnected1', 'on']
    vb.customize ['modifyvm', :id, '--clipboard-mode', 'bidirectional'] if vm['os'] == 'windows'
  end
end
