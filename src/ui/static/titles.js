/* The one title of a message, for every place that shows one line of it (the project page, the Messages list, the lines of
 * talk between agents): its first sentence, without who speaks and to whom. An address at the very front is taken off:
 * "Ada:", "Ada -> Bo:", "Ada to Bo:", "From Ada to Bo.", "To Bo:", "Ada here." (a name may carry a generation, "Ada-ii").
 * Only the title is cut; the opened text is left whole. With `names` (who is in the talk) a bare "Word:" is cut only when
 * the word is one of them, so a real first word such as "Note:" stays. Nothing left means the next sentence is the title. */
function lineTitle(text, names, max) {
  var limit = max || 140, N = '([A-Za-z][\\w]*?)(?:-(?:[ivxlcdm]+|\\d+))?', end = '[\\s]*[.,:]?\\s+', known = function(n) { return !names || names.some(function(x) { return String(x).toLowerCase() === String(n).toLowerCase(); }); };
  var t = String(text || '').replace(/^[-*#>\s]+/, '').replace(/\s+/g, ' ').trim(), all = t;
  var forms = [new RegExp('^from ' + N + ' to ' + N + '[.,:]\\s*', 'i'), new RegExp('^' + N + '\\s*(?:->|\u2192|\u2014>)\\s*' + N + '\\s*:\\s*', 'i'), new RegExp('^' + N + ' to ' + N + '\\s*:\\s*', 'i'),
    new RegExp('^from ' + N + '[.,:]\\s*', 'i'), new RegExp('^to ' + N + '\\s*:\\s*', 'i'), new RegExp('^' + N + ' here[.,:]\\s*', 'i'), new RegExp('^' + N + '\\s*:\\s*')];
  for (var pass = 0; pass < 3; pass++) {
    var was = t;
    for (var i = 0; i < forms.length; i++) { var m = forms[i].exec(t); if (m && (m[2] === undefined ? known(m[1]) : known(m[1]) && known(m[2]))) { t = t.slice(m[0].length); break; } }
    if (t === was) break;
  }
  t = t.replace(/^the operator asks:\s*/i, '');
  var cut = function(s) { var c = /^(.{12,}?[.?!])(\s|$)/.exec(s); var one = c ? c[1] : s; return one.length > limit ? one.slice(0, limit - 1).replace(/\s+\S*$/, '') + '\u2026' : one; };
  if (!t) { var rest = all.split(/(?<=[.?!])\s+/); return cut(rest[1] || all); }   // nothing left: the next sentence
  return cut(t);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { lineTitle };
