# ConfUI for Copyparty

Manage [Copyparty](https://github.com/9001/copyparty) accounts, groups and volume permissions in a local web interface. ConfUI reads your existing `copyparty.conf` and writes the changes you save directly to it. You can close or remove ConfUI at any time. Copyparty keeps using the same config, with no extra service, plugin or startup hook.

**All you need is Python 3.10+ and [confui-sfx.py](confui-sfx.py).** Download the raw file and run it offline. The script bundles the Python libraries, Copyparty's permission parser and all ten original themes. No pip or virtual environment is needed for normal use.

## Try it with a temporary server

Run this from the folder where you saved the script.

```sh
python3 confui-sfx.py --demo
```

On Windows, use `py -3` in place of `python3`. Keep the terminal open. Sign in to both [ConfUI](http://127.0.0.1:13924/) and [Copyparty](http://127.0.0.1:13923/?h) with username `demo` and the same temporary password printed in the terminal.

1. In ConfUI, click **+ add account**. Choose a username and password, select `@family`, review the permissions and save.
2. On Linux and macOS the demo reloads automatically. On Windows, sign in as `demo` and click **reload cfg** in Copyparty.
3. Sign in to Copyparty as the new user. Upload a small file to your private `/home/<username>` folder and another to `/shared`.
4. Remove the new user from `@family` in ConfUI. After the reload, refresh Copyparty. The user can still read `/shared` and upload to their home folder, but can no longer upload to `/shared`.

**Ctrl+C stops both apps and deletes the temporary accounts, config and uploads.** The demo ignores existing configs, including `PRTY_CONFIG`. To change the demo ports, use `--port` for ConfUI and `--server-port` for Copyparty.

## Edit your existing config

Make a backup first. Run ConfUI on the machine that holds your Copyparty v2 config. Replace the example path with your server's actual config file and `alice` with an existing account name.

```sh
python3 confui-sfx.py -c /path/to/copyparty.conf --admin alice
```

If your current directory contains `copyparty.conf`, you can run `python3 confui-sfx.py --admin alice`. A missing file produces an error. ConfUI never creates a replacement config in this mode.

1. Open [ConfUI](http://127.0.0.1:3924/) on the same machine. Sign in with the Copyparty account you listed with `--admin`.
2. Check the config path at the top. Click an account to see its effective permissions. Use **edit** to change its password, group membership or direct access to individual volumes.
3. Save, then use **reload cfg** in Copyparty or restart your server as usual. Active sessions and transfers are left alone. Handle active sessions separately for urgent access changes.
4. Stop ConfUI with Ctrl+C. The saved edits remain in the config. Your normal Copyparty startup command stays the same.

The editor listens on `127.0.0.1`. Keep the config outside shared folders. ConfUI stores editor logins and the activity list in memory. The browser remembers the selected theme. The script unpacks its libraries into a private temporary directory and removes it on normal exit.

## Find an account and check access

- **Accounts** lists usernames, groups and the number of accessible volumes. Search by username or group, select a group to filter the list, or use the column headings to sort. Search covers every page. Press `/` to focus search and Escape to close details or cancel an edit.
- Select a username to open its access details directly below the row. Open a volume to see the matching rules and permission letters. **Public** includes guests. **@acct** includes everyone who signs in. **Direct** means a rule names that account.
- **Edit** lets you change a password, choose groups and set direct permissions. Pick a preset or use **customize** for individual permissions. **Manage files** grants read, upload, move and delete. Granting volume admin still requires a separate choice.
- Check **access after saving** before you save. On phones, tap **review access** to jump to it. Choosing **no direct grant** removes the account's explicit grant. Group and public rules can still give access, and exclusions can block it.
- **Volumes** shows the folder paths, rules and selected server settings. **Activity** shows up to 100 saves in the current ConfUI run. Restarting the editor clears that list.

## Give several people the same permissions

1. Open **groups** and choose **+ add group**. Enter a name such as `family` without the `@`, then select members.
2. Choose **read + upload** for an existing volume such as `/photos`. The corresponding Copyparty rule is `rw: @family`.
3. Review the accounts whose access changes. You can search long previews. Save once to write the membership and rule changes together.
4. To add someone later, edit the account and select `@family`, or edit the group to update several members together.

A new group grants nothing until a rule refers to it. Removing a group's final member can leave a rule with no matching group. Add another member first, remove the rule, or delete the group deliberately. ConfUI blocks group deletion if removing an exclusion could widen access or a read-only reference would be left behind.

## When a save needs attention

Use **refresh** to reread the config. ConfUI checks the actual file contents, includes and any separate salt before saving. If a different writer changed a file, your draft stays visible. Use **reload from disk** when ready to discard the draft, then reapply the change to the current version.

If the connection drops during a save, the file may already have been updated. Reload and check the affected entry before editing it again. Unsaved drafts stay in the open form and are lost on sign-out, session expiry or closing the tab. ConfUI never stores drafts in a separate database.

## Admin sign-in and recovery

To reuse existing Copyparty credentials, replace `alice` and `recovery` with exact account names from your config. Omit the second `--admin` if you only want one admin. Keep these flags in the command that starts ConfUI after a reboot.

```sh
python3 confui-sfx.py -c /path/to/copyparty.conf --admin alice --admin recovery
```

Both admins have full editor access. ConfUI always asks for a username and password in this mode, even if Copyparty normally asks for just a password. It reads the account credentials from the config and saves no extra login database. Copyparty can be offline. Volume permissions such as `a` and `A` never grant ConfUI access on their own.

- If the config uses password hashes and omits `ah-salt`, add `--ah-salt-file /path/to/ah-salt.txt` with the server's existing salt. Argon2 hashes also require `argon2-cffi`.
- Sign in as the backup admin once before relying on remote access. Test the backup in a separate browser profile and store its password separately. The backup can reset a primary account defined in the main config. Accounts in included files remain read-only.
- Name changes and deletion are disabled for designated admins. Remove the corresponding `--admin` option and restart ConfUI before renaming or deleting that account.
- A password change ends that account's ConfUI sessions on their next request. Reload Copyparty separately to apply the saved password there. ConfUI sessions last up to one hour and end on restart. The account passwords stay the same.
- Startup skips unavailable admins with a warning. If none are usable, ConfUI stops. It never silently falls back to an unrelated login.
- Without `--admin`, ConfUI prints a temporary editor password on each start. Alternatively, use `--password-file` for a fixed, separate editor password. Choose one login method per instance.

## Private HTTPS access without SSH

Use a dedicated HTTPS hostname on your private network or VPN. Configure the reverse proxy on the same machine as ConfUI, then add its exact origin to the command. Replace the example hostname, account names and path.

```sh
python3 confui-sfx.py -c /path/to/copyparty.conf --admin alice --admin recovery --public-url https://confui.example.net
```

ConfUI still listens on `127.0.0.1:3924`. The flag allows the specified HTTPS origin. It does not create a proxy, issue certificates or open a network port. A VPN alone cannot reach the loopback address. Use an HTTPS endpoint on the server that forwards to it.

1. Restrict access to trusted devices. Use a separate hostname from Copyparty's shared files. Serve ConfUI at the root path.
2. Forward requests to `http://127.0.0.1:3924` and preserve the original `Host`, `Origin` and `Authorization` headers. For example, an existing private [Caddy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) site can use `reverse_proxy 127.0.0.1:3924`. ConfUI checks the browser origin on proxied submissions and ignores forwarded identity headers.
3. Start ConfUI independently of your SSH session, for example with your service manager. Test both logins from another device after a restart. If both the network route and SSH fail, you will need independent access such as the hosting provider's console.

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
- Use `--port 4924` to choose another editor port, or `--server-port` to override the local control-panel link. `--password-file` can supply a separate editor login password of at least 12 characters from a private file. Use it without `--admin`.
- Use the **theme** selector to switch between all ten built-in themes. The standalone script includes Copyparty's original stylesheets. The initial selection uses the saved browser preference or the config's `theme` setting. The URL option `?theme=4` selects vice.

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

### Optional browser and performance checks

The editor itself only needs the portable Python file. For browser tests, install Playwright and its Chromium or Firefox browser in a development environment. Both tests start the standalone script on a temporary loopback port and use a disposable config.

```sh
node confui/tests/browser.cjs
node confui/tests/browser.cjs --firefox
python3 -I -S confui/tests/benchmark.py
```

The benchmark measures median time inside the bundled API handlers, including parsing and validation when needed. It uses generated accounts, groups and volumes. It excludes network latency, browser rendering and password hashing. Pass a path to another trusted `confui-sfx.py` to compare builds on the same machine.

## Credits and licenses

ConfUI is an independent companion to [Copyparty](https://github.com/9001/copyparty). It uses Copyparty's own parser, stylesheets and themes. See the [MIT license](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.txt). The standalone script also includes these notices. Print them with `python3 confui-sfx.py --sfx-licenses`.
