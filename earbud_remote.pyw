"""
Earbud Remote
A tiny Windows LAN service that briefly toggles the Windows Bluetooth radio.

Security model:
- POST only for /release
- Secret token in X-Earbud-Token header
- Requests accepted only from the configured LAN (plus localhost)
- No shell-command or arbitrary-code endpoint
"""

import asyncio
import ipaddress
import json
import logging
import os
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from winrt.windows.devices.radios import (
    Radio,
    RadioAccessStatus,
    RadioKind,
    RadioState,
)

APP_NAME = "Earbud Remote"
APP_VERSION = "1.0.0"

SCRIPT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_DIR / "config.json"

LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA", Path.home()))
DATA_DIR = LOCAL_APPDATA / "EarbudRemote"
LOG_PATH = DATA_DIR / "earbud_remote.log"

release_lock = threading.Lock()


def configure_logging():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG_PATH,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


def load_config():
    if not CONFIG_PATH.exists():
        raise RuntimeError(
            f"Missing {CONFIG_PATH.name}. Run 'python install.py' first."
        )

    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        raw = json.load(f)

    token = str(raw.get("token", ""))
    if len(token) < 12:
        raise RuntimeError("Config token must be at least 12 characters long.")

    network = ipaddress.ip_network(str(raw.get("allowed_network", "")), strict=False)
    if network.version != 4:
        raise RuntimeError("allowed_network must be an IPv4 network.")

    port = int(raw.get("port", 8765))
    if not 1024 <= port <= 65535:
        raise RuntimeError("port must be between 1024 and 65535.")

    off_seconds = float(raw.get("bluetooth_off_seconds", 2.0))
    if not 0.25 <= off_seconds <= 30:
        raise RuntimeError("bluetooth_off_seconds must be between 0.25 and 30.")

    return {
        "token": token,
        "allowed_network": network,
        "port": port,
        "bluetooth_off_seconds": off_seconds,
    }


CONFIG = None


def local_ip():
    """Best-effort IPv4 address used for the current default route."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("1.1.1.1", 80))
        return s.getsockname()[0]
    except OSError:
        return "unknown"
    finally:
        s.close()


def client_is_allowed(ip_string):
    try:
        ip = ipaddress.ip_address(ip_string)
    except ValueError:
        return False

    if ip.is_loopback:
        return True

    return ip in CONFIG["allowed_network"]


async def release_bluetooth_async():
    access = await Radio.request_access_async()
    if access != RadioAccessStatus.ALLOWED:
        raise RuntimeError(f"Windows denied Bluetooth radio control: {access}")

    radios = await Radio.get_radios_async()
    bluetooth = next(
        (radio for radio in radios if radio.kind == RadioKind.BLUETOOTH),
        None,
    )

    if bluetooth is None:
        raise RuntimeError("Windows did not expose a Bluetooth radio.")

    # If Bluetooth is already off, do not unexpectedly turn it on.
    if bluetooth.state == RadioState.OFF:
        return f"Bluetooth is already off: {bluetooth.name}"

    name = bluetooth.name

    off_result = await bluetooth.set_state_async(RadioState.OFF)
    if off_result != RadioAccessStatus.ALLOWED:
        raise RuntimeError(f"Windows refused to turn Bluetooth off: {off_result}")

    try:
        await asyncio.sleep(CONFIG["bluetooth_off_seconds"])
    finally:
        on_result = await bluetooth.set_state_async(RadioState.ON)
        if on_result != RadioAccessStatus.ALLOWED:
            raise RuntimeError(
                "Bluetooth was turned off, but Windows refused to turn it "
                f"back on: {on_result}"
            )

    return f"Released Bluetooth using Windows radio: {name}"


def release_bluetooth():
    return asyncio.run(release_bluetooth_async())


class EarbudHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    server_version = f"EarbudRemote/{APP_VERSION}"

    def send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def check_network(self):
        client_ip = self.client_address[0]

        if client_is_allowed(client_ip):
            return True

        logging.warning("Rejected request outside allowed LAN from %s", client_ip)
        self.send_json(
            403,
            {"ok": False, "error": "Client is not on the allowed network"},
        )
        return False

    def authorized(self):
        supplied = self.headers.get("X-Earbud-Token", "")
        return secrets.compare_digest(supplied, CONFIG["token"])

    def do_GET(self):
        if not self.check_network():
            return

        path = urlparse(self.path).path

        if path in ("/", "/status"):
            self.send_json(
                200,
                {
                    "ok": True,
                    "service": APP_NAME,
                    "version": APP_VERSION,
                    "ip": local_ip(),
                    "allowed_network": str(CONFIG["allowed_network"]),
                    "release_method": "POST",
                    "release_endpoint": "/release",
                    "auth_header": "X-Earbud-Token",
                },
            )
            return

        if path == "/release":
            self.send_json(
                405,
                {
                    "ok": False,
                    "error": "Use POST /release with X-Earbud-Token header",
                },
            )
            return

        self.send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self):
        if not self.check_network():
            return

        path = urlparse(self.path).path

        if path != "/release":
            self.send_json(404, {"ok": False, "error": "Not found"})
            return

        if not self.authorized():
            logging.warning(
                "Rejected release request with bad token from %s",
                self.client_address[0],
            )
            self.send_json(403, {"ok": False, "error": "Bad token"})
            return

        if not release_lock.acquire(blocking=False):
            self.send_json(
                409,
                {"ok": False, "error": "Release already in progress"},
            )
            return

        try:
            logging.info("Release requested from %s", self.client_address[0])
            detail = release_bluetooth()
            logging.info(detail)
            self.send_json(200, {"ok": True, "message": detail})
        except Exception as exc:
            logging.exception("Release failed")
            self.send_json(500, {"ok": False, "error": str(exc)})
        finally:
            release_lock.release()

    def log_message(self, format, *args):
        # Keep the background service quiet; events go to the log file.
        pass


def main():
    global CONFIG

    configure_logging()

    try:
        CONFIG = load_config()
        logging.info(
            "%s v%s starting on %s:%s; allowed LAN: %s",
            APP_NAME,
            APP_VERSION,
            local_ip(),
            CONFIG["port"],
            CONFIG["allowed_network"],
        )
        server = EarbudHTTPServer(("0.0.0.0", CONFIG["port"]), Handler)
        server.serve_forever()
    except Exception:
        logging.exception("Server stopped unexpectedly")


if __name__ == "__main__":
    main()
