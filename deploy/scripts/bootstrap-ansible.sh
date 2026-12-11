#!/usr/bin/env bash
# Installs a pinned Ansible into a venv inside the Linux guest so `ansible_local` never depends on
# the distro's ansible package (or on Ansible being on the host). Idempotent: a box baked by
# packer/ already has the venv and this exits in a second.
set -euo pipefail

VENV="${OLYMPUS_ANSIBLE_VENV:-/opt/olympus/ansible}"
ANSIBLE_CORE_SPEC="${OLYMPUS_ANSIBLE_CORE_SPEC:-ansible-core>=2.18,<2.20}"
REQS="${OLYMPUS_ANSIBLE_REQUIREMENTS:-/olympus/ansible/requirements.yml}"
STAMP="${VENV}/.olympus-requirements.sha256"

have() { command -v "$1" >/dev/null 2>&1; }

if [ ! -x "${VENV}/bin/ansible-playbook" ]; then
  echo "[olympus] installing ansible-core into ${VENV}"
  if have apt-get; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq python3 python3-venv python3-pip git curl >/dev/null
    PY=python3
  elif have dnf; then
    # EL9's default python3 is 3.9; the Ansible controller needs >= 3.11.
    dnf install -y -q python3.12 python3.12-pip git-core curl >/dev/null
    PY=python3.12
  else
    echo "[olympus] unsupported guest: need apt-get or dnf" >&2
    exit 1
  fi
  mkdir -p "$(dirname "${VENV}")"
  "${PY}" -m venv "${VENV}"
  "${VENV}/bin/pip" install -q --upgrade pip
  "${VENV}/bin/pip" install -q "${ANSIBLE_CORE_SPEC}"
fi

# passlib backs the password_hash filter (decoy accounts). Check separately so boxes baked
# before it was added get it too.
"${VENV}/bin/python" -c 'import passlib' 2>/dev/null || "${VENV}/bin/pip" install -q passlib

if [ -f "${REQS}" ]; then
  want="$(sha256sum "${REQS}" | cut -d' ' -f1)"
  have_sum="$(cat "${STAMP}" 2>/dev/null || true)"
  if [ "${want}" != "${have_sum}" ]; then
    echo "[olympus] installing Ansible collections from ${REQS}"
    "${VENV}/bin/ansible-galaxy" collection install -r "${REQS}" -p /usr/share/ansible/collections >/dev/null
    echo "${want}" > "${STAMP}"
  fi
fi
echo "[olympus] ansible ready: $("${VENV}/bin/ansible-playbook" --version | head -1)"
