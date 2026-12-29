/* A project's page: everything said in the project, in time order, like a chat.
 *
 * What was said to or by the operator stands in full: a question carries a small word, "Question"; what agents say to
 * each other is one title line that opens to the whole text and its replies; one message to several agents stands
 * once, "to A, B, C". A topic is the replies under its first message. The newest stand at the foot; older ones are
 * read as the page is scrolled up (no pager). The box at the foot says to whom it goes, and that is changed by a press
 * or by @name; with a question picked, it answers that question.
 *
 * From GET /projects/{name}/conversation (the number) and GET /conversations/{number} (the messages). overview.js calls
 * projectPaint() when a project is on show, in place of its own flow. */
const PP = { project: '', id: 0, items: [], older: null, total: 0, name: {}, ready: false, busy: false, pick: null, later: null, to: null, drafts: {}, said: null, timer: 0, sig: '', loading: false, at: 0, follow: true, user: false, ids: {}, seen: {}, gen: 0, top: null };
const PP_SAME_MIN = 5;   // the same words from one sender within this many minutes are one message to several
const PP_SHORT = 600;   // a message of the operator's is shown whole up to here, longer ones keep their first words in sight

function ppEsc(s) { return typeof homeText === 'function' ? homeText(s) : String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
// The same words are drawn again and again (every paint, every return to a project): their markdown is made once.
const PP_MD = new Map();
function ppMd(t) {
  var key = String(t); if (PP_MD.has(key)) { var had = PP_MD.get(key); PP_MD.delete(key); PP_MD.set(key, had); return had; }
  var out = typeof talkMarkdown === 'function' ? talkMarkdown(key) : '<p>' + ppEsc(key) + '</p>';
  PP_MD.set(key, out); if (PP_MD.size > 600) PP_MD.delete(PP_MD.keys().next().value);
  return out;
}
function ppFirst(m, names) { if (m.line) return m.line; return typeof lineTitle === 'function' ? lineTitle(m.headline || m.text, names || PP.names) : String(m.headline || m.text || '').split('\n')[0].slice(0, 140); }
function ppToWords(m) { var to = (m.to || []).filter(function(n) { return !/^Everyone/.test(n); }); return to.length ? 'to ' + to.map(function(n) { return n === 'You' ? 'you' : n; }).join(', ') : ''; }
function ppAbout(m) { return m.from === 'You' || (m.to || []).indexOf('You') >= 0; }   // said to or by the operator
function ppWhen(at, now) { return typeof homeAgo === 'function' ? homeAgo(at, now) : String(at || ''); }

// The roots in time order, each with the replies under it. A reply whose first message is not loaded stands as its own.
function ppThreads(items) {
  var roots = [], by = {};
  (items || []).forEach(function(m) { if (m.event) return; var root = m.thread != null && m.thread !== m.id ? by[m.thread] : null; if (root) root.replies.push(m); else { var r = { m: m, replies: [] }; by[m.id] = r; roots.push(r); } });
  // a thread stands where its last word was said, so an answer to an old message is at the foot
  return ppJoined(roots).sort(function(a, b) { return ppLast(a).id - ppLast(b).id; });
}
function ppLast(t) { return t.replies.length ? t.replies.reduce(function(m, r) { return r.id > m.id ? r : m; }, t.m) : t.m; }
// The same words sent one by one to several agents stand once, "to A, B, C", with every reply beneath. The data is left alone.
function ppJoined(roots) {
  var out = [];
  roots.forEach(function(r) {
    var key = r.m.from + '|' + String(r.m.text || '').trim(), at = Date.parse(r.m.at), same = null;
    for (var i = out.length - 1; i >= 0 && !same; i--) { var o = out[i]; if (o.key === key && Math.abs(at - o.at) <= PP_SAME_MIN * 60000) same = o; else if (at - o.at > PP_SAME_MIN * 60000) break; }
    if (same) { same.r.m = Object.assign({}, same.r.m, { to: same.r.m.to.concat((r.m.to || []).filter(function(n) { return same.r.m.to.indexOf(n) < 0; })) }); same.r.replies = same.r.replies.concat(r.replies).sort(function(a, b) { return Number(a.id) - Number(b.id); }); }
    else out.push({ key: key, at: at, r: r });
  });
  return out.map(function(o) { return o.r; });
}
function ppDay(at, now) {
  var d = new Date(at), n = new Date(now), day = function(x) { return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime(); }, gone = Math.round((day(n) - day(d)) / 864e5);
  return gone === 0 ? 'Today' : gone === 1 ? 'Yesterday' : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: d.getFullYear() === n.getFullYear() ? undefined : 'numeric' });
}
function ppWord(m) { return m.ask && (m.open_for || []).indexOf('You') >= 0 ? '<span class="rm-word ask">Question</span>' : ''; }
// the four times a question can be put off until, as on Global
function ppLaterHtml(key) {
  return '<div class="ov-later" role="group" aria-label="Put it off until">' + [['evening', 'this evening'], ['tomorrow', 'tomorrow'], ['week', 'next week'], ['change', 'when it changes']].map(function(w) {
    return '<button type="button" class="ov-word" data-pp="when" data-id="' + key + '" data-when="' + w[0] + '">' + w[1] + '</button>'; }).join('') + '</div>';
}
function ppFullHtml(t, now) {
  var m = t.m, key = ppEsc(String(m.id)), picked = PP.pick === m.id, q = m.ask && (m.open_for || []).indexOf('You') >= 0;
  var body = String(m.text || ''), head = (m.headline && body.indexOf(m.headline) !== 0 ? '<p class="pp-t">' + ppEsc(m.headline) + '</p>' : '');
  var shown = body.length > PP_SHORT && !PP.open[m.id] ? ppMd(body.slice(0, PP_SHORT).replace(/\s+\S*$/, '') + '…') + '<button type="button" class="pp-more" data-pp="open" data-id="' + key + '">Read all</button>' : ppMd(body);
  return '<article class="talk-turn ' + (m.from === 'You' ? 'you' : 'agent') + ' pp-msg' + (picked ? ' picked' : '') + '" id="pp-' + key + '"><header>' + ppEsc(m.from) + ' <span class="talk-when">' + ppEsc([ppToWords(m), ppWhen(m.at, now)].filter(Boolean).join(' · ')) + '</span> ' + ppWord(m) + '</header>' + head + shown +
    t.replies.map(function(r) { return '<div class="pp-re"><b>' + ppEsc(r.from) + '</b> <span class="talk-when">' + ppEsc(ppWhen(r.at, now)) + '</span>' + ppMd(r.text) + '</div>'; }).join('') +
    '<div class="pp-acts"><button type="button" class="ov-word" data-story="message:' + key + '">Story</button>' + (q ? '<button type="button" class="ov-word" data-pp="pick" data-id="' + key + '" aria-pressed="' + picked + '">' + (picked ? 'Answering' : 'Answer') + '</button><button type="button" class="ov-word" data-pp="decide" data-id="' + key + '"' + (PP.busy ? ' disabled' : '') + '>You decide</button><button type="button" class="ov-word" data-pp="later" data-id="' + key + '" aria-expanded="' + (PP.later === m.id) + '">Later</button>' : '') + '</div>' + (q && PP.later === m.id ? ppLaterHtml(key) : '') + '</article>';
}
function ppLineHtml(t, now) {
  var m = t.m, n = t.replies.length, open = PP.open[m.id] ? ' open' : '';
  return '<details class="rm-line pp-line" data-pp-id="' + ppEsc(String(m.id)) + '"' + open + '><summary><b class="pp-who">' + ppEsc(m.from) + '</b><span class="pp-to">' + ppEsc(ppToWords(m)) + '</span><span class="rm-t">' + ppEsc(ppFirst(m)) + '</span><span class="rm-m">' + ppEsc((n ? n + (n === 1 ? ' reply' : ' replies') + ', newest from ' + ppLast(t).from + ' · ' : '') + ppWhen(ppLast(t).at, now)) + '</span></summary><div class="rm-body">' +
    ppMd(m.text) + t.replies.map(function(r) { return '<div class="pp-re"><b>' + ppEsc(r.from) + '</b> <span class="talk-when">' + ppEsc(ppWhen(r.at, now)) + '</span>' + ppMd(r.text) + '</div>'; }).join('') +
    '<button type="button" class="pp-more" data-story="message:' + ppEsc(String(m.id)) + '">Story</button></div></details>';
}
// Lines between the same agents that follow each other, within a few hours of one another on one day, stand as one line that
// opens to every one of them (each opens in turn to its text and its replies). Nothing is left out; the first line is the title.
const PP_RUN_GAP = 3 * 3600000;
function ppPair(m) { var s = {}; [m.from].concat(m.to || []).forEach(function(n) { if (n && !/^Everyone/.test(n)) s[String(n).toLowerCase()] = String(n); }); return Object.keys(s).sort().join('|'); }
function ppRuns(threads, now) {
  var out = [];
  threads.forEach(function(t) {
    if (ppAbout(t.m) || t.replies.some(ppAbout)) { out.push({ one: t }); return; }
    var key = ppPair(t.m), prev = out[out.length - 1], at = Date.parse(ppLast(t).at);
    var last = prev && prev.list ? prev.list[prev.list.length - 1] : null;
    if (last && prev.key === key && key.indexOf('|') > 0 && at - Date.parse(ppLast(last).at) <= PP_RUN_GAP && ppDay(ppLast(last).at, now) === ppDay(ppLast(t).at, now)) prev.list.push(t);
    else out.push({ key: key, list: [t] });
  });
  return out;
}
function ppRunHtml(list, now) {
  var first = list[0], last = ppLast(list[list.length - 1]), n = list.reduce(function(a, t) { return a + 1 + t.replies.length; }, 0), open = PP.open[-first.m.id] ? ' open' : '';
  var who = ppPair(first.m).split('|').map(function(k) { return [first.m.from].concat(first.m.to || []).filter(function(x) { return String(x).toLowerCase() === k; })[0] || k; }).join(' and ');
  return '<details class="rm-line pp-line pp-run" data-pp-id="-' + ppEsc(String(first.m.id)) + '"' + open + '><summary><b class="pp-who">' + ppEsc(who) + '</b><span class="rm-t">' + ppEsc(ppFirst(first.m)) + '</span><span class="rm-m">' +
    ppEsc(n + ' messages, newest from ' + last.from + ' · ' + ppWhen(last.at, now)) + '</span></summary><div class="rm-body">' + list.map(function(t) { return ppLineHtml(t, now); }).join('') + '</div></details>';
}
function ppFlowHtml(items, now) {
  PP.names = ppNames(items);
  var day = '', out = ppRuns(ppThreads(items), now).map(function(r) {
    var end = r.one ? ppLast(r.one) : ppLast(r.list[r.list.length - 1]), d = ppDay(end.at, now), line = d !== day ? '<p class="pp-day"><span>' + ppEsc(d) + '</span></p>' : ''; day = d;   // a thin line with the date between days
    return line + (r.one ? ppFullHtml(r.one, now) : r.list.length > 1 ? ppRunHtml(r.list, now) : ppLineHtml(r.list[0], now));
  }).join('');
  return out || '<p class="home-quiet">Nothing has been said in this project yet.</p>';
}
// Who the box writes to: the one last written to here, else the project's lead when it has one, else everyone in the project.
// `names` are the agents of the project; `lead` is the name of the one that leads the others here, or nothing.
function ppDefaultTo(items, names, lead) {
  for (var i = (items || []).length - 1; i >= 0; i--) { var m = items[i]; if (m.from === 'You' && (m.to || []).length) { var t = m.to.filter(function(n) { return names.indexOf(n) >= 0; }); if (t.length) return t; } }
  return lead && names.indexOf(lead) >= 0 ? [lead] : [];
}
// The one agent of a project that leads the others there (the list's own marks of who leads whom); with none or with two there is no lead.
function ppLead(sessions, roles, project) {
  var here = String(project || '').toLowerCase().replace(/^repo:/, ''), found = {};
  (sessions || []).forEach(function(s) {
    var r = roles && roles[s.id];
    if (s && s.name && r && r.role === 'leader' && String(s.project || '').toLowerCase().replace(/^repo:/, '') === here) found[s.name] = 1;
  });
  var all = Object.keys(found); return all.length === 1 ? all[0] : '';
}
function ppLeadNow() { return ppLead(typeof talkSessions === 'function' ? talkSessions() : [], typeof CREW !== 'undefined' ? CREW.roles : null, TALK.project || PP.project); }
// The agents the box can write to: those with a name. An agent without a name cannot be asked for, so it is left out.
function ppReachable(n) { return !!n && n !== 'You' && !/^Everyone/.test(n) && !/without a name|^An unnamed/i.test(n); }
// A program (a job, a deploy) writes to the project but cannot be written to: the server says so with its messages, so it is left out by that, not by a list of names.
function ppNames(items) {
  var s = {}, programs = {};
  (items || []).forEach(function(m) { if (m.program) programs[m.from] = 1; });
  var add = function(n) { if (ppReachable(n) && !programs[n]) s[n] = 1; };
  (items || []).forEach(function(m) { add(m.from); (m.to || []).forEach(add); });
  return Object.keys(s).sort();
}

// One line at the top: who is doing what in the project now, from the sessions the console lists. Each name opens that agent.
function ppCrew(sessions, project) {
  var here = String(project || '').toLowerCase().replace(/^repo:/, '');
  return (sessions || []).filter(function(s) { return s && s.name && String(s.project || '').toLowerCase().replace(/^repo:/, '') === here && (s.state === 'working' || s.state === 'awaiting' || s.state === 'waiting' || (s.state === 'idle' && s.open)); });
}
function ppCrewHtml(sessions, project) {
  var who = ppCrew(sessions, project); if (!who.length) return '';
  // each is cut at a whole word, and the line is led by a label, so nothing ends in the middle of a word or stands without saying what it is
  var cut = function(t) { t = String(t || ''); if (t.length <= 40) return t; var c = t.slice(0, 40).replace(/\s+\S*$/, '').replace(/[\s,;:.-]+$/, ''); return (c || t.slice(0, 40)) + '\u2026'; };
  return '<span class="pp-label">Right now</span>' + who.map(function(s) {
    var what = s.state === 'waiting' ? 'waits' + (s.line ? ': ' + cut(s.line) : '') : s.state === 'awaiting' ? markWords(s).toLowerCase() : s.state === 'idle' ? 'idle' : (cut(s.line) || 'at work');
    return '<span class="pp-one"><button type="button" class="pp-agent" data-job="' + ppEsc(s.id) + '">' + ppEsc(s.name) + '</button><span class="pp-doing">' + ppEsc(what) + '</span></span>';
  }).join('');
}
// ── Reading ─────────────────────────────────────────────────────────────────
// A project seen before stands at once from what was held, then is read again quietly (held.js). The number of a project's
// conversation never changes, so it is asked once and kept in PP.ids. What was held never says that somebody still waits.
function ppGet(url, draw) { return typeof heldRead === 'function' ? heldRead(url, draw) : netJson(url).then(function(c) { if (draw) draw(c, false); return c; }); }
// The messages alone: who is waited for in the whole conversation and its list of exchanges are not shown here, and cost most of the time.
function ppSaid(id) { return '/conversations/' + id + '?limit=40&bare=1'; }
function ppUrl(project) { return '/projects/' + encodeURIComponent(project) + '/conversation?look=1&said=1'; }
// Messages that came with the number are as good as read: they are held, and the page that asked for the number draws them.
function ppCame(g) { if (!g.said) return; if (typeof heldPut === 'function') heldPut(ppSaid(g.id), g.said); PP.came = { id: g.id, said: g.said }; }
function ppCalm(items) { return (items || []).map(function(m) { var o = Object.assign({}, m); delete o.open_for; delete o.waits_for_you; return o; }); }
function ppNumber(project) {
  if (PP.ids[project]) return PP.ids[project];
  var url = ppUrl(project), held = typeof heldGet === 'function' ? heldGet(url) : null;
  if (held && held.id) return (PP.ids[project] = held.id);
  // it is only looked for, and its newest messages come with it; a project that has none yet gets one now
  return ppGet(url).then(function(g) { return g && !g.id ? ppGet('/projects/' + encodeURIComponent(project) + '/conversation') : g; }).then(function(g) { if (g) { PP.ids[project] = g.id; ppCame(g); } return g ? g.id : 0; });
}
// What the reader left: the items read, how far up, and where the page stood.
function ppLeave(box) {
  if (!PP.project || !PP.ready || !PP.items.length) return;
  var here = document.getElementById('pp');
  PP.seen[PP.project] = { items: PP.items.slice(-80), older: PP.items.length > 80 ? PP.items[PP.items.length - 80].id : PP.older, total: PP.total, follow: PP.follow, top: here && box ? box.scrollTop : null };
}
function ppTake(c, project, held) {
  if (PP.project !== project) return;
  var first = c.items.length ? c.items[0].id : null, keep = PP.items.filter(function(m) { return first == null || m.id < first; });
  PP.items = keep.concat(held ? ppCalm(c.items) : c.items); if (!PP.ready || !keep.length) PP.older = c.older; PP.total = c.total; PP.ready = true;
}
async function ppRead(project) {
  if (PP.loading && PP.project === project) return;
  var gen = ++PP.gen; PP.loading = true;
  try {
    var id = ppNumber(project); if (id && typeof id.then === 'function') id = await id;
    if (gen !== PP.gen) return;
    if (!id) throw new Error('no number');
    if (PP.project !== project || PP.id !== id) {
      var back = PP.seen[project]; PP.id = id; PP.project = project; PP.to = null; PP.pick = null; PP.open = {}; PP.ready = false; PP.follow = true; PP.user = false;
      PP.items = back ? ppCalm(back.items) : []; PP.older = back ? back.older : null; PP.total = back ? back.total : 0;
      if (back) { PP.ready = true; PP.follow = back.follow; PP.top = back.top; }
    }
    var drawn = function(c, held) { if (gen !== PP.gen) return; ppTake(c, project, held); PP.at = Date.now(); if (typeof TALK !== 'undefined' && TALK.project === project) projectPaint(true); };
    var came = PP.came && PP.came.id === id ? PP.came.said : null, c = came; PP.came = null;
    if (came) drawn(came, false); else c = await ppGet(ppSaid(id), drawn);
    if (gen !== PP.gen || !c) return;
    if (!PP.ready) ppTake(c, project, false);
  } catch (e) {
    if (gen === PP.gen && !(PP.project === project && PP.ready)) { PP.failed = { project: project, at: Date.now(), none: /no such project|no project of that name/i.test(String(e && e.message)) }; PP.project = ''; PP.id = 0; }   // it says so and waits before it asks again; for a name nobody made it does not ask again
  }
  if (gen !== PP.gen) return;
  PP.loading = false; PP.at = Date.now(); projectPaint(true);
}
async function ppOlder() {
  if (!PP.older || PP.loading || !ppStands()) return; PP.loading = true;
  var project = PP.project, gen = PP.gen, flow = document.getElementById('talk-body'), from = flow ? flow.scrollHeight - flow.scrollTop : 0;
  try { var c = await netJson(ppSaid(PP.id) + '&before=' + PP.older); if (PP.project !== project || gen !== PP.gen) return;   // the reader has gone to another project
    PP.items = c.items.concat(PP.items); PP.older = c.older; } catch (e) { /* the next scroll asks again */ }
  PP.loading = false; projectPaint(true); if (flow && ppStands()) flow.scrollTop = flow.scrollHeight - from;
}

// ── Drawing ─────────────────────────────────────────────────────────────────
// The middle is shared with the agents' conversations: what this page does later (after a wait or an answer) it does only while it still stands there.
function ppStands() { return typeof TALK !== 'undefined' && !!TALK.project && TALK.project === PP.project && !!document.getElementById('pp'); }
// The lines in view and how far each stands from the top; and how far they have moved since: the middle one of them,
// since a thread with a new answer goes to the foot alone.
function ppLines(box) { return Array.from(box.querySelectorAll('.pp > .pp-msg, .pp > .pp-line')); }
function ppLineId(l) { return l.dataset.ppId || l.id; }
function ppSpot(box) {
  var b = box.getBoundingClientRect(), seen = [];
  ppLines(box).some(function(l) { var r = l.getBoundingClientRect(); if (r.bottom > b.top + 1 && r.top < b.bottom) seen.push({ id: ppLineId(l), top: r.top - b.top }); return r.top >= b.bottom || seen.length > 11; });
  return seen;
}
function ppMoved(box, spot) {
  var at = {}, top = box.getBoundingClientRect().top; ppLines(box).forEach(function(l) { at[ppLineId(l)] = l; });
  var by = spot.filter(function(s) { return at[s.id]; }).map(function(s) { return at[s.id].getBoundingClientRect().top - top - s.top; }).sort(function(x, y) { return x - y; });
  return by.length ? by[(by.length - 1) >> 1] : null;
}
function projectPaint(force) {
  var box = document.getElementById('talk-body'); if (!box || typeof TALK === 'undefined' || !TALK.project || TALK.project === '*') return;
  if (PP.project !== TALK.project) {
    if (PP.failed && PP.failed.project === TALK.project && (PP.failed.none || Date.now() - PP.failed.at < 8000)) { box.innerHTML = '<p class="home-quiet" role="status">' + (PP.failed.none ? 'There is no project by that name.' : 'This project could not be read just now. Trying again in a few seconds.') + '</p>'; ppBox(); return; }
    PP.failed = null;
    ppDraftKeep(); ppLeave(box); var want = TALK.project; PP.to = null; PP.pick = null; PP.items = []; PP.ready = false; PP.id = 0; PP.project = ''; PP.loading = false; PP.sig = '';
    ppRead(want); if (!PP.ready) box.innerHTML = '<p class="home-quiet" role="status">Opening…</p>'; ppBox(); return;
  }
  var now = typeof netNow === 'function' ? netNow() : Date.now();
  var html = '<div class="pp" id="pp">' + '<p class="pp-top" id="pp-top">' + ppCrewHtml(typeof talkSessions === 'function' ? talkSessions() : [], PP.project) + '</p>' + ppFlowHtml(PP.items, now) + '</div>';
  var sig = html + '|' + PP.pick, low = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  if (sig !== PP.sig || force) {
    var was = box.scrollHeight - box.scrollTop, stood = box.scrollTop, spot = PP.follow || low || PP.top != null ? null : ppSpot(box);
    box.innerHTML = html; PP.sig = sig;
    if (spot) box.scrollTop = stood;
    var by = spot && ppMoved(box, spot);   // what comes in below or above leaves the lines being read where they are
    box.scrollTop = PP.follow || low ? box.scrollHeight : PP.top != null ? PP.top : by != null ? box.scrollTop + by : box.scrollHeight - was; PP.top = null;
  }
  ppWatch(box);
  if (PP.follow) [0, 150, 600, 1500].forEach(function(ms) { setTimeout(function() { if (PP.follow && ppStands()) box.scrollTop = box.scrollHeight; }, ms); });   // while heights settle
  ppBox();
  if (Date.now() - PP.at > 8000 && !PP.loading && PP.ready) ppRead(PP.project);   // the newest are read again as the page stays open
}
// A chat opens at the newest and stays there while lists and heights settle, until the reader scrolls up.
function ppWatch(box) {
  if (box.dataset.ppWatch) return; box.dataset.ppWatch = '1';
  var letGo = function() { PP.user = true; setTimeout(function() { if (!ppStands()) return; PP.follow = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    // a short page is at its top before that is known, and then nothing scrolls any more: the older ones are read from here
    if (box.scrollTop < 120 && (!PP.follow || box.scrollHeight <= box.clientHeight)) ppOlder(); }, 60); };
  ['wheel', 'touchstart', 'pointerdown', 'keydown'].forEach(function(k) { box.addEventListener(k, letGo, { passive: true }); });
}
// What is half written belongs to its project: the box is marked with the project it was drawn for, and
// neither its words nor whom they go to are ever carried into another project.
function ppDraftKeep() { var ta = document.getElementById('pp-say'); if (ta) PP.drafts[ta.dataset.project] = ta.value; }
function ppBox() {
  var host = document.getElementById('talk-box'); if (!host) return;
  ppDraftKeep(); var here = TALK.project || PP.project, names = ppNames(PP.items), to = PP.to || ppDefaultTo(PP.items, names, ppLeadNow()), picked = PP.pick != null ? PP.items.find(function(m) { return m.id === PP.pick; }) : null;
  var shape = [here, names.join(','), to.join(','), PP.pick].join('|');
  if (host.dataset.pp === shape && document.getElementById('pp-say')) return;
  var had = document.activeElement && document.activeElement.id === 'pp-say', keep = PP.drafts[here]; host.dataset.pp = shape;
  var chips = picked ? '<p class="pp-to-line">Answering <b>' + ppEsc(picked.from) + '</b> <button type="button" class="ov-x" data-pp="unpick" aria-label="Stop answering" title="Stop answering">×</button></p>' :
    names.length < 2 ? '' : '<p class="pp-to-line">To ' + names.map(function(n) { return '<button type="button" class="rm-chip" data-pp="to" data-name="' + ppEsc(n) + '" aria-pressed="' + (to.indexOf(n) >= 0) + '">' + ppEsc(n) + '</button>'; }).join('') + '<button type="button" class="rm-chip" data-pp="to" data-name="*" aria-pressed="' + (to.length === 0) + '">Everyone</button></p>';
  host.innerHTML = chips + '<form class="talk-form" data-pp-form><div class="talk-field"><textarea id="pp-say" data-project="' + ppEsc(here) + '" class="talk-input" rows="1" aria-label="Message ' + ppEsc(here) + '" placeholder="' + (picked ? 'Answer ' + ppEsc(picked.from) : 'Message ' + ppEsc(here)) + '"></textarea></div></form><p class="ov-line" id="pp-line" role="status"></p>';
  var ta = document.getElementById('pp-say'); ta.value = keep || ''; if (had) { ta.focus({ preventScroll: true }); ta.setSelectionRange(ta.value.length, ta.value.length); }
}
function ppSay(ok, text) { PP.said = { ok: ok, text: text }; var el = document.getElementById('pp-line'); if (el) el.innerHTML = '<span class="' + (ok ? 'ok' : 'bad') + '">' + ppEsc(text) + '</span>'; }

// ── Putting a question off, or giving the choice back ─────────────────────────
// The same two answers as on Global (/needs/later and /needs/decide); the question is named as a mail asked of the person.
async function ppAct(id, path, body, okText, failText) {
  if (PP.busy) return;
  PP.busy = true; PP.later = null; PP.sig = ''; projectPaint(true);
  var out = await homePost(path, body(String(id))), project = PP.project;
  PP.busy = false;
  var done = out && ((Array.isArray(out.done) && out.done.length > 0));
  if (done) { await ppRead(project); if (typeof detPaint === 'function') detPaint(); if (typeof convoReread === 'function') convoReread(); }
  else PP.sig = '';
  var why = ((out && (out.failed || out.left) || [])[0] || {}).why || (out && out.detail) || failText;
  ppSay(!!done, done ? okText(out) : why);
}
function ppLater(id, when) {
  var tz = 'UTC'; try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (x) { /* keep UTC */ }
  return ppAct(id, '/needs/later', function(k) { return { items: [{ source: 'request', id: k }], when: when, tz: tz, date: null }; },
    function(out) { return 'Put off ' + (out.words || 'until it changes') + '. It comes back by itself.'; }, 'It could not be put off.');
}
function ppDecide(id) {
  return ppAct(id, '/needs/decide', function(k) { return { keys: ['request:' + k] }; }, function() { return 'Handed back. It leaves the list until the agent reports.'; }, 'It could not be handed back.');
}

// ── Writing ─────────────────────────────────────────────────────────────────
async function ppSend() {
  var ta = document.getElementById('pp-say'), text = ta ? ta.value.trim() : ''; if (PP.busy) return; if (!text) return ppSay(false, 'Write something first.');
  var project = ta.dataset.project;
  if (!PP.ready || PP.project !== project) return ppSay(false, 'This project is still opening. Send again in a moment.');
  var names = ppNames(PP.items), to = PP.to || ppDefaultTo(PP.items, names, ppLeadNow()), out;
  if (!to.length && names.length === 1) to = names;   // one agent here: nobody to choose
  var at = /(^|[\s(])@([\w-]+)/g, m, named = []; while ((m = at.exec(text))) { var hit = names.filter(function(n) { return n.toLowerCase() === m[2].toLowerCase(); })[0]; if (hit) named.push(hit); }
  PP.busy = true;
  if (PP.pick != null) { var ask = PP.items.find(function(x) { return x.id === PP.pick; }); out = await homePost('/conversations/' + PP.id + '/write', { text: text, to: [], answers: [PP.pick], thread: ask ? ask.thread : undefined }); }
  else out = await homePost('/conversations', { title: '', people: named.length ? named : to, text: text, project: project, everyone: true });
  PP.busy = false;
  var there = PP.project === project && TALK.project === project;   // one may have gone to another project meanwhile
  if (out.ok && !there) { delete PP.drafts[project]; return; }
  if (!there) return;
  if (out.ok) { var now = document.getElementById('pp-say'); if (now) now.value = ''; delete PP.drafts[project]; PP.pick = null; PP.sig = ''; await ppRead(PP.project); ppSay(true, 'Sent.'); return; }
  ppSay(false, 'Not sent. ' + (out.detail || 'The console did not say why.'));   // the words stay in the box
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('[data-pp]'); if (!b) return; var d = b.dataset;
    if (d.pp === 'pick') { PP.pick = PP.pick === Number(d.id) ? null : Number(d.id); PP.sig = ''; projectPaint(true); var ta = document.getElementById('pp-say'); if (ta) ta.focus({ preventScroll: true }); }
    else if (d.pp === 'unpick') { PP.pick = null; PP.sig = ''; projectPaint(true); }
    else if (d.pp === 'later') { PP.later = PP.later === Number(d.id) ? null : Number(d.id); PP.sig = ''; projectPaint(true); }
    else if (d.pp === 'when') ppLater(d.id, d.when);
    else if (d.pp === 'decide') ppDecide(d.id);
    else if (d.pp === 'open') { PP.open[Number(d.id)] = true; PP.sig = ''; projectPaint(true); }
    else if (d.pp === 'to') { var names = ppNames(PP.items), cur = PP.to || ppDefaultTo(PP.items, names, ppLeadNow()); PP.to = d.name === '*' ? [] : cur.indexOf(d.name) >= 0 ? cur.filter(function(n) { return n !== d.name; }) : cur.concat(d.name); projectPaint(true); }
  });
  document.addEventListener('submit', function(e) { if (e.target.matches && e.target.matches('[data-pp-form]')) { e.preventDefault(); ppSend(); } });
  document.addEventListener('input', function(e) { if (e.target.id === 'pp-say') ppDraftKeep(); });
  document.addEventListener('keydown', function(e) { if (e.target.id === 'pp-say' && e.key === 'Enter' && !e.shiftKey && !e.isComposing && !(typeof talkPhone === 'function' && talkPhone())) { e.preventDefault(); ppSend(); } });
  document.addEventListener('toggle', function(e) { var id = e.target.dataset && e.target.dataset.ppId; if (id) PP.open[Number(id)] = e.target.open; }, true);
  document.addEventListener('scroll', function(e) {
    var box = e.target; if (!box || box.id !== 'talk-body' || !ppStands() || !PP.user) return;
    PP.follow = box.scrollHeight - box.scrollTop - box.clientHeight < 40;   // a wheel turns before the page moves: what counts is where it came to stand
    if (!PP.follow && box.scrollTop < 120) ppOlder();
  }, true);
}
PP.open = {};
// A pointer resting on a project's name reads its page ahead: the number, then the newest messages.
if (typeof heldAhead === 'function') heldAhead('.crew-name[data-crew="project"]', async function(el, ask) {
  if (el.dataset.id === '*') return;
  var id = PP.ids[el.dataset.id]; if (id) { await ask(ppSaid(id)); return; }
  var g = await ask(ppUrl(el.dataset.id)); if (!g || !g.id) return;   // only looked for: none is made
  PP.ids[el.dataset.id] = g.id;
  if (g.said && typeof heldPut === 'function') heldPut(ppSaid(g.id), g.said);
});
if (typeof module !== 'undefined' && module.exports) module.exports = { ppRuns, ppRunHtml, ppReachable, projectPaint, ppSpot, ppMoved, ppOlder, ppCrew, ppCrewHtml, ppRead, ppLeave, ppCalm, PP, ppBox, ppSend, ppDraftKeep, ppJoined, ppDay, ppThreads, ppLast, ppFlowHtml, ppDefaultTo, ppNames, ppFirst, ppToWords, ppAbout, ppFullHtml, ppLead, ppDefaultTo, ppLater, ppDecide };
