'use strict';

// Match browser.js settheme() before the first paint, including the two
// separate classes that Copyparty uses for the palette and light/dark mode.
(() => {
  const names = ['classic dark', 'classic light', 'pm-monokai', 'flat light', 'vice',
    'hotdog stand', 'hacker', 'hi-con', 'phi95 dark', 'phi95'];
  const classes = names.map((_, index) => {
    const c = 'abcde'[Math.floor(index / 2)], l = index % 2 ? 'y' : 'z';
    return c + l + ' ' + c + ' ' + l;
  });
  const root = document.documentElement;
  const fallback = Number(root.dataset.theme);
  let picker;
  function apply(index, save) {
    if (!classes[index]) index = fallback;
    root.className = classes[index];
    if (picker) picker.value = index;
    if (save) {
      try { localStorage.cpp_thm = root.className; } catch { /* Storage disabled. */ }
    }
  }

  // Accept the same ?theme=N override as the Copyparty file browser.
  const url = new URL(location.href);
  const theme = url.searchParams.get('theme');
  if (/^[0-9]$/.test(theme)) {
    apply(Number(theme), true);
    url.searchParams.delete('theme');
    history.replaceState(null, '', url);
  } else {
    let stored;
    try { stored = localStorage.cpp_thm; } catch { /* Use the server default. */ }
    apply(classes.indexOf(stored));
  }
  document.addEventListener('DOMContentLoaded', () => {
    picker = document.getElementById('themes');
    names.forEach((name, i) => picker.add(new Option(i + ' ┃ ' + name, i)));
    picker.value = classes.indexOf(root.className);
    picker.onchange = () => apply(picker.selectedIndex, true);
  });
  window.addEventListener('storage', e => {
    if (e.key === 'cpp_thm') apply(classes.indexOf(e.newValue));
  });
})();
