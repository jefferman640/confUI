import {$, count, el, prepare, reveal, text} from './ui.js';
import {createDirectory} from './directory.js';
import {createEditor} from './editor.js';

const authKey = 'confui-session';
const pages = ['accounts', 'groups', 'volumes', 'activity'];
let state, token, toastTimer, refreshRequest, page, loadingLogin = false;
const directory = createDirectory({edit, navigate});
const editor = createEditor({api, saved, cancel, reload});
const search = $('#search'), loginForm = $('#loginForm');

function remember(value) {
  token = value;
  try {
    if (value) sessionStorage.setItem(authKey, value);
    else sessionStorage.removeItem(authKey);
  } catch { /* Private browser settings may limit storage. Keep this tab usable. */ }
}

function toast(message) {
  clearTimeout(toastTimer);
  text('#toast', message);
  $('#toast').classList.add('vis');
  toastTimer = setTimeout(() => $('#toast').classList.remove('vis'), 6000);
}

function failure(message, status) {
  return Object.assign(Error(message), {status});
}

async function api(path, data, controller = new AbortController()) {
  const session = token;
  const headers = {};
  if (session && path !== 'login') headers.Authorization = 'Bearer ' + session;
  const options = {method: data ? 'POST' : 'GET', headers, signal: controller.signal};
  if (data) {
    headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(data);
  }
  const timer = setTimeout(() => controller.abort(), 30000);
  try {
    const response = await fetch('/api/' + path, options);
    const value = await response.json().catch(() => null);
    if (session !== token) throw failure('Session changed.', 401);
    if (response.status === 401 && path !== 'login') {
      signOut('Your session ended. Sign in again.');
      throw failure('Sign in again.', 401);
    }
    if (!response.ok) {
      const fallback = response.status === 413 ? 'This edit is too large. Try fewer changes at once.' :
        'The server returned HTTP ' + response.status + '. Try again.';
      throw failure(typeof value?.error === 'string' ? value.error : fallback, response.status);
    }
    if (!value || (path === 'accounts' && !(data && value.signInAgain) &&
        (!Array.isArray(value.accounts) || !Array.isArray(value.groupInfo) || !Array.isArray(value.mounts) ||
          typeof value.revision !== 'string')) ||
        (path === 'preview' && !(data.kind === 'group' ? value.impact : value.access)) ||
        (path === 'login' && !value.token)) {
      throw failure('Unexpected response from ConfUI. Check the connection.', 502);
    }
    return value;
  } catch (error) {
    if (error.status) throw error;
    throw failure(controller.signal.aborted ? 'The request timed out.' : 'Could not reach ConfUI. Check the connection.', 503);
  } finally {
    clearTimeout(timer);
  }
}

function stopRefresh() {
  refreshRequest?.abort();
  refreshRequest = null;
  $('#refresh').disabled = false;
  $('#wrap').removeAttribute('aria-busy');
}

function signOut(message = '') {
  remember(null);
  stopRefresh();
  editor.close();
  directory.reset();
  state = null;
  document.body.classList.add('signed-out');
  $('#work').hidden = $('#acc_info').hidden = true;
  loginForm.hidden = false;
  loginForm.reset();
  reveal($('[data-reveal="secret"]'), false);
  for (const id of ['#acc_info span', '#fileInfo', '#pageError', '#toast']) text(id, '');
  for (const link of document.querySelectorAll('[data-page]')) {
    link.classList.remove('act');
    link.removeAttribute('aria-current');
  }
  text('#title', 'sign in');
  document.title = 'sign in - ConfUI';
  $('#toast').classList.remove('vis');
  text('#loginForm .error', message);
  ($('#loginName') || $('#secret')).focus();
}

function applyHint() {
  if (state.autoReload) return 'Copyparty reloads on save.';
  return state.noReload ? 'Restart Copyparty to apply changes.' : 'Reload or restart Copyparty to apply changes.';
}

function context() {
  text('#title', page);
  document.title = page + ' - ConfUI';
  $('#title').href = '#' + page;
  for (const link of document.querySelectorAll('[data-page]')) {
    const active = link.dataset.page === page;
    link.classList.toggle('act', active);
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  if (!state) return;
  text('#acc_info span', state.signedInAs || 'admin');
  const info = $('#fileInfo');
  info.replaceChildren();
  if (state.demo) info.append(el('strong', '', 'temporary demo · '));
  info.append(el('code', '', state.config), ' · ', applyHint());
  if (state.demo) info.append(' Demo files disappear on exit.');
  if (page === 'volumes') {
    info.append(el('div', 'hint', count(state.includes, 'included file') + ' · port ' + state.port +
      ' · theme ' + state.theme + ' · ' + (state.usernames ? 'username + password' : 'password only') +
      ' · ' + (state.algorithm === 'none' ? 'plaintext passwords' : state.algorithm)));
  }
  for (const link of document.querySelectorAll('#goh, #entree')) {
    link.href = (state.https ? 'https' : 'http') + '://127.0.0.1:' + state.port + '/?h';
  }
}

function render(data, focusName) {
  state = prepare(data);
  text('#pageError', '');
  context();
  directory.show(state, page, focusName);
}

async function refresh() {
  if (editor.opened) return;
  stopRefresh();
  const controller = refreshRequest = new AbortController();
  $('#refresh').disabled = true;
  $('#wrap').setAttribute('aria-busy', 'true');
  text('#pageError', '');
  try {
    const next = await api('accounts', undefined, controller);
    if (refreshRequest !== controller) return;
    const unchanged = state?.revision === next.revision;
    const initial = !state;
    render(next);
    if (!initial) toast(unchanged ? 'Up to date with disk.' : 'Loaded changes from disk.');
    else if (matchMedia('(pointer: fine)').matches) search.focus({preventScroll: true});
  } catch (error) {
    if (refreshRequest !== controller) return;
    text('#pageError', error.message + (state ? ' Showing the last loaded version.' : ' Use refresh to retry.'));
  } finally {
    if (refreshRequest === controller) stopRefresh();
  }
}

function locationPage() {
  const next = location.hash.slice(1).split('/')[0];
  return pages.includes(next) ? next : 'accounts';
}

function showApp() {
  loginForm.hidden = true;
  $('#work').hidden = $('#acc_info').hidden = false;
  document.body.classList.remove('signed-out');
  page = locationPage();
  history.replaceState(null, '', '#' + page);
  context();
  refresh();
}

function navigate(next, fromHistory = false) {
  if (!token) return;
  if (!editor.canLeave()) {
    if (fromHistory) history.pushState(null, '', '#' + page + '/edit');
    return;
  }
  editor.close();
  page = next;
  if (!fromHistory && location.hash !== '#' + page) history.pushState(null, '', '#' + page);
  context();
  if (state) directory.show(state, page);
  window.scrollTo(0, 0);
}

function edit(row, remove, group) {
  if (!state || editor.opened) return;
  stopRefresh();
  editor.open(state, page, row, remove, group);
  history.pushState(null, '', '#' + page + '/edit');
}

function cancel() {
  if (!editor.canLeave()) return;
  editor.close(true);
  history.replaceState(null, '', '#' + page);
}

async function reload() {
  if (!editor.canLeave()) return;
  editor.close();
  history.replaceState(null, '', '#' + page);
  await refresh();
}

function saved(data, action, name) {
  editor.close();
  history.replaceState(null, '', '#' + page);
  if (data.signInAgain) {
    const hint = applyHint();
    signOut();
    toast('Password saved. Sign in again. ' + hint);
    return;
  }
  const label = (page === 'groups' ? '@' : '') + name;
  render(data, action === 'delete' ? null : name);
  if (action === 'delete') search.focus({preventScroll: true});
  toast(label + ' ' + ({create: 'created', edit: 'updated', delete: 'deleted'})[action] + '. ' + applyHint());
}

loginForm.onsubmit = async event => {
  event.preventDefault();
  if (loadingLogin) return;
  loadingLogin = true;
  const submit = loginForm.querySelector('[type=submit]');
  submit.disabled = true;
  text('#loginForm .error', '');
  try {
    const result = await api('login', {username: $('#loginName')?.value, password: $('#secret').value});
    remember(result.token);
    loginForm.reset();
    showApp();
  } catch (error) {
    text('#loginForm .error', error.message);
    $('#secret').select();
  } finally {
    submit.disabled = loadingLogin = false;
  }
};
$('#blogout').onclick = () => {
  if (!editor.canLeave()) return;
  api('logout', {}).catch(() => {}); // Clear this tab even if the server is unreachable.
  signOut();
};
$('#refresh').onclick = refresh;
for (const tab of document.querySelectorAll('[data-page], #title')) {
  tab.onclick = event => {
    event.preventDefault();
    if (token) navigate(tab.dataset.page || page);
  };
}
for (const b of document.querySelectorAll('[data-reveal]')) {
  b.onclick = () => reveal(b, $('#' + b.dataset.reveal).type === 'password');
}
window.addEventListener('popstate', () => navigate(locationPage(), true));
document.addEventListener('keydown', event => {
  if (!state || event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key === 'Escape') {
    if (event.target.type === 'search' && event.target.value) return;
    if (editor.opened) cancel();
    else directory.escape();
  } else if (!editor.opened && event.key === '/' && !event.target.matches('input,select,textarea')) {
    event.preventDefault();
    search.select();
    search.focus();
  }
});
try { token = sessionStorage.getItem(authKey); } catch { /* Use in-memory login. */ }
if (token) showApp();
else signOut();
