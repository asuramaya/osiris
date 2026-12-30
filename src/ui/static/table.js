/* The table of a place: every thing in it, one line each, newest first. Global is the table over all things; the same table
 * over one project's things when a project is the place.
 *
 * A line says what it is called (the title every line has), who made it, the project (on Global only), what kind it is and
 * when. A press on a line opens its story (data-story); until the story page is there it opens what a thing opens today.
 * The heads Kind and When sort, by the server, over all things. The groups (Work, Changes, Messages, Agents and people,
 * Knowledge, Suggestions) are the chips over the Map as well, kept in globalmap.js's GM.group: a group chosen stays chosen
 * when one changes between Table and Map.
 *
 * Only the lines in view are drawn: the first 120, then more as the end is scrolled to (lines.js), so 89,000 things are no
 * heavier than 120. The server reads a page of 240 at a time from the key of the last line. What was read for a place is
 * kept, so coming back shows it at once and reads it again.
 *
 *   tableShell()   the empty place in the page (overview.js puts it under "For you")
 *   tablePaint()   draws it, reads what is missing
 *   tableGroup()   the chosen group changed (globalmap.js calls it)
 */
const TB = { also: null, unfold: {}, q: '', since: null, sinceFor: null, newN: null, newOnly: false, kinds: null, kindsFor: '', rows: [], next: null, has: false, loading: false, failed: false, sort: 'made', dir: 'desc', key: '', seq: 0, shown: 120, kept: {}, drawn: '', ready: false, at: 0, top: '', ids: [], joined: {} };
const TB_FIRST = 120, TB_STEP = 120, TB_PAGE = 240;

function tbEsc(s) { return typeof homeText === 'function' ? homeText(s) : String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); }
function tbPlace() { return typeof TALK !== 'undefined' && TALK.project && TALK.project !== '*' ? TALK.project : ''; }
// A system's page is a table of its projects' things, with their project named on every line, never a conversation
function tbSystem() { return typeof TALK !== 'undefined' && !!TALK.system && !!TALK.project && TALK.project !== '*'; }
function tbAlone() { return !!tbPlace() && !tbSystem(); }   // a place that is one project: the column of the project would only repeat it
function tbGroup() { return typeof GM !== 'undefined' && GM.group ? GM.group : ''; }
function tbGroups() { return TB.kinds && TB.kindsFor === tbPlace() ? TB.kinds.groups || [] : []; }
// The kinds of the chosen group, as the server calls them
function tbTypes() {
  var g = tbGroup(); if (!g) return [];
  var known = tbGroups(); if (!known.length && typeof MP !== 'undefined' && MP.kinds) known = MP.kinds.groups;   // read for the Map already
  var hit = known.filter(function(x) { return x.key === g; })[0];
  var all = hit ? hit.kinds.map(function(k) { return k.type; }) : [];
  return GM.kind && all.indexOf(GM.kind) >= 0 ? [GM.kind] : all;   // one kind alone, pressed beside its group
}
function tbKindName(type) {
  var found = '';
  tbGroups().forEach(function(g) { g.kinds.forEach(function(k) { if (k.type === type) found = k.name; }); });
  return found ? found.replace(/s$/, '').toLowerCase() : String(type || '').replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase();
}
// The kinds are part of it: what was read before they were known holds every kind, and is read again.
function tbKey() { return [tbPlace(), tbGroup(), tbGroup() ? GM.kind : '', tbTypes().join(','), TB.sort, TB.dir, TB.q, TB.newOnly ? 'new' : '', tbSeveral().join(','), tbApart(), tbAlso().closed ? 'closed' : '', tbAlso().programs ? 'notes' : ''].join('|'); }
// What belongs to no project, from the line under the Map: that alone, until it is taken off again.
function tbApart() { return tbPlace() ? '' : TB.apart || ''; }
function tbApartHtml() {
  return tbApart() ? '<p class="tb-newline">Only what ' + (tbApart() === 'upkeep' ? 'comes from background jobs and is in no project' : 'is in no project') + '. <button type="button" class="ov-word" data-tb="allapart">Show everything</button></p>' : '';
}
// Closed work and the notes of programs (closed ones, and handoffs a hook wrote) are not in the list until they are asked for: one line says how many each are, and
// what was pressed is kept in this browser. A search by words looks in everything.
const TB_ALSO = 'osiris.table.also';
function tbAlso() { if (!TB.also) { try { TB.also = JSON.parse(localStorage.getItem(TB_ALSO) || '{}') || {}; } catch (e) { TB.also = {}; } } return TB.also; }
function tbAlsoSet(what) { tbAlso()[what] = !tbAlso()[what]; try { localStorage.setItem(TB_ALSO, JSON.stringify(TB.also)); } catch (e) { /* not kept */ } TB.drawn = ''; tablePaint(); }
function tbNotesHtml() {
  var k = TB.kinds && TB.kindsFor === tbPlace() ? TB.kinds : {}, types = tbTypes(), also = tbAlso(), of = k.notes_of || {};
  var closed = !types.length || types.indexOf('Thread') >= 0 ? k.closed : 0, notes = types.length ? types.reduce(function(n, t) { return n + (of[t] || 0); }, 0) : k.notes;
  if (!(closed || notes) || TB.q || tbSeveral().length || tbApart()) return '';
  var b = function(what, n, words) { return n ? '<button type="button" class="ov-word" data-tb="also" data-what="' + what + '" aria-pressed="' + !!also[what] + '">' + gmCount(n) + ' ' + words + '</button>' : ''; };
  return '<p class="tb-newline tb-also">Show also ' + [b('closed', closed, 'closed work'), b('programs', notes, 'notes of programs')].filter(Boolean).join(' ') + '</p>';
}
// What a program says again and again (the same words about another branch, another day) is one line until it is pressed.
function tbAlikeKey(r) { return r.type === 'Thread' && r.program ? r.program + '|' + String(r.title || '').replace(/'[^']*'|"[^"]*"|\b[0-9a-f]{7,}\b|\d+/g, '').slice(0, 30) : ''; }
function tbAlike(rows) {
  var n = {}, seen = {}; rows.forEach(function(r) { var k = tbAlikeKey(r); if (k) n[k] = (n[k] || 0) + 1; });
  return rows.map(function(r) {
    var k = tbAlikeKey(r); if (!k || n[k] < 3 || TB.unfold[k]) return r;
    if (seen[k]) return null; seen[k] = true; return Object.assign({}, r, { alike: n[k], key: k });
  }).filter(Boolean);
}
function tbLineId(r) { return r.id + (r.alike ? '+' + r.alike : ''); }
async function tbApartShow(which) {
  TB.apart = which; GM.group = GM.kind = ''; TB.q = ''; TB.drawn = '';
  await gmPick(false);
  tablePaint();
}
// Several projects at once, chosen on the Map or in the bar: Global's table then holds those alone, and says so.
function tbSeveral() { return !tbPlace() && typeof SELECTED_REPOS !== 'undefined' && SELECTED_REPOS ? SELECTED_REPOS : []; }
function tbSeveralHtml() {
  var some = tbSeveral(); if (!some.length) return '';
  return '<p class="tb-newline">Only ' + tbEsc(some.join(', ')) + '. <button type="button" class="ov-word" data-mp="noprojects">Show all projects</button></p>';
}
function tbUp(t) { t = String(t || ''); return t.charAt(0).toUpperCase() + t.slice(1); }
function tbWhen(iso) { return iso && typeof homeAgo === 'function' ? homeAgo(iso, typeof netNow === 'function' ? netNow() : Date.now()).replace(' ago', '') : ''; }
function tbShort(iso) {
  if (!iso) return '';
  var m = Math.max(0, Math.round(((typeof netNow === 'function' ? netNow() : Date.now()) - Date.parse(iso)) / 60000));
  return m < 1 ? 'now' : m < 60 ? m + ' min' : m < 1440 ? Math.floor(m / 60) + ' h' : Math.floor(m / 1440) + ' d';
}

// When a thing was made: a commit by its own date, anything else by when it was recorded
function tbMade(r) { return r.made_at || r.last_work || r.created_at; }
// "Since you last looked": kept for each place in this browser, moved on only when the person leaves the page, never while they read
const TB_LOOKED = 'osiris.table.looked.';
function tbLookedKey(place) { return TB_LOOKED + (place || '*'); }
function tbNew(r) { return !!TB.since && Date.parse(r.created_at) > Date.parse(TB.since); }
function tbLeave(place) { try { localStorage.setItem(tbLookedKey(place), new Date().toISOString()); } catch (e) { /* not kept */ } }
function tbSince() {
  var place = tbPlace();
  if (TB.sinceFor === place) return;
  if (TB.sinceFor !== null) tbLeave(TB.sinceFor);   // a change of place is leaving the one before
  TB.sinceFor = place; TB.newOnly = false; TB.newN = null;
  try { TB.since = localStorage.getItem(tbLookedKey(place)); } catch (e) { TB.since = null; }
  if (TB.since) fetch('/objects/new?since=' + encodeURIComponent(TB.since) + (place ? '&project=' + encodeURIComponent(place) : '')).then(function(r) { return r.ok ? r.json() : null; }).then(function(j) { if (j && TB.sinceFor === place) { TB.newN = j.n; TB.drawn = ''; tablePaint(); } }).catch(function() {});
}
function tbNewHtml() {
  if (!TB.since || !(TB.newN > 0 || TB.newOnly)) return '';
  var ago = typeof homeAgo === 'function' ? homeAgo(TB.since, typeof netNow === 'function' ? netNow() : Date.now()) : '';
  return '<p class="tb-newline"><button type="button" class="ov-word" data-tb="new" aria-pressed="' + TB.newOnly + '">' + tbEsc(gmCount(TB.newN || 0) + ' new since you last looked, ' + ago) + '</button></p>';
}
// One mail written to several people is one message for each of them, made in the same breath: they stand as one line, which says to whom.
const TB_MAIL_SECONDS = 10;
function tbJoinMail(rows) {
  var kept = [], seen = {};
  rows.forEach(function(r) {
    if (r.type !== 'Message' || !r.who || !r.title) { kept.push(r); return; }
    var key = r.who + '\u0000' + r.title, at = Date.parse(r.created_at), group = seen[key] || (seen[key] = []);
    var same = group.find(function(g) { return Math.abs(g.at - at) <= TB_MAIL_SECONDS * 1000; });
    if (!same) { group.push({ at: at, i: kept.length }); kept.push(r); return; }
    var first = kept[same.i], to = (first.to || []).slice();
    (r.to || []).forEach(function(n) { if (to.indexOf(n) < 0) to.push(n); });
    kept[same.i] = Object.assign({}, first, { to: to });
    TB.joined[r.id] = true;
  });
  return kept;
}
// "to Ada and Bea", "to A, B and C", "to A, B and 2 more"
function tbToWords(to) {
  if (!to || to.length < 2) return '';
  var names = to.map(tbUp);
  return 'to ' + (names.length <= 3 ? names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1] : names.slice(0, 2).join(', ') + ' and ' + (names.length - 2) + ' more');
}
// an agent's line carries the mark of its state, the same one the list draws
function tbAgentMark(r) {
  if (r.type !== 'Agent' || !r.who_name || typeof markSvg !== 'function' || typeof talkSessions !== 'function') return '';
  var s = talkSessions().find(function(x) { return String(x.name).toLowerCase() === String(r.who_name).toLowerCase() && x.open !== false; }), key = s ? markKey(s) : 'off';
  return '<span class="tb-mark" title="' + tbEsc(s ? markWords(s) : 'Not running') + '">' + markSvg(key) + '</span>';
}
function tbAlikeHtml(r) {
  return '<div class="tb-row" role="row"><span class="tb-t tb-mail" role="cell"><button type="button" class="ov-word" data-tb="alike" data-key="' + tbEsc(r.key) + '">' + tbEsc(r.program + ': ' + gmCount(r.alike) + ' notes alike') + '</button> <span class="tb-to tb-says">' + tbEsc(r.title || '') + '</span></span>' +
    '<span class="tb-m tb-who" role="cell"></span>' + (tbAlone() ? '' : '<span class="tb-m tb-pj" role="cell"></span>') + '<span class="tb-m tb-kind" role="cell">' + tbEsc(tbUp(tbKindName(r.type))) + '</span><span class="tb-m tb-when" role="cell">' + tbEsc(tbWhen(r)) + '</span></div>';
}
function tbRowHtml(r) {
  if (r.alike) return tbAlikeHtml(r);
  var who = r.who_name ? tbUp(r.who_name) : '', day = tbMade(r) ? new Date(tbMade(r)).toLocaleString([], { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';
  return '<div class="tb-row" role="row" tabindex="0" data-story="' + tbEsc(r.id) + '" data-type="' + tbEsc(r.type) + '">' +
    '<span class="tb-t' + (tbToWords(r.to) || r.says || r.closed ? ' tb-mail' : '') + '" role="cell">' + (tbNew(r) ? '<i class="tb-dot" role="img" aria-label="New"></i>' : '') + tbAgentMark(r) + (tbToWords(r.to) ? '<span class="tb-tt">' + tbEsc(r.title) + '</span><span class="tb-to">' + tbEsc(tbToWords(r.to)) + '</span>' : r.says || r.closed ? '<span class="tb-tt">' + tbEsc(r.title) + '</span><span class="tb-to' + (r.says ? ' tb-says' : '') + '">' + tbEsc(r.says || 'closed') + '</span>' : tbEsc(r.title || r.display_label || r.label || r.canonical)) + '</span>' +
    '<span class="tb-m tb-who" role="cell">' + tbEsc(who) + '</span>' +
    (tbAlone() ? '' : '<span class="tb-m tb-pj" role="cell">' + tbEsc(r.project || (r.for_all ? 'all projects' : '')) + '</span>') +
    '<span class="tb-m tb-kind" role="cell">' + tbEsc(tbUp(tbKindName(r.type))) + '</span>' +
    '<span class="tb-m tb-when" role="cell" title="' + tbEsc(day) + '">' + tbEsc(tbWhen(r)) + '</span></div>';
}
// When it was made, or when it last moved where the table is sorted by that; an agent's row never says "now"
function tbWhen(r) {
  var t = tbShort(TB.sort === 'moved' && r.last_moved ? r.last_moved : tbMade(r));
  return r.type === 'Agent' && t === 'now' ? '1 min' : t;
}
// the sorted column is told by its weight and its word, never by an arrow; the way it runs is said to whoever points at it
function tbWay(col) { return TB.sort !== col ? '' : col === 'kind' ? (TB.dir === 'asc' ? 'Sorted from A to Z' : 'Sorted from Z to A') : (TB.dir === 'asc' ? 'Sorted oldest first' : 'Sorted newest first'); }
function tbHeadHtml() {
  var press = function(col, words) { return '<button type="button" class="tb-sort' + (TB.sort === col ? ' on' : '') + '" data-tb="sort" data-col="' + col + '"' + (TB.sort === col ? ' aria-sort="' + (TB.dir === 'asc' ? 'ascending' : 'descending') + '" title="' + tbWay(col) + '"' : '') + '>' + words + '</button>'; };
  return '<div class="tb-head" role="row"><span>Title</span><span>Who</span>' + (tbAlone() ? '' : '<span class="tb-h-pj">Project</span>') + press('kind', 'Kind') + '<span class="tb-h-when">' + press('made', 'Made') + press('moved', 'Moved') + '</span></div>';
}
// On a phone a project has no bar over it: the same groups stand in a row above its table
function tbChipsHtml() {
  var g = tbGroup();
  return '<div class="tb-chips" role="group" aria-label="Show only">' + tbGroups().map(function(x) {
    return '<button type="button" class="gm-chip" data-gm="group" data-id="' + tbEsc(x.key) + '" aria-pressed="' + (g === x.key) + '" title="' + tbEsc(x.name + ', ' + gmCount(x.count)) + '">' + tbEsc(x.name) + '<i>' + gmCount(x.count) + '</i></button>' + (g === x.key ? gmKindsHtml(gmKinds(g)) : ''); }).join('') + '</div>';
}
// A project nothing happened in for four days says when it was last worked on, in one quiet line
function tbRestHtml() {
  if (!tbPlace() || tbGroup() || TB.sort !== 'made' || TB.dir !== 'desc' || !TB.rows.length) return '';
  var newest = Date.parse(tbMade(TB.rows[0])), now = typeof netNow === 'function' ? netNow() : Date.now();
  if (!(now - newest > 4 * 864e5)) return '';
  var d = new Date(newest), same = d.getFullYear() === new Date(now).getFullYear();
  return '<p class="tb-rest" role="status">Last worked on ' + tbEsc(d.toLocaleDateString([], same ? { month: 'long', day: 'numeric' } : { month: 'long', day: 'numeric', year: 'numeric' })) + '</p>';
}
function tbMoreHtml() { return TB.has || TB.rows.length > TB.shown ? '<div class="tb-more" data-auto-more data-tb="more" role="status">Reading more\u2026</div>' : ''; }
function tbEmptyHtml() {
  if (TB.loading && !TB.rows.length) return '<p class="home-quiet tb-note" role="status">Reading\u2026</p>';
  if (TB.failed && !TB.rows.length) return '<p class="home-quiet tb-note" role="status">The list could not be read. <button type="button" class="ov-word" data-tb="again">Try again</button></p>';
  return TB.rows.length ? '' : '<p class="home-quiet tb-note" role="status">Nothing here' + (tbGroup() ? ' in this group' : '') + '.</p>';
}

// A project is read as its conversation, as a table of its things or as its map (globalmap.js); what was chosen is kept in this browser,
// and beside it what stood there before the map: one step back out of the map leads there.
const TB_VIEW = 'osiris.project.view.';
function tbView() { if (tbSystem()) return 'table'; try { return localStorage.getItem(TB_VIEW + tbPlace()) || 'chat'; } catch (e) { return 'chat'; } }
function tbBefore() { try { return localStorage.getItem(TB_VIEW + tbPlace() + '.before') === 'table' ? 'table' : 'chat'; } catch (e) { return 'chat'; } }
// Where the map was chosen and there is no room for it (a phone), what stood before it is shown.
function tbProjectTable() { var v = tbView(); return (v === 'map' ? tbBefore() : v) === 'table'; }
// The one switch of a project's page, in the same bar as Global's Table | Map (gmBar in globalmap.js), so it stays in sight while the page is scrolled
function tbSwitch(now) {
  var b = function(v, words) { return '<button type="button" data-tb="view" data-v="' + v + '" aria-pressed="' + (now === v) + '">' + words + '</button>'; };
  return '<div class="gm-seg tb-switch" role="group" aria-label="How this project is shown">' + b('chat', 'With you') + b('table', 'Table') + b('map', 'Map') + '</div><button type="button" class="home-act tb-msgs" data-msgs-open="project" data-name="' + homeText(TALK.project) + '">Messages</button>';
}
// On a phone there is no bar and no map: the other views stand as words in the head, and take no height from the page.
function tbPhoneSwitch() {
  if (tbSystem()) return '';
  // the other views, as words: With you, Table and Messages (the Map has no room on a phone; it is the Map place's)
  var here = tbProjectTable() ? 'table' : 'chat';
  return '<span class="tb-switch tb-phone">' + [['chat', 'With you'], ['table', 'Table']].filter(function(w) { return w[0] !== here; }).map(function(w) { return '<button type="button" data-tb="view" data-v="' + w[0] + '">' + w[1] + '</button>'; }).join('') + '<button type="button" data-msgs-open="project" data-name="' + homeText(TALK.project) + '">Messages</button></span>';
}
function tbSetView(v) {
  var was = tbView(), held = document.activeElement && document.activeElement.closest && document.activeElement.closest('.tb-switch, #gm');
  try { if (v === 'map' && was !== 'map') localStorage.setItem(TB_VIEW + tbPlace() + '.before', was); localStorage.setItem(TB_VIEW + tbPlace(), v); } catch (e) { /* not kept */ }
  if (typeof OV !== 'undefined') OV.shell = '';
  if (typeof PP !== 'undefined') PP.sig = '';
  TB.drawn = '';
  if (typeof talkPaintFrame === 'function') talkPaintFrame();   // the bar, the map and a phone's one word
  if (typeof overviewPaint === 'function') overviewPaint();
  var seen = held ? Array.from(document.querySelectorAll('.tb-switch button')).filter(function(e) { return e.offsetParent; }) : [], on = seen.find(function(e) { return e.dataset.v === v; }) || seen[0]; if (on) on.focus({ preventScroll: true });
}
function tableShell() { return '<div id="tb" class="tb' + (tbAlone() ? ' tb-in' : '') + '" role="table" aria-label="Table"><div id="tb-chips"></div><div class="tb-find"><input id="tb-q" type="text" placeholder="Filter by words" value="' + tbEsc(TB.q) + '" aria-label="Filter the table by words" autocomplete="off" enterkeyhint="done"></div><div id="tb-list"></div></div>'; }
// What waits for the person stands once, in "For you" above the table: while it waits it is not a line of the table too (its story opens from the card)
function tbAsked() {
  if (typeof OV === 'undefined' || !OV.needs || !document.getElementById('tb-you') || tbPlace() && !tbSystem()) return null;
  var ids = {}, any = false; (OV.needs || []).forEach(function(n) { if (n.source === 'thread' && typeof ovIsQuestion === 'function' && ovIsQuestion(n) && !(OV.gone || {})[n.source + ':' + n.id]) { ids[n.id] = true; any = true; } });
  return any ? ids : null;
}
function tablePaint() {
  var host = document.getElementById('tb-list'); if (!host) return;
  tbSince();
  var key = tbKey();
  if (key !== TB.key) { tbUse(key); }
  if (!TB.kinds || TB.kindsFor !== tbPlace()) tbReadKinds();
  if (!TB.ready && !TB.loading) tbRead(true); else tbFresh();
  var asked = tbAsked(), all = tbAlike(asked ? TB.rows.filter(function(r) { return !asked[r.id]; }) : TB.rows);
  var sig = [key, TB.newN, all.length, TB.rows.length, Object.keys(TB.unfold).length, TB.kinds && TB.kinds.notes, TB.kinds && TB.kinds.closed, asked ? 'f' : '', TB.shown, TB.has, TB.loading, TB.failed, TB.dir, TB.sort, tbGroups().length].join('|');
  if (TB.drawn === sig && host.firstChild) return;
  TB.drawn = sig;
  var chips = document.getElementById('tb-chips'); if (chips) chips.innerHTML = tbChipsHtml();
  var top = tbSeveralHtml() + tbApartHtml() + tbNotesHtml() + tbNewHtml() + tbRestHtml() + tbHeadHtml(), rows = all.slice(0, TB.shown), body = document.getElementById('tb-body'), n = TB.ids.length;
  var end = '<div id="tb-end">' + tbEmptyHtml() + tbMoreHtml() + '</div>';   // made again each time: lines.js presses a line once
  // More of the same list: the lines that stand stay as they are, and only the new ones are put under them.
  if (body && n && TB.top === top && rows.length >= n && TB.ids.every(function(id, i) { return tbLineId(rows[i]) === id; })) {
    if (rows.length > n) body.insertAdjacentHTML('beforeend', rows.slice(n).map(tbRowHtml).join(''));
    document.getElementById('tb-end').outerHTML = end;
  } else host.innerHTML = top + '<div class="tb-body" id="tb-body">' + rows.map(tbRowHtml).join('') + '</div>' + end;
  TB.top = top; TB.ids = rows.map(tbLineId);
}
// A change of place, group or order: what was read for it before stands at once, and it is read again from the top.
function tbUse(key) {
  if (TB.key) TB.kept[TB.key] = { rows: TB.rows, next: TB.next, has: TB.has };
  TB.key = key; TB.seq++; TB.shown = TB_FIRST; TB.loading = false; TB.failed = false;
  var had = TB.kept[key];
  TB.rows = had ? had.rows : []; TB.next = had ? had.next : null; TB.has = had ? had.has : false; TB.ready = false;
  var keys = Object.keys(TB.kept); if (keys.length > 8) delete TB.kept[keys[0]];
}
async function tbReadKinds() {
  var place = tbPlace(); if (TB.kindsBusy === place) return; TB.kindsBusy = place;
  try {
    var r = await fetch('/objects/kinds?x=1' + (place ? '&project=' + encodeURIComponent(place) : ''));
    if (r.ok) { TB.kinds = await r.json(); TB.kindsFor = place; if (typeof gmBar === 'function') { GM.barred = ''; gmBar(); } tablePaint(); }
  } catch (e) { /* the groups appear when the next read works */ }
  TB.kindsBusy = '';
}
// Newest first by when it was made: the server reads by when it was recorded, which is the same for a commit read in long after
// it was written, so the lines read so far are put in the order of their own dates.
function tbOrdered(rows) {
  if (TB.sort !== 'made') return rows;
  var way = TB.dir === 'asc' ? 1 : -1;
  return rows.slice().sort(function(a, b) { return way * (Date.parse(tbMade(a)) - Date.parse(tbMade(b))); });
}
function tbScope(cursor) {
  var scope = { limit: TB_PAGE, exclude_types: tbGroup() ? ['Type'] : ['Type', 'File'], context: true, lines: true, quiet: true, closed: !!tbAlso().closed, programs: !!tbAlso().programs, sort: TB.sort === 'kind' ? 'kind' : TB.sort === 'moved' ? 'moved' : 'made', direction: TB.dir };
  var types = tbTypes(); if (types.length) scope.types = types;
  var place = tbPlace(); if (place) scope.project = [place]; else if (tbSeveral().length) scope.project = tbSeveral().slice();
  if (tbApart()) { scope.apart = tbApart(); scope.quiet = false; scope.exclude_types = ['Type']; }   // all that were counted
  if (TB.q) scope.q = TB.q;
  if (TB.newOnly && TB.since) scope.since = TB.since;
  if (cursor) scope.cursor = TB.sort === 'moved' ? { before_moved: cursor.last_moved, before_id: cursor.id } : { before_created_at: cursor.created_at, before_id: cursor.id, before_name: TB.sort === 'kind' ? cursor.type : undefined };
  return scope;
}
function tbAsk(last) {
  var body = JSON.stringify({ spec: { op: 'select', scope: tbScope(last) }, name: 'table' });
  var ask = function() { return fetch('/compositions/run-spec', { method: 'POST', headers: { 'content-type': 'application/json' }, body: body }).then(function(r) { return r.ok ? r.json() : null; }); };
  // the page's first lines asked for the first page already (netget.js): that answer is taken once, if it is the same question
  var early = typeof NET_EARLY !== 'undefined' ? NET_EARLY.table : null; if (early) delete NET_EARLY.table;
  if (early && early.body === body && Date.now() - early.at < NET.total) return early.res.then(function(r) { return r && r.ok ? r.json() : ask(); });
  return ask();
}
// A table that stays open takes in what was made meanwhile, once a minute: only at its top and with nothing in it held by the keys, so
// that no line moves under a reader.
async function tbFresh() {
  var host = document.getElementById('tb-list'), box = document.getElementById('talk-body');
  if (!TB.ready || TB.loading || TB.failed || TB.sort !== 'made' || TB.dir !== 'desc' || !TB.at || Date.now() - TB.at < 60000 || document.hidden || !host || !host.offsetParent || !box || box.scrollTop > 40 || host.contains(document.activeElement)) return;
  var seq = TB.seq, key = TB.key, res = null; TB.at = Date.now();
  try { res = await tbAsk(null); } catch (e) { /* the next minute asks again */ }
  if (!res || !Array.isArray(res.items) || seq !== TB.seq || TB.loading || box.scrollTop > 40 || host.contains(document.activeElement)) return;
  var had = {}; TB.rows.forEach(function(r) { had[r.id] = true; });
  var came = res.items.filter(function(r) { return !had[r.id] && !TB.joined[r.id]; }); if (!came.length) return;
  TB.rows = tbOrdered(tbJoinMail(came.concat(TB.rows))); if (TB.kept[key]) TB.kept[key].rows = TB.rows;
  TB.drawn = ''; tablePaint();
}
async function tbRead(reset) {
  if (TB.loading) return;
  var seq = TB.seq, key = TB.key, last = reset ? null : TB.next;
  TB.loading = true; TB.failed = false; tablePaint();
  try {
    var res = await tbAsk(last);
    if (!res || !Array.isArray(res.items)) throw new Error('not read');
    if (seq !== TB.seq) return;   // another place or order was asked for meanwhile
    var end = res.items[res.items.length - 1];
    if (end) TB.next = { created_at: end.created_at, id: end.id, type: end.type, last_moved: end.last_moved };   // the key of the last line the server gave, whatever the lines are shown by
    TB.rows = tbOrdered(tbJoinMail(reset ? res.items : TB.rows.concat(res.items))); TB.has = res.items.length >= TB_PAGE; TB.ready = true; if (reset) TB.at = Date.now();
    TB.kept[key] = { rows: TB.rows, next: TB.next, has: TB.has };
  } catch (e) {
    if (seq === TB.seq) { TB.failed = true; TB.has = false; TB.ready = true; }
  } finally { if (seq === TB.seq) TB.loading = false; tablePaint(); }
}
// The end of the lines drawn was scrolled to: draw the ones already read, and when those are all drawn read the next page.
function tbMore() {
  if (TB.rows.length > TB.shown) {
    TB.shown = Math.min(TB.rows.length, TB.shown + TB_STEP); tablePaint();
    if (TB.has && TB.rows.length - TB.shown < TB_STEP) tbRead(false);
  } else if (TB.has) tbRead(false);
}
function tableGroup() { TB.drawn = ''; tablePaint(); }
function tbSort(col) {
  if (col === 'made' || col === 'moved') { TB.dir = TB.sort === col && TB.dir === 'desc' ? 'asc' : 'desc'; TB.sort = col; }   // newest first, then oldest first
  else { TB.dir = TB.sort === col && TB.dir === 'asc' ? 'desc' : 'asc'; TB.sort = col; }
  TB.drawn = ''; tablePaint();
}
// A press on a line opens its story: story.js opens anything that carries data-story, so the line only has to carry it.
function tbClick(e) {
  var t = e.target.closest && e.target.closest('#tb [data-tb], #tb [data-story], .tb-switch [data-tb]'); if (!t) return;
  switch (t.dataset.tb) {
    case 'allapart': TB.apart = ''; TB.drawn = ''; tablePaint(); return;
    case 'sort': tbSort(t.dataset.col); return;
    case 'view': tbSetView(t.dataset.v); return;
    case 'also': tbAlsoSet(t.dataset.what); return;
    case 'alike': TB.unfold[t.dataset.key] = true; TB.drawn = ''; tablePaint(); return;
    case 'new': TB.newOnly = !TB.newOnly; TB.drawn = ''; tablePaint(); return;
    case 'more': tbMore(); return;
    case 'again': TB.failed = false; tbRead(TB.rows.length === 0); return;
  }
}
if (typeof document !== 'undefined') {
  document.addEventListener('input', function(e) {
    if (!e.target || e.target.id !== 'tb-q') return;
    clearTimeout(TB.typing); TB.typing = setTimeout(function() { TB.q = e.target.value.trim(); TB.drawn = ''; tablePaint(); }, 300);
  });
  document.addEventListener('visibilitychange', function() { if (document.hidden && TB.sinceFor !== null) tbLeave(TB.sinceFor); });
  window.addEventListener('pagehide', function() { if (TB.sinceFor !== null) tbLeave(TB.sinceFor); });
  document.addEventListener('click', tbClick);
  document.addEventListener('keydown', function(e) {
    if (e.key !== 'Enter' || !e.target.matches || !e.target.matches('#tb .tb-row')) return;
    e.target.click();
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { TB, tbSwitch, tbPhoneSwitch, tbView, tbBefore, tbRowHtml, tbSystem, tbJoinMail, tbToWords, tbKindName, tbShort, tbAlike, tbNotesHtml, tbScope, tbAsk, tbTypes, tbHeadHtml, tbKey };
