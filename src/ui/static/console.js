/* Osiris Console: three-surface operator interface.
 * Surfaces: Browse (entity explorer), Messages, Fleet (live agents).
 * Power tools via Ctrl+K palette. Depends on: osiris.js (Osiris namespace).
 */

const $ = id => document.getElementById(id);
const esc = s => (s == null ? "" : String(s)).replace(/[<>&]/g, c => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c]));

// The workspace/room scoping concept is retired. The ROOM constant this file used to carry
// (a plain '', never reassigned) is fully scrubbed: loadCompositions' own ?room= url building,
// and the room_id: null literal authorComposition/forkComposition's own POST bodies carried,
// are gone. Both were a provable no-op (ROOM was always '', room_id: null and omitting the
// key entirely reach save_composition identically), never a live behavior change.
let FOCUS = null, SET = [], PROJECTS = [], ACTIVE_SURFACE = null;
let SELECTED_ENTITY_TYPES = new Set(), ENTITY_SEARCH_QUERY = '', ENTITY_VIEW_MODE = 'table';
let TABLE_SORT_COL = 'date', TABLE_SORT_DIR = 'desc', TABLE_SORT_ASKED = false, TABLE_DATE_KIND = 'made', EXPANDED_ROWS = new Set();
let SYNCING = false, CONSOLE_REV = 0, SHOW_AGENTS = true, SCOPE_FILTER = '';
let KINDS_DATA = null, OPEN_GROUP = '';   // every kind in its group with counts (/objects/kinds), null until loaded; the group whose kinds stand open in the bar
let TRUE_COUNTS = null; // uncapped per-type census from /objects/counts, null until loaded
let OBJECTS_LIMIT = 1500, OBJECTS_HAS_MORE = false, OBJECTS_LOADING_MORE = false, OBJECTS_REFETCHING = false, OBJECTS_FAILED = false, OBJECTS_RETRY_MS = 1500;

// A short message is said in the status bar (chin.js) for a few seconds.
function setStatus(s, ms) {
  // a short message: said above the status bar for a few seconds (chin.js); `ms` shortens it
  if (typeof chinSay === 'function') chinSay(s || '', ms);
}
// The count of entities in the table is said only when it changes, and only for 3 s: it must
// never sit over the TABLE line at the lower left, nor come back on every redraw.
var ENTITY_STATUS_LAST = null;
function entityStatus(text) {
  if (text === ENTITY_STATUS_LAST) return;
  ENTITY_STATUS_LAST = text;
  setStatus(text, 3000);
}
function showBoard() { $("stage").classList.remove("panel"); }
// Every surface that is not the graph shares one panel. A slow answer checks this turn before
// drawing, so it can never land under the title of a surface opened after it.
let PANEL_TURN = 0;
function showPanel() { PANEL_TURN++; $('stage').classList.add('panel'); }

// ── Surface Switching ────────────────────────────────────────────────────────
// Which pages get opened, kept in a file on this machine, to judge later whether they earn their place.
function noteVisit(page) {
  fetch('/home/visit', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ page: page }) }).catch(function() {});
}
// The left menu: a slim rail of symbols, the name on hover (and for a screen reader), opened wide with
// its button to show symbol and word. Agents and Map, then after a rule Backups and Settings, which open
// over the page and close again. The places and their old names are in surfaces.js.
function renderNav() {
  var one = function(s) {
    return '<div class="lens-item" data-surface="' + s[0] + '" id="nav-' + s[0] + '" onclick="switchSurface(\'' + s[0] + '\')" onkeydown="if(event.key===\'Enter\')this.click()" role="link" tabindex="0" aria-label="' + s[1] + '" title="' + s[1] + '">' +
      '<span class="lens-icon" aria-hidden="true">' + surfaceSign(s[2], 20) + '</span><span class="lens-label">' + s[1] + '</span></div>';
  };
  $('nav-items').innerHTML = SURFACE_PAGES.map(one).join('') + '<div class="nav-rule"></div>' + SURFACE_OVERLAYS.map(one).join('');
  // on a phone the same two pages are the tabs in the bottom bar
  var tabs = $('chin-tabs');
  if (tabs) tabs.innerHTML = SURFACE_PAGES.map(function(s) {
    return '<button type="button" class="chin-tab" data-tab="' + s[0] + '" onclick="switchSurface(\'' + s[0] + '\')">' + s[1] + '</button>';
  }).join('');
}
if (typeof document !== 'undefined' && document.getElementById('nav-items')) renderNav();
function firstSurface() {
  var last = null;
  try { last = sessionStorage.getItem('osiris.surface'); } catch (e) { /* private window */ }
  return surfaceFirst(last, location.search, location.hash);
}
function markSurface(surface) {
  document.querySelectorAll('.lens-item[data-surface], .chin-tab').forEach(function(el) {
    var on = (el.dataset.surface || el.dataset.tab) === surface;
    el.classList.toggle('sel', on); if (on) el.setAttribute('aria-current', 'page'); else el.removeAttribute('aria-current');
  });
  $('page-title').textContent = surfaceLabel(surface);
  // the detail panel belongs to the map; no other page has one
  var inspector = $('inspector-btn'); if (inspector) inspector.hidden = surface !== 'browse';
}
// Messages is a place of its own that stands in the Agents shell; the rail marks it while the talks are shown there
function markPlace() { markSurface(typeof msgsPlaceOn === 'function' && msgsPlaceOn() && ACTIVE_SURFACE === 'conversations' ? 'messages' : ACTIVE_SURFACE); }
async function switchSurface(surface) {
  // a name that is not a place (a typo, an old link) must never leave the previous page showing
  // under a new title; an old name (Home, Work, Messages) leads to where its things live now
  var target = surfaceTarget(surface);
  if (!target) return;
  closeAllDropdowns(); // an open search list never stays over the page that was switched to
  if (target.overlay) return openOverlay(target.overlay);
  closeOverlay();
  var page = target.page, was = ACTIVE_SURFACE;
  if (typeof MP !== 'undefined') {
    if (page === 'browse' && mpPicture()) return mapGlobal();   // the Map is Global's (mappage.js); only its dots have a page
    if (page === 'conversations' && was === page && MP.open && !target.details) { if (MP.list) { GM.place = false; GM.on = false; talkPicking(true); return; } return gmLeave(); }   // back to the list it was opened from
    if (page !== 'browse' && was === 'browse') mpUndot();
  }
  if (page === 'conversations' && typeof GM !== 'undefined' && GM.place && (typeof MP === 'undefined' || !MP.open)) { GM.place = false; GM.on = false; if (typeof overviewPaint === 'function') setTimeout(overviewPaint, 0); }   // Agents is not the Map's place (the Table look of the place is left too)
  if (page !== was && typeof storyClose === 'function') storyClose();   // a story belongs to the page it was opened on
  if (page !== 'conversations') talkClose();  // a live connection never outlives its page
  if (typeof athomeClearCode === 'function') athomeClearCode();  // a recovery code never outlives its screen
  if (page !== ACTIVE_SURFACE) noteVisit(page);
  try { sessionStorage.setItem('osiris.surface', page); } catch (e) { /* a reload then starts at Agents */ }
  ACTIVE_SURFACE = page;
  // The Map has no conversation open, so its address says none: Back and a reload then land on the Map, and a way back to Agents is its own entry
  var stepping = typeof ADDR !== 'undefined' && ADDR.busy;
  var dots = typeof MP !== 'undefined' && MP.dots;
  if (page === 'browse' && !stepping && (new URLSearchParams(location.search).get('page') !== 'map' || (dots && !/[?&]dots=1/.test(location.search)))) {
    try { history.pushState({ osiris: 'map' }, '', location.pathname + '?page=map' + (dots ? '&dots=1' : '') + location.hash); } catch (e) { /* a page that cannot change its address */ }
    if (typeof ADDR !== 'undefined') ADDR.last = '';
  }
  var wide = page !== 'browse'; // only the map has a detail panel and a project to pick
  $('main').classList.toggle('on-home', wide);
  $('repo-pill').style.visibility = wide ? 'hidden' : '';
  markSurface(page);
  if (page === 'browse' && typeof mapEnter === 'function') { mpSync(); mapEnter(); }
  if (page === 'browse') {
    $('entity-taxonomy-bar').style.display = 'flex';
    showBoard(); // the space canvas (#cy) + browse's own table drawer, never the shared #result panel
    if (window.OsirisSpace) window.OsirisSpace.resume(); // render-on-demand: don't render an invisible canvas
    else if (window.osirisMapStart) window.osirisMapStart(); // its first opening builds it
    await ensureMapData();
    if (typeof MP !== 'undefined' && MP.stale) { MP.stale = false; syncSpaceTypeFilter(); syncSpaceProjectFilter(); await loadObjectSet(); }
    if (!SET.length) await loadObjectSet();
    // the reader may have gone to another page while the list loaded: that page keeps the screen
    if (ACTIVE_SURFACE !== 'browse') return;
    renderEntityExplorer();
    mapHintShow();
  } else {
    $('entity-taxonomy-bar').style.display = 'none';
    mapHintHide();
    showPanel();
    if (window.OsirisSpace) window.OsirisSpace.pause();
    // Agents already drawn is kept as it is (its place, its half-written words)
    if (was !== 'conversations' || !document.getElementById('talk-list') || (typeof TALK !== 'undefined' && !TALK.ready)) await renderConversations();
    if (typeof globalmapSync === 'function') globalmapSync();   // Global with its Map takes the width again
    if (was === 'browse' && !stepping && typeof talkAddressPush === 'function') talkAddressPush();   // coming back from the Map: the address says what is open again
    // nothing open (the list on a phone): the plain address, or a reload would go to the Map again
    if (was === 'browse' && !stepping && new URLSearchParams(location.search).get('page') === 'map') {
      try { history.pushState({ osiris: 'list' }, '', location.pathname + location.hash); } catch (e) { /* a page that cannot change its address */ }
      if (typeof ADDR !== 'undefined') ADDR.last = '';
    }
    if (target.place === 'messages' && typeof msgsPlaceOpen === 'function') await msgsPlaceOpen(null);
    else if (typeof msgsPlaceOn === 'function' && msgsPlaceOn()) msgsPlaceClose();
    if (target.details === 'mail' && typeof openMail === 'function') openMail();
    else if (target.details && typeof openNeeds === 'function') openNeeds();
  }
}

// ── A page that opens over the page in view and closes again ────────────────
// Backups and Settings. The page underneath is not drawn again, so closing returns to exactly where
// the reader was: the same page, the same selection and scroll, and any half-written message.
var OVERLAY = { key: null, opener: null };
function overlayIs(key) { return OVERLAY.key === key; }
async function openOverlay(key) {
  var host = $('overlay-body'); if (!host) return;
  var fresh = !OVERLAY.key;
  if (OVERLAY.key && OVERLAY.key !== key) closeOverlay(true);
  if (fresh) OVERLAY.opener = document.activeElement;
  OVERLAY.key = key;
  $('overlay').hidden = false; $('overlay-title').textContent = surfaceLabel(key); host.scrollTop = 0;
  $('page-title').textContent = surfaceLabel(key); // the top bar says what is open
  document.querySelectorAll('.lens-item').forEach(function(el) { el.classList.toggle('sel', el.dataset.surface === key); }); // the menu says where you are
  if (fresh || !host.firstChild) noteVisit(key);
  $('overlay-close').focus({ preventScroll: true });
  if (key === 'backups') await renderBackups(host); else await renderSettings(host);
}
function closeOverlay(keepFocus) {
  if (!OVERLAY.key) return;
  OVERLAY.key = null;
  $('overlay').hidden = true; $('overlay-body').innerHTML = '';
  if (typeof athomeClearCode === 'function') athomeClearCode();  // a recovery code never outlives its screen
  if (typeof markSurface === 'function' && ACTIVE_SURFACE) markSurface(ACTIVE_SURFACE);
  var back = OVERLAY.opener; OVERLAY.opener = null;
  if (!keepFocus && back && back.focus && document.contains(back)) back.focus({ preventScroll: true });
}
if (typeof document !== 'undefined') {
  document.addEventListener('keydown', function(e) {
    if (e.key !== 'Escape' || !OVERLAY.key || e.defaultPrevented) return;
    // a list, the peek, or the status sheet that is open answers Escape first
    var omni = $('omni-dropdown'), peek = $('peek');
    if ((omni && omni.style.display === 'flex') || (peek && peek.className.indexOf('on') >= 0) || (typeof CHIN !== 'undefined' && CHIN.sheet)) return;
    e.preventDefault(); closeOverlay();
  });
}

// The workspace pill, its dropdown, and the switchRoom/newRoom/loadRooms/selectWorkspace/
// updateWorkspaceScopeUI/toggleWorkspaceDropdown/renderWorkspaceDropdown functions that
// drove it are gone. One scope (the header repo selector) replaces the room dimension.
// closeAllDropdowns() drops its own workspace-dropdown/workspace-pill lines since neither
// element exists anymore.
function closeAllDropdowns() {
  if (typeof talkFindStop === 'function') talkFindStop(); // a search through conversations ends with the box
  var rd = document.getElementById('repo-dropdown'); if(rd) rd.style.display='none';
  var od = document.getElementById('omni-dropdown'); if(od) od.style.display='none';
  var rp = document.getElementById('repo-pill'); if(rp) rp.classList.remove('open');
  collapseSearchIfUnfocused();
}
async function loadProjects() {
  try {
    PROJECTS = await fetch('/objects?type=SoftwareProject').then(function(r){return r.json();});
    var sel = $('scope-select');
    if (sel && PROJECTS) {
      var names = PROJECTS.filter(function(p){return p.status === 'active';}).map(function(p){return (p.canonical || '').replace('repo:', '');}).filter(Boolean).sort();
      sel.innerHTML = '<option value="">All projects</option>' + names.map(function(n){return '<option value="' + n + '">' + esc(n) + '</option>';}).join('');
    }
  } catch(e) {}
}

// ── Object Set ───────────────────────────────────────────────────────────────
var SELECTED_REPOS = [];

function toggleRepoDropdown(e) {
  if (e) e.stopPropagation();
  var dd = document.getElementById("repo-dropdown");
  var pill = document.getElementById("repo-pill");
  if (!dd) return;
  var isOpen = dd.style.display === "flex";
  closeAllDropdowns();
  if (!isOpen) { dd.style.display = "flex"; pill.classList.add("open"); renderRepoDropdown(); }
}
function renderRepoDropdown() {
  var c = document.getElementById("repo-dd-items");
  if (!c || !PROJECTS) return;
  var names = PROJECTS.filter(function(p){return p.status === "active";}).map(function(p){return (p.canonical || "").replace("repo:", "");}).filter(Boolean).sort();
  var seen = {};
  names = names.filter(function(n){ var l = n.toLowerCase(); if (seen[l]) return false; seen[l] = true; return true; });
  c.innerHTML = names.map(function(n){
    var sel = SELECTED_REPOS.indexOf(n) !== -1;
    // data-repo was written as `data-repo="" + esc(n) + ""` INSIDE a single-quoted JS
    // string, so the `+ esc(n) +` was literal HTML text, never concatenation, and every
    // item rendered data-repo="". toggleRepo('') then pushed an empty string that matched
    // no project, so the scope pill accepted clicks and filtered nothing.
    return '<div class="dd-item' + (sel ? ' sel' : '') + '" data-repo="' + esc(n) + '" onclick="toggleRepo(this.dataset.repo)"><div class="dd-item-main"><span class="dd-item-name">' + esc(n) + '</span></div>' + (sel ? '<span class="dd-item-check">' + String.fromCharCode(10003) + '</span>' : '') + '</div>';
  }).join('');
}
function toggleRepo(name) {
  if (!name) { console.warn('toggleRepo: empty name, ignoring'); return; }
  var idx = SELECTED_REPOS.indexOf(name);
  if (idx === -1) SELECTED_REPOS.push(name);
  else SELECTED_REPOS.splice(idx, 1);
  applyRepoFilter();
  updateRepoPill();
  // The header dropdown closes on pick. It used to stay open and re-render itself in
  // place (renderRepoDropdown), which read as a pick doing nothing. A pick is a real
  // commit to the selection now, same as every other single-gesture commit in this
  // console; re-open the dropdown for a second pick.
  closeAllDropdowns();
}
function selectRepos(list) {
  SELECTED_REPOS = list || [];
  applyRepoFilter();
  updateRepoPill();
}
function applyRepoFilter() {
  var pill = document.getElementById("repo-pill-label");
  if (pill) pill.textContent = SELECTED_REPOS.length ? SELECTED_REPOS.join(", ") : "All projects";
  SCOPE_FILTER = SELECTED_REPOS.join(",");
  if (typeof mpProjects === 'function' && mpProjects()) { MP.stale = true; return; }   // the picture shows them; the dots take them over when they are opened
  syncSpaceProjectFilter();
  refetchFilteredObjectSet();   // empties the list, says it is reading, reads it again
}
// The header's repo selector drives the canvas through the SAME per-instance visibility
// flag syncSpaceTypeFilter already uses for the type pills (space.js's setHiddenProjects,
// sibling to setHiddenTypes). SELECTED_REPOS is an ALLOWLIST of stripped repo names
// (empty = show all, "All projects"), translated to a hidden-set of RAW nd.project values
// (space.js's own project field carries the "repo:" canonical prefix, or the literal
// "unfiled" or "system") before handing it to the graph, which speaks "hidden" not "allowed": the
// same translation shape syncSpaceTypeFilter already does for types.
function syncSpaceProjectFilter() {
  const space = window.OsirisSpace; if (!space || !space.setHiddenProjects) return;
  if (SELECTED_REPOS.length === 0) { space.setHiddenProjects(new Set()); return; }
  const selected = new Set(SELECTED_REPOS);
  const present = new Set(space.idToNode.map(function(n){ return n.project; }));
  const hidden = new Set([...present].filter(function(p){
    return !selected.has((p || '').replace(/^repo:/, ''));
  }));
  space.setHiddenProjects(hidden);
}
function updateRepoPill() {
  var pill = document.getElementById("repo-pill-label");
  if (pill) pill.textContent = SELECTED_REPOS.length ? SELECTED_REPOS.join(", ") : "All projects";
}

function objectScopeParams() {
  // The scope bits browseScope() and objectCountsUrl() both need, split out so the
  // counts fetch (#196) reads the exact same scope the entity set's own load would,
  // never a second, drifting copy of the same three branches.
  //
  // The room-subject leg (a room's own config could bind a repo:/case: subject,
  // narrowing this before the repo pill's own SCOPE_FILTER ever got read) is gone
  // along with the room concept itself. The repo pill is now the ONE scoping lever.
  var ex = SHOW_AGENTS ? '' : '&exclude_types=Agent';
  var repos = SCOPE_FILTER ? SCOPE_FILTER.split(',').filter(Boolean) : [];
  return { extra: ex, project: repos, case_id: null };
}
// THE BROWSE-TAB CUTOVER: the entity set's own load used to GET /objects directly; it now
// runs an EPHEMERAL {"op":"select","scope":{...}} op-tree through /compositions/run-spec,
// the exact same `scope` opt-in (and, since it's the SAME extraction, the exact same
// list_objects_scoped SQL) /objects itself calls, so there is truly one definition, not a
// REST caller and a composition caller drifting apart. Type pills/search/sort stay
// client-side residue (unchanged, over whatever SET holds), same discipline the Projects
// swap used.
// THE TABLE FILTER QUERY SHAPE: shared by browseScope() (drives the server query) and
// getFilteredEntities() (the client-side re-check kept for defense in depth, see
// browseScope's own comment below).
// Only the `status:`/free-text portions are parsed here; a typed `type:` tag stays a
// client-only substring convenience over whatever the pill bar already scoped server-side
// (pills are the exact-match multi-select; the inline tag was always a fuzzy refinement, and
// pushing it server-side as an equality filter would silently break a partial match like
// "type:pers").
function parseEntitySearchQuery(raw) {
  var q = (raw || '').trim();
  var tMatch = q.match(/\btype:([a-zA-Z0-9_-]+)/i), sMatch = q.match(/\bstatus:([a-zA-Z0-9_-]+)/i);
  var type = tMatch ? tMatch[1] : null, status = sMatch ? sMatch[1] : null;
  if (tMatch) q = q.replace(tMatch[0], '').trim();
  if (sMatch) q = q.replace(sMatch[0], '').trim();
  return { type: type, status: status, text: q };
}
function browseScope(cursor) {
  var s = objectScopeParams();
  var scope = { limit: OBJECTS_LIMIT };
  if (!SHOW_AGENTS) scope.exclude_types = ['Agent'];
  if (s.case_id) scope.case_id = s.case_id;
  if (s.project.length) scope.project = s.project;
  // THE TABLE FILTER QUERY SHAPE: the type-filter pill bar and the omnibox's own free-text/
  // status: portion now drive the SERVER-side scope, not just an in-memory re-filter over
  // whatever page happened to already be loaded: the fix for the operator paging through
  // 26,351 of 30,290 rows to find 5 matches. getFilteredEntities() still re-applies the same
  // predicates client-side: a no-op once the server has already scoped SET to them, but
  // still load-bearing for the props/free-text match nuance and for the reachable-set
  // narrowing renderEntityExplorerStage layers on top for a canvas path focus (no server
  // equivalent).
  if (SELECTED_ENTITY_TYPES.size) scope.types = Array.from(SELECTED_ENTITY_TYPES);
  var parsed = parseEntitySearchQuery(ENTITY_SEARCH_QUERY);
  if (parsed.status) scope.status = parsed.status;
  if (parsed.text) scope.q = parsed.text;
  // KEYSET continuation (#93 step 3): the cursor #196 built and proved (before_created_at/
  // before_id, migration 0054's objects_type_created_idx). Omitted for the initial load
  // (unchanged behavior); passed here only by loadMoreObjects() below. The composition's
  // own `scope.cursor` is the SAME shape select's scope arg accepts.
  // Once the reader has pressed Date or Name the SERVER sorts, over all rows (not only the ones already read): the first page and
  // the next ones start from the key of the last row seen. Before that the list is the mixed one the server makes by default.
  var byServer = TABLE_SORT_ASKED && (TABLE_SORT_COL === 'date' || TABLE_SORT_COL === 'name');
  if (byServer) { scope.sort = TABLE_SORT_COL === 'name' ? 'name' : TABLE_DATE_KIND === 'moved' ? 'moved' : 'made'; scope.direction = TABLE_SORT_DIR; }
  if (cursor) scope.cursor = { before_created_at: cursor.created_at, before_id: cursor.id, before_name: byServer && TABLE_SORT_COL === 'name' ? cursor.canonical : undefined, before_moved: byServer && TABLE_SORT_COL === 'date' && TABLE_DATE_KIND === 'moved' ? cursor.last_moved : undefined };
  return scope;
}
async function runBrowseSelect(cursor) {
  var spec = { op: 'select', scope: browseScope(cursor) };
  var res = await fetch('/compositions/run-spec', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ spec: spec, name: 'browse' }),
  }).then(function(r){return r.ok ? r.json() : null;}).catch(function(){return null;});
  // a read that failed is not an empty list: it says so (the page tries again, then offers a button), never "0"
  if (!res || !Array.isArray(res.items)) throw new Error('The list could not be read.');
  var items = res.items;
  // Bridge the composition's generic packaged shape ({label,display_label} plus the
  // opt-in status/created_at that ride along with `scope`) onto the exact object shape
  // the entity explorer's rendering/search/sort/footer always consumed (name/
  // display_label/status/created_at/props): a client-side adapter, not a backend
  // change. object_items' own shape stays generic for every OTHER composition.
  return items.map(function(it) {
    return { id: it.id, type: it.type, canonical: it.canonical, status: it.status,
             created_at: it.created_at, last_moved: it.last_moved, props: it.props || {},
             name: it.display_label || it.label, display_label: it.display_label };
  });
}
// Every kind of thing in its group, over the same scope the list reads: the bar's counts and the list's total are the same numbers.
function kindsUrl() {
  var s = objectScopeParams(), url = '/objects/kinds?x=1';
  if (s.case_id) url += '&case_id=' + encodeURIComponent(s.case_id);
  for (var i = 0; i < s.project.length; i++) url += '&project=' + encodeURIComponent(s.project[i]);
  return url;
}
function kindsAsCounts(k) {
  var by = {};
  (k.groups || []).forEach(function(g) { g.kinds.forEach(function(x) { by[x.type] = x.count; }); });
  return { by_type: by, total: k.total };
}
function objectCountsUrl() {
  var s = objectScopeParams();
  var url = '/objects/counts?' + s.extra.replace(/^&/, '');
  if (s.case_id) url += '&case_id=' + encodeURIComponent(s.case_id);
  for (var i = 0; i < s.project.length; i++) url += '&project=' + encodeURIComponent(s.project[i]);
  return url;
}
async function loadObjectSet() {
  var mine = !OBJECTS_REFETCHING, wait = OBJECTS_RETRY_MS, got = null;
  var kindsAsk = fetch(kindsUrl()).then(r => r.ok ? r.json() : null).catch(() => null);   // asked first, beside the list, not after it
  try {
    for (var tries = 1; ; tries++) {
      try { got = await runBrowseSelect(); OBJECTS_FAILED = false; break; }
      catch (e) {
        if (tries >= 5) { got = []; OBJECTS_FAILED = true; break; }   // a slow or busy server is waited for: 1.5, 3, 6, 12 s, then the table offers a button
        OBJECTS_REFETCHING = true; renderEntityExplorer();
        await new Promise(function(r) { setTimeout(r, wait); }); wait *= 2;
      }
    }
  } finally { if (mine) OBJECTS_REFETCHING = false; }
  SET = got;
  // A full-length page is the only signal the scope gives that there might be more (no
  // total/has_more field): a heuristic, not a promise, never asserting a conclusion the
  // data can't support. A short page is certain (fewer than asked for = nothing left); a
  // full page MIGHT mean more, or might land exactly on the boundary. "Load More" staying
  // clickable in that rare case costs one empty click, never a silent truncation.
  OBJECTS_HAS_MORE = SET.length >= OBJECTS_LIMIT;
  // TRUE_COUNTS is the uncapped census (#196). The taxonomy bar prefers it over
  // SET-derived counts, which silently understate the moment a type/scope exceeds the
  // /objects cap (measured: 31,189 objects fleet-wide, Agent alone 10,617; the cap is
  // 2000). A failed/slow counts fetch degrades to null, and the toolbar falls back to
  // the old SET-derived count rather than showing nothing.
  kindsAsk.then(function(k) { KINDS_DATA = k; TRUE_COUNTS = k ? kindsAsCounts(k) : null; if (ACTIVE_SURFACE === 'browse') renderEntityToolbar(); });   // the list does not wait for its counts
  loadEdgeCounts(SET.map(function(o){ return o.id; }));
}
// Browse tiles carry an edge-count badge, fetched separately from the object list itself
// (a per-row COUNT joined into that already-complex query would cost every one of its many
// callers, not just Browse), batched in chunks small enough to stay a sane query-string
// length, and rendered as soon as each chunk lands rather than blocking the table/board's
// own first paint on it.
var EDGE_COUNTS = {};
async function loadEdgeCounts(ids) {
  var CHUNK = 150;
  for (var i = 0; i < ids.length; i += CHUNK) {
    var chunk = ids.slice(i, i + CHUNK);
    try {
      var counts = await fetch('/objects/edge_counts?ids=' + chunk.join(',')).then(function(r){return r.json();});
      Object.assign(EDGE_COUNTS, counts);
      if (ACTIVE_SURFACE === 'browse') renderEntityExplorerStage();
    } catch(e) {}
  }
}
function edgeCountBadge(id) {
  var n = EDGE_COUNTS[id];
  return n ? '<span class="ee-edge-badge" title="' + n + ' link(s)">' + n + '</span>' : '';
}
async function loadMoreObjects() {
  if (OBJECTS_LOADING_MORE || !OBJECTS_HAS_MORE || !SET.length) return;
  var last = SET[SET.length - 1];  // SET is created_at DESC, the last row is the oldest loaded
  if (!last || !last.created_at) { OBJECTS_HAS_MORE = false; renderEntityExplorerStage(); return; }
  OBJECTS_LOADING_MORE = true;
  renderEntityExplorerStage();  // shows the loading state on the button immediately
  try {
    var page = await runBrowseSelect({ created_at: last.created_at, id: last.id, canonical: last.canonical, last_moved: last.last_moved });
    SET = SET.concat(page);
    OBJECTS_HAS_MORE = page.length >= OBJECTS_LIMIT;
  } catch (e) {
    OBJECTS_HAS_MORE = false;   // a read that failed does not start again by itself in a loop; choosing again reads from the top
  } finally {
    OBJECTS_LOADING_MORE = false;
    renderEntityExplorerStage();
  }
}

// ── Entity Explorer ──────────────────────────────────────────────────────────
function getFilteredEntities() {
  const parsed = parseEntitySearchQuery(ENTITY_SEARCH_QUERY);
  const fType = parsed.type ? parsed.type.toLowerCase() : null, fStatus = parsed.status ? parsed.status.toLowerCase() : null;
  const textQ = (parsed.text || '').toLowerCase(), isAllOn = SELECTED_ENTITY_TYPES.size === 0;
  return (SET || []).filter(o => {
    const ot = (o.type || '').toLowerCase(), os = (o.status || 'active').toLowerCase();
    if (fType && !ot.includes(fType)) return false;
    if (ot === 'type' && !fType) return false;   // the graph's own type definitions are not what a person made
    if (!isAllOn && !SELECTED_ENTITY_TYPES.has(o.type)) return false;
    if (fStatus && !os.includes(fStatus)) return false;
    if (!textQ) return true;
    const nm = (o.name || o.canonical || o.id || '').toLowerCase(), ps = o.props ? JSON.stringify(o.props).toLowerCase() : '';
    return nm.includes(textQ) || ot.includes(textQ) || ps.includes(textQ);
  });
}
// One number for the list and the map: how many things there are, or how many of them the choice holds (their own exact counts).
// The groups are known before their counts are: they stand without numbers, and no total, until the counts are read.
const KIND_GROUPS_PENDING = ['Work', 'Changes', 'Messages', 'Agents and people', 'Knowledge', 'Suggestions'];
function kindsChosen() {
  if (!KINDS_DATA) return null;
  return KINDS_DATA.groups.reduce(function(n, g) { return n + g.kinds.reduce(function(m, k) { return m + (SELECTED_ENTITY_TYPES.has(k.type) ? k.count : 0); }, 0); }, 0);
}
function renderEntityToolbar() {
  if (ACTIVE_SURFACE !== 'browse') return;
  $('entity-taxonomy-bar').style.display = 'flex';
  // TRUE_COUNTS (#196) is the uncapped census over the same scope; SET-derived counts
  // are a fallback for when it hasn't loaded (or failed), never the primary source,
  // since SET is capped at 1500 and silently understates any type/scope past that.
  //
  // THE TABLE FILTER QUERY SHAPE: TRUE_COUNTS itself is never scoped by type/status/q
  // (it stays the honest, uncapped census across ALL types, so every pill's own count
  // keeps showing the full landscape regardless of what's currently selected). Once a
  // type/status/text filter is active, SET *is* the scoped population (browseScope()
  // now fetches exactly that from the server), so the big total badge reads SET.length
  // instead of the unscoped global total. Same honesty caveat as SET-derived counts
  // generally: if the scoped population itself exceeds OBJECTS_LIMIT (OBJECTS_HAS_MORE),
  // this undercounts; no uncapped *scoped* census endpoint exists yet, disclosed rather
  // than silently wrong.
  // The count follows the lens or says nothing: while a real focus is on, the header's
  // own total used to track an unrelated global/filtered count (measured: 1,076 during a
  // 3-node focus) instead of the actual reachable set the canvas and table were both
  // scoped to.
  const space = window.OsirisSpace;
  const focused = space && space.pathFocusId;
  const textActive = !!(ENTITY_SEARCH_QUERY || '').trim(), picked = SELECTED_ENTITY_TYPES.size > 0, all = KINDS_DATA ? KINDS_DATA.total : null;
  const trueTotal = focused ? space.pathReachable.size : textActive ? SET.length : picked ? kindsChosen() : all;
  const narrowed = !!focused || textActive || picked;
  if ($('entity-total-num')) $('entity-total-num').textContent = OBJECTS_REFETCHING ? '\u2026' : trueTotal == null ? '\u2026' : trueTotal.toLocaleString();
  if ($('entity-total-lbl')) $('entity-total-lbl').textContent = narrowed ? 'of' : 'in all';
  if ($('entity-map-total')) $('entity-map-total').textContent = narrowed && all != null ? all.toLocaleString() : '';
  const groups = KINDS_DATA ? KINDS_DATA.groups : [], isAllOn = !picked, nav = $('entity-type-pills'); if (!nav) return;
  const kindLabel = function(k) { return (k.type === 'Thread' && typeof firstdayOn === 'function' && firstdayOn()) ? 'Promises' : k.name; };   // the page says Promise
  nav.innerHTML = '<button class="tax-tab' + (isAllOn ? ' on' : '') + '" onclick="OPEN_GROUP=\'\';toggleEntityType(\'All\')"><span class="tax-title">ALL</span><span class="tax-count">' + (OBJECTS_REFETCHING ? '\u2026' : all == null ? '\u2026' : all.toLocaleString()) + '</span></button>' + (KINDS_DATA ? '' : KIND_GROUPS_PENDING.map(function(g) { return '<button class="tax-tab tax-group" disabled><span class="tax-title">' + esc(g) + '</span></button>'; }).join('')) + groups.map(function(g) {
    var types = g.kinds.map(function(k) { return k.type; }), inside = picked && Array.from(SELECTED_ENTITY_TYPES).every(function(t) { return types.indexOf(t) >= 0; });
    var whole = inside && types.every(function(t) { return SELECTED_ENTITY_TYPES.has(t); }), open = OPEN_GROUP === g.key;
    var head = '<button class="tax-tab tax-group' + (inside ? ' on' : '') + '" aria-expanded="' + open + '" onclick="pickGroup(\'' + g.key + '\')"><span class="tax-title">' + esc(g.name) + '</span><span class="tax-count">' + g.count.toLocaleString() + '</span></button>';
    if (!open) return head;
    return head + '<span class="tax-kinds">' + g.kinds.map(function(k) {
      var on = inside && !whole && SELECTED_ENTITY_TYPES.has(k.type);
      return '<button class="tax-tab tax-kind' + (on ? ' on' : '') + '" onclick="pickKind(\'' + g.key + '\',\'' + k.type + '\')"><span class="tax-title">' + esc(kindLabel(k)) + '</span><span class="tax-count">' + k.count.toLocaleString() + '</span></button>';
    }).join('') + '</span>';
  }).join('');
  var openKinds = nav.querySelector('.tax-kinds'); if (openKinds && openKinds.scrollIntoView) openKinds.scrollIntoView({ inline: 'nearest', block: 'nearest' });
}
// A press on a group chooses all of its kinds (table and picture alike) and opens them beside it; another press closes them and keeps the choice.
// A press on one of its kinds narrows to that kind; pressing the last narrowed kind again goes back to the whole group.
function pickGroup(key) {
  var g = ((KINDS_DATA && KINDS_DATA.groups) || []).filter(function(x) { return x.key === key; })[0]; if (!g) return;
  if (OPEN_GROUP === key) { OPEN_GROUP = ''; renderEntityToolbar(); return; }
  OPEN_GROUP = key;
  var types = g.kinds.map(function(k) { return k.type; });
  var inside = SELECTED_ENTITY_TYPES.size > 0 && Array.from(SELECTED_ENTITY_TYPES).every(function(t) { return types.indexOf(t) >= 0; });
  if (!inside) { SELECTED_ENTITY_TYPES.clear(); types.forEach(function(t) { SELECTED_ENTITY_TYPES.add(t); }); }
  renderEntityExplorer(); syncSpaceTypeFilter(); refetchFilteredObjectSet();
}
function pickKind(key, type) {
  var g = ((KINDS_DATA && KINDS_DATA.groups) || []).filter(function(x) { return x.key === key; })[0]; if (!g) return;
  var types = g.kinds.map(function(k) { return k.type; });
  var whole = types.length === SELECTED_ENTITY_TYPES.size && types.every(function(t) { return SELECTED_ENTITY_TYPES.has(t); });
  if (whole) { SELECTED_ENTITY_TYPES.clear(); SELECTED_ENTITY_TYPES.add(type); }
  else if (SELECTED_ENTITY_TYPES.has(type)) { SELECTED_ENTITY_TYPES.delete(type); if (!SELECTED_ENTITY_TYPES.size) types.forEach(function(t) { SELECTED_ENTITY_TYPES.add(t); }); }
  else SELECTED_ENTITY_TYPES.add(type);
  renderEntityExplorer(); syncSpaceTypeFilter(); refetchFilteredObjectSet();
}
// THE TABLE FILTER QUERY SHAPE and THE LEGIBILITY PASS, merged: a pill toggle now does
// THREE things: re-render locally for immediate pill/search-box feedback, sync the
// canvas's own hidden-type set (syncSpaceTypeFilter), and re-fetch the scoped row set
// from the server (refetchFilteredObjectSet) rather than only re-filtering whatever page
// was already loaded. All three read the SAME SELECTED_ENTITY_TYPES: one selection, three
// consumers, never a second notion of "what's currently filtered."
let ENTITY_FILTER_DEBOUNCE = null;
// While the chosen kind is being read the counts say so ("…"), not "0 listed": nothing is known yet, which is not nothing.
async function refetchFilteredObjectSet() {
  SET = []; OBJECTS_REFETCHING = true; renderEntityExplorer();
  try { await loadObjectSet(); } finally { OBJECTS_REFETCHING = false; }
  renderEntityExplorer();
}
function toggleEntityType(t) {
  if (t === 'All') SELECTED_ENTITY_TYPES.clear();
  else { if (SELECTED_ENTITY_TYPES.has(t)) SELECTED_ENTITY_TYPES.delete(t); else SELECTED_ENTITY_TYPES.add(t); }
  renderEntityExplorer();
  syncSpaceTypeFilter();
  refetchFilteredObjectSet();
}
// THE LEGIBILITY PASS: the header taxonomy pills drive the canvas through the same
// per-instance visibility flag the legend's own node-type checkboxes use
// (space.js's setHiddenTypes). SELECTED_ENTITY_TYPES is an ALLOWLIST
// (empty = show all) so it's translated to a hidden-set (everything present, minus the
// allowlist) before handing it to the graph, which speaks "hidden" not "allowed".
function syncSpaceTypeFilter() {
  const space = window.OsirisSpace; if (!space || !space.setHiddenTypes) return;
  const base = ['Type'];   // the definitions of the kinds are not things a person made: never drawn
  if (SELECTED_ENTITY_TYPES.size === 0) { space.setHiddenTypes(new Set(base)); if (typeof firstdayRelabel === 'function') firstdayRelabel(); return; }
  const present = new Set(space.idToNode.map(n => n.type));
  const hidden = new Set([...present].filter(t => !SELECTED_ENTITY_TYPES.has(t)).concat(base));
  space.setHiddenTypes(hidden);
  if (typeof firstdayRelabel === 'function') firstdayRelabel();
}
function filterEntitySearch(q) {
  ENTITY_SEARCH_QUERY = q;
  renderEntityExplorer();
  // Debounced (250ms): the omnibox drives this on every keystroke (handleOmniSearchInput),
  // and status:/free-text now hits list_objects_scoped's real query, so a refetch per
  // keystroke would hammer the DB for no benefit while the operator is still typing. Free
  // text/status don't touch the canvas; only the type-pill allowlist drives
  // syncSpaceTypeFilter.
  clearTimeout(ENTITY_FILTER_DEBOUNCE);
  ENTITY_FILTER_DEBOUNCE = setTimeout(refetchFilteredObjectSet, 250);
}
// The date column shows what it is sorted by: when a thing was made, or when it last moved (newest first only).
function setDateKind(kind) {
  TABLE_DATE_KIND = kind; TABLE_SORT_COL = 'date'; TABLE_SORT_DIR = 'desc'; TABLE_SORT_ASKED = true; refetchFilteredObjectSet();
}
function toggleTableSort(col) {
  if (col === 'date' && TABLE_DATE_KIND === 'moved' && TABLE_SORT_COL === 'date') return;   // newest first is the only order of Last moved
  TABLE_SORT_DIR = TABLE_SORT_COL === col ? (TABLE_SORT_DIR === 'asc' ? 'desc' : 'asc') : (col === 'date' ? 'desc' : 'asc'); TABLE_SORT_COL = col; TABLE_SORT_ASKED = true;
  if (col === 'date' || col === 'name') refetchFilteredObjectSet(); else renderEntityExplorerStage();   // Date and Name are the server's to sort
}
function inspectAndToggleRow(id) { inspectOnly(id); EXPANDED_ROWS.has(id) ? EXPANDED_ROWS.delete(id) : EXPANDED_ROWS.add(id); renderEntityExplorerStage(); }
function sortIcon(col) { return TABLE_SORT_COL === col ? (TABLE_SORT_DIR === 'asc' ? ' \u25b4' : ' \u25be') : ''; }
async function renderEntityExplorer() {
  if (ACTIVE_SURFACE !== 'browse') return; // the map's bar and table belong to the map alone
  $('entity-taxonomy-bar').style.display = 'flex'; renderEntityToolbar(); renderEntityExplorerStage();
}
// NAVIGABLE SPACE, INTEGRATION: graph and table coexist in the middle by default. The
// graph canvas fills the section with the table as a collapsible drawer beneath it; the
// Table/Graph switch becomes "show table". Table/Board/Graph's old three-way view-tab
// switcher (renderSwitcher, ENTITY_VIEW_MODE) is superseded by this one boolean; #viewsw
// and Board itself are gone for real now.
let TABLE_DRAWER_OPEN = false;
function toggleTableDrawer() {
  TABLE_DRAWER_OPEN = !TABLE_DRAWER_OPEN;
  const el = $('browse-drawer'); if (el) el.classList.toggle('open', TABLE_DRAWER_OPEN);
  if (TABLE_DRAWER_OPEN) renderEntityExplorerStage(); // rows for a focus load only once visible
}
// THE TABLE-DRAWER-READS-0 FIX: SET is a paginated, created_at-DESC page of RECENT
// objects (loadObjectSet/runBrowseSelect), architecturally unrelated to a focus walk's
// own reachable ids, so a real focus (an ordinary ego walk, and especially a container
// drill's expanded page) almost always lit rows the table had never loaded, reading as
// "No matching entities" even though the canvas showed plenty. Hydrated by id from the
// server instead of requiring SET to already carry them, bounded by the walk's own cap
// (MAX_EGO_NODES = 300), never unbounded.
const FOCUS_HYDRATED_OBJECTS = new Map(); // id -> object, cleared whenever the focus changes
let FOCUS_HYDRATE_FOR = null; // the pathFocusId this cache's own in-flight fetch belongs to
const FOCUS_HYDRATING = new Set(); // asked for, not answered yet: a repaint must not ask again
const HYDRATE_BATCH = 500; // the server's own cap per request
async function hydrateFocusReachable(reachable) {
  const known = new Set(SET.map(function(o) { return o.id; }));
  const missing = [...reachable].filter(function(id) {
    return !known.has(id) && !FOCUS_HYDRATED_OBJECTS.has(id) && !FOCUS_HYDRATING.has(id);
  });
  if (!missing.length) return;
  missing.forEach(function(id) { FOCUS_HYDRATING.add(id); });
  let got = 0;
  try {
    for (let i = 0; i < missing.length; i += HYDRATE_BATCH) {
      const rows = await fetch('/objects/batch', {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ ids: missing.slice(i, i + HYDRATE_BATCH) }),
      }).then(function(r) { if (!r.ok) throw new Error(r.status + ' ' + r.statusText); return r.json(); });
      // kept even if the focus has moved on: the new one may share these ids, and it did not
      // ask for them again while they were in flight
      rows.forEach(function(o) { FOCUS_HYDRATED_OBJECTS.set(o.id, o); });
      got += rows.length;
    }
  } catch (e) {
    console.error('table rows for the focused objects failed to load', e);
  } finally {
    missing.forEach(function(id) { FOCUS_HYDRATING.delete(id); });
  }
  // only repaint for real news: repainting after a failure would ask again, forever
  if (got && window.OsirisSpace && window.OsirisSpace.pathFocusId) renderEntityExplorerStage();
}
function renderEntityExplorerStage() {
  let filtered = getFilteredEntities();
  // THE READING LAYER: the table filters to the reachable set while a focus is on. A real
  // path focus (not a plain select) narrows the table to exactly what the canvas is
  // showing lit.
  var space = window.OsirisSpace;
  if (space && space.pathFocusId) {
    var reachable = space.pathReachable;
    if (FOCUS_HYDRATE_FOR !== space.pathFocusId) { FOCUS_HYDRATED_OBJECTS.clear(); FOCUS_HYDRATE_FOR = space.pathFocusId; }
    var known = filtered.filter(function(o) { return reachable.has(o.id); });
    var knownIds = new Set(known.map(function(o) { return o.id; }));
    var hydrated = [...reachable].filter(function(id) { return !knownIds.has(id) && FOCUS_HYDRATED_OBJECTS.has(id); })
      .map(function(id) { return FOCUS_HYDRATED_OBJECTS.get(id); });
    filtered = known.concat(hydrated);
    if (TABLE_DRAWER_OPEN) hydrateFocusReachable(reachable); // fire-and-forget; re-renders itself when it lands
  }
  // while focused, the count is the focus itself, not however many of its rows have loaded
  var focusCount = space && space.pathFocusId ? space.pathReachable.size : null;
  entityStatus(focusCount !== null ? focusCount.toLocaleString() + ' in focus' : filtered.length + ' of ' + SET.length + ' entities');
  const countEl = $('browse-drawer-count'); if (countEl) countEl.textContent = OBJECTS_REFETCHING ? '\u2026' : (focusCount !== null ? focusCount : filtered.length).toLocaleString();
  // the 1,500 rows are drawn when the drawer is open (opening it draws them, see the toggle above):
  // drawn shut they cost the first draw of the Map about 0.15 s for nothing anyone could see
  if (TABLE_DRAWER_OPEN) renderTableProjection($('browse-table'), filtered);
}
// Shares the selection between the space canvas and the table drawer. space.js calls
// this via its onFocus hook (index.html's module script wires window.onSpaceFocus
// through); console.js's own inspectOnly/focus reach FOCUS directly and call it too so a
// table click paints the same way.
function onSpaceFocus(id) {
  FOCUS = id;
  if (id) { mapHintHide(); $('main').classList.remove('righthidden'); } // a click on something opens the panel that says what it is
  renderBreadcrumbs();
  if (ACTIVE_SURFACE === 'browse') {
    renderEntityExplorerStage(); // repaints the 'sel' row
    renderEntityToolbar(); // review flaw #5: the header total must track the focus too
  }
}
window.onSpaceFocus = onSpaceFocus;
window.onSpaceStatus = function() { if (ACTIVE_SURFACE === 'browse') renderEntityToolbar(); };
// The map is built when it is first opened: what was chosen before that is applied now.
window.onSpaceReady = function() {
  syncSpaceTypeFilter(); syncSpaceProjectFilter();
  if (ACTIVE_SURFACE !== 'browse') window.OsirisSpace.pause();
  else { renderEntityExplorerStage(); renderEntityToolbar(); }
};

// ── Key/ID rendering ─────────────────────────────────────────────────────────
// A key is either a NAME (repo:osiris -> "osiris", a handle, a slug) or an OPAQUE
// digest (a uuid, a commit sha, a 32-hex canonical). Names are meaningful to a human
// and must survive intact; digests carry no meaning in the middle, so they abbreviate
// head+tail the way a wallet address does. Truncating a name from the right is the
// worst of both: it destroys the only part that identified the thing.
function keyLabel(o) {
  var raw = o.canonical || '';
  if (raw.indexOf(':') !== -1) raw = raw.slice(raw.indexOf(':') + 1);
  if (!raw) raw = o.id || '';
  return raw;
}
function isOpaqueKey(k) {
  // uuid, bare sha, or any long unbroken hex run: nothing a human reads as a word.
  return /^[0-9a-f-]{12,}$/i.test(k) || /[0-9a-f]{16,}/i.test(k);
}
function abbrevKey(k, head, tail) {
  head = head || 6; tail = tail || 4;
  if (k.length <= head + tail + 1) return k;
  return k.slice(0, head) + '\u2026' + k.slice(-tail);
}
// NAMES up to ~24 chars render whole; longer names and all digests abbreviate.
function renderKey(o) {
  var k = keyLabel(o);
  if (!k) return '';
  var shown = isOpaqueKey(k) ? abbrevKey(k) : (k.length <= 24 ? k : abbrevKey(k, 14, 6));
  var cls = 'ee-canon-mono' + (isOpaqueKey(k) ? '' : ' is-name');
  return '<span class="' + cls + '" title="' + esc(k) + '">' + esc(shown) + '</span>';
}

// ── Table Projection ─────────────────────────────────────────────────────────
// The old footer here claimed "Showing first 300 of X" while actually rendering EVERY
// row in `shown`, unsliced (#93 item 2): a footer that asserts a conclusion the render
// doesn't support is exactly the fact-vs-conclusion distinction the project index's own
// flag copy needed too. Replaced with what's actually true: how many are loaded, out of
// the real total when known (#196's /objects/counts), plus Load More when the server
// signaled there might be more (loadObjectSet's own heuristic, not a promise).
function objectSetFooterHtml() {
  var total = TRUE_COUNTS ? TRUE_COUNTS.total : null;
  var loadedText = 'Showing ' + SET.length.toLocaleString() + (total != null ? ' of ' + total.toLocaleString() : '') + ' in the list';
  var btn = OBJECTS_HAS_MORE
    ? '<button class="iconbtn" data-auto-more style="margin-left:10px" onclick="loadMoreObjects()"' + (OBJECTS_LOADING_MORE ? ' disabled' : '') + '>Reading more…</button>'
    : '';
  return '<div class="o-faint" style="padding:12px;text-align:center">' + esc(loadedText) + btn + '</div>';
}
function dateHeadHtml() {
  var moved = TABLE_DATE_KIND === 'moved', byDate = TABLE_SORT_COL === 'date';
  var made = !moved && byDate, last = moved && byDate;
  return '<button type="button" class="tbl-kind' + (made ? ' on' : '') + '" onclick="' + (made ? "toggleTableSort('date')" : "setDateKind('made')") + '">Made' + (made ? sortIcon('date') : '') + '</button>' +
         '<button type="button" class="tbl-kind' + (last ? ' on' : '') + '" onclick="setDateKind(\'moved\')">Last moved' + (last ? sortIcon('date') : '') + '</button>';
}
function renderTableProjection(container, items) {
  var sorters = { name: function(o){return (o.display_label || o.name || '').toLowerCase();}, type: function(o){return (o.type || '').toLowerCase();}, status: function(o){return (o.status || 'active').toLowerCase();}, date: function(o){return o.created_at || '';} };
  var byServer = TABLE_SORT_ASKED && (TABLE_SORT_COL === 'date' || TABLE_SORT_COL === 'name');   // then the rows already stand in the server's order
  var shown = byServer ? [].concat(items) : [].concat(items).sort(function(a, b) { var va = sorters[TABLE_SORT_COL] ? sorters[TABLE_SORT_COL](a) : (a.created_at || ''); var vb = sorters[TABLE_SORT_COL] ? sorters[TABLE_SORT_COL](b) : (b.created_at || ''); return TABLE_SORT_DIR === 'asc' ? va.localeCompare(vb) : vb.localeCompare(va); });
  if (!shown.length) { container.innerHTML = '<div class="o-empty" style="padding:40px 20px" role="status">' + (OBJECTS_REFETCHING ? 'Reading\u2026' : OBJECTS_FAILED ? 'The list could not be read. <button type="button" class="home-act" onclick="refetchFilteredObjectSet()">Try again</button>' : 'No matching entities.') + '</div>'; return; }
  container.innerHTML = '<table class="ee-table"><thead><tr><th style="width:105px;cursor:pointer" onclick="toggleTableSort(\'type\')">Type' + sortIcon('type') + '</th><th style="width:150px">Key / ID</th><th style="cursor:pointer" onclick="toggleTableSort(\'name\')">Summary' + sortIcon('name') + '</th><th style="width:150px;white-space:nowrap">' + dateHeadHtml() + '</th><th style="width:75px;text-align:right;cursor:pointer" onclick="toggleTableSort(\'status\')">Status' + sortIcon('status') + '</th></tr></thead><tbody>' +
  tableRowsHtml(shown) + '</tbody></table>' + tableMoreHtml() + objectSetFooterHtml();
}
// The first rows are drawn at once and the rest as the end of the table is scrolled to: the page does not build thousands of rows to show
// forty, nothing jumps (rows come after the ones in view), and there are no pages. The count starts again when the order or the
// filter changes.
const TABLE_FIRST = 120, TABLE_STEP = 240;
var TABLE_ALL = [], TABLE_SHOWN = TABLE_FIRST, TABLE_KEY = '';
function tableRowsHtml(shown) {
  var key = [TABLE_SORT_COL, TABLE_SORT_DIR, TABLE_DATE_KIND, ENTITY_SEARCH_QUERY, Array.from(SELECTED_ENTITY_TYPES).join(','), SELECTED_REPOS.join(',')].join('|');
  if (key !== TABLE_KEY) { TABLE_KEY = key; TABLE_SHOWN = TABLE_FIRST; }
  TABLE_ALL = shown;
  return shown.slice(0, TABLE_SHOWN).map(renderTableRow).join('');
}
function tableMoreHtml() { return TABLE_ALL.length > TABLE_SHOWN ? '<div data-auto-more onclick="tableMore()" role="status">Reading more\u2026</div>' : ''; }
function tableMore() {
  var tb = document.querySelector('#browse-table tbody'), mark = document.querySelector('#browse-table [onclick="tableMore()"]'); if (!tb) return;
  var next = TABLE_ALL.slice(TABLE_SHOWN, TABLE_SHOWN + TABLE_STEP); TABLE_SHOWN += next.length;
  tb.insertAdjacentHTML('beforeend', next.map(renderTableRow).join(''));
  if (mark) { if (TABLE_ALL.length <= TABLE_SHOWN) mark.remove(); else mark.replaceWith(mark.cloneNode(true)); }   // lines.js presses a line once: the next one is a new line
}
// The day a thing was made as the reader's own clock says it (the server's time is UTC: in the evening that is the next day).
function tableDay(iso) {
  var d = iso ? new Date(iso) : null; if (!d || isNaN(d.getTime())) return '';
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
}
// A summary that only says the title again (the title is its first words, cut or not) is not written a second time.
function tableSaysAgain(title, summary) {
  var flat = function(t) { return String(t || '').replace(/\u2026|\.\.\./g, '').replace(/\s+/g, ' ').trim().toLowerCase(); }, a = flat(title), b = flat(summary);
  return !b || a === b || (a.length >= 8 && b.indexOf(a) === 0);
}
function renderTableRow(o) {
  var isSel = FOCUS === o.id, isExp = EXPANDED_ROWS.has(o.id), p = o.props || {};
  var summary = p.summary || p.rationale || p.statement || p.description || p.title || '';
  var dateStr = tableDay(TABLE_DATE_KIND === 'moved' && TABLE_SORT_COL === 'date' && o.last_moved ? o.last_moved : o.created_at);
  var grade = (p.evidence_class || p.grade || 'self_declared').toLowerCase(), source = p.source_id || p.source_label || p.source || '';
  var tColor = '#6e7681';
  try { tColor = Osiris.ty(o.type).c || '#6e7681'; } catch(e) {}
  return '<tr class="ee-row' + (isSel ? ' sel' : '') + (isExp ? ' expanded' : '') + '" onclick="inspectAndToggleRow(\'' + o.id + '\')" ondblclick="primaryAction(\'' + o.id + '\', \'' + esc(o.type) + '\')">' +
    '<td><span class="ee-type-pill" style="border-color:' + tColor + '40;color:' + tColor + ';background:' + tColor + '18"><span class="dot" style="background:' + tColor + '"></span> ' + esc(o.type) + '</span> ' + edgeCountBadge(o.id) + '</td>' +
    '<td>' + renderKey(o) + '</td>' +
    '<td class="ee-summary-cell"><div class="ee-name">' + '<button type="button" class="sty-name" data-story="' + esc(o.id) + '" title="Open the story of this">' + esc(o.display_label || o.name || summary || o.id) + '</button></div>' + (summary && !tableSaysAgain(o.display_label || o.name, summary) ? '<div class="ee-summary-preview">' + esc(summary) + '</div>' : '') + '</td>' +
    '<td title="' + esc(o.created_at ? new Date(o.created_at).toLocaleString() : '') + '" style="color:var(--muted);font-size:11px;font-family:var(--font-mono)">' + esc(dateStr) + '</td>' +
    '<td style="text-align:right">' + ((o.status || 'active') === 'active' ? '' : '<span class="ee-status status-' + esc(o.status) + '">' + esc(o.status) + '</span>') + '</td>' +
    '</tr>' +
    (isExp ? '<tr class="ee-tray-row"><td colspan="5"><div class="ee-inline-tray"><div class="ee-tray-head"><span class="ee-tray-title">STATEMENT / RATIONALE</span><div class="ee-tray-badges">' + (grade ? '<span class="card-tag grade-' + esc(grade) + '">' + esc(grade.replace(/_/g, ' ')) + '</span>' : '') + (source ? '<span class="card-tag">source: ' + esc(source) + '</span>' : '') + '<button class="iconbtn" style="padding:1px 6px;font-size:10px" onclick="event.stopPropagation();focusThing(\'' + o.id + '\')">Open in Graph &#9658;</button></div></div><div class="ee-tray-body">' + esc(summary || o.name || '') + '</div>' + (Object.keys(p).length ? '<div class="ee-tray-props">' + Object.entries(p).filter(function(e){return ['summary','rationale','statement','title','description'].indexOf(e[0]) === -1;}).slice(0, 8).map(function(e){return '<div class="ee-prop-item"><span class="ee-prop-k">' + esc(e[0]) + ':</span> <span class="ee-prop-v">' + esc(String(e[1])) + '</span></div>';}).join('') + '</div>' : '') + '</div></td></tr>' : '');
}

// THE SETTINGS PANE embeds this section (Registry) too: same containerId-tracking
// pattern renderKeyInto/renderOffloadInto above already use.
// The Settings pane wraps each panel in its own titled section, so a panel embedded there
// drops its own title (the same word twice) and its standalone centring padding.
function panelEmbedded(containerId) { return /^settings-/.test(containerId || ''); }
function panelTitleHtml(containerId, title, mb) {
  return panelEmbedded(containerId) ? '' :
    '<h2 style="font-size:13px;text-transform:uppercase;letter-spacing:0.5px;color:var(--muted);margin-bottom:' + (mb || 4) + 'px">' + title + '</h2>';
}
// ISO timestamps with microseconds are for machines: show a person the local date and time.
function fmtWhen(iso) {
  var d = new Date(iso);
  if (!iso || isNaN(d.getTime())) return iso || '';
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}


// ── The Key Panel (over the soul-key encryption-key lifecycle) ───────────────────────
// Status card + init/rotate/restore-drill over GET/POST /soul-key/*, plus browser
// WebAuthn PRF recovery enrollment and recovery, over its own routes (POST /soul-key/
// recovery-material[/complete], GET /soul-key/recovery-blob, POST /soul-key/
// recover-from-browser; see src/orchestrator/soul_key_recovery_material.py) alongside the
// CLI's own enroll-recovery/recover, which stay CLI-only. This browser path is SEPARATE
// and ADDITIONAL; the CLI one is never removed.
//
// RP ID is read live, not hard-coded: the console is served at 127.0.0.1:8011/
// localhost:8011 over plain http, a WebAuthn secure context ONLY for the literal hostname
// "localhost" ("osiris.local", an earlier fixed constant, could never interoperate with a
// real browser). rp_id is now a settings-registry knob (`soul_key.rp_id`, default
// "localhost") BOTH the CLI enrollment and this page read live; GET /soul-key/status
// returns it as `rp_id`, so this page never hard-codes it. Both buttons below fetch
// status first and pre-check document.location.hostname against THAT value before ever
// touching WebAuthn, showing a clear error instead of letting the browser throw an opaque
// SecurityError; the operator opens the console as http://localhost:8011, not 127.0.0.1,
// when enrolling.
//
// FERNET-COMPATIBLE WRAP FORMAT, CROSS-VERIFIED (not just spec-followed): the HKDF
// params and the hand-rolled Fernet token format below (fernetEncryptBytes/
// fernetDecryptBytes) were checked byte-for-byte against Python's own
// cryptography.fernet.Fernet + HKDF (soul_crypto.py's own _hkdf_wrap_key) via a
// throwaway Node+Python cross-check before landing: both directions round-tripped
// (JS-wrapped token decrypts correctly under Python's Fernet, and vice versa). What
// COULD NOT be verified without real hardware: the actual navigator.credentials
// create/get PRF exchange itself (no FIDO2 device, no real browser session in this
// build environment), flagged explicitly here, matching the same honesty
// soul_crypto.py's own FIDO2 section states about its CLI counterpart. One real
// enroll+recover cycle against the operator's own Security Key, from an actual
// browser, is owed before this is trusted as a live recovery path.
//
// GET /soul-key/status returning 404 (no route mounted) degrades to a plain notice
// rather than an error, since "not deployed yet" is the expected common case today,
// never a broken panel. Reached via CMD-K ("Key…").
function keyBackendLabel(b) {
  if (b === 'host-cred') return 'system credential store';
  if (b === 'host+tpm2') return 'system credential store with hardware chip';
  if (b === 'file') return 'plain file, no hardware protection';
  if (b === 'missing') return 'not set up';
  return b || 'unknown';
}
function keyAgeProse(seconds) {
  if (seconds == null) return '';
  if (seconds < 3600) return Math.round(seconds / 60) + 'm ago';
  if (seconds < 86400) return Math.round(seconds / 3600) + 'h ago';
  return Math.round(seconds / 86400) + 'd ago';
}
var KEY_STATUS = null, KEY_CONTAINER_ID = 'result';
// THE SETTINGS PANE EMBEDS this section rather than re-implementing it:
// renderKeyInto(containerId) is the shared fetch+render, tracking KEY_CONTAINER_ID so
// every action handler's own "refresh after success" call (renderKeyInto(KEY_
// CONTAINER_ID)) lands back in whichever container is currently showing it, the
// standalone panel (#result) or the pane's own embedded section, without either
// context needing its own copy of this logic.
async function renderKeyInto(containerId) {
  KEY_CONTAINER_ID = containerId;
  var container = $(containerId);
  if (!container) return;
  container.innerHTML = '<div class="o-empty" style="padding:40px">Loading encryption key status…</div>';
  var res;
  try {
    res = await fetch('/soul-key/status');
  } catch (e) {
    container.innerHTML = '<div class="o-empty" style="padding:40px">Could not check the encryption key status.</div>';
    return;
  }
  if (res.status === 404) {
    container.innerHTML = '<div style="padding:16px;max-width:700px;margin:0 auto">' +
      '<h2 style="font-size:13px;text-transform:uppercase;letter-spacing:0.5px;color:var(--muted);margin-bottom:4px">Key</h2>' +
      '<div class="o-empty" style="padding:40px">Encryption key setup is not available in this deployment yet. ' +
      '<button class="iconbtn" onclick="renderKeyInto(KEY_CONTAINER_ID)">Check again</button></div></div>';
    return;
  }
  KEY_STATUS = await res.json();
  container.innerHTML = renderKeyPanelHtml(KEY_STATUS);
}
async function renderKeyPanel() {
  const container = $('result'); showPanel();
  $('entity-taxonomy-bar').style.display = 'none';
  await renderKeyInto('result');
}
function renderKeyPanelHtml(s) {
  // THE FIRST-RUN STEPPER OWNS THE FLAGS NOW: a missing recovery method and a
  // nonzero legacy-row count used to render here as their own red warning
  // paragraphs; both now live as steps on the Readiness stepper above, one line
  // each. This table stays, the two paragraphs don't.
  var enrollBtn = (s.present && (s.recovery_paths_enrolled || []).length === 0)
    ? '<button class="iconbtn" onclick="enrollRecoveryBrowser()" ' +
      'title="Or run osiris soul-key enroll-recovery in a terminal.">' +
      'Add a recovery method with a security key</button> '
    : '';
  var rotating = s.rotation_in_flight
    ? '<div style="margin:8px 0"><span>Key replacement in progress.</span> ' +
      '<button class="iconbtn" onclick="finishKeyRotate()">Finish replacement</button></div>' : '';
  var actions = !s.present
    ? '<div style="margin-bottom:8px"><label>Storage method: <select id="key-init-backend">' +
      '<option value="">Default for this machine</option>' +
      '<option value="host-cred">System credential store</option>' +
      '<option value="host+tpm2" title="Strongest option. Needs the tss Linux group ' +
      '(sudo usermod -aG tss $USER, then log out and back in).">' +
      'System credential store with hardware chip</option>' +
      '<option value="file">Plain file, no hardware protection</option></select></label></div>' +
      '<div style="margin-bottom:8px"><label><input type="checkbox" id="key-init-restart" checked /> ' +
      'Restart the services now</label></div>' +
      '<button class="iconbtn" onclick="initKey()">Set up the encryption key</button> ' +
      '<button class="iconbtn" onclick="recoverKeyBrowser()">Recover using a security key</button>'
    : (s.rotation_in_flight ? '' :
       enrollBtn +
       '<details class="adv-section"><summary>Advanced</summary>' +
       '<div style="margin:8px 0"><label><input type="checkbox" id="key-rotate-confirm" ' +
       'onchange="$(\'key-rotate-btn\').disabled = !this.checked" /> ' +
       'I understand existing data will move to a new key</label></div>' +
       '<button class="iconbtn" id="key-rotate-btn" disabled onclick="rotateKey()">Replace the encryption key</button> ' +
       '<button class="iconbtn" onclick="restoreDrillKey()">Test restore</button></details>');
  return '<div style="' + (panelEmbedded(KEY_CONTAINER_ID) ? '' : 'padding:16px;max-width:700px;margin:0 auto') + '">' +
    panelTitleHtml(KEY_CONTAINER_ID, 'Key') +
    '<div class="o-faint" style="margin-bottom:8px" title="Set it up, replace it, or add a way to recover it.">The key that protects stored data.</div>' +
    '<table class="ee-table ee-form"><tbody>' +
    '<tr><td>Set up</td><td>' + (s.present ? 'yes' : 'no') + '</td></tr>' +
    '<tr><td>Storage method</td><td>' + esc(keyBackendLabel(s.backend)) + '</td></tr>' +
    '<tr><td>File location</td><td><code>' + esc(s.path || '') + '</code></td></tr>' +
    '<tr><td>Created</td><td>' + esc(keyAgeProse(s.created_age_seconds)) + '</td></tr>' +
    '<tr><td>Recovery methods</td><td>' +
    esc((s.recovery_paths_enrolled || []).join(', ') || 'none') + '</td></tr>' +
    '</tbody></table>' + rotating +
    '<div style="margin-top:12px">' + actions + '</div>' +
    '<pre id="key-out" class="o-faint" style="white-space:pre-wrap;margin-top:12px"></pre></div>';
}
async function initKey() {
  var backendEl = $('key-init-backend');
  var backend = (backendEl && backendEl.value) || null;
  var restart = !$('key-init-restart') || $('key-init-restart').checked;
  var out = $('key-out'); if (out) out.textContent = 'Setting up…';
  var res = await fetch('/soul-key/init', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ backend: backend, restart: restart }),
  }).then(function(r){ return r.json(); });
  if (out) out.textContent = JSON.stringify(res, null, 2);
  if (res.error) { setStatus('Setup failed: ' + res.error); return; }
  setStatus('Encryption key set up (' + res.backend + ').' +
    (res.restart_hint ? ' ' + res.restart_hint : ''));
  renderKeyInto(KEY_CONTAINER_ID);
  refreshReadinessIfShown();
}
async function rotateKey() {
  var out = $('key-out'); if (out) out.textContent = 'Replacing…';
  var res = await fetch('/soul-key/rotate', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ finish: false }),
  }).then(function(r){ return r.json(); });
  if (out) out.textContent = JSON.stringify(res, null, 2);
  if (res.error) { setStatus('Replace failed: ' + res.error); return; }
  setStatus('Replacement begun. See the results above. Finish once the item count above reads zero.');
  renderKeyInto(KEY_CONTAINER_ID);
  refreshReadinessIfShown();
}
async function finishKeyRotate() {
  var out = $('key-out'); if (out) out.textContent = 'Finishing…';
  var res = await fetch('/soul-key/rotate', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ finish: true }),
  }).then(function(r){ return r.json(); });
  if (out) out.textContent = JSON.stringify(res, null, 2);
  if (res.error) {
    setStatus('Finish failed: ' + res.error + (res.census ? '. Items still outstanding.' : ''));
    return;
  }
  setStatus('Replacement finished (' + res.backend + ').');
  renderKeyInto(KEY_CONTAINER_ID);
  refreshReadinessIfShown();
}
async function restoreDrillKey() {
  var out = $('key-out'); if (out) out.textContent = 'Testing every offsite copy…';
  var res = await fetch('/soul-key/restore-drill', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({}),
  }).then(function(r){ return r.json(); });
  if (out) out.textContent = JSON.stringify(res, null, 2);
  if (res.error) { setStatus('Test failed: ' + res.error); return; }
  setStatus(res.all_ok ? 'Test restore: every copy is readable.' : 'Test restore: at least one copy failed. See the results above.');
  refreshReadinessIfShown();
}

// ── Browser recovery crypto ────────────────────────────────────────────────────────────
// Cross-verified against src/ingest/soul_crypto.py's own HKDF params and Python's
// cryptography.fernet.Fernet wire format; see this section's own header comment above.
function b64urlEncodeBytes(bytes) {
  var bin = '';
  for (var i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function b64urlDecodeToBytes(str) {
  str = str.replace(/-/g, '+').replace(/_/g, '/');
  while (str.length % 4) str += '=';
  var bin = atob(str);
  var out = new Uint8Array(bin.length);
  for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
async function hkdfWrapKeyMaterial(prfOutputBytes) {
  // Matches soul_crypto.py's own _hkdf_wrap_key exactly: HKDF-SHA256, length=32,
  // salt=None, info=b"osiris-soul-key-recovery-wrap". Python's cryptography HKDF
  // treats salt=None as zero-padded-to-blocksize -- equivalent to an EMPTY salt
  // here, since HMAC's own key-padding rule makes a 0-byte key and a 32-zero-byte
  // key identical once padded to SHA-256's 64-byte block size (verified, not just
  // asserted -- see this section's own header comment).
  var hkdfKey = await crypto.subtle.importKey('raw', prfOutputBytes, 'HKDF', false, ['deriveBits']);
  var info = new TextEncoder().encode('osiris-soul-key-recovery-wrap');
  var bits = await crypto.subtle.deriveBits(
    { name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: info }, hkdfKey, 256);
  return new Uint8Array(bits);
}
function _u64be(n) {
  var out = new Uint8Array(8), big = BigInt(n);
  for (var i = 7; i >= 0; i--) { out[i] = Number(big & 0xffn); big >>= 8n; }
  return out;
}
function _concatBytes() {
  var arrs = Array.prototype.slice.call(arguments);
  var total = arrs.reduce(function(n, a) { return n + a.length; }, 0);
  var out = new Uint8Array(total), off = 0;
  arrs.forEach(function(a) { out.set(a, off); off += a.length; });
  return out;
}
async function fernetEncryptBytes(derivedKey32, plaintextBytes) {
  // Fernet's own key split (cryptography.fernet.Fernet.__init__): first 16 bytes
  // of the derived key = HMAC signing key, last 16 = AES-128 encryption key. Token
  // wire format: version(1) || timestamp(8, big-endian) || iv(16) || ciphertext
  // (PKCS7-padded, which AES-CBC's own encrypt op applies automatically) || hmac(32).
  var signingKey = derivedKey32.slice(0, 16), encKey = derivedKey32.slice(16, 32);
  var iv = crypto.getRandomValues(new Uint8Array(16));
  var aesKey = await crypto.subtle.importKey('raw', encKey, 'AES-CBC', false, ['encrypt']);
  var ciphertext = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-CBC', iv: iv }, aesKey, plaintextBytes));
  var version = new Uint8Array([0x80]);
  var ts = _u64be(Math.floor(Date.now() / 1000));
  var signingInput = _concatBytes(version, ts, iv, ciphertext);
  var hmacKey = await crypto.subtle.importKey('raw', signingKey, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  var hmac = new Uint8Array(await crypto.subtle.sign('HMAC', hmacKey, signingInput));
  return b64urlEncodeBytes(_concatBytes(signingInput, hmac));
}
async function fernetDecryptBytes(derivedKey32, token) {
  var signingKey = derivedKey32.slice(0, 16), encKey = derivedKey32.slice(16, 32);
  var raw = b64urlDecodeToBytes(token);
  var iv = raw.slice(9, 25);
  var ciphertext = raw.slice(25, raw.length - 32);
  var hmacTag = raw.slice(raw.length - 32);
  var signingInput = raw.slice(0, raw.length - 32);
  var hmacKey = await crypto.subtle.importKey('raw', signingKey, { name: 'HMAC', hash: 'SHA-256' }, false, ['verify']);
  var ok = await crypto.subtle.verify('HMAC', hmacKey, hmacTag, signingInput);
  if (!ok) throw new Error('Could not read the recovery method. Wrong security key, or the saved data is damaged.');
  var aesKey = await crypto.subtle.importKey('raw', encKey, 'AES-CBC', false, ['decrypt']);
  return new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-CBC', iv: iv }, aesKey, ciphertext));
}
async function _sha256FingerprintHex16(bytes) {
  var digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  return Array.from(digest.slice(0, 8)).map(function(b) { return b.toString(16).padStart(2, '0'); }).join('');
}
function _webauthnPrfAvailable() {
  return !!(window.PublicKeyCredential && navigator.credentials && crypto.subtle);
}
function _rpOriginOk(rpId) {
  return document.location.hostname === rpId;
}

// ── Browser recovery enrollment (piece 2, enroll direction) ────────────────────────────
async function enrollRecoveryBrowser() {
  var out = $('key-out');
  if (!_webauthnPrfAvailable()) { setStatus('This browser has no WebAuthn/PRF support.'); return; }
  if (out) out.textContent = 'Checking settings…';
  var status = await fetch('/soul-key/status').then(function(r){ return r.json(); });
  var rpId = status.rp_id;
  if (!rpId) { setStatus('Could not find the setting needed to add this recovery method.'); return; }
  if (!_rpOriginOk(rpId)) {
    setStatus('This page is open at "' + document.location.hostname + '", not "' +
      rpId + '". The browser will not allow a security key on a different address. ' +
      'Open the console as http://' + rpId + ':8011 instead.');
    return;
  }
  if (out) out.textContent = 'Preparing…';
  var issued = await fetch('/soul-key/recovery-material', {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}',
  }).then(function(r){ return r.json(); });
  if (issued.error) { if (out) out.textContent = issued.error; setStatus('Setup failed: ' + issued.error); return; }
  try {
    if (out) out.textContent = 'Touch your security key now.';
    var rawKey = b64urlDecodeToBytes(issued.raw_key);
    var credential = await navigator.credentials.create({ publicKey: {
      rp: { id: rpId, name: 'Osiris encryption key' },
      user: { id: crypto.getRandomValues(new Uint8Array(16)), name: 'encryption-key', displayName: 'Osiris encryption key' },
      challenge: crypto.getRandomValues(new Uint8Array(32)),
      pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
      authenticatorSelection: { residentKey: 'required', userVerification: 'required' },
      extensions: { prf: {} },
    }});
    var salt = crypto.getRandomValues(new Uint8Array(32));
    if (out) out.textContent = 'Touch your security key again to finish setup.';
    var assertion = await navigator.credentials.get({ publicKey: {
      challenge: crypto.getRandomValues(new Uint8Array(32)), rpId: rpId,
      allowCredentials: [{ type: 'public-key', id: credential.rawId }],
      userVerification: 'required',
      extensions: { prf: { eval: { first: salt } } },
    }});
    var prfResults = assertion.getClientExtensionResults().prf;
    if (!prfResults || !prfResults.results || !prfResults.results.first) {
      throw new Error('This security key does not support the required feature.');
    }
    var prfOutput = new Uint8Array(prfResults.results.first);
    var wrapKey = await hkdfWrapKeyMaterial(prfOutput);
    var wrappedToken = await fernetEncryptBytes(wrapKey, rawKey);
    var fingerprint = await _sha256FingerprintHex16(rawKey);
    if (out) out.textContent = 'Saving the recovery method…';
    var res = await fetch('/soul-key/recovery-material/complete', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        token: issued.token,
        credential_id: b64urlEncodeBytes(new Uint8Array(credential.rawId)),
        salt: b64urlEncodeBytes(salt), wrapped_key: wrappedToken,
        key_fingerprint: fingerprint, rp_id: rpId,
      }),
    }).then(function(r){ return r.json(); });
    if (out) out.textContent = JSON.stringify(res, null, 2);
    if (res.error) { setStatus('Setup failed: ' + res.error); return; }
    setStatus('Recovery method added.');
    renderKeyInto(KEY_CONTAINER_ID);
    refreshReadinessIfShown();
  } catch (e) {
    if (out) out.textContent = String((e && e.message) || e);
    setStatus('Setup failed: ' + ((e && e.message) || e));
  }
}

// ── Browser recovery (recover direction: a box with no live key) ──────────────────────
async function recoverKeyBrowser() {
  var out = $('key-out');
  if (!_webauthnPrfAvailable()) { setStatus('This browser has no WebAuthn/PRF support.'); return; }
  if (out) out.textContent = 'Reading the saved recovery method…';
  var blob = await fetch('/soul-key/recovery-blob').then(function(r){ return r.json(); });
  if (blob.error) { if (out) out.textContent = blob.error; setStatus('Recovery failed: ' + blob.error); return; }
  // The security key was registered against this saved rp_id value, not a guess -- that
  // is the address the browser must present for the key to answer.
  if (!_rpOriginOk(blob.rp_id)) {
    setStatus('This page is open at "' + document.location.hostname + '", not "' +
      blob.rp_id + '". Open the console as http://' + blob.rp_id + ':8011 to recover.');
    return;
  }
  var status = await fetch('/soul-key/status').then(function(r){ return r.json(); });
  try {
    var credentialId = b64urlDecodeToBytes(blob.credential_id);
    var salt = b64urlDecodeToBytes(blob.salt);
    if (out) out.textContent = 'Touch your security key now.';
    var assertion = await navigator.credentials.get({ publicKey: {
      challenge: crypto.getRandomValues(new Uint8Array(32)), rpId: blob.rp_id,
      allowCredentials: [{ type: 'public-key', id: credentialId }],
      userVerification: 'required',
      extensions: { prf: { eval: { first: salt } } },
    }});
    var prfResults = assertion.getClientExtensionResults().prf;
    if (!prfResults || !prfResults.results || !prfResults.results.first) {
      throw new Error('This security key does not match the one used to set up recovery.');
    }
    var prfOutput = new Uint8Array(prfResults.results.first);
    var wrapKey = await hkdfWrapKeyMaterial(prfOutput);
    var rawKey = await fernetDecryptBytes(wrapKey, blob.wrapped_key);
    var fingerprint = await _sha256FingerprintHex16(rawKey);
    if (fingerprint !== blob.key_fingerprint) {
      throw new Error('The recovered key does not match its saved record. Refusing to use it.');
    }
    if (out) out.textContent = 'Finishing recovery…';
    var res = await fetch('/soul-key/recover-from-browser', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        raw_key: b64urlEncodeBytes(rawKey), key_fingerprint: fingerprint,
        resolved_path: status.path,
      }),
    }).then(function(r){ return r.json(); });
    if (out) out.textContent = JSON.stringify(res, null, 2);
    if (res.error) { setStatus('Recovery failed: ' + res.error); return; }
    setStatus('Encryption key recovered (' + res.backend + ').');
    renderKeyInto(KEY_CONTAINER_ID);
    refreshReadinessIfShown();
  } catch (e) {
    if (out) out.textContent = String((e && e.message) || e);
    setStatus('Recovery failed: ' + ((e && e.message) || e));
  }
}

// ── The Offload Targets Panel ──────────────────────────────────────────────────────────
// One row per backup.offload_targets entry, live presence off GET /backup-settings
// (local kind: real findmnt-backed present/writable/free_bytes; restic kind: presence
// is always null by design, reachability is a network fact this endpoint never checks,
// backup_validation.py's own repeated law). Edits are a single full-array replace
// through POST /backup-settings, the same write endpoint the Settings panel's own backup
// section already uses; no separate add/remove endpoint exists. vault_path stays
// read-only here (its own editable field lives in Settings, one write endpoint, never two).
// Reached via CMD-K ("Offload Targets…").
var OFFLOAD_ROWS = null, OFFLOAD_VAULT = null, OFFLOAD_CONTAINER_ID = 'result';
// THE SETTINGS PANE EMBEDS this section too: renderOffloadInto tracks
// OFFLOAD_CONTAINER_ID so the row-editing helpers below (which used to hard-code
// #result) write back into whichever container currently shows this panel.
async function renderOffloadInto(containerId) {
  OFFLOAD_CONTAINER_ID = containerId;
  var container = $(containerId);
  if (!container) return;
  container.innerHTML = '<div class="o-empty" style="padding:40px">Loading offload targets…</div>';
  var settings;
  try {
    settings = await fetch('/backup-settings').then(function(r) { return r.json(); });
  } catch (e) {
    container.innerHTML = '<div class="o-empty" style="padding:40px">Could not load backup settings.</div>';
    return;
  }
  OFFLOAD_ROWS = (settings.offload_targets || []).map(function(t) { return Object.assign({}, t); });
  OFFLOAD_VAULT = settings.vault_path;
  container.innerHTML = renderOffloadPanelHtml();
}
async function renderOffloadPanel() {
  const container = $('result'); showPanel();
  $('entity-taxonomy-bar').style.display = 'none';
  await renderOffloadInto('result');
}
function offloadPresenceCell(t) {
  if (t.kind !== 'local') {
    return '<span class="o-faint" title="Connection is not checked automatically for a remote repository">Not checked</span>';
  }
  var p = t.presence;
  if (!p) return '<span class="o-faint" title="No expected folder is set">-</span>';
  var dot = p.present
    ? '<span style="color:var(--accent)" title="Connected now">● Connected</span>'
    : '<span class="o-faint" title="Not connected right now. Expected for a target that is only sometimes plugged in.">○ Not connected</span>';
  var extra = p.present
    ? ' <span class="o-faint">' + (p.writable === false ? 'read-only' : 'writable') +
      (p.free_bytes != null ? ', ' + Math.round(p.free_bytes / 1024 ** 3) + ' GB free' : '') + '</span>'
    : '';
  return dot + extra;
}
function offloadRowHtml(t, i) {
  var kindOpts = ['local', 'restic'].map(function(k) {
    return '<option value="' + k + '"' + (t.kind === k ? ' selected' : '') + '>' + offloadKindLabel(k) + '</option>';
  }).join('');
  return '<tr>' +
    '<td data-label="Name"><input id="off-name-' + i + '" value="' + esc(t.name || '') + '" style="width:110px" /></td>' +
    '<td data-label="Type"><select id="off-kind-' + i + '" onchange="renderOffloadPanel_refreshRow(' + i + ')">' + kindOpts + '</select></td>' +
    '<td data-label="Location"><input id="off-url-' + i + '" value="' + esc(t.path_or_url || '') + '" style="width:320px" ' +
    'placeholder="Folder path, or repository address" title="' + esc(t.path_or_url || '') + '" /></td>' +
    '<td data-label="Expected folder"><input id="off-mount-' + i + '" value="' + esc(t.expected_mountpoint || '') + '" style="width:150px" ' +
    (t.kind === 'local' ? 'placeholder="Expected folder"' : 'placeholder="(not used)" disabled') + ' /></td>' +
    '<td data-label="Schedule"><input id="off-sched-' + i + '" value="' + esc(t.schedule || '') + '" style="width:110px" placeholder="e.g. daily" /></td>' +
    '<td data-label="Enabled"><input type="checkbox" id="off-enabled-' + i + '"' + (t.enabled ? ' checked' : '') + ' /></td>' +
    '<td data-label="Status">' + offloadPresenceCell(t) + '</td>' +
    '<td><button class="iconbtn" onclick="removeOffloadRow(' + i + ')">Remove this place</button></td></tr>';
}
function renderOffloadPanel_refreshRow(i) {
  // The target's kind was flipped client-side only; re-render so the folder field's
  // disabled state matches, without losing any other row's in-progress edits.
  syncOffloadRowsFromDom();
  $(OFFLOAD_CONTAINER_ID).innerHTML = renderOffloadPanelHtml();
}
function syncOffloadRowsFromDom() {
  (OFFLOAD_ROWS || []).forEach(function(t, i) {
    var nameEl = $('off-name-' + i);
    if (!nameEl) return; // row was removed client-side already
    t.name = nameEl.value;
    t.kind = $('off-kind-' + i).value;
    t.path_or_url = $('off-url-' + i).value;
    t.expected_mountpoint = t.kind === 'local' ? ($('off-mount-' + i).value || null) : null;
    t.schedule = $('off-sched-' + i).value;
    t.enabled = $('off-enabled-' + i).checked;
  });
}
function addOffloadRow() {
  syncOffloadRowsFromDom();
  OFFLOAD_ROWS.push({ name: '', kind: 'local', path_or_url: '', expected_mountpoint: null,
                       schedule: '', enabled: false, presence: null });
  $(OFFLOAD_CONTAINER_ID).innerHTML = renderOffloadPanelHtml();
}
function removeOffloadRow(i) {
  syncOffloadRowsFromDom();
  OFFLOAD_ROWS.splice(i, 1);
  $(OFFLOAD_CONTAINER_ID).innerHTML = renderOffloadPanelHtml();
}
function renderOffloadPanelHtml() {
  var rows = (OFFLOAD_ROWS || []).map(function(t, i) { return offloadRowHtml(t, i); }).join('');
  return '<div style="padding:' + (panelEmbedded(OFFLOAD_CONTAINER_ID) ? '0' : '16px 0') + '">' +
    panelTitleHtml(OFFLOAD_CONTAINER_ID, 'Offload targets') +
    '<div class="o-faint" style="margin-bottom:8px" title="' + esc('Copies only: the main working data is never stored here. Storage location: ' +
      (OFFLOAD_VAULT || '(not set, see Registry)')) + '">Copies for a drive or server that is only sometimes connected.</div>' +
    '<div class="ee-form-scroll"><table class="ee-table ee-form"><thead><tr><th>Name</th><th>Type</th><th>Location</th>' +
    '<th>Expected folder</th><th>Schedule</th><th>Enabled</th><th>Status</th><th></th></tr></thead>' +
    '<tbody>' + rows + '</tbody></table></div>' +
    '<div style="margin-top:8px;display:flex;align-items:center;gap:8px;flex-wrap:wrap">' +
    '<button class="iconbtn" onclick="addOffloadRow()">Add a place</button> ' +
    '<label for="offload-reason">Reason for this change:</label>' +
    '<input id="offload-reason" class="filter" style="width:260px;margin:0" oninput="' +
    '$(\'offload-save-btn\').disabled = !this.value.trim()" />' +
    '<button class="iconbtn" id="offload-save-btn" disabled onclick="saveOffloadTargets()">Save</button></div>' +
    '<pre id="offload-out" class="o-faint" style="white-space:pre-wrap;margin-top:12px"></pre></div>';
}
async function saveOffloadTargets() {
  syncOffloadRowsFromDom();
  var reasonEl = $('offload-reason');
  var because = reasonEl ? reasonEl.value.trim() : '';
  if (!because) return;
  var out = $('offload-out'); if (out) out.textContent = 'Saving…';
  var res = await fetch('/backup-settings', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ offload_targets: OFFLOAD_ROWS, because: because }),
  }).then(function(r){ return r.json(); });
  if (res.error) {
    if (out) out.textContent = res.error;
    setStatus('Save failed: ' + res.error);
    return;
  }
  if (out) out.textContent = res.warnings ? 'Saved. Some settings need attention: ' + JSON.stringify(res.warnings) : 'Saved.';
  setStatus('Offload targets saved.');
  renderOffloadInto(OFFLOAD_CONTAINER_ID);
  refreshReadinessIfShown();
}

// What left Settings for a page of its own still opens from the old names.
function openSettings(section) {
  var moved = { vault: 'backups', backups: 'backups', waiting: 'backups', desk: 'work' }[section];
  if (moved) return switchSurface(moved);
  if (section) try { sessionStorage.setItem(SET_KEY, section); } catch (e) { /* private window */ }
  return switchSurface('settings');
}

// Setting up the remote backup password used to have no route or button.
async function renderResticCredentialWidget() {
  var el = $('settings-restic-credential');
  if (!el) return;
  var status;
  try { status = await fetch('/restic-key/status').then(function(r){ return r.json(); }); }
  catch (e) { status = { error: 'unreachable' }; }
  el.innerHTML = renderResticCredentialHtml(status);
}
function renderResticCredentialHtml(s) {
  var dot = s.present ? '<span style="color:var(--accent)">●</span>' : '<span class="o-faint">○</span>';
  var setupForm = s.present ? ''
    : '<label>Storage method: <select id="restic-init-backend"><option value="">Default for this machine</option>' +
      '<option value="host-cred">System credential store</option>' +
      '<option value="host+tpm2" title="Strongest option. Needs the tss Linux group ' +
      '(sudo usermod -aG tss $USER, then log out and back in).">' +
      'System credential store with hardware chip</option>' +
      '<option value="file">Plain file, no hardware protection</option></select></label> ' +
      '<button class="iconbtn" onclick="initResticKey()">Set up</button>';
  var detail = s.present ? 'set up (' + esc(s.backend) + ')'
    : (s.error ? esc(s.error) : 'not set up');
  return '<div>' + dot + ' Remote backup password: ' + detail + '</div>' +
    (setupForm ? '<div style="margin-top:6px">' + setupForm + '</div>' : '');
}
async function initResticKey() {
  var backendEl = $('restic-init-backend');
  var backend = (backendEl && backendEl.value) || null;
  var res = await fetch('/restic-key/init', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ backend: backend }),
  }).then(function(r){ return r.json(); });
  if (res.error) { setStatus('Setup failed: ' + res.error); return; }
  setStatus('Remote backup password set up (' + res.backend + ').');
  renderResticCredentialWidget();
  refreshReadinessIfShown();
}
// There used to be no on-demand offload tick.
async function runOffloadTick() {
  var out = $('settings-backup-status');
  if (out) out.textContent = 'Running the offload now…';
  var res;
  try {
    res = await fetch('/offload-runner/tick', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}',
    }).then(function(r){ return r.json(); });
  } catch (e) {
    setStatus('Offload failed. Could not reach the service.');
    return;
  }
  if (res.error) { setStatus('Offload failed: ' + res.error); }
  else {
    var ok = (res.targets || []).filter(function(t) { return t.ok; }).length;
    setStatus('Offload finished. ' + ok + ' of ' + (res.targets || []).length + ' target(s) copied.');
  }
  renderBackupStatusSection(); // fresh results
  refreshReadinessIfShown();
}
async function renderBackupStatusSection() {
  var out = $('settings-backup-status');
  if (!out) return;
  out.textContent = 'Loading backup status…';
  var status;
  try {
    var res = await fetch('/compositions/run-spec', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ spec: { op: 'function', name: 'backup_status', args: {} },
                             name: 'backup_status' }),
    }).then(function(r){ return r.json(); });
    status = res.error ? { error: res.error } : (res.items || {});
  } catch (e) {
    status = { error: 'backup status unavailable' };
  }
  if (status.error) { out.textContent = status.error; renderBackupHistory(null); return; }
  out.innerHTML = renderBackupStatusHtml(status);
  renderBackupHistory(status.restore_points || null);
}
// One plain line of backup history: last backup, oldest point that can be restored, any gaps.
// It reads status.restore_points (the same object GET /backup/restore-points returns) and says
// nothing when it is absent. Before the restore map has ever been built (known false) only the
// last backup is shown.
function backupHistoryText(h) {
  if (!h) return '';
  var parts = [];
  parts.push('Last backup: ' + (h.last_backup ? fmtWhen(h.last_backup) : 'never') + '.');
  if (h.known === false) return parts.join(' ') + (h.text ? ' ' + h.text : '');
  parts.push('Oldest point you can restore: ' + (h.oldest_restorable ? fmtWhen(h.oldest_restorable) : 'none yet') + '.');
  var gaps = h.gaps || [];
  parts.push(gaps.length
    ? 'Gaps: ' + gaps.map(function(g) { return fmtWhen(g.from) + ' to ' + fmtWhen(g.to); }).join('; ') + '.'
    : 'No gaps.');
  if (h.stale) parts.push('This list is more than a week old.');
  return parts.join(' ');
}
// The Sunday after `from` (the weekly thinning run), as a short date.
function nextSundayText(from) {
  var d = new Date(from.getTime());
  d.setDate(d.getDate() + ((7 - d.getDay()) % 7 || 7));
  return d.toLocaleDateString(undefined, { weekday: 'long', month: 'short', day: 'numeric' });
}
// One plain line about thinning (the removal of old backups by rule): the last run and the next.
function thinningText(h, now) {
  var t = h && h.thinning;
  if (!t) return '';
  var parts = [];
  var run = t.last_run;
  if (run && run.failure) parts.push('Thinning: the last run (' + fmtWhen(run.at) + ') did not finish: ' + run.failure + '.');
  else if (run) parts.push('Thinning: last run ' + fmtWhen(run.at) + ', removed ' + (run.forgot == null ? 'some' : run.forgot) + ' old backup(s).');
  else parts.push('Thinning: has not run yet.');
  if (t.plan && !t.approved) {
    parts.push('A plan is waiting for approval: it would free ' + (t.plan.freed_bytes == null ? 'space' : (t.plan.freed_bytes / 1e9).toFixed(1) + ' GB') + '.');
  }
  parts.push('Next weekly run: ' + nextSundayText(now || new Date()) + '.');
  return parts.join(' ');
}
// The weekly tidy-up of old backups: the plan the Sunday run made (plan only), approved here with
// one click. The routes answer on the console's own computer; before they exist the block says nothing.
// What approving does, in numbers, before the button: the space it frees and the copies it forgets.
function thinningEffectText(plan) {
  var freed = plan.freed_bytes == null ? null : (plan.freed_bytes / 1e9).toFixed(plan.freed_bytes >= 1e11 ? 0 : 1) + ' GB';
  var forgets = plan.to_forget == null ? null : (Array.isArray(plan.to_forget) ? plan.to_forget.length : plan.to_forget);
  var parts = [];
  if (freed) parts.push('frees ' + freed);
  if (forgets != null) parts.push('forgets ' + forgets + ' of the ' + (plan.snapshots != null ? plan.snapshots : plan.total != null ? plan.total : 'stored') + ' old copies');
  return parts.length ? 'Approving this ' + parts.join(' and ') + '.' : 'Approving this removes old copies by the keep rule.';
}
// The plan's own text ends by telling you to press Apply or run a command; the button is right
// below, so that sentence is dropped.
function thinningPlanText(text) {
  return String(text || '').replace(/\s*To approve,[\s\S]*?(?=The plan is good|$)/, ' ').trim();
}
function thinningApprovalHtml(d, nowMs) {
  var plan = d && d.plan;
  // a plan the last run already applied is done, not waiting (the record keeps it until a new one)
  var last = d && d.last_run;
  if (plan && last && !last.failure && (last.plan_id === plan.id || new Date(last.at) >= new Date(plan.at))) plan = null;
  var fresh = ' <button class="iconbtn" onclick="thinningFreshPlan()">Make a fresh plan</button> <span class="o-faint">Takes about 4 minutes.</span>';
  if (!plan || !plan.text) {
    return '<div class="o-faint">No tidy-up of old backups is waiting for approval.' + fresh + '</div>';
  }
  var age = nowMs - new Date(plan.at).getTime();
  var old = isNaN(age) || age > 24 * 3600 * 1000;
  var problems = (plan.problems || []);
  var blocked = old || problems.length > 0;
  var why = old ? 'This plan is more than a day old. Make a fresh one.'
    : (problems.length ? 'It cannot be applied yet: ' + problems.map(esc).join(' ') : '');
  return '<div style="overflow-wrap:anywhere"><strong>Needs your approval:</strong> ' + esc(thinningEffectText(plan)) + '</div>' +
    '<details class="o-faint"><summary>What the plan says</summary><div style="overflow-wrap:anywhere">' + esc(thinningPlanText(plan.text)) + '</div></details>' +
    '<div class="o-faint">Made ' + esc(fmtWhen(plan.at)) + ', and good for 24 hours. It runs only while you are at this computer, and stops if anything has changed.</div>' +
    (why ? '<div style="overflow-wrap:anywhere">' + esc(why) + '</div>' : '') +
    '<div style="margin:6px 0"><button class="iconbtn" id="thinning-apply" data-plan="' + esc(plan.id) + '"' +
    (blocked ? ' disabled style="opacity:0.45"' : '') + ' onclick="thinningApply(this)">Clear out these copies</button>' + fresh + '</div>';
}
async function renderThinningApproval() {
  var el = $('settings-thinning');
  if (!el) return;
  var r = await athomeCall('/backup/thinning');
  if (r.status === 404 || r.status === 403 || r.status === 0) { el.innerHTML = ''; return; }
  if (r.status >= 400) { el.textContent = athomeErrorText(r.body, 'The tidy-up plan could not be read.'); return; }
  el.innerHTML = thinningApprovalHtml(r.body, Date.now()) + '<ol id="settings-thinning-steps" style="margin:6px 0 0 18px"></ol>';
}
async function thinningApply(btn) {
  var id = btn.getAttribute('data-plan');
  if (!id) return;
  btn.disabled = true;
  await athomeRunPost('/backup/thinning/apply', { plan_id: id }, 'settings-thinning-steps');
  renderThinningApproval();
  renderBackupStatusSection();
}
async function thinningFreshPlan() {
  await athomeRunPost('/backup/thinning/plan', {}, 'settings-thinning-steps');
  renderThinningApproval();
}
function renderBackupHistory(h) {
  var thin = $('settings-thinning-line');
  if (thin) thin.textContent = thinningText(h);
  var line = $('settings-backup-line');
  if (line) line.textContent = h ? backupHistoryText(h) : 'Backup history is not available yet.';
  var wait = $('settings-waiting-backup');
  if (wait) {
    wait.innerHTML = h && h.overdue
      ? '<div style="margin:0 0 12px;overflow-wrap:anywhere"><strong>A backup is overdue.</strong> ' +
        esc(backupHistoryText(h)) + ' <button class="iconbtn" onclick="switchSurface(\'backups\')">Open backups</button></div>'
      : '';
  }
}
function offloadKindLabel(k) {
  return k === 'local' ? 'Local drive' : 'Remote repository';
}
function renderBackupStatusHtml(status) {
  var BLOCK = 'padding:6px 0;border-top:1px solid var(--border);overflow-wrap:anywhere';
  var timerRows = (status.timers || []).map(function(t) {
    var mismatch = t.configured_schedule && t.configured_schedule !== t.schedule;
    var configuredCell = t.configured_schedule
      ? (mismatch
         ? '<span style="color:var(--err)" title="Set, but not active yet. Takes effect on the next update.">' +
           esc(t.configured_schedule) + '</span>'
         : esc(t.configured_schedule))
      : '<span class="o-faint">(default)</span>';
    return '<div style="' + BLOCK + '"><div>' + esc(t.label || t.unit) + ' <span class="o-faint">' +
      esc(t.active_state || '') + '</span></div>' +
      '<div class="o-faint">Default <code>' + esc(t.schedule || '(none)') + '</code>, set to ' +
      configuredCell + '</div></div>';
  }).join('');
  var targets = (status.offbox && status.offbox.offload_targets) || [];
  var targetRows = targets.map(function(t) {
    var presence = t.kind === 'local'
      ? (t.presence ? (t.presence.present ? '● connected' : '○ not connected') : '-')
      : '<span class="o-faint" title="Connection is not checked automatically for a remote repository">Not checked</span>';
    return '<div style="' + BLOCK + '"><div>' + esc(t.name) + ' <span class="o-faint">' +
      esc(offloadKindLabel(t.kind)) + '</span> ' + presence + '</div>' +
      '<div class="o-faint">Last successful offload: ' + esc(t.last_successful_offload || 'never') + '</div>' +
      (t.last_error ? '<div class="o-faint">Last error: ' + esc(t.last_error) + '</div>' : '') + '</div>';
  }).join('');
  return '<div class="o-faint" style="margin-bottom:4px">As of ' + esc(fmtWhen(status.as_of)) + '</div>' +
    '<h4 class="o-faint" style="margin:8px 0 2px">Backup schedule</h4>' + timerRows +
    (targetRows ? '<h4 class="o-faint" style="margin:12px 0 2px">Targets</h4>' + targetRows : '');
}


// Chrome-walk finding: the Key panel's own init/rotate/enroll/recover buttons, and the
// Backup & Offload panel's own restic-init/save-targets/run-offload buttons, all live
// on the SAME pane as the stepper and can each change a step's own state -- but only
// called their OWN section's re-render on success, leaving the stepper visibly stale
// right next to the action that just changed what it was reporting. Every one of those
// success paths now also calls this, a no-op when the stepper isn't the current view
// (renderKeyPanel()/renderOffloadPanel() opened standalone, no settings-sec-box in the
// DOM at all).
function refreshReadinessIfShown() {
  if (setBoxOpen()) setLoadBox();
}

// ── Projects ────────────────────────────────────────────────────────────────
// THE CONSOLE CHROME CLEANUP: the left-nav "Projects" surface (renderProjects() + its
// own status toggle, formerly wired here) is retired, redundant with the header's own
// repo selector. The underlying "projects" saved composition is UNTOUCHED and stays
// reachable exactly as every other saved composition is: the omnibox (type "projects" in
// the header search) or the CLI/MCP composition-run endpoint directly. This removes only
// the bespoke surface/status-toggle chrome around it, never the data access itself.
// loadProjects()/the PROJECTS array below stay; the repo pill still depends on them.

// ── Fleet ────────────────────────────────────────────────────────────────────


// ── Focus / Inspect ──────────────────────────────────────────────────────────
// The trail belongs to the graph (space.js), which every way of focusing goes through: a click on
// the canvas, a table row, a link in the side panel, search. This only draws it.
const TRAIL_SHOWN = 6;
function renderBreadcrumbs() {
  var el = $('graph-breadcrumbs'), space = window.OsirisSpace; if (!el || !space) return;
  var trail = space.trail;
  if (!trail.length) { el.innerHTML = ''; return; }
  // one line: where you started, then the last two steps, with a gap mark for the ones between.
  // The current one is the object that is selected, or the whole map when nothing is.
  var current = space.selectedId ? trail.length - 1 : -1, first = Math.max(0, trail.length - 2);
  var crumb = function(i, label, cur) {
    return '<span class="crumb' + (cur ? ' current' : '') + '" title="' + esc(label) + '" onclick="jumpToBreadcrumb(' + i + ')">' +
      esc(label.length > 28 ? label.slice(0, 27) + '\u2026' : label) + '</span>';
  };
  var parts = [crumb(-1, 'Whole map', current < 0)];
  if (first > 0) parts.push('<span class="crumb-gap" title="' + esc(trail.slice(0, first).map(function(c) { return c.label; }).join(' / ')) + '">\u2026</span>');
  trail.slice(first).forEach(function(c, k) { parts.push(crumb(first + k, c.label, first + k === current)); });
  el.innerHTML = parts.join('<span class="crumb-sep">/</span>');
}
function jumpToBreadcrumb(i) { if (window.OsirisSpace) window.OsirisSpace.openTrailStep(i); }
// NAVIGABLE SPACE, INTEGRATION: focusThing() used to fetch a fresh one-hop neighborhood and
// merge it into the cytoscape board. Now the whole graph is already loaded client-side in
// space.js, so "focus a node" is exactly space's own focusObject:
// walk upstream, hide the rest, zoom-to-fit, open the inspector. No REST round-trip, no
// board to clear. Falls back to the plain inspector fetch if space hasn't finished
// mounting yet (a cold click right at page load).
// not called `focus`: a function of the page by that name would hide window.focus, which the file editor calls
async function focusThing(id) {
  if (typeof gmWide === 'function' && !gmWide()) return storyOpen(id);   // a phone has no dots to fly to
  FOCUS = id; postConsole({ focused_object_id: id });
  if (typeof mapDots === 'function') await mapDots(); else if (ACTIVE_SURFACE !== 'browse') await switchSurface('browse');
  const space = window.OsirisSpace || (window.osirisMapStart && await window.osirisMapStart());
  if (space) await space.focusObject(id); else await inspect(id);
}
// Select-vs-focus is retired: select, inspector, hide, fit, one gesture. The old
// select-only helper and space's own selectObject primitive are both gone; every
// click-through (omnibox, table row, canvas) now calls focusThing()/focusObject directly. The
// graph's own in-canvas "Find a node" box stays gone; the header omnibox is the only
// search, and a hit always focuses regardless of click vs Enter.
async function inspect(id) {
  FOCUS = id;
  var right = $('right');
  right.className = 'rail';
  // one panel for every object: it says Loading at once, says what failed, and only the newest click draws
  await Osiris.showObject(right, id, {
    onPick: inspectOnly,
    onShowConnections: function(oid) { var space = window.OsirisSpace; if (space) space.focusObject(oid); else focusThing(oid); },
    onOpenConversation: typeof openConversation === 'function' ? openConversation : undefined,
  });
}
// "Who else read this upstream": a property row's own upstream_ids[0] drives one call to
// the upstream_readers Function (via the existing generic composition endpoint, not a
// bespoke route) so the reader sees every OTHER object whose writer also plausibly traces
// to the same upstream read, without leaving the inspector. Toggles closed on a second
// click rather than re-fetching.
function bindUpstreamExpansions(scope) {
  scope.querySelectorAll('.o-upstream-link').forEach(function(link) {
    link.onclick = async function() {
      // propRow emits k/val/pv/signals/expansion as flat grid children in order: the
      // expansion div this link controls is always its own parent's next sibling.
      var signalsDiv = link.parentElement;
      var exp = signalsDiv && signalsDiv.nextElementSibling;
      if (!exp || !exp.classList.contains('o-upstream-expansion')) return;
      if (exp.style.display !== 'none') { exp.style.display = 'none'; return; }
      exp.style.display = 'block';
      exp.innerHTML = '<div class="o-faint">loading…</div>';
      try {
        var res = await fetch('/compositions/upstream-readers/run', {
          method: 'POST', headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ subject: link.dataset.upstream }),
        }).then(function(r) { return r.json(); });
        var items = (res && res.items) || [];
        if (!items.length) { exp.innerHTML = '<div class="o-faint">No other reader found.</div>'; return; }
        exp.innerHTML = '<div class="o-faint" style="margin:4px 0">Also traces to this upstream:</div>' +
          items.map(function(g) {
            var facts = (g.facts || []).map(function(f) {
              return esc(f.name) + '=' + esc(String(f.value)) + ' (' + esc(f.source_id) + ')';
            }).join(', ');
            return '<div class="o-rel" style="padding-left:8px"><a data-pick="' + esc(g.id) +
              '" style="cursor:pointer">' + esc(g.name) + '</a>, <span class="o-faint">' +
              facts + '</span></div>';
          }).join('');
        exp.querySelectorAll('[data-pick]').forEach(function(a) {
          a.onclick = function() { inspectOnly(a.dataset.pick); };
        });
      } catch (e) {
        exp.innerHTML = '<div class="o-faint">Could not load.</div>';
      }
    };
  });
}
function inspectOnly(id) {
  FOCUS = id;
  // A table-drawer row click "shares the selection" with the space canvas: focusObject
  // also opens the inspector, so this replaces the plain inspect(id) call whenever the
  // canvas is actually mounted and visible (browse). Select-vs-focus is retired: a row
  // click is the same one gesture a canvas click is now, always a real focus.
  var space = ACTIVE_SURFACE === 'browse' ? window.OsirisSpace : null;
  if (space) space.focusObject(id);
  else inspect(id);
}

// ── Actions ──────────────────────────────────────────────────────────────────
const _CONTENT_TYPES = new Set(['Commit','Reference','SoftwareProject']);
function actionsFor(type) { const a = []; if (_CONTENT_TYPES.has(type)) a.push({ label: 'Read \u25b8', run: viewContent }); a.push({ label: 'Search around', run: focus }); a.push({ label: 'Tag\u2026', run: tagIt }); return a; }
function primaryAction(id, type) { const a = actionsFor(type)[0]; if (a) a.run(id); }
async function viewContent(id) { inspect(id); }
function tagIt(id) {
  openPeek('Tag', '<input id="peek-tag-input" placeholder="Tag" style="width:100%" oninput="$(\'peek-tag-btn\').disabled = !this.value.trim()">' +
    '<div style="margin-top:10px;text-align:right"><button class="iconbtn" id="peek-tag-btn" disabled onclick="submitTag(\'' + id + '\')">Save</button></div>');
  $('peek-tag-input').focus();
}
async function submitTag(id) {
  const t = $('peek-tag-input').value.trim(); if (!t) return;
  closePeek();
  await fetch('/objects/' + id + '/tags', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ tag: t }) });
}

// ── Intake ───────────────────────────────────────────────────────────────────
async function addSeed() { const raw = $('seed')?.value.trim(); if (!raw) return; try { const cases = await fetch('/cases').then(r => r.json()); const cid = cases.length ? cases[0].id : null; if (!cid) return; const r = await fetch('/cases/' + cid + '/intake', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ raw }) }).then(r => r.json()); if (r) { $('seedmsg').textContent = 'Added: ' + r.type; $('seed').value = ''; } } catch(e) {} }

// ── Console Sync ─────────────────────────────────────────────────────────────
function postConsole(fields) { fetch('/console', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(fields) }).then(r => r.json()).then(j => { CONSOLE_REV = j.rev; }).catch(() => {}); }
function setSyncBadge(by) { $('syncbadge').textContent = by === 'claude' ? '\u25cf agent' : ''; }
// The room_id leg of cross-client sync is gone (switchRoom no longer exists); every
// OTHER field (focused_object_id, and surface via the caller's own postConsole({surface})
// elsewhere) keeps syncing unchanged.
// Read every few seconds while the page is on screen, not held open as a stream: a stream here
// cost every tab one of the browser's six connections (see livestream.js).
async function consoleRead() {
  if (document.hidden) return;
  var s; try { s = await (await (typeof netHeld === 'function' ? netHeld : fetch)('/console')).json(); } catch (e) { return; }
  if (s.rev == null || s.rev <= CONSOLE_REV) return;
  CONSOLE_REV = s.rev;
  if (s.updated_by === 'human') return;
  SYNCING = true;
  try { setSyncBadge(s.updated_by); if (s.focused_object_id && s.focused_object_id !== FOCUS) inspectOnly(s.focused_object_id); } finally { SYNCING = false; }
}
function watchConsole() { consoleRead(); setInterval(consoleRead, 8000); document.addEventListener('visibilitychange', consoleRead); }   // 8 s: an agent's focus shows within eight seconds, and a tab asks half as often

// ── Pulse ────────────────────────────────────────────────────────────────────
// ── Panes ────────────────────────────────────────────────────────────────────
const PANE = { l: { var: '--lw', min: 180, max: 640, def: 274 }, r: { var: '--rw', min: 220, max: 760, def: 350 } };
function loadPanes() { for (const k of ['l','r']) { const v = localStorage.getItem('osiris.pane.' + k); if (v) $('app').style.setProperty(PANE[k].var, v + 'px'); } }
function wireGrips() { const main = $('main'); document.querySelectorAll('[data-grip]').forEach(g => { g.onmousedown = e => { e.preventDefault(); const k = g.dataset.grip, cfg = PANE[k], rail = $(k === 'l' ? 'left' : 'right'); const start = e.clientX, w0 = rail.getBoundingClientRect().width; g.classList.add('on'); main.classList.add('dragging'); const move = ev => { const dw = (ev.clientX - start) * (k === 'l' ? 1 : -1); $('app').style.setProperty(cfg.var, Math.min(cfg.max, Math.max(cfg.min, w0 + dw)) + 'px'); }; const up = () => { g.classList.remove('on'); main.classList.remove('dragging'); localStorage.setItem('osiris.pane.' + k, parseFloat($('app').style.getPropertyValue(cfg.var)) + ''); document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); _afterResize(); }; document.addEventListener('mousemove', move); document.addEventListener('mouseup', up); }; }); }
// was the cytoscape board's own resizeFit, retired with the board itself; the space
// canvas already resizes itself via its own window "resize" listener.
function _afterResize() {}
// On a phone-width screen both rails start closed (osiris.css floats them over the stage
// when opened) so the centre stage is not squeezed to nothing.
(function() {
  function closeRailsOnPhone() {
    var m = $('main');
    if (m && window.matchMedia && window.matchMedia('(max-width: 720px)').matches) {
      m.classList.add('righthidden');
    }
  }
  if ($('main')) closeRailsOnPhone(); else window.addEventListener('DOMContentLoaded', closeRailsOnPhone);
})();
// The menu rail: slim by default (symbols), wide when opened (symbol and word). The choice is kept.
var RAIL_KEY = 'osiris.rail';
function railSet(open) {
  var m = $('main'); if (!m) return;
  m.classList.toggle('railopen', !!open);
  var b = $('rail-btn'); if (b) { b.setAttribute('aria-expanded', String(!!open)); b.title = open ? 'Show symbols only ( [ )' : 'Show names in the menu ( [ )'; }
  try { localStorage.setItem(RAIL_KEY, open ? 'open' : 'slim'); } catch (e) { /* private window */ }
}
// The right panel stays closed until something is clicked; the hint says so once, quietly, on the map.
(function() { var m = $('main'); if (m) m.classList.add('righthidden'); else window.addEventListener('DOMContentLoaded', function() { $('main').classList.add('righthidden'); }); })();
var MAP_HINT_KEY = 'osiris.maphint', MAP_HINT_TIMER = 0;
function mapHintShow() {
  var el = $('map-hint'); if (!el || !$('map-none').hidden) return;
  try { if (localStorage.getItem(MAP_HINT_KEY)) return; localStorage.setItem(MAP_HINT_KEY, '1'); } catch (e) { /* private window: shown again next time */ }
  el.hidden = false; clearTimeout(MAP_HINT_TIMER); MAP_HINT_TIMER = setTimeout(mapHintHide, 12000);
}
// Where no map can be drawn a calm page stands in its place, and the table under it still lists everything.
// `why`: the server's sentence for an install that cannot draw it; `again`: it failed this time, so it can be tried again.
var MAP_NEVER = '';
function mapNo() { return MAP_NEVER || (typeof firstdayNoMap === 'function' ? firstdayNoMap() : ''); }
function mapNone(why, again) {
  var el = $('map-none'), on = !!(why || again); if (!again && why) MAP_NEVER = why;
  // the empty panel at the right names what can be clicked: the table, where no map is drawn
  if ($('insp')) $('insp').textContent = (on ? 'Choose something in the table' : 'Click anything on the map') + ' to see what it is.';
  if (!el) return; el.hidden = !on; $('cy').classList.toggle('no-map', on); if (!on) { el.innerHTML = ''; return; }
  mapHintHide();
  el.innerHTML = '<h2>' + (again ? 'The map could not be loaded' : 'This install does not draw the map') + '</h2>' +
    (why ? '<p>' + homeText(why).replace(/`([^`]+)`/g, '<code>$1</code>') + '</p>' : '') + '<p>The table below lists everything that is recorded.</p>' +
    (again ? '<button type="button" class="home-act" onclick="mapNone(); osirisMapStart()">Try again</button>' : '');
}
async function mapNever() {
  if (typeof firstdayReady === 'function') await firstdayReady();
  if (mapNo()) mapNone(mapNo()); else mapNone();
  return !!mapNo();
}
function mapHintHide() { var el = $('map-hint'); if (el) el.hidden = true; clearTimeout(MAP_HINT_TIMER); }
function toggleLeft() { railSet(!$('main').classList.contains('railopen')); _afterResize(); }
(function() { var o = false; try { o = localStorage.getItem(RAIL_KEY) === 'open'; } catch (e) { /* slim */ } if ($('main')) railSet(o); else window.addEventListener('DOMContentLoaded', function() { railSet(o); }); })();
function toggleRight() { $('main').classList.toggle('righthidden'); _afterResize(); }

// ── Omnisearch (Ctrl+K palette) ──────────────────────────────────────────────
let OMNI_SEL = 0, OMNI_ITEMS = [];
const POWER_TOOLS = [
  { label: 'Graph Lint', hint: 'Audit graph integrity', run: () => runTool('graph-lint') },
  { label: 'Who Is This', hint: 'Subject report', run: () => runTool('who-is-this') },
  { label: 'Co-Investment Ties', hint: 'Network analysis', run: () => runTool('co-investment-ties') },
  { label: 'Screen Financing', hint: 'Financing network', run: () => runTool('screen-financing-network') },
  { label: 'Op vs Disclosed Geo', hint: 'Geography discrepancy', run: () => runTool('operational-vs-disclosed-geography') },
  { label: 'Family Consistency', hint: 'Data consistency', run: () => runTool('family-consistency') },
  { label: 'Family Drift', hint: 'Data drift', run: () => runTool('family-drift') },
  { label: 'LAP', hint: 'License Analysis', run: () => runTool('lap') },
  { label: 'Overhead', hint: 'Tool traffic', run: () => runTool('overhead') },
  { label: 'Type Census', hint: 'Triage types', run: () => runTool('type-census') },
  { label: 'Closure Health', hint: 'Thread closures', run: () => runTool('closure-health') },
  { label: 'Echoes', hint: 'Open questions', run: () => runTool('echoes') },
  { label: 'The Wall', hint: 'Obligations wall', run: () => runTool('the-wall') },
  { label: 'Backlog', hint: 'Open obligations by project and by seat', run: () => runTool('backlog') },
  { label: 'Go to Agents', hint: 'Talk to the agents', cat: 'Navigation', run: () => switchSurface('conversations') },
  { label: 'Go to Map', hint: 'The whole graph', cat: 'Navigation', run: () => switchSurface('browse') },
  { label: 'Go to Messages', hint: 'Mail to and from the agents', cat: 'Navigation', run: () => openMail() },
  { label: 'Author composition…', hint: 'Save a new lens', cat: 'Compositions', run: () => authorComposition() },
  { label: 'Repairs…', hint: 'Look for known kinds of damage and mend them', cat: 'Admin', run: () => { PREFS.more.repairs = true; openSettings('box'); } },
  { label: 'Settings', hint: 'Colours, this computer, and every setting', cat: 'Admin', run: () => openSettings() },
  { label: 'Vault keys…', hint: 'Backups: the keys that open the vault, a recovery code, a second key', cat: 'Admin', run: () => switchSurface('backups') },
  { label: 'Backups…', hint: 'Last backup, where the copies are, the restore test', cat: 'Admin', run: () => switchSurface('backups') },
  { label: 'Look at an earlier state…', hint: 'Backups: open an earlier state of the database and bring one item back', cat: 'Admin', run: () => switchSurface('backups') },
  { label: 'To decide…', hint: 'What is for you: filing suggestions, possible duplicates and open questions', cat: 'Admin', run: () => openNeeds() },
  { label: 'At home…', hint: 'What waits on you: vault keys, a recovery code, the first offload, the restore test', cat: 'Admin', run: () => switchSurface('backups') },
];

// THE COMPOSER SHELL: "run" used to mean "POST /compositions/{name}/run and dump the raw
// JSON in a <pre>", every saved composition paid for osiris.js's generic renderer (P4,
// commit 9c5e923) without ever reaching it. Now it runs through Osiris.renderResult
// so a table composition gets a real table, an objects
// composition gets the board, row_action buttons work, and "run:<function>" drill-ins
// dispatch through the same scoped listener pattern.
let LAST_COMPOSITION_RUN = null; // {name, spec} of whatever's on screen, Fork's own source
async function runTool(name) { await runComposition(name, {}, FOCUS); }

async function runComposition(name, args, subject) {
  const container = $('result'); showPanel();
  $('entity-taxonomy-bar').style.display = 'none';
  try {
    setStatus('Running ' + name + '...');
    const isFunctionDrill = args && Object.keys(args).length > 0;
    const res = isFunctionDrill
      ? await fetch('/compositions/run-spec', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ spec: { op: 'function', name: name, args: args }, name: name }) }).then(r => r.json())
      : await fetch('/compositions/' + encodeURIComponent(name) + '/run', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ subject: subject || null }) }).then(r => r.json());
    if (res.error) { setStatus(res.error); container.innerHTML = '<div class="o-empty" style="padding:40px">' + esc(res.error) + '</div>'; return; }
    LAST_COMPOSITION_RUN = isFunctionDrill ? null : { name: res.composition || name, spec: res.spec };
    const panel = document.createElement('div'); panel.style.padding = '16px';
    await Osiris.renderResult(res, { panel: panel }, Osiris.defaultView(res), null, null, null);
    container.innerHTML = '<div style="padding:8px 16px;display:flex;gap:8px">' +
      '<button class="iconbtn" onclick="switchSurface(\'browse\')">\u2190 Back to the map</button>' +
      (LAST_COMPOSITION_RUN ? '<button class="iconbtn" onclick="forkComposition()">\u2942 Fork (save as)\u2026</button>' : '') +
      '</div>';
    container.appendChild(panel);
    setStatus('Ran ' + name + ': ' + res.count + (res.count === 1 ? ' item' : ' items') + '.');
  } catch(e) { console.error('runComposition failed', name, args, e); setStatus('Could not run: ' + name); container.innerHTML = '<div class="o-empty" style="padding:40px">Could not run: ' + esc(name) + '</div>'; }
}

// osiris.js's click delegate dispatches this for any row's "run:<function>" action (built for
// exactly this navigation, task #90/#91; see osiris.js's own comment on the click delegate).
// A "run:" button on any saved composition's row lands here.
document.addEventListener('osiris:run', function(e) {
  // e.detail.subject: a `bind_subject` row_action's own target, THIS row's object, not
  // whatever the shell was last focused on. Falls back to FOCUS for every other "run:"
  // button (args-drill or no subject at all).
  runComposition(e.detail.name, e.detail.args || {}, e.detail.subject || FOCUS);
});

// AUTHOR (the channel Claude composes over MCP already has; this is the human's own
// endpoint, same "friendly form OR raw spec" split P5's original design called for, kept
// to the raw spec half, since a friendly builder is its own real UI and not what this
// piece needs to prove: that a human can put a saved composition on the graph at all,
// from the shell, without touching MCP).
function authorComposition() {
  openPeek('Author composition',
    '<div style="font-size:11px;color:var(--muted);margin-bottom:8px">Name</div>' +
    '<input id="peek-author-name" style="width:100%" oninput="updateAuthorPeekState()">' +
    '<div style="font-size:11px;color:var(--muted);margin:10px 0 4px">Op-tree spec (JSON), e.g. {"op":"function","name":"mail_overview"}</div>' +
    '<textarea id="peek-author-spec" rows="6" style="width:100%;font-family:var(--font-mono)" oninput="updateAuthorPeekState()"></textarea>' +
    '<div style="margin-top:10px;text-align:right"><button class="iconbtn" id="peek-author-btn" disabled onclick="submitAuthorComposition()">Save</button></div>');
  $('peek-author-name').focus();
}
function updateAuthorPeekState() {
  $('peek-author-btn').disabled = !$('peek-author-name').value.trim() || !$('peek-author-spec').value.trim();
}
async function submitAuthorComposition() {
  const name = $('peek-author-name').value.trim(); if (!name) return;
  const specText = $('peek-author-spec').value.trim(); if (!specText) return;
  let spec; try { spec = JSON.parse(specText); } catch(e) { setStatus('Invalid JSON spec.'); return; }
  closePeek();
  try {
    const preview = await fetch('/compositions/run-spec', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ spec: spec, subject: FOCUS, name: name }) }).then(r => r.json());
    if (preview.error) { setStatus('Spec failed: ' + preview.error); return; }
  } catch(e) { setStatus('Could not preview spec.'); return; }
  const saved = await fetch('/compositions', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ name: name, spec: spec }) }).then(r => r.json());
  await loadCompositions();
  setStatus('Saved composition: ' + (saved.name || name));
  await runComposition(name, {}, FOCUS);
}

// FORK: save the composition currently on screen under a new name (a real fork: the spec
// copies, the two compositions diverge independently from here on, same as `git branch`).
function forkComposition() {
  if (!LAST_COMPOSITION_RUN) return;
  openPeek('Fork "' + esc(LAST_COMPOSITION_RUN.name) + '" as',
    '<input id="peek-fork-name" style="width:100%" oninput="$(\'peek-fork-btn\').disabled = !this.value.trim()">' +
    '<div style="margin-top:10px;text-align:right"><button class="iconbtn" id="peek-fork-btn" disabled onclick="submitForkComposition()">Save</button></div>');
  $('peek-fork-name').focus();
}
async function submitForkComposition() {
  if (!LAST_COMPOSITION_RUN) return;
  const name = $('peek-fork-name').value.trim(); if (!name) return;
  closePeek();
  const saved = await fetch('/compositions', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ name: name, spec: LAST_COMPOSITION_RUN.spec }) }).then(r => r.json());
  await loadCompositions();
  setStatus('Forked as: ' + (saved.name || name));
  await runComposition(name, {}, FOCUS);
}

// PICK: every saved composition, loaded once at boot rather than per keystroke: unlike
// /search (piece #196's addition to the palette, debounced because the graph is too large to
// hold client-side) the full saved-composition set is few and already local, same shape
// POWER_TOOLS has always been.
let SAVED_COMPOSITIONS = [];
async function loadCompositions() {
  try {
    SAVED_COMPOSITIONS = await fetch('/compositions').then(r => r.json());
  } catch(e) { SAVED_COMPOSITIONS = []; }
}

function expandSearchInput() { $('search-container').classList.add('expanded'); setTimeout(() => $('search').focus(), 50); }
// On a phone the search is a whole screen: the box across the top, the answers under it, one Close.
function closeSearchPhone() { $('search').value = ''; handleOmniSearchInput(''); $('search').blur(); $('search-container').classList.remove('expanded'); }
function collapseSearchIfUnfocused() { if (document.activeElement !== $('search')) $('search-container').classList.remove('expanded'); }
// Typing in the search never filters the map: only the entry "Show on the map" does that, on purpose.
// Emptying the box takes off any map filter the search put there.
function handleOmniSearchInput(val) { const clear = $('search-clear-btn'); if (clear) clear.style.display = val ? 'block' : 'none'; if (!val && typeof mapUnfind === 'function') mapUnfind(); if (!val && ENTITY_SEARCH_QUERY) filterEntitySearch(''); runOmniSearch(val); }
// Run the search again for what is in the box (when something it waited for has arrived).
function omniRefresh() { const i = $('search'); if (i && i.value && document.activeElement === i) runOmniSearch(i.value); }
function clearOmniSearch(e) { if (e) e.stopPropagation(); $('search').value = ''; handleOmniSearchInput(''); }
let OMNI_SEARCH_TOKEN = 0, OMNI_SEARCH_TIMER = null, OMNI_PENDING = false, OMNI_LAST = null, OMNI_TALK_TIMER = null, OMNI_FULL_TIMER = null, OMNI_ASK = null;
// the list drawn again when a piece of the conversations search has come in (the box still open, the same words)
// A fresh draw of new words puts the selection on a whole command, which stands first; rows that arrive later
// keep the selection on the very row that was selected, wherever it moved to (omniSelKey before, omniFollow after).
function omniSelKey() { return typeof omniItemKey === 'function' ? omniItemKey(OMNI_ITEMS[OMNI_SEL]) : ''; }
function omniFollow(was, fresh) {
  if (fresh) { if (OMNI_ITEMS[0] && OMNI_ITEMS[0].first) OMNI_SEL = 0; return; }
  const at = was ? OMNI_ITEMS.findIndex(i => omniItemKey(i) === was) : -1;
  if (at >= 0) OMNI_SEL = at;
}
function omniTalkRepaint() {
  const dd = $('omni-dropdown'); if (!dd || dd.style.display !== 'flex') { if (typeof talkFindStop === 'function') talkFindStop(); return; } // a list that is gone ends the search
  if (!OMNI_LAST || OMNI_LAST.q.trim() !== TALKFIND.q) return;
  const was = omniSelKey(); OMNI_ITEMS = OMNI_LAST.compose(OMNI_LAST.found, OMNI_LAST.graph); OMNI_SEL = Math.min(OMNI_SEL, OMNI_ITEMS.length - 1); omniFollow(was); renderOmniList(OMNI_LAST.q);
}
function runOmniSearch(q) {
  ensureCompositions(); // the saved compositions are read the first time the search is used
  if (typeof searchSettingsLoad === 'function') searchSettingsLoad(); // the settings list, kept in memory for the search
  const dd = $('omni-dropdown'); if (!dd) return;
  if (!q || q.trim().length < 1) { dd.style.display = 'none'; OMNI_SEARCH_TOKEN++; if (OMNI_ASK) OMNI_ASK.abort(); return; }
  dd.style.display = 'flex';
  OMNI_PENDING = true; // the list says Searching, never No matches, until the answer is in
  const ql = q.toLowerCase().trim();
  // The one search: what the page holds answers at once, the server's groups follow and never block
  // them (see search.js). Order: In <what is open>, In mail, Agents, then Everything.
  const qwords = ql.split(/\s+/).filter(Boolean), every = text => qwords.every(w => String(text || '').toLowerCase().includes(w));
  // an install with no seats has no vault keys, no past moments to browse, no at-home steps and no repairs: those entries lead nowhere
  const GONE_WHEN_SMALL = ['Vault keys…', 'Look at an earlier state…', 'At home…', 'Repairs…'];
  const small = typeof firstdayOn === 'function' && firstdayOn();
  const toolHits = POWER_TOOLS.filter(t => !(small && GONE_WHEN_SMALL.includes(t.label))).filter(t => every(t.label + ' ' + (t.hint || ''))).slice(0, 6)
    .map(t => Object.assign({}, t, { cat: 'Everything', hint: 'Command' + (t.hint ? ' · ' + t.hint : '') }));
  const compHits = SAVED_COMPOSITIONS.filter(c => every(c.name)).slice(0, 6)
    .map(c => ({ label: c.name, hint: 'Command · ' + (c.description || c.kind || ''), cat: 'Everything', run: () => runTool(c.name) }));
  const compose = (found, graph) => {
    const quick = typeof searchInstant === 'function' ? searchInstant(q, found) : { open: [], mail: [], agents: [], memory: [] };
    const more = typeof searchEverything === 'function' ? searchEverything(found, quick.mail) : [];
    // pages, settings and commands stand above what the server and the graph found; "Show on the map" is last,
    // and only for something that was found
    const onMap = mapNo() || !(quick.agents.length + more.length + (graph || []).length) ? [] : [{ cat: 'Everything', label: 'Show \u201c' + q.trim() + '\u201d on the map', hint: 'Map', run: () => { closeAllDropdowns(); mapFind(q.trim()); } }];
    const acts = typeof omniActionItems === 'function' ? omniActionItems(q) : []; // a whole command stands first, the rest last
    const talk = typeof talkFindRows === 'function' ? talkFindRows(omniTalkRepaint) : [];
    const hits = quick.open.length + quick.mail.length + quick.agents.length + more.length + (graph || []).length + talk.filter(i => !i.keep).length;
    OMNI_LAST.none = typeof searchNone === 'function' ? searchNone({ q: q, hits: hits, pending: OMNI_PENDING, failed: OMNI_LAST.failed }) : '';
    return acts.filter(i => i.first).concat(quick.open, quick.mail, quick.agents, quick.memory, toolHits, compHits, more, graph || [], onMap).slice(0, 44)
      .concat(talk.filter(i => !(OMNI_LAST.none && i.none))) // the one sentence says it for the conversations too
      .concat(acts.filter(i => !i.first));
  };
  OMNI_LAST = { q: q, compose: compose, found: null, graph: null };
  if (typeof TALKFIND !== 'undefined' && TALKFIND.q !== q.trim()) talkFindReset();
  OMNI_ITEMS = compose(null);
  OMNI_SEL = Math.min(OMNI_SEL, OMNI_ITEMS.length - 1);
  omniFollow('', true);
  renderOmniList(q);
  // The server's groups. Every answer is shown when it comes, none waits for another: the quick search (it takes a
  // half-typed word) and the find ask at each pause of the keys, the full search (misspellings, meaning, seconds on a
  // large installation) once the typing rests; what only it found is added below, no row above it moves.
  const myToken = ++OMNI_SEARCH_TOKEN;
  clearTimeout(OMNI_SEARCH_TIMER); clearTimeout(OMNI_FULL_TIMER);
  if (OMNI_ASK) OMNI_ASK.abort();
  const mine = OMNI_ASK = new AbortController(), got = {}, came = {};
  const ask = (key, url) => fetch(url + encodeURIComponent(q.trim()), { signal: mine.signal }).then(r => r.ok ? r.json() : null).catch(() => null)
    .then(a => { got[key] = a; came[key] = true; paint(); });
  const paint = () => {
    if (myToken !== OMNI_SEARCH_TOKEN) return; // a newer keystroke already superseded this
    const seenIds = new Set(), found = got.find || null;
    const hits = [got.quick, got.full].flatMap(a => (a && (Array.isArray(a) ? a : a.hits)) || []).filter(h => h && h.id && !seenIds.has(h.id) && seenIds.add(h.id));
    // THE NAME, NEVER THE SLUG: Osiris.objectDisplayLabel strips the repo: scheme as every other list does.
    const graphHits = hits.map(h => { const g = searchGraphHit(h); return {
      label: g.label, hint: g.kind + (g.when ? ' \u00b7 ' + g.when : ''), cat: 'Everything',
      run: () => searchOpenThing(h),
    }; }).filter(searchOnce());
    let agentHits = [];
    if (got.space && got.space.idToNode) {
      agentHits = got.space.idToNode
        .filter(n => n.type === 'Agent' && !seenIds.has(n.id))
        .map(n => ({ n, text: n.label || `${n.type} ${n.id.slice(0, 8)}` }))
        .filter(({ text }) => text.toLowerCase().includes(ql))
        .slice(0, 4)
        .map(({ n, text }) => ({ label: text, hint: 'Agent', cat: 'Everything', run: () => searchOpenThing(n) }));
    }
    const some = hits.length || (found && ['threads', 'decisions', 'messages'].some(k => (found[k] || []).length));
    OMNI_PENDING = !came.quick || !came.find || (!some && !came.full);   // nothing yet: a misspelling is only found by the full search
    OMNI_LAST.failed = (came.find && !found) || (came.full && !got.full && !got.quick);
    OMNI_LAST.found = found; OMNI_LAST.graph = graphHits.concat(agentHits);
    const was = omniSelKey();
    OMNI_ITEMS = compose(found, graphHits.concat(agentHits));
    OMNI_SEL = Math.min(OMNI_SEL, OMNI_ITEMS.length - 1);
    omniFollow(was);
    renderOmniList(q);
  };
  OMNI_SEARCH_TIMER = setTimeout(() => {
    ask('quick', '/search?quick=1&limit=8&q='); ask('find', '/find?q=');
    // the Map's own agents, when it is there or on its way
    (window.OsirisSpace ? Promise.resolve(window.OsirisSpace) : (window.__spaceReady || Promise.resolve(null))).then(s => { if (s) { got.space = s; paint(); } }).catch(() => 0);
  }, 25);
  OMNI_FULL_TIMER = setTimeout(() => { if (dd.style.display === 'flex') ask('full', '/search?limit=8&q='); }, 600);
  // what was said in conversations follows, a piece at a time, under the other groups
  clearTimeout(OMNI_TALK_TIMER);
  OMNI_TALK_TIMER = setTimeout(() => { if (myToken === OMNI_SEARCH_TOKEN && typeof talkFindRun === 'function') talkFindRun(q.trim(), omniTalkRepaint); }, 350);
}
// the sentence for a search without a hit, over whatever else is offered (a command, a page)
function omniNoneHtml() {
  const none = OMNI_LAST && OMNI_LAST.none; if (!none) return '';
  const words = OMNI_LAST.failed ? '' : searchWordsOnly(omniTalkRepaint);
  return '<div class="omni-none" role="status"><p>' + esc(none) + '</p>' + (words ? '<p class="omni-more">' + esc(words).replace(/`([^`]+)`/g, '<code>$1</code>') + '</p>' : '') + '</div>';
}
function renderOmniList(q) { const list = $('omni-list'); if (!list) return; const none = omniNoneHtml(); if (!OMNI_ITEMS.length) { list.innerHTML = none || '<div class="dd-empty">Searching…</div>'; return; } let html = none, lastCat = null; OMNI_ITEMS.forEach((c, i) => { const cat = c.cat || 'Tools'; if (cat !== lastCat) { html += '<div class="omni-cat">' + esc(cat) + '</div>'; lastCat = cat; } html += '<div class="omni-row' + (i === OMNI_SEL ? ' sel' : '') + '" data-i="' + i + '" onclick="execOmniItem(' + i + ')"><span class="omni-label">' + (c.sign || '') + esc(c.label) + '</span>' + (c.hint ? '<span class="omni-hint">' + esc(c.hint) + '</span>' : '') + '</div>'; }); list.innerHTML = html; list.querySelectorAll('[data-i]').forEach(el => el.onmouseenter = () => { OMNI_SEL = +el.dataset.i; paintOmniSel(); }); paintOmniSel(); }
function paintOmniSel() { document.querySelectorAll('#omni-list .omni-row').forEach(el => el.classList.toggle('sel', +el.dataset.i === OMNI_SEL)); const sel = document.querySelector('#omni-list .sel'); if (sel) sel.scrollIntoView({ block: 'nearest' }); }
function omniKey(e) { const dd = $('omni-dropdown'), isOpen = dd && dd.style.display === 'flex'; if (e.key === 'ArrowDown') { e.preventDefault(); if (!isOpen) { runOmniSearch(e.target.value); return; } OMNI_SEL = Math.min(OMNI_SEL + 1, OMNI_ITEMS.length - 1); paintOmniSel(); } else if (e.key === 'ArrowUp') { e.preventDefault(); if (!isOpen) return; OMNI_SEL = Math.max(OMNI_SEL - 1, 0); paintOmniSel(); } else if (e.key === 'Enter') { if (isOpen && OMNI_ITEMS[OMNI_SEL]) { e.preventDefault(); execOmniItem(OMNI_SEL); } } else if (e.key === 'Escape') { e.preventDefault(); if (e.target.value) clearOmniSearch(); else { closeAllDropdowns(); e.target.blur(); collapseSearchIfUnfocused(); } } }
function execOmniItem(idx) {
  const item = OMNI_ITEMS[idx]; if (!item) return;
  if (item.keep) { item.run(); return; } // a line that only says how the search goes stays
  closeAllDropdowns(); $('search').blur(); collapseSearchIfUnfocused(); // the answer is opened: the list gives way
  item.run();
}
function openPalette() { $('search-container').classList.add('expanded'); $('search').focus(); runOmniSearch($('search').value || ' '); }
async function openOmniSearch(val) { runOmniSearch(val); }

// ── Keyboard Shortcuts ───────────────────────────────────────────────────────
document.addEventListener('keydown', e => { const inField = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName); if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); } else if (e.key === '/' && !inField) { e.preventDefault(); openPalette(); } else if (e.key === 'Escape') {
  // Escape must clear the focus. This handler used to step back one BREADCRUMB instead,
  // predating the path-lens focus feature entirely, which never actually cleared
  // anything. Escape clears, Back walks the stack: Escape now clears space's own focus
  // outright when nothing more local already consumed it (a dropdown, the peek overlay,
  // or the search box's own Escape handler above).
  const hadDropdown = !!document.querySelector('.dd-item') && ['workspace-dropdown','repo-dropdown','omni-dropdown'].some(id => { const el = $(id); return el && el.style.display && el.style.display !== 'none'; });
  closeAllDropdowns();
  const hadPeek = $('peek').className.includes('on');
  if (hadPeek) closePeek();
  if (!hadDropdown && !hadPeek && ACTIVE_SURFACE === 'browse' && window.OsirisSpace) window.OsirisSpace.clearFocus();
} else if (e.key === '[' && !inField) { e.preventDefault(); toggleLeft(); } else if (e.key === ']' && !inField) { e.preventDefault(); toggleRight(); } });
function closePeek() { const o = $('peek'); o.className = 'peek-overlay'; o.innerHTML = ''; }
// A small floating form, reused by every place that used to open a browser prompt()/confirm()
// dialog (a product form never opens one: inline fields, a Save button disabled until filled).
function openPeek(title, bodyHtml) {
  const o = $('peek');
  o.innerHTML = '<div class="peek"><div class="peek-head">' + esc(title) +
    '<span class="peek-x" onclick="closePeek()">✕</span></div>' +
    '<div class="peek-body">' + bodyHtml + '</div></div>';
  o.className = 'peek-overlay on';
}

// ── Boot ─────────────────────────────────────────────────────────────────────
// Boot no longer fetches /console for a room_id to restore (switchRoom, its own
// loadCompositions() call included, is gone). loadCompositions() runs directly here
// instead, unscoped.
// The first screen first. The agents page asks for what it shows at once (the list, the conversation,
// the details); nothing waits for the map's data. Everything only the map and the search need (the
// object set, the counts, the edge counts, the compositions, the project list) is read when the map is
// first shown or the search first used: ensureMapData / ensureCompositions. Measured in the operator's
// Chrome right after a deploy, these were nine reads of 4 to 8 s each, started before /home.
var MAP_DATA = null, COMP_DATA = null;
function ensureCompositions() { return COMP_DATA || (COMP_DATA = loadCompositions()); }
function ensureMapData() {
  return MAP_DATA || (MAP_DATA = Promise.all([Osiris.loadSchema(), loadProjects(), loadObjectSet(), ensureCompositions()]));
}
// Called by index.html after the last page script: the agents page lives in files read after this one.
function osirisBoot() {
  if (!ACTIVE_SURFACE) switchSurface(firstSurface()); // Agents is already up, see home.js
  loadPanes(); wireGrips(); watchConsole();
  homeStart();
  // the type words, after the first screen is up (a panel or the map that needs them asks at once)
  setTimeout(function() { Osiris.loadSchema().catch(function() { /* asked again when the map opens */ }); }, 5000);
}
