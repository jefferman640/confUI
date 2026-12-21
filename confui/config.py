"""Read Copyparty v2 configuration and evaluate access without touching shared files."""

import re
import tempfile
from argparse import Namespace
from dataclasses import dataclass, field
from pathlib import Path

from copyparty import __main__ as cp
from copyparty.authsrv import AuthSrv, split_cfg_ln
from copyparty.pwhash import HAVE_ARGON2, PWHash


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def check(condition, message):
    if not condition:
        raise Problem(message)


def name_ok(value):
    check(
        isinstance(value, str) and re.fullmatch(r"\w[\w.@-]{0,62}", value),
        "Use 1–63 letters, digits, dots, @, underscores or hyphens. Start with a letter, digit or underscore.",
    )
    check(not value.startswith("s_"), "Names starting with s_ are reserved for shares.")
    return value


def password_hash(settings, user, password):
    check(
        isinstance(password, str)
        and password.isprintable()
        and password == password.strip()
        and 0 < len(password.encode()) <= 64,
        "Enter a nonempty password of up to 64 bytes using printable characters without surrounding spaces.",
    )
    if settings.get("ah-alg", "none") == "none":
        check(
            not password.startswith("#") and "  #" not in password and "$" not in password,
            "Avoid config comments and $ in plaintext passwords.",
        )
        check(
            not (password.startswith("+") and len(password) == 33), "Choose a password unlike a stored hash."
        )
        return password
    check(
        settings.get("ah-salt"),
        "Supply the server's existing ah-salt.txt with --ah-salt-file to set passwords.",
    )
    if settings["ah-alg"].split(",")[0] == "argon2" and not HAVE_ARGON2:
        raise Problem("Setting Argon2 passwords requires argon2-cffi in the Python running ConfUI.")
    value = f"{user}:{password}" if settings.get("usernames") else password
    return hash_credential(settings, value)


def hash_credential(settings, value):
    # A new instance avoids retaining the plaintext in PWHash's login cache.
    check(0 < len(value) <= 255, "Invalid credential length.")
    try:
        return PWHash(Namespace(ah_alg=settings["ah-alg"], ah_salt=settings["ah-salt"])).hash(value)
    except (ValueError, ImportError, AttributeError, OverflowError) as exc:
        raise Problem("Check Copyparty password hashing settings and dependencies.") from exc


@dataclass
class Accounts:
    users: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)

    def add_line(self, section, line):
        key, sep, value = line.partition(":")
        key, value = name_ok(key.strip()), value.strip()
        check(sep, "Expected a colon after the account or group name.")
        if section == "[accounts]":
            check(key not in self.users, f"Duplicate account {key}.")
            self.users[key] = value
        else:
            check(key != "acct", "The acct group is reserved by Copyparty.")
            members = {name_ok(member.strip()) for member in value.split(",")}
            self.groups.setdefault(key, set()).update(members)

        return key

    def render(self):
        lines = ["[accounts]"]
        lines.extend(f"  {u}: {p}" for u, p in sorted(self.users.items()))
        if self.groups:
            lines.extend(["", "[groups]"])
            lines.extend(f"  {g}: {', '.join(sorted(members))}" for g, members in sorted(self.groups.items()))
        return "\n".join(lines) + "\n"

    def memberships(self, user):
        return sorted(g for g in self.groups if user in self.groups[g])


def config_line(raw):
    return raw.replace("\t", " ").split("  #")[0].strip()


@dataclass
class Volume:
    path: str
    editable: bool
    source: str = ""
    rules: list = field(default_factory=list)
    access_lines: list = field(default_factory=list)
    insert_after: int | None = None
    has_accs: bool = False

    def grants(self, name):
        flags = ""
        for rule in self.rules:
            perm, members = rule.split(":", 1)
            if name in [v.strip() for v in members.split(",")]:
                flags += perm.replace("A", "rwmda.")
        return "".join(dict.fromkeys(flags))


class Server:
    """A fresh, read-only view of the config tree, with line numbers in the main file."""

    def __init__(self, path, raw=None):
        self.path = path
        self.settings = {}
        self.accounts = Accounts()
        self.external = Accounts()
        self.volumes = {}
        self.references = {}
        self.files = {}
        self.account_lines = {}
        self.group_lines = {}
        self.insert_after = {}
        self._load(path, raw)
        s = self.settings
        alg = s.get("ah-alg", "none")
        check(
            isinstance(alg, str) and (alg == "none" or alg.split(",")[0] in ("scrypt", "argon2", "sha2")),
            "Unsupported ah-alg.",
        )
        if "ah-salt" in s:
            check(isinstance(s["ah-salt"], str) and "$" not in s["ah-salt"], "Expected a literal ah-salt.")
        check(all(v.source for v in self.volumes.values()), "Missing filesystem path for a volume.")

    def _load(self, path, raw=None):
        check(path not in self.files and len(self.files) < 256, "Repeated or excessive config includes.")
        if raw is None:
            check(path.is_file(), "Expected a regular Copyparty config file.")
            raw = path.read_bytes()
        self.files[path] = raw
        main = path == self.path
        accounts = self.accounts if main else self.external
        lines = raw.decode("utf-8-sig").splitlines(keepends=True)
        if main:
            self.lines = lines
        section = subsection = ""
        for i, raw_line in enumerate(lines):
            line = config_line(raw_line)
            if not line or line.startswith("#"):
                continue
            if line.startswith("% "):
                target = line[1:].strip()
                check("$" not in target, "Use literal paths for configuration includes.")
                included = (path.parent / target).resolve(strict=True)
                if included.is_dir():
                    for child in sorted(included.iterdir()):
                        if child.suffix.lower() == ".conf" and not child.name.startswith("."):
                            self._load(child.resolve(strict=True))
                else:
                    self._load(included)
                # Only whole sections can be mapped unambiguously back to one file.
                section = ""
                continue
            if line.startswith("["):
                section = line.removesuffix(":")
                subsection = ""
                if section.startswith("[/") and section.endswith("]"):
                    url = section[1:-1].rstrip("/") or "/"
                    check(
                        "$" not in url.replace("${u}", "") and "%" not in url and url not in self.volumes,
                        "Use unique volume URLs. Only the ${u} template is supported.",
                    )
                    volume = Volume(url, main and "${u}" not in url)
                    self.volumes[url] = volume
                else:
                    check(section in ("[global]", "[accounts]", "[groups]"), "Unsupported config section.")
                    if main:
                        self.insert_after[section] = i
                continue
            if section == "[global]":
                for k, v in split_cfg_ln(line).items():
                    k = k.lstrip("-")
                    check(
                        not k.startswith("idp-")
                        and k not in ("a", "v", "c", "grp", "grp-all", "ipu", "chpw"),
                        "Unsupported authentication or volume override in [global].",
                    )
                    self.settings[k] = v
            elif section in ("[accounts]", "[groups]"):
                check("$" not in line, "Accounts or groups with environment substitutions cannot be edited.")
                key = accounts.add_line(section, line)
                if main:
                    self.insert_after[section] = i
                    if section == "[accounts]":
                        self.account_lines[key] = i
                    else:
                        self.group_lines.setdefault(key, []).append(i)
            elif section.startswith("[/"):
                if line in ("accs:", "flags:"):
                    check(volume.source, "Missing filesystem path before volume options.")
                    subsection = line
                    if line == "accs:":
                        volume.has_accs = True
                        volume.insert_after = i
                elif not subsection:
                    check(not volume.source, "Expected accs: or flags: after the volume path.")
                    check(
                        "$" not in line.replace("${u}", "") and ("${u}" in volume.path) == ("${u}" in line),
                        "Use a literal path, or put ${u} in both the volume URL and its filesystem path.",
                    )
                    volume.source = line
                    volume.insert_after = i
                elif subsection == "accs:":
                    check(re.fullmatch(r"[rwmdgGhaA.]+:[^:]*", line), "Invalid volume access rule.")
                    volume.rules.append(line)
                    if main:
                        volume.access_lines.append(i)
                    volume.insert_after = i
                    for ref in line.split(":", 1)[1].split(","):
                        ref = ref.strip().removeprefix("-")
                        if ref and not (ref == "${u}" and "${u}" in volume.path):
                            self.references.setdefault(ref, set()).add(volume.path)
            else:
                raise Problem("Expected a v2 section header. Includes must contain complete sections.")

    def inspect(self):
        """Evaluate only access rules in scratch folders. Never run config hooks or touch shares."""
        managed = self.accounts
        users = {**self.external.users, **managed.users}
        check(
            len({u.casefold() for u in users}) == len(managed.users) + len(self.external.users),
            "Account names must be unique, including accounts in the main config.",
        )
        groups = {}
        for source in (self.external, managed):
            for group, members in source.groups.items():
                check(members <= users.keys(), f"Group {group} still refers to a missing account.")
                groups.setdefault(group, set()).update(members)
        for ref, volumes in self.references.items():
            if (
                ref not in ("*", "@acct")
                and ref not in users
                and not (ref.startswith("@") and ref[1:] in groups)
            ):
                raise Problem(
                    f"{ref} is still used by {', '.join(sorted(volumes))}. Update the main config first."
                )
        check(
            len(set(users.values())) == len(users) or self.settings.get("usernames"),
            "Password-only login requires a unique password for every account.",
        )

        with tempfile.TemporaryDirectory() as tmp:
            # Use fake credentials here. Validation never needs the original password or salt.
            auth = Accounts({u: f"u{i}" for i, u in enumerate(users)}, groups)
            lines = [auth.render()]
            for i, (volume, info) in enumerate(self.volumes.items()):
                folder = Path(tmp) / str(i)
                folder.mkdir()
                source = folder / "${u}" if "${u}" in volume else folder
                lines.extend([f"[{volume}]", str(source), "accs:", *info.rules])
            path = Path(tmp) / "check.conf"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            try:
                access = {u: {} for u in users}
                if self.volumes:
                    vfs = check_access(path).vfs
                    for u in users:
                        for target in vfs.all_vols:
                            access[u]["/" + target] = vfs.get_perms(target, u)
            except (Exception, SystemExit) as exc:
                raise Problem(
                    "Copyparty rejected these accounts or volume rules. Check the server config."
                ) from exc

        rows = []
        for u in sorted(users, key=str.casefold):
            rows.append(
                {
                    "name": u,
                    "managed": u in managed.users,
                    "groups": managed.memberships(u),
                    "fixed": self.external.memberships(u),
                    "access": {v: p for v, p in access[u].items() if p},
                    "grants": {url: v.grants(u) for url, v in self.volumes.items() if v.editable},
                }
            )
        return {
            "accounts": rows,
            "groups": sorted(groups),
            "volumes": list(self.volumes),
            "mounts": [
                {"path": v.path, "source": v.source, "rules": v.rules, "editable": v.editable}
                for v in self.volumes.values()
            ],
        }


def check_access(path):
    # Copyparty 1.20's parser creates default salts. Keep these in the scratch
    # directory, even when ConfUI runs as the same user as the file server.
    original = cp.E.cfg
    try:
        cp.E.cfg = str(path.parent)
        args = cp.run_argparse(["cp", "-c", str(path), "--no-ses", "--casechk=n"], cp.RiceFormatter, 0, 100)
    finally:
        cp.E.cfg = original
    args.E = cp.E
    args.shenvexp = cp.expand_osenv_c
    args.du_iwho = args.ver_iwho = 0
    args.shr1 = args.vname = ""
    args.mte = args.mth = args.exp_lg = args.exp_md = {}
    return AuthSrv(args, None)
