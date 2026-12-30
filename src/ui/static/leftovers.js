/* Programs an agent started that still run though its session is over (GET /leftovers, orchestrator/leftovers.py). They stand in
 * the Running tab under a heading of their own, only when there are any. End asks first; the server looks everything up again
 * before it ends one.
 *
 *   leftRows(scope)   the rows for side.js, with their heading, or none
 *   leftHtml(row)     one of them
 *   leftSoon()        reads again when the last reading is half a minute old; side.js calls it when the tab is drawn */
const LEFT = { items: [], at: 0, reading: false, ask: '', busy: '', said: {}, every: 30000 };

function leftKey(x) { return x.pid + '.' + x.start; }
function leftRows(scope) {
  var sc = scope || {}, mine = LEFT.items.filter(function(x) { return sc.kind === 'project' ? x.project === sc.id : sc.kind === 'agent' ? String(x.agent).toLowerCase() === String(sc.name || '').toLowerCase() : true; });
  return mine.length ? [{ key: 'h:left', kind: 'left', head: true, title: 'Left over from sessions that are over', raw: {} }].concat(mine.map(function(x) { return { key: 'l:' + leftKey(x), kind: 'left', title: x.name, project: x.project, raw: x }; })) : [];
}
function leftSize(bytes) { var mb = bytes / 1048576; return mb >= 1000 ? (mb / 1024).toFixed(1) + ' GB' : Math.max(1, Math.round(mb)) + ' MB'; }
function leftHtml(r, now) {
  if (r.head) return '<li class="sd-sub"><span>' + homeText(r.title) + '</span></li>';
  var x = r.raw, key = leftKey(x), said = LEFT.said[key], more = x.others ? x.others + (x.others === 1 ? ' more program' : ' more programs') + ' under it' : '';
  var words = ['From ' + x.agent + (x.where ? ' in ' + x.where : ''), 'started ' + homeAgo(new Date(x.since * 1000).toISOString(), now), leftSize(x.memory), more].filter(Boolean).join(' \u00B7 ');
  return '<li class="sd-it sd-left"><div class="sd-open"><span class="sd-mid"><span class="sd-t">' + homeText(r.title) + '</span><small>' + homeText(words) + '</small></span>' +
    (LEFT.ask === key ? '' : '<button type="button" class="sd-act" data-left="ask" data-id="' + homeText(key) + '"' + (LEFT.busy === key ? ' disabled' : '') + '>' + (LEFT.busy === key ? 'Ending…' : 'End') + '</button>') + '</div>' +
    (LEFT.ask === key ? '<div class="home-confirm" role="group" aria-label="End this program"><p>End ' + homeText(r.title) + (x.others ? ' and what it started' : '') + '? ' + 'The session of ' + homeText(x.agent) + ' that started it is over. What it has not saved is lost.</p><button type="button" class="home-act" data-left="end" data-id="' + homeText(key) + '">End it</button> <button type="button" class="home-act" data-left="keep" data-id="' + homeText(key) + '">Keep it</button></div>' : '') +
    (said ? '<p class="home-quiet warn" role="status">' + homeText(said) + '</p>' : '') + '</li>';
}
function leftPaint() { if (typeof detPaint === 'function' && typeof DET !== 'undefined' && DET.scope) detPaint(); }
async function leftRead() {
  if (LEFT.reading) return; LEFT.reading = true; LEFT.at = Date.now();
  try {
    var got = (await netJson('/leftovers')).items || [], was = JSON.stringify(LEFT.items);
    if (LEFT.ask && !got.some(function(x) { return leftKey(x) === LEFT.ask; })) LEFT.ask = '';   // it ended by itself: nothing to ask any more
    LEFT.items = got; if (JSON.stringify(got) !== was) leftPaint();
  } catch (e) { /* the list stands without them */ } finally { LEFT.reading = false; }
}
function leftSoon() { if (Date.now() - LEFT.at > LEFT.every && !document.hidden) leftRead(); }
async function leftEnd(key) {
  var x = LEFT.items.find(function(i) { return leftKey(i) === key; }); if (!x || LEFT.busy) return;
  LEFT.busy = key; LEFT.ask = ''; delete LEFT.said[key]; leftPaint();
  var out = await homePost('/leftovers/end', { pid: x.pid, start: x.start });
  LEFT.busy = ''; if (out && out.ok) LEFT.items = LEFT.items.filter(function(i) { return leftKey(i) !== key; }); else LEFT.said = { [key]: (out && out.detail) || 'It was not ended.' };
  leftPaint();
}
function leftClick(e) {
  var b = e.target.closest && e.target.closest('[data-left]'); if (!b) return; var what = b.dataset.left, key = b.dataset.id;
  if (what === 'end') { leftEnd(key); return; }
  LEFT.ask = what === 'ask' ? key : ''; leftPaint();
  var next = document.querySelector('[data-left="' + (what === 'ask' ? 'keep' : 'ask') + '"][data-id="' + key + '"]'); if (next) next.focus({ preventScroll: true });
}
if (typeof document !== 'undefined') document.addEventListener('click', leftClick);
if (typeof module !== 'undefined' && module.exports) module.exports = { LEFT, leftRows, leftHtml, leftSize, leftKey };
