/* A question an agent asked through its program's own question tool: every question with its choices as rows, a line for
 * one's own words, and one press that sends the answers to all of them. A plan handed in for a word is the same card with
 * the plan in it. Nothing is chosen beforehand and nothing goes without the press. What is picked is kept in memory only.
 * Answered, it is one quiet line for each question. asked.py says what the shapes are. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homePost, homeAgo } = require('./home.js');
  var talkClock = function(at) { return new Date(at).toISOString().slice(11, 16); };
}
var ASK = { by: {}, order: [] };
function askState(id) {
  if (!ASK.by[id]) { ASK.by[id] = { pick: {}, own: {}, v: 0 }; ASK.order.push(id); if (ASK.order.length > 40) delete ASK.by[ASK.order.shift()]; }
  return ASK.by[id];
}
function askOf(it) { var v = it && it.tool && it.tool.view; return v && v.ask || null; }
// Open: no answer has come, and nobody has said or done anything after it.
function askOpen(it) {
  if (!it.tool || it.tool.ok != null) return false;
  var all = typeof TALK !== 'undefined' && TALK.items || [], n = all.indexOf(it);
  return n < 0 || !all.slice(n + 1).some(function(x) { return x.who === 'you' || x.who === 'agent' || x.who === 'tool'; });
}
function askSig(it) { return askOpen(it) ? 'o' : 'c'; }   // the card fills its own place (askFill), so a repaint of the chat never touches what is being written
// The answers as they would go: {question: value, or values} for all that are answered
function askAnswers(ask, st) {
  var out = {};
  (ask.questions || []).forEach(function(q, n) {
    var own = String(st.own[n] || '').trim(), got = (st.pick[n] || []).filter(function(k) { return k !== 'own'; }).map(function(k) { return q.options[k].value; });
    if ((st.pick[n] || []).indexOf('own') >= 0) { if (!own) return; got.push(own); }
    if (got.length) out[q.question] = q.many ? got : got[0];
  });
  return out;
}
function askFootWords(ask, st) {
  var all = ask.questions.length, got = Object.keys(askAnswers(ask, st)).length;
  return got === all ? '' : all === 1 ? 'Choose one, or write your own.' : got + ' of ' + all + ' answered';
}
function askOptionHtml(id, q, n, k, st) {
  var own = k === 'own', o = own ? null : q.options[k], on = (st.pick[n] || []).indexOf(k) >= 0, kind = q.many ? 'checkbox' : 'radio';
  return '<label class="ask-o' + (on ? ' on' : '') + '"><input type="' + kind + '" name="ask-' + homeText(id) + '-' + n + '" data-ask="' + homeText(id) + '" data-q="' + n + '" data-k="' + k + '"' + (on ? ' checked' : '') + '>' +
    '<span class="ask-w"><span class="ask-l">' + (own ? 'Something else' : homeText(o.label)) + (!own && o.recommended ? ' <em>Recommended</em>' : '') + '</span>' +
    (own ? '<input type="text" class="ask-own" data-ask-own="' + homeText(id) + '" data-q="' + n + '" value="' + homeText(st.own[n] || '') + '" placeholder="In your own words" aria-label="In your own words: ' + homeText(q.question) + '">'
      : (o.description ? '<span class="ask-d">' + homeText(o.description) + '</span>' : '') + (o.preview ? '<pre class="ask-p">' + homeText(o.preview) + '</pre>' : '')) + '</span></label>';
}
function askQuestionHtml(id, q, n, st) {
  var ks = q.options.map(function(o, k) { return k; }).concat(['own']);
  return '<fieldset class="ask-q"><legend>' + (q.title ? '<b>' + homeText(q.title) + '</b>' : '') + '<span>' + homeText(q.question) + '</span>' + (q.many && !q.unsure ? '<small>Choose as many as fit.</small>' : '') + '</legend>' +
    ks.map(function(k) { return askOptionHtml(id, q, n, k, st); }).join('') + '</fieldset>';
}
function askFootHtml(id, ask, st) {
  var way = askWay(id), isPlan = ask.plan != null;
  var said = st.said ? '<span class="home-result ' + (st.said.ok ? 'ok' : 'bad') + '" role="' + (st.said.ok ? 'status' : 'alert') + '">' + homeText(st.said.detail) + '</span>' : '', off = st.busy || st.sent;
  if (isPlan && way && way.way === 'terminal') return '<div class="ask-foot"><span class="ask-left">This session was not started by Osiris, so the word on its plan can only be given in a terminal.</span><button type="button" class="home-act" data-copy="' + homeText(way.command || '') + '" onclick="homeCopy(this)">Copy the command</button></div>';
  if (isPlan) {
    var other = String(st.own.plan || '').trim();
    return '<div class="ask-foot"><button type="button" class="home-act ask-send" data-ask-plan="go" data-id="' + homeText(id) + '"' + (off ? ' disabled' : '') + '>Go ahead</button><input type="text" class="ask-own" data-ask-own="' + homeText(id) + '" data-q="plan" value="' + homeText(st.own.plan || '') + '" placeholder="What should be different" aria-label="What should be different">' +
      '<button type="button" class="home-act" data-ask-plan="change" data-id="' + homeText(id) + '"' + (off || !other ? ' disabled' : '') + '>Change it</button>' + said + '</div>';
  }
  var open = askFootWords(ask, st);
  return '<div class="ask-foot"><button type="button" class="home-act ask-send" data-ask-send="' + homeText(id) + '"' + (open || off ? ' disabled' : '') + '>' + (st.busy ? 'Sending\u2026' : ask.questions.length > 1 ? 'Send the answers' : 'Send the answer') + '</button>' + (open ? '<span class="ask-left">' + open + '</span>' : way && way.way === 'text' && ask.questions.length > 1 && !st.said ? '<span class="ask-left">This session takes them as one text with all ' + ask.questions.length + ' answers.</span>' : '') + said + '</div>';
}
function askCardHtml(id, ask) {
  var st = askState(id);
  return '<div class="ask-card" data-ask-card="' + homeText(id) + '">' + (ask.plan != null ? '<div class="ask-plan">' + (typeof talkMarkdown === 'function' ? talkMarkdown(ask.plan) : homeText(ask.plan)) + '</div>' : ask.questions.map(function(q, n) { return askQuestionHtml(id, q, n, st); }).join('')) + askFootHtml(id, ask, st) + '</div>';
}
// One quiet line for each question, with what was answered
// Answers that went as one text stand in the record at the first question: each is given back to its own (asked.py writes that form)
function askApart(ask, answered) {
  var qs = ask.questions || [], first = qs.length > 1 && answered && answered[qs[0].question]; if (!first || Object.keys(answered).length > 1) return answered;
  var marks = qs.map(function(q, n) { return (n + 1) + '. ' + q.question + '\n   '; }), at = marks.map(function(m) { return first.indexOf(m); });
  if (at[0] !== 0 || at.some(function(a, n) { return a < 0 || (n && a <= at[n - 1]); })) return answered;
  var out = {}; qs.forEach(function(q, n) { out[q.question] = first.slice(at[n] + marks[n].length, n + 1 < qs.length ? at[n + 1] : undefined).trim(); });
  return out;
}
function askDoneHtml(it, ask) {
  var v = it.tool.view, given = askApart(ask, v.answered), line = function(q, a, none) { return '<p class="ask-a" title="' + homeText(q) + '"><span>' + homeText(q) + '</span><b' + (none ? ' class="none"' : '') + '>' + homeText(a) + '</b></p>'; };
  var none = v.refused ? 'Never put to you: the program refused its form' : it.tool.ok == null ? 'Not answered' : it.tool.ok ? 'Answered' : 'Called off';
  if (ask.plan != null) return line(((v.approved || ask.plan).split('\n').find(function(l) { return l.trim(); }) || 'A plan').replace(/^#+\s*/, ''), it.tool.ok ? 'Go ahead' : it.tool.ok == null ? none : 'Not like this', !it.tool.ok);
  return ask.questions.map(function(q) {
    var a = given && given[q.question]; return line(q.question, a ? a.replace(/\s*\(recommended\)/ig, '') : none, !a);
  }).join('');
}
function askHtml(it, name, now) {
  var ask = askOf(it); if (!ask) return '';
  var open = askOpen(it) && ask.plan == null;   // an open plan stands at the foot, from what is really handed in: the record can hold the version before
  if (ask.plan != null && askOpen(it)) return '<span hidden></span>';
  var many = ask.questions && ask.questions.length > 1;
  // an open one says the time alone: words that change by the minute would draw the card anew while somebody writes in it
  var when = '<span class="talk-when" title="' + homeText(new Date(it.at).toLocaleString()) + '">' + homeText(talkClock(it.at)) + (open ? '' : ' \u00B7 ' + homeText(homeAgo(it.at, now))) + '</span>';
  var what = open ? (many ? 'Questions for you' : 'Question for you') : ask.plan != null ? 'handed in a plan' : 'asked';
  return '<article class="talk-turn agent question' + (open ? '' : ' answered') + '" data-item="' + homeText(it.id) + '"><header>' + homeText(name) + ' <span class="rm-word' + (open ? ' ask' : '') + '">' + what + '</span> ' + when + '</header>' + (open ? askSlotHtml(ask.key) : askDoneHtml(it, ask)) + '</article>';
}
// ── On the page ─────────────────────────────────────────────────────────────
// Which question an agent waits on, and by which way its answer goes: asked afresh whenever a card is opened, never kept as open
function askWay(id) { return Object.keys(ASK.wait || {}).map(function(j) { return ASK.wait[j]; }).find(function(w) { return w && w.id === id; }) || null; }
function askWaits(job) { return (ASK.wait || {})[job] || null; }
async function askFetch(job, then) {
  if (!job || (ASK.busy = ASK.busy || {})[job]) return; ASK.busy[job] = 1;
  try { var r = await fetch('/sessions/' + encodeURIComponent(job) + '/question'), d = r.ok ? await r.json() : null; if (d) { (ASK.wait = ASK.wait || {})[job] = d.waiting || null; if (d.waiting) askDraw(d.waiting.id); if (then) then(d.waiting || null); } } catch (e) { /* the card says it when the answer is sent */ }
  delete ASK.busy[job];
}
async function askSend(id, job, plan) {
  var st = askState(id), ask = askShapeOf(id); if (!ask || !job || st.busy || st.sent) return;
  st.busy = true; st.said = null; askDraw(id);
  var out = await homePost('/sessions/' + encodeURIComponent(job) + '/question', ask.plan != null ? { id: id, plan: plan } : { id: id, answers: askAnswers(ask, st) });
  st.busy = false; st.sent = !!(out.ok || out.sent); st.said = { ok: !!out.ok, detail: out.detail || 'It could not be sent.' }; askDraw(id);
  if (out.ok) {
    // the quiet lines at once, without waiting for the record's own
    var it = askItem(id), given = {}; if (it && ask.plan == null) { var all = askAnswers(ask, st); Object.keys(all).forEach(function(q) { given[q] = [].concat(all[q]).join(', '); }); TALK.items = TALK.items.map(function(x) { return x !== it ? x : Object.assign({}, x, { tool: Object.assign({}, x.tool, { ok: true, view: Object.assign({}, x.tool.view, { answered: given }) }) }); }); }
    (ASK.wait = ASK.wait || {})[job] = null; if (typeof talkPaint === 'function') talkPaint(); if (typeof crewTick === 'function') crewTick(); }
}
function askJobOf(id) { var j = Object.keys(ASK.wait || {}).find(function(k) { return ASK.wait[k] && ASK.wait[k].id === id; }); return j || (typeof TALK !== 'undefined' && !TALK.sub && askItem(id) ? TALK.job : null); }
// The card in For you: the same card, or '' where this agent asks nothing with choices
function askForYouHtml(job) {
  var w = askWaits(job); if (w === null && !(ASK.wait && job in ASK.wait)) askFetch(job, function(x) { if (x && typeof detPaint === 'function') detPaint(true); });
  return w ? askSlotHtml(w.id) : '';
}
// What is typed in the box while a question waits is the answer to it, as its program takes it: said there, never found out later
function askBoxWords(name, job) {
  var w = askWaits(job), it = (TALK.items || []).slice().reverse().find(function(x) { return askOf(x) && askOpen(x); }), ask = w ? w.ask : it && askOf(it), n = ask && ask.questions ? ask.questions.length : 1;
  if (ask && ask.plan != null) return name + ' waits for your word on its plan. What you type here is read only after that.';
  return 'What you type here answers ' + name + '\u2019s question' + (n > 1 ? ', as one text for all ' + n + '. The card above asks them one by one' : '') + '.';
}
function askBoxAnswers(job) { var w = askWaits(job); return !(w && w.ask.plan != null); }
function askSlotHtml(key) { return '<div class="ask-slot" data-ask-slot="' + homeText(key) + '"></div>'; }
function askItem(key) { return !key || typeof TALK === 'undefined' ? null : (TALK.items || []).slice().reverse().find(function(x) { var a = askOf(x); return a && a.key === key && askOpen(x); }) || null; }
// Places without their card yet get it: called where the chat has just been drawn, and for every other page as it changes
function askFill(root) {
  (root || document).querySelectorAll('[data-ask-slot]').forEach(function(slot) {
    if (slot.firstChild) return; var key = slot.getAttribute('data-ask-slot'), ask = askShapeOf(key); if (ask) slot.innerHTML = askCardHtml(key, ask);
  });
}
// The program may write a question down only once it is answered: until then it stands at the foot of the chat, from what the agent
// waits on. Asked again every few seconds while it waits, so an answer given in a terminal takes the card away.
function askFootPart(talk, name) {
  var a = talk.about; if (!talk.job || talk.sub || !a) return '';
  var asks = talkAsksNow() ? 1 : 0; if (asks !== (talk.askBox || 0)) { talk.askBox = asks; setTimeout(talkPaintBox, 0); }   // the box says whose answer it takes
  if (a.state !== 'waiting') return '';
  var w = askWaits(talk.job), at = (ASK.at = ASK.at || {}), now = Date.now();
  if (!(now - (at[talk.job] || 0) < 4000)) { at[talk.job] = now; setTimeout(askFetch, 0, talk.job, function(x) { if ((x && x.id) !== (w && w.id) && typeof talkPaint === 'function') talkPaint(); }); }
  if (!w || askItem(w.id)) return '';
  return '<article class="talk-turn agent question"><header>' + homeText(name) + ' <span class="rm-word ask">' + (w.ask.plan != null ? 'Plan for you' : w.ask.questions.length > 1 ? 'Questions for you' : 'Question for you') + '</span></header>' + askSlotHtml(w.id) + '</article>';
}
function askShapeOf(id) { var w = askWay(id), it = askItem(id); if (!it && w) return w.ask; return it ? askOf(it) : null; }
// The card alone is drawn anew, and the press keeps its place
function askDraw(id) {
  var ask = askShapeOf(id); askState(id).v++;
  document.querySelectorAll('[data-ask-card]').forEach(function(card) {
    if (card.getAttribute('data-ask-card') !== id || !ask) return;
    var f = document.activeElement, mark = f && card.contains(f) ? ['data-ask', 'data-ask-own', 'data-ask-send', 'data-ask-plan'].filter(function(k) { return f.hasAttribute(k); })[0] : null, q = f && f.getAttribute('data-q'), k = f && f.getAttribute('data-k'), at = mark === 'data-ask-own' ? f.selectionStart : null;
    card.outerHTML = askCardHtml(id, ask);
    if (!mark) return;
    var again = [].slice.call(document.querySelectorAll('[' + mark + ']')).find(function(e) { return e.closest('[data-ask-card]').getAttribute('data-ask-card') === id && e.getAttribute('data-q') === q && e.getAttribute('data-k') === k; });
    if (again) { again.focus({ preventScroll: true }); if (at != null) again.setSelectionRange(at, at); }
  });
}
function askPick(id, n, k, on, many) {
  var st = askState(id), had = st.pick[n] || [];
  st.pick[n] = many ? (on ? had.filter(function(x) { return x !== k; }).concat([k]).sort(function(a, b) { return a === 'own' ? 1 : b === 'own' ? -1 : a - b; }) : had.filter(function(x) { return x !== k; })) : [k];
}
if (typeof document !== 'undefined') {
  if (typeof MutationObserver === 'function') new MutationObserver(function() { if (document.querySelector('[data-ask-slot]:empty')) askFill(); }).observe(document.documentElement, { childList: true, subtree: true });
  document.addEventListener('click', function(e) {
    var t = e.target.closest && e.target.closest('[data-ask-send], [data-ask-plan], [data-ask-go]'); if (!t) return;
    if (t.hasAttribute('data-ask-go')) { var c = document.querySelector('.talk [data-ask-card]'); if (c) { c.closest('article').scrollIntoView({ block: 'start' }); var f = c.querySelector('input'); if (f) f.focus({ preventScroll: true }); } return; }
    var id = t.getAttribute('data-ask-send') || t.getAttribute('data-id');
    askSend(id, askJobOf(id), t.getAttribute('data-ask-plan') === 'change' ? askState(id).own.plan : '');
  });
  document.addEventListener('change', function(e) {
    var t = e.target; if (!t.hasAttribute || !t.hasAttribute('data-ask')) return;
    var k = t.getAttribute('data-k'), id = t.getAttribute('data-ask');
    askPick(id, t.getAttribute('data-q'), k === 'own' ? k : Number(k), t.checked, t.type === 'checkbox'); askDraw(id);
    if (k === 'own' && t.checked) { var own = document.querySelector('[data-ask-card="' + CSS.escape(id) + '"] [data-ask-own][data-q="' + t.getAttribute('data-q') + '"]'); if (own) own.focus({ preventScroll: true }); }
  });
  // Words of one's own choose their row by being written; only what the words change is drawn
  document.addEventListener('input', function(e) {
    var t = e.target; if (!t.hasAttribute || !t.hasAttribute('data-ask-own')) return;
    var id = t.getAttribute('data-ask-own'), q = t.getAttribute('data-q'), st = askState(id), ask = askShapeOf(id); if (!ask) return;
    st.own[q] = t.value;
    if (q !== 'plan' && t.value.trim() && (st.pick[q] || []).indexOf('own') < 0) askPick(id, q, 'own', true, ask.questions[q].many);
    askDraw(id);
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { ASK, askHtml, askCardHtml, askDoneHtml, askAnswers, askOf, askOpen, askSig, askState, askFootWords, askApart, askFill, askFootPart, askForYouHtml, askWaits, askBoxWords, askPick };
