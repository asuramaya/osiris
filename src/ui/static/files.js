// ── Files: one agent's files, drawn into any element it is given ──────────────────────────────────────────────────────
//   const files = filesMount(hostElement, job);   // draws, wires its own clicks and keys inside that element
//   files.open(path, line);                        // a path named in the chat: opens as a file, the named line in view
//   files.refresh();  files.destroy();
// Find a file, what changed where the agent works, all the files as a tree that opens in place; an opened file takes the
// element (a way back, line numbers, long lines scroll sideways) with the last few opened as small tabs, and a changed
// file has a switch  Change | File. It knows nothing of the details pane: the frame around it decides where it stands.
//
// What it asks of the server (paths are relative to the folder the agent works in; names are drawn as text):
//   GET /sessions/{job}/files            folder, branch, base, changed [{path,state,from,added,removed,by_this_agent}], more, hidden, reading
//   GET /sessions/{job}/files/find?q=    { found: [{path,name}], more }
//   GET /sessions/{job}/files/diff?path= { diffs: [{path,added,removed,hunks:[{old,new,lines:[' x','-x','+x']}]}], new_file, more, why }
//   GET /sessions/{job}/file?path=&files=1   a file or a folder (top: path=.)
const FILES = { by: {}, tabsMax: 5 };

function filesGet(path) {
  if (typeof netJson === 'function') return netJson(path);
  return fetch(path).then(function(r) { return r.json().then(function(d) { if (!r.ok) throw new Error((d && d.detail) || 'It could not be read.'); return d; }); });
}
const FILES_API = {
  base: function(job) { return '/sessions/' + encodeURIComponent(job); },
  changed: function(job) { return filesGet(FILES_API.base(job) + '/files'); },
  find: function(job, q) { return filesGet(FILES_API.base(job) + '/files/find?q=' + encodeURIComponent(q)); },
  diff: function(job, path) { return filesGet(FILES_API.base(job) + '/files/diff?path=' + encodeURIComponent(path)); },
  file: function(job, path, line, page) { return filesGet(FILES_API.base(job) + '/file?files=1&path=' + encodeURIComponent(path || '.') + (line ? '&line=' + line : '') + (page ? '&page=' + page : '')); },
};
function filesEsc(t) { return typeof homeText === 'function' ? homeText(t) : String(t).replace(/[&<>"']/g, function(c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }

// what is kept for one conversation while the page is open
function filesState(job) {
  return FILES.by[job] || (FILES.by[job] = { info: null, error: '', q: '', found: null, sel: 0, open: {}, dirs: {}, tabs: [], view: null, scroll: {}, polls: 0 });
}
function filesName(p) { return String(p).replace(/\/+$/, '').split('/').pop() || p; }
function filesDirOf(p) { var s = String(p).replace(/\/+$/, ''), i = s.lastIndexOf('/'); return i > 0 ? s.slice(0, i) : ''; }
function filesCode(text, name) {
  var lines = String(text).split('\n');
  if (typeof codeHtml === 'function') { try { var out = codeHtml(text, name); if (out && out.length === lines.length) return out; } catch (e) { /* plain */ } }
  return lines.map(filesEsc);
}

// ── Drawing ─────────────────────────────────────────────────────────────────
function filesRow(path, extra, mode, cls) {
  var dir = filesDirOf(path);
  return '<button type="button" class="fp-row' + (cls ? ' ' + cls : '') + '" data-fp-open="' + filesEsc(path) + '" data-fp-mode="' + mode + '" title="' + filesEsc(path) + '"><span class="fp-name">' + filesEsc(filesName(path)) + '</span>' + (dir ? '<span class="fp-dir">' + filesEsc(dir) + '</span>' : '') + (extra || '') + '</button>';
}
function filesChangedHtml(S) {
  if (S.error) return '<p class="home-quiet" role="status">' + filesEsc(S.error) + ' <button type="button" class="home-act" data-fp-retry>Try again</button></p>';
  var i = S.info; if (!i) return '<p class="home-quiet" role="status">Loading…</p>';
  if (i.folder === null) return '<p class="home-quiet">' + filesEsc(i.why || 'There is nothing to show here.') + '</p>';
  var rows = (i.changed || []).map(function(c) {
    var counts = (c.added ? '<span class="fp-add">+' + c.added + '</span>' : '') + (c.removed ? '<span class="fp-del">\u2212' + c.removed + '</span>' : '');
    var mark = c.state === 'new' ? '<span class="fp-mark">new</span>' : c.state === 'removed' ? '<span class="fp-mark gone">removed</span>' : c.state === 'renamed' ? '<span class="fp-mark" title="From ' + filesEsc(c.from || '') + '">renamed</span>' : '';
    return filesRow(c.path, '<span class="fp-count">' + mark + counts + '</span>', 'change', c.by_this_agent === false ? 'other' : '');
  }).join('');
  var why = i.git ? (rows ? '' : '<p class="home-quiet">Nothing differs from ' + filesEsc(i.base || 'where it started') + ', so the work is joined or not begun.</p>') : '<p class="home-quiet">This folder is not under git: only the files its own edits wrote are listed.</p>';
  var notes = (i.reading ? '<p class="home-quiet" role="status">Still finding out who changed what…</p>' : '') + (i.more ? '<p class="home-quiet">' + i.more + ' more are not shown.</p>' : '') + (i.hidden ? '<p class="home-quiet">' + i.hidden + ' not named: they may hold keys or passwords.</p>' : '');
  return rows + why + notes;
}
function filesTreeHtml(S, path, depth) {
  var d = S.dirs[path]; if (d === undefined || d === null) return '<p class="home-quiet fp-pad" style="padding-left:' + (8 + depth * 14) + 'px" role="status">Loading…</p>';
  if (d.error) return '<p class="home-quiet fp-pad" style="padding-left:' + (8 + depth * 14) + 'px">' + filesEsc(d.error) + '</p>';
  var base = path === '.' ? '' : path, out = (d.entries || []).map(function(e) {
    var full = (base ? base + '/' : '') + e.name;
    if (e.kind === 'folder') {
      var on = !!S.open[full];
      return '<button type="button" class="fp-row fp-folder" style="padding-left:' + (8 + depth * 14) + 'px" data-fp-folder="' + filesEsc(full) + '" aria-expanded="' + on + '"><span class="fp-caret" aria-hidden="true">' + (on ? '\u25BE' : '\u25B8') + '</span><span class="fp-name">' + filesEsc(e.name) + '</span></button>' + (on ? filesTreeHtml(S, full, depth + 1) : '');
    }
    return '<button type="button" class="fp-row fp-leaf" style="padding-left:' + (8 + depth * 14) + 'px" data-fp-open="' + filesEsc(full) + '" data-fp-mode="file" title="' + filesEsc(full) + '"><span class="fp-name">' + filesEsc(e.name) + '</span></button>';
  }).join('');
  return out + (d.more ? '<p class="home-quiet fp-pad" style="padding-left:' + (8 + depth * 14) + 'px">' + d.more + ' more are not shown.</p>' : '') + (d.hidden ? '<p class="home-quiet fp-pad" style="padding-left:' + (8 + depth * 14) + 'px">' + d.hidden + ' left out on purpose (keys and passwords).</p>' : '') || '<p class="home-quiet fp-pad" style="padding-left:' + (8 + depth * 14) + 'px">Empty.</p>';
}
function filesFindHtml(S) {
  if (!S.q.trim()) return '';
  if (!S.found) return '<p class="home-quiet" role="status">Looking…</p>';
  if (!S.found.found.length) return '<p class="home-quiet">No file by that name.</p>';
  return S.found.found.map(function(h, i) { return filesRow(h.path, '', 'file', i === S.sel ? 'sel' : '').replace('class="fp-row', 'role="option" aria-selected="' + (i === S.sel) + '" class="fp-row'); }).join('') + (S.found.more ? '<p class="home-quiet">' + S.found.more + ' more: type more of the name.</p>' : '');
}
function filesTabsHtml(S, current) {
  if (!S.tabs.length) return '';
  return '<div class="fp-tabs" role="tablist" aria-label="Opened files">' + S.tabs.map(function(p) {
    return '<span class="fp-tab' + (p === current ? ' on' : '') + '"><button type="button" role="tab" aria-selected="' + (p === current) + '" data-fp-open="' + filesEsc(p) + '" data-fp-mode="file" title="' + filesEsc(p) + '">' + filesEsc(filesName(p)) + '</button>' +
      '<button type="button" class="fp-x" data-fp-close="' + filesEsc(p) + '" aria-label="Close ' + filesEsc(filesName(p)) + '">\u00D7</button></span>';
  }).join('') + '</div>';
}
function filesDiffHtml(v) {
  var d = v.diff; if (v.diffError) return '<p class="home-result bad" role="alert">' + filesEsc(v.diffError) + '</p>';
  if (!d) return '<p class="home-quiet" role="status">Loading…</p>';
  var one = (d.diffs || []).find(function(x) { return x.path === v.path; }) || (d.diffs || [])[0];
  if (d.why) return '<p class="home-quiet">' + filesEsc(d.why) + '</p>';
  if (!one || !(one.hunks || []).length) return '<p class="home-quiet">There is no change to show.</p>';
  var html = one.hunks.map(function(h, hi) {
    var texts = h.lines.map(function(l) { return l.slice(1); }), coloured = filesCode(texts.join('\n'), v.path), o = h.old, n = h.new;
    return (hi ? '<div class="df-gap" aria-hidden="true">\u22EF</div>' : '') + h.lines.map(function(l, i) {
      var k = l.charAt(0), num = k === '-' ? o : n;
      if (k === '+') n++; else if (k === '-') o++; else { n++; o++; }
      return '<div class="df-line ' + (k === '+' ? 'add' : k === '-' ? 'del' : 'ctx') + '" data-n="' + num + '"><span class="df-sign" aria-hidden="true">' + (k === ' ' ? '' : k === '-' ? '\u2212' : '+') + '</span>' + coloured[i] + '</div>';
    }).join('');
  }).join('');
  return '<div class="df-code diff" tabindex="0" role="group" aria-label="The change">' + html + '</div>' + (d.new_file ? '<p class="home-quiet">This file is new.</p>' : '') + (d.more ? '<p class="home-quiet">' + d.more + ' more lines are not shown.</p>' : '');
}
function filesFileHtml(v) {
  var d = v.data;
  if (v.error) return '<p class="home-result bad" role="alert">' + filesEsc(v.error) + ' <button type="button" class="home-act" data-fp-retry-file>Try again</button></p>';
  if (!d) return '<p class="home-quiet" role="status">Loading…</p>';
  if (d.kind === 'missing') return '<p class="home-quiet">That is not there any more.</p>';
  if (d.kind === 'not_shown') return '<p class="home-quiet">' + filesEsc(d.why || 'It is not shown here.') + '</p>';
  if (d.kind === 'image') return '<button type="button" class="talk-img df-img" data-talk-img="' + filesEsc(d.image_url) + '" aria-label="Enlarge"><img src="' + filesEsc(d.image_url) + '" alt="' + filesEsc(filesName(v.path)) + '"></button>';
  if (d.kind === 'pdf') return '<p class="home-quiet">This is a PDF. It is saved to your computer, and you open it there. <a class="home-act" download href="' + filesEsc(d.download_url || '#') + '">Save it</a></p>';
  if (d.kind === 'folder') return '<p class="home-quiet">That is a folder.</p>';
  var pg = Number(d.page) || 0, pages = Number(d.pages) || 1, from = d.first_line != null ? d.first_line : (pg === 0 ? 1 : 0);
  var lines = filesCode(String(d.text || '').replace(/\n$/, ''), v.path);
  var pager = pages > 1 ? '<div class="dg-pager">' + (pg > 0 ? '<button type="button" class="dg-more" data-fp-page="' + (pg - 1) + '">Earlier part</button>' : '') + '<span class="home-quiet">Part ' + (pg + 1) + ' of ' + pages + '</span>' + (pg + 1 < pages ? '<button type="button" class="dg-more" data-fp-page="' + (pg + 1) + '">Next part</button>' : '') + '</div>' : '';
  return pager + '<div class="df-code' + (from ? '' : ' plain') + '" tabindex="0" role="group" aria-label="File text">' + lines.map(function(t, i) {
    var n = from ? from + i : 0; return '<div class="df-line' + (n && n === Number(v.line) ? ' hit' : '') + '"' + (n ? ' data-n="' + n + '"' : '') + '>' + t + '</div>';
  }).join('') + '</div>' + pager;
}
function filesIsChanged(S, path) { return !!(S.info && (S.info.changed || []).some(function(c) { return c.path === path; })); }
function filesViewHtml(S) {
  var v = S.view, changed = filesIsChanged(S, v.path), showChange = v.mode === 'change' && changed;
  var head = '<div class="fp-viewhead"><button type="button" class="dg-back" data-fp-back aria-label="Back to the files">\u2190</button><span class="dg-name" title="' + filesEsc(v.path) + '">' + filesEsc(filesName(v.path)) + '</span>' +
    (changed ? '<span class="fp-switch" role="group" aria-label="What to show"><button type="button" data-fp-mode-set="change" aria-pressed="' + showChange + '">Change</button><button type="button" data-fp-mode-set="file" aria-pressed="' + !showChange + '">File</button></span>' : '') + '</div>';
  var dir = filesDirOf(v.path);
  return '<div class="fp fp-view">' + filesTabsHtml(S, v.path) + head + (dir ? '<div class="fp-where">' + filesEsc(dir) + '</div>' : '') + (showChange ? filesDiffHtml(v) : filesFileHtml(v)) + '</div>';
}
function filesHtml(S) {
  if (S.view) return filesViewHtml(S);
  var finding = !!S.q.trim();
  return '<div class="fp' + (finding ? ' finding' : '') + '">' + filesTabsHtml(S, '') + '<div class="fp-find"><input id="fp-q" class="fp-q" type="search" autocomplete="off" spellcheck="false" placeholder="Find a file" aria-label="Find a file" aria-controls="fp-results" value="' + filesEsc(S.q) + '"></div>' +
    '<div id="fp-results" class="fp-list" role="listbox" aria-label="Files found">' + filesFindHtml(S) + '</div>' +
    '<section class="fp-sec"><h3 class="fp-h">Changed' + (S.info && S.info.branch ? ' <span class="fp-branch">on ' + filesEsc(S.info.branch) + '</span>' : '') + '</h3><div class="fp-list">' + filesChangedHtml(S) + '</div></section>' +
    '<section class="fp-sec"><h3 class="fp-h">All files</h3><div class="fp-list fp-tree">' + filesTreeHtml(S, '.', 0) + '</div></section></div>';
}

// ── Mounting ────────────────────────────────────────────────────────────────
function filesMount(host, job) {
  var S = filesState(job), timer = 0, findTimer = 0, dead = false, shown = '';
  function key() { return S.view ? S.view.path + '|' + S.view.mode : ''; }
  function paint() {
    if (dead) return;
    if (shown) S.scroll[shown] = host.scrollTop;
    var had = document.activeElement && host.contains(document.activeElement) ? document.activeElement : null;
    var focus = had ? (had.dataset.fpFolder ? '[data-fp-folder="' + CSS.escape(had.dataset.fpFolder) + '"]' : had.dataset.fpOpen ? '[data-fp-open="' + CSS.escape(had.dataset.fpOpen) + '"]' : had.id ? '#' + had.id : '') : '';
    host.innerHTML = filesHtml(S);
    shown = key();
    host.scrollTop = S.scroll[shown] || 0;
    if (focus) { var back = host.querySelector(focus); if (back) back.focus({ preventScroll: true }); }
    var hit = host.querySelector('.df-line.hit'); if (hit && hit.scrollIntoView && !S.scroll[shown]) hit.scrollIntoView({ block: 'center' });
  }
  async function load() {
    try { S.info = await FILES_API.changed(job); S.error = ''; }
    catch (e) { S.error = 'The changes could not be read.'; }
    if (S.info && S.info.reading && S.polls++ < 6) { clearTimeout(timer); timer = setTimeout(load, 2000); }
    paint();
  }
  async function dir(path) {
    if (S.dirs[path] && !S.dirs[path].error) return;
    S.dirs[path] = null;
    try { S.dirs[path] = await FILES_API.file(job, path); } catch (e) { S.dirs[path] = { error: 'It could not be read.' }; }
    paint();
  }
  async function readFile(v, page) {
    try { var d = await FILES_API.file(job, v.path, v.line, page); if (S.view !== v) return; v.data = d; v.error = ''; }
    catch (e) { if (S.view !== v) return; v.error = (e && e.message) || 'It could not be read.'; }
    paint();
  }
  async function readDiff(v) {
    try { var d = await FILES_API.diff(job, v.path); if (S.view !== v) return; v.diff = d; v.diffError = ''; }
    catch (e) { if (S.view !== v) return; v.diffError = (e && e.message) || 'The change could not be read.'; }
    paint();
  }
  function open(path, mode, line) {
    S.tabs = S.tabs.filter(function(p) { return p !== path; }); S.tabs.unshift(path); S.tabs = S.tabs.slice(0, FILES.tabsMax);
    var v = S.view = { path: path, mode: mode === 'change' && filesIsChanged(S, path) ? 'change' : 'file', line: Number(line) || 0, data: null, error: '', diff: null, diffError: '' };
    paint(); readFile(v); if (v.mode === 'change') readDiff(v);
  }
  function setMode(mode) {
    var v = S.view; if (!v) return; S.scroll[key()] = host.scrollTop; v.mode = mode;
    if (mode === 'change' && !v.diff && !v.diffError) readDiff(v);
    paint();
  }
  function find(q) {
    S.q = q; S.found = null; S.sel = 0; clearTimeout(findTimer);
    var pane = host.querySelector('.fp'); if (pane) pane.classList.toggle('finding', !!q.trim());
    paintFind(); if (!q.trim()) return;
    findTimer = setTimeout(async function() {
      try { var got = await FILES_API.find(job, q); if (S.q !== q) return; S.found = { found: (got && got.found) || [], more: (got && got.more) || 0 }; }
      catch (e) { if (S.q !== q) return; S.found = { found: [], more: 0 }; }
      paintFind();
    }, 150);
  }
  function paintFind() { var box = host.querySelector('#fp-results'); if (box) box.innerHTML = filesFindHtml(S); }
  function onClick(e) {
    var t = e.target.closest && e.target.closest('[data-fp-open], [data-fp-folder], [data-fp-close], [data-fp-mode-set], [data-fp-back], [data-fp-retry], [data-fp-retry-file], [data-fp-page]');
    if (!t || !host.contains(t)) return;
    var d = t.dataset;
    if (d.fpOpen) open(d.fpOpen, d.fpMode);
    else if (d.fpFolder) { S.open[d.fpFolder] = !S.open[d.fpFolder]; if (S.open[d.fpFolder]) dir(d.fpFolder); paint(); }
    else if (d.fpClose) { S.tabs = S.tabs.filter(function(p) { return p !== d.fpClose; }); if (S.view && S.view.path === d.fpClose) S.view = null; paint(); }
    else if (d.fpModeSet) setMode(d.fpModeSet);
    else if (t.hasAttribute('data-fp-back')) { S.scroll[key()] = host.scrollTop; S.view = null; paint(); }
    else if (t.hasAttribute('data-fp-retry')) { S.error = ''; S.info = null; paint(); load(); }
    else if (t.hasAttribute('data-fp-retry-file')) { var v = S.view; v.error = ''; paint(); readFile(v); }
    else if (d.fpPage != null) { var v2 = S.view; v2.data = null; paint(); readFile(v2, Number(d.fpPage)); }
  }
  function onInput(e) { if (e.target && e.target.id === 'fp-q' && host.contains(e.target)) find(e.target.value); }
  function onKey(e) {
    if (!e.target || e.target.id !== 'fp-q' || !host.contains(e.target)) return;
    var n = S.found ? S.found.found.length : 0;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { if (!n) return; e.preventDefault(); S.sel = (S.sel + (e.key === 'ArrowDown' ? 1 : n - 1)) % n; paintFind(); var s = host.querySelector('#fp-results .sel'); if (s && s.scrollIntoView) s.scrollIntoView({ block: 'nearest' }); }
    else if (e.key === 'Enter') { var h = n ? S.found.found[S.sel] : null; if (h) { e.preventDefault(); open(h.path, 'file'); } }
    else if (e.key === 'Escape' && S.q) { e.preventDefault(); e.stopPropagation(); e.target.value = ''; find(''); }
  }
  host.addEventListener('click', onClick); host.addEventListener('input', onInput); host.addEventListener('keydown', onKey);
  paint(); load(); dir('.');
  return {
    open: function(path, line) { open(path, 'file', line); },
    refresh: function() { S.info = null; S.dirs = {}; paint(); load(); dir('.'); },
    destroy: function() { dead = true; clearTimeout(timer); clearTimeout(findTimer); host.removeEventListener('click', onClick); host.removeEventListener('input', onInput); host.removeEventListener('keydown', onKey); },
  };
}
if (typeof module !== 'undefined' && module.exports) module.exports = { FILES, filesMount, filesHtml, filesState };
