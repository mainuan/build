#!/usr/bin/env python3
"""Boot a Mainuan ISO in QEMU and check the live session.

The ISO is booted through its own firmware path (UEFI with OVMF, or BIOS with
SeaBIOS) and its own GRUB menu. The menu is mirrored on the serial port; the
test edits the default entry there to add a serial console, waits for the
login prompt, logs in as the live user and runs read-only checks.

With --install (UEFI only) an empty disk is attached and, after the live
checks, Calamares installs to it the way a person does: its window is driven
over AT-SPI by calamares-drive.py, the name is typed as key presses, an empty
password must keep Next disabled, and the installed disk is checked.

Only the Python standard library is used. Results are written to --out:
  report.json   machine readable results
  serial.log    complete serial console output
  live.png      screenshot of the graphical session (QMP screendump)
  installed.png screenshot of Calamares after the installation (--install)
"""

import argparse
import base64
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time

OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")

OVMF_SECUREBOOT = [
    ("/usr/share/OVMF/OVMF_CODE_4M.secboot.fd", "/usr/share/OVMF/OVMF_VARS_4M.ms.fd"),
]
OVMF_CANDIDATES = [
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
    ("/usr/share/edk2/x64/OVMF_CODE.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),
    ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd"),
]

# Shell checks run in the live session. Each prints one block between markers.
CHECKS = {
    "os_release": "cat /etc/os-release",
    "kernel": "uname -r",
    "cmdline": "cat /proc/cmdline",
    "system_state": "timeout 300 systemctl is-system-running --wait || true",
    "failed_units": "systemctl --failed --no-legend --plain || true",
    "graphical_target": "systemctl is-active graphical.target || true",
    "display_manager": "systemctl is-active display-manager.service || true",
    "sessions": "loginctl list-sessions --no-legend || true",
    # plasmashell starts after the system reports running; give it time.
    "plasma_processes": "timeout 120 sh -c 'until pgrep -x plasmashell >/dev/null; do sleep 1; done'; "
                        "pgrep -a -x 'plasmashell|kwin_wayland|kwin_x11|sddm' || true",
    "session_type": "for s in $(loginctl list-sessions --no-legend | awk '{print $1}'); do "
                    "loginctl show-session \"$s\" -p Type -p Name -p Desktop; done || true",
    "mainuan_packages": "dpkg-query -W -f='${Package}\\t${Version}\\t${Status}\\n' "
                        "mainuan-welcome deb-manager-gui instalador-de-fontes mainuan-store "
                        "mainuan-gestao-drivers mainuan-painel-de-controle "
                        "mainuan-flatpak-install-gui mainuan-install-appimage "
                        "mainuan-atualizador-recursos pkg-manager-gui calamares plasma-workspace "
                        "2>&1 || true",
    "default_apps": "cat /etc/xdg/mimeapps.list 2>/dev/null; "
                    "xdg-mime query default application/vnd.flatpak.ref 2>/dev/null || true",
    "network": "ip -brief address; resolvectl status 2>/dev/null | head -20 || true",
    "dns": "getent hosts archive.ubuntu.com || echo 'no DNS answer'",
    "apt_policy": "apt-cache policy 2>/dev/null | head -20",
    "journal_errors": "journalctl -b -p err --no-pager -o short-monotonic | tail -80",
    "journal_error_count": "journalctl -b -p err --no-pager -q | wc -l",
    "kernel_warnings": "dmesg --level=err,warn 2>/dev/null | tail -40 || "
                       "sudo -n dmesg --level=err,warn | tail -40",
    "memory": "free -m",
    "secure_boot": "f=$(ls /sys/firmware/efi/efivars/SecureBoot-* 2>/dev/null | head -1); "
                   "if [ -n \"$f\" ]; then od -An -t u1 \"$f\" | awk '{print \"SecureBoot=\" $NF}'; "
                   "else echo 'SecureBoot=n/a'; fi",
    "cpu_flags": "grep -m1 -o -w -E 'avx2|avx|sse4_2' /proc/cpuinfo | sort -u | tr '\\n' ' '",
    "disk": "df -h / /cdrom 2>/dev/null",
}

DRIVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calamares-drive.py")
INSTALL_NAME, INSTALL_PASSWORD = "Mainuan Teste", "Cafe-Quente-42"
# Calamares runs as root on the session's Wayland display; as root it would not find the
# user's accessibility bus, so it gets the bus address. The driver matches English labels.
LAUNCH_CALAMARES = (
    "A=$(busctl --user call org.a11y.Bus /org/a11y/bus org.a11y.Bus GetAddress | cut -d'\"' -f2); "
    "W=$(tr '\\0' '\\n' < /proc/$(pgrep -x plasmashell)/environ | sed -n 's/^WAYLAND_DISPLAY=//p'); "
    "sudo -n env XDG_RUNTIME_DIR=\"$XDG_RUNTIME_DIR\" WAYLAND_DISPLAY=\"$W\" QT_QPA_PLATFORM=wayland "
    "AT_SPI_BUS_ADDRESS=\"$A\" QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 LC_ALL=C.UTF-8 "
    "setsid calamares -D8 > /tmp/calamares.log 2>&1 < /dev/null & echo \"bus=$A display=$W\"")
# Mounts the installed disk read-only and prints its facts for the report.
INSTALLED_CHECK = (
    "root=$(lsblk -nrpo NAME,PARTLABEL /dev/vda | awk '$2 == \"Mainuan\" {print $1}'); "
    "efi=$(lsblk -nrpo NAME,FSTYPE /dev/vda | awk '$2 == \"vfat\" {print $1}'); "
    "sudo -n mkdir -p /tmp/target && sudo -n mount -o ro \"$root\" /tmp/target "
    "&& sudo -n mount -o ro \"$efi\" /tmp/target/boot/efi; "
    "echo \"user=$(grep ':1000:1000:' /tmp/target/etc/passwd)\"; "
    "echo \"sudo=$(grep '^sudo:' /tmp/target/etc/group)\"; "
    "hash=$(sudo -n awk -F: -v u=\"$(awk -F: '$3 == 1000 {print $1}' /tmp/target/etc/passwd)\" "
    "'$1 == u {print $2}' /tmp/target/etc/shadow); "
    "if [ -n \"$hash\" ] && perl -e 'exit(crypt($ARGV[0], $ARGV[1]) eq $ARGV[1] ? 0 : 1)' "
    + shlex.quote(INSTALL_PASSWORD) + " \"$hash\"; then echo password=match; else echo password=differs; fi; "
    "echo \"hostname=$(cat /tmp/target/etc/hostname)\"; "
    "awk '$2 == \"/\" || $2 == \"/boot/efi\" {print \"fstab=\" $2 \" \" $3}' /tmp/target/etc/fstab; "
    "find /tmp/target/boot/efi -iname shimx64.efi -printf 'shim=%P\\n'; "
    "ls /tmp/target/boot/vmlinuz-* | sed 's/^/kernel=/'; "
    "sudo -n umount -R /tmp/target")


def find_ovmf(secure_boot=False):
    for code, vars_ in (OVMF_SECUREBOOT if secure_boot else OVMF_CANDIDATES):
        if os.path.exists(code) and os.path.exists(vars_):
            return code, vars_
    sys.exit("OVMF firmware not found" + (" (Secure Boot with Microsoft keys)" if secure_boot else ""))


class Qmp:
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX)
        for _ in range(100):
            try:
                self.sock.connect(path)
                break
            except OSError:
                time.sleep(0.1)
        self.file = self.sock.makefile("rw")
        json.loads(self.file.readline())  # greeting
        self.command("qmp_capabilities")

    def command(self, name, **arguments):
        self.file.write(json.dumps({"execute": name, "arguments": arguments}) + "\n")
        self.file.flush()
        while True:
            reply = json.loads(self.file.readline())
            if "return" in reply or "error" in reply:
                return reply

    def type(self, text):
        """Type letters and spaces into the guest's focused widget as key presses: a toolkit
        tells them apart from text a program sets."""
        for char in text:
            keys = (["shift"] if char.isupper() else []) + ["spc" if char == " " else char.lower()]
            reply = self.command("send-key", keys=[{"type": "qcode", "data": key} for key in keys])
            if "error" in reply:
                raise RuntimeError(f"send-key {char!r}: {reply['error']}")
            time.sleep(0.05)


class Serial:
    def __init__(self, path, log_path):
        self.sock = socket.socket(socket.AF_UNIX)
        for _ in range(100):
            try:
                self.sock.connect(path)
                break
            except OSError:
                time.sleep(0.1)
        self.sock.settimeout(0.5)
        self.buffer = ""
        self.raw = ""
        self.log = open(log_path, "w", encoding="utf-8", errors="replace")  # noqa: SIM115 - closed at exit

    def read(self):
        try:
            data = self.sock.recv(65536)
        except TimeoutError:
            return ""
        if not data:
            raise EOFError("serial closed (QEMU exited)")
        text = data.decode("utf-8", "replace")
        # systemd >= 258 marks shell contexts with OSC 3008 sequences.
        text = OSC.sub("", text)
        self.log.write(text)
        self.log.flush()
        self.buffer += text
        self.raw += text
        return text

    def wait_for(self, pattern, timeout):
        regex = re.compile(pattern)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            match = regex.search(self.buffer)
            if match:
                self.buffer = self.buffer[match.end():]
                return match
            self.read()
        raise TimeoutError(f"timeout waiting for {pattern!r}")

    def log_text_since_edit(self):
        start = self.raw.rfind("setparams")
        return self.raw[max(0, start - 64):]

    def send(self, text):
        self.sock.sendall(text.encode())

    def type(self, text):
        """Send text one character at a time, waiting for GRUB to redraw the
        line before the next one: with the graphical menu (theme) the editor
        redraw is slow and GRUB drops or reorders characters sent in a burst
        (seen in CI even with a 30 ms delay)."""
        for char in text:
            before = len(self.raw)
            self.sock.sendall(char.encode())
            deadline = time.monotonic() + 3
            while len(self.raw) == before and time.monotonic() < deadline:
                self.read()
            # Let the rest of the redraw arrive.
            quiet_until = time.monotonic() + 0.15
            while time.monotonic() < quiet_until:
                if self.read():
                    quiet_until = time.monotonic() + 0.15

    def editor_text(self, tail=4000):
        """Text of the GRUB editor as drawn last: escapes and wraps removed."""
        text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", self.raw[-tail:])
        return re.sub(r"\\\r?\n\s*", "", text)


def screen_rows(text):
    """Very small VT100 emulation: rows written by cursor addressing."""
    rows, row, col = {}, 1, 1
    for match in re.finditer(r"\x1b\[(\d*);?(\d*)H|\x1b\[[0-9;?]*[A-Za-z]|([^\x1b])", text):
        token = match.group(0)
        if token.startswith("\x1b") and token.endswith("H"):
            row, col = int(match.group(1) or 1), int(match.group(2) or 1)
        elif match.group(3) is not None:
            char = match.group(3)
            if char == "\n":
                row, col = row + 1, 1
            elif char == "\r":
                col = 1
            else:
                rows.setdefault(row, {})[col] = char
                col += 1
    return {r: "".join(cells.get(c, " ") for c in range(1, max(cells) + 1)) for r, cells in rows.items()}


def lines_to_kernel(editor_screen):
    """Number of Ctrl-N presses from the first editor line to the 'linux' line.
    GRUB builds differ: some show a blank line after setparams."""
    rows = screen_rows(editor_screen)
    first = min((r for r, text in rows.items() if "setparams" in text), default=None)
    kernel = min((r for r, text in rows.items() if "/casper/vmlinuz" in text), default=None)
    if first is None or kernel is None or kernel <= first:
        raise TimeoutError("GRUB editor: kernel line not found")
    return kernel - first


def run_check(serial, name, command, timeout=360):
    begin, end = f"@@BEGIN-{name}@@", f"@@END-{name}@@"
    # The markers are built at run time so the echoed command never matches.
    serial.send(f"B=@@BEGIN-; E=@@END-; echo \"${{B}}{name}@@\"; {{ {command} ; }} 2>&1; "
                f"echo \"${{E}}{name}@@\"\n")
    serial.wait_for(re.escape(begin) + r"\r?\n", timeout)
    match = serial.wait_for(r"(?s)(.*?)" + re.escape(end), timeout)
    return match.group(1).replace("\r", "").strip()


def drive(serial, name, steps, timeout=600):
    """Run calamares-drive.py steps in the live session; return whether all of them finished,
    and the driver's output."""
    command = "python3 /tmp/calamares-drive.py " + " ".join(shlex.quote(step) for step in steps)
    output = run_check(serial, name, command + "; echo \"exit=$?\"", timeout)
    return output.endswith("exit=0"), output


def install(serial, qmp, args, report):
    """Install on the empty disk with Calamares and record what the installed disk holds."""
    steps, result = report["steps"], report.setdefault("install", {})
    started = time.monotonic()
    with open(DRIVER, "rb") as handle:
        driver = base64.b64encode(handle.read()).decode()
    # Short lines: the serial console is a terminal with a bounded line length.
    run_check(serial, "install_driver", "rm -f /tmp/calamares-drive.b64")
    for start in range(0, len(driver), 1000):
        run_check(serial, "install_driver", f"printf %s {driver[start:start + 1000]} >> /tmp/calamares-drive.b64")
    run_check(serial, "install_driver", "base64 -d /tmp/calamares-drive.b64 > /tmp/calamares-drive.py")
    result["launch"] = run_check(serial, "install_launch", LAUNCH_CALAMARES)
    password = f"fill:password text={INSTALL_PASSWORD}"
    try:
        ok, result["to_users"] = drive(serial, "install_to_users", [
            "next-until:radio button=<strong>Erase disk*", "press:radio button=<strong>Erase disk*",
            "next-until:label=What is your name?", "focus:text"])
        steps["install_users_page"] = ok
        if not ok:
            return
        qmp.type(INSTALL_NAME)
        # Next is enabled with a valid password first, so only the emptied one can disable it.
        steps["install_refuses_empty_password"], result["empty_password"] = drive(
            serial, "install_empty_password",
            [password, "enabled:button=Next", "fill:password text=", "disabled:button=Next"], timeout=700)
        ok, result["to_install"] = drive(serial, "install_run", [
            password, "press:button=Next", "press:button=Install", "press:button=Install Now",
            "wait:label=All done.*|alert=Installation Failed*"], timeout=2400)
        steps["install_finished"] = ok
        if ok:
            result["installed"] = run_check(serial, "installed", INSTALLED_CHECK)
    finally:
        steps["install_seconds"] = round(time.monotonic() - started, 1)
        qmp.command("screendump", filename=os.path.abspath(os.path.join(args.out, "installed.png")),
                    format="png")
        result["calamares_log"] = run_check(serial, "install_log", "tail -40 /tmp/calamares.log")


def install_verdict(report):
    steps = report["steps"]
    lines = report.get("install", {}).get("installed", "").splitlines()
    user = next((line.removeprefix("user=") for line in lines if line.startswith("user=")), "")
    sudo = next((line.removeprefix("sudo=") for line in lines if line.startswith("sudo=")), "")
    return {
        "install_users_page": steps.get("install_users_page") is True,
        "install_refuses_empty_password": steps.get("install_refuses_empty_password") is True,
        "install_finished": steps.get("install_finished") is True,
        "installed_user": f":1000:1000:{INSTALL_NAME}:" in user
                          and user.split(":")[0] in sudo.split(":")[-1].split(","),
        "installed_password": "password=match" in lines,
        "installed_bootloader": "fstab=/boot/efi vfat" in lines and any(
            line.startswith("shim=") for line in lines) and any(line.startswith("kernel=") for line in lines),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("iso")
    parser.add_argument("--firmware", choices=["uefi", "uefi-sb", "bios"], default="uefi",
                        help="uefi-sb: OVMF with Secure Boot on and Microsoft keys enrolled")
    parser.add_argument("--memory", default="6144")
    parser.add_argument("--cpus", default="4")
    parser.add_argument("--user", default="mainuan")
    parser.add_argument("--out", default="live-smoke")
    parser.add_argument("--boot-timeout", type=int, default=900)
    parser.add_argument("--no-kvm", action="store_true")
    parser.add_argument("--cpu-model", default="",
                        help="QEMU CPU model, e.g. Nehalem (no AVX) to check the x86-64 baseline")
    parser.add_argument("--install", action="store_true",
                        help="also install with Calamares to an empty disk and check it (UEFI only)")
    args = parser.parse_args()
    if args.install and args.firmware != "uefi":
        parser.error("--install needs --firmware uefi")

    os.makedirs(args.out, exist_ok=True)
    work = tempfile.mkdtemp(prefix="mainuan-smoke-")
    qmp_path, serial_path = os.path.join(work, "qmp"), os.path.join(work, "serial")

    command = [
        "qemu-system-x86_64", "-machine", "q35", "-m", args.memory, "-smp", args.cpus,
        "-display", "none", "-vga", "virtio",
        "-device", "qemu-xhci", "-device", "usb-tablet",
        "-netdev", "user,id=net0", "-device", "virtio-net-pci,netdev=net0",
        "-drive", f"file={os.path.abspath(args.iso)},media=cdrom,readonly=on,if=none,id=cd0",
        "-device", "ide-cd,drive=cd0,bootindex=0",
        "-chardev", f"socket,id=ser0,path={serial_path},server=on,wait=off",
        "-serial", "chardev:ser0",
        "-qmp", f"unix:{qmp_path},server=on,wait=off",
    ]
    if args.install:
        disk = os.path.join(work, "disk.qcow2")
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", disk, "30G"], check=True)
        command += ["-drive", f"file={disk},if=virtio,format=qcow2"]
    if not args.no_kvm and os.access("/dev/kvm", os.R_OK | os.W_OK):
        command += ["-enable-kvm", "-cpu", args.cpu_model or "host"]
    else:
        command += ["-cpu", args.cpu_model or "max"]
    if args.firmware in ("uefi", "uefi-sb"):
        secure_boot = args.firmware == "uefi-sb"
        code, vars_template = find_ovmf(secure_boot)
        vars_copy = os.path.join(work, "OVMF_VARS.fd")
        shutil.copyfile(vars_template, vars_copy)
        if secure_boot:
            command[command.index("q35")] = "q35,smm=on"
            command += ["-global", "driver=cfi.pflash01,property=secure,value=on"]
        command += ["-drive", f"if=pflash,format=raw,readonly=on,file={code}",
                    "-drive", f"if=pflash,format=raw,file={vars_copy}"]

    report = {"iso": os.path.basename(args.iso), "firmware": args.firmware,
              "cpu_model": args.cpu_model or "host",
              "kvm": "-enable-kvm" in command, "steps": {}, "checks": {}}
    started = time.monotonic()
    qemu = subprocess.Popen(command)
    qmp = None
    try:
        qmp = Qmp(qmp_path)
        serial = Serial(serial_path, os.path.join(args.out, "serial.log"))

        # 1. GRUB menu on the serial port, default entry edited in place.
        serial.wait_for(r"Mainuan", 120)
        report["steps"]["grub_menu_seconds"] = round(time.monotonic() - started, 1)
        time.sleep(1)
        extra = " console=tty0 console=ttyS0,115200"
        for attempt in range(1, 4):
            serial.buffer = ""
            serial.send("e")
            serial.wait_for(r"/casper/vmlinuz", 30)
            time.sleep(1)
            serial.read()
            editor = serial.log_text_since_edit()
            # The editor opens on "setparams '<title>'"; find the kernel line.
            for _ in range(lines_to_kernel(editor)):
                serial.send("\x0e")  # Ctrl-N: next line
                time.sleep(0.2)
            serial.send("\x05")  # Ctrl-E: end of line
            time.sleep(0.3)
            serial.read()
            serial.type(extra)
            time.sleep(0.5)
            serial.read()
            if ("---" + extra) in serial.editor_text():
                break
            # A character was lost: discard the edit and try again.
            report["steps"]["grub_edit_retries"] = attempt
            serial.send("\x1b")  # Esc: back to the menu
            time.sleep(2)
            serial.read()
        else:
            raise RuntimeError("could not add the serial console to the GRUB entry")
        serial.send("\x18")  # Ctrl-X: boot
        serial.wait_for(r"Booting a command list", 30)
        report["steps"]["boot_seconds"] = round(time.monotonic() - started, 1)

        # 2. Login on the serial console as the live user (no password).
        serial.wait_for(r"login:\s*$", args.boot_timeout)
        report["steps"]["login_prompt_seconds"] = round(time.monotonic() - started, 1)
        serial.send(args.user + "\n")
        match = serial.wait_for(r"(Password:|\$ $)", 60)
        if match.group(1).startswith("Password"):
            serial.send("\n")
            serial.wait_for(r"\$ $", 60)
        serial.send("export TERM=dumb PAGER=cat SYSTEMD_PAGER=cat LC_ALL=C.UTF-8; stty -echo cols 250\n")
        time.sleep(1)

        for name, check in CHECKS.items():
            report["checks"][name] = run_check(serial, name, check)

        # 3. Screenshot of the graphical session.
        reply = qmp.command("screendump", filename=os.path.abspath(os.path.join(args.out, "live.png")),
                            format="png")
        report["steps"]["screendump"] = "ok" if "return" in reply else reply.get("error")
        if args.install:
            install(serial, qmp, args, report)
        report["steps"]["total_seconds"] = round(time.monotonic() - started, 1)

        # The serial shell is a TTY: systemctl would honour the inhibitors of
        # the graphical session and refuse; this is an unattended shutdown.
        serial.send("sudo -n systemctl poweroff --check-inhibitors=no\n")
        # casper asks to remove the medium and press Enter before powering off.
        deadline = time.monotonic() + 180
        report["steps"]["poweroff"] = "timeout"
        while time.monotonic() < deadline:
            try:
                qemu.wait(timeout=5)
                report["steps"]["poweroff"] = "ok"
                break
            except subprocess.TimeoutExpired:
                try:
                    serial.read()
                    serial.send("\r")
                except (OSError, EOFError):
                    pass
    except (TimeoutError, EOFError, RuntimeError) as error:
        report["error"] = str(error)
        if qmp is not None and qemu.poll() is None:
            qmp.command("screendump", filename=os.path.abspath(os.path.join(args.out, "failure.png")),
                        format="png")
    finally:
        if qemu.poll() is None:
            qemu.kill()
            qemu.wait()
        shutil.rmtree(work, ignore_errors=True)

    checks = report["checks"]
    verdict = {
        "booted": "login_prompt_seconds" in report["steps"],
        "system_running": checks.get("system_state", "").splitlines()[-1:] in (["running"], ["degraded"]),
        "no_failed_units": checks.get("failed_units", "x") == "",
        "graphical": checks.get("graphical_target", "").strip() == "active",
        "plasma": "plasmashell" in checks.get("plasma_processes", ""),
        "wayland": "Type=wayland" in checks.get("session_type", ""),
        "mainuan_os_release": 'NAME="Mainuan"' in checks.get("os_release", ""),
        "poweroff": report["steps"].get("poweroff") == "ok",
    }
    if args.firmware == "uefi-sb":
        verdict["secure_boot_enabled"] = "SecureBoot=1" in checks.get("secure_boot", "")
    if args.install:
        verdict.update(install_verdict(report))
    report["verdict"] = verdict
    with open(os.path.join(args.out, "report.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
    for key, value in verdict.items():
        print(f"{'PASS' if value else 'FAIL'}  {key}")
    required = ["booted", "system_running", "graphical", "plasma", "mainuan_os_release"]
    if args.firmware == "uefi-sb":
        required.append("secure_boot_enabled")
    if args.install:
        required += [key for key in verdict if key.startswith("install")]
    return 0 if all(verdict[key] for key in required) else 1


if __name__ == "__main__":
    sys.exit(main())
