/* Where the console can be: two pages, Agents and Map, and two pages that open over them and close
 * again, Backups and Settings. Everything the console used to be able to open by name (Home, Work,
 * Messages, Conversations) still leads somewhere, so an old bookmark, a stored page or an old link
 * keeps working: surfaceTarget() turns any name into a place. Pure, so it can be tried under node. */
const SURFACE_PAGES = [['conversations', 'Agents', '\u25B6'], ['browse', 'Map', '\u25A4']];
const SURFACE_OVERLAYS = [['backups', 'Backups', '\u26C1'], ['settings', 'Settings', '\u2699']];

// {page, details} a page, with Details on Global's Needs you or Mail filter when `details` is set;
// {overlay} a page that opens over the one in view; null for a name that is not a place at all.
function surfaceTarget(key) {
  switch (key) {
    case 'conversations': return { page: 'conversations', details: null };
    case 'browse': return { page: 'browse', details: null };
    case 'home': case 'work': return { page: 'conversations', details: 'needs' };
    case 'messages': return { page: 'conversations', details: 'mail' };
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
  if (q.get('open')) return 'conversations';
  var t = surfaceTarget(stored);
  if (t && t.page) return stored;
  return hash && hash.length > 1 ? 'browse' : 'conversations';
}
if (typeof module !== 'undefined' && module.exports) module.exports = { SURFACE_PAGES, SURFACE_OVERLAYS, surfaceTarget, surfaceLabel, surfaceFirst };
