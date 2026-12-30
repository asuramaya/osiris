/* The operator's own messages in a conversation: where each stands, when it was sent and read, a line at the top that
 * keeps the last one readable while long work scrolls by, and the way from one to the next.
 * The server says when a message was sent and read (src/orchestrator/sent_midway.py): item.midway is there for one sent
 * while the agent worked: { waiting: true } not read yet, { read: time } read then, {} where the record does not say. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
}
// Words on their way: they stand in the conversation from the press of Enter on, and say how far they are. The box is empty
// meanwhile, and has them again if they could not be sent. The line of the record takes their place when it comes.
function ownHanding(talk) { return talk.handing != null && talk.handing === talk.turn; }
function ownHand(words) { TALK.pending = words; TALK.handing = TALK.turn; TALK.follow = true; talkPaint(); }
function ownHanded(ok) { if (!ownHanding(TALK)) return; TALK.handing = null; if (!ok) TALK.pending = null; talkPaint(); }
function ownPendingHtml(talk) {
  if (!talk.pending) return '';
  if (talk.waitCid && typeof outboxPaint === 'function') setTimeout(outboxPaint, 0);   // the same words are not also at the foot of the page
  var away = talk.waitCid && typeof OUTBOX_WORDS !== 'undefined' ? OUTBOX_WORDS[talk.waitWhy === 'condensing' ? 'condensing' : 'away'] : '';   // it waits in the outbox (outbox.js)
  return '<article class="talk-turn you waiting"><header>You <span class="talk-when">' + (away || (ownHanding(talk) ? 'sending…' : 'handed over, not read yet')) +
    '</span>' + (away ? ' <button type="button" class="ob-back" data-ob-back="' + homeText(talk.waitCid) + '">Take back</button>' : '') + '</header><div class="talk-plain">' + homeText(talk.pending) + '</div>' + (away && typeof outboxFind === 'function' && typeof outboxFilesHtml === 'function' ? outboxFilesHtml(outboxFind(talk.waitCid)) : '') + '</article>';
}
if (typeof document !== 'undefined') {
  // what waited in the outbox has gone out, or was taken back: the conversation says so
  document.addEventListener('osiris-outbox-sent', function(e) { var it = e.detail && e.detail.item; if (it && typeof TALK !== 'undefined' && TALK.waitCid === it.cid) { TALK.waitCid = null; talkPaint(); } });
  document.addEventListener('osiris-outbox-back', function(e) {
    var it = e.detail; if (!it || typeof TALK === 'undefined') return;
    var words = it.look != null ? it.look : it.text, mine = TALK.waitCid === it.cid;
    if (mine) { TALK.waitCid = null; TALK.pending = null; }
    // the words are the person's again, in the box of that agent's chat, whether or not that chat is open
    var key = mine && TALK.about ? TALK.about.id : (/^\/home\/send$|\/picture$/.test(it.path || '') ? it.session : '');
    if (key && TALK.drafts && words && String(TALK.drafts[key] || '').indexOf(words) < 0) { TALK.drafts[key] = words + (TALK.drafts[key] ? ' ' + TALK.drafts[key] : ''); if (typeof talkDraftsSave === 'function') talkDraftsSave(); }   // before or after the files' marks were put in the box
    if (mine) { talkPaint(); if (typeof talkPaintBox === 'function') talkPaintBox(true); }
  });
}
// In the order things happened; what waits to be read stands last, under the step that runs now.
function ownOrder(items) {
  var waits = function(i) { return !!(i.midway && i.midway.waiting); };
  return items.some(waits) ? items.filter(function(i) { return !waits(i); }).concat(items.filter(waits)) : items;
}
// More became known of a message sent in the middle of a turn. One that is not here yet goes to its time; when that is
// before everything that is loaded it comes with the earlier messages.
function ownMerge(out, i) {
  var at = out.findIndex(function(o) { return o.id === i.id; });
  if (i.gone) { if (at >= 0) out.splice(at, 1); return; }
  if (at >= 0) { out[at] = Object.assign({}, out[at], i); return; }
  if (!i.who) return;
  var next = out.findIndex(function(o) { return o.at && Date.parse(o.at) > Date.parse(i.at); });
  if (next > 0) out.splice(next, 0, i); else if (next < 0) out.push(i);
}
function ownClock(iso) { var d = new Date(iso); return isNaN(d) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); }
// The small line under a message: only what the record proves
function ownFate(it) {
  var m = it.midway; if (!m) return '';
  if (m.waiting && /^\/(compact|settle)\b/.test(String(it.text || '').trim())) return 'Runs between two turns';   // a command, not words to read
  return m.waiting ? 'Sent, not read yet' : m.read ? 'Sent while it was working · read at ' + ownClock(m.read) : '';
}
function ownFateHtml(it) { var f = ownFate(it); return f ? '<footer class="own-fate">' + homeText(f) + '</footer>' : ''; }
// One line of it, without the list of files under the words
function ownLine(it) {
  var got = typeof talkPasted === 'function' ? talkPasted(it.text) : { text: it.text || '', pics: [] };
  var line = String(got.text || '').split('\n').map(function(l) { return l.trim(); }).filter(Boolean)[0] || '';
  return line || (got.pics.length > 1 ? got.pics.length + ' files' : got.pics.length ? 'A file' : (it.images || []).length ? 'A picture' : '');
}
function ownTops(box) {   // the own messages that are drawn, and how far each stands below the top of the flow
  var top = box.getBoundingClientRect().top;
  return Array.from(box.querySelectorAll('.talk-turn.you[data-item]')).map(function(e) { var r = e.getBoundingClientRect(); return { id: e.dataset.item, top: r.top - top, bottom: r.bottom - top }; });
}
// The one before or after the place that is read now (a third down the page, where a jump puts a message).
// `from` is the message the last press went to, while the page has not been scrolled since: near the end two stand in view.
function ownNext(tops, dir, line, from) {
  var at = from == null ? -1 : tops.findIndex(function(t) { return t.id === from; });
  if (at >= 0) return tops[at + dir] || null;
  var side = tops.filter(function(t) { return dir < 0 ? t.top < line - 8 : t.top > line + 8; });
  return (dir < 0 ? side[side.length - 1] : side[0]) || null;
}
async function ownJump(dir) {
  var box = talkEl('talk-body'), turn = TALK.turn; if (!box || !TALK.job) return;
  var from = TALK.ownAt && TALK.ownAt.job === TALK.job && Math.abs(TALK.ownAt.top - box.scrollTop) < 2 ? TALK.ownAt.id : null;
  var find = function() { return ownNext(ownTops(box), dir, box.clientHeight / 3, from); }, to = find();
  for (var n = 0; n < 40 && !to && dir < 0 && TALK.older && turn === TALK.turn; n++) { await talkOlder(); from = null; to = find(); }
  if (turn !== TALK.turn) return;
  if (!to) { if (dir > 0) talkToEnd(); return; }
  await ownGo(to.id);
}
async function ownGo(id) {
  var box = talkEl('talk-body'), job = TALK.job; await talkGoTo(id);
  for (var n = 0; n < 60 && TALK.holding; n++) await new Promise(function(done) { setTimeout(done, 30); });   // until it stands
  if (box && job === TALK.job) TALK.ownAt = { job: job, id: id, top: box.scrollTop };
}
function ownShow() {
  if (TALK.ownFrame) return;
  TALK.ownFrame = requestAnimationFrame(function() { TALK.ownFrame = 0; ownPaint(); });
}
function ownPaint() {
  var bar = talkEl('own-bar'), jump = talkEl('own-jump'), box = talkEl('talk-body'); if (!bar || !jump || !box) return;
  var on = !!TALK.job && !TALK.sub && !TALK.project && !!box.clientHeight, tops = on ? ownTops(box) : [];
  var above = tops.filter(function(t) { return t.bottom < 4; }).pop(), it = above ? TALK.items.find(function(i) { return i.id === above.id; }) : on && !(tops[0] && tops[0].top < 0) ? ownFar(TALK) : null;
  jump.hidden = !tops.length && !(on && TALK.older);
  bar.hidden = !it;
  if (it) {
    var html = '<span class="own-when">' + homeText(TALK.ownGoing === it.id ? 'Reading back…' : 'You, ' + ownClock(it.at)) + '</span> <span class="own-words">' + homeText(ownLine(it)) + '</span>';
    if (bar.dataset.own !== it.id || TALK.ownHtml !== html) { bar.innerHTML = html; TALK.ownHtml = html; bar.dataset.own = it.id; }
  } else if (on && !above && TALK.older && !TALK.reading && TALK.items.length && !(tops[0] && tops[0].top < 0)) {
    // the message all this work belongs to is further back than what is loaded: the console is asked for it alone, once
    if (!TALK.ownLook || TALK.ownLook.turn !== TALK.turn) TALK.ownLook = { turn: TALK.turn, n: 0 };
    if (!TALK.ownLook.n && Date.now() >= (TALK.ownLook.wait || 0)) ownAsk(TALK.ownLook, TALK.job, TALK.turn);
  }
}
// The one that is known without what stands between: only while it is further up than what is loaded.
function ownFar(t) { return t.older && t.ownFar && parseInt(t.ownFar.id, 10) < Number(t.older) ? t.ownFar : null; }
async function ownAsk(look, job, turn) {
  look.n = 1;
  try {
    var res = await talkNet('/sessions/' + encodeURIComponent(job) + '/own?before=' + encodeURIComponent(TALK.older), { signal: TALK.reads.signal }), got = await res.json();
    if (!res.ok) throw new Error(String(res.status));
    if (turn === TALK.turn && got.own) { TALK.ownFar = got.own; ownShow(); }
  } catch (e) { look.n = 0; look.wait = Date.now() + 10000; }   // asked again when the page is next looked at
}
if (typeof document !== 'undefined') document.addEventListener('click', function(e) {
  var b = e.target.closest && e.target.closest('#own-bar, [data-own-jump]'); if (!b) return;
  if (b.id !== 'own-bar') { ownJump(Number(b.dataset.ownJump)); return; }
  var id = b.dataset.own, over = function() { TALK.ownGoing = null; ownShow(); };
  TALK.ownGoing = id; ownPaint(); ownGo(id).then(over, over);
});
if (typeof module !== 'undefined' && module.exports) module.exports = { ownFar, ownOrder, ownMerge, ownFate, ownLine, ownNext, ownHanding, ownPendingHtml };
