/* Where the console can be: three places, Agents, Messages and Map, and two pages that open over them and close
 * again, Backups and Settings. Everything the console used to be able to open by name (Home, Work,
 * Messages, Conversations) still leads somewhere, so an old bookmark, a stored page or an old link
 * keeps working: surfaceTarget() turns any name into a place. Pure, so it can be tried under node. */
/* The five signs of the pages, drawn as one hand: a 24 px box, one stroke, no fill, the colour of the text. Every place that shows a
 * page's sign (the rail, the foot, the search list) takes it from here. */
const SURFACE_SIGNS = {
  agents: '<circle cx="9" cy="8" r="3.2"/><path d="M3 19c0-3.4 2.7-6 6-6s6 2.6 6 6"/><circle cx="17" cy="9" r="2.4"/><path d="M17.5 13.2c2.2.4 3.8 2.3 3.8 4.8"/>',
  messages: '<path d="M4 5h16v11H10l-4.5 3.5V16H4z"/>',
  map: '<path d="M3 6l6-2 6 2 6-2v14l-6 2-6-2-6 2z"/><path d="M9 4v14M15 6v14"/>',
  backups: '<ellipse cx="12" cy="6" rx="7" ry="2.8"/><path d="M5 6v6c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8V6"/><path d="M5 12v6c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8v-6"/>',
  settings: '<path d="M4 7h9M17 7h3M4 12h3M11 12h9M4 17h11M19 17h1"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="17" r="2"/>'
};
function surfaceSign(key, size) {
  var d = SURFACE_SIGNS[key === 'conversations' ? 'agents' : key === 'browse' ? 'map' : key]; if (!d) return '';
  return '<svg class="sign" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="' + (size || 20) + '" height="' + (size || 20) + '" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' + d + '</svg>';
}
const SURFACE_PAGES = [['conversations', 'Agents', 'agents'], ['messages', 'Messages', 'messages'], ['browse', 'Map', 'map']];
const SURFACE_OVERLAYS = [['backups', 'Backups', 'backups'], ['settings', 'Settings', 'settings']];

// {page, details} a page, with Details on Global's Needs you or Mail filter when `details` is set;
// {overlay} a page that opens over the one in view; null for a name that is not a place at all.
function surfaceTarget(key) {
  switch (key) {
    case 'conversations': return { page: 'conversations', details: null };
    case 'browse': return { page: 'browse', details: null };
    case 'home': case 'work': return { page: 'conversations', details: 'needs' };
    case 'messages': return { page: 'conversations', place: 'messages' };   // a place of its own that stands in the Agents shell: its list is the talks
    case 'backups': case 'settings': return { overlay: key };
    default: return null;
  }
}
function surfaceLabel(key) {
  var all = SURFACE_PAGES.concat(SURFACE_OVERLAYS), hit = all.filter(function(s) { return s[0] === key; })[0];
  return hit ? hit[1] : key.charAt(0).toUpperCase() + key.slice(1);
}
// Where to start: an address that names what is open goes to Agents; a reload stays put (a page
// that opened over another is not remembered); a link into the graph opens the Map; else Agents.
function surfaceFirst(stored, search, hash) {
  var q = new URLSearchParams(search || '');
  if (q.get('page') === 'map') return 'browse';   // the Map's own address
  if (q.get('page') === 'messages') return 'messages';   // and the Messages place's
  if (q.get('open')) return 'conversations';
  var t = surfaceTarget(stored);
  if (t && t.page) return stored;
  return hash && hash.length > 1 ? 'browse' : 'conversations';
}
if (typeof module !== 'undefined' && module.exports) module.exports = { SURFACE_SIGNS, surfaceSign, SURFACE_PAGES, SURFACE_OVERLAYS, surfaceTarget, surfaceLabel, surfaceFirst };
