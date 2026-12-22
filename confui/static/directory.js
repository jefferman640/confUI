import {$, accessList, audience, button, collator, count, describe, el, text} from './ui.js';

const pageSize = 50;
const columns = {
  accounts: [['username', 'name'], ['groups', 'groupText'], ['volumes', 'volumes'], ['actions']],
  groups: [['group', 'name'], ['accounts', 'memberText'], ['members', 'count'], ['volumes', 'volumes'], ['actions']],
  volumes: [['volume', 'path'], ['folder on disk', 'source'], ['rules', 'count'], ['defined in', 'sourceType']],
  activity: [['time', 'time'], ['account or group', 'name'], ['action', 'action'], ['changes', 'changes']],
};

function activity(event) {
  const members = names => names.map(s => event.kind === 'group' ? s : '@' + s).join(', ');
  const changes = [
    event.by && 'by ' + event.by,
    event.original && 'renamed from ' + event.original,
    event.reset && 'password reset',
    event.added?.length && 'added ' + members(event.added),
    event.removed?.length && 'removed ' + members(event.removed),
    event.volumes?.length && 'permissions on ' + event.volumes.join(', '),
  ].filter(Boolean).join(' · ');
  const name = (event.kind === 'group' ? '@' : '') + event.name;
  return {...event, changes, name, search: [event.action, name, changes].join(' ').toLowerCase()};
}

function actions(row, onEdit) {
  if (!row.managed) return el('small', '', 'read only');
  const controls = el('div', 'actions');
  function action(label, remove) {
    const node = button(label, () => onEdit(row, remove));
    node.setAttribute('aria-label', label + ' ' + row.name);
    controls.append(node);
  }
  action('edit', false);
  if (!row.editorAdmin && !row.included) action('delete', true);
  return controls;
}

function groupDetails(row, filter) {
  const box = el('div', '', el('strong', '', '@' + row.name + ' rules'));
  if (!row.rules.length) box.append(el('p', '', 'This group has no volume rules yet.'));
  for (const {path, flags, exclude} of row.rules) {
    box.append(el('p', '', el('code', '', path), exclude ? ' excludes ' : ' grants ', describe(flags)));
  }
  box.append(button('show ' + count(row.count, 'member') + ' in accounts', () => filter(row.name)));
  return box;
}

function mountDetails(row) {
  const box = el('div', '', el('strong', '', 'access rules for ' + row.path));
  if (row.template) box.append(el('p', '', 'Copyparty replaces ${u} with each username.'));
  if (!row.count) box.append(el('p', '', 'No access rules here.'));
  for (const [index, {flags, targets}] of row.parsed.entries()) {
    const rule = el('p', 'rule', el('code', '', row.rules[index]), ' · ', describe(flags));
    const included = targets.filter(t => !t.startsWith('-')).map(audience);
    const excluded = targets.filter(t => t.startsWith('-')).map(t => audience(t.slice(1)));
    if (included.length) rule.append(' for ' + included.join(', '));
    if (excluded.length) rule.append(' · excludes ' + excluded.join(', '));
    box.append(rule);
  }
  return box;
}

export function createDirectory({edit, navigate}) {
  let state, page, filters = {}, rows, active, index;
  const search = $('#search'), group = $('#groupFilter'), sort = $('#sort');
  const body = $('#files tbody'), head = $('#files thead tr');
  const id = row => page === 'volumes' ? row.path : row.name;
  const current = () => filters[page];

  function filterByGroup(name) {
    filters.accounts = {query: '', group: name, offset: 0, key: '', direction: 1};
    navigate('accounts');
    search.focus();
  }

  function toggle(row, trigger) {
    const selected = current().open === id(row);
    const old = body.querySelector('tr.sel');
    if (old) {
      old.classList.remove('sel');
      old.querySelector('.name').setAttribute('aria-expanded', 'false');
    }
    $('#details')?.remove();
    current().open = selected ? null : id(row);
    if (selected) return;
    const tr = trigger.closest('tr');
    tr.classList.add('sel');
    trigger.setAttribute('aria-expanded', 'true');
    const detail = page === 'groups' ? groupDetails(row, filterByGroup) :
      page === 'volumes' ? mountDetails(row) : accessList(state, row);
    const cell = el('td', 'expanded', detail);
    cell.colSpan = columns[page].length;
    const line = el('tr', 'details', cell);
    line.id = 'details';
    tr.after(line);
  }

  function nameCell(row) {
    const label = (page === 'groups' ? '@' : '') + id(row);
    const name = button(label, () => toggle(row, name), 'Show access rules for ' + label);
    name.classList.add('name');
    name.setAttribute('aria-expanded', 'false');
    const box = el('div', 'identity', name);
    if (row.editorAdmin) box.append(el('small', '', row.name === state.signedInAs ? 'you · admin' : 'ConfUI admin'));
    if (!row.managed && page !== 'volumes') box.append(el('small', '', 'included file'));
    return box;
  }

  function cells(row) {
    if (page === 'accounts') {
      const links = el('div', 'groupLinks');
      if (!row.memberships.length) links.append('—');
      for (const g of row.memberships) {
        links.append(button('@' + g, () => filterByGroup(g), 'Show accounts in @' + g));
      }
      return [nameCell(row), links, row.volumes, actions(row, edit)];
    }
    if (page === 'groups') {
      const members = row.members.slice(0, 6).join(', ') + (row.count > 6 ? ' …' : '');
      const names = button(members, () => filterByGroup(row.name), 'Filter accounts by @' + row.name);
      names.classList.add('members');
      return [nameCell(row), names, row.count, row.volumes, actions(row, edit)];
    }
    if (page === 'volumes') return [nameCell(row), el('code', '', row.source), row.count, row.sourceType];
    return [new Date(row.time).toLocaleString(), row.name, row.action, row.changes || '—'];
  }

  function pager(target) {
    target.replaceChildren();
    if (active.length <= pageSize) return;
    const move = delta => {
      current().offset += delta;
      current().open = null;
      draw();
      $('#directoryInfo').scrollIntoView({block: 'nearest'});
      $('#pager button:enabled')?.focus({preventScroll: true});
    };
    const prev = button('‹ previous', () => move(-pageSize));
    const next = button('next ›', () => move(pageSize));
    prev.disabled = index === 0;
    next.disabled = index + pageSize >= active.length;
    target.append(prev, next);
  }

  function setSort(key, direction) {
    Object.assign(current(), {key, direction, offset: 0});
    draw();
  }

  function draw() {
    if (!state) return;
    const f = current(), query = f.query.trim().toLowerCase();
    active = rows.filter(row => row.search.includes(query) && (!f.group || row.memberships.includes(f.group)));
    if (f.key) {
      active.sort((a, b) => f.direction * collator.compare(a[f.key], b[f.key]));
    }
    index = f.offset = Math.min(f.offset, Math.floor(Math.max(0, active.length - 1) / pageSize) * pageSize);
    const end = Math.min(index + pageSize, active.length);
    const range = active.length > pageSize ? (index + 1) + '–' + end + ' of ' : '';
    text('#result', range + active.length + (active.length === rows.length ? '' : ' of ' + rows.length) +
      ' ' + (page === 'activity' ? 'edits' : page));
    $('#clear').hidden = !(f.query || f.group);
    pager($('#pager'));
    pager($('#bottomPager'));

    const headers = columns[page];
    head.replaceChildren();
    sort.replaceChildren(new Option('sort by…', ''));
    for (const [label, key] of headers) {
      const th = el('th');
      th.scope = 'col';
      if (key) {
        const trigger = button(label, () => {
          setSort(key, f.key === key ? -f.direction : 1);
          head.querySelector('[aria-sort] button').focus();
        });
        sort.add(new Option(label + ' ↑', key + ':1'));
        sort.add(new Option(label + ' ↓', key + ':-1'));
        if (f.key === key) {
          th.className = f.direction > 0 ? 's0' : 's0r';
          th.setAttribute('aria-sort', f.direction > 0 ? 'ascending' : 'descending');
        }
        th.append(trigger);
      } else th.textContent = label;
      head.append(th);
    }
    sort.value = f.key ? f.key + ':' + f.direction : '';
    const fragment = document.createDocumentFragment();
    let expand;
    if (!active.length) {
      const empty = {accounts: 'No accounts yet. Add the first account above.',
        groups: 'No groups yet. Create one to share permissions across accounts.',
        volumes: 'No volume sections in the config.', activity: 'No edits saved in this run.'};
      const cell = el('td', 'empty', rows.length ? 'No matches. ' : empty[page]);
      if (rows.length) cell.append(button('clear filters', clear));
      cell.colSpan = headers.length;
      fragment.append(el('tr', '', cell));
    }
    for (const row of active.slice(index, end)) {
      const tr = el('tr', 'item');
      cells(row).forEach((value, n) => {
        const td = el('td', '', value);
        td.dataset.label = value === 1 ? headers[n][0].replace(/s$/, '') : headers[n][0];
        tr.append(td);
      });
      if (page !== 'activity' && id(row) === f.open) expand = [row, tr.querySelector('.name')];
      fragment.append(tr);
    }
    body.replaceChildren(fragment);
    f.open = null;
    if (expand) toggle(...expand);
  }

  function show(data, next, focusName) {
    state = data;
    page = next;
    filters[page] ||= {query: '', group: '', offset: 0, key: '', direction: 1};
    const f = current();
    if (!state.byGroup.has(f.group)) f.group = '';
    const accounts = page === 'accounts', groups = page === 'groups';
    rows = accounts ? state.accounts : groups ? [...state.byGroup.values()] :
      page === 'volumes' ? state.mounts : state.activity.map(activity);
    const hints = {
      accounts: 'Select a username to see access by volume.',
      groups: 'Members share the permissions of their groups. Select a group to see its rules.',
      volumes: 'Select a volume for its rules. Edit permissions in accounts or groups.',
      activity: 'Last 100 saves in this run. Times are local.',
    };
    text('#pageHint', hints[page]);
    $('#add').hidden = !(accounts || groups);
    $('#add').disabled = groups && !state.accounts.some(r => r.managed);
    $('#add').textContent = groups ? '+ add group' : '+ add account';
    if ($('#add').disabled) text('#pageHint', 'Add an account in the main config before creating a group.');
    group.hidden = !accounts || !state.groups.length;
    group.replaceChildren(new Option('all groups', ''), ...state.groups.map(g => new Option('@' + g, g)));
    group.value = f.group;
    search.value = f.query;
    search.placeholder = accounts ? 'search usernames or groups' : groups ? 'search groups or members' :
      page === 'volumes' ? 'search volumes, folders or rules' : 'search changes';
    search.setAttribute('aria-label', 'Search ' + page);
    $('#files').dataset.page = page;
    draw();
    if (focusName) {
      const pos = active.findIndex(r => id(r) === focusName);
      if (pos >= 0) {
        if (pos < index || pos >= index + pageSize) {
          f.offset = Math.floor(pos / pageSize) * pageSize;
          draw();
        }
        body.querySelectorAll('tr.item .name')[pos - index]?.focus();
      } else search.focus();
    }
  }

  function clear() {
    search.value = group.value = '';
    update();
    search.focus();
  }

  function update() {
    if (!state) return;
    Object.assign(current(), {query: search.value, group: group.value, offset: 0});
    draw();
  }

  function reset() {
    state = page = rows = active = null;
    filters = {};
    for (const tag of [body, head, group, sort, $('#pager'), $('#bottomPager')]) tag.replaceChildren();
    search.value = '';
    text('#result', '');
    text('#pageHint', '');
    $('#add').disabled = true;
  }

  function escape() {
    if (!state) return;
    const open = body.querySelector('tr.sel .name');
    if (open) { open.click(); open.focus(); }
    else if (search.value || group.value) clear();
    else search.blur();
  }

  $('#add').onclick = () => edit(null, false, group.value);
  $('#clear').onclick = clear;
  search.oninput = group.onchange = update;
  sort.onchange = () => {
    const [key, direction] = sort.value.split(':');
    setSort(key, Number(direction) || 1);
  };
  return {show, reset, escape};
}
