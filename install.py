"""
One-time installer for Earbud Remote.

- Installs the pinned PyWinRT dependencies.
- Creates config.json with a random secret if needed.
- Detects the current /24 LAN.
- Tests the service.
- Registers a per-user Windows startup entry using pythonw.exe.
"""

import ipaddress
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
import winreg
from pathlib import Path

APP_NAME = "EarbudRemote"
APP_VERSION = "1.0.0"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

ROOT = Path(__file__).resolve().parent
APP = ROOT / "earbud_remote.pyw"
CONFIG = ROOT / "config.json"
REQUIREMENTS = ROOT / "requirements.txt"


def fail(message):
    print(f"\nERROR: {message}")
    raise SystemExit(1)


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("1.1.1.1", 80))
        return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return None
    finally:
        s.close()


def port_is_open(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.35)
        return s.connect_ex(("127.0.0.1", port)) == 0


def get_status(port):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/status", timeout=1.5) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:
        return None


def write_config_if_missing():
    if CONFIG.exists():
        with CONFIG.open("r", encoding="utf-8") as f:
            return json.load(f), False

    ip = local_ip()
    try:
        detected = ipaddress.ip_network(f"{ip}/24", strict=False)
        if ipaddress.ip_address(ip).is_loopback:
            raise ValueError
    except Exception:
        detected = ipaddress.ip_network("192.168.1.0/24")

    config = {
        "token": secrets.token_urlsafe(32),
        "allowed_network": str(detected),
        "port": 8765,
        "bluetooth_off_seconds": 2.0,
    }

    with CONFIG.open("w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
        f.write("\n")

    return config, True


def register_startup(pythonw):
    command = f'"{pythonw}" "{APP}"'
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        RUN_KEY,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)


def main():
    if os.name != "nt":
        fail("Earbud Remote currently supports Windows only.")

    if sys.version_info < (3, 9):
        fail("Python 3.9 or newer is required.")

    if not APP.exists() or not REQUIREMENTS.exists():
        fail("Run install.py from the complete Earbud Remote folder.")

    pythonw = Path(sys.executable).resolve().with_name("pythonw.exe")
    if not pythonw.exists():
        fail(f"Could not find pythonw.exe next to {sys.executable}")

    print("Earbud Remote setup")
    print("-------------------")
    print("Installing Python dependencies...")
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "-r", str(REQUIREMENTS)]
    )

    config, created = write_config_if_missing()
    port = int(config.get("port", 8765))

    if created:
        print("Created config.json with a new random secret.")
    else:
        print("Using existing config.json.")

    if port_is_open(port):
        status = get_status(port)
        if not status or status.get("service") != "Earbud Remote":
            fail(
                f"Port {port} is already in use by another program. "
                "Stop that program or change the port in config.json."
            )
        if status.get("version") != APP_VERSION:
            fail(
                f"An older/different Earbud Remote ({status.get('version')}) "
                f"is already using port {port}. Stop it and rerun install.py."
            )
        print("Earbud Remote is already running.")
    else:
        print("Starting Earbud Remote silently...")
        subprocess.Popen(
            [str(pythonw), str(APP)],
            cwd=str(ROOT),
            close_fds=True,
        )

        status = None
        for _ in range(20):
            time.sleep(0.25)
            status = get_status(port)
            if status and status.get("version") == APP_VERSION:
                break

        if not status or status.get("version") != APP_VERSION:
            log_path = (
                Path(os.environ.get("LOCALAPPDATA", Path.home()))
                / "EarbudRemote"
                / "earbud_remote.log"
            )
            fail(
                "The service did not start correctly. "
                f"Check the log at:\n{log_path}"
            )

    register_startup(pythonw)

    ip = local_ip() or "<laptop-ip>"
    print("\nSUCCESS")
    print("-------")
    print("Earbud Remote is running silently and will start when you sign in.")
    print("Administrator privileges are not required.")
    print()
    print("iPhone Shortcut settings:")
    print(f"  URL:    http://{ip}:{port}/release")
    print("  Method: POST")
    print("  Header: X-Earbud-Token")
    print(f"  Value:  {config['token']}")
    print()
    print(f"Allowed LAN: {config['allowed_network']}")
    print(f"Status page: http://{ip}:{port}/status")
    print()
    print("Keep config.json private. It contains your token.")


if __name__ == "__main__":
    main()
