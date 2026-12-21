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


def edit(server, data, preview=False):
    """Construct a candidate config in memory. The caller reparses it before writing."""
    action = data.get("action")
    if preview:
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
        name = name_ok(data.get("name") or ("preview-" + secrets.token_hex(6) if preview else ""))
        check(name == old or name not in users, "Account already exists.")
        check(name not in server.external.users, "Account already exists in an included file.")
        groups = data.get("groups", server.accounts.memberships(old))
        check(isinstance(groups, list) and len(groups) <= 128, "Choose up to 128 groups.")
        requested = {name_ok(g) for g in groups}
        check("acct" not in requested, "All users belong to @acct automatically.")
        # A fixed membership can also occur in the main file. Leave that entry
        # untouched when the form submits only its editable checkboxes.
        requested.update(set(server.external.memberships(old)) & set(server.accounts.memberships(old)))
        changes = data.get("grants", {})
        check(isinstance(changes, dict), "Invalid volume permissions.")
        for url, flags in changes.items():
            volume = server.volumes.get(url)
            check(volume and volume.editable, "Unknown or read-only volume.")
            check(
                isinstance(flags, str) and re.fullmatch(r"[rwmdgGhaA.]{0,10}", flags),
                "Invalid volume permissions.",
            )
            if set(volume.grants(old)) != set(flags):
                grants[url] = flags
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

    lines = server.lines.copy()
    extra = defaultdict(list)
    sections = {}
    original = server.files[server.path]
    newline = "\r\n" if b"\r\n" in original else "\n"

    def append(section, entry):
        if section in server.insert_after:
            idx = server.insert_after[section]
            indent = re.match(r"[ \t]*", server.lines[idx]).group() or "  "
            extra[idx].append(indent + entry)
        else:
            sections.setdefault(section, []).append("  " + entry)

    if not old:
        append("[accounts]", name + ": " + credential)
    else:
        i = server.account_lines[old]
        if not name or name != old or password or preview:
            indent, _, colon, _, suffix = fields(lines[i])
            lines[i] = indent + name + colon + credential + suffix if name else remove_line(indent, suffix)

    previous = set(server.accounts.memberships(old))
    for group in sorted(previous | requested):
        indices = server.group_lines.get(group)
        if group in previous:
            new_member = name if group in requested else None
            if new_member != old:
                for i in indices:
                    lines[i] = rewrite_members(lines[i], {old: new_member})
        elif indices:
            i = indices[-1]
            lines[i] = rewrite_members(lines[i], {}, name)
        else:
            append("[groups]", group + ": " + name)

    for url, volume in server.volumes.items():
        if old and (name != old or url in grants):
            replacements = {old: None if url in grants else name, "-" + old: "-" + name if name else None}
            for i in volume.access_lines:
                lines[i] = rewrite_members(lines[i], replacements)
        if grants.get(url):
            i = volume.insert_after
            if not volume.has_accs:
                extra[i].append("  accs:")
            extra[i].append("    " + grants[url] + ": " + name)

    chunks = []
    for i, line in enumerate(lines):
        chunks.append(line)
        if i in extra:
            if line and not line.endswith(("\r", "\n")):
                chunks.append(newline)
            chunks.extend(item + newline for item in extra[i])
    for section, entries in sections.items():
        if chunks:
            chunks.append(newline if chunks[-1].endswith("\n") else newline * 2)
        chunks.append(newline.join([section, *entries, ""]))
    text = "".join(chunks)
    if original and not original.endswith((b"\n", b"\r")):
        text = text.removesuffix(newline)
    raw = (codecs.BOM_UTF8 if original.startswith(codecs.BOM_UTF8) else b"") + text.encode()
    check(preview or raw != original, "No changes to save.")
    event = {
        "action": action,
        "name": name or old,
        "groups": sorted(requested),
        "reset": bool(old and password),
    }
    if old and name and name != old:
        event["original"] = old
    return raw, event
