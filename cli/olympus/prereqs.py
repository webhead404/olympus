"""`olympus prereqs`: check the host for what a provider and the chosen boxes need, and say how to fix it.

Pure checks over a `Probe` (the only thing that touches the machine), so the logic is testable.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .core import PACKER, REPO

PACKER_MIN = (1, 10)
PACKER_MIN_WINDOWS = (1, 16)  # the CD answer files
PYTHON_MIN = (3, 9)
PYTHON_RECOMMENDED = (3, 11)
WINDOWS_ISO = "windows11-enterprise-eval-x86_64.iso"
OVMF_CODE = "/usr/share/OVMF/OVMF_CODE_4M.fd"
FREE_GB = {"windows11": 100, "elastomic": 40, "rocky9": 30}

HASHICORP = "https://developer.hashicorp.com/{}/install"
# tool -> package names per package manager
PKGS = {
    "xorriso": {"apt": "xorriso", "dnf": "xorriso", "brew": "xorriso"},
    "qemu": {"apt": "qemu-system-x86 qemu-utils", "dnf": "qemu-kvm qemu-img", "brew": "qemu"},
    "ovmf": {"apt": "ovmf", "dnf": "edk2-ovmf"},
    "swtpm": {"apt": "swtpm", "dnf": "swtpm", "brew": "swtpm"},
    "libvirt": {"apt": "libvirt-daemon-system libvirt-clients libvirt-dev dnsmasq-base",
                "dnf": "libvirt libvirt-devel dnsmasq"},
    "rsync": {"apt": "rsync", "dnf": "rsync", "brew": "rsync"},
    "git": {"apt": "git", "dnf": "git", "brew": "git", "winget": "Git.Git"},
    "python": {"apt": "python3", "dnf": "python3", "brew": "python", "winget": "Python.Python.3.12"},
    "virtualbox": {"apt": "virtualbox", "dnf": "VirtualBox", "brew": "--cask virtualbox",
                   "winget": "Oracle.VirtualBox"},
}


@dataclass
class Check:
    label: str
    ok: bool
    fix: str = ""
    required: bool = True
    pkg: str = ""           # PKGS key, so the fixes can be combined into one install command
    note: str = ""          # shown when ok, e.g. a version


@dataclass
class Report:
    section: str
    checks: list[Check] = field(default_factory=list)


class Probe:
    """What the checks ask of the machine. Tests replace it."""

    def __init__(self) -> None:
        self.python = sys.version_info[:3]

    def which(self, name: str) -> str | None:
        return shutil.which(name)

    def exists(self, path: str) -> bool:
        return Path(path).exists()

    def output(self, cmd: list[str]) -> str:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        except (OSError, subprocess.SubprocessError):
            return ""
        return (r.stdout or "") + (r.stderr or "")

    def free_gb(self) -> float:
        return shutil.disk_usage(REPO).free / 2**30

    def can_open(self, path: str) -> bool:
        return os.access(path, os.R_OK | os.W_OK)


def _ver(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return tuple(int(x) for x in m.groups(default="0")) if m else None


def _fmt(v: tuple[int, ...]) -> str:
    return ".".join(str(x) for x in v)


def pkg_manager(os_name: str, p: Probe) -> str:
    if os_name == "macos":
        return "brew"
    if os_name == "windows":
        return "winget"
    return "apt" if p.which("apt-get") else "dnf" if p.which("dnf") else ""


def _fix(pkg: str, pm: str, other: str = "") -> str:
    name = PKGS.get(pkg, {}).get(pm)
    if not name:
        return other or f"install {pkg} with your package manager"
    return {"apt": f"sudo apt install {name}", "dnf": f"sudo dnf install {name}",
            "brew": f"brew install {name}", "winget": f"winget install {name}"}[pm]


def general(os_name: str, arch: str, p: Probe, pm: str) -> Report:
    r = Report("Everything")
    py = p.python
    r.checks.append(Check(f"Python >= {_fmt(PYTHON_MIN)} (running {_fmt(py)})", py >= PYTHON_MIN,
                          _fix("python", pm), pkg="python"))
    if py < PYTHON_RECOMMENDED:
        r.checks.append(Check(f"Python {_fmt(PYTHON_RECOMMENDED)}+ recommended", False,
                              "optional: a newer python3", required=False))
    r.checks.append(Check("git", bool(p.which("git")), _fix("git", pm), pkg="git"))
    r.checks.append(Check("vagrant", bool(p.which("vagrant")), HASHICORP.format("vagrant") + " (HashiCorp repo)"))
    if os_name != "windows":
        r.checks.append(Check("rsync (providers other than VMware sync the repo with it)",
                              bool(p.which("rsync")), _fix("rsync", pm), pkg="rsync"))
    return r


def _plugins(p: Probe) -> str:
    return p.output(["vagrant", "plugin", "list"]) if p.which("vagrant") else ""


def provider(name: str, os_name: str, arch: str, p: Probe, pm: str, boxes: list[str]) -> Report:
    r = Report(f"Provider: {name}")
    add = r.checks.append
    plugins = _plugins(p)
    if name == "virtualbox":
        vbox = bool(p.which("VBoxManage")) or p.exists("C:/Program Files/Oracle/VirtualBox/VBoxManage.exe")
        add(Check("VirtualBox (VBoxManage)", vbox, _fix("virtualbox", pm), pkg="virtualbox"))
        if os_name == "macos" and arch == "arm64":
            add(Check("VirtualBox on Apple Silicon runs arm64 guests only", False,
                      "use --provider vmware or qemu", required=False))
    elif name == "vmware":
        vmrun = bool(p.which("vmrun")) or p.exists("C:/Program Files (x86)/VMware/VMware Workstation/vmrun.exe") \
            or p.exists("/Applications/VMware Fusion.app")
        add(Check("VMware Workstation / Fusion (vmrun)", vmrun,
                  "https://www.vmware.com/products/desktop-hypervisor (free for personal use; Broadcom login)"))
        add(Check("vagrant-vmware-desktop plugin", "vagrant-vmware-desktop" in plugins,
                  "vagrant plugin install vagrant-vmware-desktop, plus the Vagrant VMware Utility: "
                  "https://developer.hashicorp.com/vagrant/install/vmware"))
    elif name == "qemu":
        if os_name == "windows":
            add(Check("QEMU builds run on Linux or macOS (use WSL2 on Windows: docs/platforms.md 3.5)", False))
            return r
        add(Check("qemu-system and qemu-img", bool(p.which("qemu-system-x86_64" if arch == "amd64"
                                                         else "qemu-system-aarch64")) and bool(p.which("qemu-img")),
                  _fix("qemu", pm), pkg="qemu"))
        if os_name == "linux":
            add(Check("/dev/kvm is usable by you (hardware acceleration)", p.can_open("/dev/kvm"),
                      "enable virtualization in firmware; sudo usermod -aG kvm $USER, then log out and in"))
            add(Check("libvirt tools (virsh)", bool(p.which("virsh")), _fix("libvirt", pm), pkg="libvirt"))
            groups = p.output(["id", "-nG"])
            add(Check("you are in the libvirt group", "libvirt" in groups.split(),
                      "sudo usermod -aG libvirt $USER, then log out and in"))
            add(Check("vagrant-libvirt plugin", "vagrant-libvirt" in plugins,
                      "vagrant plugin install vagrant-libvirt (needs the libvirt dev packages and build tools)"))
            if "windows11" in boxes and arch == "amd64":
                add(Check(f"OVMF firmware ({OVMF_CODE})", p.exists(OVMF_CODE), _fix("ovmf", pm, "install OVMF"),
                          pkg="ovmf"))
                add(Check("swtpm", bool(p.which("swtpm")), _fix("swtpm", pm), pkg="swtpm"))
        elif os_name == "macos":
            add(Check("vagrant-qemu plugin", "vagrant-qemu" in plugins, "vagrant plugin install vagrant-qemu"))
    elif name == "ludus":
        add(Check("ludus CLI", bool(p.which("ludus")),
                  "https://docs.ludus.cloud/docs/quick-start/install-client"))
        add(Check("Vagrant and a hypervisor are not needed for Ludus", True, required=False))
    return r


def build(os_name: str, arch: str, p: Probe, pm: str, boxes: list[str]) -> Report:
    r = Report("Building boxes: " + ", ".join(boxes))
    add = r.checks.append
    need = PACKER_MIN_WINDOWS if "windows11" in boxes else PACKER_MIN
    packer = p.which("packer")
    have = _ver(p.output(["packer", "version"])) if packer else None
    add(Check(f"packer >= {_fmt(need)}", bool(have and have >= need),
              (f"found {_fmt(have)}; " if have else "") + HASHICORP.format("packer") + " (HashiCorp repo)",
              note=_fmt(have) if have else ""))
    if "windows11" in boxes:
        tools = ("oscdimg",) if os_name == "windows" else ("hdiutil",) if os_name == "macos" \
            else ("xorriso", "mkisofs", "genisoimage")
        add(Check("an ISO-creation tool for the answer-file CD (" + ", ".join(tools) + ")",
                  any(p.which(t) for t in tools),
                  "winget install Microsoft.WindowsADK (oscdimg)" if os_name == "windows"
                  else "built in on macOS" if os_name == "macos" else _fix("xorriso", pm), pkg="xorriso"))
        add(Check(f"Windows 11 Enterprise Evaluation ISO at packer/_iso/{WINDOWS_ISO}",
                  p.exists(str(PACKER / "_iso" / WINDOWS_ISO)),
                  "download it from the Microsoft Evaluation Center (no stable URL)"))
    free = p.free_gb()
    want = max(FREE_GB.get(b, 30) for b in boxes)
    add(Check(f"{want} GB free where the repo is (found {free:.0f} GB)", free >= want,
              "free some disk space: Packer builds sparse disks and keeps ISOs and boxes", required=False))
    return r


def run_checks(os_name: str, arch: str, prov: str | None, boxes: list[str], deploy_only: bool,
               p: Probe | None = None) -> list[Report]:
    p = p or Probe()
    pm = pkg_manager(os_name, p)
    reports = [general(os_name, arch, p, pm)]
    if prov:
        reports.append(provider(prov, os_name, arch, p, pm, boxes))
        if not deploy_only and prov != "ludus":
            reports.append(build(os_name, arch, p, pm, boxes))
    return reports


def install_line(reports: list[Report], pm: str) -> str:
    """One install command for every missing package-manager package."""
    names: list[str] = []
    for rep in reports:
        for c in rep.checks:
            if not c.ok and c.required and c.pkg and PKGS.get(c.pkg, {}).get(pm):
                for n in PKGS[c.pkg][pm].split():
                    if n not in names:
                        names.append(n)
    if not names or not pm:
        return ""
    return {"apt": "sudo apt install ", "dnf": "sudo dnf install ", "brew": "brew install ",
            "winget": "winget install "}[pm] + " ".join(names)


def render(reports: list[Report]) -> tuple[str, bool]:
    lines: list[str] = []
    ok = True
    for rep in reports:
        lines.append(f"{rep.section}:")
        for c in rep.checks:
            if not c.ok and c.required:
                ok = False
            mark = "x" if c.ok else ("!" if not c.required else " ")
            lines.append(f"  [{mark}] {c.label}")
            if not c.ok and c.fix:
                lines.append(f"        -> {c.fix}")
    return "\n".join(lines), ok
