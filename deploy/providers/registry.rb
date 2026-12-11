# frozen_string_literal: true

module Olympus
  # Each providers/<name>.rb registers a block that applies per-VM settings for that hypervisor.
  # All registered providers are configured on every VM; Vagrant only acts on the one in use,
  # so `vagrant up --provider X` works without editing anything.
  module Providers
    @blocks = {}

    def self.register(name, &blk)
      @blocks[name] = blk
    end

    def self.configure_all(node, name, vm, cfg)
      @blocks.each_value { |blk| blk.call(node, name, vm, cfg) }
    end

    def self.names
      @blocks.keys
    end
  end
end
