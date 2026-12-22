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
from .config import Problem, Server, check, password_issue
from .editor import edit, edit_group


def publish(path, content, verify):
    """Atomically replace the selected config, keeping the existing owner and mode."""
    if path.is_symlink():
        raise Problem("Config replaced with a symlink. Check the path and restart ConfUI.", 409)
    with path.open("r+b") as current:
        if os.name == "posix":
            import fcntl

            try:
                fcntl.flock(current, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Problem("Another process is saving this config. Refresh and try again.", 409) from exc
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
                current_info = path.stat()
                if (
                    not os.path.samestat(info, current_info)
                    or info.st_mtime_ns != current_info.st_mtime_ns
                    or info.st_ctime_ns != current_info.st_ctime_ns
                    or path.is_symlink()
                ):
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
        server, revision = self.read()
        self.admins = usable_admins(server, admins)
        self.reserved_admins = frozenset(admins)
        self.remember(server, revision, server.inspect())

    def remember(self, server, revision, view):
        # Only store a fully validated revision. Published views are read-only.
        for row in view["accounts"]:
            row["editorAdmin"] = row["name"] in self.admins
        self.server = server
        self._revision = revision
        self._view = view

    @property
    def port(self):
        ports = str(self.server.settings.get("p", 3923))
        first = ports.split(",")[0].split("-")[0].strip()
        port = self.port_override or (int(first) if first.isdecimal() else 3923)
        return port if 0 < port <= 65535 else 3923

    def _load(self, raw=None):
        current = getattr(self, "server", None)
        if raw is None:
            check(self.config.is_file() and not self.config.is_symlink(), "Check the config file path.")
        if raw is None and current and not current.has_includes and not self.salt_file:
            # Always compare bytes, even if mtime and length are unchanged.
            raw = self.config.read_bytes()
            if current.files[self.config] == raw:
                return current, self._tag(current)
        server = Server(self.config, raw)
        if self.salt_file and "ah-salt" not in server.settings:
            server.settings["ah-salt"] = self.salt_file.read_text(encoding="utf-8").strip()
        return server, self._tag(server)

    def _tag(self, server):
        tag = hmac.new(self.secret, digestmod="sha256")
        for path, raw in server.files.items():
            tag.update(os.fsencode(path) + b"\0" + len(raw).to_bytes(8, "big") + raw)
        if self.salt_file:
            tag.update(server.settings["ah-salt"].encode())
        return tag.hexdigest()

    def read(self, revision=None, login=None):
        server, tag = self._load()
        if login:
            user, stamp = login
            if user not in self.admins or not hmac.compare_digest(
                stamp, session_tag(server, user, self.secret)
            ):
                raise Problem("Your account changed. Sign in again.", 401)
        if revision is not None and revision != tag:
            raise Problem("Config changed on disk. Refresh and try again.", 409)
        return server, tag

    def _inspect(self, server, revision):
        if revision != self._revision:
            self.remember(server, revision, server.inspect())
        return self._view

    def _candidate(self, server, raw):
        candidate, tag = self._load(raw)
        # A directory include can gain or lose a file while an edit is prepared.
        # Never mix its new contents with a draft based on the old revision.
        if candidate.files != {**server.files, self.config: raw} or candidate.settings != server.settings:
            raise Problem("Config changed on disk. Refresh and try again.", 409)
        return candidate, tag

    def snapshot(self, login=None):
        with self.lock:
            server, revision = self.read(login=login)
            result = self._inspect(server, revision)
            settings = server.settings
            # Never send arbitrary config text, credentials, salts or hook commands to the client.
            return dict(
                result,
                signedInAs=login[0] if login else None,
                revision=revision,
                activity=list(self.activity),
                port=self.port,
                config=str(self.config),
                includes=len(server.files) - 1,
                usernames=bool(settings.get("usernames")),
                algorithm=settings.get("ah-alg", "none").split(",")[0],
                salted=bool(settings.get("ah-salt")),
                passwordIssue=password_issue(settings),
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
            check(data.get("kind", "account") in ("account", "group"), "Unknown edit type.")
            server, revision = self.read(data.get("revision"), login)
            self._inspect(server, revision)
            if data.get("kind") == "group":
                raw, _ = edit_group(server, data, preview=True)
                candidate, _ = self._candidate(server, raw)
                after = candidate.inspect()
                return group_impact(self._view, after)
            self.protect_admin(data)
            raw, event = edit(server, data, preview=True)
            candidate, _ = self._candidate(server, raw)
            if event["action"] == "delete":
                candidate.inspect()
                return {}
            return candidate.access_for(event["name"])

    def change(self, data, login=None):
        with self.lock:
            check(data.get("kind", "account") in ("account", "group"), "Unknown edit type.")
            revision = data.get("revision")
            if not isinstance(revision, str):
                raise Problem("Refresh before editing.", 409)
            server, _ = self.read(revision, login)
            self._inspect(server, revision)
            if data.get("kind") == "group":
                raw, event = edit_group(server, data)
            else:
                self.protect_admin(data)
                raw, event = edit(server, data)
            candidate, next_revision = self._candidate(server, raw)
            view = candidate.inspect()
            publish(self.config, raw, lambda: self.read(revision, login))
            self.remember(candidate, next_revision, view)
            if login:
                event["by"] = login[0]
            event["time"] = datetime.now(timezone.utc).isoformat()
            self.activity.appendleft(event)


def group_impact(before, after):
    """Send each distinct permission change once, even for very large groups."""
    previous = {row["name"]: row["access"] for row in before["accounts"]}
    changes, deltas, indices = [], [], {}
    for row in after["accounts"]:
        name, access = row["name"], row["access"]
        old = previous[name]
        if old == access:
            continue
        delta = tuple(
            (path, old.get(path, ""), access.get(path, ""))
            for path in sorted(old.keys() | access.keys())
            if old.get(path) != access.get(path)
        )
        if delta not in indices:
            indices[delta] = len(deltas)
            deltas.append([{"path": p, "before": a, "after": b} for p, a, b in delta])
        changes.append({"name": name, "delta": indices[delta]})
    return {"count": len(changes), "changes": changes, "deltas": deltas}
