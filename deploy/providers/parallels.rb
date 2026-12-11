# frozen_string_literal: true

# Optional paid premium for Apple Silicon Macs. vagrant plugin install vagrant-parallels
Olympus::Providers.register('parallels') do |node, name, vm, cfg|
  node.vm.provider :parallels do |prl|
    prl.name = "#{cfg.dig('lab', 'name')}.#{name}"
    prl.memory = vm['memory']
    prl.cpus = vm['cpus']
    prl.linked_clone = cfg.dig('provider', 'linked_clones')
    prl.update_guest_tools = false
  end
end
