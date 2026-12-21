"""Run the editor beside a disposable, loopback-only Copyparty instance."""

import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import jinja2
import markupsafe
from waitress import create_server

import copyparty

from .config import Problem, check, password_hash
from .store import Store
from .web import create_app

HOST = "127.0.0.1"


def prepare(root, port, password):
    shared = root / "files" / "shared"
    shared.mkdir(parents=True)
    (shared / "welcome.txt").write_text(
        "Every account can read this folder. Join the family group to upload here.\n"
        "Your home folder is private. All demo files disappear when you stop the demo.\n",
        encoding="utf-8",
    )
    salt = secrets.token_urlsafe(18)
    settings = {"ah-alg": "scrypt", "ah-salt": salt, "usernames": True}
    credential = password_hash(settings, "demo", password)
    config = root / "copyparty.conf"
    config.write_text(
        f"""[global]
  i: {HOST}
  p: {port}
  http-only
  wram  # demo files are intentionally temporary, including on tmpfs
  usernames
  ah-alg: scrypt
  ah-salt: {salt}

[accounts]
  demo: {credential}

[groups]
  family: demo

[/shared]
  ./files/shared
  accs:
    r: @acct
    w: @family
    A: demo

[/home/${{u}}]
  ./files/home/${{u}}
  accs:
    rwmd: ${{u}}
""",
        encoding="utf-8",
    )
    return config


def wait_ready(process, port, log):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise Problem("Demo Copyparty exited during startup.\n" + log.read_text(errors="replace")[-1500:])
        try:
            with closing(HTTPConnection(HOST, port, timeout=1)) as client:
                client.request("GET", "/?h")
                if client.getresponse().status == 200:
                    return
        except (OSError, HTTPException):
            pass
        time.sleep(0.1)
    raise Problem("Demo Copyparty did not start within 20 seconds.")


@contextmanager
def file_server(config, port):
    # Import from the same bundle or source installation as this editor. Only
    # files/ is shared. Config, sessions, salts and logs stay outside the volumes.
    root = config.parent
    modules = (copyparty, jinja2, markupsafe)
    paths = dict.fromkeys(str(Path(m.__file__).resolve().parents[1]) for m in modules)
    env = dict(os.environ, XDG_CONFIG_HOME=str(root), PYTHONPATH=os.pathsep.join(paths))
    env.pop("PRTY_CONFIG", None)
    log = root / "server.log"
    cmd = [
        sys.executable,
        "-B",
        "-S",
        "-m",
        "copyparty",
        "-c",
        str(config),
        "-j",
        "1",
        "-s",
        "-q",
        "--no-ansi",
    ]
    with log.open("wb") as output:
        process = subprocess.Popen(
            cmd, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT
        )
        try:
            wait_ready(process, port, log)
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


class DemoStore(Store):
    def __init__(self, config, process):
        super().__init__(config, admins=["demo"])
        self.process = process

    def snapshot(self, login=None):
        return dict(super().snapshot(login), demo=True, autoReload=hasattr(signal, "SIGUSR1"))

    def change(self, data, login=None):
        super().change(data, login)
        if hasattr(signal, "SIGUSR1"):
            self.process.send_signal(signal.SIGUSR1)


def run_demo(port, server_port):
    check(port != server_port, "Use different ports for ConfUI and Copyparty.")
    for number, option in [(port, "--port"), (server_port, "--server-port")]:
        with socket.socket() as probe:
            if os.name == "posix":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((HOST, number))
            except OSError as exc:
                raise Problem(f"Cannot use {HOST}:{number}. Choose another {option}.") from exc

    password = secrets.token_urlsafe(12)
    with tempfile.TemporaryDirectory(prefix="confui-demo-") as folder:
        config = prepare(Path(folder), server_port, password)
        with file_server(config, server_port) as process:
            store = DemoStore(config, process)
            app = create_app(store, None, port)
            server = create_server(app, host=HOST, port=port, max_request_body_size=65536)
            thread = threading.Thread(target=server.run, daemon=True)
            try:
                thread.start()
                print(f"Temporary demo config  {config}")
                print(f"ConfUI     http://{HOST}:{port}/")
                print(f"Copyparty  http://{HOST}:{server_port}/?h")
                print("Use this temporary login for both apps.")
                print(f"Username  demo\nPassword  {password}")
                print("Use @family for uploads to /shared. Each account gets a private /home folder.")
                if hasattr(signal, "SIGUSR1"):
                    print("Copyparty reloads automatically after each save.")
                else:
                    print("After saving, use reload cfg in the Copyparty admin panel.")
                print("Press Ctrl+C to stop both apps and delete the demo files.", flush=True)
                while thread.is_alive():
                    if process.poll() is not None:
                        raise Problem("Demo Copyparty stopped unexpectedly.")
                    thread.join(0.5)
            except KeyboardInterrupt:
                pass
            finally:
                server.close()
                server.task_dispatcher.shutdown()
