"""Edit an existing Copyparty v2 config or try both apps in a temporary demo."""

import argparse
import os
import secrets
from pathlib import Path

from waitress import serve


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, help="existing config (default ./copyparty.conf)")
    parser.add_argument(
        "-c", "--config", type=Path, help="existing config, equivalent to the positional path"
    )
    parser.add_argument("--demo", action="store_true", help="start both apps with temporary local test data")
    parser.add_argument("--port", type=int, help="local editor port (default 3924, demo 13924)")
    parser.add_argument("--server-port", type=int, help="Copyparty link port, or demo server port (13923)")
    login = parser.add_mutually_exclusive_group()
    login.add_argument(
        "--admin",
        action="append",
        default=[],
        metavar="USER",
        help="allow this existing Copyparty account to sign in to ConfUI (repeat for backup admins)",
    )
    login.add_argument(
        "--password-file", type=Path, help="optional private file with the editor login password"
    )
    parser.add_argument("--public-url", help="exact HTTPS origin of a private reverse proxy on this machine")
    parser.add_argument(
        "--ah-salt-file", type=Path, help="existing Copyparty ah-salt.txt if using an implicit salt"
    )
    args = parser.parse_args()
    if args.demo and (
        args.path
        or args.config
        or args.password_file
        or args.ah_salt_file
        or args.admin
        or args.public_url is not None
    ):
        parser.error("--demo is local and uses its own temporary config and demo account.")
    # Only the explicitly selected file belongs to this process. Copyparty
    # otherwise appends the environment's config before our scratch file.
    os.environ.pop("PRTY_CONFIG", None)
    if args.port is None:
        args.port = 13924 if args.demo else 3924

    from .config import Problem, check
    from .store import Store
    from .web import create_app

    try:
        check(not (args.config and args.path), "Specify one Copyparty config.")
        check(0 < args.port <= 65535, "Invalid editor port.")
        if args.server_port is not None:
            check(0 < args.server_port <= 65535, "Invalid file server port.")
        if args.demo:
            from .demo import run_demo

            return run_demo(args.port, args.server_port or 13923)
        config = args.config or args.path or Path("copyparty.conf")
        check(
            config.expanduser().is_file(), f"Config file not found: {config}. Use -c /path/to/copyparty.conf."
        )
        store = Store(config, args.server_port, args.ah_salt_file, admins=args.admin)
        check(store.port != args.port, "Use --port to choose a separate editor port.")
        password = None
        if args.password_file:
            password = args.password_file.read_text(encoding="utf-8").rstrip("\r\n")
            check(len(password) >= 12, "Use an editor password of at least 12 characters.")
        elif not args.admin:
            password = secrets.token_urlsafe(18)
        app = create_app(store, password, args.port, args.public_url)
        print(f"Editing {store.config}", flush=True)
        print(f"ConfUI  http://127.0.0.1:{args.port}/", flush=True)
        if args.public_url:
            print(f"Private HTTPS proxy  {args.public_url}", flush=True)
        if args.admin:
            print("Sign in with an allowed Copyparty username and password.", flush=True)
        elif not args.password_file:
            print(f"Editor password for this run  {password}", flush=True)
        serve(app, host="127.0.0.1", port=args.port, max_request_body_size=65536)
    except (OSError, Problem, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
