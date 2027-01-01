"""Run a private MongoDB for the statistics on this computer: start, stop or status.

    uv run python scripts/mongo_local.py start

The first start creates two users with random passwords. The service gets a user that can only use
the "pyvault" database; its address is written to .env (ignored by git). The database listens on
127.0.0.1 only, and its files stay outside the repository.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from pymongo import MongoClient
from pymongo.errors import PyMongoError

PORT = 27027  # not the usual 27017, so another MongoDB on this computer is left alone
HOME = Path(os.environ.get("PYVAULT_MONGO_DIR", "~/.local/share/pyvault-mongo")).expanduser()
DATA, LOG = HOME / "data", HOME / "mongod.log"
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
ENV_NAME = "PYVAULT_MONGO_URI"


def find_mongod() -> str:
    found = shutil.which("mongod")
    if found:
        return found
    local = sorted(Path("~/.local/opt").expanduser().glob("mongodb-linux-*/bin/mongod"))
    if not local:
        sys.exit("mongod not found: see docs/web_guide.md to install MongoDB")
    return str(local[-1])


def running() -> bool:
    try:
        with MongoClient("127.0.0.1", PORT, serverSelectionTimeoutMS=800) as client:
            client.admin.command("ping")
        return True
    except PyMongoError:
        return False


def write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as file:
        file.write(text)
    path.chmod(0o600)


def save_uri(uri: str) -> None:
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    lines = [line for line in lines if not line.startswith(f"{ENV_NAME}=")]
    write_private(ENV_FILE, "\n".join([*lines, f"{ENV_NAME}={uri}", ""]))


def create_users() -> None:
    """Only possible once: MongoDB allows a local client to create the very first user."""
    admin, app = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    write_private(HOME / "admin-password", admin + "\n")
    with MongoClient("127.0.0.1", PORT) as client:
        client.admin.command("createUser", "admin", pwd=admin, roles=["root"])
    with MongoClient("127.0.0.1", PORT, username="admin", password=admin) as client:
        client.pyvault.command("createUser", "pyvault", pwd=app, roles=["readWrite"])
    save_uri(f"mongodb://pyvault:{app}@127.0.0.1:{PORT}/pyvault")


def start() -> None:
    if running():
        print("MongoDB is already running")
        return
    DATA.mkdir(parents=True, exist_ok=True)
    HOME.chmod(0o700)
    first = not (HOME / "admin-password").exists()
    subprocess.run(
        [find_mongod(), "--fork", "--auth", "--bind_ip", "127.0.0.1", "--port", str(PORT)]
        + ["--dbpath", str(DATA), "--logpath", str(LOG), "--wiredTigerCacheSizeGB", "0.25"]
        + ["--nounixsocket"],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    if first:
        create_users()
        print(f"users created; the address is in {ENV_FILE}")
    print(f"MongoDB is running on 127.0.0.1:{PORT}")


def stop() -> None:
    subprocess.run([find_mongod(), "--shutdown", "--dbpath", str(DATA)], check=False)


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action == "start":
        start()
    elif action == "stop":
        stop()
    elif action == "status":
        print("running" if running() else "stopped")
    else:
        sys.exit("usage: mongo_local.py start|stop|status")
