// ── Files: a small explorer of one agent's files, and the file that is open ──────────────────────────────────────────
//   const files = filesMount(hostElement, job);   // the list: a search field, the folder tree, and what changed under it
//   files.refresh();  files.destroy();             // read again (nothing moves), take it away
//   fileOpen(job, path, { line, mode, own, from }) // a file in the middle, over the chat, which stays as it was
//   fileClose();                                   // the chat again; the file keeps its tab
//   filesTabs(job), fileCloseTab(job, key)         // the opened files, last opened last, for the row of tabs under the name
// Under the tree stand the changes that are not committed, then the last commits, each opening to its files.
// Both lists have rows of one height and draw only the rows in view, so a folder of thousands stays quick and nothing
// jumps when it is read again. A file is opened from the list (own: read from the folder the agent works in) or by a
// path named in the chat (not own: the server decides by what was said). The frame around decides where the list stands.
//
// What it asks of the server (paths are relative to the folder the agent works in; names are drawn as text):
//   GET /sessions/{job}/files            folder, name, branch, base, changed [{path,state,from,added,removed,by_this_agent}], more, hidden, reading; open [the same, not committed yet], open_more, open_hidden
//   GET /sessions/{job}/files/find?q=    { found: [{path,name}], more }
//   GET /sessions/{job}/files/commits?skip=      { commits: [{id,title,who,when}], more }, newest first; who is whole, or empty
//   GET /sessions/{job}/files/commits/{id}       { changed: [as above], more, hidden }
//   GET /sessions/{job}/files/diff?path=&commit= (now: not committed yet) { diffs: [{path,added,removed,hunks:[{old,new,lines:[' x','-x','+x']}]}], new_file, more, why }
//   GET /sessions/{job}/file?path=&files=1   a file or a folder (top: path=.); without files=1, a path from the chat
const FILES = { by: {}, tabsMax: 8, open: null, mounted: null };   // open: the job whose file is in the middle
const FILES_KEPT = 'osiris.files';                                  // how the two parts are divided, in this browser
const FILES_LETTER = { changed: ['M', 'changed'], new: ['A', 'new'], removed: ['D', 'removed'], renamed: ['R', 'renamed'] };

function filesGet(path) {
  if (typeof netJson === 'function') return netJson(path);
  return fetch(path).then(function(r) { return r.json().then(function(d) { if (!r.ok) throw new Error((d && d.detail) || 'It could not be read.'); return d; }); });
}
const FILES_API = {
  base: function(job) { return '/sessions/' + encodeURIComponent(job); },
  changed: function(job) { return filesGet(FILES_API.base(job) + '/files'); },
  find: function(job, q) { return filesGet(FILES_API.base(job) + '/files/find?q=' + encodeURIComponent(q)); },
  diff: function(job, path, commit) { return filesGet(FILES_API.base(job) + '/files/diff?path=' + encodeURIComponent(path) + '&commit=' + encodeURIComponent(commit || 'now')); },
  commits: function(job, skip) { return filesGet(FILES_API.base(job) + '/files/commits' + (skip ? '?skip=' + skip : '')); },
  commit: function(job, id) { return filesGet(FILES_API.base(job) + '/files/commits/' + encodeURIComponent(id)); },
  file: function(job, path, line, page, said) { return filesGet(FILES_API.base(job) + '/file?' + (said ? '' : 'files=1&') + 'path=' + encodeURIComponent(path || '.') + (line ? '&line=' + line : '') + (page ? '&page=' + page : '')); },
};
function filesEsc(t) { return typeof homeText === 'function' ? homeText(t) : String(t).replace(/[&<>"']/g, function(c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }

// what is kept for one conversation while the page is open
function filesState(job) {
  return FILES.by[job] || (FILES.by[job] = { info: null, error: '', q: '', found: null, open: {}, dirs: {}, commits: null, commit: {}, unfolded: {}, at: { tree: '', changes: '' }, top: { tree: 0, changes: 0 }, tabs: [], view: null, polls: 0 });
}
function filesName(p) { return String(p).replace(/\/+$/, '').split('/').pop() || p; }
function filesDirOf(p) { var s = String(p).replace(/\/+$/, ''), i = s.lastIndexOf('/'); return i > 0 ? s.slice(0, i) : ''; }
function filesCode(text, name) {
  var lines = String(text).split('\n');
  if (typeof codeHtml === 'function') { try { var out = codeHtml(text, name); if (out && out.length === lines.length) return out; } catch (e) { /* plain */ } }
  return lines.map(filesEsc);
}
const FILES_ARROW = '<svg width="8" height="8" viewBox="0 0 8 8"><path d="M2 .8 6 4 2 7.2" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>';
function filesPhone() { return typeof matchMedia === 'function' && matchMedia('(max-width: 720px)').matches; }
function filesKept(set) {
  var kept = { share: 0.62, tree: true, changes: true };
  try { Object.assign(kept, JSON.parse(localStorage.getItem(FILES_KEPT) || '{}')); if (set) localStorage.setItem(FILES_KEPT, JSON.stringify(Object.assign(kept, set))); } catch (e) { Object.assign(kept, set || {}); }
  kept.share = Math.max(0.15, Math.min(0.85, Number(kept.share) || 0.62)); return kept;
}

// ── What the two lists hold: plain rows, in order ───────────────────────────
// folders that programs fill for themselves (caches, installed packages, what was sent in the chat): left out until asked for
const FILES_QUIET = /^(__pycache__|node_modules|bower_components|\.?venv|\.tox|\.nox|\.eggs|.+\.egg-info|\.ipynb_checkpoints|\.gradle|\.next|\.nuxt|\.turbo|\.hypothesis|\.osiris-pasted|\.([\w-]+[-_])?cache)$/;
function filesQuiet(e) { return e.kind === 'folder' && FILES_QUIET.test(e.name); }
function filesSorted(entries) {   // folders first, then by name, as a person counts (2 before 10); a folder's leading dot does not count
  var as = function(e) { return e.kind === 'folder' ? e.name.replace(/^\.+/, '') : e.name; };
  return (entries || []).filter(function(e) { return e.name !== '.git'; }).sort(function(a, b) { return (b.kind === 'folder') - (a.kind === 'folder') || as(a).localeCompare(as(b), undefined, { numeric: true, sensitivity: 'base' }); });
}
// what is not committed yet (a server that does not say so gives everything that differs from main)
function filesOpen(S) { var i = S.info || {}; return i.open || i.changed || []; }
// the letter of every changed file, and the folders that hold one
function filesMarks(S) {
  if (S.marksOf === S.info && S.marks) return S.marks;
  var m = { file: {}, folder: {} };
  filesOpen(S).forEach(function(c) { m.file[c.path] = FILES_LETTER[c.state] || FILES_LETTER.changed; for (var d = filesDirOf(c.path); d; d = filesDirOf(d)) m.folder[d] = true; });
  S.marks = m; S.marksOf = S.info; return m;
}
function filesTreeRows(S) {
  var out = [], marks = filesMarks(S), quiet = 0;
  if (S.q.trim()) {
    if (!S.found) return [{ kind: 'note', text: 'Looking…' }];
    out = S.found.found.map(function(h) { return { kind: 'file', path: h.path, name: filesName(h.path), dir: filesDirOf(h.path), depth: 0, mark: marks.file[h.path] }; });
    if (S.found.error) out.push({ kind: 'note', text: 'The search did not answer. Type again.' });
    else if (!out.length) out.push({ kind: 'note', text: 'No file by that name.' });
    if (S.found.more) out.push({ kind: 'note', text: S.found.more + ' more: type more of the name.' });
    return out;
  }
  (function walk(path, depth) {
    var d = S.dirs[path], base = path === '.' ? '' : path + '/';
    if (!d) { out.push({ kind: 'note', depth: depth, text: 'Loading…' }); return; }
    if (d.error) { out.push({ kind: 'note', depth: depth, text: d.error, again: path }); return; }
    d.sorted = d.sorted || filesSorted(d.entries);
    d.sorted.forEach(function(e) {
      if (filesQuiet(e)) { quiet++; if (!S.all) return; }
      var full = base + e.name, folder = e.kind === 'folder', on = folder && !!S.open[full];
      out.push({ kind: folder ? 'folder' : 'file', path: full, name: e.name, depth: depth, open: on, mark: folder ? null : marks.file[full], holds: folder && !!marks.folder[full] });
      if (on) walk(full, depth + 1);
    });
    if (d.more) out.push({ kind: 'note', depth: depth, text: 'More are here than can be listed: search by name.' });
    if (d.hidden) out.push({ kind: 'note', depth: depth, text: d.hidden + ' left out on purpose (keys and passwords).' });
    if (!d.sorted.length && !d.hidden && !d.more) out.push({ kind: 'note', depth: depth, text: 'Empty.' });
  })('.', 0);
  if (quiet) out.push({ kind: 'quiet', key: ':quiet', name: (S.all ? 'Hide ' : 'Show ') + quiet + ' hidden', depth: 0 });
  return out;
}
function filesChangedRow(c, i) { return { kind: 'file', path: c.path, key: c.path, name: filesName(c.path), dir: filesDirOf(c.path), depth: 0, mark: FILES_LETTER[c.state] || FILES_LETTER.changed, from: c.from, added: c.added, removed: c.removed, mine: c.by_this_agent === true, other: c.by_this_agent === false, n: i }; }
function filesUncommitted(S) {
  var words = S.q.toLowerCase().split(/\s+/).filter(Boolean);
  return filesOpen(S).filter(function(c) { var low = c.path.toLowerCase(); return words.every(function(w) { return low.indexOf(w) >= 0; }); })
    .map(filesChangedRow).sort(function(a, b) { return b.mine - a.mine || a.n - b.n; });
}
function filesChangeRows(S) {
  var i = S.info, out = [], note = function(text, more) { out.push(Object.assign({ kind: 'note', text: text }, more)); };
  if (!i || i.folder === null) return out;
  out = filesUncommitted(S); var finding = !!S.q.trim(), more = i.open ? i.open_more : i.more, hidden = i.open ? i.open_hidden : i.hidden;
  if (!i.git) note('Not under git: only what its own edits wrote.');
  if (!filesOpen(S).length && i.git) note(i.open ? 'Everything is committed.' : 'Nothing differs from ' + (i.base || 'where it started') + '.');
  else if (finding && !out.length) note('No changed file by that name.');
  if (i.reading) note('Still finding out who changed what…');
  if (more) note(more + ' more are not shown.');
  if (hidden) note(hidden + ' not named: they may hold keys or passwords.');
  if (finding || !S.commits || !S.commits.list.length) return out;
  out.push({ kind: 'part', text: 'Commits' });
  S.commits.list.forEach(function(c) {
    var on = !!S.unfolded[c.id], got = S.commit[c.id];
    out.push({ kind: 'commit', key: c.id, name: c.title || 'No words', who: c.who, when: c.when, open: on, depth: 0 }); if (!on) return;
    if (!got) return void out.push({ kind: 'note', depth: 1, text: 'Loading…' });
    if (got.error) return void out.push({ kind: 'note', depth: 1, text: got.error, commit: c.id });
    out.push({ kind: 'by', depth: 1, who: c.who, when: c.when });
    (got.changed || []).forEach(function(f, n) { out.push(Object.assign(filesChangedRow(f, n), { key: c.id + ':' + f.path, commit: c.id, title: c.title, depth: 1, other: false })); });
    if (!(got.changed || []).length) out.push({ kind: 'note', depth: 1, text: 'It changed no file.' });
    if (got.more) out.push({ kind: 'note', depth: 1, text: got.more + ' more are not shown.' });
    if (got.hidden) out.push({ kind: 'note', depth: 1, text: got.hidden + ' not named: they may hold keys or passwords.' });
  });
  if (S.commits.more) out.push({ kind: 'more', key: 'more', name: S.commits.busy ? 'Loading…' : 'Earlier commits' });
  return out;
}
// what stands in place of the changes when nothing can be read
function filesChangesSay(S) {
  if (S.error) return filesEsc(S.error) + ' <button type="button" class="home-act" data-fp-retry>Try again</button>';
  return !S.info ? 'Loading…' : S.info.folder === null ? filesEsc(S.info.why || 'There is nothing to show here.') : '';
}
function filesWhen(when) { var d = new Date(when); return isNaN(d) ? '' : d.toLocaleString([], { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }); }
function filesAgo(when) { return typeof detShortAgo === 'function' ? detShortAgo(when) : String(when || '').slice(0, 10); }

// ── Drawing the lists ───────────────────────────────────────────────────────
function filesRowHtml(r, i, part, S, height) {
  var pos = ' style="top:' + i * height + 'px"', lines = '<span class="fx-in" style="width:' + (r.depth || 0) * 12 + 'px" aria-hidden="true"></span>';
  if (r.kind === 'part') return '<div class="fx-row fx-part" role="none"' + pos + '>' + filesEsc(r.text) + '</div>';
  if (r.kind === 'note') return '<div class="fx-row fx-note" role="none"' + pos + ' title="' + filesEsc(r.text) + '">' + lines + '<span class="fx-caret"></span><span class="fx-name">' + filesEsc(r.text) + '</span>' + (r.again || r.commit ? '<button type="button" class="home-act" data-' + (r.commit ? 'fx-commitagain' : 'fp-again') + '="' + filesEsc(r.commit || r.again) + '">Try again</button>' : '') + '</div>';
  // who and when, under an opened commit: a name too long for the line is left out, not cut
  if (r.kind === 'by') return '<div class="fx-row fx-note" role="none"' + pos + ' title="' + filesEsc([r.who, filesWhen(r.when)].filter(Boolean).join(', ')) + '">' + lines + '<span class="fx-caret"></span><span class="fx-by"><span>' + filesEsc(filesWhen(r.when)) + '</span><span class="fx-who">' + filesEsc(r.who || '') + '</span></span></div>';
  var at = S.at[part] === (r.key || r.path), v = FILES.open && filesState(FILES.open) === S && S.view, on = r.kind === 'file' && v && v.path === r.path && (part === 'tree' || (v.commit || '') === (r.commit || ''));
  if (r.kind === 'quiet') return '<div class="fx-row fx-quiet' + (at ? ' at' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="1" aria-selected="false" data-fx-quiet title="Caches and installed packages"' + pos + '>' + lines + '<span class="fx-caret"></span><span class="fx-name">' + filesEsc(r.name) + '</span></div>';
  if (r.kind === 'commit' || r.kind === 'more') return '<div class="fx-row fx-commit' + (at ? ' at' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="1" aria-selected="false"' + (r.kind === 'more' ? ' data-fx-earlier' : ' aria-expanded="' + r.open + '" data-fx-commit="' + filesEsc(r.key) + '"') + ' title="' + filesEsc([r.name, r.who, r.when && filesWhen(r.when)].filter(Boolean).join(', ')) + '"' + pos + '><span class="fx-caret" aria-hidden="true">' + (r.kind === 'commit' ? FILES_ARROW : '') + '</span><span class="fx-name">' + filesEsc(r.name) + '</span>' + (r.kind === 'commit' ? '<span class="fx-when">' + filesEsc(filesAgo(r.when)) + '</span>' : '') + '</div>';
  var folder = r.kind === 'folder';
  var name = '<span class="fx-name' + (r.mark ? ' m' + r.mark[0] : r.holds ? ' mM' : '') + '">' + filesEsc(r.name) + '</span>' + (r.dir ? '<span class="fx-dir">' + filesEsc(r.dir) + '</span>' : '');
  var right = part === 'changes' ? '<span class="fx-count">' + (r.added ? '<span class="fp-add">+' + r.added + '</span>' : '') + (r.removed ? '<span class="fp-del">\u2212' + r.removed + '</span>' : '') + '</span>' : '';
  right += r.mark ? '<span class="fx-mark m' + r.mark[0] + '" title="' + r.mark[1] + '">' + r.mark[0] + '</span>' : r.holds ? '<span class="fx-mark mM" title="Holds changed files">\u2022</span>' : part === 'tree' ? '<span class="fx-mark"></span>' : '';
  return '<div class="fx-row' + (folder ? ' fx-folder' : '') + (at ? ' at' : '') + (on ? ' on' : '') + (r.other ? ' other' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="' + ((r.depth || 0) + 1) + '" aria-selected="' + !!on + '"' + (folder ? ' aria-expanded="' + r.open + '" data-fp-folder="' : (r.commit ? ' data-fx-of="' + filesEsc(r.commit) + '"' : '') + ' data-fp-mode="' + (part === 'changes' ? 'change' : 'file') + '" data-fp-open="') + filesEsc(r.path) + '" title="' + filesEsc(r.path + (r.from ? ', before: ' + r.from : '')) + '"' + pos + '>' +
    (part === 'tree' || r.depth ? lines + '<span class="fx-caret" aria-hidden="true">' + (folder ? FILES_ARROW : '') + '</span>' : '') + name + right + '</div>';
}
function filesFrameHtml() {
  var sec = function(part, label, role) {
    return '<section class="fx-sec" data-fx-part="' + part + '"><h3 class="fx-h"><button type="button" data-fx-fold="' + part + '" aria-controls="fx-' + part + '"><span class="fx-caret" aria-hidden="true">' + FILES_ARROW + '</span><span class="fx-title"></span><span class="fx-more"></span></button></h3>' +
      '<div class="fx-scroll" id="fx-' + part + '" role="' + role + '" tabindex="0" aria-label="' + label + '"><div class="fx-all" role="presentation"></div><p class="fx-say" role="status" hidden></p></div></section>';
  };
  return '<div class="fx"><div class="fx-find"><input id="fp-q" class="fp-q" type="search" autocomplete="off" spellcheck="false" placeholder="Find a file" aria-label="Find a file" aria-controls="fx-tree fx-changes"></div>' +
    sec('tree', 'Files', 'tree') + '<div class="fx-line" role="separator" aria-orientation="horizontal" tabindex="0" aria-label="Divide the files and the changes" aria-valuemin="15" aria-valuemax="85" title="Drag, or press Up and Down"></div>' + sec('changes', 'Changed files and commits', 'tree') + '</div>';
}

// ── The list, in the place it is given ──────────────────────────────────────
function filesMount(host, job) {
  var S = filesState(job), timer = 0, findTimer = 0, quiet = 0, dead = false, rows = { tree: [], changes: [] }, drawn = new Map(), kept = filesKept(), watch = null, short = false;
  host.innerHTML = filesFrameHtml();
  var fx = host.querySelector('.fx'), field = host.querySelector('#fp-q'), line = host.querySelector('.fx-line'), box = { tree: host.querySelector('#fx-tree'), changes: host.querySelector('#fx-changes') };
  field.value = S.q;
  function height() { return filesPhone() ? 40 : 26; }
  function put(el, html) { if (drawn.get(el) === html) return; drawn.set(el, html); el.innerHTML = html; }
  // only the rows in view, and a few around them
  function slice(part) {
    var el = box[part], list = rows[part], h = height(), from = Math.max(0, Math.floor(el.scrollTop / h) - 8), to = Math.min(list.length, Math.ceil((el.scrollTop + (el.clientHeight || 600)) / h) + 8), html = '', on = -1;
    for (var i = from; i < to; i++) html += filesRowHtml(list[i], i, part, S, h);
    el.firstChild.style.height = list.length * h + 'px'; put(el.firstChild, html);
    list.forEach(function(r, n) { if ((r.key || r.path) && (r.key || r.path) === S.at[part]) on = n; });
    if (on >= from && on < to) el.setAttribute('aria-activedescendant', 'fx-' + part + '-' + on); else el.removeAttribute('aria-activedescendant');
  }
  // where there is no space for three rows of each, one part is open at a time, and its heading opens the other
  function single() { var h = fx.clientHeight; if (h) short = h - 56 < 8 * height(); return short; }
  function isOpen(part) { return single() ? (S.one || 'tree') === part : kept[part]; }
  function divide() {
    var both = isOpen('tree') && isOpen('changes'); line.hidden = !both; line.setAttribute('aria-valuenow', Math.round(kept.share * 100));
    ['tree', 'changes'].forEach(function(part) {
      var sec = box[part].parentNode, on = isOpen(part); sec.classList.toggle('shut', !on); box[part].hidden = !on;
      sec.style.flex = !on ? 'none' : both ? (part === 'tree' ? kept.share : 1 - kept.share) + ' 1 0' : '1 1 0';
      sec.querySelector('[data-fx-fold]').setAttribute('aria-expanded', String(on));
    });
  }
  function paint() {
    if (dead) return;
    rows.tree = S.info && S.info.folder === null ? [] : filesTreeRows(S); rows.changes = filesChangeRows(S);
    var i = S.info || {}, finding = !!S.q.trim(), head = function(part, title, more) { var sec = box[part].parentNode; put(sec.querySelector('.fx-title'), filesEsc(title)); put(sec.querySelector('.fx-more'), more); };
    head('tree', finding ? 'Found' : i.name || 'Files', i.branch && !finding ? '<span class="fx-branch" title="The branch it works on">' + filesEsc(i.branch) + '</span>' : '');
    head('changes', 'Changes', S.info && i.folder !== null ? '<span class="fx-n">' + (finding && filesUncommitted(S).length !== filesOpen(S).length ? filesUncommitted(S).length + ' of ' : '') + (filesOpen(S).length + (Number(i.open ? i.open_more : i.more) || 0)) + '</span>' : '');
    var say = filesChangesSay(S), p = box.changes.querySelector('.fx-say'); p.hidden = !say; put(p, say);
    slice('tree'); slice('changes');
  }
  async function load() {
    try { var got = await FILES_API.changed(job); S.info = got; S.error = ''; }
    catch (e) { if (!S.info) S.error = 'The changes could not be read.'; }   // what was read before stays
    if (FILES.open === job && S.view && S.view.mode === 'change' && !S.view.diff && fileHasChange(S, S.view)) { filePaint(); fileReadChange(job, S.view); }
    if (S.info && S.info.reading && S.polls++ < 6) { clearTimeout(timer); timer = setTimeout(load, 2000); }
    paint();
  }
  async function dir(path) {
    try { var d = await FILES_API.file(job, path); S.dirs[path] = d && d.kind === 'folder' ? d : { error: (d && d.why) || 'It is not there any more.' }; }
    catch (e) { if (!S.dirs[path] || S.dirs[path].error) S.dirs[path] = { error: 'It could not be read.' }; }
    paint();
  }
  // everything that is open is read again; what stands there stays until the answer is in
  // the newest are read again and joined to the earlier ones that were asked for; a server without them says nothing
  async function log(earlier) {
    var have = S.commits; if (earlier && have) { if (have.busy) return; have.busy = true; paint(); }
    try {
      var got = await FILES_API.commits(job, earlier && have ? have.list.length : 0), list = got.commits || [];
      if (earlier && have) S.commits = { list: have.list.concat(list.filter(function(c) { return !have.list.some(function(h) { return h.id === c.id; }); })), more: got.more };
      else { var at = have && list.length ? have.list.findIndex(function(c) { return c.id === list[list.length - 1].id; }) : -1; S.commits = at >= 0 ? { list: list.concat(have.list.slice(at + 1)), more: have.more } : { list: list, more: got.more }; }
    } catch (e) { if (have) have.busy = false; }
    paint();
  }
  async function commit(id) {
    try { S.commit[id] = await FILES_API.commit(job, id); } catch (e) { S.commit[id] = { error: 'It could not be read.' }; }
    paint();
  }
  function unfold(id, on) { S.unfolded[id] = on; if (on && (!S.commit[id] || S.commit[id].error)) { delete S.commit[id]; commit(id); } paint(); }
  function again() { load(); log(); dir('.'); Object.keys(S.open).forEach(function(p) { if (S.open[p] && filesSeen(p)) dir(p); }); }
  function filesSeen(p) { for (var d = filesDirOf(p); d; d = filesDirOf(d)) if (!S.open[d]) return false; return true; }
  function fold(path, on) { S.open[path] = on; if (on && (!S.dirs[path] || S.dirs[path].error)) { delete S.dirs[path]; dir(path); } paint(); }
  function show(part) {   // the chosen row in view, moving no more than it must
    var el = box[part], h = height(), i = rows[part].findIndex(function(r) { return (r.key || r.path) && (r.key || r.path) === S.at[part]; }); if (i < 0) return;
    if (i * h < el.scrollTop) el.scrollTop = i * h; else if ((i + 1) * h > el.scrollTop + el.clientHeight) el.scrollTop = (i + 1) * h - el.clientHeight;
  }
  function choose(part, path) { S.at[part] = path; show(part); slice(part); }
  function open(path, mode, of) { S.part = mode === 'change' ? 'changes' : 'tree'; var c = of && S.commits && S.commits.list.find(function(x) { return x.id === of; }); fileOpen(job, path, { mode: mode, own: true, from: 'list', commit: of, title: c && c.title }); }
  function find(q) {
    var was = !!S.q.trim(); S.q = q; clearTimeout(findTimer);
    if (!was && q.trim()) S.top.before = box.tree.scrollTop;
    if (!q.trim()) { S.found = null; paint(); if (was) box.tree.scrollTop = S.top.before || 0; return; }
    if (!was) S.found = null;
    paint();
    findTimer = setTimeout(async function() {
      try { var got = await FILES_API.find(job, q); if (S.q !== q) return; S.found = { found: (got && got.found) || [], more: (got && got.more) || 0 }; }
      catch (e) { if (S.q !== q) return; S.found = { found: [], more: 0, error: true }; }
      S.at.tree = S.found.found.length ? S.found.found[0].path : ''; box.tree.scrollTop = 0; paint();
    }, 150);
  }
  function quietly() { S.all = !S.all; paint(); }
  function onClick(e) {
    var t = e.target.closest && e.target.closest('[data-fx-fold], [data-fp-again], [data-fp-retry], [data-fp-folder], [data-fp-open], [data-fx-commit], [data-fx-earlier], [data-fx-commitagain], [data-fx-quiet]'); if (!t || !host.contains(t)) return;
    var d = t.dataset, sec = t.closest('[data-fx-part]'), part = sec && sec.dataset.fxPart;
    if (d.fxFold && single()) { S.one = isOpen(d.fxFold) ? (d.fxFold === 'tree' ? 'changes' : 'tree') : d.fxFold; divide(); paint(); }
    else if (d.fxFold) { var set = {}; set[d.fxFold] = !kept[d.fxFold]; kept = filesKept(set); divide(); paint(); }
    else if (d.fpAgain) { delete S.dirs[d.fpAgain]; paint(); dir(d.fpAgain); }
    else if (t.hasAttribute('data-fp-retry')) { S.error = ''; paint(); load(); }
    else if (d.fpFolder) { S.at[part] = d.fpFolder; fold(d.fpFolder, !S.open[d.fpFolder]); }
    else if (d.fxCommit) { S.at[part] = d.fxCommit; unfold(d.fxCommit, !S.unfolded[d.fxCommit]); }
    else if (d.fxCommitagain) unfold(d.fxCommitagain, true);
    else if (t.hasAttribute('data-fx-earlier')) log(true);
    else if (t.hasAttribute('data-fx-quiet')) { S.at.tree = ':quiet'; quietly(); }
    else { S.at[part] = (d.fxOf ? d.fxOf + ':' : '') + d.fpOpen; open(d.fpOpen, d.fpMode, d.fxOf); }
  }
  function onInput(e) { if (e.target === field) find(field.value); }
  function onKey(e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.target === field) {
      if (e.key === 'Escape' && S.q) { e.preventDefault(); e.stopPropagation(); field.value = ''; find(''); }
      else if (e.key === 'ArrowDown') { e.preventDefault(); if (!S.at.tree && rows.tree[0]) S.at.tree = rows.tree[0].path || ''; S.part = 'tree'; box.tree.focus({ preventScroll: true }); choose('tree', S.at.tree); }
      else if (e.key === 'Enter' && S.q.trim() && S.at.tree && S.found) { e.preventDefault(); open(S.at.tree, 'file'); }
      return;
    }
    if (e.target === line) {
      if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
      e.preventDefault(); kept = filesKept({ share: kept.share + (e.key === 'ArrowUp' ? -0.05 : 0.05) }); divide(); paint(); return;
    }
    var part = e.target === box.tree ? 'tree' : e.target === box.changes ? 'changes' : ''; if (!part) return;
    var list = rows[part].filter(function(r) { return r.key || r.path; }); if (!list.length) return;
    var i = list.findIndex(function(r) { return (r.key || r.path) === S.at[part]; }), r = list[i], folds = r && (r.kind === 'folder' || r.kind === 'commit'), turn = function(on) { if (r.kind === 'commit') unfold(r.key, on); else fold(r.path, on); }, page = Math.max(1, Math.floor(box[part].clientHeight / height()) - 1), to = null;
    if (e.key === 'ArrowDown') to = i + 1; else if (e.key === 'ArrowUp') to = i < 0 ? list.length - 1 : i - 1;
    else if (e.key === 'Home') to = 0; else if (e.key === 'End') to = list.length - 1; else if (e.key === 'PageDown') to = i + page; else if (e.key === 'PageUp') to = i - page;
    else if ((e.key === 'Enter' || e.key === ' ') && r) { e.preventDefault(); if (folds) turn(!r.open); else if (r.kind === 'more') log(true); else if (r.kind === 'quiet') quietly(); else open(r.path, part === 'changes' ? 'change' : 'file', r.commit); return; }
    else if (e.key === 'ArrowRight' && folds) { if (!r.open) { e.preventDefault(); turn(true); return; } to = list[i + 1] && list[i + 1].depth > r.depth ? i + 1 : i; }
    else if (e.key === 'ArrowLeft' && r && !S.q.trim()) { if (r.open) { e.preventDefault(); turn(false); return; } var up = part === 'tree' ? filesDirOf(r.path) : r.commit; to = up ? list.findIndex(function(x) { return (x.key || x.path) === up; }) : i; }
    else if (e.key.length === 1 && e.key !== ' ') {   // a letter goes to the next name that begins with it, as in other lists
      for (var n = 1; n <= list.length; n++) if (String(list[(Math.max(i, 0) + n) % list.length].name || '').toLowerCase().indexOf(e.key.toLowerCase()) === 0) { to = (Math.max(i, 0) + n) % list.length; break; }
      if (n > list.length) return;
    }
    else return;
    e.preventDefault(); var next = list[Math.max(0, Math.min(list.length - 1, to))]; choose(part, next.key || next.path);
  }
  function onScroll(e) { ['tree', 'changes'].forEach(function(part) { if (e.target === box[part] && box[part].clientHeight) { S.top[part] = box[part].scrollTop; slice(part); } }); }
  function onDown(e) {
    if (e.target !== line) return; e.preventDefault(); line.setPointerCapture(e.pointerId); line.classList.add('held');
    var first = box.tree.parentNode.getBoundingClientRect(), last = box.changes.parentNode.getBoundingClientRect();
    var move = function(m) { kept.share = Math.max(0.15, Math.min(0.85, (m.clientY - first.top) / Math.max(1, last.bottom - first.top))); divide(); slice('tree'); slice('changes'); };
    var up = function() { line.classList.remove('held'); line.removeEventListener('pointermove', move); line.removeEventListener('pointerup', up); line.removeEventListener('pointercancel', up); kept = filesKept({ share: kept.share }); };
    line.addEventListener('pointermove', move); line.addEventListener('pointerup', up); line.addEventListener('pointercancel', up);
  }
  function onDouble(e) { if (e.target === line) { kept = filesKept({ share: 0.62 }); divide(); paint(); } }
  var wired = { click: onClick, input: onInput, keydown: onKey, pointerdown: onDown, dblclick: onDouble };
  Object.keys(wired).forEach(function(k) { host.addEventListener(k, wired[k]); }); host.addEventListener('scroll', onScroll, true);
  divide(); paint(); box.tree.scrollTop = S.top.tree; box.changes.scrollTop = S.top.changes; again();
  // a list that was hidden or another size is drawn for the room it has now, at the place it was left
  if (typeof ResizeObserver === 'function') { watch = new ResizeObserver(function() { var was = short; if (single() !== was) divide(); if (!box.tree.clientHeight && !box.changes.clientHeight) return; ['tree', 'changes'].forEach(function(p) { if (box[p].clientHeight && box[p].scrollTop !== S.top[p]) box[p].scrollTop = S.top[p]; }); slice('tree'); slice('changes'); }); watch.observe(fx); watch.observe(box.tree); watch.observe(box.changes); }
  quiet = setInterval(function() { if (!document.hidden && fx.offsetParent) again(); }, 20000);
  var api = {
    open: function(path, at) { fileOpen(job, path, { line: at, own: true }); }, refresh: again, paint: paint,
    destroy: function() { dead = true; if (FILES.mounted === api) FILES.mounted = null; if (watch) watch.disconnect(); clearInterval(quiet); clearTimeout(timer); clearTimeout(findTimer); Object.keys(wired).forEach(function(k) { host.removeEventListener(k, wired[k]); }); host.removeEventListener('scroll', onScroll, true); },
  };
  FILES.mounted = api; return api;
}

// ── One file drawn: its change, or the file itself ──────────────────────────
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
  if (v.error) return '<p class="home-result bad" role="alert">' + filesEsc(v.error) + ' <button type="button" class="home-act" data-fv-again>Try again</button></p>';
  if (!d) return '<p class="home-quiet" role="status">Loading…</p>';
  if (d.kind === 'missing') return '<p class="home-quiet">That is not there any more.</p>';
  if (d.kind === 'not_shown') return '<p class="home-quiet">' + filesEsc(d.why || 'It is not shown here.') + '</p>';
  if (d.kind === 'image') return '<button type="button" class="talk-img df-img" data-talk-img="' + filesEsc(d.image_url) + '" aria-label="Enlarge"><img src="' + filesEsc(d.image_url) + '" alt="' + filesEsc(fileCalled(v)) + '"></button>';
  if (d.kind === 'pdf') return '<p class="home-quiet">This is a PDF. It is saved to your computer, and you open it there. <a class="home-act" download href="' + filesEsc(d.download_url || FILES_API.base(v.job) + '/file?download=1&' + (v.own ? 'files=1&' : '') + 'path=' + encodeURIComponent(v.path)) + '">Save it</a></p>';
  if (d.kind === 'folder') {
    var up = String(d.path || v.path).replace(/\/+$/, '');
    return '<div class="fv-folder">' + filesSorted(d.entries).map(function(e) { var can = e.kind === 'folder' || e.kind === 'file'; return '<button type="button" class="fv-entry"' + (can ? ' data-fv-go="' + filesEsc(up + '/' + e.name) + '"' : ' disabled') + '>' + filesEsc(e.name + (e.kind === 'folder' ? '/' : '')) + '</button>'; }).join('') + ((d.entries || []).length ? '' : '<p class="home-quiet">The folder is empty.</p>') + '</div>' +
      (d.hidden ? '<p class="home-quiet">' + d.hidden + ' left out on purpose (keys and passwords).</p>' : '') + (d.more ? '<p class="home-quiet">More are here than can be listed.</p>' : '');
  }
  var pg = Number(d.page) || 0, pages = Number(d.pages) || 1, from = d.first_line != null ? d.first_line : (pg === 0 ? 1 : 0);
  var lines = filesCode(String(d.text || '').replace(/\n$/, ''), v.path);
  var pager = pages > 1 ? '<div class="dg-pager">' + (pg > 0 ? '<button type="button" class="dg-more" data-fv-page="' + (pg - 1) + '">Earlier part</button>' : '') + '<span class="home-quiet">Part ' + (pg + 1) + ' of ' + pages + '</span>' + (pg + 1 < pages ? '<button type="button" class="dg-more" data-fv-page="' + (pg + 1) + '">Next part</button>' : '') + '</div>' : '';
  return pager + '<div class="df-code' + (from ? '' : ' plain') + '" tabindex="0" role="group" aria-label="File text">' + lines.map(function(t, i) {
    var n = from ? from + i : 0; return '<div class="df-line' + (n && n === Number(v.line) ? ' hit' : '') + '"' + (n ? ' data-n="' + n + '"' : '') + '>' + t + '</div>';
  }).join('') + '</div>' + pager;
}

// ── The file that is open, in the middle over the chat ──────────────────────
function filesIsChanged(S, path) { return filesOpen(S).some(function(c) { return c.path === path; }); }
// a file as it is and what one commit did to it are two tabs
function fileKey(v) { return (v.commit ? v.commit + ':' : v.given ? 'given:' : '') + v.path; }
function fileHasChange(S, v) { return !!v.commit || (v.own && filesIsChanged(S, v.path)); }
function filesSize(n) { n = Number(n); if (!isFinite(n) || n < 0) return ''; return n < 1024 ? n + ' B' : n < 1048576 ? Math.round(n / 1024) + ' KB' : (n / 1048576).toFixed(1) + ' MB'; }
// what a file is called: a document sent in the chat keeps the name it was sent with
function fileCalled(v) { return v.called || filesName(v.path); }
function fileShort(v, max) { return v.called && typeof talkCutName === 'function' ? talkCutName(v.called, max) : fileCalled(v); }
// the opened files of one agent, last opened last: [{key, name, path, on}]
function filesTabs(job) {
  var S = FILES.by[job]; if (!S) return [];
  return S.tabs.map(function(v) { return { key: fileKey(v), name: fileShort(v, 28), path: (v.called || v.path) + (v.title ? ', ' + v.title : ''), on: FILES.open === job && S.view === v }; });
}
// the same as tabs in the row under the agent's name, each with an x
function filesTabsHtml(job) {
  return filesTabs(job).map(function(t) {
    var name = filesEsc(t.name), key = filesEsc(t.key);
    return '<span class="hd-tab fv-tab"' + (t.on ? ' data-on' : '') + '><button type="button" class="fv-tabname" data-fv-tab="' + key + '" title="' + filesEsc(t.path) + '"' + (t.on ? ' aria-current="page"' : '') + '>' + name + '</button><button type="button" class="fv-x" data-fv-x="' + key + '" aria-label="Close ' + name + '">\u00d7</button></span>';
  }).join('');
}
function fileTab(job, key) { var t = filesState(job).tabs.find(function(v) { return fileKey(v) === key; }); if (t) fileOpen(job, t.path, { own: t.own, commit: t.commit, title: t.title, text: t.given ? t.data.text : undefined }); }
function fileFrame() {
  var chat = document.querySelector('.talk-chat'); if (!chat) return null;
  var el = document.getElementById('fileview'); if (el) return el;
  el = document.createElement('section'); el.id = 'fileview'; el.className = 'fv'; el.setAttribute('aria-labelledby', 'fv-title'); el.tabIndex = -1;
  el.innerHTML = '<header class="fv-head"></header><div class="fv-body"></div>'; chat.appendChild(el); fileUnder();
  var strip = document.getElementById('talk-strip'); if (strip && typeof ResizeObserver === 'function') { if (FILES.watch) FILES.watch.disconnect(); FILES.watch = new ResizeObserver(fileUnder); FILES.watch.observe(strip); }
  return el;
}
// it stands under the row of tabs, however high that is
function fileUnder() { var el = document.getElementById('fileview'), strip = el && document.getElementById('talk-strip'); if (el) el.style.top = (strip ? strip.offsetHeight : 0) + 'px'; }
// what the address says of the open file, and the other way round
function fileHere() {
  var v = FILES.open && filesState(FILES.open).view; if (!v || v.given) return {};
  return { p: v.path, pm: v.mode === 'change' ? 'change' : null, pc: v.commit || null };
}
function fileApply(a) {
  if (!a.p) { fileClose(true); return; }
  var here = fileHere(), job = String(a.open || '').replace(/^agent:/, ''); if (!job || job === a.open) return;
  if (FILES.open !== job || here.p !== a.p || (here.pc || '') !== (a.pc || '') || (here.pm || '') !== (a.pm || '')) fileOpen(job, a.p, { own: !/^[/~]/.test(a.p), mode: a.pm || 'file', commit: a.pc || undefined });
}
function fileHeadHtml(S, v) {
  var changed = fileHasChange(S, v), change = v.mode === 'change' && changed, dir = v.called ? '' : filesDirOf(v.path), d = v.data;
  return '<button type="button" class="hd-icon fv-back" data-fv-close aria-label="Back to the conversation">\u2039</button>' +
    '<h2 id="fv-title" class="fv-path" title="' + filesEsc(v.called || v.path) + '">' + (dir ? '<span class="fv-dir">' + filesEsc(dir) + '/</span>' : '') + '<span class="fv-name">' + filesEsc(fileShort(v, 60)) + '</span></h2>' +
    '<span class="fv-size" title="' + filesEsc(v.title || '') + '">' + (change ? filesEsc(v.title || (v.commit ? '' : 'Not committed yet')) : d && d.size != null && d.kind !== 'folder' ? filesEsc(filesSize(d.size)) : '') + '</span>' +
    (changed ? '<span class="fp-switch" role="group" aria-label="What to show"><button type="button" data-fv-mode="change" aria-pressed="' + change + '">Change</button><button type="button" data-fv-mode="file" aria-pressed="' + !change + '">File</button></span>' : '') +
    (v.given ? '' : '<button type="button" class="fv-copy" data-fv-copy>Copy path</button>');
}
function filePaint() {
  var S = FILES.open && filesState(FILES.open), v = S && S.view, el = v && fileFrame(); if (!el) return;
  var body = el.querySelector('.fv-body'), change = v.mode === 'change' && fileHasChange(S, v), place = fileKey(v) + '|' + (change ? 'change' : 'file' + (v.page || 0));
  if (FILES.shown && FILES.shown.v.top && el.dataset.place === FILES.shown.place) FILES.shown.v.top[FILES.shown.place] = body.scrollTop;
  var head = fileHeadHtml(S, v), html = change ? filesDiffHtml(v) : filesFileHtml(v), focus = document.activeElement && el.contains(document.activeElement) && document.activeElement.dataset.fvMode;
  if (FILES.headSaid !== head || !el.querySelector('.fv-path')) { el.querySelector('.fv-head').innerHTML = head; FILES.headSaid = head; }
  if (FILES.bodySaid !== html || el.dataset.place !== place) { body.innerHTML = html; FILES.bodySaid = html; body.scrollTop = v.top[place] || 0; }
  el.dataset.place = place; FILES.shown = { v: v, place: place };
  if (focus) { var b = el.querySelector('[data-fv-mode="' + focus + '"]'); if (b) b.focus(); }
  var hit = v.line && !v.found && body.querySelector('.df-line.hit'); if (hit) { v.found = true; body.scrollTop = Math.max(0, hit.offsetTop - body.clientHeight / 2); }
}
// the list marks the open file, the row of tabs and the address follow
function fileTold() {
  if (FILES.mounted) FILES.mounted.paint();
  if (typeof talkStripPaint === 'function') talkStripPaint();
  if (typeof talkAddressPush === 'function') talkAddressPush();
}
async function fileRead(job, v, page) {
  var S = filesState(job), here = function() { return S.tabs.indexOf(v) >= 0; };
  try {
    var ask = function(own) { return FILES_API.file(job, v.path, v.line && page == null ? v.line : 0, page, !own); }, d = null, mine = false;
    // a short path from the chat: the folder the agent works in now is looked in first, then the place it was said in
    if (!v.own && !/^[/~]/.test(v.path)) { try { d = await ask(true); } catch (e) { d = null; } if (d && ['text', 'image', 'pdf', 'folder'].indexOf(d.kind) < 0) d = null; }
    if (d) mine = true; else d = await ask(v.own);
    if (!here()) return; v.data = d; v.error = ''; v.page = d.page || 0;
    if (d.given_name && v.called !== d.given_name) { v.called = d.given_name; if (S.view === v) fileTold(); else if (typeof talkStripPaint === 'function') talkStripPaint(); }
    // a path from the chat that lies in the folder the agent works in is the same file as in the list
    var root = S.info && S.info.folder, real = String(d.path || '');
    var inside = !!root && real.indexOf(root + '/') === 0;
    if (!v.own && (mine || inside) && d.kind !== 'folder') {
      var rel = inside ? real.slice(root.length + 1) : v.path, twin = S.tabs.find(function(t) { return t !== v && t.own && !t.commit && t.path === rel; });
      if (twin) S.tabs = S.tabs.filter(function(t) { return t !== twin; });
      v.path = rel; v.own = true; if (S.view === v) fileTold();
    }
  } catch (e) { if (!here()) return; v.error = ((e && e.message) || 'It could not be read.').replace(/Failed to fetch/i, 'The console did not answer.'); }
  if (S.view === v) filePaint();
}
async function fileReadChange(job, v) {
  var S = filesState(job);
  try { v.diff = await FILES_API.diff(job, v.path, v.commit); v.diffError = ''; } catch (e) { v.diffError = (e && e.message) || 'The change could not be read.'; }
  if (S.view === v) filePaint();
}
// opt: line, mode ('change' or 'file'), own (read from the agent's folder), from ('list': where the way back leads), text (a file not sent yet)
function fileOpen(job, path, opt) {
  opt = opt || {}; path = String(path); if (!job) return;
  var S = filesState(job), root = S.info && S.info.folder, own = !!opt.own, called = (opt.text == null && typeof talkGiven === 'function' && talkGiven(path)) || '';
  if (!own && opt.text == null && root && path.indexOf(root + '/') === 0) { path = path.slice(root.length + 1); own = true; }
  var key = fileKey({ path: path, commit: opt.commit, given: opt.text != null }), v = S.tabs.find(function(t) { return fileKey(t) === key; });
  if (!v) { v = { path: path, own: own, job: job, called: called, commit: opt.commit || '', title: opt.title || '', mode: 'file', line: 0, data: null, error: '', diff: null, diffError: '', top: {}, page: 0 }; S.tabs.push(v); while (S.tabs.length > FILES.tabsMax) S.tabs.shift(); }
  if (opt.mode) v.mode = opt.mode;
  if (opt.line) { v.line = Number(opt.line) || 0; v.mode = 'file'; v.found = false; }
  if (opt.text != null) { v.given = true; v.data = { kind: 'text', path: path, size: opt.size || opt.text.length, text: opt.text, page: 0, pages: 1, first_line: 1 }; }
  if (typeof convoClose === 'function') convoClose(true);
  FILES.from = opt.from || (FILES.open ? FILES.from : 'chat'); FILES.open = job; S.view = v;
  if (filesPhone() && typeof DET !== 'undefined') { DET.userOpen = false; if (typeof detLayout === 'function') detLayout(); }   // a phone shows one thing at a time
  filePaint(); fileTold();
  var el = document.getElementById('fileview'); if (el && (opt.from !== 'list' || filesPhone())) el.focus({ preventScroll: true });
  if (v.given) return;
  if (v.mode === 'change' && fileHasChange(S, v)) fileReadChange(job, v);
  fileRead(job, v, v.data && !opt.line ? v.page : undefined);
}
// where the keyboard goes on when a file is shut: the list it came from, or the message box
function fileLeave(job, from) {
  var part = filesState(job).part || 'changes', to = (from === 'list' && document.getElementById('fx-' + part)) || document.querySelector('#talk-strip [aria-current]') || document.querySelector('.talk-chat textarea') || document.getElementById('fx-' + part);
  if (to) to.focus({ preventScroll: true });
}
// quiet: something else is being opened, which draws and says its own address
function fileClose(quiet) {
  if (!FILES.open) return; var job = FILES.open, S = filesState(job), el = document.getElementById('fileview'), held = !!el && el.contains(document.activeElement);
  if (el) { if (FILES.shown && S.view) S.view.top[FILES.shown.place] = el.querySelector('.fv-body').scrollTop; el.remove(); }
  FILES.open = null; S.view = null; FILES.shown = null; FILES.headSaid = FILES.bodySaid = '';
  if (quiet) { if (FILES.mounted) FILES.mounted.paint(); return; }
  if (FILES.from === 'list' && filesPhone() && typeof DET !== 'undefined') { DET.userOpen = true; if (typeof detLayout === 'function') detLayout(); }
  fileTold(); if (held) fileLeave(job, FILES.from);
}
// the x of a tab: the file beside it is shown, or the chat when it was the last
function fileCloseTab(job, key) {
  var S = filesState(job), i = S.tabs.findIndex(function(t) { return fileKey(t) === key; }); if (i < 0) return;
  var v = S.tabs[i], was = S.view === v; S.tabs.splice(i, 1);
  if (was) { var next = S.tabs[Math.min(i, S.tabs.length - 1)]; if (next) fileTab(job, fileKey(next)); else fileClose(); } else fileTold();
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var tab = e.target.closest && e.target.closest('#talk-strip [data-fv-tab], #talk-strip [data-fv-x]'), job0 = typeof TALK !== 'undefined' && TALK.job;
    if (!tab || !job0) return;
    if (tab.dataset.fvTab) { fileTab(job0, tab.dataset.fvTab); return; }
    fileCloseTab(job0, tab.dataset.fvX);
    var to = document.getElementById('fileview'); if (to) to.focus({ preventScroll: true }); else fileLeave(job0, FILES.from);
  });
  document.addEventListener('click', function(e) {
    var t = e.target.closest && e.target.closest('#fileview [data-fv-close], #fileview [data-fv-mode], #fileview [data-fv-again], #fileview [data-fv-page], #fileview [data-fv-go], #fileview [data-fv-copy]'); if (!t || !FILES.open) return;
    var job = FILES.open, v = filesState(job).view, d = t.dataset;
    if (t.hasAttribute('data-fv-close')) fileClose();
    else if (d.fvMode) { v.mode = d.fvMode; filePaint(); if (v.mode === 'change' && !v.diff) fileReadChange(job, v); if (typeof talkAddressPush === 'function') talkAddressPush(); }
    else if (t.hasAttribute('data-fv-again')) { v.error = ''; filePaint(); fileRead(job, v); }
    else if (d.fvPage != null) { v.data = null; v.page = Number(d.fvPage); filePaint(); fileRead(job, v, v.page); }
    else if (d.fvGo) fileOpen(job, d.fvGo);
    else { try { navigator.clipboard.writeText((v.data && v.data.path) || v.path); t.textContent = 'Copied'; } catch (x) { t.textContent = 'Not copied'; } }
  });
  document.addEventListener('keydown', function(e) {
    if (e.key !== 'Escape' || !FILES.open || e.defaultPrevented || !e.target.closest || document.querySelector('.talk-lightbox')) return;
    if (e.target.closest('#fileview') || e.target.closest('.fx-scroll')) { e.preventDefault(); e.stopPropagation(); fileClose(); }
  }, true);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { FILES, filesMount, filesState, filesSorted, filesTreeRows, filesChangeRows, filesChangesSay, filesMarks, filesTabs, filesTabsHtml, filesFileHtml, fileOpen, fileClose, fileCloseTab };
