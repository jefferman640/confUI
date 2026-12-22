"""Read Copyparty v2 configuration and evaluate access without touching shared files."""

import re
import tempfile
import threading
from argparse import Namespace
from copy import copy, deepcopy
from dataclasses import dataclass, field
from functools import lru_cache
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


def password_issue(settings):
    alg = settings.get("ah-alg", "none").split(",")[0]
    if alg == "none":
        return ""
    if not settings.get("ah-salt"):
        return "Supply the server's existing ah-salt.txt with --ah-salt-file to set passwords."
    if alg == "argon2" and not HAVE_ARGON2:
        return "Setting Argon2 passwords requires argon2-cffi in the Python running ConfUI."
    return ""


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
    issue = password_issue(settings)
    check(not issue, issue)
    value = f"{user}:{password}" if settings.get("usernames") else password
    return hash_credential(settings, value)


def hash_credential(settings, value):
    # A new instance avoids retaining the plaintext in PWHash's login cache.
    check(0 < len(value) <= 255, "Invalid credential length.")
    try:
        stored = PWHash(Namespace(ah_alg=settings["ah-alg"], ah_salt=settings["ah-salt"])).hash(value)
    except (ValueError, ImportError, AttributeError, OverflowError, RuntimeError) as exc:
        raise Problem("Check Copyparty password hashing settings and dependencies.") from exc
    check(re.fullmatch(r"\+[A-Za-z0-9_-]{32}", stored), "Check the Copyparty password hashing settings.")
    return stored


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

    def by_user(self):
        result = {}
        for group in sorted(self.groups):
            for user in self.groups[group]:
                result.setdefault(user, []).append(group)
        return result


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
    direct: dict = field(default_factory=dict)
    targets: list = field(default_factory=list)

    def add_rule(self, line):
        flags, members = line.split(":")
        names = tuple(v.strip() for v in members.split(",")) if members.strip() else ("*",)
        self.rules.append(line)
        self.targets.append((flags, names))
        for name in names:
            combined = self.direct.get(name, "") + flags.replace("A", "rwmda.")
            self.direct[name] = "".join(dict.fromkeys(combined))

    def grants(self, name):
        return self.direct.get(name, "")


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
        self.has_includes = False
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
                self.has_includes = True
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
                    volume.add_rule(line)
                    if main:
                        volume.access_lines.append(i)
                    volume.insert_after = i
                    for ref in line.split(":", 1)[1].split(","):
                        ref = ref.strip().removeprefix("-")
                        if ref and not (ref == "${u}" and "${u}" in volume.path):
                            self.references.setdefault(ref, set()).add(volume.path)
            else:
                raise Problem("Expected a v2 section header. Includes must contain complete sections.")

    def identities(self):
        """Validate all references, including those outside the edited file."""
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
                hint = (
                    "Keep a member or remove the group rule first."
                    if ref.startswith("@")
                    else "Check references in the included files."
                )
                raise Problem(f"{ref} is still used by {', '.join(sorted(volumes))}. {hint}")
        check(
            len(set(users.values())) == len(users) or self.settings.get("usernames"),
            "Password-only login requires a unique password for every account.",
        )

        return users, groups

    def access_for(self, name):
        """Preview a single account. Saves always validate the full set of users."""
        users, groups = self.identities()
        check(name in users, "Unknown account.")
        # A shared rule on a home template can grant access to *other* users'
        # folders. In this case the complete set of expansions is required.
        templates = [v for v in self.volumes.values() if "${u}" in v.path]
        if any(set(v.direct) - {"${u}"} for v in templates):
            return self._access(users, groups, only=name)[name]
        # Also use the full parser when expanding a template could shadow another
        # mount. This catches conflicts introduced by an account rename.
        if templates:
            paths = {v.path for v in self.volumes.values() if "${u}" not in v.path}
            for volume in templates:
                for user in users:
                    path = volume.path.replace("${u}", user)
                    check(path not in paths, f"The template would create a duplicate volume at {path}.")
                    paths.add(path)
        member_of = {group: {name} for group, members in groups.items() if name in members}
        keep = {name, "*", "@acct", "${u}"} | {"@" + group for group in member_of}
        return self._access([name], member_of, keep=keep)[name]

    def _access(self, users, groups, only=None, keep=None):
        """Evaluate access rules in scratch folders. Never run hooks or touch shares."""
        access = {u: {} for u in ([only] if only else users)}
        if not self.volumes:
            return access
        with tempfile.TemporaryDirectory() as tmp:
            # Use fake credentials here. Validation never needs the original password or salt.
            auth = Accounts({u: f"u{i}" for i, u in enumerate(users)}, groups)
            lines = [auth.render()]
            for i, (volume, info) in enumerate(self.volumes.items()):
                folder = Path(tmp) / str(i)
                folder.mkdir()
                source = folder / "${u}" if "${u}" in volume else folder
                lines.extend([f"[{volume}]", str(source), "accs:"])
                if keep is None:
                    lines.extend(info.rules)
                else:
                    # Keep applicable exclusions, group names and public rules
                    # intact. An empty rule would be a public grant, so omit it.
                    for flags, targets in info.targets:
                        names = [t for t in targets if t.removeprefix("-") in keep]
                        if names:
                            lines.append(flags + ": " + ", ".join(names))
            path = Path(tmp) / "check.conf"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            try:
                vfs = check_access(path).vfs
                for target, volume in vfs.all_vols.items():
                    a = volume.axs
                    granted = a.uread.union(
                        a.uwrite, a.umove, a.udel, a.uget, a.upget, a.uhtml, a.uadmin, a.udot
                    )
                    for user in granted:
                        if user in access:
                            flags = vfs.get_perms(target, user)
                            if flags:
                                access[user]["/" + target] = flags
            except (Exception, SystemExit) as exc:
                raise Problem(
                    "Copyparty rejected these accounts or volume rules. Check the server config."
                ) from exc

        return access

    def inspect(self):
        users, groups = self.identities()
        access = self._access(users, groups)
        managed = self.accounts
        editable_groups = managed.by_user()
        fixed_groups = self.external.by_user()
        grants = {}
        for volume in self.volumes.values():
            if volume.editable:
                for target, flags in volume.direct.items():
                    grants.setdefault(target, {})[volume.path] = flags
        rows = []
        for u in sorted(users, key=str.casefold):
            rows.append(
                {
                    "name": u,
                    "managed": u in managed.users,
                    "groups": editable_groups.get(u, []),
                    "fixed": fixed_groups.get(u, []),
                    "access": access[u],
                    "grants": grants.get(u, {}),
                }
            )
        return {
            "accounts": rows,
            "groups": sorted(groups),
            "groupInfo": [
                {
                    "name": g,
                    "managed": g in managed.groups,
                    "included": g in self.external.groups,
                    "grants": grants.get("@" + g, {}),
                }
                for g in sorted(groups)
            ],
            "volumes": list(self.volumes),
            "mounts": [
                {"path": v.path, "source": v.source, "rules": v.rules, "editable": v.editable}
                for v in self.volumes.values()
            ],
        }


class RuleChecker(AuthSrv):
    def _map_volume_idp(self, src, dst, mount, daxs, mflags, un_gns):
        # Copyparty tries the same literal path once for every user and group.
        # Its empty-user case maps that path once. Only templates need the full
        # expansion. Memberships still reach Copyparty's rule evaluator unchanged.
        if "$" not in src and "$" not in dst:
            un_gns = {}
        return super()._map_volume_idp(src, dst, mount, daxs, mflags, un_gns)


_parser_lock = threading.Lock()


@lru_cache(maxsize=1)
def _parser_defaults():
    # Parsing hundreds of CLI options also creates default salts. Do that once
    # in an isolated directory, before giving the parser any configuration.
    with tempfile.TemporaryDirectory() as scratch:
        original = cp.E.cfg
        try:
            cp.E.cfg = scratch
            args = cp.run_argparse(["cp", "--no-ses", "--casechk=n"], cp.RiceFormatter, 0, 100)
        finally:
            cp.E.cfg = original
        args.c = []  # Ignore the environment-derived PRTY_CONFIG default.
        paths = [k for k, value in vars(args).items() if isinstance(value, str) and scratch in value]
        return args, scratch, paths


def check_access(path):
    # AuthSrv mutates its arguments. Never share the active Namespace, credentials,
    # paths or permission state across requests.
    with _parser_lock:
        defaults, scratch, paths = _parser_defaults()
    args = deepcopy(defaults)
    args.E = copy(cp.E)
    args.E.cfg = str(path.parent)
    for key in paths:
        setattr(args, key, getattr(args, key).replace(scratch, args.E.cfg))
    args.c = [str(path)]
    args.shenvexp = cp.expand_osenv_c
    args.du_iwho = args.ver_iwho = 0
    args.shr1 = args.vname = ""
    args.mte = args.mth = args.exp_lg = args.exp_md = {}
    return RuleChecker(args, None)
