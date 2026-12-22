/* Optional standalone browser checks. Pass --firefox to exercise Firefox instead. */
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {mkdtempSync, readFileSync, writeFileSync, appendFileSync, rmSync, readdirSync} = require('node:fs');
const {createServer} = require('node:net');
const {tmpdir} = require('node:os');
const {join, resolve} = require('node:path');
const {chromium, firefox} = require('playwright');

const fixture = `# keep this comment
[global]
  usernames
  theme: 8
  ah-alg: sha2,2
  ah-salt: fixture-only
[accounts]
  owner: primary-pass
  recovery: backup-pass
  alice: first
  bob: second
  __proto__: third
  constructor: fourth
[groups]
  family: alice, bob
[/shared]
  ./files
  accs:
    r: @acct
    w: @family
    A: owner
[/drop]
  ./drop
  accs:
    w: *
[/private]
  ./private
[/home/\${u}]
  ./home/\${u}
  accs:
    rwmd: \${u}
% included.conf
`;
const included = '[accounts]\n  robot: source-only\n[groups]\n  fixed: alice\n';

async function start(folder, script, config) {
  const probe = createServer().listen(0, '127.0.0.1');
  await once(probe, 'listening');
  const port = probe.address().port;
  await new Promise(done => probe.close(done));
  const origin = 'http://127.0.0.1:' + port;
  const child = spawn(process.env.PYTHON || 'python3', [
    '-I', '-S', script, '--port', String(port), '-c', config, '--admin', 'owner', '--admin', 'recovery',
  ], {cwd: folder, env: {...process.env, PRTY_CONFIG: join(folder, 'unrelated.conf'), TMPDIR: folder}});
  let output = '';
  child.stdout.on('data', data => { output += data; });
  child.stderr.on('data', data => { output += data; });
  const exit = once(child, 'exit');
  const stop = async () => {
    if (child.exitCode === null) child.kill('SIGINT');
    await exit;
  };
  const until = Date.now() + 15000;
  while (Date.now() < until && child.exitCode === null) {
    try {
      if ((await fetch(origin)).ok) return {origin, stop};
    } catch { /* The server is still starting. */ }
    await new Promise(done => setTimeout(done, 50));
  }
  await stop();
  throw Error('Could not start the standalone editor. ' + output);
}

async function run() {
  const script = resolve(__dirname, '..', '..', 'confui-sfx.py');
  const folder = mkdtempSync(join(tmpdir(), 'confui-browser-'));
  const config = join(folder, 'copyparty.conf'), extra = join(folder, 'included.conf');
  const read = () => readFileSync(config, 'utf8');
  let browser, app;
  try {
    writeFileSync(config, fixture);
    writeFileSync(extra, included);
    writeFileSync(join(folder, 'unrelated.conf'), '[invalid]\n');
    app = await start(folder, script, config);
    const engine = process.argv.includes('--firefox') ? firefox : chromium;
    browser = await engine.launch();
    const page = await browser.newPage();
    page.setDefaultTimeout(7000);
    const errors = [], previews = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('request', request => {
      if (request.url().endsWith('/api/preview')) previews.push(request.postDataJSON());
    });
    const visible = selector => page.waitForSelector(selector, {state: 'visible'});
    const list = () => visible('#files tr.item');
    const byName = name => page.getByRole('button', {name, exact: true});
    const grant = (path, flags) => page.getByLabel(path + ' permissions', {exact: true}).selectOption(flags);
    const save = async () => {
      await page.click('#save');
      await list();
    };
    const confirm = accept => page.once('dialog', dialog => accept ? dialog.accept() : dialog.dismiss());
    const signIn = async (username, password) => {
      await page.fill('#loginName', username);
      await page.fill('#secret', password);
      await page.press('#secret', 'Enter');
      await list();
    };
    const layout = async () => {
      const bad = await page.evaluate(() => {
        const issues = [];
        if (document.documentElement.scrollWidth > innerWidth) issues.push('horizontal scroll');
        for (const node of document.querySelectorAll('button, input, select, a, summary, .grant, #files, #editor')) {
          const r = node.getBoundingClientRect();
          if (r.width && (r.left < -1 || r.right > innerWidth + 1)) issues.push(node.id || node.outerHTML.slice(0, 60));
        }
        return issues;
      });
      assert.deepEqual(bad, [], 'Off-screen controls at ' + JSON.stringify(page.viewportSize()) + ' theme ' + await page.inputValue('#themes') + ' ' + bad.join(', '));
    };
    const themes = async () => {
      for (const width of [320, 390, 840, 1280]) {
        await page.setViewportSize({width, height: 780});
        for (let i = 0; i < 10; i++) {
          await page.selectOption('#themes', String(i));
          const pair = 'abcde'[Math.floor(i / 2)] + (i % 2 ? 'y' : 'z');
          assert.equal(await page.getAttribute('html', 'class'), pair + ' ' + pair.split('').join(' '));
          await layout();
        }
      }
    };

    await page.goto(app.origin);
    await visible('#secret');
    assert.equal(await page.inputValue('#themes'), '8');
    await page.goto(app.origin + '/?theme=4');
    await visible('#secret');
    assert.equal(await page.inputValue('#themes'), '4');
    assert(!page.url().includes('theme='));
    await signIn('owner', 'primary-pass');
    assert.equal(await page.locator('#files tr.item').count(), 7);
    assert.equal(await byName('delete owner').count(), 0);
    assert.equal(await byName('edit robot').count(), 0);
    await themes();
    await page.reload();
    await list();
    assert.equal(await page.inputValue('#themes'), '9');
    await page.selectOption('#themes', '0');

    await page.click('#title');
    await page.keyboard.press('/');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'search');
    await page.fill('#search', 'ali');
    await page.selectOption('#groupFilter', 'family');
    assert.equal(await page.locator('tr.item').count(), 1);
    await page.click('tr.item .name');
    assert.match(await page.innerText('#details'), /@acct.*@family/);
    assert.match(await page.innerText('#details'), /\/home\/alice/);
    await page.click('#details summary');
    assert.match(await page.innerText('#details'), /effective permissions/);
    await byName('edit alice').click();
    assert(await page.locator('#memberships input[value="fixed"]').isDisabled());
    assert(await page.isDisabled('#save'));
    await themes();
    await page.selectOption('#themes', '0');
    await page.uncheck('#memberships input[value="family"]');
    await visible('#preview .difference');
    assert.match(await page.innerText('#preview'), /was read, upload/);
    confirm(false);
    await page.click('[data-page=groups]');
    assert(await page.isVisible('#editor'));
    confirm(true);
    await page.keyboard.press('Escape');
    await list();
    assert.equal(await page.inputValue('#search'), 'ali');
    assert.equal(await page.inputValue('#groupFilter'), 'family');
    assert.equal(read(), fixture);
    await page.click('#clear');
    console.log('ok  themes, filter, details, keyboard and unsaved edits');

    await page.click('#add');
    assert(!/preview-/.test(await page.innerText('#previewPane')));
    await page.fill('#username', 'sam');
    await page.click('#generate');
    assert.equal((await page.inputValue('#password')).length, 24);
    await page.fill('#password', 'x');
    await page.check('#memberships input[value="family"]');
    await grant('/private', 'rw');
    await byName('Customize /private').click();
    await page.getByLabel('/private move', {exact: true}).check();
    await visible('#save:enabled');
    assert.match(await page.innerText('#preview'), /\/home\/sam/);
    assert.match(await page.innerText('#preview'), /\/private\s+read, upload, move/);
    await save();
    assert.match(read(), /sam: \+/);
    assert.match(read(), /rwm: sam/);
    assert(!read().includes('sam: x'));
    await byName('edit sam').click();
    await page.fill('#username', 'renamed');
    await visible('#preview code');
    assert(await page.isDisabled('#save'));
    await page.fill('#password', 'new-password');
    await grant('/private', '');
    await save();
    assert(!read().includes('rwm:'));
    assert.match(read(), /family: alice, bob, renamed/);

    await page.click('[data-page=groups]');
    await page.click('#add');
    await page.fill('#username', 'artists');
    await page.check('#memberships input[value="renamed"]');
    await page.check('#memberships input[value="bob"]');
    await grant('/private', 'r');
    await visible('.impactRow');
    assert.equal(await page.locator('.impactRow').count(), 2);
    await save();
    assert.match(read(), /r: @artists/);
    await byName('edit artists').click();
    await page.uncheck('#memberships input[value="bob"]');
    await grant('/private', 'rw');
    await save();
    assert.match(read(), /artists: renamed/);
    await page.click('[data-page=accounts]');
    await byName('delete renamed').click();
    await visible('#saveBar .error');
    assert.match(await page.innerText('#saveBar .error'), /@artists/);
    assert(await page.isDisabled('#save'));
    await page.click('.cancel');
    await page.click('[data-page=groups]');
    await byName('delete artists').click();
    await save();
    await page.click('[data-page=accounts]');
    await byName('delete renamed').click();
    await save();
    assert(!read().includes('renamed'));
    assert(!read().includes('artists'));
    assert.equal(readFileSync(extra, 'utf8'), included);
    assert(previews.length && previews.every(p => !Object.hasOwn(p, 'password')));
    console.log('ok  account and group lifecycle, permissions, private folders and delete checks');

    await byName('edit alice').click();
    await grant('/private', 'rw');
    await visible('#save:enabled');
    appendFileSync(config, '# concurrent change\n');
    await page.click('#save');
    await visible('#reloadDraft');
    assert.match(await page.innerText('#saveBar .error'), /changed on disk/);
    confirm(false);
    await page.click('#reloadDraft');
    assert.equal(await page.inputValue('[data-volume="/private"] select'), 'rw');
    confirm(true);
    const refreshed = page.waitForResponse(r => r.url().endsWith('/api/accounts'));
    await page.click('#reloadDraft');
    await refreshed;
    await list();
    assert(read().endsWith('# concurrent change\n'));
    assert(!read().includes('rw: alice'));

    await byName('edit bob').click();
    await grant('/private', 'w');
    await visible('#save:enabled');
    await page.route('**/api/accounts', async route => {
      assert.equal((await route.fetch()).status(), 200);
      await route.abort('failed');
    }, {times: 1});
    await page.click('#save');
    await visible('#reloadDraft');
    assert.match(await page.innerText('#saveBar .error'), /could not be confirmed/);
    assert(await page.isDisabled('#save'));
    assert.equal(read().match(/w: bob/g).length, 1);
    confirm(true);
    await page.click('#reloadDraft');
    await page.waitForSelector('#wrap:not([aria-busy])');
    await byName('edit bob').click();
    assert.equal(await page.inputValue('[data-volume="/private"] select'), 'w');
    await page.click('.cancel');
    console.log('ok  conflicts and lost responses never resubmit an uncertain save');

    await page.click('[data-page=volumes]');
    await page.locator('tr.item .name').filter({hasText: '/shared'}).click();
    assert.match(await page.innerText('#details'), /r: @acct/);
    await page.click('[data-page=activity]');
    assert.match(await page.innerText('#files'), /by owner/);
    await page.click('[data-page=accounts]');
    await byName('edit owner').click();
    assert(await page.locator('#username').evaluate(node => node.readOnly));
    await page.fill('#password', 'owner-changed');
    await page.click('#save');
    await visible('#loginForm');
    await signIn('owner', 'owner-changed');
    await page.click('#blogout');
    await visible('#loginForm');
    assert.equal(await page.innerText('#files tbody'), '');
    assert.equal(await page.inputValue('#password'), '');
    assert.equal(await page.evaluate(() => sessionStorage.getItem('confui-session')), null);
    await page.addInitScript(() => {
      for (const key of ['sessionStorage', 'localStorage']) {
        Object.defineProperty(window, key, {get() { throw Error('storage blocked'); }});
      }
    });
    await page.reload();
    await signIn('recovery', 'backup-pass');
    writeFileSync(config, read().replace('backup-pass', 'other-pass'));
    await page.click('#refresh');
    await visible('#loginForm');
    assert.match(await page.innerText('#loginForm .error'), /session ended/);
    assert.equal(await page.textContent('#fileInfo'), '');
    assert.deepEqual(errors, []);
    console.log('ok  activity, admin password change, backup login, storage disabled and session expiry');

    const people = Array.from({length: 140}, (_, i) => 'employee' + String(i).padStart(3, '0'));
    const volumes = Array.from({length: 47}, (_, i) => '[/more' + i + ']\n  ./folder-' + i);
    const longName = 'visitor'.repeat(9);
    appendFileSync(config, ['[accounts]', '  ' + longName + ': long',
      ...people.map(n => '  ' + n + ': test-' + n), '[groups]', '  readers: ' + people.join(', '),
      ...volumes, '[/' + 'long-folder'.repeat(9) + ']', '  ./long', ''].join('\n'));
    await signIn('owner', 'owner-changed');
    assert.equal(await page.locator('tr.item').count(), 50);
    await page.click('#pager button:enabled');
    assert.match(await page.innerText('#result'), /51–100/);
    await page.fill('#search', longName);
    assert.equal(await page.locator('tr.item').count(), 1);
    await page.setViewportSize({width: 320, height: 740});
    await layout();
    await page.click('[data-page=groups]');
    await byName('edit readers').click();
    await page.fill('#memberSearch', 'employee139');
    await page.uncheck('#memberships input[value="employee139"]');
    await page.fill('#volumeSearch', 'private');
    await grant('/private', 'r');
    await page.fill('#volumeSearch', 'more46');
    await grant('/more46', 'rw');
    await page.fill('#volumeSearch', 'long-folder');
    await layout();
    await page.click('#jumpPreview');
    await visible('.impactRow');
    assert.match(await page.innerText('#previewInfo'), /139 accounts/);
    assert.equal(await page.locator('.impactRow').count(), 25);
    await page.fill('#preview input', 'employee138');
    assert.equal(await page.locator('.impactRow').count(), 1);
    assert.match(await page.innerText('#preview'), /\/more46/);
    assert.match(await page.innerText('#preview'), /\/private/);
    await save();
    assert.match(read(), /rw: @readers/);
    assert.match(read(), /r: @readers/);
    await page.click('[data-page=volumes]');
    await page.fill('#search', 'long-folder');
    await layout();
    assert.deepEqual(errors, []);
    console.log('ok  large lists, mobile layout, filters and access previews beyond the first page');
    await browser.close();
    browser = null;
    await app.stop();
    app = null;
    assert.deepEqual(readdirSync(folder).sort(), ['copyparty.conf', 'included.conf', 'unrelated.conf']);
  } finally {
    if (browser) await browser.close();
    if (app) await app.stop();
    rmSync(folder, {recursive: true, force: true});
  }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
