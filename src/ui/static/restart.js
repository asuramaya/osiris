/* After the computer restarted: one line in For you on Global. It says when the computer restarted and which agents were at
 * work before it (the server works it out from what Osiris already records: /home/restart), and offers to start them again.
 * Nothing starts by itself: Start them again (everyone not yet running), one agent's own Start, or Later is the person's click.
 * The server starts them one after another, and each agent says Starting, Running or why not. The line goes when all run or
 * when it is put off. */
const RS = { data: null, at: 0, loading: false, timer: 0 };

function rsEsc(s) { return typeof homeText === 'function' ? homeText(s) : String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
function rsClock(iso) { var d = new Date(iso); return isNaN(d) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false }); }
// "Starting" is the one word for an agent whose start has begun, here and in the list of agents
const RS_WORDS = { waiting: 'Waits its turn', starting: 'Starting', running: 'Running' };
function rsLeft(r) { return (r.agents || []).filter(function(a) { return a.state === 'down' || a.state === 'failed'; }); }
function rsAgentHtml(a, busy) {
  var said = RS_WORDS[a.state] || (a.state === 'failed' ? (a.detail || 'It could not be started.') : '');
  var act = a.state === 'down' || a.state === 'failed' ? '<button type="button" class="ov-word" data-rs="one" data-id="' + rsEsc(a.id) + '"' + (busy ? ' disabled' : '') + '>' + (a.state === 'failed' ? 'Try again' : 'Start') + '</button>' : '';
  return '<li class="rs-agent" data-state="' + rsEsc(a.state) + '"><b>' + rsEsc(a.name) + '</b> <span class="rs-said">' + rsEsc(said) + '</span> ' + act + '</li>';
}
function rsHtml() {
  var r = RS.data; if (!r || !(r.agents || []).length) return '';
  var n = r.agents.length, names = r.agents.map(function(a) { return a.name; }).join(', '), left = rsLeft(r);
  return '<article class="talk-turn agent question ov-msg rs-line" aria-label="The computer restarted"><header>Osiris <span class="talk-when">' + rsEsc(rsClock(r.restarted_at)) + '</span></header>' +
    '<p>The computer restarted at ' + rsEsc(rsClock(r.restarted_at)) + '. ' + n + (n === 1 ? ' agent was' : ' agents were') + ' at work before it: ' + rsEsc(names) + '.</p>' +
    '<ul class="rs-agents">' + r.agents.map(function(a) { return rsAgentHtml(a, !!r.busy); }).join('') + '</ul>' +
    '<div class="ov-acts">' + (left.length ? '<button type="button" class="ov-word" data-rs="all"' + (r.busy ? ' disabled' : '') + '>Start them again</button>' : '') +
    '<button type="button" class="ov-word" data-rs="later">Later</button></div></article>';
}
async function rsLoad() {
  if (RS.loading) return; RS.loading = true;
  try {
    var res = await fetch('/home/restart'), out = res.ok ? await res.json() : null;
    RS.data = out && out.restart ? out.restart : null; RS.at = Date.now();
  } catch (e) { /* the line is a nicety: without an answer there is none */ }
  RS.loading = false;
  clearTimeout(RS.timer);
  if (RS.data && RS.data.busy) RS.timer = setTimeout(rsLoad, 2000);     // while the starts run, each line is read again
  if (typeof overviewPaint === 'function') overviewPaint();
}
// asked again when the page of Global is drawn and the last answer is more than 20 seconds old
function rsEnsure() { if (!RS.loading && Date.now() - RS.at > 20000) rsLoad(); }
async function rsStart(ids) {
  if (!ids.length || !RS.data) return;
  var out = await homePost('/home/restart/start', { boot: RS.data.boot, sessions: ids });
  if (out && out.ok === false) return;
  RS.data.agents.forEach(function(a) { if (ids.indexOf(a.id) >= 0) a.state = 'waiting'; });
  RS.data.busy = true; if (typeof overviewPaint === 'function') overviewPaint();
  rsLoad();
}
async function rsLater() {
  if (!RS.data) return;
  await homePost('/home/restart/later', { boot: RS.data.boot });
  RS.data = null; if (typeof overviewPaint === 'function') overviewPaint();
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('[data-rs]'); if (!b || b.disabled) return;
    var what = b.dataset.rs;
    if (what === 'all') rsStart(rsLeft(RS.data || {}).map(function(a) { return a.id; }));
    else if (what === 'one') rsStart([b.dataset.id]);
    else if (what === 'later') rsLater();
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { RS, rsHtml, rsLeft, rsStart, rsLater, rsLoad, rsEnsure };
