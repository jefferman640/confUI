import {$, accessList, button, count, describe, el, reveal, text} from './ui.js';
import {membershipPicker, permissions, validName} from './controls.js';

function impactList(impact) {
  const box = el('div', 'accessList');
  const search = el('input'), rows = el('div');
  if (impact.count > 25) {
    search.type = 'search';
    search.placeholder = 'find an affected account';
    search.setAttribute('aria-label', search.placeholder);
    search.oninput = draw;
    search.onkeydown = event => { if (event.key === 'Enter') event.preventDefault(); };
    box.append(search);
  }
  function draw() {
    const query = search.value.trim().toLowerCase();
    const matches = impact.changes.filter(item => item.name.toLowerCase().includes(query));
    rows.replaceChildren();
    if (!matches.length && query) rows.append(el('p', 'hint', 'No matching accounts.'));
    function batch(offset) {
      for (const {name, delta} of matches.slice(offset, offset + 25)) {
        const entry = el('div', 'impactRow', el('strong', '', name));
        for (const {path, before, after} of impact.deltas[delta]) {
          entry.append(el('p', '', el('code', '', path), ' ', describe(before), ' → ', describe(after)));
        }
        rows.append(entry);
      }
      if (matches.length > offset + 25) {
        const next = button('show more (' + (matches.length - offset - 25) + ' left)', () => {
          next.remove();
          batch(offset + 25);
        });
        rows.append(next);
      }
    }
    batch(0);
  }
  draw();
  box.append(rows);
  return box;
}

export function createEditor({api, saved, cancel, reload}) {
  const form = $('#editForm'), section = $('#editor'), save = $('#save');
  const username = $('#username'), password = $('#password'), preview = $('#preview');
  const errorBox = $('#saveBar .error');
  let state, row, group, remove, picker, grants, prior, scroll, timer, request;
  let saving = false, blocked = false, checking = false, valid = false;

  function dirty() {
    return !!state && !remove && (username.value !== (row?.name || '') ||
      !!password.value || !!picker?.dirty() || grants?.size > 0);
  }

  function canLeave() {
    return !saving && (!dirty() || confirm('Discard the unsaved changes in this form?'));
  }

  function beforeUnload(event) {
    if (saving || dirty()) {
      event.preventDefault();
      event.returnValue = '';
    }
  }

  function stopCheck() {
    clearTimeout(timer);
    request?.abort();
    request = null;
    checking = false;
  }

  function busy(value) {
    saving = value;
    form.inert = value;
    $('#blogout').disabled = value;
    form.setAttribute('aria-busy', String(value));
  }

  function close(restore = false) {
    stopCheck();
    window.removeEventListener('beforeunload', beforeUnload);
    busy(false);
    section.hidden = true;
    $('#wrap').hidden = false;
    form.reset();
    username.setCustomValidity('');
    password.setCustomValidity('');
    $('#groupName').setCustomValidity('');
    for (const id of ['memberships', 'grants', 'preview', 'deleteMessage', 'deleteImpact', 'editTitle',
      'previewInfo', 'previewHint', 'nameHint', 'passwordHint', 'copyStatus', 'passwordMode', 'editStatus']) {
      text('#' + id, '');
    }
    for (const id of ['memberships', 'memberSearch', 'selectedOnly', 'groupName', 'newGroup', 'volumeSearch', 'clearVolumes']) {
      const node = $('#' + id);
      node.onchange = node.oninput = node.onclick = node.onkeydown = null;
    }
    text('#saveBar .error', '');
    if (restore) {
      prior?.focus({preventScroll: true});
      window.scrollTo(0, scroll);
    }
    state = row = picker = grants = prior = null;
  }

  function payload() {
    const base = {revision: state.revision, kind: group ? 'group' : 'account', original: row?.name,
      action: remove ? 'delete' : row ? 'edit' : 'create'};
    if (!remove) {
      base.name = username.value;
      base.grants = Object.fromEntries(grants);
      base[group ? 'members' : 'groups'] = picker.values();
    }
    return base;
  }

  function hints() {
    const rename = row && username.value !== row.name;
    const valid = validName(username.value) && !(group && username.value === 'acct');
    const nameIssue = group && username.value === 'acct' ? 'Copyparty reserves @acct for all signed-in users.' :
      username.value && !valid ? 'Start with a letter, digit or underscore. Use letters, digits, _, ., @ or -. Names starting with s_ are reserved.' : '';
    username.setCustomValidity(nameIssue);
    text('#nameHint', nameIssue || (row?.editorAdmin ? 'The username is fixed while this account is a ConfUI admin.' :
        group ? (row ? 'The group name stays the same.' : 'Enter the name without @.') :
        rename && state.templates.length ? 'The home path will change. Files stay in the original folder.' : ''));
    if (group) return;
    password.required = !row || !!(rename && state.usernames && state.algorithm !== 'none');
    password.placeholder = password.required ? 'enter or generate a password' : 'blank keeps the current password';
    const value = password.value;
    const tooLong = new TextEncoder().encode(value).length > 64;
    const problem = tooLong ? 'Use at most 64 UTF-8 bytes.' :
      value.trim() !== value ? 'Remove spaces at the start or end.' :
      value && state.algorithm === 'none' && (/^#|  #|\$/.test(value) || /^\+.{32}$/.test(value)) ?
        'Choose a password that cannot be mistaken for a config comment, variable or hash.' : '';
    password.setCustomValidity(problem);
    text('#passwordHint', problem || (!row ? 'Keep a copy of the password before saving.' :
      password.required ? 'Set a new password to rename this account.' :
      row.editorAdmin && value ? 'This password change will end this account’s ConfUI sessions.' :
      'Leave blank to keep the current password. Existing Copyparty sessions stay active.'));
    text('#passwordMode', state.passwordIssue || (state.algorithm === 'none' ?
      'This config stores passwords in plain text.' : 'Passwords use ' + state.algorithm + '.'));
    $('#copy').disabled = !value;
  }

  function updateSave() {
    const missing = !remove && (!username.value || !username.validity.valid);
    const needsPassword = !remove && !group && (!password.validity.valid || (password.required && !!state.passwordIssue));
    const pending = !remove && !group && !!$('#groupName').value;
    const noMembers = group && !remove && !picker.selected.size;
    const unchanged = !!row && !remove && !dirty();
    save.disabled = !!(saving || blocked || checking || missing || noMembers || pending || unchanged || needsPassword || !valid);
    $('#reloadDraft').hidden = !blocked;
    text('#editStatus', saving ? 'saving…' : blocked ? 'check the file before retrying' :
      pending ? 'Add the new group or clear its name.' : missing ? (group ? 'enter a group name' : 'enter a username') :
      noMembers ? 'choose at least one member' : checking ? 'checking access…' :
      needsPassword ? (state.passwordIssue ? 'password changes unavailable' : password.value ? 'check the password' : 'enter a password') :
      unchanged ? 'no changes yet' : valid && !remove ? 'unsaved changes' : '');
  }

  function showAccount(access, data) {
    const person = {name: data.name, original: row?.name, memberships: [...picker.selected], access,
      grants: {...row?.grants, ...data.grants}};
    for (const [path, flags] of Object.entries(person.grants)) if (!flags) delete person.grants[path];
    preview.replaceChildren(accessList(state, person, row?.access));
    const paths = Object.keys(access);
    text('#previewInfo', count(paths.length, 'volume') + ' · ' + data.name);
    text('#previewHint', paths.length ? 'Open a volume to see the matching rules. @acct includes all signed-in users.' : '');
  }

  function showGroup(impact) {
    text('#previewInfo', impact.count ? 'Access changes for ' + count(impact.count, 'account') + '.' :
      'No changes to member access.');
    preview.replaceChildren(impactList(impact));
    text('#previewHint', !remove && !impact.count && dirty() ?
      'Membership or rules may change even when other rules give members the same access.' : '');
  }

  function fail(error, submitting = false) {
    blocked = error.status === 409 || (submitting && error.status >= 500);
    errorBox.textContent = (submitting && error.status >= 500 ?
      'Save could not be confirmed. Check the config before trying again. ' : '') + error.message;
    if (!submitting) {
      text('#previewInfo', 'Could not check this change.');
      valid = false;
      if (!blocked && error.status >= 500) {
        const retry = el('button', 'link', 'retry preview');
        retry.type = 'button';
        retry.onclick = checkAccess;
        preview.replaceChildren(retry);
      }
    }
    updateSave();
  }

  function checkAccess() {
    if (saving || blocked) return;
    stopCheck();
    errorBox.textContent = '';
    preview.replaceChildren();
    text('#previewHint', '');
    valid = false;
    if (!remove && (!username.value || !username.validity.valid || (group && !picker.selected.size))) {
      text('#previewInfo', group ? 'Choose a group name and members to see who gains or loses access.' :
        'Enter a username to see access, including any personal folders.');
      updateSave();
      return;
    }
    const data = payload();
    if (row && !remove && username.value === row.name && !picker.dirty() && !grants.size) {
      if (group) showGroup({count: 0, changes: []});
      else showAccount(row.access, data);
      valid = true;
      updateSave();
      return;
    }
    const controller = request = new AbortController();
    checking = true;
    text('#previewInfo', 'Checking access…');
    updateSave();
    timer = setTimeout(async () => {
      try {
        const result = await api('preview', data, controller);
        if (controller !== request) return;
        if (group) showGroup(result.impact);
        else if (remove) {
          text('#previewInfo', 'The account and its entries can be removed.');
          preview.replaceChildren(accessList(state, row));
        } else showAccount(result.access, data);
        valid = true;
      } catch (error) {
        if (request === controller) fail(error);
      } finally {
        if (request === controller) {
          request = null;
          checking = false;
          updateSave();
        }
      }
    }, remove ? 0 : 160);
  }

  function open(data, page, subject, deleting, filter) {
    state = data;
    row = subject;
    group = page === 'groups';
    remove = deleting;
    blocked = valid = false;
    prior = document.activeElement;
    scroll = window.scrollY;
    const noun = group ? 'group' : 'account';
    const label = row ? (group ? '@' : '') + row.name : '';
    text('#editTitle', remove ? 'delete ' + noun + ' ' + label + '?' : row ? 'edit ' + label : 'add ' + noun);
    text('#previewTitle', group ? 'changes to member access' : remove ? 'current access' : 'access after saving');
    save.value = remove ? 'delete ' + noun : row ? 'save changes' : 'create ' + noun;
    save.classList.toggle('danger', remove);
    $('#wrap').hidden = true;
    section.hidden = false;
    $('#remove').hidden = !remove;
    $('#identity').hidden = remove || !!(row && group);
    $('#membership').hidden = $('#permissions').hidden = remove;
    username.disabled = remove;
    $('#credential').hidden = group || remove;
    password.disabled = $('#generate').disabled = $('[data-reveal="password"]').disabled =
      group || remove || !!data.passwordIssue;
    $('#passwordMode').classList.toggle('error', !!state.passwordIssue);
    if (remove) {
      text('#deleteMessage', group ? 'Remove @' + row.name + ' and its rules from the config? All member accounts and files stay in place.' :
        'Remove ' + row.name + ' and their group and volume entries? Files and active Copyparty sessions stay in place.');
      text('#deleteImpact', group ? count(row.count, 'member') + ' · ' + count(row.volumes, 'volume') :
        count(row.memberships.length, 'group') + ' · ' + count(row.volumes, 'volume'));
    } else {
      text('#nameLabel', group ? 'group name' : 'username');
      username.readOnly = !!(row && (group || row.editorAdmin));
      username.value = row?.name || '';
      reveal($('[data-reveal="password"]'), false);
      picker = membershipPicker(state, group, row, filter, checkAccess);
      grants = permissions(state, group, row, checkAccess);
      hints();
    }
    checkAccess();
    window.addEventListener('beforeunload', beforeUnload);
    window.scrollTo(0, 0);
    const focus = remove ? $('.cancel') : username.readOnly ? $('#editTitle') : username;
    focus.focus({preventScroll: true});
  }

  username.oninput = () => { hints(); checkAccess(); };
  password.oninput = () => {
    text('#copyStatus', '');
    if (valid && !blocked) errorBox.textContent = '';
    hints();
    updateSave();
  };
  $('#generate').onclick = () => {
    const bytes = crypto.getRandomValues(new Uint8Array(18));
    password.value = btoa(String.fromCharCode(...bytes)).replaceAll('/', '_').replaceAll('+', '-');
    reveal($('[data-reveal="password"]'), true);
    password.oninput();
  };
  $('#copy').onclick = async () => {
    const value = password.value;
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      if (value === password.value) text('#copyStatus', 'Password copied.');
    } catch {
      if (value !== password.value) return;
      reveal($('[data-reveal="password"]'), true);
      password.select();
      text('#copyStatus', 'Copy the selected password using your keyboard.');
    }
  };
  $('.cancel').onclick = cancel;
  $('#reloadDraft').onclick = reload;
  $('#jumpPreview').onclick = () => {
    $('#previewPane').focus();
    $('#previewPane').scrollIntoView({block: 'start'});
  };
  for (const id of ['volumeSearch', 'memberSearch']) {
    $('#' + id).onkeydown = event => { if (event.key === 'Enter') event.preventDefault(); };
  }
  form.onsubmit = async event => {
    event.preventDefault();
    if (saving || save.disabled || !state) return;
    const data = payload();
    if (!group && !remove) data.password = password.value;
    busy(true);
    updateSave();
    errorBox.textContent = '';
    try {
      const result = await api('accounts', data);
      if (state) saved(result, data.action, data.name || data.original);
    } catch (error) {
      if (!state) return;
      busy(false);
      fail(error, true);
    }
  };
  return {open, close, canLeave, get opened() { return !section.hidden; }};
}
