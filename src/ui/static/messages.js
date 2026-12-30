/* Messages on Global: a browser of every talk, in the wide middle, almost like a place for chat at work.
 *
 * At the left a narrow list: Everything (all talks in one stream), Projects (one talk for each project) and Direct (one for each
 * pair or group of people, never two for the same people), the newest first, each with its last line, its time and, for what you
 * have not read, a bold name and a number. Quiet ones (nothing said for 14 days) stand behind one line. A box to search and a choice
 * of one project. The chosen talk takes the rest as a chat: round initials, one head for what one person says within five
 * minutes, a day line, short messages whole, long ones as a title that opens, a small line for what an answer answers, one line
 * for what programs wrote. The one box at the foot of the page writes into the talk, and the line over it says who gets it.
 * The talks, the turns and the writing are the server's reading of the mail by people (talks.py, /talks): no store of its own.
 * The same view stands on the page of one project (its Messages button), with only the talks of that project. */
const MSGB = { on: false, talks: null, sel: 'all', q: '', proj: '', turns: {}, older: {}, stream: null, fold: {}, quiet: {}, open: {}, said: null, busy: false, reading: false, draft: {}, sig: {}, right: null };
const MSGB_QUIET_DAYS = 14, MSGB_RIGHT = 'osiris.messages.right', MSGB_SHORT = 280;

function msgsEsc(s) { return typeof homeText === 'function' ? homeText(s) : String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
// the page of one project shows the same view with only its talks; Global shows all
function msgsOn() { return MSGB.on && typeof TALK !== 'undefined' && TALK.project === '*'; }
function msgsScope() { return MSGB.place && MSGB.of ? (MSGB.of.kind === 'agent' ? 'a:' : 'p:') + MSGB.of.name : ''; }
function msgsNow() { return typeof netNow === 'function' ? netNow() : Date.now(); }
async function msgsLoadTalks() {
  try { var got = await netJson('/talks?limit=300' + (MSGB.notes ? '&notices=true' : '') + (MSGB.scope ? '&' + (MSGB.scope.charAt(0) === 'a' ? 'agent=' : 'project=') + encodeURIComponent(MSGB.scope.slice(2)) : '')); MSGB.talks = (got && got.items) || []; try { MSGB.unread = (await netJson('/messages')).waiting;   // the one number of the bar, the tab and this button
 } catch (x) { /* the sum of the talks stands */ } } catch (e) { MSGB.talks = MSGB.talks || []; MSGB.said = { ok: false, text: 'The talks could not be read.' }; }
}
// the talks are read once when Global's switch is drawn, so the number at the button is there before Messages is opened
function msgsPreload() { if (MSGB.talks || MSGB.loading) return; MSGB.loading = true; msgsLoadTalks().then(function() { MSGB.loading = false; MSGB.barred = true; if (typeof gmBar === 'function') gmBar(); }); }
// what waits for you in the talks: a number at the Messages button, where the side's own Messages tab stood
function msgsUnread() { return MSGB.unread == null ? (MSGB.talks || []).reduce(function(n, c) { return n + Number(c.unread_for_you || 0); }, 0) : MSGB.unread; }
function msgsLast(c) { return String((c.last || {}).at || ''); }
function msgsQuiet(c, now) { var at = Date.parse(msgsLast(c)); return !(c.unread_for_you > 0) && (isNaN(at) || (now || msgsNow()) - at > MSGB_QUIET_DAYS * 864e5); }
// a talk is a channel (a project) or a direct one (a pair or a group); what programs wrote is kept apart
function msgsSplit(talks) {
  var out = { projects: [], direct: [], notices: [] };
  (talks || []).forEach(function(c) { if (c.kind === 'notices') out.notices.push(c); else if (c.kind === 'project') out.projects.push(c); else out.direct.push(c); });
  [out.projects, out.direct, out.notices].forEach(function(l) { l.sort(function(a, b) { return msgsLast(b).localeCompare(msgsLast(a)); }); });
  return out;
}
function msgsProjects(talks) { var s = {}; (talks || []).forEach(function(c) { if (c.project) s[c.project] = 1; }); return Object.keys(s).sort(); }
function msgsTitle(c) { return c.title || (typeof convoTitle === 'function' ? convoTitle(c) : c.project || ''); }
function msgsKeep(c) {
  if (MSGB.proj && c.project !== MSGB.proj) return false;
  var q = MSGB.q.trim().toLowerCase(); if (!q) return true;
  return (msgsTitle(c) + ' ' + ((c.last || {}).text || '') + ' ' + (c.people || []).join(' ')).toLowerCase().indexOf(q) >= 0;
}
function msgsLine(text) { var t = typeof lineTitle === 'function' ? lineTitle(String(text || '')) : String(text || ''); return t.length > 90 ? t.slice(0, 88) + '\u2026' : t; }
function msgsAgo(at) { return typeof homeAgo === 'function' ? homeAgo(at, msgsNow()) : ''; }
// a name an agent does not have is said by the place it speaks in
function msgsName(from, place) { return /^an? (?:unnamed|agent without a name)|^agent without a name/i.test(String(from || '')) && place ? place : String(from || ''); }
// on a narrow screen the list and the chat take turns: a press on a talk shows the chat, this word shows the list again
function msgsToListHtml() { return '<button type="button" class="mb-fold mb-tolist" data-mb="tolist">Talks</button>'; }
// a short time for the second line of a talk: "now", "17 min", "2 h", "3 d"
function msgsShortAgo(at) {
  if (!at) return '';
  var m = Math.max(0, Math.round((msgsNow() - Date.parse(at)) / 60000));
  return m < 1 ? 'now' : m < 60 ? m + ' min' : m < 1440 ? Math.floor(m / 60) + ' h' : Math.floor(m / 1440) + ' d';
}
function msgsRowHtml(c) {
  var n = Number(c.unread_for_you || 0), soft = !n && (c.waiting || []).some(function(w) { return w.person !== 'You' && !w.seen; });
  return '<button type="button" class="mb-row' + (n ? ' mb-unread' : '') + '" data-mb="open" data-id="' + msgsEsc(c.id) + '" aria-pressed="' + (MSGB.sel === String(c.id)) + '">' +
    '<span class="mb-name">' + msgsEsc(msgsTitle(c)) + '</span>' + (n ? '<span class="mb-count" aria-label="' + n + ' unread">' + n + '</span>' : '') +
    '<span class="mb-last">' + msgsEsc(c.last && c.last.from ? msgsName(c.last.from, c.project) + ': ' : '') + msgsEsc(msgsLine((c.last || {}).text)) + '</span>' +
    '<span class="mb-when">' + msgsEsc(msgsShortAgo((c.last || {}).at)) + (soft ? ' <span class="mb-soft" role="img" aria-label="open between agents"></span>' : '') + '</span></button>';
}
// projects of one lead stand under the lead's system, as in the list of agents; a lone project stands by itself
function msgsSystems(talks) {
  var so = (typeof CREW !== 'undefined' && CREW.sys && CREW.sys.system_of) || {}, heads = [], by = {};
  talks.forEach(function(c) {
    var f = so[c.project]; if (!f) { heads.push({ solo: c }); return; }
    if (!by[f]) { by[f] = { name: f, talks: [] }; heads.push(by[f]); }
    by[f].talks.push(c);
  });
  return heads.reduce(function(out, h) { if (h.talks && h.talks.length < 2) h.talks.forEach(function(c) { out.push({ solo: c }); }); else out.push(h); return out; }, []);
}
function msgsSystemHtml(h, one) {
  var key = 'sys:' + h.name, folded = !!MSGB.fold[key], name = typeof crewSystemName === 'function' ? crewSystemName(h.name) : h.name;
  return '<h4 class="mb-sys"><button type="button" data-mb="fold" data-id="' + msgsEsc(key) + '" aria-expanded="' + !folded + '">' + msgsEsc(name) + ' <span class="mb-n">' + h.talks.length + '</span></button></h4>' + (folded ? '' : h.talks.map(function(c) { return one(c); }).join(''));
}
function msgsPartHtml(key, name, talks) {
  if (!talks.length) return '';
  var folded = !!MSGB.fold[key], quiet = talks.filter(function(c) { return msgsQuiet(c); }), live = talks.filter(function(c) { return !msgsQuiet(c); });
  return '<h3 class="mb-h"><button type="button" data-mb="fold" data-id="' + key + '" aria-expanded="' + !folded + '">' + name + ' <span class="mb-n">' + talks.length + '</span></button></h3>' +
    (folded ? '' : (key === 'projects' ? msgsSystems(live).map(function(h) { return h.solo ? msgsRowHtml(h.solo) : msgsSystemHtml(h, msgsRowHtml); }).join('') : live.map(msgsRowHtml).join('')) + (quiet.length ? '<button type="button" class="mb-fold" data-mb="quiet" data-id="' + key + '" aria-expanded="' + !!MSGB.quiet[key] + '">Quiet, ' + quiet.length + '</button>' + (MSGB.quiet[key] ? quiet.map(msgsRowHtml).join('') : '') : ''));
}
function msgsListHtml() {
  var s = msgsSplit((MSGB.talks || []).filter(msgsKeep)), projects = msgsProjects(MSGB.talks);
  return '<div class="mb-find"><input id="mb-q" type="search" placeholder="Search the talks" aria-label="Search the talks" value="' + msgsEsc(MSGB.q) + '">' +
    (MSGB.scope ? '' : '<select id="mb-proj" aria-label="Only one project"><option value="">All projects</option>' + projects.map(function(p) { return '<option' + (MSGB.proj === p ? ' selected' : '') + '>' + msgsEsc(p) + '</option>'; }).join('') + '</select>') + '</div>' +
    (MSGB.of || MSGB.back ? '<p class="mb-chip">' + (MSGB.of ? '<b>' + msgsEsc(MSGB.of.name) + '</b><button type="button" class="mb-fold" data-mb="unfilter">Show all talks</button>' : '') + (MSGB.back ? '<button type="button" class="mb-fold" data-mb="back">Back</button>' : '') + '</p>' : '') +
    '<button type="button" class="mb-fold mb-notes" data-mb="notes" aria-pressed="' + !!MSGB.notes + '">System notices</button>' +
    (MSGB.notes ? (s.notices.map(msgsRowHtml).join('') || '<p class="mb-none">No notices.</p>')
      : '<button type="button" class="mb-row mb-all" data-mb="open" data-id="all" aria-pressed="' + (MSGB.sel === 'all') + '"><span class="mb-name">Everything</span><span class="mb-last">All talks in one stream</span></button>' +
        msgsPartHtml('direct', 'Direct', s.direct) + msgsPartHtml('projects', 'Projects', s.projects));
}
// ── the chat ─────────────────────────────────────────────────────────────────
function msgsDay(at) { return typeof convoDay === 'function' ? convoDay(at, msgsNow()) : String(at).slice(0, 10); }
function msgsClock(at) { return typeof convoClock === 'function' ? convoClock(at) : String(at).slice(11, 16); }
// one message sent to several people stands once: the same words from the same writer within a minute
// a message stands in exactly one talk, and so once in any stream made of several: the first reading of it keeps it
function msgsOnce(items) { var seen = {}; return (items || []).filter(function(m) { var k = String(m.id); if (m.id == null) return true; if (seen[k]) return false; seen[k] = 1; return true; }); }
function msgsMerge(items) {
  var out = [];
  msgsOnce(items).forEach(function(m) {
    var last = out[out.length - 1];
    if (last && !m.event && !last.event && last.from === m.from && last.text === m.text && Math.abs(Date.parse(m.at) - Date.parse(last.at)) < 60000) { last.to = (last.to || []).concat((m.to || []).filter(function(n) { return (last.to || []).indexOf(n) < 0; })); return; }
    out.push(Object.assign({}, m, { to: (m.to || []).slice() }));
  });
  return out;
}
function msgsHue(name) { var h = 0, s = String(name || ''); for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0; return h % 360; }
function msgsInitial(name) { return '<span class="mb-pic" aria-hidden="true" style="background:hsl(' + msgsHue(name) + ',45%,38%)">' + msgsEsc(String(name || '?').trim().charAt(0).toUpperCase()) + '</span>'; }
function msgsShort(text) { var t = String(text || ''); return t.length <= MSGB_SHORT && t.split('\n').length <= 3; }
// the first whole sentences of a message, up to about 160 letters, never ending in a list number or a colon
function msgsPiece(text, max) {
  var limit = max || 160, base = String(text || '').replace(/^[-*#>\s]+/, '').replace(/\s+/g, ' ').trim(), t = base;
  if (typeof lineTitle === 'function') { var f = lineTitle(base, null, 100000).replace(/\u2026$/, ''), at = f ? base.indexOf(f) : -1; if (at > 0) t = base.slice(at); }   // a "From Ada to Bo:" opening is left off
  var words = t.split(' '), sents = [], cur = [];
  words.forEach(function(w, i) {
    cur.push(w);
    var last = /[.?!]["')\]]*$/.test(w) && !/^\(?\d+[.)]?$/.test(w) && !/^(?:e\.g|i\.e|etc|vs|no)\.$/i.test(w), next = words[i + 1];
    if (last && next && /^[A-Z("'`\d]/.test(next) || i === words.length - 1) { sents.push(cur.join(' ')); cur = []; }
  });
  var out = '';
  for (var k = 0; k < sents.length && (!out || (out + ' ' + sents[k]).length <= limit); k++) out = out ? out + ' ' + sents[k] : sents[k];   // the first ones in a row: none is left out between two
  if (out.length > limit) out = msgsCut(out, limit);
  var plain = out.replace(/\u2026$/, '');
  while (/(?:[:;,\u2014-]|\(\d+\)|\b\d+[.)])\s*$/.test(plain)) plain = plain.replace(/\s*(?:[:;,\u2014-]|\(\d+\)|\b\d+[.)])\s*$/, '');
  return plain === out.replace(/\u2026$/, '') ? out : plain + (plain.length < t.length ? '\u2026' : '');
}
function msgsBodyHtml(m) {
  var full = String(m.text || ''), id = msgsEsc(m.id);
  if (msgsShort(full)) return '<div class="mb-text">' + (typeof talkMarkdown === 'function' ? talkMarkdown(full) : '<p>' + msgsEsc(full) + '</p>') + '</div>';
  var title = msgsPiece(full, 160);
  if (MSGB.open[m.id]) return '<div class="mb-text">' + (typeof talkMarkdown === 'function' ? talkMarkdown(full) : '<p>' + msgsEsc(full) + '</p>') + '</div><button type="button" class="mb-more" data-mb="less" data-id="' + id + '">Show less</button>';
  return '<p class="mb-title"><button type="button" class="mb-open" data-mb="more" data-id="' + id + '">' + msgsEsc(title) + '</button> <button type="button" class="mb-more" data-mb="more" data-id="' + id + '">Show all</button></p>';
}
// cut at a whole word, so a line never ends in the middle of one
function msgsCut(t, n) { t = String(t || ''); if (t.length <= n) return t; var c = t.slice(0, n).replace(/\s+\S*$/, '').replace(/[\s,;:.-]+$/, ''); return (c || t.slice(0, n)) + '\u2026'; }
function msgsAnswers(m, items) {
  if (!m.reply_to) return '';
  var to = (items || []).filter(function(x) { return String(x.id) === String(m.reply_to); })[0];
  return to ? '<button type="button" class="mb-re" data-mb="jump" data-id="' + msgsEsc(to.id) + '">answers ' + msgsEsc(to.from) + ': ' + msgsEsc(msgsCut(msgsLine(to.text), 50)) + '</button>' : '';
}
function msgsToWords(m) { var to = (m.to || []).filter(function(n) { return n && n !== m.from; }); return to.length ? ' <span class="mb-to">to ' + msgsEsc(to.join(', ')) + '</span>' : ''; }
function msgsFlowHtml(items, where, place) {
  var out = '', day = '', hidden = 0, prev = null, merged = msgsMerge(items);
  merged.forEach(function(m) {
    if (m.event) { hidden++; return; }                       // what a program wrote is folded below
    var d = msgsDay(m.at), same = prev && prev.from === m.from && !!prev.you === !!m.you && d === day && Date.parse(m.at) - Date.parse(prev.at) < 5 * 60000 && !where;
    if (d !== day) { day = d; out += '<p class="mb-day"><span>' + msgsEsc(d) + '</span></p>'; }
    var name = msgsName(m.from, where ? where(m) : place), who = m.you ? 'You' : name;
    out += '<article class="mb-turn' + (m.talk != null ? ' mb-goes' : '') + (m.you ? ' mb-you' : '') + (same ? ' mb-more-turn' : '') + '" id="mb-m-' + msgsEsc(m.id) + '"' + (m.talk != null ? ' data-mb="goto" data-id="' + msgsEsc(m.talk) + '" data-m="' + msgsEsc(m.id) + '"' : '') + '>' + (same ? '<span class="mb-pic mb-pic-gap"></span>' : msgsInitial(who)) +
      '<div class="mb-bubble">' + (same ? '' : '<header><b>' + msgsEsc(who) + '</b>' + msgsToWords(m) + ' <span class="mb-time">' + msgsEsc(msgsClock(m.at)) + '</span>' + (where ? (m.talk != null ? ' <button type="button" class="mb-where" data-mb="goto" data-id="' + msgsEsc(m.talk) + '" data-m="' + msgsEsc(m.id) + '" title="Go to this message in its talk">in ' + msgsEsc(where(m)) + '</button>' : ' <span class="mb-where">in ' + msgsEsc(where(m)) + '</span>') : '') + '</header>') + msgsAnswers(m, merged) + msgsBodyHtml(m) + '</div></article>';
    prev = m;
  });
  return out + (hidden ? '<p class="mb-fold-line">' + hidden + (hidden === 1 ? ' system notice' : ' system notices') + ' folded</p>' : '');
}
// words that wait in the outbox (outbox.js) stand at the end of their talk, as sent by the person
function msgsWaitHtml(id) {
  return ((MSGB.wait || {})[id] || []).map(function(w) {
    return '<article class="mb-turn mb-you mb-waits"><span class="mb-pic" aria-hidden="true" style="background:hsl(' + msgsHue('You') + ',45%,38%)">Y</span><div class="mb-bubble"><header><b>You</b> <span class="mb-time">' +
      msgsEsc((typeof OUTBOX_WORDS !== 'undefined' ? OUTBOX_WORDS.away : 'Waits')) + '</span> <button type="button" class="ob-back" data-ob-back="' + msgsEsc(w.cid) + '">Take back</button></header><div class="mb-text"><p>' + msgsEsc(w.text) + '</p></div></div></article>';
  }).join('');
}
function msgsTalk(id) { return (MSGB.talks || []).filter(function(c) { return String(c.id) === String(id); })[0] || null; }
function msgsWho(c) {
  if (!c) return 'Choose a talk to write';
  var names = (c.people || []).filter(function(n) { return n !== 'You'; });
  if (c.kind === 'direct') return '';                                         // plain from the title: it goes to the one it is named for
  return c.kind === 'project' ? 'Goes to: everyone in ' + c.project : 'Goes to: ' + (names.join(', ') || 'the others');
}
function msgsMainHtml() {
  if (MSGB.sel === 'all') return '<div class="mb-head">' + msgsToListHtml() + '<h2>Everything</h2><span class="mb-sub">The newest messages of every talk, each saying where it belongs.</span></div><div class="mb-flow" id="mb-flow">' + (MSGB.stream ? msgsFlowHtml(MSGB.stream, function(m) { return m.where; }) || '<p class="mb-none">Nothing has been said yet.</p>' : '<p class="mb-none">Reading\u2026</p>') + '</div>';
  var c = msgsTalk(MSGB.sel); if (!c) return '<div class="mb-flow"><p class="mb-none">Choose a talk at the left.</p></div>';
  var items = MSGB.turns[MSGB.sel];
  return '<div class="mb-head">' + msgsToListHtml() + '<h2>' + msgsEsc(msgsTitle(c)) + '</h2></div>' +
    '<div class="mb-flow" id="mb-flow">' + (items ? (msgsFlowHtml(items, null, c.project) || (msgsWaitHtml(MSGB.sel) ? '' : '<p class="mb-none">Nothing has been said yet.</p>')) + msgsWaitHtml(MSGB.sel) : '<p class="mb-none">Reading\u2026</p>') + '</div>' + (MSGB.inTab ? '<div class="mb-box" id="mb-box"></div>' : '');
}
// the one box of the page, at the foot, writes into the chosen talk
function msgsBoxHtml() {
  var c = MSGB.sel === 'all' ? null : msgsTalk(MSGB.sel), said = MSGB.said ? '<span class="mb-said' + (MSGB.said.ok ? '' : ' bad') + '" role="status">' + msgsEsc(MSGB.said.text) + '</span>' : '';
  if (!c) return '<p class="mb-who">Choose a talk to write</p>';
  return '<form class="mb-write" data-mb-form>' + (msgsWho(c) || said ? '<p class="mb-who">' + msgsEsc(msgsWho(c)) + said + '</p>' : '') + '<div class="mb-field"><textarea id="mb-say" rows="1" aria-label="Write into this talk" placeholder="Write into this talk">' + msgsEsc(MSGB.draft[MSGB.sel] || '') + '</textarea>' +
    '<button type="submit" class="ov-word"' + (MSGB.busy ? ' disabled' : '') + '>Send</button></div></form>';
}
function msgsBoxPaint() {
  var host = document.getElementById('talk-box'); if (!host) return;
  var html = msgsBoxHtml(), had = document.activeElement && document.activeElement.id === 'mb-say';
  if (host.dataset.mb === html) return;
  var keep = document.getElementById('mb-say'); if (keep) MSGB.draft[MSGB.sel] = keep.value;
  host.dataset.mb = html; host.innerHTML = html;
  if (had) { var t = document.getElementById('mb-say'); if (t) { t.focus({ preventScroll: true }); t.setSelectionRange(t.value.length, t.value.length); } }
}
function msgsPaint(box) {
  if (!box) box = document.getElementById('talk-body'); if (!box) return;
  var scope = msgsScope();
  if (MSGB.scope !== scope) {                                   // another place: its own talks are read
    MSGB.scope = scope; MSGB.talks = null; MSGB.unread = null; MSGB.sel = 'all'; MSGB.turns = {}; MSGB.older = {}; MSGB.stream = null; MSGB.sig = {}; MSGB.proj = '';
    msgsLoadTalks().then(function() { msgsPaint(); msgsOpen('all'); });
  }
  msgsHold();
  if (!document.getElementById('mb')) { box.innerHTML = '<div class="mb" id="mb"><nav class="mb-list" id="mb-list" aria-label="Talks"></nav><section class="mb-main" id="mb-main"></section></div>'; MSGB.sig = {}; }
  var put = function(id, html) {
    if (MSGB.sig[id] === html) return;
    if (id === 'mb-list' && document.activeElement && document.activeElement.id === 'mb-q') return;     // typing in the search box is never redrawn under the hand
    MSGB.sig[id] = html; document.getElementById(id).innerHTML = html;
  };
  var mbEl = document.getElementById('mb'); if (mbEl) mbEl.classList.toggle('mb-chat', !!MSGB.chat);
  put('mb-list', MSGB.talks ? msgsListHtml() : '<p class="mb-none">Reading the talks\u2026</p>');
  var flow = document.getElementById('mb-flow'), low = flow ? flow.scrollHeight - flow.scrollTop - flow.clientHeight < 80 : true;
  put('mb-main', msgsMainHtml());
  flow = document.getElementById('mb-flow'); if (flow && low && MSGB.sig.keep !== 'still') flow.scrollTop = flow.scrollHeight;
  msgsBoxPaint();
}
async function msgsReadTalk(id) {
  try { var got = await netJson('/talks/' + encodeURIComponent(id) + '?limit=40'); MSGB.turns[id] = got.items || []; MSGB.older[id] = got.older || null; } catch (e) { MSGB.turns[id] = MSGB.turns[id] || []; }
  if (MSGB.sel === String(id)) msgsPaint();
}
// everything: the newest messages of the newest talks, in one stream, each saying where it belongs
async function msgsReadStream() {
  var talks = (MSGB.talks || []).filter(function(c) { return c.kind !== 'notices'; }).sort(function(a, b) { return msgsLast(b).localeCompare(msgsLast(a)); }).slice(0, 12), all = [];
  await Promise.all(talks.map(async function(c) {
    try { var got = await netJson('/talks/' + encodeURIComponent(c.id) + '?limit=15'); (got.items || []).forEach(function(m) { all.push(Object.assign({}, m, { where: msgsTitle(c), talk: c.id })); }); } catch (e) { /* one talk that cannot be read is left out */ }
  }));
  all = msgsOnce(all); all.sort(function(a, b) { return String(a.at).localeCompare(String(b.at)); });
  MSGB.stream = all.slice(-60); if (MSGB.sel === 'all') msgsPaint();
}
async function msgsOlder() {
  var id = MSGB.sel, cur = MSGB.older[id]; if (!cur || MSGB.reading || id === 'all') return; MSGB.reading = true;
  try {
    var got = await netJson('/talks/' + encodeURIComponent(id) + '?before=' + encodeURIComponent(cur) + '&limit=40'); if (MSGB.sel !== id) return;
    var flow = document.getElementById('mb-flow'), from = flow ? flow.scrollHeight - flow.scrollTop : 0;
    MSGB.turns[id] = (got.items || []).concat(MSGB.turns[id] || []); MSGB.older[id] = got.older || null; MSGB.sig['mb-main'] = ''; MSGB.sig.keep = 'still'; msgsPaint(); MSGB.sig.keep = '';
    flow = document.getElementById('mb-flow'); if (flow) flow.scrollTop = flow.scrollHeight - from;   // what was in sight stays where it was
  } catch (e) { /* the earlier ones can be asked for again by scrolling */ } finally { MSGB.reading = false; }
}
async function msgsOpen(id) {
  MSGB.sel = String(id); MSGB.said = null; MSGB.sig = {}; msgsPaint();
  if (id === 'all') await msgsReadStream(); else await msgsReadTalk(id);
}
// from Everything to the message in its own talk: the talk opens, older lines are read in until the message is there
async function msgsGoto(talk, m) {
  await msgsOpen(talk);
  for (var i = 0; i < 6 && !document.getElementById('mb-m-' + m) && MSGB.older[String(talk)]; i++) await msgsOlder();
  var el = document.getElementById('mb-m-' + m); if (el) { el.scrollIntoView({ block: 'center' }); el.classList.add('mb-hit'); setTimeout(function() { el.classList.remove('mb-hit'); }, 2400); }
}
async function msgsSend() {
  var c = msgsTalk(MSGB.sel), ta = document.getElementById('mb-say'); if (!c || !ta || MSGB.busy) return;
  var text = ta.value.trim(); if (!text) { MSGB.said = { ok: false, text: 'Write something first.' }; return msgsPaint(); }
  MSGB.draft[MSGB.sel] = ta.value;
  MSGB.busy = true; MSGB.said = null; msgsPaint();
  var out = await homePost('/talks/' + encodeURIComponent(c.id) + '/write', { text: text });
  MSGB.busy = false;
  if (out && out.queued) { delete MSGB.draft[MSGB.sel]; (MSGB.wait = MSGB.wait || {})[MSGB.sel] = (MSGB.wait[MSGB.sel] || []).concat([{ cid: out.cid, text: text }]); MSGB.said = null; MSGB.sig = {}; msgsPaint(); if (typeof outboxPaint === 'function') outboxPaint(); return; }
  if (out && out.ok) { delete MSGB.draft[MSGB.sel]; MSGB.said = { ok: true, text: 'Sent.' }; msgsPaint(); await msgsReadTalk(MSGB.sel); msgsLoadTalks().then(function() { MSGB.sig['mb-list'] = ''; msgsPaint(); }); return; }
  MSGB.said = { ok: false, text: 'Not sent. ' + ((out && out.detail) || 'The console did not say why.') }; msgsPaint();   // the words stay in the box
}
// while Messages is open the right side is closed at first; its button opens it and the choice is kept
function msgsRight(open) {   // the right side of Global is the details pane (conversation.js): its own wish for open or shut is set and laid out again
  if (typeof DET === 'undefined' || typeof detLayout !== 'function') return;
  DET.userOpen = !!open; detLayout();
}
function msgsRightWanted() { try { return localStorage.getItem(MSGB_RIGHT) === 'open'; } catch (e) { return false; } }
// while Messages stands in the middle the details side is shut (what was its state is kept and given back)
function msgsHold() {
  if (MSGB.shut) return; MSGB.shut = true;
  MSGB.right = typeof DET !== 'undefined' ? DET.userOpen : null; msgsRight(msgsRightWanted());
  if (typeof detPaint === 'function') detPaint(true);
}
function msgsRelease() {
  if (!MSGB.shut) return; MSGB.shut = false;
  if (typeof DET !== 'undefined' && typeof detLayout === 'function') { DET.userOpen = MSGB.right; detLayout(); }
  if (typeof detPaint === 'function') detPaint(true);
  var box = document.getElementById('talk-box'); if (box && box.dataset.mb) { delete box.dataset.mb; box.innerHTML = ''; if (typeof talkPaintFrame === 'function') talkPaintFrame(); }
}
// called whenever the middle is drawn: where Messages no longer stands, the side comes back
function msgsGuard() { if (!msgsOn()) msgsRelease(); }
// the Messages tab of an agent's page: painted into the tab, and left again when another tab is chosen
// The Messages place: the page of everything with the talks as its list (the agents' list is not drawn), set to one project or agent when it is opened from one.
function msgsPlaceOn() { return !!MSGB.place && !!MSGB.on; }
async function msgsPlaceOpen(of) {
  MSGB.place = true; MSGB.of = of || null; MSGB.scope = null; MSGB.chat = false;
  if (!(typeof TALK !== 'undefined' && TALK.project === '*' && !(typeof CREW !== 'undefined' && CREW.who))) talkOpenProject('*', false);
  var root = document.querySelector('.talk'); if (root) root.classList.add('place-messages');
  if (typeof markPlace === 'function') markPlace();
  await msgsStart();
  if (typeof markPlace === 'function') markPlace();
}
function msgsPlaceClose() {
  MSGB.place = false; MSGB.of = null; MSGB.scope = null;
  var root = document.querySelector('.talk'); if (root) root.classList.remove('place-messages');
  msgsStop(); if (typeof markPlace === 'function') markPlace();
}
// Opened from a head (Global, a project, an agent): the place is set to it, and Back returns to where it was pressed.
function msgsOpenFrom(kind, name) {
  var back = null;
  if (typeof TALK !== 'undefined') {
    if (TALK.project && TALK.project !== '*') { var pj = TALK.project, who = typeof CREW !== 'undefined' && CREW.who, sys = TALK.system; back = function() { talkOpenProject(pj, who, sys); }; }
    else if (TALK.project === '*') back = function() { talkOpenProject('*', false); };
    else if (TALK.job) { var job = TALK.job, seat = typeof talkIsSeat === 'function' && talkIsSeat(job), about = TALK.about || {}; back = function() { if (seat) talkOpenSeat(job, about.name, about.project); else talkOpen(job, false); }; }
  }
  MSGB.back = back;
  return msgsPlaceOpen(kind === 'all' ? null : { kind: kind, name: name });
}
function msgsBack() {
  var back = MSGB.back; MSGB.back = null;
  if (typeof switchSurface === 'function') switchSurface('conversations');
  if (back) setTimeout(back, 0);
}
async function msgsStart() {
  MSGB.on = true; if (typeof gmBar === 'function') gmBar(); msgsPaint();
  if (!MSGB.talks) await msgsLoadTalks();
  msgsPaint(); await msgsOpen(MSGB.sel);
}
function msgsStop() {
  MSGB.on = false; msgsRelease();
  if (typeof gmBar === 'function') gmBar(); if (typeof OV !== 'undefined') OV.shell = ''; if (typeof overviewPaint === 'function') overviewPaint();
}
if (typeof document !== 'undefined') {
  // what waited in the outbox has gone out, or was taken back
  document.addEventListener('osiris-outbox-sent', function(e) {
    var it = e.detail && e.detail.item; if (!it || !MSGB.wait) return;
    Object.keys(MSGB.wait).forEach(function(k) { MSGB.wait[k] = MSGB.wait[k].filter(function(w) { return w.cid !== it.cid; }); });
    if (msgsOn() && MSGB.sel && MSGB.sel !== 'all') msgsReadTalk(MSGB.sel);
  });
  document.addEventListener('osiris-outbox-back', function(e) {
    var it = e.detail; if (!it || !MSGB.wait) return;
    Object.keys(MSGB.wait).forEach(function(k) { if (MSGB.wait[k].some(function(w) { return w.cid === it.cid; })) { MSGB.wait[k] = MSGB.wait[k].filter(function(w) { return w.cid !== it.cid; }); if (!MSGB.draft[k]) MSGB.draft[k] = it.text;
      var ta = document.getElementById('mb-say'); if (ta && MSGB.sel === k && !ta.value) ta.value = it.text; } });   // in the box that stands too: the next drawing keeps what stands there
    MSGB.sig = {}; if (msgsOn()) msgsPaint();
  });
  document.addEventListener('click', function(e) {
    var mo = e.target.closest && e.target.closest('[data-msgs-open]'); if (mo) { msgsOpenFrom(mo.dataset.msgsOpen, mo.dataset.name); return; }
  var rb = e.target.closest && e.target.closest('[data-det-toggle]'); if (rb && msgsOn()) { setTimeout(function() { try { localStorage.setItem(MSGB_RIGHT, typeof DET !== 'undefined' && DET.shown ? 'open' : 'closed'); } catch (x) { /* not kept */ } }, 0); return; }
    var b = e.target.closest && e.target.closest('[data-mb]'); if (!b) return;
    var d = b.dataset;
    if (d.mb === 'open') { MSGB.chat = true; msgsOpen(d.id); }
    else if (d.mb === 'tolist') { MSGB.chat = false; var mbx = document.getElementById('mb'); if (mbx) mbx.classList.remove('mb-chat'); }
    else if (d.mb === 'fold') { MSGB.fold[d.id] = !MSGB.fold[d.id]; MSGB.sig['mb-list'] = ''; msgsPaint(); }
    else if (d.mb === 'quiet') { MSGB.quiet[d.id] = !MSGB.quiet[d.id]; MSGB.sig['mb-list'] = ''; msgsPaint(); }
    else if (d.mb === 'notes') { MSGB.notes = !MSGB.notes; MSGB.sel = MSGB.notes ? '' : 'all'; MSGB.sig = {}; msgsLoadTalks().then(function() { msgsPaint(); if (!MSGB.notes) msgsOpen('all'); }); }
    else if (d.mb === 'unfilter') { MSGB.of = null; MSGB.scope = null; MSGB.sig = {}; MSGB.talks = null; msgsPaint(); }
    else if (d.mb === 'back') msgsBack();
    else if (d.mb === 'more' || d.mb === 'less') { MSGB.open[d.id] = d.mb === 'more'; MSGB.sig['mb-main'] = ''; MSGB.sig.keep = 'still'; msgsPaint(); MSGB.sig.keep = ''; }
    else if (d.mb === 'goto') msgsGoto(d.id, d.m);
    else if (d.mb === 'jump') { var el = document.getElementById('mb-m-' + d.id); if (el) el.scrollIntoView({ block: 'center' }); }
  });
  document.addEventListener('input', function(e) {
    if (e.target.id === 'mb-q') { MSGB.q = e.target.value; var el = document.getElementById('mb-list'), at = e.target.selectionStart; el.innerHTML = msgsListHtml(); MSGB.sig['mb-list'] = el.innerHTML; var q = document.getElementById('mb-q'); if (q) { q.focus(); q.setSelectionRange(at, at); } }
    else if (e.target.id === 'mb-say') { MSGB.draft[MSGB.sel] = e.target.value; if (typeof talkGrow === 'function') talkGrow(e.target); }
  });
  document.addEventListener('change', function(e) { if (e.target.id === 'mb-proj') { MSGB.proj = e.target.value; MSGB.sig['mb-list'] = ''; msgsPaint(); } });
  document.addEventListener('submit', function(e) { if (e.target.matches && e.target.matches('[data-mb-form]')) { e.preventDefault(); msgsSend(); } });
  document.addEventListener('keydown', function(e) { if (e.target.id === 'mb-say' && e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); msgsSend(); } });
  document.addEventListener('scroll', function(e) { if (e.target && e.target.id === 'mb-flow' && e.target.scrollTop < 120) msgsOlder(); }, true);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { msgsPiece, MSGB, msgsScope, msgsGuard, msgsPreload, msgsUnread, msgsOnce, msgsSystems, msgsSplit, msgsKeep, msgsQuiet, msgsMerge, msgsFlowHtml, msgsListHtml, msgsMainHtml, msgsBoxHtml, msgsWho, msgsProjects, msgsName, msgsShort };
