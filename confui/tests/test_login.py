"""Authentication uses local account credentials and a separate editor allowlist."""

import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from confui.config import Problem, password_hash
from confui.store import Store
from confui.web import create_app

LOCAL = "http://127.0.0.1:3924"
REMOTE = "https://accounts.example.net:8443"
CONFIG = """[global]
  usernames
[accounts]
  owner: owners-password
  backup: backup-password
  reader: other-password
[/files]
  ./files
  accs:
    A: reader
    r: @acct
"""


class AccountLogin(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "copyparty.conf"
        self.path.write_text(CONFIG)
        self.start()

    def start(self, names=("owner", "backup"), public_url=None, salt_file=None):
        self.store = Store(self.path, admins=names, salt_file=salt_file)
        self.client = create_app(self.store, None, 3924, public_url).test_client()

    def login(self, username="owner", password="owners-password", **kwargs):
        kwargs.setdefault("base_url", LOCAL)
        return self.client.post("/api/login", json={"username": username, "password": password}, **kwargs)

    def signed_in(self, *args):
        response = self.login(*args)
        self.assertEqual(response.status_code, 200, response.data)
        return {"Authorization": "Bearer " + response.json["token"]}

    def snapshot(self, auth):
        return self.client.get("/api/accounts", base_url=LOCAL, headers=auth)

    def change(self, auth, **edit):
        edit["revision"] = self.snapshot(auth).json["revision"]
        return self.client.post("/api/accounts", base_url=LOCAL, headers=auth, json=edit)

    def test_only_explicit_accounts_can_log_in_even_if_others_have_A(self):
        html = self.client.get("/", base_url=LOCAL).text
        self.assertIn('autocomplete="username"', html)
        self.assertNotIn("owner", html)
        for name, password in [
            ("reader", "other-password"),
            ("Owner", "owners-password"),
            ("owner", "backup-password"),
            ("", "owners-password"),
            (["owner"], "owners-password"),
            ("owner", ""),
        ]:
            response = self.login(name, password)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json, {"error": "Incorrect login or no ConfUI access."})
        auth = self.signed_in()
        state = self.snapshot(auth)
        self.assertEqual(state.json["signedInAs"], "owner")
        self.assertNotIn("owners-password", state.text)
        self.assertEqual({a["name"] for a in state.json["accounts"] if a["editorAdmin"]}, {"owner", "backup"})
        self.start()
        self.assertEqual(self.snapshot(auth).status_code, 401)
        self.signed_in()
        self.signed_in("backup", "backup-password")
        self.assertEqual(self.path.read_text(), CONFIG)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_deleted_or_reset_credentials_expire_only_the_affected_sessions(self):
        primary = self.signed_in()
        backup = self.signed_in("backup", "backup-password")
        response = self.change(backup, action="edit", original="owner", name="owner", password="replacement")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.snapshot(primary).status_code, 401)
        self.assertEqual(self.login().status_code, 401)
        primary = self.signed_in("owner", "replacement")
        self.assertEqual(self.snapshot(backup).status_code, 200)
        self.path.write_text(CONFIG.replace("  owner: owners-password\n", ""))
        self.assertEqual(self.snapshot(primary).status_code, 401)
        self.assertEqual(self.snapshot(backup).status_code, 200)
        with redirect_stderr(io.StringIO()):
            self.start()
        auth = self.signed_in("backup", "backup-password")
        attempt = self.change(auth, action="create", name="owner", password="not-the-owner")
        self.assertEqual(attempt.status_code, 400)

    def test_admin_names_protected_and_self_reset_requires_new_login(self):
        auth = self.signed_in()
        for original in ("backup", "owner"):
            for action in ("edit", "delete"):
                reply = self.change(auth, action=action, original=original, name="replaced")
                self.assertEqual(reply.status_code, 400)
        self.assertEqual(self.path.read_text(), CONFIG)
        reply = self.change(auth, action="edit", original="owner", name="owner", password="new-credential")
        self.assertEqual(reply.json, {"signInAgain": True})
        self.assertEqual(self.snapshot(auth).status_code, 401)
        self.signed_in("owner", "new-credential")

    def test_backup_admin_can_sign_in_while_primary_is_rate_limited(self):
        for _ in range(8):
            self.assertEqual(self.login("owner", "incorrect").status_code, 401)
        self.assertEqual(self.login().status_code, 429)
        self.signed_in("backup", "backup-password")
        self.assertEqual(self.login().status_code, 429)

    def test_hashed_passwords_use_the_server_mode_and_require_its_salt(self):
        salt = self.path.with_name("ah-salt.txt")
        salt.write_text("example-salt\n")
        for usernames in (True, False):
            settings = {"ah-alg": "sha2,3", "ah-salt": "example-salt", "usernames": usernames}
            stored = password_hash(settings, "owner", "existing password")
            header = "[global]\n  ah-alg: sha2,3\n" + ("  usernames\n" if usernames else "")
            self.path.write_text(header + "[accounts]\n  owner: " + stored + "\n")
            with redirect_stderr(io.StringIO()), self.assertRaisesRegex(Problem, "No usable"):
                self.start(["owner"])
            self.start(["owner"], salt_file=salt)
            self.assertEqual(self.login("owner", stored).status_code, 401)
            auth = self.signed_in("owner", "existing password")
            self.assertNotIn(stored, self.snapshot(auth).text)
            salt.write_text("different-salt")
            self.assertEqual(self.snapshot(auth).status_code, 401)
            self.assertEqual(self.login("owner", "existing password").status_code, 401)
            salt.write_text("example-salt\n")

    def test_no_implicit_admin_or_password_fallback(self):
        with redirect_stderr(io.StringIO()), self.assertRaisesRegex(Problem, "No usable"):
            self.start(["unknown"])
        with self.assertRaises(Problem):
            create_app(self.store, "password-file-value", 3924)
        with self.assertRaises(Problem):
            create_app(Store(self.path), None, 3924)

    def test_private_origin_is_exact_and_forwarded_identities_are_ignored(self):
        self.assertEqual(self.client.get("/", base_url=REMOTE).status_code, 403)
        self.start(public_url=REMOTE + "/")
        page = self.client.get("/", base_url=REMOTE)
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("127.0.0.1", page.text)
        for origin in ["", "null", LOCAL, "http://accounts.example.net:8443", REMOTE + ".example.org"]:
            headers = {"Origin": origin} if origin else {}
            self.assertEqual(self.login(base_url=REMOTE, headers=headers).status_code, 403)
        headers = {"Origin": REMOTE}
        self.assertEqual(self.login(base_url="https://other.example.net", headers=headers).status_code, 403)
        self.assertEqual(self.login(base_url=REMOTE, headers=headers).status_code, 200)
        response = self.client.get("/api/accounts", base_url=REMOTE, headers={"Remote-User": "owner"})
        self.assertEqual(response.status_code, 401)
        self.signed_in()
        for invalid in ["http://editor.example", "https://*", "https://test/x", "https://me@host"]:
            with self.assertRaises(Problem):
                self.start(public_url=invalid)
