/* Global's Map: everything as one picture, and a press goes one step in: everything, a system of projects, a project, one thing
 * and what it is tied to. The path at the top and Back lead out again.
 *
 * Table, Map and Messages are the ways Global is shown (gmWays in globalmap.js), and the Map stands nowhere else: the Map icon at
 * the left opens Global with Map chosen. While it is shown it has the whole width, and the right side opens when something is
 * pressed: the story of a thing or the conversation of an agent. The picture stays where it is. The filters are the table's own
 * (GM.group, GM.kind, TB.q and the projects chosen in the bar), so what is chosen here is chosen there.
 *
 * On a phone it is the same picture, upright, and what opens at the right lies over it there. The dots need a wider page.
 *
 * "Show all as dots" is a choice inside it: the drawing of all things at once (space.js). It is read only when it is asked for.
 *
 *   mapGlobal()  opens Global with Map chosen
 *   mpSync()     Global was drawn, or something else was: the Map takes the width, or gives it back
 *   mapDots()    every thing as a dot
 *   mapFind(q)   "Show on the map" of the search
 */
const MP = { open: false, dots: typeof location !== 'undefined' && gmWide() && (/[?&]dots=1/.test(location.search) || (location.hash || '').length > 1), found: null, kinds: null, was: null, seq: 0, timer: 0, chat: null, chosen: '', side: '', still: false, asked: '' };

function mpText(s) { return gmText(s); }
function mpPicture() { return !MP.dots || !gmWide(); }   // a phone has the picture and not the dots
function mpKey(name) { return String(name || '').toLowerCase(); }

// ── The page ────────────────────────────────────────────────────────────────
function mpHeadHtml() {
  return '<button type="button" id="mp-back" class="mp-back" data-mp="back">Back</button><nav id="mp-path" class="mp-path" aria-label="Where on the map"></nav>' +
    '<input id="mp-q" class="mp-q" type="text" placeholder="Filter by words" aria-label="Filter the map by words" autocomplete="off" enterkeyhint="done"><button type="button" id="mp-clear" class="gm-chip" data-mp="clear" hidden>Clear the filter</button>' +
    '<button type="button" id="mp-dots" class="gm-chip" data-mp="dots" aria-pressed="' + !!MP.dots + '" title="Every single thing drawn as a dot of its own">Show all as dots</button>' +
    (MP.dots ? gmWays('map') : '<button type="button" class="gm-chip" data-det-toggle aria-controls="det-side" aria-pressed="' + !!MP.side + '">Details</button>');
}
function mpWanted() {
  return typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE === 'conversations' && TALK.project === '*' && !CREW.who && GM.on === true && gmPlace() && !document.querySelector('.talk.crew.picking') && !(typeof msgsIs === 'function' && msgsIs());
}
// Called before Global's picture is made or taken away (globalmapSync).
function mpSync() {
  var on = mpWanted(), chat = document.querySelector('.talk.crew .talk-chat'), head = document.getElementById('mp-head');
  if (!on) { if (MP.open) mpShut(); return; }
  if (!chat || (MP.open && head)) return;
  mpDrop(); head = document.createElement('div'); head.id = 'mp-head'; head.className = 'mp-head'; head.innerHTML = mpHeadHtml(); MP.path = '';
  chat.prepend(head); chat.closest('.talk').classList.add('mp-full'); MP.open = true; MP.side = '';
  detLayout(); mpAround(); mpKindsRead(); mpFindSoon(0);
  if (typeof PROJECTS === 'undefined' || !PROJECTS || !PROJECTS.length) loadProjects();
}
function mpShut() {
  MP.was = IM.name ? 'p:' + IM.name : GM.into; mpSideClose(); tieLeave(); MP.open = false; MP.side = ''; mpDrop();
  var talk = document.querySelector('.talk.crew'); if (talk) talk.classList.remove('mp-full');
  detLayout(); mpAround(); GM.barred = '';
  if (typeof tableGroup === 'function') tableGroup();
  var q = document.getElementById('tb-q'); if (q) q.value = TB.q;
}
function mpDrop() { ['mp-head', 'mp'].forEach(function(id) { var el = document.getElementById(id); if (el) el.remove(); }); }
// What stands around the page says that this is the Map, and offers the projects to choose from.
function mpAround() { markSurface(MP.open || gmPlace() ? 'browse' : ACTIVE_SURFACE); $('repo-pill').style.visibility = MP.open || ACTIVE_SURFACE === 'browse' ? '' : 'hidden'; if (MP.open && $('inspector-btn')) $('inspector-btn').hidden = true; }   // that button is the dots' own panel
// A picture made anew opens where it was left.
function mpPlace() { var was = MP.was; MP.was = null; if (was && MP.open && GM.by[was]) gmInto(was); }
async function mapGlobal() {
  if (typeof msgsIs === 'function' && msgsIs()) msgsStop();
  MP.list = !!document.querySelector('.talk.crew.picking'); if (MP.list) talkPicking(false);   // the list of a narrow page gives way, and is there again after
  GM.on = true; GM.place = true; gmStore(GM_VIEW, 'map'); MP.dots = false; if (mpWanted()) { globalmapSync(); return; }
  var drawn = !!document.getElementById('talk-list') && TALK.ready;
  if (!drawn) { ADDR.applied = true; Object.assign(TALK, { job: null, sub: null, project: '*', system: false }); CREW.who = false; }
  if (ACTIVE_SURFACE !== 'conversations') await switchSurface('conversations');
  GM.place = true; GM.on = true;   // opening Agents leaves the place, this opens it again
  if (drawn && (TALK.project !== '*' || CREW.who)) talkOpenProject('*', false);
  globalmapSync();
}
// The dots are drawn on a page of their own; its bar is the Map's.
function mapEnter() {
  var stage = document.getElementById('stage'); if (!stage) return;
  stage.classList.add('mp-dots'); mpDrop(); mpKindsRead();
  { let el = document.createElement('div'); el.id = 'mp'; el.className = 'mp'; el.innerHTML = '<div class="mp-head">' + mpHeadHtml() + '</div>'; MP.path = ''; stage.prepend(el); }
  mpDotsTake(); mpHead();
}
function mpUndot() { if (!MP.dots) return; mpDotsGive(); MP.dots = false; if (location.hash.length > 1) history.replaceState(history.state, '', location.pathname + location.search); }
// The dots, asked for by something that can only be shown there.
async function mapDots() { if (!gmWide()) return mapGlobal(); MP.dots = true; if (ACTIVE_SURFACE !== 'browse') await switchSurface('browse'); }

// ── The path ────────────────────────────────────────────────────────────────
function mpPathHtml() {
  var step = function(what, id, words) { return '<button type="button" class="gm-word" data-gm="' + what + '" data-id="' + mpText(id) + '">' + mpText(words) + '</button><span aria-hidden="true">/</span>'; }, here = function(w) { return '<b aria-current="page">' + mpText(w) + '</b>'; };
  if (!mpPicture()) return here('Every thing as a dot');
  var n = gmNode(), system = IM.name ? IM.system : n && n.homes ? n.homes[0] : null, name = IM.name || (n ? n.name : ''), tied = TIE.ref ? TIE.title : '';
  if (!name && !tied) return here('Everything');
  return step('out', '', 'Everything') + (system && system !== n ? step('into', system.id, system.name) : '') + (tied ? (name ? '<button type="button" class="gm-word" data-mp="untie">' + mpText(name) + '</button><span aria-hidden="true">/</span>' : '') + here(tied) : here(name));
}
function mpHead() {
  var path = document.getElementById('mp-path'); if (!path) return;
  var html = mpPathHtml(); if (MP.path !== html || !path.firstChild) { path.innerHTML = html; MP.path = html; }
  document.getElementById('mp-back').hidden = !mpPicture(); document.getElementById('mp-back').disabled = !(GM.into || IM.name || TIE.ref || (MP.side && !gmWide()));
  var q = document.getElementById('mp-q'); if (q !== document.activeElement && q.value !== (TB.q || '')) q.value = TB.q || '';
  q.hidden = !mpPicture(); document.getElementById('mp-clear').hidden = !mpPicture() || !(TB.q || GM.group || GM.who || mpChosen().length);
}
function mpBack() {
  if (!gmWide() && MP.side && TIE.ref && mpSideClose()) return true;   // what lies over the picture goes first
  if (TIE.ref) { tieBack(); return true; }   // the story at the side goes along
  if (mpSideClose()) return true;
  if (MP.side && !gmWide()) { mpSideShow(''); return true; }   // the details lie over the picture
  if (IM.name || GM.into) { var f = IM.name && IM.system; gmInto(f ? f.id : ''); return true; }
  return false;
}
function mpClear() { GM.group = GM.kind = GM.who = ''; if (mpChosen().length) selectRepos([]); mpWords(''); mpAgain(); }

// ── The filters ─────────────────────────────────────────────────────────────
function mpChosen() { return typeof SELECTED_REPOS !== 'undefined' && SELECTED_REPOS ? SELECTED_REPOS : []; }
// Several projects at once: the picture of those alone, each where it always stands.
function mpOnly(d) {
  var names = mpChosen().map(mpKey); if (!names.length) return d;
  var in_ = function(n) { return names.indexOf(mpKey(n)) >= 0; }, agents = d.agents.filter(function(a) { return a.project && in_(a.project); }), there = {}; agents.forEach(function(a) { there[a.id] = 1; });
  return Object.assign({}, d, { projects: d.projects.filter(function(p) { return in_(p.name); }), quiet: d.quiet.filter(function(p) { return in_(p.name); }), agents: agents,
    systems: d.systems.filter(function(f) { return f.projects.some(in_); }).map(function(f) { return Object.assign({}, f, { projects: f.projects.filter(in_) }); }), lines: d.lines.filter(function(l) { return there[l[0]] && there[l[1]]; }) });
}
// The projects chosen in the bar changed. True where the picture is what shows them.
function mpProjects() {
  if (!MP.open && typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE === 'browse') return false;   // the dots
  TB.drawn = ''; if (!MP.open && typeof tablePaint === 'function') tablePaint();
  if (GM.data && document.getElementById('gm-stage') && !gmOwn()) { if (TIE.ref) tieLeave(); if (GM.into || IM.name) gmInto(''); GM.data = GM.at ? GM.kept.get(gmTimeKey(GM.at)) || GM.data : GM.live || GM.data; gmTake(GM.data, GM.at); gmFit(false); }
  mpFindSoon(0); mpHead(); return true;
}
function mpWords(q) { TB.q = q; TB.drawn = ''; mpFindSoon(250); mpAgain(); }
function mpAgain() { GM.barred = ''; gmBar(); gmSay(); mpHead(); gmDraw(); if (GM.group || GM.kind) mpFindSoon(0); }
// Which things the words are found in is the server's to say, with the same question the table asks.
function mpFindKey() { return [TB.q, GM.group, GM.group ? GM.kind : '', IM.name || mpChosen().join(',')].join('|'); }
function mpFindSoon(ms) {
  clearTimeout(MP.timer); if (!TB.q) { MP.found = null; return; }
  if (MP.found && MP.found.key === mpFindKey()) return;
  MP.timer = setTimeout(mpFindRead, ms);
}
async function mpFindRead() {
  var key = mpFindKey(), mine = ++MP.seq, g = ((MP.kinds || {}).groups || []).find(function(x) { return x.key === GM.group; }), types = !g ? [] : GM.kind ? [GM.kind] : g.kinds.map(function(k) { return k.type; });
  var scope = { limit: TB_PAGE, q: TB.q, exclude_types: g ? ['Type'] : ['Type', 'File'], context: true, lines: true, quiet: true, sort: 'made', direction: 'desc' }, only = IM.name ? [IM.name] : mpChosen();
  if (types.length) scope.types = types; if (only.length) scope.project = only;
  try {
    var r = await fetch('/compositions/run-spec', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ spec: { op: 'select', scope: scope }, name: 'table' }) }), got = r.ok ? await r.json() : null;
    if (mine !== MP.seq || key !== mpFindKey()) return;
    if (!got || !Array.isArray(got.items)) throw new Error('not read');
    MP.found = mpFound(got.items, key);
  } catch (e) { if (mine === MP.seq) MP.found = { key: key, by: {}, refs: {}, n: 0, failed: true }; }
  gmSay(); gmDraw();
}
function mpFound(items, key) {
  var f = { key: key, by: {}, refs: {}, n: items.length, more: items.length >= TB_PAGE };
  items.forEach(function(i) { var p = mpKey(i.project); f.by[p] = (f.by[p] || 0) + 1; f.refs[i.canonical] = f.refs[i.id] = 1; }); return f;
}
function mpHits(name) { return MP.found ? MP.found.by[mpKey(name)] || 0 : 0; }
// A thing answers the words when its title has them all, or when the server found them in it.
function mpHas(t) {
  var key = TB.q + '|' + (MP.found ? MP.found.key : ''); if (t.askedFor === key) return t.has;
  var low = String(t.name).toLowerCase(); t.askedFor = key;
  return (t.has = !!(MP.found && MP.found.refs[t.ref]) || TB.q.toLowerCase().split(/\s+/).filter(Boolean).every(function(w) { return low.indexOf(w) >= 0; }));
}
function mpFoundWords() {
  if (!TB.q) return ''; var f = MP.found, q = '\u201c' + TB.q + '\u201d'; if (!f) return 'Looking for ' + q + '\u2026';
  if (f.failed) return 'The words could not be looked up just now.'; if (!f.n) return 'Nothing with ' + q + ' here.';
  return (f.more ? 'The newest ' + gmMany(f.n, 'thing') : gmMany(f.n, 'thing')) + ' with ' + q + (IM.name ? '.' : ', in ' + gmMany(Object.keys(f.by).length, 'project') + '.');
}
// Beside the switch on a project's own map, which has no place to type: what is chosen, and a press takes it off.
function mpNarrowHtml() {
  var n = gmOwn() ? 0 : mpChosen().length, one = function(what, words) { return '<button type="button" class="gm-chip" data-mp="' + what + '" aria-pressed="true" title="Press to take this filter off">' + mpText(words) + '<i>\u00d7</i></button>'; };
  return (TB.q ? one('nowords', '\u201c' + TB.q + '\u201d') : '') + (n ? one('noprojects', n === 1 ? mpChosen()[0] : n + ' projects') : '');
}
async function mpKindsRead() {
  if (MP.kinds && Date.now() - MP.kindsAt < 60000) return;
  try { MP.kinds = await netJson('/objects/kinds?x=1'); MP.kindsAt = Date.now(); if (MP.open) { GM.barred = ''; gmBar(); } } catch (e) { /* the groups stand without their kinds until the next time */ }
}
// The dots have a choice of their own words (SELECTED_ENTITY_TYPES): what is chosen goes along in both directions.
function mpDotsTake() {
  var g = ((MP.kinds || {}).groups || []).find(function(x) { return x.key === GM.group; }), types = !g ? [] : GM.kind ? [GM.kind] : g.kinds.map(function(k) { return k.type; }), now = Array.from(SELECTED_ENTITY_TYPES);
  if (typeof MP.gave === 'undefined' || MP.gave !== GM.group + '|' + GM.kind) {
    if (types.length !== now.length || types.some(function(t) { return !SELECTED_ENTITY_TYPES.has(t); })) { SELECTED_ENTITY_TYPES.clear(); types.forEach(function(t) { SELECTED_ENTITY_TYPES.add(t); }); MP.stale = true; }
    MP.gave = GM.group + '|' + GM.kind;
  }
  if ((TB.q || '') !== (ENTITY_SEARCH_QUERY || '')) { ENTITY_SEARCH_QUERY = TB.q || ''; MP.stale = true; }
}
function mpDotsGive() {
  var data = MP.kinds || KINDS_DATA, now = Array.from(SELECTED_ENTITY_TYPES), g = now.length && data && data.groups.find(function(x) { return now.every(function(t) { return x.kinds.some(function(k) { return k.type === t; }); }); });
  GM.group = g ? g.key : ''; GM.kind = g && now.length === 1 && g.kinds.length > 1 ? now[0] : ''; TB.q = ENTITY_SEARCH_QUERY || ''; MP.gave = undefined;
}
// "Show on the map": all projects, lit where the words are found.
async function mapFind(q) {
  mpUndot(); GM.group = GM.kind = GM.who = ''; TB.q = MP.asked = q; TB.drawn = ''; MP.was = null; if (typeof storyClose === 'function') storyClose();
  if (MP.open) { if (TIE.ref) tieLeave(); if (IM.name || GM.into) gmInto(''); mpFindSoon(0); mpAgain(); } else await mapGlobal();
}
// The search box was emptied: what was shown from there is taken off again, not words written on the Map itself.
function mapUnfind() { if (MP.asked && TB.q === MP.asked) mpWords(''); MP.asked = ''; }

// ── The side: a story or a conversation, and the picture stays ──────────────
function mpSide() { return document.querySelector('#det-side > .story-page, #det-side > .mp-chat'); }
// How much of the picture the right side lies over: nothing, unless the window is too narrow for both.
function mpSideWidth() { var el = document.getElementById('det-side'); return MP.side && gmWide() && el && el.closest('.det-over') ? el.offsetWidth : 0; }
// The right side opens and closes, and the picture is not moved by it.
function mpSideShow(why) {
  var el = document.getElementById('gm-stage'), was = el ? el.clientWidth : 0; MP.side = why; detLayout(); mpHead();
  if (el && el.clientWidth !== was && !gmTied()) MP.still = true;
}
function mpSideClose() {
  var c = document.getElementById('mp-chat'), had = !!c; if (c) c.remove(); MP.chat = null;
  if (document.querySelector('#det-side > .story-page')) { storyClose(); had = true; }
  if (had) { GM.chosen = ''; if (MP.side === 'thing') mpSideShow(''); gmDraw(); } return had;
}
// Only what the side or the flat card would cover is moved out from under it, and then so far that what it is tied to is seen too.
function mpSeen(n) {
  var el = document.getElementById('gm-stage'), V = GM.view; if (!el || !V || !n || !mpSide()) return;
  var wide = el.clientWidth - mpSideWidth(), high = el.clientHeight, card = document.getElementById('gm-card'), top = card && !card.hidden && el.clientWidth <= GM_FLAT ? card.offsetHeight + 14 : 0;
  var x = n.x * V.z + V.x, y = n.y * V.z + V.y, dx = x > wide - 48 ? wide / 2 - x : 0, dy = y < top + 24 ? top + (high - top) / 3 - y : 0; if (dx || dy) gmGlide({ z: V.z, x: V.x + dx, y: V.y + dy });
}
// What stands at the side is the one that is chosen in the picture (story.js calls this for every story it opens).
function mpStory(ref) {
  var c = document.getElementById('mp-chat'); if (c) c.remove(); MP.chat = null; if (!document.getElementById('gm-stage')) return;
  var n = GM.nodes.find(function(x) { return x.ref === ref; }); GM.chosen = n ? n.id : ''; if (n) mpSeen(n); gmDraw();
}
async function mpTalk(session, n) {
  if (typeof storyClose === 'function') storyClose();
  var side = document.getElementById('det-side'), el = document.getElementById('mp-chat'), name = n ? n.name : 'The agent';
  if (!el) { el = document.createElement('div'); el.id = 'mp-chat'; el.className = 'mp-chat'; el.setAttribute('role', 'group'); side.append(el); } if (!MP.side) mpSideShow('thing');
  el.setAttribute('aria-label', 'The conversation of ' + name); MP.chat = { session: session, name: name, items: [], more: true };
  el.innerHTML = '<div class="mp-chat-head"><div><h2>' + mpText(name) + '</h2><p>' + mpText(n && n.a && !GM.at ? gmState(n.a.state) : '') + '</p></div><button type="button" class="mp-back" data-mp="chat" data-id="' + mpText(session) + '">Open the conversation</button><button type="button" class="mp-back" data-mp="close">Close</button></div><div class="mp-chat-body" id="mp-chat-body" tabindex="0"><p class="gm-quiet" role="status">Reading\u2026</p></div>';
  GM.chosen = n ? n.id : ''; if (n) mpSeen(n); gmDraw();
  document.getElementById('mp-chat-body').addEventListener('scroll', function(e) { if (e.target.scrollTop < 200) mpTalkRead(true); }, { passive: true });
  await mpTalkRead(false);
}
async function mpTalkRead(older) {
  var c = MP.chat; if (!c || c.busy || (older && (!c.more || !c.items.length))) return; c.busy = true;
  try {
    var got = await netJson('/sessions/' + encodeURIComponent(c.session) + '/conversation?limit=30' + (older ? '&before=' + encodeURIComponent(c.items[0].id) : '')), seen = {}, body = document.getElementById('mp-chat-body'); if (MP.chat !== c || !body) return;
    var list = got.items || []; if (older) c.more = list.length > 0; c.items.forEach(function(i) { seen[i.id] = 1; }); var fresh = list.filter(function(i) { return !seen[i.id]; });
    if (!fresh.length && c.items.length) return;
    c.items = older ? fresh.concat(c.items) : c.items.concat(fresh);
    var low = body.scrollHeight - body.scrollTop, end = low - body.clientHeight < 60, now = typeof netNow === 'function' ? netNow() : Date.now();
    body.innerHTML = c.items.length ? '<div class="talk sty-talk">' + talkGroups(c.items).map(function(g) { return '<div class="sty-turn">' + talkGroupHtml(g, c.name, now, 'You') + '</div>'; }).join('') + '</div>' : '<p class="gm-quiet">Nothing was said here yet.</p>';
    if (older) body.scrollTop = body.scrollHeight - low; else if (end || c.first === undefined) { c.first = 1; body.scrollTop = body.scrollHeight; }
  } catch (e) { var b = document.getElementById('mp-chat-body'); if (b && MP.chat === c && !c.items.length) b.innerHTML = '<p class="gm-quiet" role="alert">This conversation could not be read just now.</p>'; }
  finally { c.busy = false; }
}

// ── Hands ───────────────────────────────────────────────────────────────────
function mpClick(e) {
  var t = e.target.closest && e.target.closest('[data-mp]'); if (!t) return;
  switch (t.dataset.mp) {
    case 'back': mpBack(); break;
    case 'untie': tieLeave(); break;
    case 'ties': tieEnter(t.dataset.id, t.dataset.ref, t.dataset.title); break;
    case 'clear': mpClear(); break;
    case 'nowords': mpWords(''); if (typeof tablePaint === 'function') { var tq = document.getElementById('tb-q'); if (tq) tq.value = ''; tablePaint(); } break;
    case 'noprojects': selectRepos([]); break;
    case 'dots': if (MP.dots) { mpUndot(); mapGlobal(); } else mapDots(); break;
    case 'close': mpSideClose(); break;
    case 'chat': openConversation(t.dataset.id); break;
  }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', mpClick);
  document.addEventListener('input', function(e) { if (e.target && e.target.id === 'mp-q') mpWords(e.target.value.trim()); });
  setInterval(function() { if (MP.open && MP.chat && !document.hidden) mpTalkRead(false); }, 10000);
  if (window.matchMedia) matchMedia('(max-width: 720px)').addEventListener('change', function() { if (typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE === 'browse' && !gmWide()) mapGlobal(); else globalmapSync(); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { MP, mpOnly, mpFound, mpHas, mpHits, mpFoundWords, mpPathHtml, mpFindKey };
