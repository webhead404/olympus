# Lab detection content

Elastic's prebuilt rules are installed and enabled by OS through `detect.enable_prebuilt_rules` in
`deploy/config.yml` (the `LinuxDR` / `WindowsDR` / `MacOSDR` flags of elastic-container).

Put your own rules here as Kibana NDJSON exports (Security → Rules → Export):

- `detect/rules/*.ndjson` is imported into every lab, overwriting rules with the same `rule_id`.
- Files in subfolders load only when a scenario lists them, e.g.
  `vars.detection_rule_files: [ransomware/shadow-copy.ndjson]`.

Re-import without rebuilding: `OLYMPUS_TAGS=elastomic_stack vagrant provision elastomic`.
