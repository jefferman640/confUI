"""Verify direct editing, isolation from Copyparty and the local web API."""

import gzip
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from confui.config import Problem, password_hash
from confui.store import Store
from confui.web import create_app

PASSWORD = "just-for-testing"
BASE = "http://127.0.0.1:3924"
CONFIG = """# my server
[global]
  p: 8086, 3939
  usernames, e2d
  theme: 8
  no-reload
  ah-alg: sha2,2
  ah-salt: testing-salt
[accounts]
  alex: firstpass   # my account
  alex2: secondpass
[groups]
  team: alex, alex2
[/files]
  ./files
  accs:
    r: @acct
    wmd: @team, -alex
    a: alex,alex2   # administrators
  flags:
    nodupe
"""


class Setup(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.directory = Path(root.name)
        self.config = self.directory / "copyparty.conf"
        self.config.write_text(CONFIG, encoding="utf-8")
        self.store = Store(self.config)
        self.client = create_app(self.store, PASSWORD, 3924).test_client()

    def change(self, action, **data):
        data.update(action=action, revision=self.store.snapshot()["revision"])
        self.store.change(data)


class Direct(Setup):
    def test_only_input_is_the_config(self):
        example = Path(__file__).resolve().parent / "fixtures" / "example.conf"
        raw = example.read_bytes()
        self.config.write_bytes(raw)
        store = Store(self.config)
        state = store.snapshot()
        self.assertEqual([r["name"] for r in state["accounts"]], ["ed", "k"])
        self.assertEqual(state["port"], 8086)
        self.assertEqual(state["algorithm"], "none")
        self.assertEqual(state["mounts"][0]["source"], ".")
        self.assertIn("/music", store.preview({"name": "sam"}))
        self.assertEqual(self.config.read_bytes(), raw)
        self.change("create", name="sam", password=PASSWORD)
        self.assertEqual(
            self.config.read_bytes(), raw.replace(b"  k: k\n", b"  k: k\n  sam: just-for-testing\n")
        )
        self.assertEqual(list(self.directory.iterdir()), [self.config])
        reopened = Store(self.config).snapshot()
        self.assertEqual(len(reopened["accounts"]), 3)
        self.assertEqual(reopened["activity"], [])

    def test_preserves_format_passwords_and_permissions(self):
        text = (
            "\ufeff"
            + CONFIG.replace("  alex: firstpass", "\talex :   firstpass").replace("\n", "\r\n").rstrip()
        )
        self.config.write_bytes(text.encode())
        self.config.chmod(0o640)
        self.change("edit", original="alex", name="sam", password=PASSWORD)
        hashed = password_hash(self.store.server.settings, "sam", PASSWORD)
        expected = (
            text.replace("alex :   firstpass", "sam :   " + hashed)
            .replace("alex, alex2", "sam, alex2")
            .replace("-alex", "-sam")
            .replace("alex,alex2", "sam,alex2")
        )
        self.assertEqual(self.config.read_bytes(), expected.encode())
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o640)
        row = next(x for x in self.store.snapshot()["accounts"] if x["name"] == "sam")
        self.assertEqual(row["grants"], {"/files": "a"})
        self.assertEqual(row["groups"], ["team"])
        self.assertNotIn(PASSWORD, str(self.store.snapshot()))

    def test_only_modify_group_and_volume_rules_requested(self):
        self.change("edit", original="alex2", name="alex2", groups=["other"], grants={"/files": "rw"})
        updated = self.config.read_text()
        self.assertIn("  alex2: secondpass\n", updated)
        self.assertIn("  team: alex\n  other: alex2\n", updated)
        self.assertIn("    a: alex   # administrators\n    rw: alex2\n  flags:", updated)
        self.assertEqual(
            self.store.preview({"original": "alex2", "name": "alex2", "grants": {"/files": ""}}),
            {"/files": "rg"},
        )

    def test_preview_and_delete_never_create_public_grants(self):
        self.config.write_text("""[accounts]
  ed: oldpass
  sam: otherpass
[/secret]
  /srv/private
  accs:
    A: ed  # private
""")
        original = self.config.read_bytes()
        self.assertEqual(self.store.preview({"name": "ed", "original": "ed", "grants": {"/secret": ""}}), {})
        self.assertEqual(self.config.read_bytes(), original)
        self.change("delete", original="ed")
        self.assertNotIn("A:", self.config.read_text())
        self.assertIn("# private", self.config.read_text())
        self.assertEqual(self.store.snapshot()["accounts"][0]["access"], {})

    def test_new_sections_and_new_access_block(self):
        self.config.write_text("# no users yet\n[/priv]\n  ./documents\n  flags:\n    e2d\n")
        self.change("create", name="jo", groups=["staff"], password=PASSWORD, grants={"/priv": "rw"})
        new = self.config.read_text()
        self.assertIn("  ./documents\n  accs:\n    rw: jo\n  flags:\n    e2d", new)
        self.assertIn("[accounts]\n  jo: just-for-testing", new)
        self.assertIn("[groups]\n  staff: jo", new)
        self.assertEqual(self.store.snapshot()["accounts"][0]["access"], {"/priv": "rwg"})

    def test_template_volume_and_no_filesystem_changes(self):
        target = self.directory / "private"
        self.config.write_text(
            "[global]\n  no-ses\n[/users/${u}]\n  " + str(target) + "/${u}\n  accs:\n    rwmd: ${u}\n"
        )
        self.assertEqual(self.store.preview({"name": "sam"}), {"/users/sam": "rwmdg"})
        self.change("create", name="sam", password=PASSWORD)
        self.change("create", name="alex", password=PASSWORD + "2")
        for row in self.store.snapshot()["accounts"]:
            self.assertEqual(row["access"], {"/users/" + row["name"]: "rwmdg"})
        self.assertFalse(target.exists())

    def test_includes_read_only_and_revision_covers_includes(self):
        shared = self.directory / "shared.conf"
        shared.write_text("[accounts]\n  service: example\n[groups]\n  staff: alex\n")
        self.config.write_text("% shared.conf\n" + CONFIG)
        state = self.store.snapshot()
        service = next(r for r in state["accounts"] if r["name"] == "service")
        self.assertFalse(service["managed"])
        self.assertEqual(state["accounts"][0]["fixed"], ["staff"])
        with self.assertRaises(Problem):
            self.change("delete", original="service")
        with self.assertRaises(Problem):
            self.change("delete", original="alex")
        shared.write_text(shared.read_text() + "# changed\n")
        with self.assertRaisesRegex(Problem, "changed on disk"):
            self.store.change({"action": "delete", "original": "alex2", "revision": state["revision"]})
        before = shared.read_bytes()
        self.change("create", name="sam", password=PASSWORD)
        self.assertEqual(shared.read_bytes(), before)
        self.assertIn("  sam: +", self.config.read_text())

    def test_missing_salt_never_silently_substitutes_a_different_one(self):
        self.config.write_text(CONFIG.replace("  ah-salt: testing-salt\n", ""))
        with self.assertRaisesRegex(Problem, "ah-salt-file"):
            self.change("create", name="sam", password=PASSWORD)
        self.assertNotIn("sam:", self.config.read_text())
        salt = self.directory / "ah-salt.txt"
        salt.write_text("testing-salt\n")
        self.store = Store(self.config, salt_file=salt)
        self.change("create", name="sam", password=PASSWORD)
        self.assertIn(password_hash(self.store.server.settings, "sam", PASSWORD), self.config.read_text())
        self.assertNotIn("testing-salt", self.config.read_text())

    def test_password_only_and_usernames(self):
        settings = self.store.server.settings.copy()
        self.assertNotEqual(password_hash(settings, "a", PASSWORD), password_hash(settings, "b", PASSWORD))
        del settings["usernames"]
        self.assertEqual(password_hash(settings, "a", PASSWORD), password_hash(settings, "b", PASSWORD))
        self.config.write_text("[global]\n  usernames\n[accounts]\n  bob: short\n")
        self.change("create", name="sam", password=PASSWORD)
        self.assertIn("  sam: " + PASSWORD + "\n", self.config.read_text())
        self.change("edit", original="sam", name="lee")
        self.assertIn("  lee: " + PASSWORD + "\n", self.config.read_text())

    def test_short_account_passwords_and_group_access(self):
        self.config.write_text(
            "[accounts]\n  jo: original\n[groups]\n  family: jo\n[/photos]\n  ./photos\n  accs:\n    rw: @family\n"
        )
        self.change("create", name="sam", password="x")
        self.assertIn("  sam: x\n", self.config.read_text())
        self.assertEqual(self.store.snapshot()["accounts"][1]["access"], {})
        self.change("edit", original="sam", name="sam", password="", groups=["family"])
        self.assertIn("  sam: x\n", self.config.read_text())
        self.assertEqual(self.store.snapshot()["accounts"][1]["access"], {"/photos": "rwg"})
        self.change("edit", original="sam", name="sam", password="short", groups=[])
        self.assertIn("  sam: short\n", self.config.read_text())
        self.assertEqual(self.store.snapshot()["accounts"][1]["access"], {})

    def test_unsupported_and_invalid_edits_leave_config_alone(self):
        for name in ("Alex", "*", "-admin", " a", "s_share", "x\n[global]", "x,y", "a:b", "@acct", ["a"]):
            with self.subTest(name=name), self.assertRaises(Problem):
                self.change("create", name=name, password=PASSWORD)
        for password in ("", " ", " a", "a ", "🙂" * 17, "line\nbreaklongpw"):
            with self.assertRaises(Problem):
                self.change("create", name="bob", password=password)
        for grants in [{"/files": "r: *"}, {"/new": "r"}, {"/files": 1}]:
            with self.assertRaises(Problem):
                self.change("create", name="test", password=PASSWORD, grants=grants)
        self.assertEqual(self.config.read_text(), CONFIG)
        for text in (
            "[global]\n  idp-h-usr: x\n",
            "% copyparty.conf",
            "[broken]",
            "[accounts]\n  joe: 1\n  joe: 2",
        ):
            self.config.write_text(text)
            with self.assertRaises(Problem):
                Store(self.config)
            self.assertEqual(self.config.read_text(), text)

    def test_write_failure_and_external_edit(self):
        with patch("confui.store.os.replace", side_effect=OSError("read only")), self.assertRaises(OSError):
            self.change("create", name="nick", password=PASSWORD)
        self.assertEqual(self.config.read_text(), CONFIG)
        self.assertEqual(list(self.directory.iterdir()), [self.config])
        self.assertFalse(self.store.activity)
        state = self.store.snapshot()
        self.config.write_text(CONFIG.replace("theme: 8", "theme: 5"))
        with self.assertRaises(Problem) as error:
            self.store.change({"action": "delete", "original": "alex", "revision": state["revision"]})
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.store.snapshot()["theme"], "5")

    def test_dangling_group_and_conflicting_password_are_rejected(self):
        raw = (
            b"[accounts]\n  joe: existingpassword\n[groups]\n  staff: joe\n[/]\n  .\n  accs:\n    r: @staff\n"
        )
        self.config.write_bytes(raw)
        with self.assertRaisesRegex(Problem, "@staff"):
            self.change("delete", original="joe")
        with self.assertRaisesRegex(Problem, "unique password"):
            self.change("create", name="new", password="existingpassword")
        self.assertEqual(self.config.read_bytes(), raw)

    def test_never_mutates_copyparty_sessions(self):
        sessions = self.directory / "sessions.db"
        sessions.write_bytes(b"opaque")
        self.config.write_text(CONFIG.replace("[global]", "[global]\n  ses-db: " + str(sessions)))
        self.change("edit", original="alex", name="alex", password=PASSWORD)
        self.assertEqual(sessions.read_bytes(), b"opaque")


class Web(Setup):
    def test_theme_on_sign_in(self):
        client = create_app(Store(self.config), PASSWORD, 3924).test_client()
        page = client.get("/", base_url=BASE)
        self.assertIn('data-theme="8"', page.text)
        self.assertIn('id="themes"', page.text)
        self.assertLess(page.text.index("/static/theme.js"), page.text.index("/.cpr/w/ui.css"))
        self.assertIn("/.cpr/w/browser.css", page.text)
        self.assertNotIn("firstpass", page.text)
        self.assertNotIn(self.store.server.settings["ah-salt"], page.text)
        self.assertIn("img-src 'self' data:", page.headers["Content-Security-Policy"])

    def test_browser_stylesheets_and_asset_allowlist(self):
        def get(name):
            return self.client.get("/.cpr/w/" + name, base_url=BASE)

        for name in ("ui.css", "browser.css"):
            response = get(name)
            self.assertEqual(response.mimetype, "text/css")
            self.assertIn("html.y", response.text)
        self.assertIn("html.e", get("browser.css").text)
        for path in ("browser.js", "splash.html", "deps/../browser.js", "../../copyparty.conf"):
            self.assertEqual(get(path).status_code, 404)
        with patch("confui.web.WEB", self.directory):
            (self.directory / "browser.css.gz").write_bytes(gzip.compress(b"compressed"))
            self.assertEqual(get("browser.css").data, b"compressed")
            (self.directory / "browser.css").write_bytes(b"uncompressed")
            self.assertEqual(get("browser.css").data, b"uncompressed")

    def test_login_origin_session_and_stale_edit(self):
        def post(path, **kwargs):
            return self.client.post("/api/" + path, base_url=BASE, **kwargs)

        self.assertEqual(self.client.get("/api/accounts", base_url=BASE).status_code, 401)
        self.assertEqual(post("login", json={"password": "wrong"}).status_code, 401)
        self.assertEqual(
            post(
                "login", json={"password": PASSWORD}, headers={"Origin": "http://127.0.0.1:3923"}
            ).status_code,
            403,
        )
        self.assertEqual(post("login", data="password=" + PASSWORD).status_code, 400)
        token = post("login", json={"password": PASSWORD}).json["token"]
        auth = {"Authorization": "Bearer " + token}
        snap = self.client.get("/api/accounts", base_url=BASE, headers=auth)
        self.assertEqual(snap.status_code, 200)
        self.assertEqual(snap.headers["Cache-Control"], "no-store")
        self.assertNotIn("firstpass", snap.text)
        self.assertNotIn("testing-salt", snap.text)
        self.config.write_text("[accounts]\n\n")
        self.assertEqual(
            post("accounts", headers=auth, json={"revision": snap.json["revision"]}).status_code, 409
        )
        self.assertEqual(post("logout", headers=auth, json={}).status_code, 200)
        self.assertEqual(self.client.get("/api/accounts", base_url=BASE, headers=auth).status_code, 401)

    def test_rate_limit(self):
        for i in range(9):
            response = self.client.post("/api/login", base_url=BASE, json={"password": "incorrect"})
            self.assertEqual(response.status_code, 429 if i == 8 else 401)


class Integration(Setup):
    def test_stock_copyparty_works_after_editor_is_gone(self):
        files = self.directory / "files"
        files.mkdir()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.config.write_text(f"""[global]
  i: 127.0.0.1
  p: {port}
  usernames
  ah-alg: scrypt
  ah-salt: testing-salt
  no-ses
[accounts]
  visitor: visitor-test
[/files]
  {files}
  accs:
    r: @acct
""")
        self.change("create", name="sam", password=PASSWORD, grants={"/files": "w"})
        del self.store, self.client
        self.assertEqual(set(self.directory.iterdir()), {self.config, files})
        saved = self.config.read_bytes()
        self.assertNotIn(PASSWORD.encode(), saved)
        self.assertNotIn(b"confui", saved.lower())
        env = dict(os.environ, XDG_CONFIG_HOME=str(self.directory))
        env.pop("PRTY_CONFIG", None)
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "copyparty", "-c", str(self.config), "-q", "--no-ansi"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(100):
                self.assertIsNone(process.poll(), "Stock Copyparty could not start")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.1)
            with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as client:
                client.request("GET", "/?h", headers={"PW": "sam:" + PASSWORD, "User-Agent": "Mozilla/5.0"})
                response = client.getresponse()
                html = response.read().decode()
                self.assertEqual(response.status, 200)
                self.assertIn('id="un">sam<', html)
                self.assertIn("upload to", html)
                self.assertNotIn("Manage accounts", html)
                self.assertEqual(self.config.read_bytes(), saved)
        finally:
            process.terminate()
            try:
                process.wait(timeout=6)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
