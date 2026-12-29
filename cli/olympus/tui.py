"""The interactive menu. Every entry builds an ordinary `olympus` command, shows it with the same
explanation as `olympus <command> -h`, and runs it through the normal CLI. Standard library only.
"""
from __future__ import annotations

import os
import shlex
import shutil
import sys
import textwrap
from dataclasses import dataclass
from typing import Callable

from .core import OlympusError, host_os, list_scenarios, vm_states
from .helptext import HELP

BOXES = {
    "elastomic": "detection node: Elasticsearch, Kibana and Fleet",
    "rocky9": "Linux victim (redops uses this box too)",
    "windows11": "Windows 11 victim; needs the evaluation ISO",
}
AUTO = "auto"
PROVIDERS = {  # menu name (as in `olympus build --provider`) -> what it is
    AUTO: "let Vagrant's config choose from what is installed",
    "vmware": "VMware Workstation or Fusion",
    "virtualbox": "Oracle VirtualBox",
    "qemu": "QEMU/KVM (libvirt on Linux, vagrant-qemu on macOS)",
}
SUSPENDED = {"saved", "suspended", "paused"}


# ---- terminal ----------------------------------------------------------------------------------

class Terminal:
    """Reads single keys and draws full screens."""

    def size(self) -> tuple[int, int]:
        s = shutil.get_terminal_size((80, 24))
        return max(s.columns, 40), max(s.lines, 12)

    def draw(self, lines: list[str]) -> None:
        width, height = self.size()
        body = "\r\n".join(style(line, width) for line in lines[:height])
        sys.stdout.write("\x1b[?25l\x1b[H\x1b[2J" + body)
        sys.stdout.flush()

    def open(self) -> None:
        if os.name == "nt":
            os.system("")  # turns on ANSI escape handling in the Windows console
        sys.stdout.write("\x1b[?1049h")  # separate screen, so the shell's scrollback is left alone

    def close(self) -> None:
        sys.stdout.write("\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()

    def key(self) -> str:
        return _key_windows() if os.name == "nt" else _key_posix()


def style(line: str, width: int) -> str:
    """Clip to the screen; a leading marker picks the look (# heading, > selected, ! warning)."""
    codes = {"#": "1;36", ">": "7", "!": "1;31"}
    mark, text = (line[0], line[1:]) if line[:1] in codes else ("", line)
    text = text[:width - 1]
    return f"\x1b[{codes[mark]}m{text}\x1b[0m" if mark else text


def _key_windows() -> str:
    import msvcrt
    c = msvcrt.getwch()
    if c in ("\x00", "\xe0"):
        return {"H": "up", "P": "down"}.get(msvcrt.getwch(), "")
    if c == "\x03":
        raise KeyboardInterrupt
    return _name(c)


def _key_posix() -> str:
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        c = os.read(fd, 1)
        if not c:
            raise KeyboardInterrupt  # the terminal went away
        if c == b"\x1b":
            seq = b""
            while len(seq) < 2 and select.select([fd], [], [], 0.05)[0]:
                seq += os.read(fd, 1)
            return {b"[A": "up", b"OA": "up", b"[B": "down", b"OB": "down"}.get(seq, "" if seq else "back")
        return _name(c.decode("ascii", "ignore"))
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _name(c: str) -> str:
    return {"\r": "enter", "\n": "enter", " ": "space", "\x1b": "back", "\x7f": "back", "\x08": "back",
            "k": "up", "j": "down"}.get(c, c.lower())


# ---- screens -----------------------------------------------------------------------------------

@dataclass
class Row:
    label: str
    value: object = None  # None makes the row a heading
    note: str = ""        # shown under the list while the row is selected


def wrap(text: str, width: int) -> list[str]:
    return ["  " + line for line in textwrap.wrap(text, max(width - 4, 20), break_on_hyphens=False)]


def choose(term, title: str, rows: list[Row], keys: str, head: list[str] = (), start: int = 0,
           ticked: set | None = None):
    """Show a list. Returns the chosen row index, or with `ticked` the ticked values; None means back."""
    pick = [i for i, r in enumerate(rows) if r.value is not None]
    at = min(start, len(pick) - 1)
    warning = ""
    while True:
        width, height = term.size()
        note = wrap(rows[pick[at]].note, width)
        top = ["#" + title, *head, ""]
        space = max(height - len(top) - 7 - bool(warning), 0)  # leaves 3 rows of the list and the key hints
        if len(note) > space:
            note = [*note[:space - 1], "  ..."] if space else []
        foot = ["", "", *(["!  " + warning] if warning else []), *note, "", "  " + keys]
        room = max(height - len(top) - len(foot), 3)
        first = max(0, min(pick[at] - room // 2, len(rows) - room))
        if pick[at] == pick[0]:
            first = 0  # keep the first heading in view
        body = []
        for i in range(first, min(first + room, len(rows))):
            r = rows[i]
            if r.value is None:
                body.append("#" + r.label)
                continue
            box = "" if ticked is None else ("[x] " if r.value in ticked else "[ ] ")
            body.append((">> " if i == pick[at] else "  ") + " " + box + r.label)
        above, below = first > 0, first + room < len(rows)
        if above or below:
            foot[0] = "   ... more " + " and ".join(["above"] * above + ["below"] * below)
        term.draw(top + body + foot)
        k, warning = term.key(), ""
        if k == "up":
            at = (at - 1) % len(pick)
        elif k == "down":
            at = (at + 1) % len(pick)
        elif k in ("back", "q", "b"):
            return None
        elif ticked is not None and k == "space":
            ticked ^= {rows[pick[at]].value}
        elif ticked is not None and k == "a":
            every = {rows[i].value for i in pick}
            ticked = set() if ticked == every else every
        elif k == "enter":
            if ticked is None:
                return pick[at]
            if ticked:
                return [rows[i].value for i in pick if rows[i].value in ticked]
            warning = "Nothing is ticked. Press Space to tick a line."


PICK_KEYS = "Up/Down move   Enter choose   Esc back"
TICK_KEYS = "Up/Down move   Space tick   A all/none   Enter continue   Esc back"


# ---- menu entries ------------------------------------------------------------------------------

@dataclass
class Entry:
    label: str
    command: str                      # key into HELP
    build: Callable[["Menu"], "list[str] | None"]  # asks what it needs; None means the user went back
    danger: str = ""                  # shown in red, and needs Y instead of Enter
    note: str = ""                    # replaces the command's general help where an entry is narrower


def on_vms(verb: str, question: str, states: Callable[[str], bool], *extra: str, first_all: bool = True):
    """An entry that asks which VMs, ticking the ones whose state makes sense for the command."""
    def build(menu: "Menu") -> list[str] | None:
        vms = menu.pick_vms(question, states, first_all)
        return vms and [*verb.split(), *vms, *extra, *menu.vm_flags()]
    return build


def exists(state: str) -> bool:
    return state != "not_created"


def running(state: str) -> bool:
    return state == "running"


def pick_build(menu: "Menu") -> list[str] | None:
    boxes = menu.tick("Which boxes should be built?", [Row(f"{n:<11} {d}", n) for n, d in BOXES.items()], set())
    if not boxes:
        return None
    provider = menu.provider
    if provider == AUTO:  # a build has to be for one particular hypervisor
        rows = [Row(f"{n:<11} {d}", n) for n, d in PROVIDERS.items() if n != AUTO]
        i = choose(menu.term, "Build for which hypervisor?", rows, PICK_KEYS)
        if i is None:
            return None
        provider = menu.provider = rows[i].value
    return ["build", *boxes, "--provider", provider]


def pick_prereqs(menu: "Menu") -> list[str]:
    return ["prereqs"] + ([] if menu.provider == AUTO else ["--provider", menu.provider])


SECTIONS: list[tuple[str, list[Entry]]] = [
    ("Get ready", [
        Entry("Check this computer", "prereqs", pick_prereqs),
    ]),
    ("Boxes (the VM images)", [
        Entry("Build boxes", "build", pick_build),
        Entry("List boxes", "boxes", lambda m: ["boxes"]),
    ]),
    ("The lab's VMs", [
        Entry("Create or start VMs", "up", on_vms("up", "Which VMs should be started?", lambda s: True)),
        Entry("Provision VMs", "provision", on_vms("provision", "Which VMs should be provisioned?", running)),
        Entry("Show VM status", "status", lambda m: ["status", *m.vm_flags()]),
        Entry("Suspend VMs", "suspend", on_vms("suspend", "Which VMs should be suspended?", running)),
        Entry("Resume VMs", "resume",
              on_vms("resume", "Which VMs should be resumed?", lambda s: s in SUSPENDED)),
        Entry("Reboot VMs", "reboot", on_vms("reboot", "Which VMs should be rebooted?", running)),
        Entry("Shut down VMs", "halt", on_vms("halt", "Which VMs should be shut down?", running)),
    ]),
    ("Detection and data", [
        Entry("Show URLs and passwords", "creds", lambda m: ["creds"]),
        Entry("Check Elasticsearch and Kibana", "detect", lambda m: ["detect", "health"],
              note="Asks Elasticsearch and Kibana on elastomic whether they are working. Changes nothing."),
        Entry("Clear alerts", "detect", lambda m: ["detect", "clear-alerts"],
              danger="This deletes every open security alert.",
              note="Deletes the open security alerts in Kibana. The logs behind them are kept."),
        Entry("Clear all data", "detect", lambda m: ["detect", "clear"],
              danger="This deletes all logs and metrics collected so far.",
              note="Deletes the collected logs and metrics from Elasticsearch. VMs and settings are kept."),
    ]),
    ("Undo and reset", [
        Entry("Save a snapshot", "snapshot", on_vms("snapshot save", "Which VMs should be saved?", exists),
              note="Records each VM as it is now, under the name `clean`, so you can go back to it later. "
                   "If a `clean` snapshot already exists, Vagrant stops instead of replacing it."),
        Entry("Go back to the snapshot", "snapshot",
              on_vms("snapshot restore", "Which VMs should go back to their snapshot?", exists, first_all=False),
              danger="Everything that happened in these VMs since the snapshot is lost.",
              note="Puts each VM back to its `clean` snapshot and starts it."),
        Entry("Delete VMs", "destroy",
              on_vms("destroy", "Which VMs should be deleted?", exists, "--force", first_all=False),
              danger="The VMs, their data and their snapshots are deleted for good."),
        Entry("Delete all VMs and boxes", "nuke", lambda m: ["nuke", *m.vm_flags()],
              danger="This deletes the whole lab. You will be asked to type nuke."),
    ]),
]


class Menu:
    def __init__(self, term, run: Callable[[list[str]], int], pause: Callable[[str], object] = input):
        self.term, self.run, self.pause = term, run, pause
        self.scenario = os.environ.get("OLYMPUS_SCENARIO") or None
        env = os.environ.get("VAGRANT_DEFAULT_PROVIDER", "")
        env = {"vmware_desktop": "vmware", "libvirt": "qemu"}.get(env, env)
        self.provider = env if env in PROVIDERS else AUTO
        self.states: dict | None = None  # asking Vagrant takes seconds, so keep the answer until something runs

    # what every VM command gets from the two settings
    def vagrant_provider(self) -> str | None:
        qemu = "qemu" if host_os() == "macos" else "libvirt"
        return {"vmware": "vmware_desktop", "virtualbox": "virtualbox", "qemu": qemu}.get(self.provider)

    def vm_flags(self) -> list[str]:
        name = self.vagrant_provider()
        return (["--scenario", self.scenario] if self.scenario else []) + (["--provider", name] if name else [])

    def tick(self, title: str, rows: list[Row], ticked: set, head: list[str] = ()):
        return choose(self.term, title, rows, TICK_KEYS, head, ticked=ticked)

    def message(self, title: str, text: str) -> None:
        width, _ = self.term.size()
        self.term.draw(["#" + title, "", *wrap(text, width), "", "  Press any key to go back"])
        self.term.key()

    def pick_vms(self, question: str, fits: Callable[[str], bool], preselect: bool) -> list[str] | None:
        if self.states is None:
            self.term.draw(["#" + question, "", "  Asking Vagrant which VMs exist..."])
            name = self.vagrant_provider()
            self.states = vm_states(self.scenario, {"VAGRANT_DEFAULT_PROVIDER": name} if name else None)
        states = self.states
        if not any(fits(s) for s in states.values()):
            now = ", ".join(f"{n}: {s.replace('_', ' ')}" for n, s in states.items()) or "no VMs are defined"
            self.message(question, f"No VM is in the right state for this. Now: {now}.")
            return None
        rows = [Row(f"{n:<11} {s.replace('_', ' ')}", n) for n, s in states.items()]
        return self.tick(question, rows, {n for n, s in states.items() if fits(s)} if preselect else set())

    def pick_scenario(self) -> None:
        rows = [Row("default       deploy/config.yml as it is", "",
                    "Uses the VMs and settings in deploy/config.yml and config.local.yml.")]
        for s in list_scenarios():
            name = s.get("name", s["file"][:-4])
            hosts = ", ".join(s.get("hosts") or [])
            rows.append(Row(name, name, f"{s.get('description', '')} VMs: {hosts or 'as in the config'}."))
        i = choose(self.term, "Which scenario should VM commands use?", rows, PICK_KEYS)
        if i is not None:
            self.scenario, self.states = rows[i].value or None, None
            os.environ.pop("OLYMPUS_SCENARIO", None)  # the choice made here wins

    def pick_provider(self) -> None:
        rows = [Row(f"{n:<11} {d}", n) for n, d in PROVIDERS.items()]
        i = choose(self.term, "Which hypervisor should be used?", rows, PICK_KEYS)
        if i is not None:
            self.provider, self.states = rows[i].value, None
            os.environ.pop("VAGRANT_DEFAULT_PROVIDER", None)

    def confirm(self, entry: Entry, argv: list[str]) -> bool:
        """The last stop before anything runs: the exact command and what it will do."""
        width, _ = self.term.size()
        shown = textwrap.wrap(command_line(argv), max(width - 6, 20), break_long_words=False,
                              break_on_hyphens=False)
        lines = ["#" + entry.label, "", "  Command:", *("    " + c for c in shown), "", "  What it does:",
                 *("  " + c for c in wrap(entry.note or HELP[entry.command][1], width - 2)), ""]
        if entry.danger:
            lines += ["!" + c for c in wrap(entry.danger, width)] + [""]
        go = "y" if entry.danger else "enter"
        lines.append(f"  {'Y' if entry.danger else 'Enter'} run it   Esc back")
        while True:
            self.term.draw(lines)
            k = self.term.key()
            if k == go:
                return True
            if k in ("back", "q", "b", "n"):
                return False

    def launch(self, entry: Entry) -> None:
        try:
            argv = entry.build(self)
            if not argv or not self.confirm(entry, argv):
                return
        except OlympusError as e:
            self.message(entry.label, str(e))
            return
        self.term.close()  # back to the normal screen, so the output stays in the scrollback
        print(f"\n$ {command_line(argv)}\n", flush=True)
        try:
            code = self.run(argv)
        except KeyboardInterrupt:
            code = 130
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
        self.states = None
        result = "Finished." if code == 0 else "Stopped." if code == 130 else f"Failed (exit code {code})."
        try:
            self.pause(f"\n{result} Press Enter to return to the menu. ")
        except EOFError:
            pass
        self.term.open()

    def loop(self) -> None:
        at = 0
        while True:
            rows: list[Row] = []
            for title, entries in SECTIONS:
                rows.append(Row(title))
                rows += [Row(e.label, e, e.note or HELP[e.command][1]) for e in entries]
            rows += [Row("Settings"),
                     Row(f"Scenario: {self.scenario or 'default'}", self.pick_scenario,
                         "Chooses which VMs and settings the VM commands use."),
                     Row(f"Hypervisor: {self.provider}", self.pick_provider,
                         "Chooses the hypervisor for builds and VMs. `auto` lets the config decide; "
                         "a build will ask."),
                     Row("Quit", "quit", "Leaves the menu. Running VMs keep running.")]
            i = choose(self.term, "OLYMPUS  threat emulation lab", rows,
                       "Up/Down move   Enter choose   Q quit", start=at,
                       head=[f"  Scenario: {self.scenario or 'default'}   Hypervisor: {self.provider}"
                             "   (change under Settings)"])
            if i is None or rows[i].value == "quit":
                return
            at = [n for n, r in enumerate(rows) if r.value is not None].index(i)
            if isinstance(rows[i].value, Entry):
                self.launch(rows[i].value)
            else:
                rows[i].value()


def command_line(argv: list[str]) -> str:
    return (".\\olympus.ps1 " if os.name == "nt" else "./olympus ") + " ".join(shlex.quote(a) for a in argv)


def start(run: Callable[[list[str]], int]) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise OlympusError("the menu needs a terminal; see `olympus -h` for the commands")
    term = Terminal()
    term.open()
    try:
        Menu(term, run).loop()
    except KeyboardInterrupt:
        pass
    finally:
        term.close()
    return 0
