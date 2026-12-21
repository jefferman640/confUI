"""Explicit ConfUI admins authenticated against the selected Copyparty config."""

import hmac
import json
import secrets
import sys

from .config import HAVE_ARGON2, Problem, check, hash_credential, name_ok


def credential(server, name):
    # An account must have exactly one source and a real password.
    if name in server.accounts.users and name in server.external.users:
        return None
    return server.accounts.users.get(name, server.external.users.get(name))


def is_hash(value):
    return len(value) == 33 and value.startswith("+")


def usable_admins(server, names):
    """A missing backup must not block a valid primary, or vice versa."""
    valid = set()
    for name in dict.fromkeys(names):
        stored = credential(server, name_ok(name))
        reason = None
        if not stored:
            reason = "missing account or empty password"
        elif is_hash(stored):
            alg = server.settings.get("ah-alg", "none").split(",")[0]
            if alg == "none":
                reason = "a stored hash needs an explicit ah-alg"
            elif not server.settings.get("ah-salt"):
                reason = "supply the existing salt with --ah-salt-file"
            elif alg == "argon2" and not HAVE_ARGON2:
                reason = "Argon2 login requires argon2-cffi"
        if reason:
            print(f"Skipping ConfUI admin {name!r} ({reason}).", file=sys.stderr)
        else:
            valid.add(name)
    check(not names or valid, "No usable --admin accounts. Check the config and admin names.")
    return frozenset(valid)


def session_tag(server, name, key):
    """Bind a session to the current credential, independent of unrelated edits."""
    settings = server.settings
    values = [
        name,
        credential(server, name),
        settings.get("ah-alg"),
        settings.get("ah-salt"),
        bool(settings.get("usernames")),
    ]
    return hmac.digest(key, json.dumps(values).encode(), "sha256")


def authenticate(store, name, password):
    if not isinstance(name, str) or name not in store.admins or not password:
        return None
    server, _ = store.read()
    stored = credential(server, name)
    if not stored:
        return None
    # Copyparty also accepts plaintext entries while hashing is enabled.
    # Never let a stored hash itself be submitted as the password.
    supplied = password
    if is_hash(stored):
        settings = server.settings
        if settings.get("ah-alg", "none") == "none" or not settings.get("ah-salt"):
            return None
        if settings.get("usernames"):
            supplied = f"{name}:{password}"
        try:
            supplied = hash_credential(settings, supplied)
        except Problem:
            return None
    if not secrets.compare_digest(stored.encode(), supplied.encode()):
        return None
    return name, session_tag(server, name, store.secret)
