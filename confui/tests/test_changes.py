"""Parity with stock Copyparty and regression checks for atomic, file-only edits."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from confui.config import Problem, Server, check_access
from confui.store import Store
from confui.web import create_app
from copyparty.authsrv import AuthSrv

CONFIG = """[accounts]
  amy: first
  ben: second
  cal: third
[groups]
  crew: amy    # first shift
  crew: ben    # second shift
  staff: cal
[/docs]
  ./docs
  accs:
    r: @acct
    w: @crew, cal  # upload
    d: @crew
    m: ben
[/photos]
  ./photos
  accs:
    rg: @staff
[/home/${u}]
  ./private/${u}
  accs:
    rwmd: ${u}
"""


class Edits(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "copyparty.conf"
        self.path.write_text(CONFIG)
        self.store = Store(self.path)

    def group(self, action="edit", name="crew", **data):
        draft = dict(kind="group", action=action, revision=self.store.snapshot()["revision"], **data)
        draft["name" if action == "create" else "original"] = name
        return draft

    def row(self, user):
        return next(row for row in self.store.snapshot()["accounts"] if row["name"] == user)

    def test_group_preview_and_atomic_change(self):
        draft = self.group(members=["ben", "cal"], grants={"/docs": "w", "/photos": "rw"})
        before = self.path.read_bytes()
        impact = self.store.preview(draft)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.store.activity)
        self.assertEqual(impact["count"], 3)
        self.assertEqual(impact["changes"][0], {"name": "amy", "delta": 0})
        self.assertEqual(impact["deltas"][0], [{"path": "/docs", "before": "rwdg", "after": "rg"}])
        self.store.change(draft)
        self.assertEqual(self.row("amy")["access"]["/docs"], "rg")
        self.assertEqual(self.row("ben")["access"]["/docs"], "rwmg")
        self.assertEqual(self.row("cal")["access"]["/photos"], "rwg")
        self.assertEqual(self.store.snapshot()["groupInfo"][0]["grants"], {"/docs": "w", "/photos": "rw"})
        result = self.path.read_text()
        self.assertIn("  # first shift\n  crew: ben, cal    # second shift", result)
        self.assertIn("    w: cal  # upload", result)
        self.assertNotIn("d: @crew", result)
        self.assertIn("    rw: @crew", result)
        self.assertEqual(self.store.activity[0]["added"], ["cal"])
        self.assertEqual(self.store.activity[0]["removed"], ["amy"])
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_create_group_then_remove_all_rules_without_making_them_public(self):
        self.store.change(self.group("create", "new", members=["ben"], grants={"/photos": "A"}))
        self.assertIn("    A: @new", self.path.read_text())
        self.assertIn("a", self.row("ben")["access"]["/photos"])
        draft = self.group("delete", "new")
        self.assertEqual(self.store.preview(draft)["count"], 1)
        self.store.change(draft)
        self.assertNotIn("/photos", self.row("ben")["access"])
        self.assertNotIn("/photos", self.row("amy")["access"])
        self.assertEqual(self.path.read_text(), CONFIG)

    def test_group_fixed_members_and_read_only_volumes(self):
        include = self.root / "extras.conf"
        contents = "[accounts]\n  fixed: inc\n[groups]\n  crew: cal\n  other: amy\n[/inc]\n  .\n  accs:\n    r: @crew\n"
        include.write_text(contents)
        self.path.write_text("% extras.conf\n" + CONFIG)
        self.store.change(self.group(members=["amy"]))
        self.assertEqual(self.row("cal")["fixed"], ["crew"])
        self.assertIn("/inc", self.row("cal")["access"])
        self.assertNotIn("/inc", self.row("ben")["access"])
        before = self.path.read_bytes()
        for draft in [
            self.group("delete"),
            self.group("delete", "other"),
            self.group("edit", "other", members=["amy"]),
            self.group(members=["fixed"]),
            self.group(members=["amy"], grants={"/inc": "w"}),
            self.group(members=["amy"], grants={"/home/${u}": "d"}),
        ]:
            with self.subTest(draft=draft), self.assertRaises(Problem):
                self.store.change(draft)
        self.assertEqual(include.read_text(), contents)
        self.assertEqual(self.path.read_bytes(), before)

    def test_group_removal_cannot_erase_an_exclusion(self):
        raw = CONFIG.replace("r: @acct", "r: @acct, -@crew")
        self.path.write_text(raw)
        with self.assertRaisesRegex(Problem, "exclusion"):
            self.store.change(self.group("delete"))
        self.assertEqual(self.path.read_text(), raw)
        self.store.change(self.group(members=["amy"], grants={"/docs": "r"}))
        self.assertIn("r: @acct, -@crew", self.path.read_text())
        self.assertNotIn("r", self.row("amy")["access"].get("/docs", ""))

    def test_group_rejects_invalid_or_ambiguous_edits(self):
        for draft in [
            self.group("create", "crew", members=["amy"]),
            self.group("create", "acct", members=["amy"]),
            self.group("create", "bad,name", members=["amy"]),
            self.group(members=[]),
            self.group(members=["nobody"]),
            self.group(members="amy"),
            self.group(members=[None]),
            self.group(members=["ben"], grants={"/docs": "x"}),
            self.group(members=["amy", "ben"]),
            self.group("rename"),
            {**self.group("delete"), "kind": "invalid"},
        ]:
            with self.subTest(draft=draft), self.assertRaises(Problem):
                self.store.change(draft)
        self.assertEqual(self.path.read_text(), CONFIG)

    def test_refresh_reuses_only_identical_validated_bytes(self):
        old = self.path.stat()
        with patch.object(Server, "inspect", autospec=True, side_effect=Server.inspect) as inspect:
            before = self.store.snapshot()
            self.store.snapshot()
            self.assertEqual(inspect.call_count, 0)
            self.path.write_text(CONFIG.replace("m: ben", "m: amy"))
            os.utime(self.path, ns=(old.st_atime_ns, old.st_mtime_ns))
            self.assertIn("m", self.row("amy")["access"]["/docs"])
            self.assertNotEqual(before["revision"], self.store.snapshot()["revision"])
            self.assertEqual(inspect.call_count, 1)
            self.store.change(self.group(members=["ben"]))
            self.store.snapshot()
            self.assertEqual(inspect.call_count, 2)

    def test_preview_returns_every_affected_name_without_repeating_identical_rules(self):
        users = [f"user{i:03}" for i in range(110)]
        self.path.write_text(
            "[accounts]\n"
            + "".join(f"  {user}: test{i}\n" for i, user in enumerate(users))
            + "[/docs]\n  .\n"
        )
        draft = self.group("create", "readers", members=users, grants={"/docs": "r"})
        result = self.store.preview(draft)
        self.assertEqual(result["count"], len(users))
        self.assertEqual(result["deltas"], [[{"path": "/docs", "before": "", "after": "rg"}]])
        self.assertEqual(result["changes"], [{"name": name, "delta": 0} for name in users])

    def test_error_setting_password_does_not_block_membership_changes(self):
        self.path.write_text("[global]\n  ah-alg: scrypt\n" + CONFIG)
        before = self.store.snapshot()
        self.assertIn("--ah-salt-file", before["passwordIssue"])
        with self.assertRaisesRegex(Problem, "ah-salt-file"):
            self.store.change(
                {
                    "action": "edit",
                    "original": "amy",
                    "name": "amy",
                    "revision": before["revision"],
                    "password": "new",
                }
            )
        self.store.change(self.group(members=["amy"]))
        self.assertEqual(self.row("ben")["groups"], [])
        self.assertIn("amy: first", self.path.read_text())

    def test_bad_hash_setting_is_never_published(self):
        raw = "[global]\n  ah-alg: sha2,0\n  ah-salt: fixture\n" + CONFIG
        self.path.write_text(raw)
        revision = self.store.snapshot()["revision"]
        with self.assertRaisesRegex(Problem, "hashing settings"):
            self.store.change({"action": "create", "name": "new", "password": "abc", "revision": revision})
        self.assertEqual(self.path.read_text(), raw)
        self.assertFalse(self.store.activity)

    def test_disk_change_while_staging_leaves_new_file_intact(self):
        draft = self.group(members=["amy"])
        external = CONFIG + "# other edit\n"
        with (
            patch("confui.store.os.fsync", side_effect=lambda _fd: self.path.write_text(external)),
            self.assertRaises(Problem) as raised,
        ):
            self.store.change(draft)
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(self.path.read_text(), external)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertFalse(self.store.activity)

    @unittest.skipUnless(os.name == "posix", "requires file link support")
    def test_hard_links_and_swapped_symlinks_are_not_replaced(self):
        draft = self.group(members=["amy"])
        other = self.root / "other"
        os.link(self.path, other)
        with self.assertRaisesRegex(Problem, "hard-linked"):
            self.store.change(draft)
        self.path.unlink()
        self.path.symlink_to(other)
        with self.assertRaises(Problem):
            self.store.change(draft)
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(other.read_text(), CONFIG)

    def test_empty_include_directory_and_salt_are_rechecked(self):
        extras = self.root / "extra"
        extras.mkdir()
        salt = self.root / "salt.txt"
        salt.write_text("alpha\n")
        self.path.write_text("% extra\n" + CONFIG)
        self.store = Store(self.path, salt_file=salt)
        original = self.store.snapshot()
        (extras / "new.conf").write_text("[groups]\n  staff: amy\n")
        self.assertEqual(self.row("amy")["fixed"], ["staff"])
        self.assertNotEqual(original["revision"], self.store.snapshot()["revision"])
        draft = self.group(members=["amy"])
        salt.write_text("bravo\n")
        with self.assertRaisesRegex(Problem, "changed on disk"):
            self.store.change(draft)
        self.assertEqual(self.path.read_text(), "% extra\n" + CONFIG)

    def test_conflicting_writers_only_one_can_commit(self):
        rev = self.store.snapshot()["revision"]

        def save_user(user):
            try:
                self.store.change({"action": "create", "name": user, "password": user, "revision": rev})
                return 200
            except Problem as exc:
                return exc.status

        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(save_user, ["one", "two", "three", "four"]))
        self.assertEqual(sorted(replies), [200, 409, 409, 409])
        self.assertEqual(len(Store(self.path).snapshot()["accounts"]), 4)
        self.assertEqual(len(self.store.activity), 1)

    @unittest.skipUnless(os.name == "posix", "POSIX advisory lock")
    def test_busy_config_returns_a_conflict_and_does_not_block(self):
        import fcntl

        with self.path.open("rb") as src:
            fcntl.flock(src, fcntl.LOCK_EX)
            with self.assertRaises(Problem) as raised:
                self.store.change(self.group(members=["amy"]))
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(self.path.read_text(), CONFIG)
        self.assertFalse(self.store.activity)

    def test_unchanged_preview_matches_stock_parser_for_mixed_rules(self):
        rules = """
[/drop]
  ./drop
  accs:
    w:
    g: *, -@crew
    d: @acct, -ben
    a: @staff
    h: amy
    G: ben
    .: @crew
[/mixed]
  ./mixed
  accs:
    A: @crew
    w: *, -@acct
    r: @acct, -@crew
    g: ben, -ben
"""
        for extra in ("", "    r: @staff\n", "    w: *, -amy\n"):
            self.path.write_text(CONFIG + extra + rules)
            server = Server(self.path)
            with patch("confui.config.RuleChecker", AuthSrv):
                vfs = check_access(self.path).vfs
            for row in server.inspect()["accounts"]:
                name = row["name"]
                expected = {"/" + p: vfs.get_perms(p, name) for p in vfs.all_vols if vfs.get_perms(p, name)}
                self.assertEqual(row["access"], expected)
                self.assertEqual(server.access_for(name), expected)
                self.assertEqual(self.store.preview({"name": name, "original": name}), expected)

    def test_unrelated_parser_defaults_never_affect_results(self):
        other = self.root / "unrelated.conf"
        other.write_text("[accounts]\n  amy: wrong\n[/elsewhere]\n  .\n  accs:\n    A: *\n")
        with patch("confui.config.cp.CFG_DEF", [str(other)]):
            after = Store(self.path).snapshot()
        self.assertEqual(after["accounts"], self.store.snapshot()["accounts"])
        self.assertNotIn("elsewhere", str(after))

    def test_group_web_preview_and_asset_validation(self):
        app = create_app(self.store, "test-only", 3924).test_client()
        base = "http://127.0.0.1:3924"
        token = app.post("/api/login", json={"password": "test-only"}, base_url=base).json["token"]
        headers = {"Authorization": "Bearer " + token}
        draft = self.group(members=["amy"])
        reply = app.post("/api/preview", json=draft, base_url=base, headers=headers)
        self.assertEqual(reply.json["impact"]["count"], 1)
        self.assertNotIn("second", reply.text)
        self.assertEqual(reply.headers["Cache-Control"], "no-store")
        saved = app.post("/api/accounts", json=draft, base_url=base, headers=headers)
        self.assertEqual(saved.status_code, 200)
        self.assertNotIn("crew", self.row("ben")["groups"])
        stale = app.post("/api/preview", json=draft, base_url=base, headers=headers)
        self.assertEqual(stale.status_code, 409)
        large = app.post("/api/accounts", json={"x": "a" * 65536}, base_url=base, headers=headers)
        self.assertEqual(large.status_code, 413)
        self.assertIn("64 KiB", large.json["error"])
        url = "/.cpr/w/ui.css"
        etag = app.get(url, base_url=base).headers["ETag"]
        cached = app.get(url, base_url=base, headers={"If-None-Match": etag})
        self.assertEqual(cached.status_code, 304)
        self.assertEqual(cached.data, b"")
