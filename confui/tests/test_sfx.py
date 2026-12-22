"""Exercise the distributed file from an empty directory with no site-packages."""

import base64
import io
import json
import os
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SFX = ROOT / "confui-sfx.py"


class Standalone(unittest.TestCase):
    def test_embedded_sources_are_current_and_portable(self):
        payload = runpy.run_path(str(SFX))["PAYLOAD"]
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(payload))) as bundle:
            for pattern in ("confui/*.py", "confui/static/*", "confui/templates/*.html"):
                for source in ROOT.glob(pattern):
                    name = source.relative_to(ROOT).as_posix()
                    self.assertEqual(
                        bundle.read(name), source.read_bytes(), f"Rebuild the SFX after editing {name}"
                    )
            self.assertIn("licenses/copyparty-components.txt", bundle.namelist())
            self.assertFalse(any(n.endswith((".so", ".pyd", ".pyc")) for n in bundle.namelist()))

    @contextmanager
    def launch(self, demo=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        folder = base / "single file"
        scratch = base / "tmp"
        folder.mkdir()
        scratch.mkdir()
        script = folder / SFX.name
        shutil.copyfile(SFX, script)
        config = folder / "copyparty.conf"
        config.write_text(
            "[global]\n  usernames\n  ah-alg: scrypt\n  ah-salt: test-only-salt\n[/docs]\n  ./docs\n  accs:\n    r: @acct\n"
        )
        with socket.socket() as probe, socket.socket() as other:
            probe.bind(("127.0.0.1", 0))
            other.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            server_port = other.getsockname()[1]

        def request(path, data=None, token=None):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as client:
                client.request(
                    "GET" if data is None else "POST",
                    path,
                    None if data is None else json.dumps(data),
                    headers,
                )
                response = client.getresponse()
                body = response.read()
                self.assertEqual(response.status, 200, body[:300])
                return json.loads(body) if path.startswith("/api/") else body

        env = dict(os.environ, HOME=str(base), TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch))
        env.pop("PRTY_CONFIG", None)
        cmd = [sys.executable, "-I", "-S", script.name, "--port", str(port)]
        if demo:
            env["PRTY_CONFIG"] = str(config)
            cmd.extend(["--demo", "--server-port", str(server_port)])
        with tempfile.TemporaryFile() as log:
            proc = subprocess.Popen(
                cmd,
                cwd=folder,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                for _ in range(150):
                    if proc.poll() is not None:
                        log.seek(0)
                        self.fail(log.read().decode(errors="replace"))
                    try:
                        html = request("/")
                        break
                    except ConnectionRefusedError:
                        time.sleep(0.1)
                else:
                    self.fail("Standalone editor did not start")
                log.seek(0)
                label = b"Password  " if demo else b"Editor password for this run  "
                password = log.read().split(label)[1].splitlines()[0].decode()
                yield config, html, request, password, server_port
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        if os.name == "posix":
            self.assertEqual(list(scratch.iterdir()), [])
        script.unlink()
        self.assertEqual(list(folder.iterdir()), [config])

    def test_only_script_and_config(self):
        with self.launch() as (config, html, request, password, _):
            self.assertIn(b'id="themes"', html)
            self.assertNotIn(b'minlength="12"', html)
            self.assertIn(b"html.e", request("/.cpr/w/browser.css"))
            self.assertTrue(request("/.cpr/w/deps/scp.woff2").startswith(b"wOF2"))
            self.assertIn(b"phi95", request("/static/theme.js"))
            token = request("/api/login", {"password": password})["token"]
            state = request("/api/accounts", token=token)
            draft = {"name": "sam", "revision": state["revision"], "grants": {"/docs": "w"}}
            self.assertEqual(request("/api/preview", draft, token)["access"], {"/docs": "rwg"})
            saved = request("/api/accounts", dict(draft, action="create", password="tiny"), token)
            self.assertEqual(saved["accounts"][0]["name"], "sam")
        self.assertIn("sam: +", config.read_text())
        self.assertNotIn("sam: tiny", config.read_text())

    @unittest.skipUnless(os.name == "posix", "uses SIGUSR1 and graceful SIGTERM")
    def test_demo_isolated_live_reload_and_upload(self):
        with self.launch(demo=True) as (existing, html, request, password, port):
            before = existing.read_bytes()
            self.assertIn(b'id="loginName"', html)
            token = request("/api/login", {"username": "demo", "password": password})["token"]
            state = request("/api/accounts", token=token)
            self.assertTrue(state["demo"] and state["autoReload"])
            self.assertEqual(state["port"], port)
            self.assertNotIn("/docs", state["volumes"])
            self.assertNotEqual(Path(state["config"]), existing)
            draft = {
                "action": "create",
                "revision": state["revision"],
                "name": "sam",
                "password": "test",
                "groups": ["family"],
            }
            saved = request("/api/accounts", draft, token)
            sam = next(a for a in saved["accounts"] if a["name"] == "sam")
            self.assertEqual(sam["access"], {"/shared": "rwg", "/home/sam": "rwmdg"})
            # Wait for the new user's folder before trying the first login.
            folder = Path(state["config"]).parent / "files" / "home" / "sam"
            for _ in range(100):
                if folder.is_dir():
                    break
                time.sleep(0.05)
            self.assertTrue(folder.is_dir())
            with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as client:
                client.request("PUT", "/shared/message.txt", b"demo", headers={"PW": "sam:test"})
                response = client.getresponse()
                self.assertEqual(response.status, 201, response.read()[:300])

            def wait_for_access(write):
                # Read the running file server's own directory listing, not
                # ConfUI's computed preview. Reloading happens asynchronously.
                for _ in range(100):
                    with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as client:
                        client.request("GET", "/shared/?ls", headers={"PW": "sam:test"})
                        response = client.getresponse()
                        listing = json.loads(response.read())
                        self.assertEqual(response.status, 200)
                        self.assertEqual(listing["acct"], "sam")
                        if ("write" in listing["perms"]) == write:
                            self.assertIn("read", listing["perms"])
                            return
                    time.sleep(0.05)
                self.fail("Copyparty did not pick up the changed group rule")

            change = {
                "kind": "group",
                "action": "edit",
                "original": "family",
                "members": ["demo", "sam"],
                "revision": saved["revision"],
                "grants": {"/shared": ""},
            }
            self.assertEqual(request("/api/preview", change, token)["impact"]["count"], 1)
            changed = request("/api/accounts", change, token)
            wait_for_access(False)
            change.update(revision=changed["revision"], grants={"/shared": "w"})
            request("/api/accounts", change, token)
            wait_for_access(True)
            self.assertEqual((folder.parents[1] / "shared" / "message.txt").read_bytes(), b"demo")
        self.assertEqual(existing.read_bytes(), before)
        self.assertFalse(folder.exists())
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1)


if __name__ == "__main__":
    unittest.main()
