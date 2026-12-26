/* Lineage: the filter for the details view, in the agent scope only. It takes what
 * GET /agents/lineage answered and gives back the rows, the lower part for one row, and what
 * to say about earlier or further pages. Pure: it draws nothing itself and calls only what it is
 * handed, so the details component can place it as one more filter beside the others.
 *
 *   lineageRows(read)            -> rows in the shape the other filters use
 *   lineageLower(row, read, now) -> the lower part (html) for the open row
 *   lineageFoot(read)            -> the line under the list (earlier generations, more pages)
 *   lineagePath(ref, before)     -> the path to read, newest first, paged
 *   lineageNumber(generation)    -> the words for the number in a header or a list
 *   lineageFilterFor(scope)      -> the filter entry, or null outside the agent scope
 */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
}
const LINEAGE_FILTER = ['lineage', 'Lineage'];

// the Lineage filter stands in the agent scope only
function lineageFilterFor(scope) { return scope && scope.kind === 'agent' ? LINEAGE_FILTER : null; }

function lineagePath(ref, before) {
  return '/agents/lineage?ref=' + encodeURIComponent(ref) + '&limit=20' + (before ? '&before=' + encodeURIComponent(before) : '');
}

// Plain digits. A number resting on an offset says so, in the same breath.
function lineageNumber(g) {
  if (!g || !g.number) return '';
  return 'Generation ' + g.number + (g.rests_on_offset ? ' (counted from a known starting point)' : '');
}

function lineageWhen(iso) {
  if (!iso) return '';
  var d = new Date(iso);
  return isNaN(d.getTime()) ? '' : d.toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
}

function lineageRows(read) {
  return ((read && read.rows) || []).map(function(r) {
    var why = r.began && r.began !== 'not recorded' ? r.began : '';
    return { key: 'l:' + r.number, kind: 'lineage', rank: 0, mark: r.holds_now ? '●' : '·',
      title: 'Generation ' + r.number + (why ? ', ' + why : '') + (r.holds_now ? ', now' : ''),
      who: '', project: '', at: r.since, raw: r };
  });
}

function lineageFoot(read) {
  if (!read) return '';
  var out = [];
  if (read.earlier) out.push('<p class="home-quiet">' + homeText(read.earlier.words) + '.</p>');
  if (read.more) out.push('<button type="button" class="home-act" data-auto-more data-lineage-more="' + homeText(read.next_before) + '">Reading older generations…</button>');
  if (read.rests_on_offset && !read.earlier) out.push('<p class="home-quiet">These numbers count from a known starting point.</p>');
  return out.join('');
}

function lineageLower(row, read, now) {
  if (!row || !row.raw) return '<p class="home-quiet">Choose a generation to see its whole story.</p>';
  var r = row.raw, bits = [];
  bits.push('<h3 class="det-h">' + homeText(row.title) + '</h3>');
  var line = function(k, v) { return v ? '<p><strong>' + k + '</strong> ' + homeText(v) + '</p>' : ''; };
  var from = lineageWhen(r.since), to = r.holds_now ? 'now' : lineageWhen(r.until);
  bits.push(line('Held the seat', from ? 'from ' + from + (to ? ' to ' + to : '') + (r.until || r.holds_now ? '' : ', end not recorded') : 'time not recorded'));
  bits.push(line('Began because', r.began === 'not recorded' ? 'The reason was not recorded.' : r.began));
  bits.push(line('Ended because', r.holds_now ? 'It has not ended.' : r.ended ? r.ended : 'The reason was not recorded.'));
  bits.push(line('Model', r.model || 'Not recorded.'));
  bits.push(line('Harness', r.harness || 'Not recorded.'));
  bits.push(line('Wrote anything', r.wrote_anything ? 'Yes.' : 'No, it left nothing behind.'));
  if (r.held_twice) bits.push(line('Held the seat twice', 'Counted once, it is the same mind.'));
  bits.push(r.handoff ? '<h4 class="det-h">The note it left</h4><p>' + homeText(r.handoff) + '</p>' : line('The note it left', 'None.'));
  if (read && read.rests_on_offset) bits.push('<p class="home-quiet">This number counts ' + homeText(read.offset) + ' earlier generations that have no record here.</p>');
  return bits.join('');
}

if (typeof module !== 'undefined' && module.exports) module.exports = { LINEAGE_FILTER, lineageFilterFor, lineagePath, lineageNumber, lineageRows, lineageFoot, lineageLower, lineageWhen };
