"""Line-level edits to an existing Copyparty configuration."""

import codecs
import re
import secrets
from collections import defaultdict

from .config import check, name_ok, password_hash


def fields(raw):
    """Preserve indentation, separators, inline comments and the original line ending."""
    comment = re.search(r"[ \t]{2}#", raw)
    code = raw[: comment.start() if comment else None].rstrip()
    match = re.fullmatch(r"([ \t]*)([^:]+?)([ \t]*:[ \t]*)(.*)", code)
    check(match, "Cannot safely edit this config line.")
    return (*match.groups(), raw[len(code) :])


def remove_line(indent, suffix):
    # Keep any annotation as a standalone comment.
    return indent + suffix.lstrip() if "#" in suffix else ""


def rewrite_members(raw, replacements, add=None):
    """Change exact names, including explicit exclusions, leaving other tokens alone."""
    indent, key, colon, value, suffix = fields(raw)
    parts = re.split(r"([ \t]*,[ \t]*)", value)
    if not add and not any(part in replacements for part in parts[::2]):
        return raw
    result = ""
    for i in range(0, len(parts), 2):
        name = replacements.get(parts[i], parts[i])
        if name:
            result += (parts[i - 1] if result else "") + name
    if add:
        result += (", " if result else "") + add
    if result == value:
        return raw
    # An empty Copyparty rule (e.g. "r:") means everyone, never nobody.
    if not result:
        return remove_line(indent, suffix)
    return indent + key + colon + result + suffix


def changed_grants(server, changes, target):
    check(isinstance(changes, dict), "Invalid volume permissions.")
    grants = {}
    for url, flags in changes.items():
        volume = server.volumes.get(url)
        check(volume and volume.editable, "Unknown or read-only volume.")
        check(
            isinstance(flags, str) and re.fullmatch(r"[rwmdgGhaA.]{0,10}", flags),
            "Invalid volume permissions.",
        )
        if set(volume.grants(target)) != set(flags.replace("A", "rwmda.")):
            grants[url] = flags
    return grants


class Patch:
    """Preserve original line numbers until every change has been collected."""

    def __init__(self, server):
        self.server = server
        self.lines = server.lines.copy()
        self.extra = defaultdict(list)
        self.sections = {}

    def append(self, section, entry):
        if section in self.server.insert_after:
            idx = self.server.insert_after[section]
            indent = re.match(r"[ \t]*", self.server.lines[idx]).group() or "  "
            self.extra[idx].append(indent + entry)
        else:
            self.sections.setdefault(section, []).append("  " + entry)

    def permissions(self, old, name, grants):
        for url, volume in self.server.volumes.items():
            if old and (name != old or url in grants):
                replacements = {old: None if url in grants else name, "-" + old: "-" + name if name else None}
                for i in volume.access_lines:
                    self.lines[i] = rewrite_members(self.lines[i], replacements)
            if grants.get(url):
                i = volume.insert_after
                if not volume.has_accs:
                    self.extra[i].append("  accs:")
                self.extra[i].append("    " + grants[url] + ": " + name)

    def finish(self, preview):
        original = self.server.files[self.server.path]
        newline = "\r\n" if b"\r\n" in original else "\n"
        chunks = []
        for i, line in enumerate(self.lines):
            chunks.append(line)
            if i in self.extra:
                if line and not line.endswith(("\r", "\n")):
                    chunks.append(newline)
                chunks.extend(item + newline for item in self.extra[i])
        for section, entries in self.sections.items():
            if chunks:
                chunks.append(newline if chunks[-1].endswith("\n") else newline * 2)
            chunks.append(newline.join([section, *entries, ""]))
        text = "".join(chunks)
        if original and not original.endswith((b"\n", b"\r")):
            text = text.removesuffix(newline)
        raw = (codecs.BOM_UTF8 if original.startswith(codecs.BOM_UTF8) else b"") + text.encode()
        check(preview or raw != original, "No changes to save.")
        return raw


def edit(server, data, preview=False):
    """Construct a candidate config in memory. The caller reparses it before writing."""
    action = data.get("action")
    if preview and action != "delete":
        action = "edit" if data.get("original") else "create"
    check(action in ("create", "edit", "delete"), "Choose a valid account action.")
    old = name_ok(data.get("original")) if action != "create" else None
    users = server.accounts.users
    check(not old or old in users, "Unknown or read-only account.")
    name = None
    requested = set()
    grants = {}
    password = ""
    if action != "delete":
        name = name_ok(data.get("name"))
        check(name == old or name not in users, "Account already exists.")
        check(name not in server.external.users, "Account already exists in an included file.")
        groups = data.get("groups", server.accounts.memberships(old))
        check(isinstance(groups, list) and len(groups) <= 128, "Choose up to 128 groups.")
        requested = {name_ok(g) for g in groups}
        check("acct" not in requested, "All users belong to @acct automatically.")
        # A fixed membership can also occur in the main file. Leave that entry
        # untouched when the form submits only its editable checkboxes.
        requested.update(set(server.external.memberships(old)) & set(server.accounts.memberships(old)))
        grants = changed_grants(server, data.get("grants", {}), old)
        password = data.get("password", "")
        check(isinstance(password, str), "Enter a password.")
        if preview:
            credential = secrets.token_urlsafe(32)
        elif password:
            credential = password_hash(server.settings, name, password)
            check(credential != users.get(old), "Choose a different password.")
        else:
            check(old, "Set a password for the new account.")
            check(
                name == old
                or not server.settings.get("usernames")
                or server.settings.get("ah-alg", "none") == "none",
                "Renaming a hashed username requires a new password.",
            )
            credential = users[old]

    patch = Patch(server)
    if not old:
        patch.append("[accounts]", name + ": " + credential)
    else:
        i = server.account_lines[old]
        if not name or name != old or password or preview:
            indent, _, colon, _, suffix = fields(patch.lines[i])
            patch.lines[i] = (
                indent + name + colon + credential + suffix if name else remove_line(indent, suffix)
            )

    previous = set(server.accounts.memberships(old))
    for group in sorted(previous | requested):
        indices = server.group_lines.get(group)
        if group in previous:
            new_member = name if group in requested else None
            if new_member != old:
                for i in indices:
                    patch.lines[i] = rewrite_members(patch.lines[i], {old: new_member})
        elif indices:
            i = indices[-1]
            patch.lines[i] = rewrite_members(patch.lines[i], {}, name)
        else:
            patch.append("[groups]", group + ": " + name)

    patch.permissions(old, name, grants)
    raw = patch.finish(preview)
    event = {
        "action": action,
        "name": name or old,
        "groups": sorted(requested),
        "added": sorted(requested - previous),
        "removed": sorted(previous - requested),
        "volumes": sorted(grants),
        "reset": bool(old and password),
    }
    if old and name and name != old:
        event["original"] = old
    return raw, event


def edit_group(server, data, preview=False):
    """Change one group's members and direct rules as a single validated edit."""
    action = data.get("action")
    check(action in ("create", "edit", "delete"), "Choose a valid group action.")
    creating, deleting = action == "create", action == "delete"
    name = name_ok(data.get("name") if creating else data.get("original"))
    check(name != "acct", "All signed-in users belong to @acct automatically.")
    check(creating or data.get("name", name) == name, "Group names cannot be changed.")
    managed = server.accounts
    external = server.external
    if creating:
        check(name not in managed.groups and name not in external.groups, "Group already exists.")
    else:
        check(name in managed.groups, "Unknown or read-only group.")

    target = "@" + name
    previous = managed.groups.get(name, set())
    fixed = external.groups.get(name, set()) | (previous - managed.users.keys())
    patch = Patch(server)
    indices = server.group_lines.get(name, [])
    if deleting:
        check(not fixed, "This group has members from an included file.")
        for volume in server.volumes.values():
            check(
                "-" + target not in volume.direct,
                f"Removing the exclusion for {target} on {volume.path} could widen access. Edit it manually.",
            )
            check(
                target not in volume.direct or volume.editable,
                f"{target} is still used by the read-only volume {volume.path}.",
            )
        requested = set()
        grants = {}
    else:
        members = data.get("members")
        check(isinstance(members, list), "Choose members for this group.")
        requested = {name_ok(user) for user in members}
        check(requested <= managed.users.keys() | fixed, "Choose existing accounts from the main config.")
        requested = (requested - fixed) | (previous & fixed)
        check(requested or fixed, "Choose at least one member. To remove a group, use delete group.")
        grants = changed_grants(server, data.get("grants", {}), target)

    added, removed = requested - previous, previous - requested
    if not indices:
        patch.append("[groups]", name + ": " + ", ".join(sorted(added)))
    elif added or removed:
        changes = dict.fromkeys(removed)
        for i in indices:
            extra = ", ".join(sorted(added)) if i == indices[-1] else None
            patch.lines[i] = rewrite_members(patch.lines[i], changes, extra)
    patch.permissions(None if creating else target, None if deleting else target, grants)
    return patch.finish(preview), {
        "kind": "group",
        "name": name,
        "action": action,
        "added": sorted(added),
        "removed": sorted(removed),
        "volumes": sorted(grants),
    }
