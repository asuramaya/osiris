/* The story of one thing, in the middle of the page: a decision, a thread, a commit or a message asked, answered after how long,
 * what changed (before and after), and the conversation at that moment beside it. A thing of any other kind (reference, seat,
 * person, practice, file, agent, blind spot ...) has the same place with what is known: its words, who made it and when, what it
 * is linked with in words. A part nothing records is said plainly and never filled with a guess.
 *
 * GET /story?ref=... (orchestrator/story.py). Anything with data-story="<ref>" opens it; Escape or Back closes it. It is a
 * layer over the middle, so what stands under it is not touched. */
const STORY = { ref: '', data: null, history: [], opener: null };

function storyEsc(s) { return typeof homeText === 'function' ? homeText(s) : String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
function storyAgo(iso) { return iso && typeof homeAgo === 'function' ? homeAgo(iso, typeof netNow === 'function' ? netNow() : Date.now()) : ''; }
function storyWho(part) {
  if (!part) return '';
  var n = part.name || part.who || ''; return String(n).replace(/^(agent|seat|operator):/, '').replace(/^operator$/, 'You') || '';
}
function storyLong(s) {
  if (s == null) return '';
  var m = Math.max(1, Math.round(s / 60)); return m < 90 ? m + ' min' : m < 2880 ? Math.round(m / 60) + ' h' : Math.round(m / 1440) + ' days';
}
// The day and the clock beside "2 hours ago", so that asked, answered and changed can be told apart.
function storyClock(iso) {
  if (!iso) return ''; var d = new Date(iso); if (isNaN(d.getTime())) return '';
  try { return d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' }) + ', ' + d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }); } catch (e) { return d.toISOString().slice(0, 16).replace('T', ' '); }
}
function storyWhen(iso) { var a = storyAgo(iso), c = storyClock(iso); return [a, c].filter(Boolean).join(' · '); }
// The plain names of the kinds (the same words as the Map's bar, object_kinds.py), never the graph's own.
const STORY_KINDS = { Decision: ['decision', 'decisions'], Thread: ['thread', 'threads'], Postponement: ['postponement', 'postponements'], SoftwareProject: ['project', 'projects'], Commit: ['commit', 'commits'], File: ['file', 'files'], Worktree: ['worktree', 'worktrees'], Artifact: ['artifact', 'artifacts'], Message: ['message', 'messages'], Agent: ['agent', 'agents'], Seat: ['seat', 'seats'], Person: ['person', 'people'], Organization: ['organization', 'organizations'], Identity: ['identity', 'identities'], MachineIdentity: ['machine', 'machines'], Reference: ['reference', 'references'], Practice: ['practice', 'practices'], URL: ['web address', 'web addresses'], BlindSpot: ['blind spot', 'blind spots'], Superstition: ['superstition', 'superstitions'], Tension: ['tension', 'tensions'], SystemSource: ['system source', 'system sources'], Evaluation: ['evaluation', 'evaluations'], Reflection: ['reflection', 'reflections'], Proposal: ['proposal', 'proposals'] };
function storyKindName(k, n) {
  var e = STORY_KINDS[k]; if (e) return e[n === 1 ? 0 : 1];
  var plain = String(k || 'thing').replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase(); return n === 1 ? plain : plain + 's';
}
// A link's type in plain words, with the direction: "used by 2 decisions", never "informs".
const STORY_LINKS = { informs: ['uses', 'used by'], owns: ['owned by', 'owns'], holds: ['held by', 'holds'], replies_to: ['answered by', 'answers'], resolves: ['closed by', 'closes'], made_by: ['made', 'made by'], authored_by: ['written', 'written by'], cites: ['cited by', 'cites'], supersedes: ['replaced by', 'replaces'], manages: ['managed by', 'manages'], managed_by: ['manages', 'managed by'], governs: ['governed by', 'governs'] };
function storyLinkWords(g) {
  var kinds = (g.kinds || []).map(function(k) { return k.n + ' ' + storyKindName(k.kind, k.n); }).join(', '), n = g.n != null ? g.n : (g.kinds || []).reduce(function(a, k) { return a + k.n; }, 0);
  var e = STORY_LINKS[g.type], verb = e ? e[g.direction === 'in' ? 0 : 1] : String(g.type || 'linked with').replace(/_/g, ' ');
  if (!e && g.words) return String(g.words).replace(/^([^:]+): /, '$1 ');
  return verb + ' ' + (g.sampled && n ? n + ': about ' + kinds : kinds || (n ? n + ' ' + storyKindName('', n) : ''));
}
// Who made it, by a plain name: a reference to an agent or seat that has no name shown is said as what it is.
function storyMaker(ref) {
  var r = String(ref || ''); if (!r) return '';
  var m = /^(agent|seat):(.+)$/.exec(r); if (m) return /^[0-9a-f]{6,}/.test(m[2]) ? 'an agent' : m[2];
  if (/^(ref|ingest_project):/.test(r)) return /^ingest/.test(r) ? 'the importer' : 'a project';
  if (r === 'session') return 'a session';
  if (/^[a-z][a-z0-9_-]*$/.test(r)) return 'the ' + r.replace(/[_-]+/g, ' ');
  if (/^founder:/.test(r)) return r.slice(8);
  return r;
}
// The text of a card opens with its line title in bold, then the text itself; a long text is cut and whole behind Read all.
// A question that says what is recommended and what changes for the person: the two stand under it with their own labels.
var STORY_REC = /(?:^|[\n.!?]\s*)(Recommended|My recommendation|Recommendation)\s*:\s*/i, STORY_CHG = /(?:^|[\n.!?]\s*)(What changes(?: for you)?)\s*:\s*/i;
function storyAdvice(text) {
  var t = String(text || ''), rec = STORY_REC.exec(t), chg = STORY_CHG.exec(t);
  if (!rec && !chg) return { ask: t, recommended: '', changes: '' };
  var marks = [rec && { at: rec.index, end: rec.index + rec[0].length, key: 'recommended' }, chg && { at: chg.index, end: chg.index + chg[0].length, key: 'changes' }].filter(Boolean).sort(function(a, b) { return a.at - b.at; });
  var out = { ask: t.slice(0, marks[0].at + (/^[.!?]/.test(t.slice(marks[0].at)) ? 1 : 0)).trim(), recommended: '', changes: '' };
  marks.forEach(function(m, i) { out[m.key] = t.slice(m.end, i + 1 < marks.length ? marks[i + 1].at + (/^[.!?]/.test(t.slice(marks[i + 1].at)) ? 1 : 0) : t.length).trim(); });
  return out;
}
function storyAdviceHtml(a) {
  return (a.recommended ? '<p class="sty-advice"><b>Recommended</b> ' + storyEsc(a.recommended) + '</p>' : '') + (a.changes ? '<p class="sty-advice"><b>What changes</b> ' + storyEsc(a.changes) + '</p>' : '');
}
function storyCard(part, none, extra, md) {
  if (!part) return '<p class="sty-none">' + storyEsc(none) + '</p>';
  var who = storyWho(part) || (part.kind === 'decision' ? 'Nobody is named' : ''), text = String(part.text || ''), long = text.length > 420 || text.split('\n').length > 7;
  // the bold line is the server's own (the one rule for a line's title); where it is not sent there is none, and the same words are not said twice
  var advice = storyAdvice(text); if (advice.recommended || advice.changes) text = advice.ask;
  var line = String(part.line || ''), rest = text, head = line.replace(/\u2026$/, '');
  if (head && text.replace(/\s+/g, ' ').indexOf(head.replace(/\s+/g, ' ')) === 0) rest = text.slice(Math.min(text.length, head.length)).replace(/^[\s.:;,\u2014-]+/, '');
  return '<div class="sty-card' + (extra || '') + '">' + (who || part.at ? '<div class="sty-by"><b>' + storyEsc(who) + '</b> <span class="sty-when">' + storyEsc(storyWhen(part.at)) + '</span></div>' : '') +
    (line ? '<p class="sty-line">' + storyEsc(line) + '</p>' : '') +
    (rest ? (md && typeof talkMarkdown === 'function' ? '<div class="sty-text sty-md' + (long ? ' sty-clamp' : '') + '">' + talkMarkdown(rest) + '</div>' : '<p class="sty-text' + (long ? ' sty-clamp' : '') + '">' + storyEsc(rest) + '</p>') : '') + (long ? '<button type="button" class="sty-all" data-story-all aria-expanded="false">Read all</button>' : '') +
    storyAdviceHtml(advice) + (part.why ? '<p class="sty-why">' + storyEsc(part.why) + '</p>' : '') + '</div>';
}
// What the page calls the story: the commit's own title, the decision's first thought, or what was asked, in plain words.
function storyTitle(d) {
  if (d.thing) {
    var nm = (d.thing.fields || []).filter(function(f) { return f.label === 'name' && f.value; })[0], raw = nm ? nm.value : d.thing.title || d.ref;
    var plainMd = String(raw).replace(/^[#>\s*-]+/, '').replace(/(\*\*|__|`)/g, '');
    return (typeof lineTitle === 'function' ? lineTitle(plainMd) : '') || plainMd.slice(0, 110) || d.ref;
  }
  var first = function(t) { return String(t || '').split('\n')[0]; }, plain = function(t) { return typeof lineTitle === 'function' ? lineTitle(first(t)) : first(t).slice(0, 140); };
  // the server's own line (the one rule for a title) where it is sent; the words of the page only where it is not
  var said = function(p) { return p && (p.line || plain(p.text)); };
  if (d.kind === 'commit' && (d.changed || []).length) return d.changed[0].title || d.ref;
  if (d.kind === 'decision' && d.answered) return said(d.answered) || d.ref;
  return said(d.asked) || said(d.answered) || d.ref;
}
// A path is its name first, its folder small and quiet behind it, cut in the middle; one line each, never broken inside a word.
function storyMid(folder, max) {
  if (folder.length <= max) return folder;
  var keep = max - 1, head = Math.ceil(keep * 0.4), tail = keep - head, h = folder.slice(0, head), t = folder.slice(folder.length - tail);
  var cut = h.lastIndexOf('/'); if (cut > 2) h = h.slice(0, cut + 1);
  var at = t.indexOf('/'); if (at >= 0 && at < t.length - 3) t = t.slice(at);
  return h + '\u2026' + t;
}
const STORY_MARK = { M: ['edited', 'This file was changed'], A: ['new', 'This file was added'], D: ['removed', 'This file was taken away'], R: ['moved', 'This file was moved or renamed'] };
function storyFileLine(f, hash, job) {
  var path = String(f.path || ''), slash = path.lastIndexOf('/'), name = path.slice(slash + 1), folder = slash > 0 ? path.slice(0, slash) : '';
  var mark = STORY_MARK[String(f.status || 'M').charAt(0)] || STORY_MARK.M;
  var inner = '<span class="sty-fm" title="' + storyEsc(mark[1]) + '">' + storyEsc(mark[0]) + '</span><span class="sty-fn">' + storyEsc(name) + '</span>' + (folder ? '<span class="sty-fd">' + storyEsc(storyMid(folder, 34)) + '</span>' : '');
  return job ? '<button type="button" class="sty-file" data-story-file="' + storyEsc(path) + '" data-story-commit="' + storyEsc(hash || '') + '" title="' + storyEsc(path) + '">' + inner + '</button>' : '<div class="sty-file" title="' + storyEsc(path) + '">' + inner + '</div>';
}
// Up to eight files are listed; more are folded by folder with a count, and a press opens a folder.
function storyFiles(files, hash, job) {
  if (!files || !files.length) return '';
  if (files.length <= 8) return '<div class="sty-files">' + files.map(function(f) { return storyFileLine(f, hash, job); }).join('') + '</div>';
  var dirs = {}, order = [];
  files.forEach(function(f) { var p = String(f.path || ''), i = p.lastIndexOf('/'), d = i > 0 ? p.slice(0, i) : ''; if (!dirs[d]) { dirs[d] = []; order.push(d); } dirs[d].push(f); });
  return '<div class="sty-files">' + order.map(function(d) {
    var n = dirs[d].length;
    return '<details class="sty-dir"><summary><span class="sty-fn">' + storyEsc(d ? storyMid(d, 40) : 'top folder') + '</span><span class="sty-fd">' + n + (n === 1 ? ' file' : ' files') + '</span></summary>' + dirs[d].map(function(f) { return storyFileLine(f, hash, job); }).join('') + '</details>';
  }).join('') + '</div>';
}
function storyChanged(list, job) {
  return (list || []).map(function(c) {
    var n = c.files_n != null ? c.files_n : (c.files || []).length;
    return '<div class="sty-card"><div class="sty-by"><b>' + (c.hash ? 'Commit ' : '') + storyEsc(c.hash || c.ref || '') + '</b>' + (c.by_name || c.by ? ' <span class="sty-when">' + storyEsc(storyMaker(c.by_name ? 'agent:' + c.by_name : c.by)) + '</span>' : '') + (c.at ? ' <span class="sty-when">' + storyEsc(storyWhen(c.at)) + '</span>' : '') + '</div>' +
      '<p class="sty-line">' + storyEsc(c.title || '') + '</p>' + (c.files && c.files.length ? storyFiles(c.files, c.hash, job) : c.files == null ? '<p class="sty-none">' + (n ? n + (n === 1 ? ' file' : ' files') + ' changed' : 'The files of this change are not recorded') + '</p>' : '') + '</div>';
  }).join('');
}
// Commits that only the words name: one line each, no claim that this thing made them.
function storyNamed(list) {
  return '<section><h4>Named in the words</h4>' + list.map(function(c) {
    var who = c.by_name || c.by ? (c.by_name || storyMaker(c.by)) : '';
    var words = storyEsc(c.title || c.hash || '') + '<span>' + storyEsc([who, c.at ? storyAgo(c.at) : ''].filter(Boolean).join(', ')) + '</span>';
    return c.from_git ? '<p class="sty-lnk sty-flat">' + words + '</p>' : '<button type="button" class="sty-lnk" data-story="' + storyEsc(c.hash || '') + '">' + words + '</button>';   // one the graph does not hold has no story to open
  }).join('') + '</section>';
}
function storyAround(a) {
  if (!a || (!(a.before || []).length && !(a.after || []).length)) return '';
  var keep = function(l) { return (l || []).filter(storyReal); }; a = { agent: a.agent, name: a.name, before: keep(a.before), after: keep(a.after) };
  if (!a.before.length && !a.after.length) return '';
  var one = function(e) { return '<button type="button" class="sty-lnk" data-story="' + storyEsc(e.ref) + '">' + storyEsc(e.words || e.line || e.title || e.ref) + '<span>' + storyEsc(storyAgo(e.at)) + '</span></button>'; };
  var name = a.name || String(a.agent || '').replace(/^agent:/, '');
  return '<div class="sty-around">' + ((a.before || []).length ? '<h4>Before this, ' + storyEsc(name) + '</h4>' + a.before.map(one).join('') : '') +
    ((a.after || []).length ? '<h4>After this</h4>' + a.after.map(one).join('') : '') + '</div>';
}
function storyThread(d) {
  var ex = d.exchange || []; if (!ex.length) return '<p class="sty-none">No conversation is recorded for this.</p>';
  var asked = d.asked && d.asked.ref, ans = d.answered && d.answered.ref;
  return ex.map(function(m) {
    var me = String(m.who || '') === 'operator', at = m.ref === asked || m.ref === ans, words = m.text || m.line || '';
    return '<div class="sty-say' + (me ? ' me' : '') + (at ? ' at' : '') + '"><b>' + storyEsc(m.name === 'the operator' ? 'You' : m.name || String(m.who || '').replace(/^(agent|seat):/, '').replace(/^operator$/, 'You')) + ' <span class="sty-when">' + storyEsc(storyAgo(m.at)) + '</span></b>' +
      (words ? '<p>' + storyEsc(words) + '</p>' : '<button type="button" class="sty-lnk" data-story="' + storyEsc(m.ref) + '">Open this mail</button>') + '</div>';
  }).join('');
}
// A group of links: the words as the server made them ("owns: 71 threads"), the newest few, each of which opens its own story.
function storyPlain(t) { return String(t == null ? '' : t).replace(/^[#>\s*-]+/, '').replace(/(\*\*|__|`)/g, '').replace(/\s+/g, ' ').trim(); }
function storyLink(e) {
  return '<button type="button" class="sty-lnk" data-story="' + storyEsc(e.ref) + '">' + storyEsc(storyPlain(e.text) || e.ref) + '<span>' + storyEsc([storyKindName(e.kind, 1), e.at ? storyAgo(e.at) : ''].filter(Boolean).join(', ')) + '</span></button>';
}
function storyGroup(g, id) {
  var ex = (g.examples || []).map(storyLink).join('');
  return '<div class="sty-group"><b>' + storyEsc(storyLinkWords(g)) + '</b>' + (g.last ? '<small>last ' + storyEsc(storyWhen(g.last)) + '</small>' : '') + (ex ? '<div class="sty-ex">' + ex + '</div>' : '') + (id && typeof storyAllOf === 'function' ? storyAllOf(g, id) : '') + '</div>';
}
function storyThingHtml(d) {
  var t = d.thing, made = [t.made_by ? 'Made by ' + (t.made_by_name || storyMaker(t.made_by)) : 'Nothing recorded shows who made this', t.made_at ? storyWhen(t.made_at) : ''].filter(Boolean).join(', ');
  var changed = t.changed_at && t.changed_at !== t.made_at ? 'Last changed ' + storyWhen(t.changed_at) : '';
  var links = d.links || [], groups = links.map(function(g) { return storyGroup(g, d.id); }).join('');
  var fields = (t.fields || []).filter(function(f) {
    var v = String(f.value).replace(/\s+/g, ' '), tx = String(t.text || '').replace(/\s+/g, ' ');
    return !(v.length > 60 && tx.indexOf(v.slice(0, 60)) >= 0) && !(f.label === 'name' && f.value === t.title);
  }).map(function(f) { return '<p class="sty-fact"><small>' + storyEsc(f.label) + '</small> ' + storyEsc(f.value) + '</p>'; }).join('');
  return '<div class="sty-thing"><div class="sty-main"><h4>What it says</h4>' + (t.text ? storyCard({ text: t.text }, '', '', true) : '<p class="sty-none">Nothing written is recorded for this.</p>') +
    fields + '<h4>Who made it</h4><p class="sty-made">' + storyEsc(made) + (changed ? '. ' + storyEsc(changed) : '') + '</p>' + (typeof storyFoot === 'function' ? storyFoot(d) : '') + '</div>' +
    '<div class="sty-side"><h4>Linked with' + (d.links_total ? ' (' + d.links_total + ')' : '') + '</h4>' + (groups || '<p class="sty-none">Nothing is recorded as linked with this.</p>') + '</div></div>';
}
// The thing before and the thing after of the same agent: two buttons, and the arrow keys.
// What a machine wrote (a notice of a new generation, "stopping; assignment ...") is not a thing the agent did: Before and After leave it out and take the nearest real thing.
const STORY_MACHINE = /just compaction|new generation|memory was condensed|conversation was cleared|compaction[,.]? |^\s*(stopping|assignment|automatic|auto-|session (ended|started)|heartbeat)\b|^\s*\[?(deploy|cron|hook)\b/i;
function storyReal(e) { return !(e && e.kind === 'mail' && STORY_MACHINE.test(String(e.words || ''))); }
function storyNeighbours(d) {
  var a = d && d.around || {}, b = (a.before || []).filter(storyReal).slice(-1)[0], n = (a.after || []).filter(storyReal)[0];
  return { prev: b && b.ref, next: n && n.ref };
}
function storyStep(d) {
  var n = storyNeighbours(d); if (!n.prev && !n.next) return '';
  return '<div class="sty-step" role="group" aria-label="The same agent, before and after"><button type="button" class="sty-back" data-story="' + storyEsc(n.prev || '') + '"' + (n.prev ? '' : ' disabled') + ' title="What the same agent did just before (left arrow)">Before</button><button type="button" class="sty-back" data-story="' + storyEsc(n.next || '') + '"' + (n.next ? '' : ' disabled') + ' title="What the same agent did just after (right arrow)">After</button></div>';
}
// On the Map: one step further in, to the thing and what it is tied to.
function storyTies(d) { return typeof gmTab === 'function' && gmTab() && d.id && TIE.ref !== STORY.ref ? '<button type="button" class="sty-back" data-mp="ties" data-id="' + storyEsc(d.id) + '" data-ref="' + storyEsc(STORY.ref) + '" data-title="' + storyEsc(storyTitle(d)) + '">What it is tied to</button>' : ''; }
function storyHtml(d) {
  var kind = d.kind || '', head = storyTitle(d);
  var top = '<div class="sty-head"><button type="button" class="sty-back" data-story-back>' + (STORY.history.length ? 'Back' : 'Close') + '</button><div class="sty-title"><h2>' + storyEsc(head) + '</h2>' +
    '<div class="sty-meta">' + storyEsc([storyKindName(kind === 'commit' ? 'Commit' : kind === 'decision' ? 'Decision' : kind === 'thread' ? 'Thread' : kind === 'message' ? 'Message' : kind, 1), d.project].filter(Boolean).join(' in ')) + '</div></div>' + storyStep(d) + storyTies(d) + '</div>';
  if (d.thing) return top + '<div class="sty-body">' + storyThingHtml(d) + '</div>';
  var tk = d.took || {}, took = tk.ask_to_answer_s != null ? storyLong(Math.abs(tk.ask_to_answer_s)) : '', job = d.moment && (d.moment.job || d.moment.session) || '';
  var ansTitle = d.answered && d.answered.kind === 'decision' ? 'Decided' : d.answered && d.answered.kind === 'closed' ? 'Closed' : 'Answered';
  var cols = '<div class="sty-cols"><section><h4>' + (d.asked_by && d.asked_by.relation !== 'asked' && d.asked && d.asked.ref === d.asked_by.ref ? 'Made while working on' : 'Asked') + '</h4>' + storyCard(d.asked, 'Nothing recorded shows who asked for this.') + '</section>' +
    (d.asked && d.answered && took ? '<p class="sty-gap">' + storyEsc(took) + ' later</p>' : '') +
    '<section><h4>' + ansTitle + '</h4>' + storyCard(d.answered, d.asked ? 'Nothing recorded shows that this was answered.' : 'Nothing recorded shows an answer to this.') + (typeof storyReopen === 'function' ? storyReopen(d) : '') + '</section>' +
    ((d.changed || []).length ? '<section><h4>Changed</h4>' + storyChanged(d.changed, job) + '</section>' : (d.names || []).length || d.answered && d.answered.why ? '' : '<section><h4>Changed</h4><p class="sty-none">Nothing recorded shows a change or a reason.</p></section>') + ((d.names || []).length ? storyNamed(d.names) : '') + '</div>';
  // The right side: the real conversation at the moment; where it is not yet known nothing is said; the mails where there is no sure moment; nothing, and the full width, where there is truly nothing.
  var mails = (d.exchange || []).length, side = d.moment && d.moment.session ? '<h4>The conversation then</h4><div class="sty-moment" data-moment role="group" aria-label="The conversation at that moment"></div>' :
    d.moment_pending ? '<div class="sty-moment" data-moment-wait></div>' : mails ? '<h4>The mails then</h4>' + storyThread(d) : '';
  return top + '<div class="sty-body' + (side ? '' : ' sty-alone') + '"><div class="sty-main">' + cols + storyAround(d.around) + (typeof storyFoot === 'function' ? storyFoot(d) : '') + '</div>' + (side ? '<div class="sty-side">' + side + '</div>' : '') + '</div>';
}
// A moment still being looked for is asked for once more, by itself; what comes is drawn in place.
async function storyWait(d, ref, draw) {
  try {
    var get = typeof netJson === 'function' ? netJson : function(u) { return fetch(u).then(function(r) { return r.json(); }); };
    var r = await get('/story/moment?ref=' + encodeURIComponent(ref));
    if (STORY.ref !== ref || !document.getElementById('story-page')) return;
    var next = Object.assign({}, d, { moment: r.moment || null, moment_pending: false }, r.asked && !d.asked ? { asked: r.asked } : {});
    draw(next);
  } catch (e) { if (STORY.ref === ref) draw(Object.assign({}, d, { moment: null, moment_pending: false })); }
}
// The real conversation around the moment, drawn as the chat draws it, the moment on a soft ground; one press goes to that place in the chat.
async function storyMoment(d, el) {
  var m = d.moment, job = m.job || m.session, line = String(m.offset != null ? m.offset : m.line == null ? '' : m.line), off = parseInt(line, 10), box = el.querySelector('[data-moment]');
  if (!box || !job) return;
  var head = '<a class="sty-chat" href="#" data-story-chat="' + storyEsc(job) + '" data-story-at="' + storyEsc(line) + '">Open in the chat</a>';
  var plain = function(why) { if (box.isConnected) box.outerHTML = '<div class="sty-moment">' + ((d.exchange || []).length ? storyThread(d) : '') + '<p class="sty-none">' + storyEsc(why) + '</p></div>'; };
  if (!isFinite(off) || typeof talkGroups !== 'function' || typeof talkGroupHtml !== 'function') return plain('The conversation of this moment is not shown here.');
  try {
    var get = typeof netJson === 'function' ? netJson : function(u) { return fetch(u).then(function(r) { return r.json(); }); };
    var res = await Promise.all([get('/sessions/' + encodeURIComponent(job) + '/conversation?limit=8&before=' + (off + 1)), get('/sessions/' + encodeURIComponent(job) + '/conversation?limit=6&before=' + (off + 40000))]);
    var seen = {}, items = [];
    res.forEach(function(r) { (r.items || []).forEach(function(it) { if (!seen[it.id]) { seen[it.id] = 1; items.push(it); } }); });
    items.sort(function(a, b) { return parseFloat(a.id) - parseFloat(b.id); });
    var mine = items.filter(function(it) { return parseInt(it.id, 10) === off; }), at = mine.length ? mine[0].id : '';
    if (!items.length) return plain('Nothing of that conversation could be read.');
    var now = typeof netNow === 'function' ? netNow() : Date.now(), name = (d.moment.name || res[0].name || 'The agent');
    var html = talkGroups(items).map(function(g) {
      var on = g.items.some(function(i) { return String(i.id) === String(at); });
      return '<div class="sty-turn' + (on ? ' sty-here' : '') + '">' + talkGroupHtml(g, name, now, 'You') + '</div>';
    }).join('');
    if (box.isConnected) box.innerHTML = '<p class="sty-chat-row">' + head + '</p><div class="talk sty-talk">' + html + '</div>';
    var here = box.querySelector('.sty-here'); if (here) here.querySelectorAll('details').forEach(function(x) { x.open = true; });   // a folded run of steps opens to the step
    if (here && here.scrollIntoView) here.scrollIntoView({ block: 'center' });
  } catch (e) { plain('Nothing of that conversation could be read just now.'); }
}
function storyLayer() {
  // beside the list where the conversation stands; over the whole middle where that is not in sight (the map, the list on a phone)
  var map = typeof gmTab === 'function' && gmTab() ? document.getElementById('det-side') : null, talk = document.querySelector('.talk-main'), host = map || (talk && talk.getClientRects().length) ? map || talk : document.getElementById('stage') || document.body;
  var el = document.getElementById('story-page');
  if (!el) { el = document.createElement('div'); el.id = 'story-page'; el.className = 'story-page'; el.setAttribute('role', 'group'); el.setAttribute('aria-label', 'The story of one thing'); host.appendChild(el); }
  if (map && !MP.side) mpSideShow('thing');
  return el;
}
async function storyOpen(ref, opener) {
  ref = String(ref || '').trim(); if (!ref) return;
  if (STORY.ref && STORY.ref !== ref && document.getElementById('story-page')) STORY.history.push(STORY.ref);
  else if (!document.getElementById('story-page')) STORY.history = [];
  STORY.ref = ref; if (opener) STORY.opener = opener;
  var el = storyLayer(); el.innerHTML = '<p class="sty-none" role="status">Opening…</p>'; if (typeof mpStory === 'function' && gmTab()) mpStory(ref);
  var draw = function(d) { if (STORY.ref !== ref || !document.getElementById('story-page')) return; STORY.data = d; var pg = document.getElementById('story-page'); pg.innerHTML = storyHtml(d); if (d.moment && d.moment.session) storyMoment(d, pg); else if (d.moment_pending) storyWait(d, ref, draw); };
  try {
    var url = '/story?ref=' + encodeURIComponent(ref);
    var got = typeof heldRead === 'function' ? await heldRead(url, draw) : await netJson(url);
    if (got && typeof heldRead !== 'function') draw(got);
  } catch (e) {
    if (STORY.ref === ref && document.getElementById('story-page')) document.getElementById('story-page').innerHTML = '<div class="sty-head"><button type="button" class="sty-back" data-story-back>Close</button></div><p class="sty-none" role="alert">' + storyEsc(/Nothing is called/.test(String(e.message)) ? 'Nothing is called that.' : 'The story could not be read just now.') + '</p>';
  }
}
function storyClose() {
  var el = document.getElementById('story-page'); if (!el) return false;
  el.remove(); STORY.ref = ''; STORY.history = []; if (typeof gmTab === 'function' && gmTab()) { GM.chosen = ''; if (MP.side === 'thing') mpSideShow(''); gmDraw(); } var o = STORY.opener; STORY.opener = null; if (o && document.contains(o) && o.focus) o.focus({ preventScroll: true }); return true;
}
function storyBack() { var prev = STORY.history.pop(); if (prev) { var ref = prev; STORY.ref = ''; var el = document.getElementById('story-page'); if (el) el.remove(); STORY.history = STORY.history.slice(); storyOpen(ref); } else storyClose(); }
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('[data-story]'); if (b) { e.preventDefault(); e.stopPropagation(); storyOpen(b.dataset.story, b); return; }
    var fl = e.target.closest && e.target.closest('[data-story-file]');
    if (fl && STORY.data && STORY.data.moment && typeof fileOpen === 'function') { e.preventDefault(); e.stopPropagation(); fileOpen(STORY.data.moment.job || STORY.data.moment.session, fl.dataset.storyFile, { commit: fl.dataset.storyCommit, mode: 'change', from: 'chat' }); return; }
    var ch = e.target.closest && e.target.closest('[data-story-chat]');
    if (ch && typeof openAddress === 'function') { e.preventDefault(); e.stopPropagation(); var it = ch.dataset.storyAt; storyClose(); openAddress({ open: 'agent:' + ch.dataset.storyChat, v: 'chat', at: it ? it + '.0' : null }); return; }
    if (e.target.closest && e.target.closest('[data-story-back]')) { e.preventDefault(); storyBack(); return; }
    var all = e.target.closest && e.target.closest('[data-story-all]'); if (all) { var card = all.closest('.sty-card'), open = card.classList.toggle('all'); all.setAttribute('aria-expanded', String(open)); all.textContent = open ? 'Show less' : 'Read all'; }
  }, true);
  document.addEventListener('keydown', function(e) {
    if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && STORY.data && document.getElementById('story-page') && !e.altKey && !e.ctrlKey && !e.metaKey && !/^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || '') && !(e.target && e.target.isContentEditable)) {
      var n = storyNeighbours(STORY.data), to = e.key === 'ArrowLeft' ? n.prev : n.next; if (to) { e.preventDefault(); storyOpen(to); }
    }
  });
  document.addEventListener('keydown', function(e) { if (e.key === 'Escape' && document.getElementById('story-page') && !document.getElementById('talk-lightbox')) { e.preventDefault(); storyClose(); } });
  if (typeof heldAhead === 'function') heldAhead('[data-story]', function(el, ask) { return ask('/story?ref=' + encodeURIComponent(el.dataset.story)); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { STORY, storyAdvice, storyCard, storyClock, storyFiles, storyMid, storyKindName, storyLinkWords, storyNeighbours, storyTitle, storyHtml, storyThingHtml, storyLong, storyWho, storyThread, storyCard, storyChanged, storyAround };
