import {$, button, collator, count, el, rights, text} from './ui.js';

export const validName = name => /^[\p{L}\p{N}_][\p{L}\p{N}_.@-]{0,62}$/u.test(name) && !name.startsWith('s_');
const sorted = set => [...set].sort(collator.compare);
const setKey = set => [...set].sort().join(',');

export function membershipPicker(state, group, row, filter, changed) {
  const box = $('#memberships'), search = $('#memberSearch'), only = $('#selectedOnly');
  const available = new Set(group ? state.accounts.map(user => user.name) : state.groups);
  const selected = new Set(group ? row?.members : row?.memberships);
  if (!group && !row && filter) selected.add(filter);
  const initial = setKey(selected);
  const fixed = new Set(group ? state.accounts
    .filter(user => !user.managed || user.fixed.includes(row?.name)).map(user => user.name) : row?.fixed);
  const noun = group ? 'member' : 'group';
  search.placeholder = group ? 'find an account' : 'find a group';
  search.setAttribute('aria-label', search.placeholder);
  $('#addMembership').hidden = group;
  text('#membersHint', group ? 'Choose who shares this group’s rules. Included entries are read only.' :
    'Group rules apply to all members. Every signed-in user also belongs to @acct.');

  function draw() {
    text('#membersTitle', (group ? 'members' : 'groups') + ' · ' + selected.size + ' selected');
    $('#memberFilters').hidden = available.size <= 8;
    const q = search.value.toLowerCase().trim().replace(/^@/, '');
    const matches = sorted(available).filter(name =>
      (!only.checked || selected.has(name)) && name.toLowerCase().includes(q));
    box.replaceChildren();
    if (!matches.length) {
      const message = !available.size ? (group ? 'No accounts yet.' : 'No groups yet. Add one below.') :
        only.checked ? 'No selected entries match.' : 'No matches.';
      box.append(el('p', 'hint', message));
    }
    let offset = 0;
    function more() {
      const frag = document.createDocumentFragment();
      for (const name of matches.slice(offset, offset + 80)) {
        const item = el('input');
        item.type = 'checkbox';
        item.checked = selected.has(name);
        item.disabled = fixed.has(name);
        item.value = name;
        const label = el('label', '', item, (group ? '' : '@') + name);
        if (item.disabled) label.append(el('small', '', ' (fixed)'));
        frag.append(label);
      }
      offset += 80;
      if (matches.length > offset) {
        const next = button('show more (' + (matches.length - offset) + ' left)', () => {
          next.remove();
          more();
          box.querySelectorAll('input')[offset - 80]?.focus();
        });
        frag.append(next);
      }
      box.append(frag);
    }
    more();
  }

  function add() {
    const field = $('#groupName');
    const name = field.value.trim().replace(/^@/, '');
    if (!validName(name) || name === 'acct') {
      field.setCustomValidity('Choose a group name starting with a letter, digit or underscore. The names acct and s_… are reserved.');
      field.reportValidity();
      return;
    }
    available.add(name);
    selected.add(name);
    search.value = field.value = '';
    only.checked = false;
    draw();
    changed();
    field.focus();
  }

  search.oninput = only.onchange = draw;
  box.onchange = ({target}) => {
    if (target.checked) selected.add(target.value);
    else selected.delete(target.value);
    if (only.checked) draw();
    else text('#membersTitle', (group ? 'members' : 'groups') + ' · ' + selected.size + ' selected');
    changed();
  };
  $('#groupName').oninput = event => {
    event.target.setCustomValidity('');
    changed();
  };
  $('#groupName').onkeydown = event => {
    if (event.key === 'Enter') { event.preventDefault(); add(); }
  };
  $('#newGroup').onclick = add;
  draw();
  return {
    selected,
    values: () => sorted(selected).filter(name => !fixed.has(name)),
    dirty: () => setKey(selected) !== initial || !!$('#groupName').value,
  };
}

const presets = [
  ['', 'no direct grant'],
  ['r', 'read'],
  ['w', 'upload only'],
  ['rw', 'read + upload'],
  ['rwmd', 'manage files (rwmd)'],
  ['custom', 'custom…'],
];
const canonical = flags => rights.map(([key]) => key).filter(key => flags.includes(key)).join('');

export function permissions(state, group, row, changed) {
  const container = $('#grants'), search = $('#volumeSearch'), fields = new Map();
  const changedGrants = new Map();
  const mounts = state.mounts.filter(v => v.editable);
  text('#permissionsTitle', group ? 'group permissions' : 'direct permissions');
  text('#permissionsHint', group ? 'Each rule applies to every member. Exclusions and other rules still apply.' :
    '“No direct grant” keeps access from groups and public rules.');
  const locked = state.mounts.length - mounts.length;
  text('#volumeHint', locked ? count(locked, 'read-only volume') + ' · templates and includes stay unchanged.' :
    !mounts.length ? 'No volumes defined in the config.' : '');
  $('#volumeFilter').hidden = mounts.length <= 8;
  container.replaceChildren();

  function lineFor(mount) {
    const path = mount.path;
    const initial = canonical(row?.grants[path] || '');
    let value = canonical(changedGrants.get(path) ?? initial);
    const label = el('code', '', path);
    const preset = el('select');
    preset.setAttribute('aria-label', path + ' permissions');
    for (const [key, title] of presets) preset.add(new Option(title, key));
    const custom = el('div', 'custom');
    custom.hidden = true;
    const expand = button('customize', () => toggle(custom.hidden));
    expand.setAttribute('aria-label', 'Customize ' + path);
    expand.setAttribute('aria-expanded', 'false');
    const line = el('div', 'grant', el('div', 'grantHead', label, preset, expand), custom);
    line.dataset.volume = path;
    const choices = el('div', 'rights');
    custom.append(choices);
    function fill() {
      if (choices.childElementCount) return;
      for (const [flag, title, explanation] of rights) {
        const input = el('input');
        input.type = 'checkbox';
        input.value = flag;
        input.checked = value.includes(flag);
        input.setAttribute('aria-label', path + ' ' + title);
        const control = el('label', '', input, title, ' ', el('code', '', flag));
        control.title = explanation;
        choices.append(control);
      }
      custom.append(el('p', 'hint', 'Read includes downloads. Volume admins can see uploader IPs and reload Copyparty. ConfUI login is separate.'));
    }
    function update(flags, notify) {
      value = canonical(flags);
      preset.value = presets.some(([key]) => key === value) ? value : 'custom';
      preset.options[preset.options.length - 1].text = preset.value === 'custom' ? 'custom (' + value + ')' : 'custom…';
      if (value === initial) changedGrants.delete(path);
      else changedGrants.set(path, value);
      line.classList.toggle('modified', value !== initial);
      if (notify) changed();
    }
    function toggle(open) {
      if (open) fill();
      custom.hidden = !open;
      expand.setAttribute('aria-expanded', String(open));
      expand.textContent = open ? 'hide options' : 'customize';
    }
    preset.onchange = () => {
      if (preset.value === 'custom') {
        toggle(true);
        update(value, false);
        choices.querySelector('input').focus();
        return;
      }
      update(preset.value, true);
      for (const input of choices.querySelectorAll('input')) input.checked = value.includes(input.value);
      toggle(false);
    };
    choices.onchange = () => update([...choices.querySelectorAll('input:checked')].map(c => c.value).join(''), true);
    update(value, false);
    if (preset.value === 'custom') toggle(true);
    return line;
  }

  function draw() {
    const query = search.value.trim().toLowerCase();
    const results = mounts.filter(v => v.path.toLowerCase().includes(query));
    container.replaceChildren();
    let offset = 0;
    function more() {
      for (const mount of results.slice(offset, offset + 40)) {
        if (!fields.has(mount.path)) fields.set(mount.path, lineFor(mount));
        container.append(fields.get(mount.path));
      }
      offset += 40;
      if (results.length > offset) {
        const next = button('show more volumes (' + (results.length - offset) + ' left)', () => {
          next.remove();
          more();
          container.querySelectorAll('select')[offset - 40]?.focus();
        });
        container.append(next);
      }
    }
    more();
    if (!results.length && mounts.length) container.append(el('p', 'hint', 'No matching volumes.'));
    $('#clearVolumes').hidden = !search.value;
  }
  search.oninput = draw;
  $('#clearVolumes').onclick = () => { search.value = ''; draw(); search.focus(); };
  draw();
  return changedGrants;
}
