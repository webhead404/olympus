# frozen_string_literal: true

# Default provider: VMware Workstation (Windows/Linux) and VMware Fusion (macOS, incl. Apple Silicon).
# Requires the vagrant-vmware-desktop plugin and the Vagrant VMware Utility service.
#   vagrant plugin install vagrant-vmware-desktop
#   https://developer.hashicorp.com/vagrant/install/vmware
Olympus::Providers.register('vmware_desktop') do |node, name, vm, cfg|
  node.vm.provider :vmware_desktop do |v|
    v.vmx['displayName'] = "#{cfg.dig('lab', 'name')}.#{name}"
    v.vmx['memsize'] = vm['memory'].to_s
    v.vmx['numvcpus'] = vm['cpus'].to_s
    v.gui = !cfg.dig('provider', 'headless')
    v.linked_clone = cfg.dig('provider', 'linked_clones')
  end
end
