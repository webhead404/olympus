# frozen_string_literal: true

# Resolves the Olympus variable surface: config.yml <- config.local.yml <- scenario,
# generates per-deploy secrets, picks a provider, and writes .state/resolved.json so the
# CLI (and anything else) sees exactly what Vagrant deployed. Pure Ruby stdlib: runs in
# Vagrant's embedded Ruby with no gems.

require 'yaml'
require 'json'
require 'securerandom'
require 'ipaddr'
require 'fileutils'
require 'rbconfig'

module Olympus
  DEPLOY_DIR = File.expand_path('..', __dir__)
  REPO_ROOT  = File.expand_path('..', DEPLOY_DIR)
  STATE_DIR  = File.join(DEPLOY_DIR, '.state')
  SCENARIO_DIR = File.join(REPO_ROOT, 'scenarios')

  PROVIDERS = %w[vmware_desktop virtualbox libvirt qemu parallels].freeze
  LINUX_ROLES = %w[common docker elastomic_stack elastic_agent beats atomic_red_team caldera
                   caldera_agent victim_services].freeze
  WINDOWS_MODULES = %w[lab_network windows_hardening windows_audit_policy sysmon elastic_agent_enroll
                       atomic_red_team caldera_agent].freeze

  class ConfigError < StandardError; end

  module_function

  def deep_merge(base, over)
    return over unless base.is_a?(Hash) && over.is_a?(Hash)

    base.merge(over) { |_k, a, b| deep_merge(a, b) }
  end

  def load_yaml(path)
    return {} unless File.exist?(path)

    data = YAML.safe_load(File.read(path), aliases: false) || {}
    raise ConfigError, "#{path} must be a YAML mapping" unless data.is_a?(Hash)

    data
  end

  def scenario_path(name)
    File.join(SCENARIO_DIR, "#{name}.yml")
  end

  # A scenario is a declarative bundle (see scenarios/README.md). It maps onto the config:
  #   hosts           -> which VMs are enabled (others disabled)
  #   roles_enabled   -> allow-list applied to every VM's roles/modules
  #   roles_disabled  -> deny-list
  #   versions / vars / vms / detect -> deep-merged over the config
  def apply_scenario(cfg, name)
    path = scenario_path(name)
    raise ConfigError, "Unknown scenario '#{name}' (no #{path})" unless File.exist?(path)

    sc = load_yaml(path)
    cfg = deep_merge(cfg, 'versions' => sc['versions'] || {}, 'vars' => sc['vars'] || {},
                          'vms' => sc['vms'] || {}, 'detect' => sc['detect'] || {})
    if sc['hosts']
      unknown = sc['hosts'] - cfg['vms'].keys
      raise ConfigError, "Scenario #{name} names unknown hosts: #{unknown.join(', ')}" unless unknown.empty?

      cfg['vms'].each { |vm_name, vm| vm['enabled'] = sc['hosts'].include?(vm_name) }
    end
    %w[atomic_techniques caldera_adversary].each do |k|
      cfg['vars'][k] = sc[k] if sc.key?(k)
    end
    cfg['scenario'] = {
      'name' => name,
      'description' => sc['description'],
      'roles_enabled' => sc['roles_enabled'],
      'roles_disabled' => sc['roles_disabled'] || []
    }
    cfg
  end

  def filter_roles(list, scenario)
    list = Array(list).dup
    if scenario
      list &= scenario['roles_enabled'] if scenario['roles_enabled'] && !scenario['roles_enabled'].empty?
      list -= scenario['roles_disabled']
    end
    list
  end

  def validate!(cfg)
    net = IPAddr.new(cfg.dig('lab', 'network_cidr'))
    seen = {}
    cfg['vms'].each do |name, vm|
      ip = vm['ip'] or raise ConfigError, "vms.#{name}.ip is required"
      raise ConfigError, "vms.#{name}.ip #{ip} is outside lab.network_cidr #{net}/#{net.prefix}" unless net.include?(IPAddr.new(ip))
      raise ConfigError, "vms.#{name}.ip #{ip} duplicates vms.#{seen[ip]}" if seen[ip]

      seen[ip] = name
      allowed = vm['os'] == 'windows' ? WINDOWS_MODULES : LINUX_ROLES
      key = vm['os'] == 'windows' ? 'modules' : 'roles'
      bad = Array(vm[key]) - allowed
      raise ConfigError, "vms.#{name}.#{key} has unknown entries: #{bad.join(', ')}" unless bad.empty?
    end
    unless cfg.dig('vms', 'elastomic', 'enabled')
      warn '[olympus] elastomic is disabled: victims will skip Fleet enrollment.'
    end
  end

  def load(scenario: ENV['OLYMPUS_SCENARIO'])
    cfg = load_yaml(File.join(DEPLOY_DIR, 'config.yml'))
    cfg = deep_merge(cfg, load_yaml(File.join(DEPLOY_DIR, 'config.local.yml')))
    cfg['vars'] ||= {}
    cfg = apply_scenario(cfg, scenario) if scenario && !scenario.empty?
    validate!(cfg)

    sc = cfg['scenario']
    caldera_on = cfg['vars']['caldera_agent'] && cfg.dig('vms', 'redops', 'enabled')
    cfg['vms'].each do |_name, vm|
      key = vm['os'] == 'windows' ? 'modules' : 'roles'
      list = filter_roles(vm[key], sc)
      list << 'caldera_agent' if caldera_on && !list.include?('caldera') && !list.include?('caldera_agent') &&
                                 list.include?('atomic_red_team')
      vm[key] = list
    end
    cfg['secrets'] = secrets
    cfg['host_arch'] = host_arch
    cfg
  end

  # ---- secrets -----------------------------------------------------------------------------

  def secrets
    path = File.join(STATE_DIR, 'secrets.json')
    existing = File.exist?(path) ? JSON.parse(File.read(path)) : {}
    wanted = {
      'elastic_password' => -> { SecureRandom.alphanumeric(24) },
      'kibana_password' => -> { SecureRandom.alphanumeric(24) },
      'kibana_encryption_key' => -> { SecureRandom.hex(32) },
      'samba_decoy_password' => -> { "Summer#{rand(2015..2025)}!" }, # deliberately weak: it's bait
      'caldera_admin_password' => -> { SecureRandom.alphanumeric(20) },
      'caldera_api_key_red' => -> { SecureRandom.alphanumeric(32) },
      'caldera_api_key_blue' => -> { SecureRandom.alphanumeric(32) },
      'caldera_encryption_key' => -> { SecureRandom.alphanumeric(32) },
      'caldera_crypt_salt' => -> { SecureRandom.alphanumeric(32) }
    }
    changed = false
    wanted.each do |k, gen|
      next if existing[k]

      existing[k] = gen.call
      changed = true
    end
    if changed
      FileUtils.mkdir_p(STATE_DIR)
      File.write(path, JSON.pretty_generate(existing))
      File.chmod(0o600, path) rescue nil
    end
    existing
  end

  # ---- host / provider detection -----------------------------------------------------------

  def host_os
    case RbConfig::CONFIG['host_os']
    when /darwin/ then 'macos'
    when /mswin|mingw|cygwin/ then 'windows'
    else 'linux'
    end
  end

  def host_arch
    cpu = RbConfig::CONFIG['host_cpu']
    if host_os == 'macos' && cpu !~ /arm|aarch64/
      # Vagrant may run under Rosetta on Apple Silicon; ask the kernel.
      cpu = 'arm64' if `sysctl -n hw.optional.arm64 2>/dev/null`.strip == '1'
    end
    cpu =~ /arm|aarch64/ ? 'arm64' : 'amd64'
  end

  def plugin_installed?(name)
    return Vagrant.has_plugin?(name) if defined?(Vagrant) && Vagrant.respond_to?(:has_plugin?)

    false
  end

  def choose_provider(cfg)
    explicit = ENV['VAGRANT_DEFAULT_PROVIDER']
    return explicit if explicit && !explicit.empty?

    want = cfg.dig('provider', 'default') || 'auto'
    return want unless want == 'auto'

    arm_mac = host_os == 'macos' && host_arch == 'arm64'
    return 'vmware_desktop' if plugin_installed?('vagrant-vmware-desktop')
    return 'parallels' if arm_mac && plugin_installed?('vagrant-parallels')
    return 'libvirt' if host_os == 'linux' && plugin_installed?('vagrant-libvirt')
    return 'qemu' if arm_mac && plugin_installed?('vagrant-qemu')

    'virtualbox'
  end

  def write_resolved(cfg, provider)
    FileUtils.mkdir_p(STATE_DIR)
    public_cfg = cfg.reject { |k, _| k == 'secrets' }
    public_cfg['provider_selected'] = provider
    public_cfg['host_os'] = host_os
    File.write(File.join(STATE_DIR, 'resolved.json'), JSON.pretty_generate(public_cfg))
  end
end
