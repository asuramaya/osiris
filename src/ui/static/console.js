/* Osiris Console: three-surface operator interface.
 * Surfaces: Browse (entity explorer), Mailbox (fleet messages), Fleet (live agents).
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
let TABLE_SORT_COL = 'date', TABLE_SORT_DIR = 'desc', EXPANDED_ROWS = new Set();
let SYNCING = false, CONSOLE_REV = 0, SHOW_AGENTS = false, SCOPE_FILTER = '';
let TRUE_COUNTS = null; // uncapped per-type census from /objects/counts, null until loaded
let OBJECTS_LIMIT = 1500, OBJECTS_HAS_MORE = false, OBJECTS_LOADING_MORE = false;

function setStatus(s) { $("status").textContent = s; }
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
// Where to start: a reload stays put, a link into the graph opens the graph, anything else is Home.
function firstSurface() {
  var last = null;
  try { last = sessionStorage.getItem('osiris.surface'); } catch (e) { /* private window */ }
  if (['home', 'browse', 'mailbox', 'pane'].indexOf(last) >= 0) return last;
  return location.hash.length > 1 ? 'browse' : 'home';
}
function markSurface(surface) {
  document.querySelectorAll('.lens-item').forEach(el => el.classList.toggle('sel', el.dataset.surface === surface));
  $('page-title').textContent = surface.charAt(0).toUpperCase() + surface.slice(1);
}
async function switchSurface(surface) {
  if (surface !== 'pane') closePaneStream();  // never leak an open SSE connection off-pane
  if (typeof athomeClearCode === 'function') athomeClearCode();  // a recovery code never outlives its screen
  if (surface !== ACTIVE_SURFACE) noteVisit(surface);
  try { sessionStorage.setItem('osiris.surface', surface); } catch (e) { /* a reload then starts at Home */ }
  ACTIVE_SURFACE = surface; postConsole({ surface });
  $('main').classList.toggle('on-home', surface === 'home');
  $('repo-pill').style.visibility = surface === 'home' ? 'hidden' : ''; // Home covers every project
  if (surface === 'home') $('status').textContent = '';
  markSurface(surface);
  if (surface === 'browse') {
    $('entity-taxonomy-bar').style.display = 'flex';
    showBoard(); // the space canvas (#cy) + browse's own table drawer, never the shared #result panel
    if (window.OsirisSpace) window.OsirisSpace.resume(); // render-on-demand: don't render an invisible canvas
    if (!SET.length) await loadObjectSet(); renderEntityExplorer();
  } else {
    $('entity-taxonomy-bar').style.display = 'none';
    showPanel();
    if (window.OsirisSpace) window.OsirisSpace.pause();
    if (surface === 'home') renderHome();
    if (surface === 'mailbox') renderMailbox();
    if (surface === 'pane') renderPane();
  }
}

// The workspace pill, its dropdown, and the switchRoom/newRoom/loadRooms/selectWorkspace/
// updateWorkspaceScopeUI/toggleWorkspaceDropdown/renderWorkspaceDropdown functions that
// drove it are gone. One scope (the header repo selector) replaces the room dimension.
// closeAllDropdowns() drops its own workspace-dropdown/workspace-pill lines since neither
// element exists anymore.
function closeAllDropdowns() {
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
      sel.innerHTML = '<option value="">All Repos</option>' + names.map(function(n){return '<option value="' + n + '">' + esc(n) + '</option>';}).join('');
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
  if (pill) pill.textContent = SELECTED_REPOS.length ? SELECTED_REPOS.join(", ") : "All Repos";
  SCOPE_FILTER = SELECTED_REPOS.join(",");
  SET = []; loadObjectSet().then(function(){ renderEntityExplorer(); });
  syncSpaceProjectFilter();
}
// The header's repo selector drives the canvas through the SAME per-instance visibility
// flag syncSpaceTypeFilter already uses for the type pills (space.js's setHiddenProjects,
// sibling to setHiddenTypes). SELECTED_REPOS is an ALLOWLIST of stripped repo names
// (empty = show all, "All Repos"), translated to a hidden-set of RAW nd.project values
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
  if (pill) pill.textContent = SELECTED_REPOS.length ? SELECTED_REPOS.join(", ") : "All Repos";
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
  if (cursor) scope.cursor = { before_created_at: cursor.created_at, before_id: cursor.id };
  return scope;
}
async function runBrowseSelect(cursor) {
  var spec = { op: 'select', scope: browseScope(cursor) };
  var res = await fetch('/compositions/run-spec', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ spec: spec, name: 'browse' }),
  }).then(function(r){return r.json();}).catch(function(){return null;});
  var items = (res && Array.isArray(res.items)) ? res.items : [];
  // Bridge the composition's generic packaged shape ({label,display_label} plus the
  // opt-in status/created_at that ride along with `scope`) onto the exact object shape
  // the entity explorer's rendering/search/sort/footer always consumed (name/
  // display_label/status/created_at/props): a client-side adapter, not a backend
  // change. object_items' own shape stays generic for every OTHER composition.
  return items.map(function(it) {
    return { id: it.id, type: it.type, canonical: it.canonical, status: it.status,
             created_at: it.created_at, props: it.props || {},
             name: it.display_label || it.label, display_label: it.display_label };
  });
}
function objectCountsUrl() {
  var s = objectScopeParams();
  var url = '/objects/counts?' + s.extra.replace(/^&/, '');
  if (s.case_id) url += '&case_id=' + encodeURIComponent(s.case_id);
  for (var i = 0; i < s.project.length; i++) url += '&project=' + encodeURIComponent(s.project[i]);
  return url;
}
async function loadObjectSet() {
  SET = await runBrowseSelect();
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
  TRUE_COUNTS = await fetch(objectCountsUrl()).then(r => r.json()).catch(() => null);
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
    var page = await runBrowseSelect({ created_at: last.created_at, id: last.id });
    SET = SET.concat(page);
    OBJECTS_HAS_MORE = page.length >= OBJECTS_LIMIT;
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
    if (!isAllOn && !SELECTED_ENTITY_TYPES.has(o.type)) return false;
    if (fStatus && !os.includes(fStatus)) return false;
    if (!textQ) return true;
    const nm = (o.name || o.canonical || o.id || '').toLowerCase(), ps = o.props ? JSON.stringify(o.props).toLowerCase() : '';
    return nm.includes(textQ) || ot.includes(textQ) || ps.includes(textQ);
  });
}
function renderEntityToolbar() {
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
  const filterActive = SELECTED_ENTITY_TYPES.size > 0 || !!(ENTITY_SEARCH_QUERY || '').trim();
  const trueTotal = focused ? space.pathReachable.size
    : filterActive ? SET.length : (TRUE_COUNTS ? TRUE_COUNTS.total : SET.length);
  if ($('entity-total-num')) $('entity-total-num').textContent = trueTotal.toLocaleString();
  const typeCounts = TRUE_COUNTS ? Object.assign({}, TRUE_COUNTS.by_type) : {};
  if (!TRUE_COUNTS) SET.forEach(o => { typeCounts[o.type] = (typeCounts[o.type] || 0) + 1; });
  const total = trueTotal;
  const priorityOrder = ['Decision','Thread','Reference','Commit','File','Practice','Seat','SoftwareProject','Person','Organization'];
  const availableTypes = Object.keys(typeCounts).sort((a,b)=>{const ai=priorityOrder.indexOf(a),bi=priorityOrder.indexOf(b);if(ai!==-1&&bi!==-1)return ai-bi;if(ai!==-1)return-1;if(bi!==-1)return 1;return(typeCounts[b]||0)-(typeCounts[a]||0)});
  const isAllOn = SELECTED_ENTITY_TYPES.size === 0, nav = $('entity-type-pills'); if (!nav) return;
  nav.innerHTML = '<button class="tax-tab' + (isAllOn ? ' on' : '') + '" onclick="toggleEntityType(\'All\')"><span class="tax-title">ALL</span><span class="tax-count">' + total.toLocaleString() + '</span></button>' + availableTypes.map(t => {
    const count = typeCounts[t] || 0, sel = (!isAllOn && SELECTED_ENTITY_TYPES.has(t)) ? ' on' : '';
    const dl = t === 'Thread' ? 'THREADS' : (t === 'Decision' ? 'DECISIONS' : (t === 'Reference' ? 'CANON' : (t === 'Commit' ? 'COMMITS' : (t === 'File' ? 'FILES' : (t === 'SoftwareProject' ? 'REPOS' : (t === 'Practice' ? 'PRACTICES' : (t === 'BlindSpot' ? 'BLINDSPOTS' : (t === 'Superstition' ? 'SUPERSTITIONS' : t.toUpperCase()))))))));
    return '<button class="tax-tab' + sel + '" onclick="toggleEntityType(\'' + t + '\')"><span class="tax-title">' + esc(dl) + '</span><span class="tax-count">' + count.toLocaleString() + '</span></button>';
  }).join('');
}
// THE TABLE FILTER QUERY SHAPE and THE LEGIBILITY PASS, merged: a pill toggle now does
// THREE things: re-render locally for immediate pill/search-box feedback, sync the
// canvas's own hidden-type set (syncSpaceTypeFilter), and re-fetch the scoped row set
// from the server (refetchFilteredObjectSet) rather than only re-filtering whatever page
// was already loaded. All three read the SAME SELECTED_ENTITY_TYPES: one selection, three
// consumers, never a second notion of "what's currently filtered."
let ENTITY_FILTER_DEBOUNCE = null;
async function refetchFilteredObjectSet() {
  SET = [];
  await loadObjectSet();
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
  if (SELECTED_ENTITY_TYPES.size === 0) { space.setHiddenTypes(new Set()); return; }
  const present = new Set(space.idToNode.map(n => n.type));
  const hidden = new Set([...present].filter(t => !SELECTED_ENTITY_TYPES.has(t)));
  space.setHiddenTypes(hidden);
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
function toggleTableSort(col) { TABLE_SORT_DIR = TABLE_SORT_COL === col ? (TABLE_SORT_DIR === 'asc' ? 'desc' : 'asc') : 'asc'; TABLE_SORT_COL = col; renderEntityExplorerStage(); }
function inspectAndToggleRow(id) { inspectOnly(id); EXPANDED_ROWS.has(id) ? EXPANDED_ROWS.delete(id) : EXPANDED_ROWS.add(id); renderEntityExplorerStage(); }
function sortIcon(col) { return TABLE_SORT_COL === col ? (TABLE_SORT_DIR === 'asc' ? ' \u25b4' : ' \u25be') : ''; }
async function renderEntityExplorer() { $('entity-taxonomy-bar').style.display = 'flex'; renderEntityToolbar(); renderEntityExplorerStage(); }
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
  setStatus(focusCount !== null ? focusCount.toLocaleString() + ' in focus' : filtered.length + ' of ' + SET.length + ' entities');
  const countEl = $('browse-drawer-count'); if (countEl) countEl.textContent = (focusCount !== null ? focusCount : filtered.length).toLocaleString();
  renderTableProjection($('browse-table'), filtered);
}
// Shares the selection between the space canvas and the table drawer. space.js calls
// this via its onFocus hook (index.html's module script wires window.onSpaceFocus
// through); console.js's own inspectOnly/focus reach FOCUS directly and call it too so a
// table click paints the same way.
function onSpaceFocus(id) {
  FOCUS = id;
  renderBreadcrumbs();
  if (ACTIVE_SURFACE === 'browse') {
    renderEntityExplorerStage(); // repaints the 'sel' row
    renderEntityToolbar(); // review flaw #5: the header total must track the focus too
  }
}
window.onSpaceFocus = onSpaceFocus;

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
  var loadedText = 'Loaded ' + SET.length.toLocaleString() + (total != null ? ' of ' + total.toLocaleString() : '') + ' objects in scope';
  var btn = OBJECTS_HAS_MORE
    ? '<button class="iconbtn" style="margin-left:10px" onclick="loadMoreObjects()"' + (OBJECTS_LOADING_MORE ? ' disabled' : '') + '>' + (OBJECTS_LOADING_MORE ? 'Loading…' : 'Load More') + '</button>'
    : '';
  return '<div class="o-faint" style="padding:12px;text-align:center">' + esc(loadedText) + btn + '</div>';
}
function renderTableProjection(container, items) {
  var sorters = { name: function(o){return (o.display_label || o.name || '').toLowerCase();}, type: function(o){return (o.type || '').toLowerCase();}, status: function(o){return (o.status || 'active').toLowerCase();}, date: function(o){return o.created_at || '';} };
  var shown = [].concat(items).sort(function(a, b) { var va = sorters[TABLE_SORT_COL] ? sorters[TABLE_SORT_COL](a) : (a.created_at || ''); var vb = sorters[TABLE_SORT_COL] ? sorters[TABLE_SORT_COL](b) : (b.created_at || ''); return TABLE_SORT_DIR === 'asc' ? va.localeCompare(vb) : vb.localeCompare(va); });
  if (!shown.length) { container.innerHTML = '<div class="o-empty" style="padding:40px 20px">No matching entities.</div>'; return; }
  container.innerHTML = '<table class="ee-table"><thead><tr><th style="width:105px;cursor:pointer" onclick="toggleTableSort(\'type\')">Type' + sortIcon('type') + '</th><th style="width:150px">Key / ID</th><th style="cursor:pointer" onclick="toggleTableSort(\'name\')">Summary' + sortIcon('name') + '</th><th style="width:95px;cursor:pointer" onclick="toggleTableSort(\'date\')">Date' + sortIcon('date') + '</th><th style="width:75px;text-align:right;cursor:pointer" onclick="toggleTableSort(\'status\')">Status' + sortIcon('status') + '</th></tr></thead><tbody>' +
  shown.map(renderTableRow).join('') + '</tbody></table>' + objectSetFooterHtml();
}
function renderTableRow(o) {
  var isSel = FOCUS === o.id, isExp = EXPANDED_ROWS.has(o.id), p = o.props || {};
  var summary = p.summary || p.rationale || p.statement || p.description || p.title || '';
  var dateStr = o.created_at ? o.created_at.slice(0, 10) : '';
  var grade = (p.evidence_class || p.grade || 'self_declared').toLowerCase(), source = p.source_id || p.source_label || p.source || '';
  var tColor = '#6e7681';
  try { tColor = Osiris.ty(o.type).c || '#6e7681'; } catch(e) {}
  return '<tr class="ee-row' + (isSel ? ' sel' : '') + (isExp ? ' expanded' : '') + '" onclick="inspectAndToggleRow(\'' + o.id + '\')" ondblclick="primaryAction(\'' + o.id + '\', \'' + esc(o.type) + '\')">' +
    '<td><span class="ee-type-pill" style="border-color:' + tColor + '40;color:' + tColor + ';background:' + tColor + '18"><span class="dot" style="background:' + tColor + '"></span> ' + esc(o.type) + '</span> ' + edgeCountBadge(o.id) + '</td>' +
    '<td>' + renderKey(o) + '</td>' +
    '<td class="ee-summary-cell"><div class="ee-name">' + esc(o.display_label || o.name || summary || o.id) + '</div>' + (summary && summary !== o.name ? '<div class="ee-summary-preview">' + esc(summary) + '</div>' : '') + '</td>' +
    '<td style="color:var(--muted);font-size:11px;font-family:var(--font-mono)">' + esc(dateStr) + '</td>' +
    '<td style="text-align:right"><span class="ee-status status-' + esc(o.status || 'active') + '">' + esc(o.status || 'active') + '</span></td>' +
    '</tr>' +
    (isExp ? '<tr class="ee-tray-row"><td colspan="5"><div class="ee-inline-tray"><div class="ee-tray-head"><span class="ee-tray-title">STATEMENT / RATIONALE</span><div class="ee-tray-badges">' + (grade ? '<span class="card-tag grade-' + esc(grade) + '">' + esc(grade.replace(/_/g, ' ')) + '</span>' : '') + (source ? '<span class="card-tag">source: ' + esc(source) + '</span>' : '') + '<button class="iconbtn" style="padding:1px 6px;font-size:10px" onclick="event.stopPropagation();focus(\'' + o.id + '\')">Open in Graph &#9658;</button></div></div><div class="ee-tray-body">' + esc(summary || o.name || '') + '</div>' + (Object.keys(p).length ? '<div class="ee-tray-props">' + Object.entries(p).filter(function(e){return ['summary','rationale','statement','title','description'].indexOf(e[0]) === -1;}).slice(0, 8).map(function(e){return '<div class="ee-prop-item"><span class="ee-prop-k">' + esc(e[0]) + ':</span> <span class="ee-prop-v">' + esc(String(e[1])) + '</span></div>';}).join('') + '</div>' : '') + '</div></td></tr>' : '');
}

// ── Mailbox ──────────────────────────────────────────────────────────────────
// Ported off /pulse (which never carried a `messages` array; src/api/app.py's pulse_route
// only ever returned {line, live, owed, briefs, wakes, spend}, and the old code silently
// rendered "No messages" even when mail was waiting) onto the REAL mail read: the "mail"
// saved composition (MAIL_OVERVIEW, compositions.py) wraps chrome.mail_overview, the same
// fold-aware room/soul read /mail's own HTML view uses. #92's own drill-in (task #90):
// each row's `row_action` is "run:mail_threads"; the click delegate in osiris.js
// dispatches an `osiris:run` DOM event rather than POSTing, and this is the page shell
// that event was always meant to be caught by (never wired to any listener until now).
async function renderMailbox() { await runMailboxComposition('mail', {}); }

async function runMailboxComposition(name, args) {
  var container = $('result'); showPanel();
  var turn = PANEL_TURN;
  container.innerHTML = '<div class="o-empty" style="padding:40px">Loading…</div>';
  try {
    var isFunctionDrill = args && Object.keys(args).length > 0;
    var res = isFunctionDrill
      ? await fetch('/compositions/run-spec', {
          method: 'POST', headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ spec: { op: 'function', name: name, args: args }, name: name }),
        }).then(function(r){ return r.json(); })
      : await fetch('/compositions/' + encodeURIComponent(name) + '/run', {
          method: 'POST', headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ subject: null }),
        }).then(function(r){ return r.json(); });
    if (turn !== PANEL_TURN) return;
    if (res.error) {
      container.innerHTML = '<div class="o-empty" style="padding:40px">' + esc(res.error) + '</div>';
      return;
    }
    if (!isFunctionDrill && res.count === 0) {
      container.innerHTML = '<div class="o-empty" style="padding:40px">Nothing here yet. Mail shows up once an ' +
        'agent working in a project sends or receives a message. Run <code>osiris launch &lt;name&gt;</code> to ' +
        'start one.</div>';
      return;
    }
    var panel = document.createElement('div');
    panel.style.padding = '16px';
    await Osiris.renderResult(res, { panel: panel }, Osiris.defaultView(res), null, null, null);
    if (turn !== PANEL_TURN) return;
    container.innerHTML = '';
    if (isFunctionDrill) {
      var back = document.createElement('div');
      back.style.padding = '0 0 8px';
      back.innerHTML = '<button class="iconbtn" onclick="renderMailbox()">' + String.fromCharCode(8592) + ' Back to Mailbox</button>';
      container.appendChild(back);
    }
    container.appendChild(panel);
    setStatus(res.count + (res.count === 1 ? ' item' : ' items'));
  } catch(e) {
    console.error('runMailboxComposition failed', name, args, e);
    if (turn !== PANEL_TURN) return;
    container.innerHTML = '<div class="o-empty" style="padding:40px">Could not load mailbox.</div>';
  }
}

// osiris.js's click delegate dispatches this for any `"run:<function>"` row action (built
// for exactly this case, see its own comment). Scoped to the mailbox surface so a future
// consumer of the same event elsewhere in the shell (the composer) isn't shadowed by this one.
document.addEventListener('osiris:run', function(e) {
  if (ACTIVE_SURFACE !== 'mailbox') return;
  runMailboxComposition(e.detail.name, e.detail.args || {});
});

// ── Pane ─────────────────────────────────────────────────────────────────────
// THE READ-ONLY PANE: pick a live seat, watch its transcript stream live, no writes, no
// spawn. PICK is /pane/live (a lean slice of the same live/seated fold /fleet already
// computes); the stream is /pane/{agent_id}/stream (SSE), text already role-tagged
// OPERATOR:/CLAUDE: server-side by sessions.py's own distill(); this surface only appends
// what arrives, never re-derives or re-parses it.
var PANE_SOURCE = null;
function closePaneStream() { if (PANE_SOURCE) { PANE_SOURCE.close(); PANE_SOURCE = null; } }
async function renderPane() {
  closePaneStream();
  var container = $('result'); showPanel();
  container.innerHTML = '<div class="o-empty" style="padding:40px">Loading live seats…</div>';
  try {
    var agents = await fetch('/pane/live').then(function(r){ return r.json(); });
    if (!agents.length) { container.innerHTML = '<div class="o-empty" style="padding:40px">No live seated agents right now. ' +
      'Run <code>osiris launch &lt;name&gt;</code> to start one, then come back here to watch it.</div>'; return; }
    var picker = '<div style="padding:16px;max-width:900px;margin:0 auto">' +
      '<h2 style="font-size:13px;text-transform:uppercase;letter-spacing:0.5px;color:var(--muted);margin-bottom:12px">Pick a live seat (' + agents.length + ')</h2>' +
      agents.map(function(a){ return '<button class="iconbtn" style="margin:0 8px 8px 0" onclick="openPaneStream(' + JSON.stringify(a.agent_id) + ')">' + esc(a.seat) + ' <span class="o-faint">(' + esc(a.project) + ')</span></button>'; }).join('') +
      '</div><div id="pane-stream" style="padding:0 16px"></div>';
    container.innerHTML = picker;
  } catch(e) {
    console.error('renderPane failed', e);
    container.innerHTML = '<div class="o-empty" style="padding:40px">Could not load live seats.</div>';
  }
}
var PANE_AGENT = null;
function openPaneStream(agentId) {
  closePaneStream();
  PANE_AGENT = agentId;
  var out = $('pane-stream');
  if (!out) return;
  out.innerHTML = '<h2 style="font-size:13px;text-transform:uppercase;letter-spacing:0.5px;color:var(--muted);margin:12px 0">' + esc(agentId) + '</h2><pre id="pane-text" style="white-space:pre-wrap;font-size:12px;line-height:1.6;color:var(--text);max-height:60vh;overflow-y:auto;background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:12px 14px"></pre>' +
    '<div style="display:flex;gap:8px;margin-top:8px"><input id="pane-reply-input" class="filter" style="flex:1" placeholder="Reply into this seat’s own session…" onkeydown="if(event.key===\'Enter\')sendPaneReply()" /><button class="iconbtn" onclick="sendPaneReply()">Send</button></div>';
  var pre = $('pane-text');
  PANE_SOURCE = new EventSource('/pane/' + encodeURIComponent(agentId) + '/stream');
  PANE_SOURCE.onmessage = function(ev) {
    var msg; try { msg = JSON.parse(ev.data); } catch(e) { return; }
    if (msg.error) { pre.textContent += '\n[' + msg.error + ']\n'; closePaneStream(); return; }
    if (msg.text) { pre.textContent += (pre.textContent ? '\n\n' : '') + msg.text; pre.scrollTop = pre.scrollHeight; }
  };
  PANE_SOURCE.onerror = function() { /* EventSource auto-retries; nothing to do here */ };
}
// THE REPLY ENDPOINT: posts through the seat's own harness-agnostic adapter
// (/pane/{agent}/reply), a one-shot turn against the seat's ALREADY-RUNNING session,
// never a new spawn. The reply itself lands in the same transcript file the stream above
// is already tailing, so it needs no separate render path; it just shows up.
async function sendPaneReply() {
  var input = $('pane-reply-input');
  if (!input || !PANE_AGENT) return;
  var prompt = input.value.trim();
  if (!prompt) return;
  input.value = ''; input.disabled = true;
  try {
    var res = await fetch('/pane/' + encodeURIComponent(PANE_AGENT) + '/reply', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ prompt: prompt }),
    }).then(function(r){ return r.json(); });
    if (res.error) { setStatus(res.error); }
  } catch(e) {
    setStatus('Reply failed: ' + e);
  } finally {
    input.disabled = false; input.focus();
  }
}

// ── Settings Menu ──────────────────────────────────────────────────────────
// One generic view over src/config/settings_registry.py's own SETTINGS tuple, rendered
// from settings(action='list'). A new knob needs a new registry entry, never a new
// renderer, unless it introduces a genuinely new `type` this switch doesn't yet cover.
// This section folded the old dedicated "Backup settings…" panel's own 3 fields
// (backup.vault_path, one backup.timer_schedule.<unit> per timer, backup.offbox_
// repositories) into this same tuple; they render here, grouped under one "backup"
// section (key-prefix grouping, see renderSettingsPanelHtml below), no separate panel or
// CMD-K entry anymore.
// `live` (not yet built) is read defensively here: when a future list_settings response
// carries a non-null `live` per item, it just appears beside `value`; no UI change needed
// when it arrives. Reached via CMD-K ("Settings…"); no standing-lens case for a tab.
function settingsEffectProse(effect) {
  if (effect === 'immediate') return 'Takes effect immediately';
  if (effect === 'next_tick') return 'Takes effect within a few seconds';
  if (effect === 'next_deploy') return 'Takes effect on the next update';
  if (effect && effect.indexOf('restart:') === 0) {
    return 'Takes effect when ' + effect.slice(8) + ' next restarts';
  }
  return effect || '';
}
var SETTINGS_LIST = null, SETTINGS_CONTAINER_ID = 'result';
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
async function renderSettingsInto(containerId) {
  SETTINGS_CONTAINER_ID = containerId;
  var container = $(containerId);
  if (!container) return;
  container.innerHTML = '<div class="o-empty" style="padding:40px">Loading settings…</div>';
  try {
    SETTINGS_LIST = (await fetch('/settings').then(r => r.json())).settings || [];
  } catch(e) {
    container.innerHTML = '<div class="o-empty" style="padding:40px">Could not load settings.</div>';
    return;
  }
  container.innerHTML = renderSettingsPanelHtml(SETTINGS_LIST);
}
async function renderSettingsPanel() {
  const container = $('result'); showPanel();
  $('entity-taxonomy-bar').style.display = 'none';
  await renderSettingsInto('result');
}
function settingsFieldInput(item) {
  var id = 'setting-val-' + item.key;
  var v = item.value;
  if (item.type === 'secret_ref') {
    return '<span class="o-faint">' + (v && v.set ? 'Already set' : 'Not set') + '</span> ' +
      '<input type="password" id="' + id + '" placeholder="New value" style="width:160px" ' +
      'oninput="settingsUpdateButtonState(\'' + esc(item.key) + '\')" />';
  }
  if (item.type === 'bool') {
    return '<input type="checkbox" id="' + id + '"' + (v ? ' checked' : '') + ' />';
  }
  if (item.type === 'enum') {
    var opts = (item.choices || []).map(function(c) {
      return '<option value="' + esc(c) + '"' + (c === v ? ' selected' : '') + '>' + esc(c) + '</option>';
    }).join('');
    return '<select id="' + id + '">' + opts + '</select>';
  }
  if (item.type === 'int' || item.type === 'float') {
    return '<input type="number" id="' + id + '" value="' + esc(v) + '"' +
      (item.type === 'float' ? ' step="any"' : '') + ' style="width:120px" />';
  }
  if (item.type === 'json' || item.type === 'records') {
    return '<textarea id="' + id + '" rows="3" style="width:360px;font-family:monospace">' +
      esc(JSON.stringify(v, null, 2)) + '</textarea>';
  }
  // str / path / schedule: plain text; path/schedule may be null (no override, uses
  // the shipped default). An empty box round-trips to null on save (settingsFieldValue).
  var ph = (item.type === 'path' || item.type === 'schedule')
    ? ' placeholder="(not set, uses the default)"' : '';
  return '<input type="text" id="' + id + '" value="' + esc(v == null ? '' : v) + '"' +
    ph + ' style="width:280px" />';
}
function settingsActionCell(it) {
  var isSecret = it.type === 'secret_ref';
  var needsConfirm = it.consequence === 'high' || isSecret;
  var reasonInput = it.requires_because
    ? '<input id="setting-because-' + esc(it.key) + '" class="filter" style="width:150px;margin:0" ' +
      'placeholder="Reason for this change" oninput="settingsUpdateButtonState(\'' + esc(it.key) + '\')" /> '
    : '';
  var confirmBox = needsConfirm
    ? '<label style="font-size:11px;white-space:nowrap"><input type="checkbox" id="setting-confirm-' + esc(it.key) +
      '" onchange="settingsUpdateButtonState(\'' + esc(it.key) + '\')" /> Confirm</label> '
    : '';
  var startsDisabled = it.requires_because || needsConfirm || isSecret;
  var btn = isSecret
    ? '<button class="iconbtn" id="setting-btn-' + esc(it.key) + '"' + (startsDisabled ? ' disabled' : '') +
      ' onclick="rotateSecret(\'' + esc(it.key) + '\')">Replace</button>'
    : '<button class="iconbtn" id="setting-btn-' + esc(it.key) + '"' + (startsDisabled ? ' disabled' : '') +
      ' onclick="saveSetting(\'' + esc(it.key) + '\')">Save</button>';
  return '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">' + reasonInput + confirmBox + btn + '</div>';
}
function settingsUpdateButtonState(key) {
  var item = (SETTINGS_LIST || []).filter(function(it) { return it.key === key; })[0];
  var btn = $('setting-btn-' + key);
  if (!item || !btn) return;
  var ok = true;
  if (item.requires_because) {
    var r = $('setting-because-' + key);
    ok = ok && !!(r && r.value.trim());
  }
  if (item.consequence === 'high' || item.type === 'secret_ref') {
    var c = $('setting-confirm-' + key);
    ok = ok && !!(c && c.checked);
  }
  if (item.type === 'secret_ref') {
    var v = $('setting-val-' + key);
    ok = ok && !!(v && v.value);
  }
  btn.disabled = !ok;
}
function renderSettingsPanelHtml(items) {
  var groups = {}, order = [];
  items.forEach(function(it) {
    var g = it.key.split('.')[0];
    if (!groups[g]) { groups[g] = []; order.push(g); }
    groups[g].push(it);
  });
  var sections = order.map(function(g) {
    var rows = groups[g].map(function(it) {
      var live = (it.live !== undefined && it.live !== null)
        ? ' <span class="o-faint" title="The value actually running right now">running: ' +
          esc(JSON.stringify(it.live)) + '</span>' : '';
      return '<tr><td style="vertical-align:top"><code>' + esc(it.key) + '</code>' +
        (it.consequence === 'high' ? ' <span title="Significant change" style="color:var(--err)">▲</span>' : '') +
        '</td><td style="vertical-align:top">' + settingsFieldInput(it) + live +
        '<div id="setting-err-' + esc(it.key) + '" class="o-faint" style="color:var(--err)"></div></td>' +
        '<td class="o-faint" style="vertical-align:top">' + esc(settingsEffectProse(it.effect)) + '</td>' +
        '<td style="vertical-align:top">' + settingsActionCell(it) + '</td></tr>';
    }).join('');
    return '<h3 style="font-size:12px;text-transform:uppercase;letter-spacing:0.5px;color:var(--muted);margin:20px 0 8px">' +
      esc(g) + '</h3><div class="ee-form-scroll"><table class="ee-table ee-form"><thead><tr><th>Setting</th><th>Value</th><th>Effect</th><th></th></tr></thead>' +
      '<tbody>' + rows + '</tbody></table></div>';
  }).join('');
  return '<div style="padding:' + (panelEmbedded(SETTINGS_CONTAINER_ID) ? '0' : '16px 0') + '">' +
    panelTitleHtml(SETTINGS_CONTAINER_ID, 'Registry') +
    '<div class="o-faint" style="margin-bottom:8px" title="Change a value and save it, with a short reason where one is required.">Every configuration setting.</div>' +
    sections + '</div>';
}
function settingsFieldValue(item) {
  var id = 'setting-val-' + item.key;
  var el = $(id);
  if (item.type === 'bool') return el.checked;
  if (item.type === 'int') return parseInt(el.value, 10);
  if (item.type === 'float') return parseFloat(el.value);
  if (item.type === 'json' || item.type === 'records') return JSON.parse(el.value);
  if (item.type === 'path' || item.type === 'schedule') {
    return el.value.trim() === '' ? null : el.value.trim();
  }
  return el.value;
}
async function saveSetting(key) {
  var item = (SETTINGS_LIST || []).filter(function(it) { return it.key === key; })[0];
  if (!item) return;
  var errEl = $('setting-err-' + key); if (errEl) errEl.textContent = '';
  var value;
  try { value = settingsFieldValue(item); }
  catch(e) { if (errEl) errEl.textContent = 'This value is not valid: ' + e; return; }
  if (item.consequence === 'high') {
    var confirmEl = $('setting-confirm-' + key);
    if (!confirmEl || !confirmEl.checked) return;
  }
  var because = '';
  if (item.requires_because) {
    var becauseEl = $('setting-because-' + key);
    because = becauseEl ? becauseEl.value.trim() : '';
    if (!because) return;
  }
  var res = await fetch('/settings', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ key: key, value: value, because: because }),
  }).then(function(r){ return r.json(); });
  if (res.error) {
    if (errEl) errEl.textContent = res.error;
    setStatus('Save failed: ' + res.error);
    return;
  }
  setStatus(key + ' saved.' + (res.note ? ' ' + res.note : ''));
  renderSettingsInto(SETTINGS_CONTAINER_ID);
}
// THE SECRETS REPLACE ACT (a product form: an inline password field plus a required
// confirm checkbox, never a browser dialog). The confirm is UNCONDITIONAL (never gated on
// item.consequence: replacing a secret always replaces the live credential, no low-stakes
// case the way an ordinary knob has one). The write endpoint is the SAME /settings POST
// saveSetting already uses (settings_service.write_setting's own secret_ref branch IS the
// replace, no second endpoint to learn); res.note (which service must restart) surfaces
// the same way.
async function rotateSecret(key) {
  var item = (SETTINGS_LIST || []).filter(function(it) { return it.key === key; })[0];
  if (!item) return;
  var errEl = $('setting-err-' + key); if (errEl) errEl.textContent = '';
  var confirmEl = $('setting-confirm-' + key);
  if (!confirmEl || !confirmEl.checked) return;
  var valueEl = $('setting-val-' + key);
  var value = valueEl ? valueEl.value : '';
  if (!value) return;
  var because = '';
  if (item.requires_because) {
    var becauseEl = $('setting-because-' + key);
    because = becauseEl ? becauseEl.value.trim() : '';
    if (!because) return;
  }
  var res = await fetch('/settings', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ key: key, value: value, because: because }),
  }).then(function(r){ return r.json(); });
  if (res.error) {
    if (errEl) errEl.textContent = res.error;
    setStatus('Replace failed: ' + res.error);
    return;
  }
  setStatus(key + ' replaced.' + (res.note ? ' ' + res.note : ''));
  renderSettingsInto(SETTINGS_CONTAINER_ID);
}

// ── Repairs Panel ──────────────────────────────────────────────────────────
// The eleven backfill repair targets, one dry-run/apply endpoint each, all through POST
// /backfill, which itself calls orchestrator.backfill.run_backfill, the SAME function
// the MCP tool and the CLI's `osiris backfill` command call. operator_charter's own apply
// control is DELIBERATELY OMITTED here: its blast radius (fleet-wide operator authority)
// needs a deliberate terminal act, not a browser click; /backfill itself refuses
// dry_run=False for this target regardless, so this is belt-and-suspenders, never the
// only guard. Reached via CMD-K ("Repairs…").
var REPAIRS_TARGETS = [
  { key: 'bootstrap_orphan_references', hint: 'Link an orphaned ref:osiris Reference to the SoftwareProject its own canonical names.' },
  { key: 'boot_alarm_commit_links', hint: 'Link a zero-link boot-alarm Thread to the Commit its summary cites.' },
  { key: 'task_sync_citation_links', hint: 'Link a zero-link task_sync Thread to the Thread it names.' },
  { key: 'lineage_repo_links', hint: 'Link a zero-link Decision/Thread to its author’s lineage project.' },
  { key: 'agent_project_links', hint: 'Move works_in/governs off an off-head Agent onto its living head.' },
  { key: 'closed_by_real_sources', hint: 'Re-point closed_by edges off placeholder Agents onto the real Person/SystemSource, then retire the placeholder.' },
  { key: 'operator_charter', hint: 'Mint governs from person:operator to every active SoftwareProject it doesn’t already cover. Fleet-wide authority scope. Apply is CLI-only: osiris backfill operator_charter --apply --because "..."', cliOnly: true },
  { key: 'desk_triage', hint: 'Settle old agent-written operator mail by four named rules (noise, informational, answered by the sender, old asks and unclassified briefs). Counts by rule first.' },
  { key: 'repack_cleanup', hint: 'Remove what a killed pg_repack left behind: its trigger on the table and its log and copy tables. Dry run lists them; refuses while a repack is running.' },
  { key: 'abstention_churn_collapse', hint: 'Fold repeated in-repo abstentions: each distinct verdict keeps its first and latest row and the copies between go, with every pointer to a copy repointed (history delete; dry run shows rows, bytes and values lost).' },
  { key: 'automated_desk_backlog', hint: 'Settle the operator desk’s unread automated notices (cron and system senders) older than a day; asks and decisions are kept.' },
  { key: 'stale_in_repo_abstentions', hint: 'Retire in_repo abstentions on objects that already have a live in_repo link.' },
  { key: 'provenance_possible_upstream', hint: 'Backfill possible_upstream provenance edges onto historical Decision/Thread writes made before the live upstream detector existed.' },
];
function renderRepairsPanel() {
  // standalone (kept for direct calls): the same blocks, in the centred panel
  const container = $('result'); showPanel();
  $('entity-taxonomy-bar').style.display = 'none';
  container.innerHTML = '<div style="padding:16px;max-width:900px;margin:0 auto">' +
    '<h2 style="font-size:13px;text-transform:uppercase;letter-spacing:0.5px;color:var(--muted);margin-bottom:4px">Repairs</h2>' +
    repairsHtml() + '</div>';
}
// The repairs as wrapping blocks (one per target), so they fit the 430 px Settings column:
// the Settings pane shows these under Advanced.
function repairsHtml() {
  var rows = REPAIRS_TARGETS.map(function(t) {
    var applyCell = t.cliOnly
      ? '<span class="o-faint" title="' + esc(t.hint) + '">CLI-only</span>'
      : '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:4px">' +
        '<input id="repair-because-' + esc(t.key) + '" class="filter" style="flex:1 1 140px;min-width:0;margin:0" ' +
        'placeholder="Reason for this change" oninput="repairUpdateButtonState(\'' + esc(t.key) + '\')" /> ' +
        '<label style="font-size:11px;white-space:nowrap"><input type="checkbox" id="repair-confirm-' + esc(t.key) +
        '" onchange="repairUpdateButtonState(\'' + esc(t.key) + '\')" /> Confirm</label> ' +
        '<button class="iconbtn" id="repair-btn-' + esc(t.key) + '" disabled onclick="applyRepair(\'' + esc(t.key) + '\')">Apply</button></div>';
    return '<div style="padding:8px 0;border-top:1px solid var(--border);overflow-wrap:anywhere">' +
      '<div><code>' + esc(t.key) + '</code></div>' +
      '<div class="o-faint" style="margin:2px 0 4px">' + esc(t.hint) + '</div>' +
      '<div><button class="iconbtn" onclick="dryRunRepair(\'' + esc(t.key) + '\')">Dry run</button></div>' +
      applyCell +
      '<pre id="repair-out-' + esc(t.key) + '" class="o-faint" style="white-space:pre-wrap;overflow-wrap:anywhere;margin:4px 0 0"></pre></div>';
  }).join('');
  return '<div class="o-faint" style="margin-bottom:8px" title="Dry run always writes nothing.">Backfill repairs.</div>' + rows;
}
function repairUpdateButtonState(target) {
  var because = $('repair-because-' + target); var confirmBox = $('repair-confirm-' + target);
  var btn = $('repair-btn-' + target);
  if (btn) btn.disabled = !(because && because.value.trim() && confirmBox && confirmBox.checked);
}
async function dryRunRepair(target) {
  var out = $('repair-out-' + target);
  if (out) out.textContent = 'running…';
  var res = await fetch('/backfill', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ target: target, dry_run: true }),
  }).then(function(r){ return r.json(); });
  if (out) out.textContent = JSON.stringify(res, null, 2);
}
async function applyRepair(target) {
  var because = $('repair-because-' + target).value.trim(); if (!because) return;
  var out = $('repair-out-' + target);
  if (out) out.textContent = 'applying…';
  var res = await fetch('/backfill', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ target: target, dry_run: false, because: because }),
  }).then(function(r){ return r.json(); });
  if (out) out.textContent = JSON.stringify(res, null, 2);
  if (res.error) { setStatus('Apply failed: ' + res.error); return; }
  setStatus(target + ' applied.');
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
    '<td><input id="off-name-' + i + '" value="' + esc(t.name || '') + '" style="width:110px" /></td>' +
    '<td><select id="off-kind-' + i + '" onchange="renderOffloadPanel_refreshRow(' + i + ')">' + kindOpts + '</select></td>' +
    '<td><input id="off-url-' + i + '" value="' + esc(t.path_or_url || '') + '" style="width:320px" ' +
    'placeholder="Folder path, or repository address" title="' + esc(t.path_or_url || '') + '" /></td>' +
    '<td><input id="off-mount-' + i + '" value="' + esc(t.expected_mountpoint || '') + '" style="width:150px" ' +
    (t.kind === 'local' ? 'placeholder="Expected folder"' : 'placeholder="(not used)" disabled') + ' /></td>' +
    '<td><input id="off-sched-' + i + '" value="' + esc(t.schedule || '') + '" style="width:110px" placeholder="e.g. daily" /></td>' +
    '<td><input type="checkbox" id="off-enabled-' + i + '"' + (t.enabled ? ' checked' : '') + ' /></td>' +
    '<td>' + offloadPresenceCell(t) + '</td>' +
    '<td><button class="iconbtn" onclick="removeOffloadRow(' + i + ')">Remove</button></td></tr>';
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
    '<button class="iconbtn" onclick="addOffloadRow()">Add target</button> ' +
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

// ── THE SETTINGS PANE ──────────────────────────────────────────────────────────────
// ONE console pane, five embedded sections, replacing the three formerly-separate
// palette panels (see POWER_TOOLS' own comment above). Every section reads through an
// EXISTING REST endpoint except four genuinely new thin ones: GET /restic-key/status,
// GET /deploy-status, GET /operator/desk (JSON; the pre-existing /desk route only ever
// served server-rendered HTML), POST /operator/desk/reply. No read endpoint existed for
// these facts at all before now. Every section degrades independently: one endpoint's
// own failure/404 never blanks the rest of the pane, same "unavailable, not silent" law
// compositions.py's own _fn_backup_status already holds per-section. Reached via CMD-K
// ("Settings") and the header's own gear-icon link.
async function renderSettingsPane(section) {
  const container = $('result'); showPanel();
  $('entity-taxonomy-bar').style.display = 'none';
  // the header and the left nav still said "Browse" over the Settings pane
  $('page-title').textContent = 'Settings';
  document.querySelectorAll('.lens-item').forEach(function(el) { el.classList.remove('sel'); });
  if (typeof athomeClearCode === 'function') athomeClearCode();
  container.innerHTML =
    '<div class="settings-pane" style="padding:16px;max-width:1100px;margin:0 auto">' +
    '<h2 style="font-size:13px;text-transform:uppercase;letter-spacing:0.5px;color:var(--muted);margin-bottom:12px">Settings</h2>' +
    settingsSectionShell('waiting', 'Waiting on you', 'waiting', true) +
    settingsSectionShell('setup', 'Setting up this computer', 'box') +
    settingsSectionShell('vault', 'Vault keys', 'key', false, typeof athomeKeysBlockHtml === 'function' ? athomeKeysBlockHtml() : '') +
    settingsSectionShell('backups', 'Backups', 'offload') +
    settingsSectionShell('desk', 'Operator desk', 'desk') +
    settingsSectionShell('appearance', 'Appearance', 'appearance') +
    settingsSectionShell('advanced', 'Advanced', 'advanced') +
    '</div>';
  settingsGroupsWire();
  renderSettingsSectionAppearance();
  settingsRevealSection(section);
  await Promise.all([
    renderSettingsSectionWaiting(), renderSettingsSectionKey(), renderSettingsSectionOffload(),
    renderSettingsSectionAdvanced(), renderSettingsSectionDesk(), renderSettingsSectionBox(),
  ]);
  settingsRevealSection(section);
}
// Deep links: the palette entries and the readiness jumps land on one section of this pane.
function openSettings(section) {
  if ($('settings-group-waiting') && $('page-title').textContent === 'Settings') {
    settingsRevealSection(section);
    return Promise.resolve();
  }
  return renderSettingsPane(section);
}
function settingsRevealSection(section) {
  var el = section ? $('settings-group-' + section) : null;
  if (!el) return;
  if (el.tagName === 'DETAILS') el.open = true;
  el.scrollIntoView({ behavior: 'smooth', block: 'start' });
}
// Sections open and close, and the pane remembers which in this browser. "Waiting on you" is
// not one of them: it stays in view. Advanced starts closed.
var SETTINGS_CLOSED_BY_DEFAULT = { advanced: true };
function settingsOpenState() {
  try { return JSON.parse(localStorage.getItem('osiris.settings.open') || '{}') || {}; }
  catch (e) { return {}; }
}
function settingsGroupsWire() {
  document.querySelectorAll('.settings-pane details[data-group]').forEach(function(d) {
    d.addEventListener('toggle', function() {
      try {
        var st = settingsOpenState();
        st[d.getAttribute('data-group')] = d.open;
        localStorage.setItem('osiris.settings.open', JSON.stringify(st));
      } catch (e) { /* remembering is a convenience only */ }
    });
  });
}
function settingsSectionShell(group, title, id, fixed, after) {
  id = id || group;
  var head = 'font-size:11px;text-transform:uppercase;letter-spacing:.5px;color:var(--muted)';
  var body = '<div id="settings-sec-' + id + '" class="o-faint">Loading…</div>' + (after || '');
  if (fixed) {
    return '<section id="settings-group-' + group + '" style="margin-bottom:28px;border-top:1px solid var(--border);padding-top:16px">' +
      '<h3 style="' + head + ';margin-bottom:8px">' + title + '</h3>' + body + '</section>';
  }
  var st = settingsOpenState();
  var open = group in st ? !!st[group] : !SETTINGS_CLOSED_BY_DEFAULT[group];
  return '<details id="settings-group-' + group + '" data-group="' + group + '"' + (open ? ' open' : '') +
    ' style="margin-bottom:28px;border-top:1px solid var(--border);padding-top:16px">' +
    '<summary style="cursor:pointer;' + head + ';margin-bottom:8px">' + title + '</summary>' + body + '</details>';
}
// Waiting on you: a backup that is overdue, then the At home checklist (athome.js).
async function renderSettingsSectionWaiting() {
  var el = $('settings-sec-waiting');
  if (!el) return;
  el.className = '';
  el.innerHTML = '<div id="settings-waiting-backup"></div>' +
    (typeof athomeWaitingHtml === 'function' ? athomeWaitingHtml() : '');
  if (typeof athomeLoadAll === 'function') await athomeLoadAll();
}
// Advanced: the settings registry and the repairs, closed until opened.
async function renderSettingsSectionAdvanced() {
  var el = $('settings-sec-advanced');
  if (!el) return;
  el.className = '';
  el.innerHTML = '<h4 class="o-faint" style="margin:0 0 6px">Registry</h4><div id="settings-sec-registry"></div>' +
    '<h4 class="o-faint" style="margin:18px 0 6px">Repairs</h4><div id="settings-sec-repairs">' + repairsHtml() + '</div>';
  await renderSettingsSectionRegistry();
}

// --- APPEARANCE: light, dark, or follow the device. theme.js owns the choice (it applies it
// before first paint and remembers it in this browser); this is only the control. ----------
var THEME_CHOICES = [['system', 'Match this device'], ['light', 'Light'], ['dark', 'Dark']];
function renderSettingsSectionAppearance() {
  var el = $('settings-sec-appearance');
  if (!el) return;
  var cur = window.OsirisTheme ? window.OsirisTheme.get() : 'system';
  el.className = '';
  el.innerHTML =
    '<div class="theme-choice" role="group" aria-label="Colour theme">' +
    THEME_CHOICES.map(function(c) {
      return '<button class="iconbtn' + (c[0] === cur ? ' sel' : '') + '" data-theme-choice="' + c[0] +
        '" aria-pressed="' + (c[0] === cur) + '" onclick="setThemeChoice(\'' + c[0] + '\')">' + c[1] + '</button>';
    }).join('') + '</div>' +
    '<div class="o-faint" style="margin-top:6px">Match this device follows your system setting. ' +
    'Your choice is remembered in this browser.</div>';
}
function setThemeChoice(mode) {
  if (window.OsirisTheme) window.OsirisTheme.set(mode);
  renderSettingsSectionAppearance();
}

// --- section 1: KEY, the existing Key panel, embedded not re-implemented ---------------
async function renderSettingsSectionKey() {
  await renderKeyInto('settings-sec-key');
}

// --- section 2: BACKUP & OFFLOAD, the existing Offload panel + a read-only backup-
// status view (timers set-vs-took-effect, per-target last offload) off the existing
// backup_status Function (POST /compositions/run-spec, no new route needed) -----------
async function renderSettingsSectionOffload() {
  var container = $('settings-sec-offload');
  if (!container) return;
  container.className = '';
  container.innerHTML =
    '<div id="settings-backup-line" class="o-faint" style="margin-bottom:4px;overflow-wrap:anywhere">Loading backup history…</div>' +
    '<div id="settings-thinning-line" class="o-faint" style="margin-bottom:6px;overflow-wrap:anywhere"></div>' +
    '<div id="settings-thinning" style="margin-bottom:10px"></div>' +
    '<div id="settings-restic-credential" class="o-faint">Loading remote backup password…</div>' +
    '<div id="settings-offload-targets" style="margin-top:12px"></div>' +
    (typeof athomeRestoreBlockHtml === 'function' ? athomeRestoreBlockHtml() : '') +
    (typeof tmSlotHtml === 'function' ? tmSlotHtml() : '<div id="settings-past-moment"></div>') +
    '<details class="adv-section"><summary>Advanced</summary><div style="margin-top:8px">' +
    '<button class="iconbtn" onclick="runOffloadTick()">Run offload now</button></div></details>' +
    '<div id="settings-backup-status" class="o-faint" style="margin-top:12px">Loading backup status…</div>';
  await Promise.all([
    renderResticCredentialWidget(), renderOffloadInto('settings-offload-targets'),
    renderBackupStatusSection(),
  ]);
  if (typeof tmInit === 'function') tmInit();  // reads only whether a past moment is already open
  renderThinningApproval();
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
  return '<div style="overflow-wrap:anywhere"><strong>Waiting for your approval:</strong> ' + esc(plan.text) + '</div>' +
    '<div class="o-faint">Made ' + esc(fmtWhen(plan.at)) + ', good for 24 hours. It only runs at home, and stops if anything changed.</div>' +
    (why ? '<div style="overflow-wrap:anywhere">' + esc(why) + '</div>' : '') +
    '<div style="margin:6px 0"><button class="iconbtn" id="thinning-apply" data-plan="' + esc(plan.id) + '"' +
    (blocked ? ' disabled style="opacity:0.45"' : '') + ' onclick="thinningApply(this)">Approve and apply</button>' + fresh + '</div>';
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
        esc(backupHistoryText(h)) + ' <button class="iconbtn" onclick="openSettings(\'backups\')">Open backups</button></div>'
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

// --- section 3: REGISTRY, the existing Settings-registry panel, embedded --------------
async function renderSettingsSectionRegistry() {
  await renderSettingsInto('settings-sec-registry');
}

// --- section 4: OPERATOR DESK, inbox(project='operator') in bands, settle-able in
// place (GET/POST /operator/desk, /desk/settle) plus a fold sub-band over the EXISTING
// merge-candidates tray (GET/POST /merge-candidates): a copy-pasteable /merge line,
// never an auto-executed merge (constitution #1: identity merges are review-gated,
// always; "reject" is the only in-place write this sub-band offers). -----------------
async function renderSettingsSectionDesk() {
  var container = $('settings-sec-desk');
  if (!container) return;
  container.innerHTML = 'Loading…';
  var desk, merges;
  try { desk = await fetch('/operator/desk').then(function(r){ return r.json(); }); }
  catch (e) { container.innerHTML = '<div class="o-empty">Could not load the operator desk.</div>'; return; }
  try { merges = await fetch('/merge-candidates').then(function(r){ return r.json(); }); }
  catch (e) { merges = []; }
  var proposals;
  try { proposals = await fetch('/proposals').then(function(r){ return r.json(); }); }
  catch (e) { proposals = { items: [] }; }
  container.innerHTML = renderProposalsHtml(proposals) + renderDeskHtml(desk) +
    renderMergeCandidatesHtml(merges);
}
// The miner's pending proposals: one line each with Accept and Reject, plus Accept all. Every
// click goes to /proposals/judge by the proposal's own ref (never its position in the list),
// which runs the existing accept/reject action as the operator.
var JUST_JUDGED = [];  // this page's own recent rejections, so a slip can be undone
function justJudgedHtml() {
  if (!JUST_JUDGED.length) return '';
  return '<div style="margin-top:8px">' + JUST_JUDGED.map(function(j) {
    return '<div class="o-faint" style="display:flex;gap:8px;align-items:baseline;padding:2px 0">' +
      '<span style="flex:1">Rejected: ' + esc(j.title) + '</span>' +
      '<button class="iconbtn" data-ref="' + esc(j.ref) + '" onclick="undoProposal(this)">' +
      'Undo</button></div>';
  }).join('') + '</div>';
}
async function undoProposal(btn) {
  var ref = btn.getAttribute('data-ref');
  var res = await fetch('/proposals/reopen', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ ref: ref }),
  }).then(function(r){ return r.json(); });
  if (!res.ok) { setStatus('Could not undo: ' + (res.error || 'refused')); return; }
  JUST_JUDGED = JUST_JUDGED.filter(function(j) { return j.ref !== ref; });
  setStatus('Back in the list.');
  renderSettingsSectionDesk();
}
function renderProposalsHtml(data) {
  var items = (data && data.items) || [];
  if (!items.length) return justJudgedHtml();
  items.forEach(function(it) { titlesByRef[it.ref] = it.title; });
  var rows = items.map(function(it) {
    return '<div class="proposal-row" style="display:flex;gap:8px;align-items:baseline;' +
      'padding:6px 0;border-bottom:1px solid var(--border)">' +
      '<span class="o-faint" style="min-width:3.5em;font-family:var(--font-mono)">' + esc(it.handle) + '</span>' +
      '<span style="flex:1" title="' + esc(it.title) + '">' + esc(it.title) +
      ' <span class="o-faint">&rarr; ' + esc(it.target) +
      (it.signal ? ' (' + esc(it.signal) + ')' : '') + '</span></span>' +
      '<button class="iconbtn" data-ref="' + esc(it.ref) + '" onclick="judgeProposal(this, \'accept\')">' +
      'Accept</button>' +
      '<button class="iconbtn" data-ref="' + esc(it.ref) + '" onclick="judgeProposal(this, \'reject\')">' +
      'Reject</button></div>';
  }).join('');
  var first = items[0].days_left;
  return '<h4 style="font-size:11px;text-transform:uppercase;color:var(--muted);margin:12px 0 4px">' +
    'Proposals to judge (' + items.length + ')</h4>' +
    '<div class="o-faint" style="margin-bottom:4px">The first lapses ' +
    (first === 0 ? 'today' : 'in ' + first + (first === 1 ? ' day' : ' days')) + '.</div>' +
    rows +
    '<div style="margin-top:8px"><button class="iconbtn" onclick="judgeAllProposals()">' +
    'Accept all</button></div>' + justJudgedHtml();
}
var titlesByRef = {};
async function postProposalJudgement(decision, refs) {
  var res = await fetch('/proposals/judge', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ decision: decision, refs: refs }),
  }).then(function(r){ return r.json(); });
  if (res.error) { setStatus('Could not ' + decision + ': ' + res.error); return; }
  if (decision === 'reject') {
    (res.results || []).forEach(function(r) {
      if (r.ok && titlesByRef[r.ref]) JUST_JUDGED.push({ ref: r.ref, title: titlesByRef[r.ref] });
    });
  }
  var verb = decision === 'accept' ? 'Accepted' : 'Rejected';
  setStatus(verb + ' ' + res.done + (res.done < res.asked ? ' of ' + res.asked : '') + '.');
  renderSettingsSectionDesk();
}
function judgeProposal(btn, decision) {
  return postProposalJudgement(decision, [btn.getAttribute('data-ref')]);
}
function judgeAllProposals() {
  var refs = Array.prototype.map.call(
    document.querySelectorAll('.proposal-row [data-ref]'),
    function(b) { return b.getAttribute('data-ref'); });
  var unique = refs.filter(function(r, i) { return refs.indexOf(r) === i; });
  return postProposalJudgement('accept', unique);
}
function deskCardHtml(c, band) {
  var foldNote = c.thread_folded
    ? '<div class="o-faint">+' + c.thread_folded.count + ' earlier in this thread (settles with this card)</div>'
    : '';
  var replyBox = band === 'decision'
    ? '<div style="margin-top:6px"><input id="desk-reply-' + c.id + '" class="filter" ' +
      'placeholder="Reply…" style="width:60%" /> <button class="iconbtn" ' +
      'onclick="replyDeskCard(' + c.id + ')">Reply</button></div>'
    : '';
  var foldedIdsAttr = c.thread_folded ? ' data-folded="' + esc(JSON.stringify(c.thread_folded.ids)) + '"' : '';
  return '<div style="border-bottom:1px solid var(--border);padding:8px 0">' +
    '<div><strong>' + esc(c.from || '') + '</strong> <span class="o-faint">' + esc(fmtWhen(c.when)) + '</span></div>' +
    '<div class="desk-body" title="' + esc((c.body || '').slice(0, 400)) + '" onclick="this.classList.toggle(\'open\')">' +
    esc((c.body || '').slice(0, 400)) + '</div>' + foldNote + replyBox +
    '<button class="iconbtn" style="margin-top:6px" data-id="' + c.id + '"' + foldedIdsAttr +
    ' onclick="ackDeskCard(this)">Ack</button></div>';
}
function deskBandHtml(title, cards, band) {
  if (!cards || !cards.length) return '';
  return '<h4 style="font-size:11px;text-transform:uppercase;color:var(--muted);margin:12px 0 4px">' +
    title + ' (' + cards.length + ')</h4>' +
    cards.map(function(c) { return deskCardHtml(c, band); }).join('');
}
function renderDeskHtml(desk) {
  if (desk.error) return '<div class="o-empty">' + esc(desk.error) + '</div>';
  var dimmed = (desk.dimmed || []).map(function(d) {
    return '<div class="o-faint">' + esc(d.headline) + '. No longer relevant: ' + esc(d.moot) + '</div>';
  }).join('');
  var queue = desk.your_queue ? (desk.your_queue.threads || []).map(function(t) {
    return '<div>' + esc(t.summary || t.id) + '</div>';
  }).join('') : '';
  return '<div class="o-faint" style="margin-bottom:8px">Needs your input: ' + (desk.owed || 0) +
    ', Notices: ' + (desk.letters || 0) + '</div>' +
    deskBandHtml('Needs a decision', desk.needs_decision, 'decision') +
    deskBandHtml('Needs someone to act', desk.needs_hands, 'hands') +
    deskBandHtml('Notices', desk.fyi, 'fyi') +
    (queue ? '<h4 style="font-size:11px;text-transform:uppercase;color:var(--muted);margin:12px 0 4px">' +
     'Your queue</h4>' + queue : '') +
    (dimmed ? '<h4 style="font-size:11px;text-transform:uppercase;color:var(--muted);margin:12px 0 4px">' +
     'Dimmed</h4>' + dimmed : '');
}
async function ackDeskCard(btn) {
  var id = parseInt(btn.getAttribute('data-id'), 10);
  var folded = btn.getAttribute('data-folded');
  var ids = [id].concat(folded ? JSON.parse(folded) : []);
  var res = await fetch('/desk/settle', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ ids: ids }),
  }).then(function(r){ return r.json(); });
  if (res.error) { setStatus('Ack failed: ' + res.error); return; }
  setStatus('Settled ' + res.settled + '.');
  renderSettingsSectionDesk();
}
async function replyDeskCard(id) {
  var input = $('desk-reply-' + id);
  if (!input) return;
  var body = input.value.trim();
  if (!body) return;
  var res = await fetch('/operator/desk/reply', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ id: id, body: body }),
  }).then(function(r){ return r.json(); });
  if (res.error) { setStatus('Reply failed: ' + res.error); return; }
  setStatus('Reply sent.');
  renderSettingsSectionDesk();
}
function mergeLine(c) {
  return '/merge ' + c.a_id + ' ' + c.b_id + ' because: ' + c.a_label + ' / ' + c.b_label +
    ' look like the same ' + c.a_type;
}
function renderMergeCandidatesHtml(list) {
  if (!list || !list.length) return '';
  var rows = list.map(function(c) {
    var line = mergeLine(c);
    return '<div style="border-bottom:1px solid var(--border);padding:8px 0">' +
      '<div>' + esc(c.a_label) + ' <span class="o-faint">(' + esc(c.a_type) + ')</span> ↔ ' +
      esc(c.b_label) + ' <span class="o-faint">(' + esc(c.b_type) + ')</span>, match score ' +
      c.score.toFixed(2) + '</div>' +
      '<input readonly value="' + esc(line) + '" style="width:80%;font-family:monospace;font-size:11px" ' +
      'onclick="this.select()" /> <button class="iconbtn" onclick="copyMergeLine(this)" ' +
      'data-line="' + esc(line) + '">Copy</button> ' +
      '<button class="iconbtn" data-id="' + c.id + '" onclick="rejectMergeCandidate(this)">Reject</button></div>';
  }).join('');
  return '<h4 style="font-size:11px;text-transform:uppercase;color:var(--muted);margin:16px 0 4px">' +
    'Possible duplicates</h4>' +
    '<div class="o-faint" style="margin-bottom:8px" title="' + esc('Merging is a deliberate step you run yourself; ' +
      'copy the command below into a terminal.') + '">Records that may be the same thing.</div>' + rows;
}
function copyMergeLine(btn) {
  var line = btn.getAttribute('data-line');
  try { navigator.clipboard.writeText(line); setStatus('Copied.'); }
  catch (e) { setStatus('Could not copy automatically. Select the text and copy it by hand.'); }
}
async function rejectMergeCandidate(btn) {
  var id = btn.getAttribute('data-id');
  var res = await fetch('/merge-candidates/' + id + '/resolve', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ decision: 'rejected' }),
  }).then(function(r){ return r.json(); });
  setStatus('Candidate ' + (res.resolved || 'updated') + '.');
  renderSettingsSectionDesk();
}

// --- section 5: READINESS, THE FIRST-RUN STEPPER (operator ruling: no paragraphs
// in the console, a guided step-by-step with flags when something is missing).
// GET /readiness does the aggregation (src.orchestrator.readiness.compute_readiness_
// steps); this is display only, one line per step, the current step highlighted,
// one action per step that either jumps to where the real control already lives
// (the Key or Backup & Offload section above, both still on this same pane) or
// performs the one-shot action directly (encrypt existing data, run an offload,
// test a restore) with its own result line underneath. ---------------------------
// Setup is automatic: only the hands-steps -- security-key
// enrollment, the backup destination, the optional TPM upgrade -- carry an action, each a
// jump to where the real control already lives. Every automatic step shows state and
// live progress, never a button. Help lives only in the tooltips below.
var READINESS_STEP_ACTIONS = {
  enroll_recovery: { kind: 'jump', target: 'settings-sec-key', label: 'Enroll' },
  configure_offload: { kind: 'jump', target: 'settings-sec-offload', label: 'Set destination' },
  // needs a physical touch, so it runs from a terminal: a button that copies the command
  verify_recovery: { kind: 'copy', label: 'Copy command', command: 'osiris soul-key verify-recovery' },
  // needs sudo, so it can never be automatic: a button that copies the command
  tpm_setup: { kind: 'copy', label: 'Copy command' },
};
var READINESS_STEP_TIPS = {
  recovery_enrolled: 'Touch your security key when it blinks. Or run osiris soul-key enroll-recovery in a terminal.',
  recovery_verified: 'Run osiris soul-key verify-recovery in a terminal, then enter your PIN and touch your security key. Nothing is changed.',
  key_tpm_sealed: 'Run sudo usermod -aG tss $USER, then log out and back in. Osiris seals the key to the TPM by itself afterwards, or run osiris soul-key reseal.',
  offload_target_present: 'Plug in a drive, or name a network location, under Backup & Offload.',
};
async function renderSettingsSectionBox() {
  var container = $('settings-sec-box');
  if (!container) return;
  if (!container.innerHTML.trim()) container.innerHTML = 'Loading…';
  var readiness, deployStatus;
  try { readiness = await fetch('/readiness').then(function(r){ return r.json(); }); }
  catch (e) { readiness = { error: 'Could not check.' }; }
  try { deployStatus = await fetch('/deploy-status').then(function(r){ return r.json(); }); }
  catch (e) { deployStatus = { error: 'Could not check.' }; }
  container.innerHTML = renderReadinessStepperHtml(readiness, deployStatus);
  // Live progress: while an automatic step is still working, re-read (every 10s with live progress, else every minute); the
  // timer dies on its own once the stepper leaves the DOM or nothing is in flight.
  clearTimeout(window._readinessTimer);
  var steps = (readiness && readiness.steps) || [];
  var working = steps.some(function(s) { return s.mode === 'auto' && s.status !== 'done'; });
  var live = steps.some(function(s) { return s.progress && s.status !== 'done'; });
  if (working) window._readinessTimer = setTimeout(refreshReadinessIfShown, live ? 10000 : 60000);
}
function readinessStepDot(status) {
  if (status === 'done') return '<span style="color:var(--accent)">●</span>';
  if (status === 'needs_attention') return '<span style="color:var(--err)">!</span>';
  return '<span class="o-faint">○</span>';
}
function readinessStepRow(s) {
  var act = s.action ? READINESS_STEP_ACTIONS[s.action.kind] : null;
  var btn = act && act.kind === 'jump'
    ? '<button class="iconbtn" onclick="readinessJump(' + JSON.stringify(act.target) + ')">' + esc(act.label) + '</button>'
    : (act && act.kind === 'copy' && (act.command || (s.action.commands && s.action.commands[0]))
      ? '<button class="iconbtn" data-cmd="' + esc(act.command || s.action.commands[0]) + '" onclick="readinessCopy(this)">' + esc(act.label) + '</button>'
      : '');
  var p = s.progress;
  var pct = p && p.total ? Math.max(0, Math.min(100, Math.round(100 * p.done / p.total))) : null;
  var pctText = pct === null ? '' : ' (' + (p.estimate ? 'about ' : '') + pct + '%)';
  var bar = pct === null ? '' :
    '<div style="height:3px;margin-top:3px;background:var(--panel2)"><div style="height:3px;width:' +
    pct + '%;background:var(--border-focus)"></div></div>';
  var reason = s.reason ? esc(s.reason) + (s.progress && s.status !== 'done' ? esc(pctText) : '') : '';
  var tip = READINESS_STEP_TIPS[s.key] ? ' title="' + esc(READINESS_STEP_TIPS[s.key]) + '"' : '';
  return '<tr class="' + (s.current ? 'readiness-current' : '') + '"' + tip + '>' +
    '<td class="readiness-label">' + readinessStepDot(s.status) + ' ' + esc(s.label) + '</td>' +
    '<td class="o-faint">' + reason + bar + '</td>' +
    '<td>' + btn + '</td>' +
    '</tr>';
}
function renderReadinessStepperHtml(readiness, deployStatus) {
  if (readiness && readiness.error) {
    return '<div class="o-empty" style="padding:16px">' + esc(readiness.error) + '</div>';
  }
  var steps = (readiness && readiness.steps) || [];
  var rows = steps.map(readinessStepRow).join('');
  var inSync = deployStatus && deployStatus.in_sync;
  var version = deployStatus && deployStatus.running_sha
    ? ('Running ' + deployStatus.running_sha.slice(0, 8) +
       (inSync ? ', up to date' : ', update available (' +
        (deployStatus.deploy_snapshot_sha || '').slice(0, 8) + ')'))
    : '';
  return '<div class="ee-form-scroll"><table class="ee-table ee-form"><tbody>' + rows + '</tbody></table></div>' +
    (version ? '<div class="o-faint" style="margin-top:6px">' + esc(version) + '</div>' : '');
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
  if ($('settings-sec-box')) renderSettingsSectionBox();
}
function readinessCopy(btn) {
  var cmd = btn.getAttribute('data-cmd');
  try { navigator.clipboard.writeText(cmd); setStatus('Copied: ' + cmd); }
  catch (e) { setStatus('Copy failed. Run: ' + cmd); }
}
function readinessJump(targetId) {
  var el = $(targetId);
  if (!el) return;
  var group = el.closest ? el.closest('details') : null;
  if (group) group.open = true;
  el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  el.style.transition = 'background-color 0.3s';
  el.style.backgroundColor = 'var(--chip)';
  setTimeout(function() { el.style.backgroundColor = ''; }, 900);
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
  var trail = space.trail, first = Math.max(0, trail.length - TRAIL_SHOWN), onMap = !space.pathFocusId;
  if (!trail.length) { el.innerHTML = ''; return; }
  var crumb = function(i, label, cur) {
    return '<span class="crumb' + (cur ? ' current' : '') + '" title="' + esc(label) + '" onclick="jumpToBreadcrumb(' + i + ')">' +
      esc(label.length > 28 ? label.slice(0, 27) + '\u2026' : label) + '</span>';
  };
  el.innerHTML = [crumb(-1, 'Whole map', onMap)].concat(trail.slice(first).map(function(c, k) {
    return crumb(first + k, c.label, !onMap && first + k === trail.length - 1);
  })).join('<span class="crumb-sep">/</span>');
}
function jumpToBreadcrumb(i) { if (window.OsirisSpace) window.OsirisSpace.openTrailStep(i); }
// NAVIGABLE SPACE, INTEGRATION: focus() used to fetch a fresh one-hop neighborhood and
// merge it into the cytoscape board. Now the whole graph is already loaded client-side in
// space.js, so "focus a node" is exactly space's own focusObject:
// walk upstream, hide the rest, zoom-to-fit, open the inspector. No REST round-trip, no
// board to clear. Falls back to the plain inspector fetch if space hasn't finished
// mounting yet (a cold click right at page load).
async function focus(id) {
  FOCUS = id; postConsole({ focused_object_id: id });
  if (ACTIVE_SURFACE !== 'browse') await switchSurface('browse');
  const space = window.OsirisSpace || (window.__spaceReady && await window.__spaceReady);
  if (space) await space.focusObject(id); else await inspect(id);
}
// Select-vs-focus is retired: select, inspector, hide, fit, one gesture. The old
// select-only helper and space's own selectObject primitive are both gone; every
// click-through (omnibox, table row, canvas) now calls focus()/focusObject directly. The
// graph's own in-canvas "Find a node" box stays gone; the header omnibox is the only
// search, and a hit always focuses regardless of click vs Enter.
async function inspect(id) {
  FOCUS = id;
  var right = $('right');
  right.className = 'rail';
  // one panel for every object: it says Loading at once, says what failed, and only the newest click draws
  await Osiris.showObject(right, id, {
    onPick: inspectOnly,
    onShowConnections: function(oid) { var space = window.OsirisSpace; if (space) space.focusObject(oid); else focus(oid); },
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
  var badge = document.getElementById("focused-badge");
  if (badge && id) {
    badge.style.display = "inline";
    badge.textContent = "Inspect: " + id.slice(0, 8) + "";
  }
  // A table-drawer row click "shares the selection" with the space canvas: focusObject
  // also opens the inspector, so this replaces the plain inspect(id) call whenever the
  // canvas is actually mounted and visible (browse). Select-vs-focus is retired: a row
  // click is the same one gesture a canvas click is now, always a real focus.
  var space = ACTIVE_SURFACE === 'browse' ? window.OsirisSpace : null;
  if (space) space.focusObject(id);
  else inspect(id);
}
async function openAsSet(oid, type, dir, label) {
  const g = await fetch('/objects/' + oid + '/graph?hops=1').then(r => r.json());
  const lab = {}; g.nodes.forEach(n => lab[n.id] = n);
  const items = g.edges.filter(e => e.type === type && ((dir === 'out' && e.source === oid) || (dir === 'in' && e.target === oid))).map(e => ({ id: e.source === oid ? e.target : e.source, type: lab[e.source === oid ? e.target : e.source]?.type || '?', label: lab[e.source === oid ? e.target : e.source]?.label || '' }));
  SET = items; SELECTED_ENTITY_TYPES.clear(); ENTITY_VIEW_MODE = 'table'; ACTIVE_SURFACE = 'browse';
  document.querySelectorAll('.lens-item').forEach(el => el.classList.toggle('sel', el.dataset.surface === 'browse'));
  $('entity-taxonomy-bar').style.display = 'flex'; renderEntityExplorer();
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
function watchConsole() { const es = new EventSource('/console/stream'); es.onmessage = async ev => { const s = JSON.parse(ev.data); if (s.rev == null || s.rev <= CONSOLE_REV) return; CONSOLE_REV = s.rev; if (s.updated_by !== 'human') { SYNCING = true; try { setSyncBadge(s.updated_by); if (s.focused_object_id && s.focused_object_id !== FOCUS) inspectOnly(s.focused_object_id); } finally { SYNCING = false; } } }; }

// ── Pulse ────────────────────────────────────────────────────────────────────
// ── Panes ────────────────────────────────────────────────────────────────────
const PANE = { l: { var: '--lw', min: 180, max: 640, def: 274 }, r: { var: '--rw', min: 220, max: 760, def: 350 } };
function loadPanes() { for (const k of ['l','r']) { const v = localStorage.getItem('osiris.pane.' + k); if (v) $('main').style.setProperty(PANE[k].var, v + 'px'); } }
function wireGrips() { const main = $('main'); document.querySelectorAll('[data-grip]').forEach(g => { g.onmousedown = e => { e.preventDefault(); const k = g.dataset.grip, cfg = PANE[k], rail = $(k === 'l' ? 'left' : 'right'); const start = e.clientX, w0 = rail.getBoundingClientRect().width; g.classList.add('on'); main.classList.add('dragging'); const move = ev => { const dw = (ev.clientX - start) * (k === 'l' ? 1 : -1); main.style.setProperty(cfg.var, Math.min(cfg.max, Math.max(cfg.min, w0 + dw)) + 'px'); }; const up = () => { g.classList.remove('on'); main.classList.remove('dragging'); localStorage.setItem('osiris.pane.' + k, parseFloat(main.style.getPropertyValue(cfg.var)) + ''); document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); _afterResize(); }; document.addEventListener('mousemove', move); document.addEventListener('mouseup', up); }; }); }
// was the cytoscape board's own resizeFit, retired with the board itself; the space
// canvas already resizes itself via its own window "resize" listener.
function _afterResize() {}
// On a phone-width screen both rails start closed (osiris.css floats them over the stage
// when opened) so the centre stage is not squeezed to nothing.
(function() {
  function closeRailsOnPhone() {
    var m = $('main');
    if (m && window.matchMedia && window.matchMedia('(max-width: 720px)').matches) {
      m.classList.add('lefthidden', 'righthidden');
    }
  }
  if ($('main')) closeRailsOnPhone(); else window.addEventListener('DOMContentLoaded', closeRailsOnPhone);
})();
function toggleLeft() { $('main').classList.toggle('lefthidden'); _afterResize(); }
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
  { label: 'Go to Browse', hint: 'Entity explorer', cat: 'Navigation', run: () => switchSurface('browse') },
  { label: 'Go to Mailbox', hint: 'Messages', cat: 'Navigation', run: () => switchSurface('mailbox') },
  { label: 'Author composition…', hint: 'Save a new lens', cat: 'Compositions', run: () => authorComposition() },
  { label: 'Repairs…', hint: 'The backfill repair verbs, under Settings, Advanced', cat: 'Admin', run: () => openSettings('advanced') },
  // THE SETTINGS PANE consolidates the three formerly-separate "Key…"/"Offload
  // Targets…"/"Settings…" palette entries into ONE destination: Ctrl+K used to reach
  // Key…, Offload Targets… and Settings… as separate panels, now built as one console
  // pane. Each old panel's own renderer (renderKeyPanel/renderOffloadPanel/
  // renderSettingsPanel) still exists and is still reachable directly (nothing deleted),
  // just no longer surfaced as its own separate palette row; the pane below embeds each
  // one's shared fetch+render (renderKeyInto/renderOffloadInto/renderSettingsInto) instead.
  { label: 'Settings', hint: 'What waits on you, setup, vault keys, backups, the operator desk, appearance, advanced', cat: 'Admin', run: () => renderSettingsPane() },
  { label: 'Vault keys…', hint: 'Settings: the keys that open the vault, a recovery code, a second key', cat: 'Admin', run: () => openSettings('vault') },
  { label: 'Backups…', hint: 'Settings: last backup, offload targets, the restore test', cat: 'Admin', run: () => openSettings('backups') },
  { label: 'Browse a past moment…', hint: 'Settings, Backups: open an earlier state of the database and bring one item back', cat: 'Admin', run: () => openSettings('backups') },
  { label: 'Operator desk…', hint: 'Settings: proposals, the desk and merge candidates', cat: 'Admin', run: () => openSettings('desk') },
  { label: 'At home…', hint: 'What waits on you: vault keys, a recovery code, the first offload, the restore test', cat: 'Admin', run: () => openSettings('waiting') },
];

// THE COMPOSER SHELL: "run" used to mean "POST /compositions/{name}/run and dump the raw
// JSON in a <pre>", every saved composition paid for osiris.js's generic renderer (P4,
// commit 9c5e923) without ever reaching it. Now it runs through Osiris.renderResult
// exactly like the mailbox did, so a table composition gets a real table, an objects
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
      '<button class="iconbtn" onclick="switchSurface(\'browse\')">\u2190 Back to Browse</button>' +
      (LAST_COMPOSITION_RUN ? '<button class="iconbtn" onclick="forkComposition()">\u2942 Fork (save as)\u2026</button>' : '') +
      '</div>';
    container.appendChild(panel);
    setStatus('Ran ' + name + ': ' + res.count + (res.count === 1 ? ' item' : ' items') + '.');
  } catch(e) { console.error('runComposition failed', name, args, e); setStatus('Could not run: ' + name); container.innerHTML = '<div class="o-empty" style="padding:40px">Could not run: ' + esc(name) + '</div>'; }
}

// osiris.js's click delegate dispatches this for any row's "run:<function>" action (built for
// exactly this navigation, task #90/#91; see osiris.js's own comment on the click delegate).
// The mailbox surface has its own narrower-scoped listener (piece 1); this one is the general
// composer-shell catch-all for every OTHER surface, so a "run:" button on any saved
// composition's row (not just mail's) has somewhere to land.
document.addEventListener('osiris:run', function(e) {
  if (ACTIVE_SURFACE === 'mailbox') return; // owned by renderMailbox's own listener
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

function expandSearchInput() { $('global-search-box').classList.add('expanded'); setTimeout(() => $('search').focus(), 50); }
function collapseSearchIfUnfocused() { if (document.activeElement !== $('search')) $('global-search-box').classList.remove('expanded'); }
function handleOmniSearchInput(val) { const clear = $('search-clear-btn'); if (clear) clear.style.display = val ? 'block' : 'none'; filterEntitySearch(val); runOmniSearch(val); }
function clearOmniSearch(e) { if (e) e.stopPropagation(); $('search').value = ''; handleOmniSearchInput(''); }
let OMNI_SEARCH_TOKEN = 0, OMNI_SEARCH_TIMER = null;
function runOmniSearch(q) {
  const dd = $('omni-dropdown'); if (!dd) return;
  if (!q || q.trim().length < 1) { dd.style.display = 'none'; return; }
  dd.style.display = 'flex';
  const ql = q.toLowerCase();
  const toolHits = POWER_TOOLS.filter(t => t.label.toLowerCase().includes(ql) || (t.hint || '').toLowerCase().includes(ql)).slice(0, 8);
  // saved compositions: the PICK half of "run/author/fork compositions". Already loaded
  // client-side (loadCompositions, called on boot and refreshed after author/fork), so
  // this filters synchronously same as POWER_TOOLS rather than round-tripping per
  // keystroke the way /search's graph hits do below.
  const compHits = SAVED_COMPOSITIONS.filter(c => c.name.toLowerCase().includes(ql)).slice(0, 8)
    .map(c => ({ label: c.name, hint: c.description || c.kind, cat: 'Compositions', run: () => runTool(c.name) }));
  OMNI_ITEMS = toolHits.concat(compHits);
  OMNI_SEL = Math.min(OMNI_SEL, OMNI_ITEMS.length - 1);
  renderOmniList(q);
  // Search is an ADDITION to enumeration, never a replacement: this palette used to
  // match ONLY the hardcoded POWER_TOOLS list, never the graph itself, so "find a known
  // thing by name" had no path here at all (#196). Debounced (200ms) and token-guarded
  // so a fast typist's stale response never clobbers a newer one.
  const myToken = ++OMNI_SEARCH_TOKEN;
  clearTimeout(OMNI_SEARCH_TIMER);
  OMNI_SEARCH_TIMER = setTimeout(async () => {
    // The fallback used to be gated on `hits.length === 0`, computed only AFTER the
    // /search fetch's own await. A second, sequential await (window.__spaceReady) then
    // followed, with its own token re-check. Two sequential awaits, two chances for a
    // race, and a gate that skipped the client scan entirely on any response shape that
    // didn't trip that one condition; the live page kept saying "No matches" regardless,
    // the exact contributing bug never pinned down with certainty.
    // Rather than patch one more edge case onto a fragile gate, the gate is gone: both
    // requests run together (one await, one token check), and the client-side agent scan is
    // UNCONDITIONAL once the graph is loaded, deduped against whatever the server found
    // rather than only stepping in when the server came back empty.
    const [searchResult, space] = await Promise.all([
      fetch('/search?q=' + encodeURIComponent(q) + '&limit=8').then(r => r.json()).catch(() => null),
      window.OsirisSpace ? Promise.resolve(window.OsirisSpace) : (window.__spaceReady || Promise.resolve(null)),
    ]);
    if (myToken !== OMNI_SEARCH_TOKEN) return; // a newer keystroke already superseded this
    const hits = searchResult
      ? (Array.isArray(searchResult.hits) ? searchResult.hits : (Array.isArray(searchResult) ? searchResult : []))
      : [];
    // THE LEGIBILITY PASS: ONE search. The graph's own in-canvas "Find a node" box is
    // gone, this omnibox drives it directly. One gesture: a Graph hit always focuses now,
    // click or Enter, matching the canvas's own single-click-is-focus (select-vs-focus is
    // retired outright).
    const seenIds = new Set(hits.filter(h => h && h.id).map(h => h.id));
    const graphHits = hits.filter(h => h && h.id).map(h => ({
      // THE NAME, NEVER THE SLUG: /search's own display_label has no SoftwareProject-
      // specific rule the way graph_stream.py's _short_label does for the space canvas,
      // so a repo hit here reads its raw canonical. Osiris.objectDisplayLabel strips the
      // repo: scheme the same way every other palette/table surface now does.
      label: Osiris.objectDisplayLabel(h) || h.name || h.canonical || h.id,
      hint: h.type || '', cat: 'Graph',
      run: () => { switchSurface('browse'); focus(h.id); },
    }));
    let agentHits = [];
    if (space && space.idToNode) {
      // Read the label the same fallback-safe way space.js's own pickLabels/labelTextFor
      // do (nd.label, else
      // `${type} ${id.slice(0,8)}`), so the scan always has real text to search; skip any
      // id the server already returned so the same agent never appears twice.
      agentHits = space.idToNode
        .filter(n => n.type === 'Agent' && !seenIds.has(n.id))
        .map(n => ({ n, text: n.label || `${n.type} ${n.id.slice(0, 8)}` }))
        .filter(({ text }) => text.toLowerCase().includes(ql))
        .slice(0, 8)
        .map(({ n, text }) => ({
          label: text, hint: 'Agent', cat: 'Graph',
          run: () => { switchSurface('browse'); focus(n.id); },
        }));
    }
    OMNI_ITEMS = toolHits.concat(compHits, graphHits, agentHits).slice(0, 16);
    OMNI_SEL = Math.min(OMNI_SEL, OMNI_ITEMS.length - 1);
    renderOmniList(q);
  }, 200);
}
function renderOmniList(q) { const list = $('omni-list'); if (!list) return; if (!OMNI_ITEMS.length) { list.innerHTML = '<div class="dd-empty">No matches for "' + esc(q) + '".</div>'; return; } let html = '', lastCat = null; OMNI_ITEMS.forEach((c, i) => { const cat = c.cat || 'Tools'; if (cat !== lastCat) { html += '<div class="omni-cat">' + esc(cat) + '</div>'; lastCat = cat; } html += '<div class="omni-row' + (i === OMNI_SEL ? ' sel' : '') + '" data-i="' + i + '" onclick="execOmniItem(' + i + ')"><span class="omni-label">' + esc(c.label) + '</span>' + (c.hint ? '<span class="omni-hint">' + esc(c.hint) + '</span>' : '') + '</div>'; }); list.innerHTML = html; list.querySelectorAll('[data-i]').forEach(el => el.onmouseenter = () => { OMNI_SEL = +el.dataset.i; paintOmniSel(); }); paintOmniSel(); }
function paintOmniSel() { document.querySelectorAll('#omni-list .omni-row').forEach(el => el.classList.toggle('sel', +el.dataset.i === OMNI_SEL)); const sel = document.querySelector('#omni-list .sel'); if (sel) sel.scrollIntoView({ block: 'nearest' }); }
function omniKey(e) { const dd = $('omni-dropdown'), isOpen = dd && dd.style.display === 'flex'; if (e.key === 'ArrowDown') { e.preventDefault(); if (!isOpen) { runOmniSearch(e.target.value); return; } OMNI_SEL = Math.min(OMNI_SEL + 1, OMNI_ITEMS.length - 1); paintOmniSel(); } else if (e.key === 'ArrowUp') { e.preventDefault(); if (!isOpen) return; OMNI_SEL = Math.max(OMNI_SEL - 1, 0); paintOmniSel(); } else if (e.key === 'Enter') { if (isOpen && OMNI_ITEMS[OMNI_SEL]) { e.preventDefault(); execOmniItem(OMNI_SEL); } } else if (e.key === 'Escape') { e.preventDefault(); closeAllDropdowns(); } }
function execOmniItem(idx) { const item = OMNI_ITEMS[idx]; if (!item) return; closeAllDropdowns(); item.run(); }
function openPalette() { $('search').focus(); $('global-search-box').classList.add('expanded'); runOmniSearch($('search').value || ' '); }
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
Osiris.loadSchema().then(async function() {
  await Promise.all([loadProjects(), loadObjectSet(), loadCompositions()]);
  if (!ACTIVE_SURFACE) switchSurface(firstSurface()); // Home is already up, see home.js
  loadPanes(); wireGrips(); watchConsole();
  homeStart();
});
