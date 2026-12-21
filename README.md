# ConfUI for Copyparty

Manage [Copyparty](https://github.com/9001/copyparty) accounts, groups and volume permissions in a local web interface. ConfUI reads your existing `copyparty.conf` and writes the changes you save directly to it. You can close or remove ConfUI at any time. Copyparty keeps using the same config.

**All you need is Python 3.10+ and [confui-sfx.py](confui-sfx.py).** Download the raw file and run it offline. The script bundles the Python libraries, Copyparty's permission parser and all ten original themes. No pip or virtual environment is needed for normal use.

## Try it with a temporary server

Run this from the folder where you saved the script.

```sh
python3 confui-sfx.py --demo
```

On Windows, use `py -3` in place of `python3`. Keep the terminal open. It prints a fresh password for each app.

| Open | Sign in with |
| --- | --- |
| [ConfUI](http://127.0.0.1:13924/) | The editor password printed in the terminal |
| [Copyparty](http://127.0.0.1:13923/?h) | Username `demo` and the separate Copyparty password |

1. In ConfUI, click **+ add account**. Choose a username and password, select `@family`, review the permissions and save.
2. On Linux and macOS the demo reloads automatically. On Windows, sign in as `demo` and click **reload cfg** in Copyparty.
3. Sign in to Copyparty as the new user. Upload a small file to your private `/home/<username>` folder and another to `/shared`.
4. Remove the new user from `@family` in ConfUI. After the reload, refresh Copyparty. The user can still read `/shared` and upload to their home folder, but can no longer upload to `/shared`.

**Ctrl+C stops both apps and deletes the temporary accounts, config and uploads.** The demo ignores existing configs, including `PRTY_CONFIG`. To change the demo ports, use `--port` for ConfUI and `--server-port` for Copyparty.

## Edit your existing config

Make a backup first. Run ConfUI on the machine that holds your Copyparty v2 config. Replace the example path with the file your server actually uses.

```sh
python3 confui-sfx.py -c /path/to/copyparty.conf
```

If your current directory contains `copyparty.conf`, you can just run `python3 confui-sfx.py`. A missing file produces an error. ConfUI never creates a replacement config in this mode.

1. Open [ConfUI](http://127.0.0.1:3924/) on the same machine. Use the editor password printed in the terminal. This login is separate from your Copyparty accounts.
2. Check the config path at the top. Click an account to see its effective permissions. Use **edit** to change its password, group membership or direct access to individual volumes.
3. Save, then use **reload cfg** in Copyparty or restart your server as usual. Active sessions and transfers are left alone. Handle active sessions separately for urgent access changes.
4. Stop ConfUI with Ctrl+C. The saved edits remain in the config. Your normal Copyparty startup command stays the same.

The editor listens on `127.0.0.1`. Keep the config outside shared folders. ConfUI stores editor logins and the activity list in memory. The browser remembers the selected theme. The script unpacks its libraries into a private temporary directory and removes it on normal exit.

## Groups

Groups let you give several accounts the same permissions. For example, add the group `family` while editing an account, then select it for other family members. A rule such as `rw: @family` under a volume's `accs:` lets members read and upload files there. The built-in `@acct` group includes everyone who signs in.

ConfUI edits membership. Define the group's volume rules in your config. A new group grants nothing until a rule refers to it. Check the permission preview to see what an account can access through all its groups, public rules and direct permissions.

## What gets edited

- ConfUI patches entries in `[accounts]`, `[groups]` and the relevant volume `accs:` lists. It preserves unrelated settings, flags, comments, line endings and formatting. It creates missing account and group sections in the selected file when needed.
- Renames and deletions update exact username references, including exclusions such as `-alex`. Removing the last named user from a permission line removes the whole line. A blank permission list would grant the permission to everyone. ConfUI rejects changes that leave unresolved references.
- Existing literal `% file.conf` and `% directory` includes with complete sections are read-only. To manage an account defined in another file, edit its source file with the full context of its rules in mind. ConfUI never splits, flattens or migrates the configuration.
- Existing per-user volume templates using `${u}` in the URL and filesystem path expand in the preview. For example, a config with `[/users/${u}]`, source `/srv/users/${u}` and rule `rwmd: ${u}` under `accs:` gives each account a corresponding volume. ConfUI leaves templates and folder paths unchanged. It never creates, deletes or moves storage folders.
- ConfUI checks a proposed edit in temporary folders using Copyparty's permission parser. It checks for external changes before replacing the file atomically. Refresh and reapply your edit if another writer changed the files. Write access to the file and its directory is needed. Use the same OS account as the file owner. On POSIX, the replacement retains owner, group and permission bits. An atomic replacement changes the inode. For containers, mount the config directory so the server can see the new file.

## Passwords and compatibility

- **Plaintext configs stay plaintext.** This applies when `ah-alg` is absent or set to `none`. ConfUI warns in the form. Hashed configs use the configured algorithm and username mode. Existing passwords and hashes are never sent to the browser. Leave the password field blank to retain a credential. Renaming requires a new password when hashing and `usernames` are both enabled.
- For a hashed config without an explicit `ah-salt`, pass `--ah-salt-file /path/to/ah-salt.txt` with the running server's existing Copyparty salt to set passwords. ConfUI never generates a replacement salt for your config. **Argon2 is optional.** Creating or resetting an Argon2 password needs the platform-specific `argon2-cffi` package available to the Python running ConfUI. Viewing accounts and changing permissions works without it.
- Use local password accounts with settings in the config. CLI overrides are invisible to the editor. Identity providers, IP login, `chpw`, partial-section includes, variable substitutions in credentials, and templates other than the simple `${u}` form are unsupported. The preview evaluates access rules. Filesystem restrictions, volume flags and live sessions can affect actual access.
- The editor accepts names up to 63 characters using letters, numbers, underscores, dots, hyphens and `@`. Start with a letter, number or underscore. Account passwords must be nonempty, printable and at most 64 UTF-8 bytes, with no leading or trailing spaces. Use **generate** for a long random password.
- Use `--port 4924` to choose another editor port, or `--server-port` to override the local control-panel link. `--password-file` can supply a separate editor login password of at least 12 characters from a private file. Without it, each run generates a fresh password.
- Use the selector beside ⚙️ to switch between all ten built-in themes. The standalone script includes Copyparty's original stylesheets. The initial selection uses the saved browser preference or the config's `theme` setting. The URL option `?theme=4` selects vice.

## Development

The source lives in [confui/](confui/). Work on those files and the [launcher template](scripts/confui-sfx.py.in), then rebuild the portable script from the repository root. The [builder](scripts/make-confui-sfx.py) pins the bundled dependencies, including Copyparty 1.20.29.

```sh
uv run scripts/make-confui-sfx.py
python3 -I -S confui/tests/test_sfx.py -v
```

The second command tests the standalone script with installed Python packages disabled. To run the full suite, install this project in a Python development environment and run the tests from the repository root.

```sh
python3 -m pip install -e .
python3 -m unittest discover -s confui/tests -v
```

Tests use disposable configs and local ports. The [upstream example](confui/tests/fixtures/example.conf) is a parser test fixture. Use `--demo` to try the editor with a running server.

## Credits and licenses

ConfUI is an independent companion to [Copyparty](https://github.com/9001/copyparty). It uses Copyparty's own parser, stylesheets and themes. See the [MIT license](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.txt). The standalone script also includes these notices. Print them with `python3 confui-sfx.py --sfx-licenses`.
