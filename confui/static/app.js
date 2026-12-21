'use strict';

const $ = selector => document.querySelector(selector);

function el(tag, cls = '', ...items) {
  const node = document.createElement(tag);
  node.className = cls;
  node.append(...items);
  return node;
}

let state, selected, editing, toastTimer;
let page = 'accounts';
const authKey = 'confui-session';
const allGroups = row => [...new Set([...row.groups, ...row.fixed])].sort();
const text = (selector, value) => { $(selector).textContent = value; };

async function api(path, data) {
  const headers = {Authorization: 'Bearer ' + (sessionStorage.getItem(authKey) || '')};
  const options = {method: data ? 'POST' : 'GET', headers};
  if (data) {
    headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(data);
  }
  const response = await fetch('/api/' + path, options);
  if (response.status === 401 && path !== 'login') signOut();
  const value = await response.json().catch(() => ({}));
  if (!response.ok) throw Error(value.error || 'Request failed. Refresh and try again.');
  return value;
}

function button(label, action, title) {
  const node = el('button', 'link', label);
  node.type = 'button';
  node.onclick = action;
  if (title) node.title = title;
  return node;
}

function signOut() {
  sessionStorage.removeItem(authKey);
  closePanel();
  state = selected = null;
  sortBy = '';
  document.body.classList.add('signed-out');
  $('#wrap').hidden = $('#acc_info').hidden = true;
  $('#loginForm').hidden = false;
  text('#acc_info span', 'admin');
  if ($('#loginName')) $('#loginName').value = '';
  $('#secret').value = '';
  reveal($('[data-reveal="secret"]'), false);
  for (const id of ['details', 'groupFilter', 'memberships', 'preview', 'grants', 'fileInfo', 'files tbody', 'deleteName', 'editTitle']) {
    $('#' + id).replaceChildren();
  }
  text('#title', 'admin');
  document.title = 'admin - copyparty';
  $('#toast').classList.remove('vis');
  ($('#loginName') || $('#secret')).focus();
}

function toast(message) {
  clearTimeout(toastTimer);
  text('#toast', message);
  $('#toast').classList.add('vis');
  toastTimer = setTimeout(() => $('#toast').classList.remove('vis'), 3500);
}

async function refresh() {
  text('#pageError', '');
  $('#refresh').disabled = true;
  try {
    state = await api('accounts');
    render();
  } catch (error) {
    if (state) state = null;
    $('#files tbody').replaceChildren();
    $('#fileInfo').replaceChildren();
    details(null);
    text('#pageError', error.message);
  } finally {
    $('#refresh').disabled = false;
  }
}

function showApp() {
  document.body.classList.remove('signed-out');
  $('#loginForm').hidden = true;
  $('#wrap').hidden = $('#acc_info').hidden = false;
  page = 'accounts';
  refresh();
}

$('#loginForm').onsubmit = async event => {
  event.preventDefault();
  text('#loginForm .error', '');
  try {
    const {token} = await api('login', {username: $('#loginName')?.value, password: $('#secret').value});
    sessionStorage.setItem(authKey, token);
    $('#secret').value = '';
    showApp();
  } catch (error) {
    text('#loginForm .error', error.message);
  }
};
$('#blogout').onclick = async () => {
  try { await api('logout', {}); } catch { /* Always clear this tab. */ }
  signOut();
};

const rights = {
  r: 'read', w: 'write', m: 'move', d: 'delete', g: 'download',
  G: 'view own file keys', h: 'serve HTML', a: 'volume admin', '.': 'dotfiles',
};

function showAccess(box, access) {
  if (!Object.keys(access).length) box.append('no configured volume access');
  for (const [path, flags] of Object.entries(access)) {
    const permissions = Object.entries(rights)
      .filter(([key]) => flags.includes(key) && !(key === 'g' && flags.includes('r')))
      .map(([, label]) => label);
    box.append(el('div', '', el('code', '', path), ' ', el('code', '', flags), ' ', permissions.join(', ')));
  }
}

function details(row) {
  const box = $('#details');
  box.replaceChildren();
  box.hidden = !row;
  if (!row) return;
  box.append(el('p', '', el('strong', '', row.name), ' @acct', ...allGroups(row).map(g => ' @' + g)));
  showAccess(box, row.access);
  if (!row.managed) box.append(el('p', '', 'Read only. This account comes from an included file.'));
}

let sortBy = '', direction = 1;
function table(columns, rows, cells, empty) {
  const head = $('#files thead tr'), body = $('#files tbody');
  head.replaceChildren();
  body.replaceChildren();
  for (const [label, key] of columns) {
    const th = el('th');
    if (key) {
      const sort = button(label, () => {
        direction = sortBy === key ? -direction : 1;
        sortBy = key;
        render();
        $('#files [aria-sort] button').focus();
      });
      sort.className = '';
      if (sortBy === key) {
        th.className = direction > 0 ? 's0' : 's0r';
        th.setAttribute('aria-sort', direction > 0 ? 'ascending' : 'descending');
      }
      th.append(sort);
    } else th.textContent = label;
    head.append(th);
  }
  if (sortBy) rows.sort((a, b) => direction * String(a[sortBy]).localeCompare(String(b[sortBy]), undefined, {numeric: true}));
  if (!rows.length) {
    const cell = el('td', '', empty);
    cell.colSpan = columns.length;
    body.append(el('tr', '', cell));
  }
  for (const row of rows) {
    const tr = el('tr', '', ...cells(row).map(value => el('td', '', value)));
    if (page === 'accounts' && row.name === selected) tr.className = 'sel';
    body.append(tr);
  }
}

function directory() {
  if (!state) return;
  const group = $('#groupFilter').value;
  const search = $('#search').value.toLowerCase().trim();
  const rows = state.accounts.filter(row => row.name.toLowerCase().includes(search) &&
    (!group || allGroups(row).includes(group))).map(row => ({
      ...row, members: allGroups(row).map(g => '@' + g).join(', '), volumes: Object.keys(row.access).length,
    })).sort((a, b) => Number(b.managed) - Number(a.managed));
  const active = rows.find(row => row.name === selected);
  if (!active) selected = null;
  details(active);
  table([[''], ['username', 'name'], ['vols', 'volumes'], ['groups', 'members'], ['']], rows, row => {
    const name = button(row.name, () => {
      selected = selected === row.name ? null : row.name;
      for (const item of document.querySelectorAll('#files .name')) {
        const active = item === name && !!selected;
        item.setAttribute('aria-expanded', active);
        item.closest('tr').classList.toggle('sel', active);
      }
      details(selected ? row : null);
      if (selected) $('#details').scrollIntoView({block: 'nearest'});
    }, 'show volume permissions');
    name.classList.add('name');
    name.setAttribute('aria-expanded', row.name === selected);
    return [
      row.managed ? button('edit', () => edit(row)) : 'include',
      name, row.volumes, row.members || '—',
      row.editorAdmin ? 'ConfUI admin' : row.managed ? button('delete', () => remove(row)) : 'read only',
    ];
  }, state.accounts.length ? 'no matching accounts' : 'no accounts');
  const total = state.accounts.length;
  text('#result', rows.length + ' / ' + total + ' · ' + (state.usernames ? 'username + password' : 'password only'));
}

function render() {
  if (!state) return;
  text('#acc_info span', state.signedInAs || 'admin');
  const apply = state.autoReload ? 'Copyparty reloads on save.' :
    state.noReload ? 'Restart Copyparty to apply changes.' : 'Reload or restart Copyparty to apply changes.';
  const label = state.demo ? 'Temporary demo · Files and accounts disappear on exit. ' : '';
  $('#fileInfo').replaceChildren(label, el('code', '', state.config), ' · ', apply);
  for (const link of document.querySelectorAll('#path a:not(#title), #goh')) {
    link.href = (state.https ? 'https' : 'http') + '://127.0.0.1:' + state.port + '/?h';
  }
  text('#title', page);
  document.title = page + ' - copyparty';
  $('#title').href = '#' + page;
  document.querySelectorAll('[data-page]').forEach(tab => {
    tab.classList.toggle('act', tab.dataset.page === page);
    if (tab.dataset.page === page) tab.setAttribute('aria-current', 'page');
    else tab.removeAttribute('aria-current');
  });
  const select = $('#groupFilter'), group = select.value;
  select.replaceChildren(new Option('all groups', ''), ...state.groups.map(g => new Option('@' + g, g)));
  if (state.groups.includes(group)) select.value = group;
  details(null);
  if (page === 'accounts') {
    directory();
  } else if (page === 'groups') {
    const rows = state.groups.map(name => {
      const users = state.accounts.filter(row => allGroups(row).includes(name)).map(row => row.name);
      return {name, count: users.length, users: users.join(', ')};
    });
    table([[''], ['group', 'name'], ['members', 'count'], ['accounts', 'users']], rows, row => {
      const link = button('@' + row.name, () => searchAccounts(row.name), 'filter accounts by group');
      link.classList.add('name');
      return ['👥', link, row.count, row.users || '—'];
    }, 'add a group while editing an account');
    text('#result', rows.length + ' groups');
  } else if (page === 'config') {
    const mounts = state.mounts.map(v => ({...v, count: v.rules.length}));
    table([[''], ['volume', 'path'], ['rules', 'count'], ['folder', 'source'], ['access']], mounts,
      v => [v.editable ? 'dir' : 'fixed', v.path, v.count, v.source,
        el('span', '', ...v.rules.map(rule => el('code', 'rule', rule)))], 'no configured volumes');
    text('#result', state.includes + ' included files · port ' + state.port + ' · theme ' + state.theme +
      ' · ' + (state.usernames ? 'username + password' : 'password only') +
      ' · ' + (state.algorithm === 'none' ? 'plaintext passwords' : state.algorithm));
  } else {
    const rows = state.activity.map(event => ({...event,
      changes: [event.by && 'by ' + event.by, event.original && 'was ' + event.original, event.reset && 'password reset',
        ...(event.groups || []).map(g => '@' + g)].filter(Boolean).join(', ')}));
    table([['action', 'action'], ['username', 'name'], ['date', 'time'], ['details', 'changes']], rows,
      row => [row.action, row.name, new Date(row.time).toLocaleString(), row.changes || '—'],
      'no changes yet');
    text('#result', 'last 100 edits this run');
  }
}

let previewId = 0, previewTimer, saving = false, returnFocus, editRevision;
function cancelEdit() {
  ++previewId;
  clearTimeout(previewTimer);
  $('#editor').hidden = $('#remove').hidden = true;
  $('#opa_add').classList.remove('act');
  $('#wrap').inert = false;
  $('#filters').hidden = !$('#opa_srch').classList.contains('act');
  $('#editForm').reset();
  editing = null;
  if (returnFocus) returnFocus.focus();
  returnFocus = null;
}

function closePanel() {
  $('#opa_srch').classList.remove('act');
  returnFocus = null;
  cancelEdit();
  $('#search').value = $('#groupFilter').value = '';
}

function navigate(next) {
  closePanel();
  if (page !== next) sortBy = '';
  page = next;
  selected = null;
  render();
}

function searchAccounts(group = '') {
  navigate('accounts');
  $('#groupFilter').value = group;
  $('#filters').hidden = false;
  $('#opa_srch').classList.add('act');
  directory();
  $('#search').focus();
}

function openPanel(id, row) {
  editRevision = state.revision;
  returnFocus = document.activeElement;
  $('#filters').hidden = true;
  editing = row;
  $('#wrap').inert = true;
  $(id).hidden = false;
  $('#opa_add').classList.toggle('act', id === '#editor');
  window.scrollTo(0, 0);
}

function remove(row) {
  openPanel('#remove', row);
  text('#deleteName', row.name);
  text('#remove .error', '');
  $('#remove .cancel').focus();
}

document.querySelectorAll('[data-page]').forEach(tab => {
  tab.onclick = event => { event.preventDefault(); if (!saving) navigate(tab.dataset.page); };
});
$('#title').onclick = $('#opa_x').onclick = event => {
  event.preventDefault();
  if (!saving && state) navigate(page);
};
$('#opa_srch').onclick = event => {
  event.preventDefault();
  if (saving) return;
  if ($('#filters').hidden) searchAccounts();
  else navigate('accounts');
};
$('#clear').onclick = () => searchAccounts();
$('#refresh').onclick = refresh;
$('#search').oninput = directory;
$('#groupFilter').onchange = directory;
$('#add').onclick = $('#opa_add').onclick = event => {
  event.preventDefault();
  if (state && !saving && !returnFocus) edit(null);
};
document.querySelectorAll('.cancel').forEach(b => { b.onclick = cancelEdit; });
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && state && !saving) {
    if (returnFocus) cancelEdit();
    else navigate(page);
  }
});

function reveal(node, show) {
  const input = $('#' + node.dataset.reveal);
  input.type = show ? 'text' : 'password';
  node.title = show ? 'Hide password' : 'Show password';
  node.setAttribute('aria-label', node.title);
  node.textContent = show ? 'hide' : 'show';
}
document.querySelectorAll('[data-reveal]').forEach(b => {
  b.onclick = () => reveal(b, $('#' + b.dataset.reveal).type === 'password');
});

function addMembership(group, checked, fixed) {
  const item = el('input');
  item.type = 'checkbox';
  item.checked = fixed || checked;
  item.defaultChecked = item.checked;
  item.disabled = fixed;
  item.value = group;
  item.id = 'group-' + group;
  const label = el('label', '', '@' + group + (fixed ? ' (fixed)' : ''));
  label.htmlFor = item.id;
  $('#memberships').append(el('span', '', item, label));
}

function showGrants(row) {
  const box = $('#grants');
  box.replaceChildren();
  for (const volume of state.mounts) {
    if (!volume.editable) continue;
    const line = el('div', 'grant', el('code', '', volume.path));
    line.dataset.volume = volume.path;
    for (const [flag, label] of Object.entries(rights)) {
      const input = el('input');
      input.type = 'checkbox';
      input.value = flag;
      input.defaultChecked = row?.grants[volume.path]?.includes(flag) || false;
      input.setAttribute('aria-label', volume.path + ' ' + label);
      const control = el('label', '', input, flag);
      control.title = label;
      line.append(control);
    }
    box.append(line);
  }
  $('#permissions').hidden = !box.childElementCount;
}

function edit(row) {
  openPanel('#editor', row);
  $('#username').value = row?.name || '';
  $('#username').readOnly = !!row?.editorAdmin;
  $('#memberships').replaceChildren();
  for (const group of state.groups) {
    addMembership(group, row ? row.groups.includes(group) : $('#groupFilter').value === group,
      row?.fixed.includes(group));
  }
  text('#editTitle', row ? 'edit ' + row.name : 'add account');
  $('#save').value = row ? 'save changes' : 'create account';
  text('#editor .error', '');
  text('#passwordMode', state.algorithm === 'none' ?
    'This config stores passwords in plaintext. New passwords will also be saved in plaintext.' :
    state.salted ? 'Password hashing: ' + state.algorithm :
    'To set passwords, open ConfUI with --ah-salt-file pointing to the server’s existing ah-salt.txt.');
  showGrants(row);
  reveal($('[data-reveal="password"]'), false);
  passwordHint();
  preview();
  $('#username').focus();
}
function proposed() {
  const grants = {};
  for (const line of document.querySelectorAll('#grants .grant')) {
    const inputs = [...line.querySelectorAll('input')];
    if (inputs.some(c => c.checked !== c.defaultChecked))
      grants[line.dataset.volume] = inputs.filter(c => c.checked).map(c => c.value).join('');
  }
  return {revision: editRevision, name: $('#username').value, original: editing?.name, grants,
    groups: [...document.querySelectorAll('#memberships input:checked:enabled')].map(c => c.value)};
}
function preview() {
  if (saving) return;
  const id = ++previewId;
  clearTimeout(previewTimer);
  const box = $('#preview');
  box.replaceChildren(el('p', 'hint', 'Checking access…'));
  previewTimer = setTimeout(async () => {
    if ($('#editor').hidden) return;
    try {
      const {access} = await api('preview', proposed());
      if (id !== previewId || $('#editor').hidden) return;
      box.replaceChildren();
      showAccess(box, access);
    } catch (error) {
      if (id === previewId) box.replaceChildren(el('p', 'hint', error.message));
    }
  }, 180);
}
$('#grants').onchange = $('#memberships').onchange = preview;
function passwordHint() {
  const required = !editing || (editing.name !== $('#username').value && state.usernames && state.algorithm !== 'none');
  $('#password').required = required;
  $('#password').placeholder = required ? 'Enter or generate a password' : 'Leave blank to keep current password';
  text('#passwordHint', !editing ? 'Save this password before creating the account.' :
    editing.editorAdmin ? 'ConfUI admin. The username is fixed. Changing the password signs this user out of ConfUI.' :
    required ? 'This login mode requires a new password when renaming.' :
      'Leave blank to keep the password. Saving does not revoke existing sessions.');
}
$('#username').oninput = () => { passwordHint(); preview(); };
$('#generate').onclick = () => {
  const bytes = crypto.getRandomValues(new Uint8Array(18));
  $('#password').value = btoa(String.fromCharCode(...bytes)).replaceAll('/', '_').replaceAll('+', '-');
  reveal($('[data-reveal="password"]'), true);
};
$('#copy').onclick = async () => {
  const field = $('#password');
  if (!field.value) return field.focus();
  try {
    await navigator.clipboard.writeText(field.value);
    text('#passwordHint', 'Password copied to the clipboard.');
  } catch {
    field.select();
    text('#passwordHint', 'Copy the selected password using your keyboard.');
  }
};

function newGroup() {
  const input = $('#groupName');
  const name = input.value.trim();
  if (!/^[\p{L}\p{N}_][\p{L}\p{N}_.@-]{0,62}$/u.test(name) || name === 'acct' || name.startsWith('s_')) {
    text('#editor .error', 'Enter a valid new group name. The names acct and s_… are reserved.');
    input.focus();
    return false;
  }
  const found = [...document.querySelectorAll('#memberships input')].find(item => item.value === name);
  if (found) found.checked = true;
  else addMembership(name, true, false);
  text('#editor .error', '');
  input.value = '';
  preview();
  return true;
}
$('#newGroup').onclick = newGroup;
$('#groupName').onkeydown = event => {
  if (event.key === 'Enter') { event.preventDefault(); newGroup(); }
};

async function submit(event) {
  event.preventDefault();
  const form = event.target;
  const remove = form.id === 'removeForm';
  const data = {revision: editRevision, original: editing?.name,
    action: remove ? 'delete' : editing ? 'edit' : 'create'};
  if (!remove) {
    if ($('#groupName').value && !newGroup()) return;
    Object.assign(data, proposed());
    data.password = $('#password').value;
    clearTimeout(previewTimer);
    ++previewId;
  }
  const submitter = form.querySelector('[type="submit"]');
  const label = submitter.value;
  submitter.value = 'saving…';
  saving = true;
  form.inert = true;
  $('#blogout').disabled = true;
  form.querySelector('.error').textContent = '';
  try {
    state = await api('accounts', data);
    if (state.signInAgain) {
      signOut();
      toast('Password saved. Sign in again. Reload Copyparty to apply the change there.');
      return;
    }
    text('#pageError', '');
    navigate('accounts');
    toast(state.autoReload ? 'Demo saved. Reloading Copyparty.' :
      state.noReload ? 'Config saved. Restart Copyparty to apply.' : 'Config saved. Reload or restart Copyparty to apply.');
  } catch (error) {
    form.querySelector('.error').textContent = error.message;
  } finally {
    saving = false;
    form.inert = false;
    $('#blogout').disabled = false;
    submitter.value = label;
    if (!$('#editor').hidden) preview();
  }
}
$('#editForm').onsubmit = $('#removeForm').onsubmit = submit;
if (sessionStorage.getItem(authKey)) showApp();
else signOut();
