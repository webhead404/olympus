# frozen_string_literal: true

require 'ipaddr'

# FOSS option for Apple Silicon (and plain QEMU elsewhere). vagrant plugin install vagrant-qemu
# vagrant-qemu does not configure private networks: Olympus attaches a shared multicast socket NIC
# with a deterministic MAC to every VM, and scripts/qemu-lab-nic.sh assigns the VM's lab IP to it.
Olympus::Providers.register('qemu') do |node, name, vm, cfg|
  index = cfg['vms'].keys.index(name)
  mac = format('52:54:00:4f:4c:%02x', index + 10)
  node.vm.provider :qemu do |q, override|
    # No host shared-folder driver here: push the repo with rsync instead.
    override.vm.synced_folder '..', '/olympus', type: 'rsync', rsync__exclude: Olympus::RSYNC_EXCLUDES if vm['os'] == 'linux'
    q.memory = "#{vm['memory']}M"
    q.smp = "cpus=#{vm['cpus']},sockets=1,cores=#{vm['cpus']},threads=1"
    q.ssh_port = 50_022 + index
    q.extra_netdev_args = 'net=10.0.2.0/24,dhcpstart=10.0.2.15'
    q.extra_qemu_args = ['-netdev', 'socket,id=lab,mcast=230.0.0.1:1234',
                         '-device', "virtio-net-pci,netdev=lab,mac=#{mac}"]
    if vm['os'] == 'linux'
      override.vm.provision 'qemu-lab-nic', type: 'shell', before: :all, path: 'scripts/qemu-lab-nic.sh',
                                            env: { 'LAB_MAC' => mac, 'LAB_IP' => vm['ip'],
                                                   'LAB_PREFIX' => IPAddr.new(cfg.dig('lab', 'network_cidr')).prefix.to_s }
    end
  end
end
