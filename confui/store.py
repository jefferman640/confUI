"""Read the selected file on every request and publish only validated edits."""

import hmac
import os
import secrets
import stat
import tempfile
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from .auth import session_tag, usable_admins
from .config import Problem, Server, check
from .editor import edit


def publish(path, content, verify):
    """Atomically replace the selected config, keeping the existing owner and mode."""
    with path.open("r+b") as current:
        if os.name == "posix":
            import fcntl

            fcntl.flock(current, fcntl.LOCK_EX)
        info = os.fstat(current.fileno())
        check(info.st_nlink == 1, "Cannot atomically replace a hard-linked configuration.")
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            stage = Path(out.name)
            try:
                out.write(content)
                out.flush()
                if hasattr(os, "fchown"):
                    os.fchown(out.fileno(), info.st_uid, info.st_gid)
                os.chmod(stage, stat.S_IMODE(info.st_mode))
                os.fsync(out.fileno())
                out.close()
                verify()
                if not os.path.samestat(info, path.stat()) or path.is_symlink():
                    raise Problem("Config replaced during save. Refresh and try again.", 409)
                if os.name == "nt":
                    current.close()  # Windows cannot replace an open destination.
                os.replace(stage, path)
            finally:
                stage.unlink(missing_ok=True)


class Store:
    def __init__(self, config, port=None, salt_file=None, admins=()):
        self.config = config.expanduser().resolve(strict=True)
        self.salt_file = salt_file
        self.port_override = port
        self.lock = threading.Lock()
        self.secret = secrets.token_bytes(32)
        self.activity = deque(maxlen=100)
        self.server, _ = self.read()
        self.server.inspect()
        self.admins = usable_admins(self.server, admins)
        self.reserved_admins = frozenset(admins)

    @property
    def port(self):
        ports = str(self.server.settings.get("p", 3923))
        first = ports.split(",")[0].split("-")[0].strip()
        port = self.port_override or (int(first) if first.isdecimal() else 3923)
        return port if 0 < port <= 65535 else 3923

    def read(self, revision=None, login=None):
        server = Server(self.config)
        tag = hmac.new(self.secret, digestmod="sha256")
        for path, raw in server.files.items():
            tag.update(os.fsencode(path) + b"\0" + len(raw).to_bytes(8, "big") + raw)
        if self.salt_file and "ah-salt" not in server.settings:
            salt = self.salt_file.read_text(encoding="utf-8").strip()
            server.settings["ah-salt"] = salt
            tag.update(salt.encode())
        if login:
            user, stamp = login
            if user not in self.admins or not hmac.compare_digest(
                stamp, session_tag(server, user, self.secret)
            ):
                raise Problem("Your account changed. Sign in again.", 401)
        if revision is not None and revision != tag.hexdigest():
            raise Problem("Config changed on disk. Refresh and try again.", 409)
        return server, tag.hexdigest()

    def snapshot(self, login=None):
        with self.lock:
            self.server, revision = self.read(login=login)
            result = self.server.inspect()
            for row in result["accounts"]:
                row["editorAdmin"] = row["name"] in self.admins
            settings = self.server.settings
            # Never send arbitrary config text, credentials, salts or hook commands to the client.
            return dict(
                result,
                signedInAs=login[0] if login else None,
                revision=revision,
                activity=list(self.activity),
                port=self.port,
                config=str(self.config),
                includes=len(self.server.files) - 1,
                usernames=bool(settings.get("usernames")),
                algorithm=settings.get("ah-alg", "none").split(",")[0],
                salted=bool(settings.get("ah-salt")),
                theme=settings.get("theme", "0") if str(settings.get("theme", "0")).isdecimal() else "0",
                https=bool(settings.get("https-only")),
                noReload=bool(settings.get("no-reload")),
            )

    def protect_admin(self, data):
        if not self.admins:
            return
        original = data.get("original")
        if isinstance(original, str) and original in self.reserved_admins:
            check(
                data.get("action") != "delete" and data.get("name") == original,
                "Remove this name from --admin before renaming or deleting the account.",
            )
        target = data.get("name")
        if isinstance(target, str) and target in self.reserved_admins:
            check(original == target and data.get("action") != "create", "Reserved ConfUI admin name.")

    def preview(self, data, login=None):
        with self.lock:
            server, _ = self.read(data.get("revision"), login)
            self.protect_admin(data)
            raw, event = edit(server, data, preview=True)
            rows = Server(self.config, raw).inspect()["accounts"]
            return next(row["access"] for row in rows if row["name"] == event["name"])

    def change(self, data, login=None):
        with self.lock:
            revision = data.get("revision")
            if not isinstance(revision, str):
                raise Problem("Refresh before editing.", 409)
            server, _ = self.read(revision, login)
            self.protect_admin(data)
            raw, event = edit(server, data)
            Server(self.config, raw).inspect()
            publish(self.config, raw, lambda: self.read(revision, login))
            if login:
                event["by"] = login[0]
            event["time"] = datetime.now(timezone.utc).isoformat()
            self.activity.appendleft(event)
