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
//   GET /sessions/{job}/files/words?q=   { files: [{path,name,hits,lines:[{line,text}]}], more, part }: lines that hold q as typed; hits counts all of a file's
//   GET /sessions/{job}/files/commits?skip=      { commits: [{id,title,who,when}], more }, newest first; who is whole, or empty
//   GET /sessions/{job}/files/commits/{id}       { changed: [as above], more, hidden }
//   GET /sessions/{job}/files/diff?path=&commit= (now: not committed yet) { diffs: [{path,added,removed,hunks:[{old,new,lines:[' x','-x','+x']}]}], new_file, more, why }
//   GET /sessions/{job}/files/history?path=&skip=   { commits: [{id,title,who,when,path: the name it had there, when another}], more, next, hidden, part, why }
//   GET /sessions/{job}/files/worktrees  { repos: [{name, trees: [{id,name,folder,branch,main,changes,agents:[{id,name}],job}], more}], reading, why }
//   GET /worktrees?project=               the same for every repository the agents of a project work in
//   &tree=<id> on each of the others: another worktree of the same repository; without it the one the agent works in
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
  // which worktree, as the last word of an address
  of: function(url, tree) { return !tree ? url : url + (url.indexOf('?') >= 0 ? '&' : '?') + 'tree=' + encodeURIComponent(tree); },
  trees: function(job) { return filesGet(FILES_API.base(job) + '/files/worktrees'); },
  projectTrees: function(project) { return filesGet('/worktrees?project=' + encodeURIComponent(project)); },
  changed: function(job, tree) { return filesGet(FILES_API.of(FILES_API.base(job) + '/files', tree)); },
  find: function(job, q, tree) { return filesGet(FILES_API.of(FILES_API.base(job) + '/files/find?q=' + encodeURIComponent(q), tree)); },
  words: function(job, q, tree) { return filesGet(FILES_API.of(FILES_API.base(job) + '/files/words?q=' + encodeURIComponent(q), tree)); },
  // the operator's own clicks: an empty file or folder, another name; the answer is {ok, path, kind} or {ok: false, detail}
  post: function(job, act, body) {
    return fetch(FILES_API.base(job) + '/files/' + act, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function(r) { return r.json(); }).catch(function() { return { ok: false, detail: 'The console did not answer. Look again before you try it once more.' }; });
  },
  diff: function(job, path, commit, tree) { return filesGet(FILES_API.of(FILES_API.base(job) + '/files/diff?path=' + encodeURIComponent(path) + '&commit=' + encodeURIComponent(commit || 'now'), tree)); },
  commits: function(job, skip, tree) { return filesGet(FILES_API.of(FILES_API.base(job) + '/files/commits' + (skip ? '?skip=' + skip : ''), tree)); },
  commit: function(job, id, tree) { return filesGet(FILES_API.of(FILES_API.base(job) + '/files/commits/' + encodeURIComponent(id), tree)); },
  history: function(job, path, skip, tree) { return filesGet(FILES_API.of(FILES_API.base(job) + '/files/history?path=' + encodeURIComponent(path) + (skip ? '&skip=' + skip : ''), tree)); },
  file: function(job, path, line, page, said, tree) { return filesGet(FILES_API.of(FILES_API.base(job) + '/file?' + (said ? '' : 'files=1&') + 'path=' + encodeURIComponent(path || '.') + (line ? '&line=' + line : '') + (page ? '&page=' + page : ''), said ? '' : tree)); },
};
function filesEsc(t) { return typeof homeText === 'function' ? homeText(t) : String(t).replace(/[&<>"']/g, function(c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }

// what is kept for one conversation while the page is open
function filesState(job) {
  return FILES.by[job] || (FILES.by[job] = Object.assign({ tree: '', kept: {}, trees: null, tabs: [], view: null }, filesFresh()));
}
// what belongs to one worktree: what was read there, which folders are open, where the lists stand
function filesFresh() { return { info: null, error: '', q: '', found: null, words: null, shut: {}, names: false, open: {}, dirs: {}, commits: null, commit: {}, unfolded: {}, at: { tree: '', changes: '' }, top: { tree: 0, changes: 0 }, polls: 0, all: false, whole: {}, reveal: '', restored: false, marks: null, marksOf: null }; }
// another worktree is shown ('' is the one the agent works in); the one left keeps everything until it is shown again
function filesSwitch(S, tree) {
  tree = tree || ''; if (tree === S.tree) return false;
  var left = {}; Object.keys(filesFresh()).forEach(function(k) { left[k] = S[k]; }); S.kept[S.tree] = left;
  Object.assign(S, filesFresh(), S.kept[tree] || {}); S.tree = tree; if (tree) filesRestore(S); return true;
}
function filesOf(S, tree) { return (tree || '') === S.tree ? S : S.kept[tree || ''] || filesFresh(); }
function filesTrees(S) { return ((S.trees && S.trees.repos && S.trees.repos[0]) || {}).trees || []; }
// the id of the worktree the agent itself works in
function filesHome(S) { var i = filesOf(S, '').info, mine = !i && filesTrees(S).find(function(t) { return t.agents.some(function(a) { return FILES.by[a.id] === S; }); }); return (i && i.tree) || (mine && mine.id) || ''; }
// a tab opened before it was known which worktree is the agent's own is a tab of that one from then on
function filesOwnTabs(S, home) {
  S.tabs.forEach(function(v) { if (!home || v.tree !== home) return; v.tree = ''; if (S.tabs.some(function(t) { return t !== v && fileKey(t) === fileKey(v); })) v.tree = home; });
}
function filesTreeName(S, tree) { var t = tree && filesTrees(S).find(function(x) { return x.id === tree; }); return t ? t.name : ''; }
// a whole path by the worktree it lies in (the innermost, as one may lie inside another): { tree, path }, or null
function filesPlace(S, path) {
  var best = null, home = filesHome(S), try1 = function(folder, tree) { if (folder && path.indexOf(folder + '/') === 0 && (!best || folder.length > best.folder.length)) best = { folder: folder, tree: tree, path: path.slice(folder.length + 1) }; };
  var i = filesOf(S, '').info; if (i) try1(i.folder, '');
  filesTrees(S).forEach(function(t) { try1(t.folder, t.id === home ? '' : t.id); }); return best;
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

// Which folders are open, kept in the browser for each worktree, so that they are open again the next time.
const FILES_FOLDERS = 'osiris.folders', FILES_FOLDER_ROWS = 200;
function filesFoldersKept() { try { var k = JSON.parse(localStorage.getItem(FILES_FOLDERS) || '[]'); return Array.isArray(k) ? k.filter(function(x) { return Array.isArray(x) && Array.isArray(x[1]); }) : []; } catch (e) { return []; } }
function filesKeepFolders(S) {
  var id = S.tree || filesHome(S); if (!id) return;
  var open = Object.keys(S.open).filter(function(p) { return S.open[p]; }), kept = filesFoldersKept().filter(function(k) { return k[0] !== id; });
  kept.unshift([id, open.slice(-300)]);
  try { localStorage.setItem(FILES_FOLDERS, JSON.stringify(kept.slice(0, 40))); } catch (e) { /* open until the page is shut */ }
}
// once for each worktree, when it is known which one it is; what was opened or shut meanwhile counts more
function filesRestore(S) {
  var id = S.tree || filesHome(S); if (S.restored || !id) return []; S.restored = true;
  var was = (filesFoldersKept().find(function(k) { return k[0] === id; }) || ['', []])[1].map(String).filter(function(p) { return !(p in S.open); });
  was.forEach(function(p) { S.open[p] = true; }); return was;
}
// the file in the middle, when it is one of the worktree shown
function filesShown(S) { var v = FILES.open && FILES.by[FILES.open] === S && S.view; return v && v.own && !v.given && (v.tree || '') === S.tree ? v.path : ''; }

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
  var out = [], marks = filesMarks(S), quiet = 0, shown = filesShown(S);
  if (S.q.trim()) {
    if (!S.found) return [{ kind: 'note', text: 'Looking…' }];
    var all = S.found.found, few = !S.names && all.length > FILES_NAMES_FIRST + 1;
    out = (few ? all.slice(0, FILES_NAMES_FIRST) : all).map(function(h) { return { kind: 'file', path: h.path, name: filesName(h.path), dir: filesDirOf(h.path), depth: 0, mark: marks.file[h.path] }; });
    if (few) out.push({ kind: 'names', key: ':names', name: 'Show ' + (all.length - FILES_NAMES_FIRST) + ' more names', depth: 0 });
    if (S.found.error) out.push({ kind: 'note', text: 'The search did not answer. Type again.' });
    else if (!all.length) out.push({ kind: 'note', text: 'No file by that name.' });
    if (S.found.more && !few) out.push({ kind: 'note', text: S.found.more + ' more: type more of the name.' });
    return out.concat(filesWordRows(S, marks));
  }
  (function walk(path, depth) {
    var d = S.dirs[path], base = path === '.' ? '' : path + '/';
    if (!d) { out.push({ kind: 'note', depth: depth, text: 'Loading…' }); return; }
    if (d.error) { out.push({ kind: 'note', depth: depth, text: d.error, again: path }); return; }
    d.sorted = d.sorted || filesSorted(d.entries);
    var n = 0, rest = 0; if (!S.whole[path] && S.reveal && filesDirOf(S.reveal) === (path === '.' ? '' : path) && d.sorted.length > FILES_FOLDER_ROWS) S.whole[path] = true;
    d.sorted.forEach(function(e) {
      if (filesQuiet(e)) { quiet++; if (!S.all) return; }
      if (++n > FILES_FOLDER_ROWS && !S.whole[path]) { rest++; return; }
      var full = base + e.name, folder = e.kind === 'folder', on = folder && !!S.open[full];
      out.push({ kind: folder ? 'folder' : 'file', path: full, name: e.name, depth: depth, open: on, mark: folder ? null : marks.file[full], holds: folder && !!marks.folder[full], ignored: !!e.ignored, inside: folder && !on && !!shown && shown.indexOf(full + '/') === 0 });
      if (on) walk(full, depth + 1);
    });
    if (rest) out.push({ kind: 'rest', key: ':rest:' + path, of: path, name: 'Reading ' + rest + ' more…', depth: depth });
    if (d.more) out.push({ kind: 'note', depth: depth, text: 'More are here than can be listed: search by name.' });
    if (d.hidden) out.push({ kind: 'note', depth: depth, text: d.hidden + ' left out on purpose (keys and passwords).' });
    if (!d.sorted.length && !d.hidden && !d.more) out.push({ kind: 'note', depth: depth, text: 'Empty.' });
  })('.', 0);
  if (quiet) out.push({ kind: 'quiet', key: ':quiet', name: (S.all ? 'Hide ' : 'Show ') + quiet + ' hidden', depth: 0 });
  return out;
}
// the lines that hold what was typed, by file, under the names it was found in
const FILES_NAMES_FIRST = 8, FILES_WORDS_MIN = 2;
function filesWordRows(S, marks) {
  if (S.q.trim().length < FILES_WORDS_MIN) return [];
  var out = [{ kind: 'part', text: 'In the text' }], W = S.words, note = function(text, depth) { out.push({ kind: 'note', text: text, depth: depth || 0 }); };
  if (!W) { note('Looking…'); return out; }
  if (W.error) { note('The files could not be searched. Type again.'); return out; }
  W.files.forEach(function(f) {
    var on = !S.shut[f.path]; out.push({ kind: 'holds', key: 'w:' + f.path, path: f.path, name: f.name, dir: filesDirOf(f.path), depth: 0, open: on, hits: f.hits, mark: marks.file[f.path] }); if (!on) return;
    f.lines.forEach(function(l) { out.push({ kind: 'line', key: 'w:' + f.path + ':' + l.line, of: 'w:' + f.path, path: f.path, line: l.line, text: l.text, words: W.q, depth: 1 }); });
    if (f.hits > f.lines.length) note(f.hits - f.lines.length + ' more in this file.', 1);
  });
  if (!W.files.length && !W.part) note('No file holds these words.');
  if (W.more) note(W.more + ' more files hold them: type more.');
  if (W.part) note('Not everything could be searched in time: type more.');
  return out;
}
// a line with the words marked in it, as text
function filesMarked(text, words) {
  var low = text.toLowerCase(), w = words.toLowerCase(), out = '', at = 0, i; if (low.length !== text.length || !w) return filesEsc(text);
  while ((i = low.indexOf(w, at)) >= 0) { out += filesEsc(text.slice(at, i)) + '<mark>' + filesEsc(text.slice(i, i + w.length)) + '</mark>'; at = i + w.length; }
  return out + filesEsc(text.slice(at));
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
  var at = S.at[part] === (r.key || r.path), v = FILES.open && filesState(FILES.open) === S && S.view, on = r.kind === 'file' && v && (v.tree || '') === S.tree && v.path === r.path && (part === 'tree' || (v.commit || '') === (r.commit || ''));
  if (r.kind === 'quiet') return '<div class="fx-row fx-quiet' + (at ? ' at' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="1" aria-selected="false" data-fx-quiet title="Caches and installed packages"' + pos + '>' + lines + '<span class="fx-caret"></span><span class="fx-name">' + filesEsc(r.name) + '</span></div>';
  if (r.kind === 'names') return '<div class="fx-row fx-quiet' + (at ? ' at' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="1" aria-selected="false" data-fx-names' + pos + '><span class="fx-name">' + filesEsc(r.name) + '</span></div>';
  if (r.kind === 'holds') return '<div class="fx-row fx-holds' + (at ? ' at' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="1" aria-selected="false" aria-expanded="' + r.open + '" data-fx-holds="' + filesEsc(r.path) + '" title="' + filesEsc(r.path) + '"' + pos + '><span class="fx-caret" aria-hidden="true">' + FILES_ARROW + '</span><span class="fx-name' + (r.mark ? ' m' + r.mark[0] : '') + '">' + filesEsc(r.name) + '</span><span class="fx-dir">' + filesEsc(r.dir) + '</span><span class="fx-when" title="Lines that hold it">' + r.hits + '</span></div>';
  if (r.kind === 'line') return '<div class="fx-row fx-hit' + (at ? ' at' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="2" aria-selected="false" data-fx-line="' + r.line + '" data-fx-in="' + filesEsc(r.path) + '" title="' + filesEsc('Line ' + r.line + ': ' + r.text) + '"' + pos + '><span class="fx-no">' + r.line + '</span><span class="fx-text">' + filesMarked(r.text, r.words) + '</span></div>';
  if (r.kind === 'rest') return '<div class="fx-row fx-quiet' + (at ? ' at' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="' + (r.depth + 1) + '" aria-selected="false" data-auto-more data-fx-rest="' + filesEsc(r.of) + '"' + pos + '>' + lines + '<span class="fx-caret"></span><span class="fx-name">' + filesEsc(r.name) + '</span></div>';
  if (r.kind === 'commit' || r.kind === 'more') return '<div class="fx-row fx-commit' + (at ? ' at' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="1" aria-selected="false"' + (r.kind === 'more' ? ' data-fx-earlier' : ' aria-expanded="' + r.open + '" data-fx-commit="' + filesEsc(r.key) + '"') + ' title="' + filesEsc([r.name, r.who, r.when && filesWhen(r.when)].filter(Boolean).join(', ')) + '"' + pos + '><span class="fx-caret" aria-hidden="true">' + (r.kind === 'commit' ? FILES_ARROW : '') + '</span><span class="fx-name">' + filesEsc(r.name) + '</span>' + (r.kind === 'commit' ? '<span class="fx-when">' + filesEsc(filesAgo(r.when)) + '</span>' : '') + '</div>';
  var folder = r.kind === 'folder';
  var name = '<span class="fx-name' + (r.mark ? ' m' + r.mark[0] : r.holds ? ' mM' : '') + '">' + filesEsc(r.name) + '</span>' + (r.dir ? '<span class="fx-dir">' + filesEsc(r.dir) + '</span>' : '');
  var right = part === 'changes' ? '<span class="fx-count">' + (r.added ? '<span class="fp-add">+' + r.added + '</span>' : '') + (r.removed ? '<span class="fp-del">\u2212' + r.removed + '</span>' : '') + '</span>' : '';
  right += r.mark ? '<span class="fx-mark m' + r.mark[0] + '" title="' + r.mark[1] + '">' + r.mark[0] + '</span>' : r.holds ? '<span class="fx-mark mM" title="Holds changed files">\u2022</span>' : part === 'tree' ? '<span class="fx-mark"></span>' : '';
  return '<div class="fx-row' + (folder ? ' fx-folder' : '') + (at ? ' at' : '') + (on ? ' on' : '') + (r.inside ? ' inside' : '') + (r.ignored ? ' ignored' : '') + (r.other ? ' other' : '') + '" id="fx-' + part + '-' + i + '" role="treeitem" aria-level="' + ((r.depth || 0) + 1) + '" aria-selected="' + !!on + '"' + (folder ? ' aria-expanded="' + r.open + '" data-fp-folder="' : (r.commit ? ' data-fx-of="' + filesEsc(r.commit) + '"' : '') + ' data-fp-mode="' + (part === 'changes' ? 'change' : 'file') + '" data-fp-open="') + filesEsc(r.path) + '" title="' + filesEsc(r.path + (r.from ? ', before: ' + r.from : '') + (r.ignored ? ' (left out of git)' : '') + (r.inside ? ' (the open file is in it)' : '')) + '"' + pos + '>' +
    (part === 'tree' || r.depth ? lines + '<span class="fx-caret" aria-hidden="true">' + (folder ? FILES_ARROW : '') + '</span>' : '') + name + right + '</div>';
}
function filesFrameHtml() {
  var sec = function(part, label, role) {
    return '<section class="fx-sec" data-fx-part="' + part + '"><h3 class="fx-h"><button type="button" data-fx-fold="' + part + '" aria-controls="fx-' + part + '"><span class="fx-caret" aria-hidden="true">' + FILES_ARROW + '</span><span class="fx-title"></span><span class="fx-more"></span></button>' + (part === 'tree' ? '<span class="fx-acts" hidden><button type="button" data-fx-new="file">New file</button><button type="button" data-fx-new="folder">New folder</button><button type="button" data-fx-rename title="Rename (F2)" hidden>Rename</button></span><button type="button" class="fx-foldall" data-fx-foldall hidden>Fold all</button>' : '') + '</h3>' + (part === 'tree' ? '<form class="fx-make" autocomplete="off" hidden></form>' : '') +
      '<div class="fx-scroll" id="fx-' + part + '" role="' + role + '" tabindex="0" aria-label="' + label + '"><div class="fx-all" role="presentation"></div><p class="fx-say" role="status" hidden></p></div></section>';
  };
  return '<div class="fx"><div class="fx-where" hidden><button type="button" class="fx-pick" data-fx-pick aria-expanded="false" aria-controls="fx-trees" title="Which worktree is shown"></button><div class="fx-trees" id="fx-trees" role="group" aria-label="Worktrees" hidden></div></div><div class="fx-find"><input id="fp-q" class="fp-q" type="search" autocomplete="off" spellcheck="false" placeholder="Find a file, or words in the files" aria-label="Find a file, or words in the files" title="Find a file (Ctrl+P)" aria-controls="fx-tree fx-changes"></div>' +
    sec('tree', 'Files', 'tree') + '<div class="fx-line" role="separator" aria-orientation="horizontal" tabindex="0" aria-label="Divide the files and the changes" aria-valuemin="15" aria-valuemax="85" title="Drag, or press Up and Down"></div>' + sec('changes', 'Changed files and commits', 'tree') + '</div>';
}

// ── The worktrees of the repository ─────────────────────────────────────────
// the agent's own first, then those where somebody works, then the rest by name
function filesTreesSorted(trees, home) {
  var as = function(t) { return t.id === home ? 0 : t.agents.length ? 1 : 2; };
  return trees.slice().sort(function(a, b) { return as(a) - as(b) || a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }); });
}
function filesChangedSay(n) { return n ? n + ' changed' : ''; }
function filesTreeHtml(t, on, home) {
  var who = t.agents.map(function(a) { return a.name; }), says = [t.branch || 'no branch', t.id === home ? 'works here' + (who.length > 1 ? ', with ' + (who.length - 1) + ' more' : '') : who.join(', ')].filter(Boolean);
  return '<button type="button" class="fx-tree" data-fx-tree="' + filesEsc(t.id) + '" data-job="' + filesEsc(t.job || '') + '"' + (on ? ' aria-current="true"' : '') + ' title="' + filesEsc([t.folder, who.length ? 'Works here: ' + who.join(', ') : ''].filter(Boolean).join('\n')) + '"><span class="fx-tname">' + filesEsc(t.name) + '</span><span class="fx-tn">' + filesChangedSay(t.changes) + '</span><span class="fx-tsay">' + filesEsc(says.join(' \u00b7 ')) + '</span></button>';
}
// Files of a project: every worktree of the repositories its agents work in. One opens with the agent that works there.
function filesTreesMount(host, project) {
  var dead = false, got = null, failed = false, drawn = '';
  host.innerHTML = '<div class="fx fx-project"></div>';
  function paint() {
    var repos = (got && got.repos) || [], html = repos.map(function(r) {
      return (repos.length > 1 ? '<h3 class="fx-repo">' + filesEsc(r.name) + '</h3>' : '') + filesTreesSorted(r.trees, '').map(function(t) { return filesTreeHtml(t, false, ''); }).join('') + (r.more ? '<p class="fx-tnote">' + r.more + ' more are not shown.</p>' : '');
    }).join('') || '<p class="fx-tnote" role="status">' + (failed ? 'The worktrees could not be read. <button type="button" class="home-act" data-fx-treesagain>Try again</button>' : !got || got.reading ? 'Loading…' : filesEsc(got.why || 'No agent of this project works in a repository.')) + '</p>';
    if (html !== drawn) { drawn = html; host.firstChild.innerHTML = html; }
  }
  async function load() { try { got = await FILES_API.projectTrees(project); failed = false; } catch (e) { failed = !got; } if (dead) return; paint(); if (got && got.reading) setTimeout(function() { if (!dead) load(); }, 2000); }
  function onClick(e) {
    var t = e.target.closest && e.target.closest('[data-fx-tree], [data-fx-treesagain]'); if (!t) return;
    if (t.hasAttribute('data-fx-treesagain')) { failed = false; paint(); load(); return; }
    var all = [].concat.apply([], got.repos.map(function(r) { return r.trees; })), one = all.find(function(x) { return x.id === t.dataset.fxTree; }); if (!one) return;
    filesSwitch(filesState(one.job), one.agents.some(function(a) { return a.id === one.job; }) ? '' : one.id);
    if (typeof openDetails === 'function') openDetails('agent:' + one.job, 'files');
  }
  host.addEventListener('click', onClick); paint(); load();
  var quiet = setInterval(function() { if (!document.hidden && host.offsetParent) load(); }, 20000);
  return { refresh: load, destroy: function() { dead = true; clearInterval(quiet); host.removeEventListener('click', onClick); } };
}

// ── The list, in the place it is given ──────────────────────────────────────
function filesMount(host, job) {
  var S = filesState(job), timer = 0, findTimer = 0, quiet = 0, wordTimer = 0, dead = false, rows = { tree: [], changes: [] }, drawn = new Map(), kept = filesKept(), watch = null, short = false;
  host.innerHTML = filesFrameHtml();
  var fx = host.querySelector('.fx'), field = host.querySelector('#fp-q'), line = host.querySelector('.fx-line'), where = host.querySelector('.fx-where'), box = { tree: host.querySelector('#fx-tree'), changes: host.querySelector('#fx-changes') };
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
    var trees = filesTrees(S), many = trees.length > 1; paintTrees(trees, many);
    var i = S.info || {}, finding = !!S.q.trim(), head = function(part, title, more) { var sec = box[part].parentNode; put(sec.querySelector('.fx-title'), filesEsc(title)); put(sec.querySelector('.fx-more'), more); };
    head('tree', finding ? 'Found' : (!many && i.name) || 'Files', i.branch && !finding && !many ? '<span class="fx-branch" title="The branch it works on">' + filesEsc(i.branch) + '</span>' : '');
    head('changes', 'Changes', S.info && i.folder !== null ? '<span class="fx-n">' + (finding && filesUncommitted(S).length !== filesOpen(S).length ? filesUncommitted(S).length + ' of ' : '') + (filesOpen(S).length + (Number(i.open ? i.open_more : i.more) || 0)) + '</span>' : '');
    var say = filesChangesSay(S), p = box.changes.querySelector('.fx-say'); p.hidden = !say; put(p, say);
    // the files say that there are none, in their own place (they stood as an empty heading while the changes carried the reason)
    var tsay = S.info && S.info.folder === null ? 'No folder to list files of.' : !S.info && !S.error ? 'Loading…' : '', tp = box.tree.querySelector('.fx-say'); tp.hidden = !tsay; put(tp, tsay);
    var acts = host.querySelector('.fx-acts'), on = chosen(); acts.hidden = finding || !isOpen('tree') || !S.info || S.info.folder === null; acts.querySelector('[data-fx-rename]').hidden = !on;
    host.querySelector('.fx-foldall').hidden = finding || !isOpen('tree') || !rows.tree.some(function(r) { return r.open; });
    slice('tree'); slice('changes');
    // the file that was just opened is brought into view, once its folder is read
    if (S.reveal && !finding && box.tree.clientHeight && rows.tree.some(function(r) { return r.path === S.reveal; })) { S.at.tree = S.reveal; S.reveal = ''; show('tree'); slice('tree'); }
  }
  // which worktree is shown, over everything else; only where there is more than one
  function paintTrees(trees, many) {
    where.hidden = !many; if (!many) return;
    var home = filesHome(S), now = S.tree || home, one = trees.find(function(t) { return t.id === now; }) || {}, i = S.info || {}, pick = where.querySelector('.fx-pick'), list = where.querySelector('.fx-trees');
    put(pick, '<span class="fx-caret" aria-hidden="true">' + FILES_ARROW + '</span><span class="fx-tname">' + filesEsc(i.name || one.name || 'Files') + '</span><span class="fx-more">' + filesEsc(i.branch || one.branch || '') + '</span>');
    pick.setAttribute('aria-expanded', String(!!S.picking)); list.hidden = !S.picking;
    put(list, filesTreesSorted(trees, home).map(function(t) { return filesTreeHtml(t, t.id === now, home); }).join('') + (S.trees.repos[0].more ? '<p class="fx-tnote">' + S.trees.repos[0].more + ' more are not shown.</p>' : ''));
  }
  async function readTrees() {
    try { S.trees = await FILES_API.trees(job); } catch (e) { /* without them the one folder is shown, as before */ }
    if (S.trees && S.trees.reading && !dead && (S.treePolls || 0) < 6) { S.treePolls = (S.treePolls || 0) + 1; setTimeout(function() { if (!dead) readTrees(); }, 2000); }
    paint();
  }
  function picking(on) { S.picking = on; paint(); if (on) { var c = where.querySelector('[aria-current]') || where.querySelector('.fx-tree'); if (c) c.focus({ preventScroll: true }); readTrees(); } else where.querySelector('.fx-pick').focus({ preventScroll: true }); }
  function toTree(id) {
    S.picking = false; never();
    if (filesSwitch(S, id === filesHome(S) ? '' : id)) { clearTimeout(findTimer); clearTimeout(wordTimer); clearTimeout(timer); field.value = S.q; paint(); box.tree.scrollTop = S.top.tree; box.changes.scrollTop = S.top.changes; again(); resume(); }
    paint(); where.querySelector('.fx-pick').focus({ preventScroll: true });
  }
  // an answer for a worktree that is not shown any more is dropped: it is read again when it is shown
  async function load() {
    var of = S.tree;
    try { var got = await FILES_API.changed(job, of); if (S.tree !== of) return; S.info = got; S.error = ''; if (!of) filesOwnTabs(S, got.tree); if (filesRestore(S).length) seen(); }
    catch (e) { if (S.tree !== of) return; if (!S.info) S.error = 'The changes could not be read.'; }   // what was read before stays
    if (FILES.open === job && S.view && (S.view.tree || '') === of && S.view.mode === 'change' && !S.view.diff && fileHasChange(S, S.view)) { filePaint(); fileReadChange(job, S.view); }
    if (S.info && S.info.reading && S.polls++ < 6) { clearTimeout(timer); timer = setTimeout(load, 2000); }
    paint();
  }
  async function dir(path) {
    var of = S.tree;
    try { var d = await FILES_API.file(job, path, 0, 0, false, of); if (S.tree !== of) return; S.dirs[path] = d && d.kind === 'folder' ? d : { error: (d && d.why) || 'It is not there any more.' }; }
    catch (e) { if (S.tree !== of) return; if (!S.dirs[path] || S.dirs[path].error) S.dirs[path] = { error: 'It could not be read.' }; }
    paint();
  }
  // everything that is open is read again; what stands there stays until the answer is in
  // the newest are read again and joined to the earlier ones that were asked for; a server without them says nothing
  async function log(earlier) {
    var have = S.commits, of = S.tree; if (earlier && have) { if (have.busy) return; have.busy = true; paint(); }
    try {
      var got = await FILES_API.commits(job, earlier && have ? have.list.length : 0, of), list = got.commits || [];
      if (S.tree !== of) { if (have) have.busy = false; return; }
      if (earlier && have) S.commits = { list: have.list.concat(list.filter(function(c) { return !have.list.some(function(h) { return h.id === c.id; }); })), more: got.more };
      else { var at = have && list.length ? have.list.findIndex(function(c) { return c.id === list[list.length - 1].id; }) : -1; S.commits = at >= 0 ? { list: list.concat(have.list.slice(at + 1)), more: have.more } : { list: list, more: got.more }; }
    } catch (e) { if (have) have.busy = false; }
    paint();
  }
  async function commit(id) {
    var of = S.tree, all = S.commit;   // the answer goes where it was asked for
    try { all[id] = await FILES_API.commit(job, id, of); } catch (e) { all[id] = { error: 'It could not be read.' }; }
    paint();
  }
  function unfold(id, on) { S.unfolded[id] = on; if (on && (!S.commit[id] || S.commit[id].error)) { delete S.commit[id]; commit(id); } paint(); }
  function again() { readTrees(); load(); log(); dir('.'); seen(); }
  function seen() { Object.keys(S.open).forEach(function(p) { if (S.open[p] && filesSeen(p)) dir(p); }); }
  // the folders above a file are opened and the file is shown; not into caches and packages, which are left out here
  function reveal(path) {
    var up = [], d = filesDirOf(path); for (; d; d = filesDirOf(d)) up.push(d);
    if (path.split('/').some(function(n) { return FILES_QUIET.test(n); })) return;
    S.reveal = path; up.reverse().forEach(function(p) { S.open[p] = true; if (!S.dirs[p] || S.dirs[p].error) { delete S.dirs[p]; dir(p); } });
    if (up.length) filesKeepFolders(S); paint();
  }
  // ── A new file or folder, another name ──
  var naming = null, form = host.querySelector('.fx-make');
  // the file or folder the list stands at, or null
  function chosen() { return rows.tree.find(function(r) { return (r.kind === 'file' || r.kind === 'folder') && r.path === S.at.tree; }) || null; }
  // it goes where the list stands: into the chosen folder, or beside the chosen file
  function makeNew(kind) { var r = chosen(); ask({ kind: kind, dir: !r ? '' : r.kind === 'folder' ? r.path : filesDirOf(r.path) }); }
  function rename() { var r = chosen(); if (r) ask({ kind: 'rename', of: r.kind, path: r.path, dir: filesDirOf(r.path), name: r.name }); }
  function ask(n) {
    naming = n; n.tree = S.tree;
    var what = n.kind === 'rename' ? 'Rename ' + n.name : (n.kind === 'folder' ? 'New folder' : 'New file') + (n.dir ? ' in ' + n.dir : ' at the top');
    form.innerHTML = '<label for="fx-newname" title="' + filesEsc(what) + '">' + filesEsc(what) + '</label><div><input id="fx-newname" class="fp-q" type="text" spellcheck="false" maxlength="255" aria-describedby="fx-newsaid"><button type="submit" class="fv-copy">' + (n.kind === 'rename' ? 'Rename' : 'Create') + '</button><button type="button" class="fv-copy" data-fx-never>Cancel</button></div><p id="fx-newsaid" role="alert"></p>';
    form.hidden = false; var f = form.querySelector('input'); f.value = n.name || ''; f.focus({ preventScroll: true });
    var dot = (n.name || '').lastIndexOf('.'); if (n.name) f.setSelectionRange(0, n.of === 'file' && dot > 0 ? dot : n.name.length);
  }
  function never(back) { naming = null; form.hidden = true; form.innerHTML = ''; if (back) box.tree.focus({ preventScroll: true }); }
  function under(path, old) { return path === old || path.indexOf(old + '/') === 0; }
  async function onSubmit(e) {
    if (e.target !== form) return; e.preventDefault();
    var n = naming, name = form.querySelector('input').value.trim(), said = form.querySelector('[role=alert]'), go = form.querySelector('[type=submit]'); if (!n || n.busy) return;
    if (!name) { said.textContent = 'Give it a name.'; return; }
    var mine = function(v) { return v.own && !v.given && !v.commit && !v.set && (v.tree || '') === n.tree; };
    if (n.kind === 'rename' && S.tabs.some(function(v) { return mine(v) && v.draft != null && under(v.path, n.path); })) { said.textContent = 'It is open with words that are not saved. Save them first.'; return; }
    n.busy = go.disabled = true; said.textContent = '';
    var got = await (n.kind === 'rename' ? FILES_API.post(job, 'rename', { path: n.path, name: name, tree: n.tree }) : FILES_API.post(job, 'new', { path: (n.dir ? n.dir + '/' : '') + name, kind: n.kind, tree: n.tree }));
    n.busy = false; if (got.ok && n.kind === 'rename') filesMoved(job, n.tree, n.path, got.path, mine);
    if (dead || naming !== n) { if (!dead) again(); return; }
    if (!got.ok) { go.disabled = false; said.textContent = got.detail || 'It was refused.'; form.querySelector('input').focus({ preventScroll: true }); return; }
    never(got.kind === 'folder' || n.kind === 'rename'); if (S.tree !== n.tree) return;
    S.at.tree = got.path; if (got.kind === 'folder' && n.kind !== 'rename') S.open[got.path] = true;
    reveal(got.path); dir(n.dir || '.'); if (got.kind === 'folder' && S.open[got.path]) dir(got.path); load();
    if (got.kind === 'file' && n.kind !== 'rename') fileOpen(job, got.path, { mode: 'file', own: true, tree: S.tree, from: 'list' });
  }
  function foldAll() { var at = S.at.tree; S.open = {}; S.reveal = ''; if (at.charAt(0) !== ':') S.at.tree = at.split('/')[0]; filesKeepFolders(S); box.tree.scrollTop = 0; paint(); box.tree.focus({ preventScroll: true }); }
  function whole(path) { S.whole[path] = true; paint(); }
  function filesSeen(p) { for (var d = filesDirOf(p); d; d = filesDirOf(d)) if (!S.open[d]) return false; return true; }
  function fold(path, on) { S.open[path] = on; S.reveal = ''; filesKeepFolders(S); if (on && (!S.dirs[path] || S.dirs[path].error)) { delete S.dirs[path]; dir(path); } paint(); }
  function show(part) {   // the chosen row in view, moving no more than it must
    var el = box[part], h = height(), i = rows[part].findIndex(function(r) { return (r.key || r.path) && (r.key || r.path) === S.at[part]; }); if (i < 0) return;
    if (i * h < el.scrollTop) el.scrollTop = i * h; else if ((i + 1) * h > el.scrollTop + el.clientHeight) el.scrollTop = (i + 1) * h - el.clientHeight;
  }
  function choose(part, path) { S.at[part] = path; show(part); slice(part); if (part === 'tree') host.querySelector('[data-fx-rename]').hidden = !chosen(); }
  function open(path, mode, of) { S.part = mode === 'change' ? 'changes' : 'tree'; var c = of && S.commits && S.commits.list.find(function(x) { return x.id === of; }); fileOpen(job, path, { mode: mode, own: true, tree: S.tree, from: 'list', commit: of, title: c && c.title }); }
  function find(q) {
    var was = !!S.q.trim(); S.q = q; S.enter = false; clearTimeout(findTimer); clearTimeout(wordTimer);
    if (!was && q.trim()) S.top.before = box.tree.scrollTop;
    if (!q.trim()) { S.found = null; S.words = null; S.shut = {}; S.names = false; paint(); if (was) box.tree.scrollTop = S.top.before || 0; return; }
    if (!was) { S.found = null; S.words = null; }
    if (q.trim().length < FILES_WORDS_MIN) S.words = null;
    paint(); var of = S.tree, here = function() { return !dead && S.q === q && S.tree === of; };
    findTimer = setTimeout(async function() {
      var got; try { got = await FILES_API.find(job, q, of); got = { q: q, found: (got && got.found) || [], more: (got && got.more) || 0 }; } catch (e) { got = { q: q, found: [], more: 0, error: true }; }
      if (!here()) return;
      S.found = got; S.names = false; S.at.tree = got.found.length ? got.found[0].path : ''; box.tree.scrollTop = 0; paint();
      if (S.enter && got.found.length) act(rows.tree[0]);
    }, 150);
    // the text is read a little later: a name is mostly enough, and it stands first
    if (q.trim().length >= FILES_WORDS_MIN) wordTimer = setTimeout(async function() {
      var got; try { got = await FILES_API.words(job, q.trim(), of); got = { q: q.trim(), files: (got && got.files) || [], more: (got && got.more) || 0, part: !!(got && got.part) }; } catch (e) { got = { files: [], error: true }; }
      if (!here()) return;
      S.words = got; S.shut = {}; if (!S.at.tree && S.found && !S.found.found.length && got.files.length) S.at.tree = 'w:' + got.files[0].path + ':' + got.files[0].lines[0].line;
      paint();
    }, 300);
  }
  // a search that was under way when the list was put away is asked again
  function resume() { if (S.q.trim() && (!S.found || (!S.words && S.q.trim().length >= FILES_WORDS_MIN))) find(S.q); }
  // what Enter or a press does with one row of what was found
  function act(r) {
    S.enter = false; if (!r) return; S.at.tree = r.key || r.path;
    if (r.kind === 'names') { S.names = true; S.at.tree = S.found.found[FILES_NAMES_FIRST].path; paint(); }
    else if (r.kind === 'holds') { S.shut[r.path] = r.open; paint(); }
    else { var quick = S.quick && r.kind === 'file'; S.quick = false; if (quick) leave();   // the lines of a text stay, to go on from one to the next
      S.part = 'tree'; fileOpen(job, r.path, { mode: 'file', own: true, tree: S.tree, from: 'list', line: r.line }); if (quick) { var el = document.getElementById('fileview'); if (el) el.focus({ preventScroll: true }); } }
  }
  function leave() { S.quick = false; field.value = ''; find(''); }
  // Ctrl+P: the field, ready for a name; the file it opens gets the keys, and the tree is whole again
  function quick() { S.quick = true; field.focus({ preventScroll: true }); field.select(); }
  function quietly() { S.all = !S.all; paint(); }
  function onClick(e) {
    var t = e.target.closest && e.target.closest('[data-fx-fold], [data-fp-again], [data-fp-retry], [data-fp-folder], [data-fp-open], [data-fx-commit], [data-fx-earlier], [data-fx-commitagain], [data-fx-quiet], [data-fx-rest], [data-fx-foldall], [data-fx-new], [data-fx-rename], [data-fx-never], [data-fx-names], [data-fx-holds], [data-fx-line], [data-fx-pick], [data-fx-tree]'); if (!t || !host.contains(t)) return;
    var d = t.dataset, sec = t.closest('[data-fx-part]'), part = sec && sec.dataset.fxPart;
    if (t.hasAttribute('data-fx-pick')) picking(!S.picking);
    else if (d.fxTree) toTree(d.fxTree);
    else if (d.fxNew) makeNew(d.fxNew);
    else if (t.hasAttribute('data-fx-rename')) rename();
    else if (t.hasAttribute('data-fx-never')) never(true);
    else if (t.hasAttribute('data-fx-foldall')) foldAll();
    else if (part === 'tree' && (t.hasAttribute('data-fx-names') || d.fxHolds || d.fxLine)) { box.tree.focus({ preventScroll: true }); act(rows.tree[Number(t.id.split('-').pop())]); }
    else if (d.fxRest) { box.tree.focus({ preventScroll: true }); whole(d.fxRest); }
    else if (d.fxFold && single()) { S.one = isOpen(d.fxFold) ? (d.fxFold === 'tree' ? 'changes' : 'tree') : d.fxFold; divide(); paint(); }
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
    if (where.contains(e.target)) {   // up and down through the worktrees, Escape shuts the list
      var all = Array.from(where.querySelectorAll('.fx-tree')), n0 = all.indexOf(e.target);
      if (e.key === 'Escape' && S.picking) { e.preventDefault(); e.stopPropagation(); picking(false); }
      else if (e.key === 'ArrowDown') { e.preventDefault(); if (!S.picking) picking(true); else if (all[n0 + 1]) all[n0 + 1].focus(); }
      else if (e.key === 'ArrowUp' && S.picking) { e.preventDefault(); (all[n0 - 1] || where.querySelector('.fx-pick')).focus(); }
      return;
    }
    if (form.contains(e.target)) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); never(true); } return; }
    if (e.target === field) {
      if (e.key === 'Escape' && S.q) { e.preventDefault(); e.stopPropagation(); leave(); }
      else if (e.key === 'ArrowDown') { e.preventDefault(); var first = rows.tree.find(function(x) { return x.key || x.path; }); if (!S.at.tree && first) S.at.tree = first.key || first.path; S.part = 'tree'; box.tree.focus({ preventScroll: true }); choose('tree', S.at.tree); }
      else if (e.key === 'Enter' && S.q.trim()) {   // typed faster than the answer came: the best name is opened once it is there
        e.preventDefault(); if (!S.found || S.found.q !== S.q) S.enter = true; else act(rows.tree.find(function(x) { return x.path && (x.key || x.path) === S.at.tree; }));
      }
      return;
    }
    if (e.target === line) {
      if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
      e.preventDefault(); kept = filesKept({ share: kept.share + (e.key === 'ArrowUp' ? -0.05 : 0.05) }); divide(); paint(); return;
    }
    var part = e.target === box.tree ? 'tree' : e.target === box.changes ? 'changes' : ''; if (!part) return;
    var list = rows[part].filter(function(r) { return r.key || r.path; }); if (!list.length) return;
    var i = list.findIndex(function(r) { return (r.key || r.path) === S.at[part]; }), r = list[i], folds = r && (r.kind === 'folder' || r.kind === 'commit' || r.kind === 'holds'), turn = function(on) { if (r.kind === 'holds') act(r); else if (r.kind === 'commit') unfold(r.key, on); else fold(r.path, on); }, page = Math.max(1, Math.floor(box[part].clientHeight / height()) - 1), to = null;
    if (e.key === 'F2' && part === 'tree' && chosen()) { e.preventDefault(); rename(); return; }
    if (e.key === 'ArrowDown') to = i + 1; else if (e.key === 'ArrowUp') to = i < 0 ? list.length - 1 : i - 1;
    else if (e.key === 'Home') to = 0; else if (e.key === 'End') to = list.length - 1; else if (e.key === 'PageDown') to = i + page; else if (e.key === 'PageUp') to = i - page;
    else if ((e.key === 'Enter' || e.key === ' ') && r) { e.preventDefault(); if (folds) turn(!r.open); else if (r.kind === 'more') log(true); else if (r.kind === 'quiet') quietly(); else if (r.kind === 'rest') whole(r.of); else if (r.kind === 'names' || r.kind === 'line') act(r); else open(r.path, part === 'changes' ? 'change' : 'file', r.commit); return; }
    else if (e.key === 'ArrowRight' && folds) { if (!r.open) { e.preventDefault(); turn(true); return; } to = list[i + 1] && list[i + 1].depth > r.depth ? i + 1 : i; }
    else if (e.key === 'ArrowLeft' && r && (r.kind === 'holds' || r.kind === 'line')) { if (r.open) { e.preventDefault(); turn(false); return; } to = r.of ? list.findIndex(function(x) { return x.key === r.of; }) : i; }
    else if (e.key === 'ArrowLeft' && r && !S.q.trim()) { if (r.open) { e.preventDefault(); turn(false); return; } var up = part === 'tree' ? (r.kind === 'rest' ? (r.of === '.' ? '' : r.of) : filesDirOf(r.path || '')) : r.commit; to = up ? list.findIndex(function(x) { return (x.key || x.path) === up; }) : i; }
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
  var wired = { submit: onSubmit, click: onClick, input: onInput, keydown: onKey, pointerdown: onDown, dblclick: onDouble };
  Object.keys(wired).forEach(function(k) { host.addEventListener(k, wired[k]); }); host.addEventListener('scroll', onScroll, true);
  divide(); paint(); box.tree.scrollTop = S.top.tree; box.changes.scrollTop = S.top.changes; again(); resume();
  // a list that was hidden or another size is drawn for the room it has now, at the place it was left
  if (typeof ResizeObserver === 'function') { watch = new ResizeObserver(function() { var was = short; if (single() !== was) divide(); if (!box.tree.clientHeight && !box.changes.clientHeight) return; ['tree', 'changes'].forEach(function(p) { if (box[p].clientHeight && box[p].scrollTop !== S.top[p]) box[p].scrollTop = S.top[p]; }); slice('tree'); slice('changes'); }); watch.observe(fx); watch.observe(box.tree); watch.observe(box.changes); }
  quiet = setInterval(function() { if (!document.hidden && fx.offsetParent) again(); }, 20000);
  var api = {
    open: function(path, at) { fileOpen(job, path, { line: at, own: true, tree: S.tree }); }, refresh: again, paint: paint, job: job, reveal: reveal, quick: quick,
    destroy: function() { dead = true; if (FILES.mounted === api) FILES.mounted = null; if (watch) watch.disconnect(); clearInterval(quiet); clearTimeout(timer); clearTimeout(findTimer); clearTimeout(wordTimer); Object.keys(wired).forEach(function(k) { host.removeEventListener(k, wired[k]); }); host.removeEventListener('scroll', onScroll, true); },
  };
  FILES.mounted = api; return api;
}

// a file or folder has another name: the open tabs and the open folders go by it from now on
function filesMoved(job, tree, old, now, mine) {
  var S = filesState(job), F = filesOf(S, tree), to = function(p) { return p === old ? now : p.indexOf(old + '/') === 0 ? now + p.slice(old.length) : p; };
  S.tabs.forEach(function(v) { if (!mine(v) || to(v.path) === v.path) return; v.path = to(v.path); v.data = null; v.diff = null; v.called = ''; v.step = null; v.hist = v.did = null; if (v.mode === 'change') v.mode = 'file'; if (S.view === v && FILES.open === job) { filePaint(); fileRead(job, v); if (v.mode === 'history') fileReadHistory(job, v); } });
  ['open', 'whole', 'dirs'].forEach(function(k) { var next = {}; Object.keys(F[k]).forEach(function(p) { next[to(p)] = F[k][p]; }); F[k] = next; });
  filesKeepFolders(S); fileTold();
}

// ── One file drawn: its change, or the file itself ──────────────────────────
function filesDiffHtml(v) {
  var d = v.diff; if (v.diffError) return '<p class="home-result bad" role="alert">' + filesEsc(v.diffError) + '</p>';
  if (!d) return '<p class="home-quiet" role="status">Loading…</p>';
  var one = (d.diffs || []).find(function(x) { return x.path === v.path; }) || (d.diffs || [])[0];
  if (d.why) return '<p class="home-quiet">' + filesEsc(d.why) + '</p>';
  if (one && one.why && !(one.hunks || []).length) return '<p class="home-quiet">Its lines are not shown here. ' + filesEsc(one.why) + '</p>';
  if (!one || !(one.hunks || []).length) return '<p class="home-quiet">There is no change to show.</p>';
  var html = one.hunks.map(function(h, hi) {
    var texts = h.lines.map(function(l) { return l.slice(1); }), coloured = filesCode(texts.join('\n'), v.path), o = h.old, n = h.new, known = n > 0 || o > 0;
    return (hi ? '<div class="df-gap" aria-hidden="true">\u22EF</div>' : '') + h.lines.map(function(l, i) {
      var k = l.charAt(0), num = k === '-' ? o : n;
      if (k === '+') n++; else if (k === '-') o++; else { n++; o++; }
      return '<div class="df-line ' + (k === '+' ? 'add' : k === '-' ? 'del' : 'ctx') + '" data-n="' + (known ? num : '') + '"><span class="df-sign" aria-hidden="true">' + (k === ' ' ? '' : k === '-' ? '\u2212' : '+') + '</span>' + coloured[i] + '</div>';
    }).join('');
  }).join('');
  return '<div class="df-code diff" tabindex="0" role="group" aria-label="The change">' + html + '</div>' + (d.new_file ? '<p class="home-quiet">This file is new.</p>' : '') + (d.more ? '<p class="home-quiet">' + d.more + ' more lines are not shown.</p>' : '');
}
// the commits that touched the file, one line each; the pressed one's change stands in the same tab, under its title
function filesHistoryHtml(v) {
  var h = v.hist, c = v.did, again = ' <button type="button" class="home-act" data-fv-hist="again">Try again</button>', note = function(t) { return '<p class="home-quiet">' + filesEsc(t) + '</p>'; };
  if (c) return '<div class="fv-did"><button type="button" class="fv-copy" data-fv-hist="list">\u2039 All commits</button><p class="fv-didsay"><b>' + filesEsc(c.title || 'No words') + '</b><span>' + filesEsc([c.who, filesWhen(c.when), c.path ? 'then called ' + c.path : ''].filter(Boolean).join(', ')) + '</span></p></div><div class="fv-part">' + filesDiffHtml({ path: c.path || v.path, diff: c.diff, diffError: c.diffError }) + '</div>';
  if (!h || (!h.list.length && h.busy)) return '<p class="home-quiet" role="status">Loading…</p>';
  if (h.error && !h.list.length) return '<p class="home-result bad" role="alert">' + filesEsc(h.error) + again + '</p>';
  if (h.why) return note(h.why);
  return (h.list.length ? '<ol class="fv-hist">' + h.list.map(function(x, i) {
    return '<li><button type="button" class="fv-commit" data-fv-hist="' + i + '" title="' + filesEsc(x.title || 'No words') + '"><span class="fv-when" title="' + filesEsc(filesWhen(x.when)) + '">' + filesEsc(filesAgo(x.when)) + '</span><span class="fv-who">' + filesEsc(x.who || '') + '</span><span class="fv-what">' + filesEsc(x.title || 'No words') + '</span></button></li>';
  }).join('') + '</ol>' : h.part || h.hidden ? '' : note('No commit has touched this file yet.')) +
    (h.hidden ? note(h.hidden + ' not named: they may hold keys or passwords.') : '') + (h.part ? note('Git ran out of time: there may be more.') : '') +
    (h.error ? '<p class="home-result bad" role="alert">' + filesEsc(h.error) + again + '</p>' : h.more ? '<p><button type="button" class="home-act" data-fv-hist="more"' + (h.busy ? ' aria-busy="true"' : '') + '>' + (h.busy ? 'Loading…' : 'Earlier commits') + '</button></p>' : '');
}
function filesFileHtml(v) {
  var d = v.data;
  if (v.error) return '<p class="home-result bad" role="alert">' + filesEsc(v.error) + ' <button type="button" class="home-act" data-fv-again>Try again</button></p>';
  if (!d) return '<p class="home-quiet" role="status">Loading…</p>';
  if (d.kind === 'missing') return '<p class="home-quiet">That is not there any more.</p>';
  if (d.kind === 'not_shown') return '<p class="home-quiet">' + filesEsc(d.why || 'It is not shown here.') + '</p>';
  if (d.kind === 'image') return '<button type="button" class="talk-img df-img" data-talk-img="' + filesEsc(d.image_url) + '" aria-label="Enlarge"><img src="' + filesEsc(d.image_url) + '" alt="' + filesEsc(fileCalled(v)) + '"></button>';
  if (d.kind === 'pdf') return '<p class="home-quiet">This is a PDF. It is saved to your computer, and you open it there. <a class="home-act" download href="' + filesEsc(d.download_url || FILES_API.base(v.job) + '/file?download=1&' + (v.own ? 'files=1&' + (v.tree ? 'tree=' + encodeURIComponent(v.tree) + '&' : '') : '') + 'path=' + encodeURIComponent(v.path)) + '">Save it</a></p>';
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
// one change made of what several steps did to the same file, in their order
function fileStepDiff(path, diffs) {
  var sum = function(k) { return diffs.reduce(function(n, d) { return n + (d[k] || 0); }, 0); };
  return { diffs: [{ path: path, why: (diffs.find(function(d) { return d.why; }) || {}).why, hunks: [].concat.apply([], diffs.map(function(d) { return d.hunks || []; })) }], new_file: !!diffs[0].new_file, more: sum('more'), added: sum('added'), removed: sum('removed') };
}
// what several files became in one stretch of the chat, under each other; a name opens that file's own tab
function filesSetHtml(v) {
  return v.set.files.map(function(f, i) {
    var d = fileStepDiff(f.path, f.diffs), name = typeof stepsShortPath === 'function' ? stepsShortPath(f.path) : f.path;
    return '<h3 class="fv-file"><button type="button" class="fv-goto" data-fv-file="' + i + '" title="' + filesEsc(f.path) + '">' + filesEsc(name) + '</button><span class="fx-count">' + (d.added ? '<span class="fp-add">+' + d.added + '</span>' : '') + (d.removed ? '<span class="fp-del">\u2212' + d.removed + '</span>' : '') + '</span></h3><div class="fv-part">' + filesDiffHtml({ path: f.path, diff: d }) + '</div>';
  }).join('') + (v.set.others.length ? '<p class="home-quiet">Changed too, without a record of the lines: ' + v.set.others.map(filesEsc).join(', ') + '</p>' : '');
}
function filesIsChanged(S, path) { return filesOpen(S).some(function(c) { return c.path === path; }); }
// a file as it is and what one commit did to it are two tabs
// the same path in two worktrees is two files
function fileKey(v) { return v.set ? 'set:' + v.set.at : (v.tree ? v.tree + '|' : '') + (v.commit ? v.commit + ':' : v.given ? 'given:' : '') + v.path; }
function fileHasChange(S, v) { return !!v.commit || !!v.set || !!v.step || (v.own && filesIsChanged(filesOf(S, v.tree), v.path)); }
// a file of the folder the agent works in has a history, unless that folder is known to have no git
function fileHasHistory(S, v) { var i = v.own && !v.given && !v.set && filesOf(S, v.tree).info; return !!v.own && !v.given && !v.set && !(i && i.git === false) && !(v.data && v.data.kind === 'folder'); }
// what the tab shows: 'change', 'file' or 'history'; one that is not to be had is the file
function fileShows(S, v) { return v.mode === 'change' && fileHasChange(S, v) ? 'change' : v.mode === 'history' && fileHasHistory(S, v) ? 'history' : 'file'; }
function filesSize(n) { n = Number(n); if (!isFinite(n) || n < 0) return ''; return n < 1024 ? n + ' B' : n < 1048576 ? Math.round(n / 1024) + ' KB' : (n / 1048576).toFixed(1) + ' MB'; }
// what a file is called: a document sent in the chat keeps the name it was sent with
function fileCalled(v) { return v.called || filesName(v.path); }
function fileShort(v, max) { return v.called && typeof talkCutName === 'function' ? talkCutName(v.called, max) : fileCalled(v); }
// the opened files of one agent, last opened last: [{key, name, path, on}]
function filesTabs(job) {
  var S = FILES.by[job]; if (!S) return [];
  return S.tabs.map(function(v) { return { key: fileKey(v), name: fileShort(v, 28), path: (v.called || v.path) + (v.title ? ', ' + v.title : '') + (filesTreeName(S, v.tree) ? ', in ' + filesTreeName(S, v.tree) : ''), dirty: v.draft != null, asked: !!v.asked, on: FILES.open === job && S.view === v }; });
}
// the same as tabs in the row under the agent's name, each with an x
function filesTabsHtml(job) {
  return filesTabs(job).map(function(t) {
    var name = filesEsc(t.name), key = filesEsc(t.key);
    return '<span class="hd-tab fv-tab"' + (t.on ? ' data-on' : '') + '><button type="button" class="fv-tabname" data-fv-tab="' + key + '" title="' + filesEsc(t.path) + '"' + (t.on ? ' aria-current="page"' : '') + '>' + name + (t.dirty ? '<span class="fv-dirty" title="Not saved">\u2022</span>' : '') + '</button><button type="button" class="fv-x' + (t.asked ? ' asked' : '') + '" data-fv-x="' + key + '" aria-label="' + (t.asked ? 'Not saved. Close ' + name + ' anyway' : 'Close ' + name) + '">' + (t.asked ? 'Not saved. Close anyway?' : '\u00d7') + '</button></span>';
  }).join('');
}
function fileTab(job, key) { var t = filesState(job).tabs.find(function(v) { return fileKey(v) === key; }); if (t) fileOpen(job, t.path, { own: t.own, tree: t.tree, commit: t.commit, title: t.title, text: t.given ? t.data.text : undefined, set: t.set }); }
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
  var v = FILES.open && filesState(FILES.open).view; if (!v || v.given || v.set) return {};
  return { p: v.path, pm: v.mode === 'change' || v.mode === 'history' ? v.mode : null, pc: v.commit || null, pt: v.tree || null };
}
function fileApply(a) {
  if (!a.p) { fileClose(true); return; }
  var here = fileHere(), job = String(a.open || '').replace(/^agent:/, ''); if (!job || job === a.open) return;
  if (FILES.open !== job || here.p !== a.p || (here.pc || '') !== (a.pc || '') || (here.pm || '') !== (a.pm || '') || (here.pt || '') !== (a.pt || '')) fileOpen(job, a.p, { tree: a.pt || '', own: !/^[/~]/.test(a.p), mode: a.pm || 'file', commit: a.pc || undefined });
}
function fileHeadHtml(S, v) {
  var said = v.set || v.step, place = said ? '<button type="button" class="fv-copy fv-place" data-fv-place title="Where this was changed in the conversation">Show in chat</button>' : '';
  var changed = fileHasChange(S, v), shows = fileShows(S, v), change = shows === 'change', past = fileHasHistory(S, v), dir = v.called ? '' : filesDirOf(v.path), d = v.data;
  return '<button type="button" class="hd-icon fv-back" data-fv-close aria-label="Back to the conversation">\u2039</button>' +
    '<h2 id="fv-title" class="fv-path" title="' + filesEsc(v.called || v.path) + '">' + (dir ? '<span class="fv-dir">' + filesEsc(dir) + '/</span>' : '') + '<span class="fv-name">' + filesEsc(fileShort(v, 60)) + '</span></h2>' + (v.tree ? '<span class="fv-tree" title="The worktree it is read from">in ' + filesEsc(filesTreeName(S, v.tree) || 'another worktree') + '</span>' : '') +
    '<span class="fv-size" title="' + filesEsc(v.title || '') + '">' + (change ? filesEsc(said ? 'Changed in the chat' + (said.when && typeof stepsClock === 'function' ? ', ' + stepsClock(said.when) : '') : v.title || (v.commit ? '' : 'Not committed yet')) : d && d.size != null && d.kind !== 'folder' ? filesEsc(filesSize(d.size)) : '') + '</span>' +
    ((changed || past) && !v.set ? '<span class="fp-switch" role="group" aria-label="What to show">' + [changed && ['change', 'Change'], ['file', 'File'], past && ['history', 'History']].filter(Boolean).map(function(m) { return '<button type="button" data-fv-mode="' + m[0] + '" aria-pressed="' + (shows === m[0]) + '">' + m[1] + '</button>'; }).join('') + '</span>' : '') +
    '<span class="fv-tools"></span>' + place + (v.given || v.set ? '' : '<button type="button" class="fv-copy" data-fv-copy>Copy path</button>');
}
function filePaint() {
  var S = FILES.open && filesState(FILES.open), v = S && S.view, el = v && fileFrame(); if (!el) return;
  var body = el.querySelector('.fv-body'), shows = fileShows(S, v), change = shows === 'change', past = shows === 'history', place = fileKey(v) + '|' + (change ? 'change' : past ? 'history' + (v.did ? ':' + v.did.id : '') : 'file' + (v.page || 0));
  if (FILES.shown && FILES.shown.v.top && el.dataset.place === FILES.shown.place) FILES.shown.v.top[FILES.shown.place] = body.scrollTop;
  var head = fileHeadHtml(S, v), html = v.set ? filesSetHtml(v) : change ? filesDiffHtml(v) : past ? filesHistoryHtml(v) : filesFileHtml(v), held = document.activeElement && el.contains(document.activeElement) ? document.activeElement.dataset : {}, focus = held.fvMode;
  if (FILES.headSaid !== head || !el.querySelector('.fv-path')) {
    // the editor's own buttons stay when the head around them is drawn anew (a save makes a change, and the switch appears)
    var tools = v.editing && FILES.shown && FILES.shown.v === v && el.dataset.place === place && el.querySelector('.fv-tools');
    el.querySelector('.fv-head').innerHTML = head; FILES.headSaid = head; if (tools) el.querySelector('.fv-tools').replaceWith(tools);
  }
  // the editor (editor.js) may take over a text file; while it does, the text under it is left alone
  var fresh = FILES.shown == null || FILES.shown.v !== v || el.dataset.place !== place;
  if (fresh || (!v.editing && FILES.bodySaid !== html)) {
    body.innerHTML = html; FILES.bodySaid = html; body.scrollTop = v.top[place] || 0; v.editing = false;
    if (!change && !past && !v.commit && !v.given && v.data && v.data.kind === 'text' && typeof fileEditor === 'function') { var made = fileEditor(body, v, FILES.open); if (made && made.then) made.then(function() { fileToLine(v); }); }
  }
  el.dataset.place = place; FILES.shown = { v: v, place: place };
  if (focus) { var b = el.querySelector('[data-fv-mode="' + focus + '"]'); if (b) b.focus(); }
  if (held.fvHist != null && !el.contains(document.activeElement)) fileHistFocus(el, v, held.fvHist);
  var hit = shows === 'file' && v.line && !v.found && body.querySelector('.df-line.hit'); if (hit) { v.found = true; body.scrollTop = Math.max(0, hit.offsetTop - body.clientHeight / 2); }
}
// the keyboard stays in the history: on the way back when a commit is open, on the row it came from when the list is there again
function fileHistFocus(el, v, was) {
  var to = v.did ? 'list' : was === 'list' ? String(v.didAt || 0) : was === 'more' && !v.hist.busy ? String(v.histAt || 0) : was, b = el.querySelector('[data-fv-hist="' + to + '"]') || el;
  b.focus({ preventScroll: was === 'list' || b === el });
}
// the editor stands in place of the text a moment after it: it is brought to the line that was asked for, once
function fileToLine(v) {
  var ed = v.editing && v.editor && v.editor.api, S = FILES.open && filesState(FILES.open); if (!v.goes || !ed || !ed.goto || !S || S.view !== v) return;
  var line = v.goes; v.goes = 0; setTimeout(function() { ed.goto(line); }, 0);
}
// the list marks the open file, the row of tabs and the address follow
function fileTold() {
  if (FILES.mounted) FILES.mounted.paint();
  if (typeof talkStripPaint === 'function') talkStripPaint();
  if (typeof talkAddressPush === 'function') talkAddressPush();
}
// the list opens the folders above the file that was opened
function fileReveal(job, v) {
  var S = filesState(job), m = FILES.mounted; if (!m || m.job !== job || !v.own || v.given || v.commit || (v.tree || '') !== S.tree) return;
  if (!filesOpen(S).some(function(c) { return c.path === v.path && c.state === 'removed'; })) m.reveal(v.path);
}
async function fileRead(job, v, page) {
  var S = filesState(job), here = function() { return S.tabs.indexOf(v) >= 0; };
  try {
    var ask = function(own) { return FILES_API.file(job, v.path, v.line && page == null ? v.line : 0, page, !own, v.tree); }, d = null, mine = false;
    // a short path from the chat: the folder the agent works in now is looked in first, then the place it was said in
    if (!v.own && !/^[/~]/.test(v.path)) { try { d = await ask(true); } catch (e) { d = null; } if (d && ['text', 'image', 'pdf', 'folder'].indexOf(d.kind) < 0) d = null; }
    if (d) mine = true; else d = await ask(v.own);
    if (!here()) return; v.data = d; v.error = ''; v.page = d.page || 0;
    if (d.given_name && v.called !== d.given_name) { v.called = d.given_name; if (S.view === v) fileTold(); else if (typeof talkStripPaint === 'function') talkStripPaint(); }
    // where the worktrees lie is asked once when the list of files was never open
    if (!v.own && /^\//.test(String(d.path || '')) && !S.trees && !filesOf(S, '').info) { try { S.trees = await FILES_API.trees(job); } catch (e) { /* its whole path stands there then */ } if (!here()) return; }
    // a path from the chat that lies in the folder the agent works in is the same file as in the list
    var place = filesPlace(S, String(d.path || '')), inside = !!place;
    if (!v.own && (mine || inside) && d.kind !== 'folder') {
      var rel = inside ? place.path : v.path, tree = inside ? place.tree : '', twin = S.tabs.find(function(t) { return t !== v && t.own && !t.commit && t.path === rel && (t.tree || '') === tree; });
      if (twin) { S.tabs = S.tabs.filter(function(t) { return t !== twin; }); if (v.draft == null) v.draft = twin.draft; if (!v.step && twin.step) v.step = twin.step; }
      v.path = rel; v.tree = tree; v.own = true; if (S.view === v) { fileReveal(job, v); fileTold(); }
    }
  } catch (e) { if (!here()) return; v.error = ((e && e.message) || 'It could not be read.').replace(/Failed to fetch/i, 'The console did not answer.'); }
  if (S.view === v) filePaint();
}
async function fileReadChange(job, v) {
  var S = filesState(job); if (v.step) { v.diff = fileStepDiff(v.path, v.step.diffs); v.diffError = ''; if (S.view === v) filePaint(); return; }
  try { v.diff = await FILES_API.diff(job, v.path, v.commit, v.tree); v.diffError = ''; } catch (e) { v.diffError = (e && e.message) || 'The change could not be read.'; }
  if (S.view === v) filePaint();
}
// what: undefined reads the newest again, 'more' the next ones back
async function fileReadHistory(job, v, more) {
  var S = filesState(job), old = v.hist, path = v.path, tree = v.tree; if (old && old.busy) return;
  var h = v.hist = { list: more && old ? old.list : (old && old.list) || [], more: !!(old && old.more), next: (old && old.next) || 0, hidden: (old && old.hidden) || 0, part: !!(old && old.part), why: '', error: '', busy: true }; v.histAt = h.list.length;
  var show = function() { if (S.view === v && FILES.open === job) filePaint(); }; show();
  try {
    var d = await FILES_API.history(job, path, more ? h.next : 0, tree); if (v.hist !== h) return;
    h.list = (more ? h.list : []).concat(d.commits || []); h.more = !!d.more; h.next = d.next || 0; h.hidden = (more ? h.hidden : 0) + (d.hidden || 0); h.part = !!d.part; h.why = d.why || '';
  } catch (e) { h.error = ((e && e.message) || 'The history could not be read.').replace(/Failed to fetch/i, 'The console did not answer.'); }
  h.busy = false; show();
}
// one commit's change of this file, in the same tab
async function fileReadDid(job, v, i) {
  var S = filesState(job), c = Object.assign({ diff: null, diffError: '' }, v.hist.list[i]); v.did = c; v.didAt = i; filePaint();
  try { c.diff = await FILES_API.diff(job, c.path || v.path, c.id, v.tree); } catch (e) { c.diffError = (e && e.message) || 'The change could not be read.'; }
  if (S.view === v && v.did === c) filePaint();
}
// opt: line, mode ('change', 'file' or 'history'), own (read from the agent's folder, or from `tree`), from ('list': where the way back leads), text (a file not sent yet),
// step (what one step of the chat did to it: {at, when, sub, diffs}), set (the same for several files in one tab: {at, when, sub, files, others})
function fileOpen(job, path, opt) {
  opt = opt || {}; path = String(path); if (!job) return;
  var S = filesState(job), own = !!opt.own, tree = (own && opt.tree) || '', place = null, called = (opt.text == null && typeof talkGiven === 'function' && talkGiven(path)) || '';
  if (!own && opt.text == null && (place = filesPlace(S, path))) { path = place.path; tree = place.tree; own = true; }
  var key = fileKey({ path: path, tree: tree, commit: opt.commit, given: opt.text != null, set: opt.set }), v = S.tabs.find(function(t) { return fileKey(t) === key; });
  if (!v) { v = { path: path, own: own, tree: tree, draft: null, editing: false, job: job, called: called, commit: opt.commit || '', title: opt.title || '', mode: 'file', line: 0, data: null, error: '', diff: null, diffError: '', top: {}, page: 0 }; S.tabs.push(v); while (S.tabs.length > FILES.tabsMax) { var old = S.tabs.findIndex(function(t) { return t !== v && t.draft == null; }); if (old < 0) break; S.tabs.splice(old, 1); } }
  if (opt.mode) v.mode = opt.mode;
  if (opt.set) { v.set = opt.set; v.mode = 'change'; v.path = path; }
  if (opt.step) { v.step = opt.step; v.diff = null; v.mode = 'change'; v.found = false; v.line = typeof stepsFirstLine === 'function' ? stepsFirstLine(opt.step.diffs[0]) : 0; }
  else if (opt.from === 'list' && v.step) { v.step = null; v.diff = null; }   // the list means the change that is not committed
  if (opt.line) { v.line = v.goes = Number(opt.line) || 0; v.mode = 'file'; v.found = false; }
  if (opt.text != null) { v.given = true; v.data = { kind: 'text', path: path, size: opt.size || opt.text.length, text: opt.text, page: 0, pages: 1, first_line: 1 }; }
  if (typeof convoClose === 'function') convoClose(true);
  FILES.from = opt.from || (FILES.open ? FILES.from : 'chat'); FILES.open = job; S.view = v;
  if (filesPhone() && typeof DET !== 'undefined') { DET.userOpen = false; if (typeof detLayout === 'function') detLayout(); }   // a phone shows one thing at a time
  fileReveal(job, v); filePaint(); fileToLine(v); fileTold();
  var el = document.getElementById('fileview'); if (el && (opt.from !== 'list' || filesPhone())) el.focus({ preventScroll: true });
  if (v.given || v.set) return;
  if (v.mode === 'change' && fileHasChange(S, v)) fileReadChange(job, v);
  if (v.mode === 'history' && !v.did && !(v.hist && v.hist.list.length > 20)) fileReadHistory(job, v);   // a longer list stays as far as it was read
  fileRead(job, v, v.data && !opt.line ? v.page : undefined);
}
// a change of the chat: one file in its own tab, several together
function fileOpenChange(job, got) {
  var one = got.files.length === 1 && !got.others.length ? got.files[0] : null, n = got.files.length + got.others.length;
  if (one) fileOpen(job, one.path, { from: 'chat', step: { at: got.at, when: got.when, sub: got.sub, diffs: one.diffs } });
  else fileOpen(job, n + ' files changed', { from: 'chat', set: got });
}
// back to the place in the chat a change came from
function filePlace(job, said) {
  var here = typeof TALK !== 'undefined' && TALK.job === job && !TALK.project && (TALK.sub ? TALK.sub.kind + ':' + TALK.sub.id : '') === (said.sub || '');
  if (here && typeof talkGoTo === 'function') { fileClose(true); fileTold(); talkGoTo(said.at); }
  else if (typeof openAddress === 'function') openAddress({ open: 'agent:' + job, v: 'chat', at: said.at, sub: said.sub || null });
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
  var v = S.tabs[i], was = S.view === v;
  if (v.draft != null && !v.asked) {   // words that are not saved are not thrown away by one click
    v.asked = true; fileTold(); clearTimeout(v.askTimer); v.askTimer = setTimeout(function() { v.asked = false; fileTold(); }, 6000); return;
  }
  S.tabs.splice(i, 1);
  if (was) { var next = S.tabs[Math.min(i, S.tabs.length - 1)]; if (next) fileTab(job, fileKey(next)); else fileClose(); } else fileTold();
}
// Ctrl+P: a file by its name, in the Files tab of the agent on show. Without one the key is the browser's own.
function filesQuick() {
  if (typeof TALK === 'undefined' || !TALK.job || typeof sideGo !== 'function' || typeof DET === 'undefined' || !DET.scope) return false;
  if (DET.scope.kind !== 'agent' || DET.scope.id !== TALK.job) return false;
  if (!DET.shown) { DET.userOpen = true; detLayout(); }
  if (sideTab(DET) !== 'files') sideGo('files');
  if (!FILES.mounted || FILES.mounted.job !== TALK.job) return false;
  FILES.mounted.quick(); return true;
}
if (typeof document !== 'undefined') {
  // the colour of code has come (colour.js): a file or a change drawn plain is drawn again, where it was scrolled to
  document.addEventListener('osiris-colour', function() { if (FILES.open) filePaint(); });
  document.addEventListener('keydown', function(e) {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && String(e.key).toLowerCase() === 'p' && filesQuick()) { e.preventDefault(); e.stopPropagation(); }
  }, true);
  document.addEventListener('click', function(e) {
    var tab = e.target.closest && e.target.closest('#talk-strip [data-fv-tab], #talk-strip [data-fv-x]'), job0 = typeof TALK !== 'undefined' && TALK.job;
    if (!tab || !job0) return;
    if (tab.dataset.fvTab) { fileTab(job0, tab.dataset.fvTab); return; }
    fileCloseTab(job0, tab.dataset.fvX);
    var to = document.getElementById('fileview'); if (to) to.focus({ preventScroll: true }); else fileLeave(job0, FILES.from);
  });
  document.addEventListener('click', function(e) {
    var t = e.target.closest && e.target.closest('#fileview [data-fv-close], #fileview [data-fv-mode], #fileview [data-fv-again], #fileview [data-fv-page], #fileview [data-fv-go], #fileview [data-fv-copy], #fileview [data-fv-place], #fileview [data-fv-file], #fileview [data-fv-hist]'); if (!t || !FILES.open) return;
    var job = FILES.open, v = filesState(job).view, d = t.dataset;
    if (t.hasAttribute('data-fv-close')) fileClose();
    else if (t.hasAttribute('data-fv-place')) filePlace(job, v.set || v.step);
    else if (d.fvFile != null) { var f = v.set.files[Number(d.fvFile)]; fileOpen(job, f.path, { from: 'chat', step: { at: v.set.at, when: v.set.when, sub: v.set.sub, diffs: f.diffs } }); }
    else if (d.fvHist != null) { if (d.fvHist === 'list') { v.did = null; filePaint(); } else if (d.fvHist === 'more') fileReadHistory(job, v, true); else if (d.fvHist === 'again') fileReadHistory(job, v); else fileReadDid(job, v, Number(d.fvHist)); }
    else if (d.fvMode) { v.mode = d.fvMode; if (v.mode === 'history') v.did = null; filePaint(); if (v.mode === 'change' && !v.diff) fileReadChange(job, v); if (v.mode === 'history') fileReadHistory(job, v); if (typeof talkAddressPush === 'function') talkAddressPush(); }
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
if (typeof module !== 'undefined' && module.exports) module.exports = { FILES, filesMount, filesState, filesSorted, filesTreeRows, filesChangeRows, filesChangesSay, filesMarks, filesTabs, filesTabsHtml, filesFileHtml, filesHistoryHtml, filesSwitch, filesPlace, filesTreesSorted, fileOpen, fileOpenChange, fileStepDiff, fileClose, fileCloseTab };
