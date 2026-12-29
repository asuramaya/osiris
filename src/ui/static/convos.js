/* Conversations between agents, and with you: each is about one thing, has a title, and says who is in it
 * and who is waited for. Their list is the Messages tab of the right side (side.js draws it through
 * convosList and convoEntryHtml); one that is opened stands in the middle, over the chat or the page that is
 * open there, which stays as it was and is back when it is closed. A message is one sentence, the rest of it
 * unfolds. What a program reports is a quiet line, never a message. Reading settles nothing.
 * From GET /conversations and /conversations/{id}; words go to POST /conversations/{id}/write. A server
 * without them answers 404: then `on` is false and the letters are read as before (mail.js). */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  Object.assign(globalThis, require('./home.js'), require('./side.js'));
}
const CONVO_PARTS = [['open', 'open'], ['you', 'asking you'], ['older', 'older'], ['finished', 'finished'], ['auto', 'automatic']];
const CONVO_PAIR_QUIET_DAYS = 14;   // a pair of projects that has said nothing for this long is left out of the list (search still finds it)
const CONVO_OPEN_DAYS = 3;   // open: somebody is waited for, or somebody spoke in the last three days; the rest is older and is never counted
// on: does the server have conversations (null: not asked yet). read: the list by level. open: the one in the middle.
const CONVOS = { on: null, read: {}, open: null, data: null, error: '', drafts: {}, to: {}, busy: false, said: null, turn: 0, timer: 0, fresh: null, all: null, sig: {}, unfolded: {}, back: null, topen: {}, tshown: 8, tmsgs: {}, tasked: {}, tsaid: null };
const CONVO_THREADS_MORE = 10;   // older threads come this many at a press

// ── The list ────────────────────────────────────────────────────────────────
function convosKey(sc) { return sc ? sc.kind + ':' + (sc.kind === 'agent' ? sc.name : sc.id || '') : ''; }
function convosPath(sc, before) {
  return '/conversations?level=' + (sc.kind === 'global' ? 'all' : sc.kind) + (sc.kind === 'project' ? '&project=' + encodeURIComponent(sc.id) : sc.kind === 'agent' ? '&agent=' + encodeURIComponent(sc.name) : '') + '&limit=100' + (before ? '&before=' + encodeURIComponent(before) : '');
}
async function convosLoad(sc) {
  if (!sc || CONVOS.on === false || (sc.kind === 'agent' && sc.name === sc.id)) return;   // an agent whose name is not read yet is asked for later
  try { CONVOS.read[convosKey(sc)] = await (typeof detGet === 'function' ? detGet(convosPath(sc)) : netJson(convosPath(sc))); CONVOS.on = true; }
  catch (e) { if (CONVOS.on === null && /404|not found/i.test((e && e.message) || '')) CONVOS.on = false; else throw e; }
}
function convoWaitsForYou(c) { return !!c.unread_for_you || (c.waiting || []).some(function(w) { return w.person === 'You' && !w.seen; }); }
function convosBy(sc) {
  var got = CONVOS.read[convosKey(sc)], out = { open: [], you: [], older: [], finished: [], auto: [] }, now = typeof netNow === 'function' ? netNow() : Date.now();
  var notes = [];   // what programs wrote: one quiet row per project, at the end, never counted and never needing you
  ((got && got.items) || []).forEach(function(c) { if (c.kind === 'notices') { notes.push(c); return; } if (c.kind === 'pair' && !convoWaitsForYou(c) && c.last && c.last.at && now - Date.parse(c.last.at) > CONVO_PAIR_QUIET_DAYS * 864e5) return; if (c.count && c.events === c.count) { out.auto.push(c); return; } out[c.state === 'finished' ? 'finished' : convoIsOpen(c, now) ? 'open' : 'older'].push(c); if (c.state !== 'finished' && convoWaitsForYou(c)) out.you.push(c); });
  // on a project's page the convo of everyone in it stands first; everywhere, the one that spoke last
  var own = function(c) { return sc && sc.kind === 'project' && c.kind === 'project' && c.project === sc.id; };
  out.older.sort(function(a, b) { return String((b.last || {}).at || '').localeCompare(String((a.last || {}).at || '')); });
  out.open.sort(function(a, b) { return convoWaitsForYou(b) - convoWaitsForYou(a) || own(b) - own(a) || String((b.last || {}).at || '').localeCompare(String((a.last || {}).at || '')); });
  notes.sort(function(a, b) { return String((b.last || {}).at || '').localeCompare(String((a.last || {}).at || '')); });
  out.open = out.open.concat(notes); return out;
}
function convoIsOpen(c, now) { return (c.waiting || []).length > 0 || !!c.unread_for_you || (c.last && c.last.at ? now - Date.parse(c.last.at) < CONVO_OPEN_DAYS * 864e5 : true); }
// what the number at the top counts: the questions that wait for you, not the conversations they are in
function convoYouCount(c) { return c.waits_for_you != null ? c.waits_for_you : convoWaitsForYou(c) ? 1 : 0; }
function convosCount(sc) { return convosBy(sc).you.reduce(function(n, c) { return n + Math.max(1, convoYouCount(c)); }, 0); }
// A project is called by its name, a pair of projects by both names in the one order they are kept in
function convoTitle(c) { return c.kind === 'notices' ? 'Notices' : c.kind === 'project' ? c.project : c.kind === 'pair' ? (convoAnd(c.people) || (c.pair || '').split('|').join(' and ')) : c.title || convoAnd(c.people); }
// the people of a conversation, named: "Ada and Bo", "Ada, Bo and Cy"; the person's own name last
function convoAnd(names) { var l = (names || []).filter(function(n) { return n !== 'You'; }); return l.length > 1 ? l.slice(0, -1).join(', ') + ' and ' + l[l.length - 1] : l[0] || ''; }
function convoNames(names) { return (names || []).join(', '); }   // everyone is named: nothing says "and N more"
// "Waits for Ada", in amber when it is you
function convoWaits(c) {
  var w = (c.waiting || []).map(function(x) { return x.person; }).filter(function(n, i, all) { return all.indexOf(n) === i; });
  return w.length ? 'Waits for ' + convoNames(w.map(function(n) { return n === 'You' ? 'you' : n; }), 3) : '';
}
function convoOneLine(text) { var t = String(text || '').replace(/^[-*#>\s]+/, ''); return sideSplit(typeof lineTitle === 'function' && !/\n/.test(t.trim()) ? lineTitle(t) : t)[0]; }
// The name stands beside the words: "From Ada:" or "Ada to Bo:" before them says it again.
function convoSay(text, from) {
  var t = String(text || '').replace(/^[-*#>\s]+/, ''), n = String(from || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); if (!n) return t;
  t = t.replace(new RegExp('^(?:from\\s+)?' + n + '(?:\\s+to\\s+[\\w-]+)?\\s*:\\s*', 'i'), ''); return t.charAt(0).toUpperCase() + t.slice(1);
}
// A program's notice in a person's words, where it is one that is known; else its own first line.
function convoNotice(text) {
  var t = String(text || ''), m;
  if ((m = /^(\S+) just (?:compaction|clear|resume)\b/.exec(t))) return m[1].charAt(0).toUpperCase() + m[1].slice(1) + ' started again with a fresh memory';
  if (/^deploy [0-9a-f]{7,}: .*back up/.test(t)) return 'A new version was put live';
  if ((m = /^stopping; assignment \S+ \((.*?)\)?: in progress/.exec(t))) return 'Stopped for now, not finished: ' + m[1];
  return convoOneLine(t);
}
// the title of two people already names who spoke: their name before the words says it again
function convoPairOnly(c, from) { return c.kind === 'private' && !c.title && (c.people || []).length === 2 && c.people.indexOf(from) >= 0; }
function convoEntryHtml(c, now) {
  var last = c.last || {}, quiet = c.kind === 'notices', waits = quiet ? '' : convoWaits(c), yours = !quiet && convoWaitsForYou(c), who = last.event || !last.from || quiet || convoPairOnly(c, last.from) ? '' : last.from + ': ';
  return '<li class="sd-it rm-it' + (quiet ? ' rm-quiet' : '') + '"><button type="button" class="sd-open" data-convo="' + homeText(String(c.id)) + '"' + (String(c.id) === CONVOS.open ? ' aria-current="true"' : '') + '><span class="sd-mid"><span class="rm-top"><b>' + homeText(convoTitle(c)) + '</b><small>' + homeText(last.at ? sideShort(last.at, now) : '') + '</small></span>' +
    '<span class="rm-last">' + homeText(last.event || quiet ? convoNotice(last.text) : who + (last.line ? convoOneLine(last.line) : convoOneLine(convoSay(last.text, last.from)))) + '</span><small' + (yours ? ' class="sd-amber"' : '') + '>' + homeText(quiet ? c.project || '' : [waits || (c.kind === 'project' ? convoNames(c.people, 5) : c.kind === 'pair' ? (c.pair || '').split('|').join(' and ') : c.title ? convoNames(c.people) : ''), c.unread_for_you ? c.unread_for_you + ' unread' : ''].filter(Boolean).join(' · ')) + '</small></span></button></li>';
}

// ── One conversation ────────────────────────────────────────────────────────
// Reports of programs that follow each other are one line.
function convoRuns(items) {
  var out = [];
  (items || []).forEach(function(m) { var was = out[out.length - 1]; if (m.event && was && was.events) was.events.push(m); else out.push(m.event ? { events: [m] } : { m: m }); });
  return out;
}
// The words with the people named in them marked; only those who are in the conversation count.
function convoWords(text, people) {
  var names = (people || []).slice().sort(function(a, b) { return b.length - a.length; }).map(function(n) { return n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); });
  var html = homeText(text); if (!names.length) return html;
  return html.replace(new RegExp('(^|[\\s(])@(' + names.join('|') + ')(?![\\w-])', 'gi'), '$1<span class="rm-at">@$2</span>');
}
function convoNamed(text, people) { return (people || []).filter(function(n) { return n !== 'You' && new RegExp('(^|[\\s(])@' + n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\w-])', 'i').test(text); }); }
// The label under an ask comes from the server's open_for (who it still waits for); without it, no label at all.
function convoStateHtml(m, c, now) {
  if (!m.ask || !Array.isArray(m.open_for)) return '';
  if (!m.open_for.length) return '<p class="rm-state ok">Answered</p>';
  return '<p class="rm-state">' + homeText('Waits for ' + convoNames(m.open_for.map(function(n) { return n === 'You' ? 'you' : n; }), 3) + ', asked ' + homeAgo(m.at, now) + (m.reminded ? ', reminded ' + homeAgo(m.reminded, now) : '')) + '</p>';
}
// Whose words stand on the right, as in any messaging app: yours; where you are not in it and two talk, the one whose
// page is open, else the second of the two. In a larger one without you everybody stands on the left.
function convoRight(c, sc) {
  var people = c.people || []; if (people.indexOf('You') >= 0 || c.kind === 'project') return 'You';
  if (people.length !== 2) return ''; return sc && sc.kind === 'agent' && people.indexOf(sc.name) >= 0 ? sc.name : people.slice().sort()[1];
}
const CONVO_SHORT = 420;   // up to here a message stands whole; a longer one shows its first sentence and unfolds
function convoMsgHtml(m, c, now) {
  var said = convoSay(m.text, m.from), cut = sideSplit(said), head = m.headline || cut[0], rest = m.headline ? (said === m.headline ? '' : said) : cut[1], key = String(m.id);
  // a first line with no place to cut it is shown up to a word, with the whole of it under "Read more"
  if (!head && !m.headline) { if (said.length <= CONVO_SHORT) { head = said; rest = ''; } else { var w = said.replace(/\s+/g, ' ').slice(0, 140), sp = w.lastIndexOf(' '); head = (sp > 40 ? w.slice(0, sp) : w) + '…'; rest = said; } }
  var md = function(t) { return typeof talkMarkdown === 'function' ? talkMarkdown(t) : homeText(t); }, whole = !m.headline && said.length <= CONVO_SHORT;
  return '<div class="rm-m" id="rm-' + homeText(key) + '"><div class="rm-bub"><div class="rm-say">' + convoWords(head, c.people) + '</div>' +
    (!rest ? '' : whole ? '<div class="rm-text">' + md(rest) + '</div>' : '<details class="rm-more" data-convo-more="' + homeText(key) + '"' + (CONVOS.unfolded[key] ? ' open' : '') + '><summary><span>Read more</span><span>Read less</span></summary><div class="rm-text">' + md(rest) + '</div></details>') + '</div>' + convoStateHtml(m, c, now) + '</div>';
}
function convoDay(at, now) {
  var d = new Date(at), n = new Date(now), day = function(x) { return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime(); }, gone = Math.round((day(n) - day(d)) / 864e5);
  return gone === 0 ? 'Today' : gone === 1 ? 'Yesterday' : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: d.getFullYear() === n.getFullYear() ? undefined : 'numeric' });
}
function convoClock(at) { return new Date(at).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }); }
// Turns: what one person says in a row is one turn, with the name and the time once; a new day, a notice, another person
// called or an hour of silence begins the next.
function convoTurnsHtml(items, c, now, inThread) {
  var right = convoRight(c, typeof DET !== 'undefined' ? DET.scope : null), out = [], turn = null, day = '';
  var whom = function(m) { return c.kind === 'project' || (c.people || []).length > 2 ? convoNames((m.to || []).filter(function(n) { return !/^Everyone/.test(n); }).map(function(n) { return n === 'You' ? 'you' : n; }), 3) : ''; };
  var end = function() { if (turn) out.push('<article class="rm-turn' + (turn.from === right ? ' mine' : '') + '">' + (turn.from === 'You' ? '' : '<span class="sd-face h' + sideHue(turn.from) + '" aria-hidden="true">' + homeText(turn.from.charAt(0).toUpperCase()) + '</span>') +
    '<div class="rm-b"><p class="rm-by"><b>' + homeText(turn.from) + '</b><span>' + homeText([turn.to ? 'to ' + turn.to : '', convoClock(turn.at)].filter(Boolean).join(' · ')) + '</span></p>' + turn.html.join('') + '</div></article>'); turn = null; };
  // inside a thread block, whose head already says when, a day line is only for a thread that crosses days
  var sameDay = (items || []).every(function(m) { return convoDay(m.at, now) === convoDay(items[0].at, now); });
  convoRuns(items).forEach(function(r) {
    var first = r.m || r.events[0], d = convoDay(first.at, now); if (d !== day) { end(); day = d; if (!(inThread && sameDay)) out.push('<p class="rm-day"><span>' + homeText(d) + '</span></p>'); }
    if (r.m) {
      var m = r.m, from = String(m.from), to = whom(m);
      if (!turn || turn.from !== from || turn.to !== to || Date.parse(m.at) - Date.parse(turn.last) > 3600000) { end(); turn = { from: from, to: to, at: m.at, html: [] }; }
      turn.last = m.at; turn.html.push(convoMsgHtml(m, c, now)); return;
    }
    end(); var one = r.events[r.events.length - 1], n = r.events.length;
    out.push(n === 1 ? '<p class="rm-ev">' + homeText(convoNotice(one.text) + ' · ' + convoClock(one.at)) + '</p>' :
      '<details class="rm-ev" data-convo-more="e' + homeText(String(r.events[0].id)) + '"' + (CONVOS.unfolded['e' + r.events[0].id] ? ' open' : '') + '><summary>' + n + ' automatic notices</summary>' + r.events.map(function(e) { return '<p>' + homeText(convoNotice(e.text)) + '</p>'; }).join('') + '</details>');
  });
  end(); return out.join('');
}
function convoFlowHtml(c, now) {
  if (convoThreaded(c)) return convoThreadsHtml(c, now);
  return (c.older ? '<button type="button" class="sd-act rm-older" data-convo-do="older">Earlier messages</button>' : '') + (convoTurnsHtml(c.items, c, now) || '<p class="home-quiet">Nobody has written here yet.</p>');
}
// ── Threads: each exchange in a conversation is one block ───────────────────
// An open one stands open and says who it waits for; an answered one is one line (the first words, who began it, how many,
// when) that opens on a press. The newest two stay open while you read. The newest come first at the foot, older ones on a press.
function convoThreaded(c) { return !!c && c.kind !== 'notices' && c.kind !== 'project' && Array.isArray(c.threads) && c.threads.length > 0; }
function convoThreadMsgs(c, t) {
  var by = {}; (c.items || []).concat(CONVOS.tmsgs[t.id] || []).forEach(function(m) { if (String(m.thread) === String(t.id) && !m.event) by[m.id] = m; });
  return Object.keys(by).map(function(k) { return by[k]; }).sort(function(a, b) { return Number(a.id) - Number(b.id); });
}
function convoThreadOpen(t, rank) { var own = CONVOS.topen[t.id]; return own === undefined ? t.state === 'open' || rank < 2 : own; }
function convoThreadYou(c, t) { return convoThreadMsgs(c, t).filter(function(m) { return m.ask && (m.open_for || []).indexOf('You') >= 0; }).map(function(m) { return m.id; }); }
function convoThreadHtml(c, t, rank, now) {
  var open = convoThreadOpen(t, rank), waits = (t.waiting || []).length ? 'Waits for ' + convoNames(t.waiting.map(function(n) { return n === 'You' ? 'you' : n; }), 3) : '', you = (t.waiting || []).indexOf('You') >= 0;
  var meta = [t.by || '', t.count + (t.count === 1 ? ' message' : ' messages'), typeof sideShort === 'function' ? sideShort(t.last_at, now) : ''].filter(Boolean).join(' · ');
  var head = '<button type="button" class="rm-thh" data-convo-do="thread" data-thread="' + homeText(String(t.id)) + '" data-open="' + open + '" aria-expanded="' + open + '"><span class="rm-thc" aria-hidden="true">' + (open ? '▾' : '▸') + '</span><span class="rm-tht">' + (open ? '' : '<b>' + homeText(t.first || 'A message') + '</b>') +
    '<span class="rm-thm">' + homeText(meta) + '</span></span>' + (waits ? '<span class="rm-thw' + (you ? ' sd-amber' : '') + '">' + homeText(waits) + '</span>' : '') + '</button>';
  if (!open) return '<section class="rm-thread done" data-thread="' + homeText(String(t.id)) + '">' + head + '</section>';
  var msgs = convoThreadMsgs(c, t), say = CONVOS.tsaid && String(CONVOS.tsaid.id) === String(t.id) ? CONVOS.tsaid : null;
  var more = msgs.length < t.count ? '<p class="home-quiet">' + (CONVOS.tasked[t.id] === 'fail' ? 'The rest of this thread could not be read.' : 'Reading the rest of this thread…') + '</p>' : '';
  return '<section class="rm-thread ' + (t.state === 'open' ? 'open' : 'done') + '" data-thread="' + homeText(String(t.id)) + '">' + head + '<div class="rm-thb">' + more + convoTurnsHtml(msgs, c, now, true) +
    (t.state === 'open' || rank === 0 ? '<form class="rm-tbox" data-convo-tform="' + homeText(String(t.id)) + '"><div class="rm-field"><textarea data-convo-tbox="' + homeText(String(t.id)) + '" rows="1" aria-label="Write under this thread" placeholder="' + (t.state === 'open' ? 'Answer here' : 'Add to this thread') + '"></textarea><button type="submit" class="ov-send" aria-label="Send" title="Send (Enter)">↑</button></div>' +
    '<p class="rm-tcall' + (say && !say.ok ? ' rm-bad' : '') + '" role="status">' + homeText(say ? say.text : '') + '</p></form>' : '') + '</div></section>';
}
function convoThreadsHtml(c, now) {
  var shown = c.threads.slice(0, CONVOS.tshown), hidden = c.threads.length - shown.length, notices = (c.items || []).filter(function(m) { return m.event; });
  var blocks = shown.map(function(t, i) { return convoThreadHtml(c, t, i, now); }).reverse();
  return (hidden > 0 ? '<button type="button" class="sd-act rm-older" data-auto-more data-convo-do="threads-more">Reading earlier threads…</button>' : '') +
    (notices.length ? '<details class="rm-ev" data-convo-more="ev"' + (CONVOS.unfolded.ev ? ' open' : '') + '><summary>' + notices.length + (notices.length === 1 ? ' automatic notice' : ' automatic notices') + '</summary>' + notices.map(function(e) { return '<p>' + homeText(convoNotice(e.text)) + '</p>'; }).join('') + '</details>' : '') + blocks.join('');
}
function convoHeadHtml(c) {
  var waits = convoWaits(c), others = convoNames(c.people, 6), t = convoTitle(c);
  var end = c.kind === 'project' ? '' : c.state === 'finished' ? '<button type="button" class="sd-act rm-end" data-convo-do="reopen">Open again</button>' : '<button type="button" class="sd-act rm-end" data-convo-do="finish" title="Nobody is waited for any more. It can be opened again.">Finish</button>';
  return '<button type="button" class="hd-icon" data-convo-do="close" aria-label="Close this conversation" title="Close (Esc)">‹</button><div class="rm-h"><h2 id="rm-title">' + homeText(t) + '</h2><p>' + homeText([c.kind === 'pair' && c.pair ? c.pair.split('|').join(' and ') : c.project && c.kind !== 'project' ? c.project : '', others === t ? '' : others, c.kind === 'private' && c.people && c.people.indexOf('You') < 0 ? 'private' : ''].filter(Boolean).join(' · ')) +
    (waits ? ' · <span' + (/\byou\b/.test(waits) ? ' class="sd-amber"' : '') + '>' + homeText(waits.replace(/^W/, 'w')) + '</span>' : '') + (c.state === 'finished' ? ' · finished' : '') + '</p></div>' + end;
}
// Who gets what is written, said before it is sent: the people named with @ (also somebody who is not in it yet, who is added),
// else those who wait for you, else the one other person, else everyone in it. A name nobody has, or words no one would get,
// are not sent: the line says so and the words stay. fresh: a new conversation, where the words go to all in it.
function convoWho(text, c, all, fresh) {
  var t = String(text || ''), members = (c.people || []).filter(function(n) { return n !== 'You'; }), out = { ok: true, to: [], added: [], line: '' };
  if (!t.trim()) return out;
  var named = convoNamed(t, c.people), lower = function(n) { return n.toLowerCase(); }, known = members.concat((all || []).map(function(p) { return p.name; }));
  var bad = [], re = /(^|[\s(])@([\w-]+)(?![\w-]|[\/.:]\w)/g, m;   // @types/node is code, not a name
  while ((m = re.exec(t))) {
    var tok = m[2].replace(/-+$/, ''), hit = known.filter(function(n) { return lower(n) === lower(tok); })[0];
    if (!hit) { if (bad.indexOf(tok) < 0) bad.push(tok); }
    else if (hit && members.indexOf(hit) < 0 && out.added.indexOf(hit) < 0) out.added.push(hit);
  }
  if (bad.length) { out.ok = false; out.line = 'There is nobody called ' + bad.join(' or ') + '.'; return out; }
  out.to = named.concat(out.added);
  if (out.to.length) { out.line = 'Goes to ' + convoNames(out.to, 6).replace(/, ([^,]*)$/, ' and $1') + (out.added.length ? '. ' + convoNames(out.added, 6).replace(/, ([^,]*)$/, ' and $1') + ' will be added.' : ''); return out; }
  // no name: the server decides by the same rule (names is then empty, so nobody owes an answer they were not asked for)
  // `answers` are the questions the line says it answers: the server answers those, and says so if somebody did already;
  // an empty list is a note that answers nothing; undefined leaves it to the server (questions older than what is loaded)
  var and = function(list) { return convoNames(list, 6).replace(/, ([^,]*)$/, ' and $1'); }, askers = [], asks = [];
  if (!fresh) (c.items || []).forEach(function(x) { if (x.ask && (x.open_for || []).indexOf('You') >= 0 && members.indexOf(String(x.from)) >= 0) { asks.push(x.id); if (askers.indexOf(String(x.from)) < 0) askers.push(String(x.from)); } });
  if (askers.length) { out.answers = asks; out.line = 'Answers ' + and(askers); return out; }
  if (!fresh && (c.waiting || []).some(function(w) { return w.person === 'You'; })) { out.line = 'Answers whoever waits for you'; return out; }
  if (!fresh) out.answers = [];
  if (c.kind === 'project') { out.line = 'Goes to everyone in ' + (c.project || 'the project'); return out; }
  if (members.length === 1 || (fresh && members.length)) { out.to = members; out.line = 'Goes to ' + and(members); return out; }
  if (members.length) { out.line = 'Goes to everyone here'; return out; }
  out.ok = false; out.line = 'Nobody is in this conversation. Name who it is for with @.'; return out;
}
function convoNamesHtml(text, caret, c) {
  var m = /(?:^|[\s(])@([\w-]*)$/.exec(String(text).slice(0, caret)); if (!m) return '';
  var hits = (c.people || []).filter(function(n) { return n !== 'You' && n.toLowerCase().indexOf(m[1].toLowerCase()) === 0 && n.toLowerCase() !== m[1].toLowerCase(); }).slice(0, 8);
  return hits.map(function(n) { return '<button type="button" class="sd-act" data-convo-name="' + homeText(n) + '">@' + homeText(n) + '</button>'; }).join('');
}

// ── A new one ───────────────────────────────────────────────────────────────
// With whom (the project of the level you are on first, and everyone in it as one choice), what it is about, and the words.
function convoFresh(sc) { return { with: sc && sc.kind === 'agent' && sc.name ? [sc.name] : [], everyone: '', about: '', home: sc ? sc.kind === 'project' ? sc.id : sc.project || '' : '' }; }
function convoFreshAs(f, all) {   // as a conversation, so the line that says who is called reads the same
  return { kind: f.everyone ? 'project' : 'private', project: f.everyone || '', people: f.everyone ? (all || []).filter(function(p) { return p.project === f.everyone; }).map(function(p) { return p.name; }) : f.with };
}
function convoFreshHtml(f, all, wrong, live) {   // live: the projects where agents run now; the others are one press away
  var by = {}; (all || []).forEach(function(p) { if (p.project) (by[p.project] = by[p.project] || []).push(p.name); });
  var chip = function(kind, val, label, on) { return '<button type="button" class="rm-chip" data-convo-pick="' + kind + '" data-who="' + homeText(val) + '" aria-pressed="' + on + '">' + homeText(label) + '</button>'; };
  var near = function(p) { return p === f.home || (live || []).indexOf(p) >= 0 || p === f.everyone || by[p].some(function(n) { return f.with.indexOf(n) >= 0; }); };
  var order = Object.keys(by).sort(function(a, b) { return (b === f.home) - (a === f.home) || near(b) - near(a) || a.localeCompare(b); }), far = order.filter(function(p) { return !near(p); }).length;
  if (!f.wide && far < order.length) order = order.filter(near); else far = 0;
  return '<div class="rm-new">' + (f.everyone ? '' : '<label for="rm-about">What it is about</label><input id="rm-about" type="text" maxlength="110" autocomplete="off" placeholder="One short sentence">') + '<h3>With</h3>' + (order.length ? order.map(function(p) {
    return '<div class="rm-pick" role="group" aria-label="' + homeText(p) + '"><span>' + homeText(p) + '</span><div>' + (by[p].length > 1 ? chip('all', p, 'Everyone', f.everyone === p) : '') + by[p].map(function(n) { return chip('one', n, n, f.with.indexOf(n) >= 0); }).join('') + '</div></div>';
  }).join('') : '<p class="home-quiet">' + homeText(wrong || 'Reading who there is…') + '</p>') +
    (f.everyone ? '<p class="home-quiet">This goes into the one conversation of everyone in ' + homeText(f.everyone) + '.</p>' : '') + (far ? '<button type="button" class="sd-act" data-convo-pick="wide" data-who="">' + far + (far === 1 ? ' more project' : ' more projects') + '</button>' : '') + '</div>';
}
function convoFreshCall(f, text, all) {
  if (f.everyone) return text.trim() ? convoWho(text, convoFreshAs(f, all), all, true) : null;
  return f.with.length && text.trim() ? convoWho(text, convoFreshAs(f, all), all, true) : null;
}

// ── On the page ─────────────────────────────────────────────────────────────
function convoEl(cls) { return document.querySelector('#convo ' + cls); }
function convoPut(cls, html) { var el = convoEl(cls); if (!el || CONVOS.sig[cls] === html) return false; el.innerHTML = html; CONVOS.sig[cls] = html; return true; }
function convoFrame() {
  var chat = document.querySelector('.talk-chat'); if (!chat) return null;
  var el = document.getElementById('convo'); if (el) return el;
  el = document.createElement('section'); el.id = 'convo'; el.className = 'rm'; el.setAttribute('aria-labelledby', 'rm-title'); el.tabIndex = -1;
  el.innerHTML = '<header class="rm-head"></header><div class="rm-flow" tabindex="0" aria-label="Messages"></div><form class="rm-box" data-convo-form><div class="rm-names"></div><p class="rm-fin" hidden></p><div class="rm-field"><textarea id="rm-write" rows="1" aria-label="Write here" placeholder="Write here"></textarea><button type="submit" class="ov-send" aria-label="Send" title="Send (Enter)">↑</button></div><p class="rm-call" role="status"></p></form>';
  chat.appendChild(el); CONVOS.sig = {}; return el;
}
function convoPaint(end) {
  if (!CONVOS.open || !convoFrame()) return;
  var c = CONVOS.data, now = typeof netNow === 'function' ? netNow() : Date.now(), flow = convoEl('.rm-flow'), box = convoEl('#rm-write');
  if (CONVOS.open === 'new') {
    var f = CONVOS.fresh; convoEl('.rm-box').hidden = false; convoEl('.rm-fin').hidden = true;
    convoPut('.rm-head', '<button type="button" class="hd-icon" data-convo-do="close" aria-label="Close" title="Close (Esc)">‹</button><div class="rm-h"><h2 id="rm-title">New conversation</h2></div>');
    var about = document.getElementById('rm-about'), had = about && about === document.activeElement, on = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.convoPick ? [document.activeElement.dataset.convoPick, document.activeElement.dataset.who] : null;
    if (convoPut('.rm-flow', convoFreshHtml(f, CONVOS.all, CONVOS.error, (typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.sessions || []).map(function(s) { return s.project; })))) {
      about = document.getElementById('rm-about'); if (about) { about.value = f.about; if (had) about.focus(); }
      if (on) { var again = convoEl('[data-convo-pick="' + on[0] + '"][data-who="' + CSS.escape(on[1]) + '"]'); if (again) again.focus({ preventScroll: true }); }
    }
    if (document.activeElement !== box && box.value !== (CONVOS.drafts.new || '')) box.value = CONVOS.drafts.new || '';
    box.readOnly = CONVOS.busy; convoType(); return;
  }
  if (!c) { convoPut('.rm-head', '<button type="button" class="hd-icon" data-convo-do="close" aria-label="Close this conversation">‹</button><div class="rm-h"><h2 id="rm-title">' + (CONVOS.error ? 'This conversation could not be read' : 'Opening…') + '</h2></div>'); convoPut('.rm-flow', CONVOS.error ? '<p class="home-quiet" role="alert">' + homeText(CONVOS.error) + ' <button type="button" class="sd-act" data-convo-do="again">Try again</button></p>' : ''); convoEl('.rm-box').hidden = true; return; }
  convoEl('.rm-box').hidden = false;
  var low = flow.scrollHeight - flow.scrollTop - flow.clientHeight < 60, picked = String(getSelection() || '') && flow.contains(getSelection().anchorNode);
  convoPut('.rm-head', convoHeadHtml(c)); var fin = convoEl('.rm-fin'); if (fin) { fin.hidden = c.state !== 'finished'; fin.textContent = c.state === 'finished' ? 'Finished. Writing opens it again.' : ''; }
  var on = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.convoTbox, at = on ? document.activeElement.selectionStart : 0;
  if (!picked && convoPut('.rm-flow', convoFlowHtml(c, now))) {
    if (end || low) flow.scrollTop = flow.scrollHeight;
    flow.querySelectorAll('[data-convo-tbox]').forEach(function(t) { var d = CONVOS.drafts['t' + t.dataset.convoTbox]; if (d) { t.value = d; if (typeof sideGrow === 'function') sideGrow(t); } });
    if (on) { var again = flow.querySelector('[data-convo-tbox="' + CSS.escape(on) + '"]'); if (again) { again.focus({ preventScroll: true }); again.setSelectionRange(at, at); } }
  }
  convoNeed(c);
  if (document.activeElement !== box && box.value !== (CONVOS.drafts[CONVOS.open] || '')) box.value = CONVOS.drafts[CONVOS.open] || '';
  box.readOnly = CONVOS.busy; convoType();
}
// The messages of a thread that stands open are read when the first window of the conversation did not hold them all.
function convoNeed(c) {
  if (!convoThreaded(c)) return;
  c.threads.slice(0, CONVOS.tshown).forEach(function(t, i) { if (convoThreadOpen(t, i) && convoThreadMsgs(c, t).length < t.count && CONVOS.tasked[t.id] !== t.count && CONVOS.tasked[t.id] !== 'fail') convoThreadLoad(t.id, t.count); });
}
async function convoThreadLoad(tid, count) {
  var id = CONVOS.open; CONVOS.tasked[tid] = count;
  try { var got = await netJson('/conversations/' + encodeURIComponent(id) + '?thread=' + encodeURIComponent(tid) + '&limit=100'); if (CONVOS.open !== id) return; CONVOS.tmsgs[tid] = got.items; }
  catch (e) { if (CONVOS.open !== id) return; CONVOS.tasked[tid] = 'fail'; }
  convoPaint();
}
// The foot of the page starts a new thread: to the other person, or in a larger one to everyone, never an answer to one that waits.
function convoNewWho(text, c, all) {
  var w = convoWho(text, c, all); if (!w.ok || !convoThreaded(c) || w.to.length) return w;
  var members = (c.people || []).filter(function(n) { return n !== 'You'; }), and = function(list) { return convoNames(list, 6).replace(/, ([^,]*)$/, ' and $1'); };
  if (c.kind !== 'project' && members.length) { w.to = members; w.answers = undefined; w.line = 'A new thread with ' + and(members); }
  else { w.answers = []; w.line = c.kind === 'project' ? 'Goes to everyone in ' + (c.project || 'the project') : w.line; }
  return w;
}
function convoType() {
  var fresh = CONVOS.open === 'new' ? CONVOS.fresh : null, box = convoEl('#rm-write'), c = fresh ? convoFreshAs(fresh, CONVOS.all) : CONVOS.data; if (!box || !c) return;
  if (typeof sideGrow === 'function') sideGrow(box);
  convoPut('.rm-names', document.activeElement === box ? convoNamesHtml(box.value, box.selectionStart, c) : '');
  var who = CONVOS.said || CONVOS.busy ? null : fresh ? convoFreshCall(fresh, box.value, CONVOS.all) : box.value.trim() ? convoNewWho(box.value, c, CONVOS.all) : null;
  var line = CONVOS.said ? CONVOS.said : who && who.line ? { ok: who.ok, text: who.line } : null;
  convoPut('.rm-call', line ? '<span class="' + (line.ok ? '' : 'rm-bad') + '" title="' + homeText(line.text) + '">' + homeText(line.text) + '</span>' : CONVOS.busy ? 'Sending…' : '');
}
async function convoRead(end) {
  var id = CONVOS.open, turn = ++CONVOS.turn; if (!id || id === 'new') return;
  try {
    var got = await netJson('/conversations/' + encodeURIComponent(id)); if (turn !== CONVOS.turn || CONVOS.open !== id) return;
    // earlier messages that were asked for stay when the newest are read again
    if (CONVOS.data && CONVOS.data.items.length && got.items.length) { var first = String(got.items[0].id), at = CONVOS.data.items.findIndex(function(m) { return String(m.id) === first; }); if (at > 0) { got.items = CONVOS.data.items.slice(0, at).concat(got.items); got.older = CONVOS.data.older; } }
    if (got.merged_from && String(got.id) !== id) CONVOS.open = String(got.id);   // a joined one opens the one it was joined into
    CONVOS.data = got; CONVOS.error = '';
  } catch (e) { if (turn !== CONVOS.turn || CONVOS.open !== id) return; CONVOS.error = (e && e.message) || 'The console did not answer.'; }
  convoPaint(end);
}
function convoOpen(id) {
  var own = null; Object.keys(CONVOS.read).forEach(function(k) { ((CONVOS.read[k] || {}).items || []).forEach(function(c) { if (String(c.id) === String(id)) own = c; }); });
  if (own && own.kind === 'project' && typeof talkOpenProject === 'function') { convoClose(true); talkOpenProject(own.project); return; }   // a project is its own page
  if (typeof fileClose === 'function') fileClose(true);   // one thing at a time stands in the middle
  id = String(id); CONVOS.back = document.activeElement && document.activeElement.closest('[data-convo]') ? id : null;
  CONVOS.open = id; CONVOS.data = null; CONVOS.error = ''; CONVOS.said = null; CONVOS.busy = false; CONVOS.unfolded = {}; CONVOS.topen = {}; CONVOS.tshown = 8; CONVOS.tmsgs = {}; CONVOS.tasked = {}; CONVOS.tsaid = null;
  if (id === 'new') { CONVOS.fresh = convoFresh(DET.scope); if (convoFrame()) convoEl('.rm-flow').scrollTop = 0; convosAll(); } else if (!CONVOS.all) convosAll();
  if (typeof matchMedia === 'function' && matchMedia('(max-width: 720px)').matches) { DET.userOpen = false; if (typeof detLayout === 'function') detLayout(); }   // a phone shows one thing at a time
  convoPaint(); var el = document.getElementById('convo'); if (el) el.focus({ preventScroll: true });
  if (typeof detPaint === 'function') detPaint(true); if (typeof talkAddressPush === 'function') talkAddressPush();
  clearInterval(CONVOS.timer); CONVOS.timer = setInterval(function() { if (CONVOS.open && !document.hidden) { if (document.getElementById('convo')) convoRead(); else convoClose(true); } }, 8000);
  return convoRead(true);
}
// quiet: something else is being opened, which draws and says its own address
function convoClose(quiet) {
  if (!CONVOS.open) return; clearInterval(CONVOS.timer); CONVOS.open = null; CONVOS.data = null; CONVOS.turn++;
  var el = document.getElementById('convo'); if (el) el.remove(); if (quiet) return;
  if (typeof matchMedia === 'function' && matchMedia('(max-width: 720px)').matches) { DET.userOpen = true; if (typeof detLayout === 'function') detLayout(); }
  if (typeof detPaint === 'function') detPaint(true); if (typeof talkAddressPush === 'function') talkAddressPush();
  var back = CONVOS.back && document.querySelector('[data-convo="' + CSS.escape(CONVOS.back) + '"]'); if (back) back.focus({ preventScroll: true });
}
async function convoOlder() {
  var id = CONVOS.open, c = CONVOS.data; if (!c || !c.older) return;
  try {
    var got = await netJson('/conversations/' + encodeURIComponent(id) + '?before=' + encodeURIComponent(c.older)); if (CONVOS.open !== id) return;
    var flow = convoEl('.rm-flow'), from = flow.scrollHeight - flow.scrollTop; CONVOS.data.items = got.items.concat(CONVOS.data.items); CONVOS.data.older = got.older; convoPaint(); flow.scrollTop = flow.scrollHeight - from;
  } catch (e) { CONVOS.said = { ok: false, text: (e && e.message) || 'The earlier messages could not be read.' }; convoType(); }
}
async function convosAll() {   // who there is to write to
  try { CONVOS.all = (await netJson('/messages/people')).people; CONVOS.error = ''; } catch (e) { CONVOS.error = 'Who there is could not be read. ' + ((e && e.message) || ''); }
  if (CONVOS.open === 'new') convoPaint(); else if (CONVOS.open) convoType();
}
async function convoStart() {
  var f = CONVOS.fresh, box = convoEl('#rm-write'), text = box.value.trim(), miss = !f.everyone && !f.with.length ? 'Pick who it is with.' : !f.everyone && !f.about.trim() ? 'Say what it is about.' : !text ? 'Write something first.' : '';
  if (CONVOS.busy) return; if (miss) { CONVOS.said = { ok: false, text: miss }; convoType(); if (/about/.test(miss)) document.getElementById('rm-about').focus(); return; }
  var who = convoWho(text, convoFreshAs(f, CONVOS.all), CONVOS.all, true);
  if (!who.ok) { CONVOS.said = { ok: false, text: who.line }; convoType(); return; }
  CONVOS.busy = true; CONVOS.said = null; convoPaint();
  var out = await homePost('/conversations', { title: f.everyone ? '' : f.about.trim(), people: f.everyone ? convoNamed(text, convoFreshAs(f, CONVOS.all).people).concat(who.added) : f.with.concat(who.added), text: text, project: f.everyone || f.home || null, everyone: !!f.everyone });
  CONVOS.busy = false;
  if (out.ok) { delete CONVOS.drafts.new; convosAgain(); if (CONVOS.open === 'new') convoOpen(out.id); return; }
  if (CONVOS.open === 'new') { CONVOS.said = { ok: false, text: 'Not sent. ' + (out.detail || 'The console did not say why.') }; convoPaint(); }   // the words stay
}
async function convosAgain() { if (!DET.scope) return; try { await convosLoad(DET.scope); } catch (e) { /* the next quiet read shows it */ } if (typeof detPaint === 'function') detPaint(); }
async function convoState(state) {
  var id = CONVOS.open; if (!CONVOS.data || CONVOS.busy) return; CONVOS.busy = true;
  var out = await homePost('/conversations/' + encodeURIComponent(id) + '/state', { state: state }); CONVOS.busy = false;
  if (CONVOS.open === id) { CONVOS.said = out.ok ? null : { ok: false, text: 'That did not work. ' + (out.detail || '') }; await convoRead(); }
  if (out.ok) convosAgain();
}
// What an answer settled is read again from the server at once, nothing is guessed on the page: the list of what needs you,
// the open work, the questions of the overview and the count on the bar. A read that fails leaves what stood there.
async function convoReread() {
  var calls = [];
  if (typeof detLoad === 'function' && typeof DET !== 'undefined' && DET.scope) calls.push(detLoad);
  if (typeof ovLoad === 'function') calls.push(function() { return ovLoad(true); });
  if (typeof chinRead === 'function') calls.push(function() { return typeof CHIN !== 'undefined' && CHIN.reading ? new Promise(function(done) { setTimeout(done, 600); }).then(chinRead) : chinRead(); });
  if (typeof crewTick === 'function') calls.push(function() { if (typeof CREW !== 'undefined') CREW.countedAt = 0; return crewTick(); });
  await Promise.all(calls.map(function(f) { try { return Promise.resolve(f()).catch(function() { /* the old number stays */ }); } catch (e) { return null; } }));
}
async function convoSend() {
  if (CONVOS.open === 'new') return convoStart();
  var id = CONVOS.open, box = convoEl('#rm-write'), c = CONVOS.data, text = box ? box.value.trim() : ''; if (!c || CONVOS.busy) return;
  if (!text) { CONVOS.said = { ok: false, text: 'Write something first.' }; convoType(); return; }
  var who = convoNewWho(text, c, CONVOS.all);
  if (!who.ok) { CONVOS.said = { ok: false, text: who.line }; convoType(); return; }   // not sent: the words stay in the box
  CONVOS.busy = true; CONVOS.said = null; convoPaint();
  var out = await homePost('/conversations/' + encodeURIComponent(id) + '/write', Object.assign({ text: text, to: who.to }, who.answers ? { answers: who.answers } : {}));
  CONVOS.busy = false;
  if (out.ok) { delete CONVOS.drafts[id]; if (CONVOS.open === id) { box.value = ''; CONVOS.said = Array.isArray(out.told) && out.told.length ? { ok: true, text: 'Went to ' + convoNames(out.told, 6).replace(/, ([^,]*)$/, ' and $1') + (Array.isArray(out.added) && out.added.length ? '. ' + convoNames(out.added, 6).replace(/, ([^,]*)$/, ' and $1') + (out.added.length === 1 ? ' was added.' : ' were added.') : '.') } : null; await convoRead(true); box.focus(); } if (DET.scope) { try { await convosLoad(DET.scope); } catch (e) { /* the next quiet read shows it */ } detPaint(); } convoReread(); return; }
  if (CONVOS.open === id) { CONVOS.said = { ok: false, text: 'Not sent. ' + (out.detail || 'The console did not say why.') }; convoPaint(); convoRead(); convoReread(); }   // the words stay in the box; what changed meanwhile is read
}
// Words typed under a thread go into that thread: they answer what it asks of you, else they are a reply to its last message.
async function convoThreadSend(tid) {
  var id = CONVOS.open, c = CONVOS.data, box = convoEl('[data-convo-tbox="' + CSS.escape(String(tid)) + '"]'), text = box ? box.value.trim() : ''; if (!c || CONVOS.busy) return;
  var say = function(ok, t) { CONVOS.tsaid = { id: tid, ok: ok, text: t }; convoPaint(); };
  if (!text) return say(false, 'Write something first.');
  var who = convoWho(text, c, CONVOS.all); if (!who.ok) return say(false, who.line);
  var t = (c.threads || []).filter(function(x) { return String(x.id) === String(tid); })[0], asks = t ? convoThreadYou(c, t) : [];
  CONVOS.busy = true; CONVOS.tsaid = null;
  var out = await homePost('/conversations/' + encodeURIComponent(id) + '/write', Object.assign({ text: text, to: who.to, thread: Number(tid) }, asks.length ? { answers: asks } : {}));
  CONVOS.busy = false;
  if (out.ok) { delete CONVOS.drafts['t' + tid]; if (box) box.value = ''; delete CONVOS.tasked[tid]; delete CONVOS.tmsgs[tid]; if (CONVOS.open === id) await convoRead(); if (DET.scope) { try { await convosLoad(DET.scope); } catch (e) { /* the next quiet read shows it */ } detPaint(); } convoReread(); return; }
  if (CONVOS.open === id) { say(false, 'Not sent. ' + (out.detail || 'The console did not say why.')); convoRead(); convoReread(); }   // the words stay
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var t = e.target.closest && e.target.closest('[data-convo], [data-convo-do], [data-convo-name], [data-convo-pick]'); if (!t) return; var d = t.dataset;
    if (d.convo) convoOpen(d.convo); else if (d.convoDo === 'close') convoClose(); else if (d.convoDo === 'older') convoOlder(); else if (d.convoDo === 'thread') { CONVOS.topen[d.thread] = d.open !== 'true'; convoPaint(); } else if (d.convoDo === 'threads-more') { var fl = convoEl('.rm-flow'), keep = fl.scrollHeight - fl.scrollTop; CONVOS.tshown += CONVO_THREADS_MORE; convoPaint(); fl.scrollTop = fl.scrollHeight - keep; } else if (d.convoDo === 'again') convoRead(true); else if (d.convoDo === 'finish' || d.convoDo === 'reopen') convoState(d.convoDo === 'finish' ? 'finished' : 'open');
    else if (d.convoPick) {
      var f = CONVOS.fresh, w = d.who; CONVOS.said = null;
      if (d.convoPick === 'wide') f.wide = true; else if (d.convoPick === 'all') { f.everyone = f.everyone === w ? '' : w; f.with = []; } else { f.everyone = ''; f.with = f.with.indexOf(w) >= 0 ? f.with.filter(function(n) { return n !== w; }) : f.with.concat(w); }
      convoPaint();
    }
    else if (d.convoName) { var box = convoEl('#rm-write'), at = box.selectionStart, start = box.value.slice(0, at).replace(/@[\w-]*$/, '@' + d.convoName + ' '); box.value = start + box.value.slice(at); CONVOS.drafts[CONVOS.open] = box.value; box.focus(); box.setSelectionRange(start.length, start.length); convoType(); }
  });
  document.addEventListener('submit', function(e) { if (e.target.matches('[data-convo-form]')) { e.preventDefault(); convoSend(); } else if (e.target.matches('[data-convo-tform]')) { e.preventDefault(); convoThreadSend(e.target.dataset.convoTform); } });
  document.addEventListener('input', function(e) { if (e.target.id === 'rm-about') { CONVOS.fresh.about = e.target.value; CONVOS.said = null; convoType(); } if (e.target.id === 'rm-write') { CONVOS.drafts[CONVOS.open] = e.target.value; CONVOS.said = null; convoType(); } if (e.target.dataset && e.target.dataset.convoTbox) { CONVOS.drafts['t' + e.target.dataset.convoTbox] = e.target.value; CONVOS.tsaid = null; var tc = e.target.closest('form').querySelector('.rm-tcall'); if (tc) { tc.textContent = ''; tc.classList.remove('rm-bad'); } if (typeof sideGrow === 'function') sideGrow(e.target); } });
  document.addEventListener('toggle', function(e) { var k = e.target.dataset && e.target.dataset.convoMore; if (k) CONVOS.unfolded[k] = e.target.open; }, true);
  document.addEventListener('keydown', function(e) {
    if (!CONVOS.open || !e.target.closest || !e.target.closest('#convo')) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); convoClose(); return; }
    var phone = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;   // there Enter is a new line, the round button sends
    if (e.target.id === 'rm-about' && e.key === 'Enter') { e.preventDefault(); convoEl('#rm-write').focus(); return; }
    if (e.target.dataset && e.target.dataset.convoTbox && e.key === 'Enter' && !e.shiftKey && !e.isComposing && !phone) { e.preventDefault(); convoThreadSend(e.target.dataset.convoTbox); return; }
    if (e.target.id === 'rm-write' && e.key === 'Enter' && !e.shiftKey && !e.isComposing && !phone) { e.preventDefault(); convoSend(); }
  }, true);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { CONVOS, CONVO_PARTS, convosPath, convosBy, convoIsOpen, convoTitle, convoWaits, convoEntryHtml, convoRuns, convoSay, convoNotice, convoWords, convoNamed, convoRight, convoDay, convoMsgHtml, convoFlowHtml, convoHeadHtml, convoWho, convoReread, convoNamesHtml, convosLoad, convoFresh, convoFreshHtml, convoFreshCall, convoThreaded, convoThreadsHtml, convoThreadHtml, convoNewWho, convoThreadMsgs, convoTurnsHtml };
if (typeof module !== 'undefined' && module.exports) Object.assign(module.exports, { convosCount, convoYouCount, convoPairOnly, convoNames });
