// Usernames, paths and rules are untrusted text. Keep them out of HTML and selectors.
export const $ = selector => document.querySelector(selector);
export const text = (selector, value) => { $(selector).textContent = value; };
export const count = (n, noun) => n + ' ' + noun + (n === 1 ? '' : 's');
export const collator = new Intl.Collator(undefined, {numeric: true, sensitivity: 'base'});

export function el(tag, cls = '', ...items) {
  const node = document.createElement(tag);
  node.className = cls;
  node.append(...items);
  return node;
}

export function button(label, action, title) {
  const node = el('button', 'link', label);
  node.type = 'button';
  node.onclick = action;
  if (title) node.title = title;
  return node;
}

export function reveal(node, show) {
  const input = $('#' + node.dataset.reveal);
  input.type = show ? 'text' : 'password';
  node.title = show ? 'Hide password' : 'Show password';
  node.setAttribute('aria-label', node.title);
  node.textContent = show ? 'hide' : 'show';
}

export const rights = [
  ['r', 'read', 'List folders and download files'],
  ['w', 'upload', 'Upload files. Read access is needed to list them.'],
  ['m', 'move', 'Move or rename files and folders. Upload access is needed at the destination.'],
  ['d', 'delete', 'Permanently delete files and folders'],
  ['g', 'download', 'Download by link without listing folders'],
  ['G', 'own file keys', 'Download and view file keys for your own uploads'],
  ['h', 'serve HTML', 'Download and serve index.html from folders'],
  ['.', 'dotfiles', 'Show hidden dotfiles in listings'],
  ['a', 'volume admin', 'See uploader IPs and reload Copyparty. ConfUI login is separate.'],
];

export function describe(flags) {
  if (!flags) return 'no access';
  flags = flags.replaceAll('A', 'rwmda.');
  return rights.filter(([key]) => flags.includes(key) && !(key === 'g' && flags.includes('r')))
    .map(([, label]) => label).join(', ');
}

export function prepare(data) {
  // Index once per revision instead of repeatedly scanning all users for each group/filter.
  data.byGroup = new Map(data.groupInfo.map(row => [row.name, {...row, members: [], rules: []}]));
  data.byPath = new Map();
  data.exclusions = new Map();
  data.templates = [];
  for (const row of data.accounts) {
    row.memberships = [...new Set([...row.groups, ...row.fixed])].sort(collator.compare);
    row.groupText = row.memberships.map(g => '@' + g).join(', ');
    row.search = (row.name + ' ' + row.groupText).toLowerCase();
    row.volumes = Object.keys(row.access).length;
    for (const g of row.memberships) data.byGroup.get(g).members.push(row.name);
  }
  for (const mount of data.mounts) {
    mount.template = mount.path.includes('${u}');
    mount.sourceType = mount.template ? 'per user' : mount.editable ? 'main config' : 'included file';
    mount.parsed = mount.rules.map(raw => {
      const [flags, list] = raw.split(':');
      const targets = (list.trim() || '*').split(',').map(t => t.trim());
      for (const target of targets) {
        if (target.startsWith('-') && !mount.template) {
          const key = target.slice(1);
          if (!data.exclusions.has(key)) data.exclusions.set(key, new Set());
          data.exclusions.get(key).add(mount.path);
        }
        const group = data.byGroup.get(target.replace(/^-?@/, ''));
        if (group && /^-?@/.test(target)) {
          group.rules.push({path: mount.path, flags, exclude: target.startsWith('-')});
        }
      }
      return {flags, targets};
    });
    mount.count = mount.rules.length;
    mount.search = [mount.path, mount.source, ...mount.rules].join(' ').toLowerCase();
    if (mount.template) {
      data.templates.push(mount);
      for (const account of data.accounts) data.byPath.set(mount.path.replaceAll('${u}', account.name), mount);
    } else data.byPath.set(mount.path, mount);
  }
  for (const group of data.byGroup.values()) {
    group.memberText = group.members.join(', ');
    group.search = ('@' + group.name + ' ' + group.memberText).toLowerCase();
    group.count = group.members.length;
    group.volumes = new Set(group.rules.map(rule => rule.path)).size;
  }
  return data;
}

export function audience(target) {
  if (target === '*') return 'everyone, including guests';
  if (target === '@acct') return 'all signed-in users';
  if (target === '${u}') return 'the folder owner';
  return target;
}

function matchingRules(state, path, row) {
  const volume = state.byPath.get(path) || state.templates.find(v => v.path.replaceAll('${u}', row.name) === path);
  if (!volume) return [];
  const sources = new Map([['*', 'public'], ['@acct', '@acct']]);
  if (volume.template && volume.path.replaceAll('${u}', row.name) === path) sources.set('${u}', 'own folder');
  for (const group of row.memberships) sources.set('@' + group, '@' + group);
  sources.set(row.original || row.name, 'direct');
  const matches = [];
  for (const {flags, targets} of volume.parsed) {
    for (const token of targets) {
      const exclude = token.startsWith('-');
      const target = token.replace(/^-/, '');
      const source = sources.get(target);
      if (!source || (volume.editable && source === 'direct' && !exclude)) continue;
      matches.push({source, flags, exclude});
    }
  }
  const grant = row.grants[path];
  if (volume.editable && grant) matches.push({source: 'direct', flags: grant, exclude: false});
  return matches;
}

// The server supplies the effective rights. Matching rules explain those results,
// including grants that an explicit exclusion prevents from taking effect.
export function accessList(state, row, before) {
  const list = el('div', 'accessList');
  const paths = new Set([...Object.keys(row.access), ...Object.keys(before || {}), ...Object.keys(row.grants)]);
  for (const key of ['@acct', row.original || row.name, ...row.memberships.map(g => '@' + g)]) {
    for (const path of state.exclusions.get(key) || []) paths.add(path);
  }
  const changed = path => before && before[path] !== row.access[path];
  const sorted = [...paths].sort((a, b) => Number(!!changed(b)) - Number(!!changed(a)) || collator.compare(a, b));
  if (!sorted.length) list.append(el('p', 'hint', 'No volume access from the current rules.'));
  for (const path of sorted) {
    const flags = row.access[path];
    const rules = matchingRules(state, path, row);
    const people = [...new Set(rules.filter(r => !r.exclude).map(r => r.source))];
    const summary = el('summary', '', el('code', '', path), '  ', describe(flags));
    if (changed(path)) {
      summary.append(el('small', 'difference', before[path] ? 'was ' + describe(before[path]) : 'new access'));
    }
    if (people.length && flags) summary.append(el('small', 'via', 'via ' + people.join(' · ')));
    if (rules.some(r => r.exclude)) summary.append(el('small', 'difference', 'exclusions apply'));
    const detail = el('details', 'accessRow', summary);
    if (flags) detail.append(el('p', '', 'effective permissions ', el('code', '', flags)));
    for (const rule of rules) {
      const who = rule.source === '@acct' ? '@acct (all signed-in users)' :
        rule.source === 'public' ? 'public (includes guests)' : rule.source;
      detail.append(el('p', '', (rule.exclude ? 'excluded for ' : '') + who + ' · ' +
        describe(rule.flags) + ' ', el('code', '', rule.flags)));
    }
    list.append(detail);
  }
  return list;
}
