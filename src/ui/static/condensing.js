/* The words for a memory that is condensed: while it goes on (the line at the foot of the chat, the Status on the right side)
 * and afterwards (the line that stays in the conversation). The server says since when and who asked (orchestrator/condensing.py);
 * how the state looks in lists is agentmark.js. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
  var { markSvg } = require('./agentmark.js');
}
// who asked: Osiris (with how full it was, when it said so), the person, or nobody: it was full
function condensingWhy(c) {
  return c.by === 'osiris' ? 'Osiris asked for it' + (typeof c.at === 'number' ? ' at ' + c.at + '%' : '') + '.' : c.by === 'you' ? 'You asked for it.' : 'It does so by itself, it was full.';
}
function condensingNow(a) { return a && a.state === 'condensing' && a.condensing || null; }
function condensingClock(iso) { var d = new Date(iso); return isNaN(d) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); }
// The live line at the foot of the chat; '' when nothing is condensed
// Settling and condensing as one act (orchestrator/condense_act.py): while the program's own condensing has not begun, one line says
// where the act is (waiting for the turn to end, saving its hand-over, or that no hand-over came, with the choice).
function condenseActHtml(a) {
  var c = a && a.condense_act; if (!c || condensingNow(a)) return '';
  var job = homeText(a.id);
  return '<p class="talk-condensing" role="status" data-condense-act="' + homeText(c.phase) + '">' + markSvg('condensing') + '<span>' + homeText(c.line) + '</span>' +
    (c.phase === 'unsaved' ? ' <button type="button" class="home-act" data-condense="anyway" data-job="' + job + '">Condense anyway</button> <button type="button" class="home-act" data-condense="leave" data-job="' + job + '">Leave it</button>' : '') + '</p>';
}
function condensingLineHtml(a) {
  var c = condensingNow(a); if (!c) return condenseActHtml(a);
  return '<p class="talk-condensing" role="status">' + markSvg('condensing') + '<span>' + homeText('Its memory is being condensed since ' + condensingClock(c.since) + '. ' + condensingWhy(c)) + '</span></p>';
}
function condensedTook(ms) {
  var s = Math.round(ms / 1000); if (!(s >= 1)) return '';
  return ' It took ' + (s < 60 ? s + ' s' : Math.floor(s / 60) + ' min' + (s % 60 ? ' ' + s % 60 + ' s' : '')) + '.';
}
// What stays: when, who asked, how long it took, and what it held before and after in plain numbers
function condensedWords(it, name) {
  var c = it.condensed || {}, k = function(v) { return Math.round(v / 1000) + 'k'; };
  var why = c.by === 'osiris' ? condensingWhy(c) : c.by === 'you' ? 'You asked for it.' : 'It did so by itself, it was full.';
  return condensingClock(it.at) + ' ' + name + ' condensed its memory. ' + why + condensedTook(c.ms) +
    (typeof c.before === 'number' && typeof c.after === 'number' ? ' It held about ' + k(c.before) + ' tokens before and about ' + k(c.after) + ' after.' : '');
}
if (typeof module !== 'undefined' && module.exports) module.exports = { condensingNow, condensingWhy, condensingLineHtml, condenseActHtml, condensedWords };
