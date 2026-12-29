"""What every command does, in one place: `olympus -h`, `olympus <command> -h` and the menu all show this."""
from __future__ import annotations

# group title -> commands, in the order they are listed
GROUPS = [
    ("Get ready", ["prereqs"]),
    ("Boxes (the VM images)", ["build", "boxes"]),
    ("The lab's VMs", ["up", "provision", "status", "suspend", "resume", "reboot", "halt"]),
    ("Undo and reset", ["snapshot", "destroy", "nuke"]),
    ("Detection and data", ["creds", "detect", "scenario", "dataset"]),
    ("Other", ["ludus", "menu"]),
]

# command -> (one line, what actually happens)
HELP = {
    "menu": (
        "open the interactive menu (also what plain `olympus` does)",
        "Opens a menu for the everyday commands. Each entry says what it does and shows the exact "
        "`olympus` command before anything runs."),
    "prereqs": (
        "check what this host needs, and how to install it",
        "Checks Vagrant, Packer, the hypervisor, disk space and ISOs, then prints an install command for "
        "whatever is missing. It only looks: nothing is installed or changed."),
    "build": (
        "build one or more boxes with Packer and add them to Vagrant",
        "For each box, in order: runs `packer build`, which installs the operating system in a temporary "
        "VM and writes a .box file to packer/_output, then runs `vagrant box add` so `olympus up` can use "
        "it. Replaces an earlier build of the same box. Existing lab VMs are not touched. If one box "
        "fails, the others are still built and the failures are listed at the end."),
    "boxes": (
        "list the boxes Vagrant has on this host",
        "Runs `vagrant box list`. A box is the image that new VMs are copied from. Changes nothing."),
    "up": (
        "create and start VMs, and provision new ones",
        "Runs `vagrant up`. A VM that doesn't exist yet is created from its box and provisioned (its "
        "software is installed and configured). A VM that is only stopped is started and not provisioned again."),
    "provision": (
        "install and configure the software on running VMs again",
        "Copies the repo into the Linux VMs again, then runs `vagrant provision`: Ansible roles on Linux, "
        "PowerShell modules on Windows. The VMs must be running. Use --tags to run only some roles. If the "
        "first copy into a VM failed, use `olympus reboot <vm> --provision` instead."),
    "status": (
        "show whether each VM is running, stopped or not created",
        "Runs `vagrant status`. Changes nothing."),
    "suspend": (
        "pause running VMs, keeping their memory on disk",
        "Runs `vagrant suspend`. Frees the host's RAM and CPU. `olympus resume` continues where the VMs left off."),
    "resume": (
        "continue suspended VMs",
        "Runs `vagrant resume` without provisioning."),
    "reboot": (
        "restart VMs and re-apply their settings",
        "Runs `vagrant reload`: shuts the VMs down and starts them with the current config (memory, CPUs, "
        "ports), and copies the repo into the Linux VMs again. Software is not provisioned again unless "
        "you add --provision."),
    "halt": (
        "shut VMs down",
        "Runs `vagrant halt`. Disks are kept; `olympus up` starts the VMs again."),
    "snapshot": (
        "save VMs as they are now, or go back to a saved state",
        "save: records each VM's current state under a name (default: clean). restore: puts each VM back "
        "to that state, losing everything that happened since. list: shows the snapshots. delete: removes one."),
    "destroy": (
        "delete VMs and their disks (boxes are kept)",
        "Runs `vagrant destroy`. The VMs, their data and their snapshots are deleted for good. The boxes "
        "stay, so `olympus up` can create the VMs again without a build."),
    "nuke": (
        "delete every lab VM and every olympus box from Vagrant",
        "Runs `vagrant destroy` on every VM in the lab, then removes all olympus/* boxes from Vagrant, for "
        "every provider. This can't be undone. The .box files in packer/_output are kept, and boxes from "
        "other projects are not touched. VMs that only a scenario uses (such as redops) need --scenario. "
        "Asks you to type `nuke` first."),
    "creds": (
        "show the lab's URLs and passwords",
        "Prints the Kibana and Caldera addresses with their generated passwords. Changes nothing."),
    "detect": (
        "check, control or empty the Elastic stack on elastomic",
        "health: asks Elasticsearch and Kibana whether they are working. status / stop / restart: act on the "
        "Elastic containers. start: provisions the stack on elastomic again. clear: deletes all collected "
        "logs and metrics. clear-alerts: deletes open security alerts and keeps the logs."),
    "scenario": (
        "list or show scenarios (which VMs and settings a lab uses)",
        "list: every scenario. show: the final settings for one. render: writes an Ansible inventory for it "
        "to ansible/inventories/generated."),
    "dataset": (
        "run attacks and export the recorded telemetry",
        "run: executes attack techniques on the victim VMs and writes what Elastic recorded to datasets/out. "
        "defend / forge / truth: load EvidenceForge data. compile: write an EvidenceForge scenario."),
    "ludus": (
        "deploy the lab to a Ludus server instead of this host",
        "export: writes the Ludus range config. package: builds the roles. deploy: does both, then deploys "
        "with the ludus CLI. Tested once on a live server."),
}


def overview() -> str:
    """The grouped command list shown by `olympus -h`."""
    lines = []
    for title, names in GROUPS:
        lines.append(f"{title}:")
        lines += [f"  {n:<10} {HELP[n][0]}" for n in names]
        lines.append("")
    lines += ["Run `olympus <command> -h` to see what a command does and its options.",
              "Run `olympus` with no command to choose from a menu."]
    return "\n".join(lines)
