/* Conversations: read a session and carry it on, without leaving the console. The list is the
 * same one Home shows; the text comes from GET /sessions/{job}/conversation and its stream
 * (src/orchestrator/conversation.py); words go out through POST /home/send, as on Home. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homeCan, homePost, pctLevel, pctHtml } = require('./home.js');
  var { crewPermHtml, crewActsHtml, crewStatusHtml, crewTreeHtml, crewWorkHtml, crewShellHtml } = require('./crew.js');
}
const TALK_KEY = 'osiris.conversation';
// What was typed and not sent is kept in this tab (a phone drops a tab it is not looking at and brings it back);
// it is gone when sent, and never more than 30 of them, 20,000 letters each.
const TALK_DRAFTS_KEY = 'osiris.drafts';
function talkDraftsSave() {
  try {
    var keep = {}, n = 0;
    Object.keys(TALK.drafts).forEach(function(k) { var v = TALK.drafts[k]; if (v && String(v).trim() && n < 30) { keep[k] = String(v).slice(0, 20000); n++; } });
    if (n) sessionStorage.setItem(TALK_DRAFTS_KEY, JSON.stringify(keep)); else sessionStorage.removeItem(TALK_DRAFTS_KEY);
  } catch (e) { /* a private window keeps nothing */ }
}
function talkDraftsLoad() {
  try {
    var d = JSON.parse(sessionStorage.getItem(TALK_DRAFTS_KEY));
    if (d && typeof d === 'object') Object.keys(d).forEach(function(k) { if (typeof d[k] === 'string' && !TALK.drafts[k]) TALK.drafts[k] = d[k]; });
  } catch (e) { /* nothing kept */ }
}
const TALK_STATE = { working: 'Working', waiting: 'Waiting on you', idle: 'Idle', finished: 'Finished', stopped: 'Stopped' };
// job: whose conversation is open. items: what is drawn, oldest first. turn: which opening of a
// conversation is current, so a slow answer to an earlier one is dropped.
// sub: the helper or command of that session that is open instead. project: a project's work is open.
const TALK = { job: null, sub: null, project: null, about: null, items: [], older: null, source: null, turn: 0, drafts: {}, pending: null, busy: '', said: null, follow: true };
talkDraftsLoad();

// ── Text ────────────────────────────────────────────────────────────────────
// What an agent wrote is Markdown, and may quote anything: HTML in it is shown, never run, a
// link must be a web address, and a picture is only its description (loading it would call out).
function talkMarkdown(text, lib) {
  lib = lib || (typeof marked !== 'undefined' ? marked : null);
  if (!lib) return '<p class="talk-plain">' + homeText(text) + '</p>';
  if (!talkMarkdown.reader) {
    var r = new lib.Renderer();
    r.html = function(html) { return homeText(html); };
    // code and tables scroll inside their own box, never the page; code has a quiet copy button
    r.code = function(code) {
      var t = String(code).replace(/\n$/, '');
      return '<div class="talk-code"><button type="button" class="talk-copy" data-talk-copy aria-label="Copy this code">Copy</button><pre tabindex="0"><code>' + homeText(t) + '\n</code></pre></div>';
    };
    r.table = function(header, body) {
      return '<div class="talk-scroll" tabindex="0" role="group" aria-label="Table, scrolls sideways"><table><thead>' + header + '</thead>' + (body ? '<tbody>' + body + '</tbody>' : '') + '</table></div>';
    };
    // a picture on this machine (an agent's file) is drawn small and opens large; one on the web is only
    // its description, because loading it would call out
    r.image = function(href, title, alt) {
      var p = talkLocalPath(href); if (!p || !talkFilesHere()) return homeText(alt || 'picture');
      var u = talkRawUrl(p.path);
      return '<button type="button" class="talk-img" data-talk-img="' + homeText(u) + '" aria-label="' + homeText('Enlarge: ' + (alt || 'picture')) + '"><img src="' + homeText(u) + '" alt="' + homeText(alt || 'picture') + '" loading="lazy"></button>';
    };
    r.link = function(href, title, words) {
      return /^https?:\/\//i.test(href || '') ? '<a href="' + homeText(href) + '" target="_blank" rel="noopener noreferrer">' + words + '</a>' : words;
    };
    talkMarkdown.reader = new lib.Marked({ renderer: r, gfm: true, breaks: true });
  }
  var html = talkMarkdown.reader.parse(String(text || ''));
  return talkFilesHere() ? talkLinkPaths(html) : html;
}
// ── Paths and pictures ──────────────────────────────────────────────────────
// A path an agent names is a link that opens the file in the details, in place of the list. Only what
// plainly is a path is linked: it starts at the home or a known folder, or it ends in a file extension.
const TALK_ROOTS = /^(home|tmp|usr|etc|var|opt|mnt|srv|root|Users|data)$/;
const TALK_PATH = /(^|[\s(\[{"'`>])((?:~\/|\.{1,2}\/|\/)?[\w.@+-]+(?:\/[\w.@+-]+)+\/?)(?::(\d+)(?::\d+)?)?(?=$|[\s)\]}"'`,;:!?<]|\.(?:\s|$|<))/g;
function talkLocalPath(href) {
  href = String(href || ''); if (!href || /^[a-z][a-z0-9+.-]*:/i.test(href) || href.indexOf('//') === 0) return null;
  var m = /^(.*?)(?::(\d+))?$/.exec(href.replace(/^file:\/\//, '')); return { path: m[1], line: m[2] ? Number(m[2]) : 0 };
}
function talkIsPath(p) {
  if (/\d+\/\d+$/.test(p) && !/[a-z]/i.test(p)) return false;                       // 3/4, 12/24
  if (p.indexOf('~/') === 0 || /^\.{1,2}\//.test(p)) return true;
  // an absolute path needs a known root and a file ending: /home/send is a route, not a file
  if (p.charAt(0) === '/') return TALK_ROOTS.test(p.split('/')[1] || '') && /\.[A-Za-z][A-Za-z0-9]{0,7}$/.test(p);
  return /\.[A-Za-z][A-Za-z0-9]{0,7}\/?$/.test(p) && !/^\d/.test(p);                   // ends in an extension
}
function talkLinkPaths(html) {
  var skip = 0;
  return String(html).split(/(<[^>]*>)/).map(function(part) {
    if (part.charAt(0) === '<') {
      var t = /^<(\/?)(a|pre|button)\b/i.exec(part); if (t) skip += t[1] ? -1 : 1; if (skip < 0) skip = 0;
      return part;
    }
    if (skip) return part;
    return part.replace(TALK_PATH, function(all, lead, path, line, at, whole) {
      if (!talkIsPath(path)) return all;
      if (/\b(GET|POST|PUT|PATCH|DELETE|HEAD)\s*$/.test(whole.slice(Math.max(0, at - 8), at + lead.length))) return all;   // a route after a method
      return lead + '<a href="#" class="talk-path" data-talk-path="' + path + '"' + (line ? ' data-line="' + line + '"' : '') + '>' + path + (line ? ':' + line : '') + '</a>';
    }).replace(/\{image (\d+)\}/g, function(all, n) { return talkPicHtml(n, true) || all; });
  }).join('');
}
// ── Pictures by number ──────────────────────────────────────────────────────
// A pasted picture is {image 3} in the words, where it was put, and its file is named at the end of the message
// (src/api/pictures.py). The console shows it at that place, and wherever the agent writes {image 3} it opens it.
const TALK_PASTED = /\/\.osiris-pasted\/p-[0-9a-f]{24}\.(?:png|jpg|gif|webp)$/;
function talkPasted(text) {
  var m = /\n*(?:A picture the operator pasted: (.+)|Pictures the operator pasted:((?:\n- .+)+))\s*$/.exec(String(text || ''));
  if (!m) return { text: String(text || ''), pics: [] };
  var pics = (m[1] ? [m[1]] : m[2].trim().split('\n').map(function(l) { return l.slice(2); })).map(function(l) {
    var p = /^(?:\{image (\d+)\}: )?(.+)$/.exec(l.trim()); return { n: p[1] || null, path: p[2] };
  });
  if (pics.some(function(p) { return !TALK_PASTED.test(p.path); })) return { text: String(text), pics: [] };
  return { text: String(text).slice(0, m.index), pics: pics };
}
// number: path, from what the operator sent in the messages that are loaded
function talkPicsKnown(items) {
  var known = {};
  (items || []).forEach(function(i) { if ((i.kind === 'operator' || i.who === 'you') && i.text) talkPasted(i.text).pics.forEach(function(p) { if (p.n) known[p.n] = p.path; }); });
  return known;
}
function talkPicHtml(n, small, path) {
  path = path || (typeof TALK !== 'undefined' && TALK.pics && TALK.pics[n]); if (!path || !talkFilesHere()) return '';
  var u = homeText(talkRawUrl(path)), name = n ? 'image ' + n : 'picture';
  return '<button type="button" class="' + (small ? 'talk-picref' : 'talk-img talk-pic') + '" data-talk-img="' + u + '" aria-label="Enlarge ' + name + '">' + (small ? name : '<img src="' + u + '" alt="' + name + '" loading="lazy">' + (n ? '<span>' + name + '</span>' : '')) + '</button>';
}
// What the operator wrote: each picture stands where its {image n} is; one that is not named in the words comes after them.
function talkMineHtml(text) {
  var got = talkPasted(text); if (!got.pics.length || !talkFilesHere()) return homeText(text);
  var left = got.pics.slice(), html = homeText(got.text).replace(/\{image (\d+)\}/g, function(all, n) {
    var at = left.findIndex(function(p) { return p.n === n; }); if (at < 0) return talkPicHtml(n, true) || all;
    return talkPicHtml(n, false, left.splice(at, 1)[0].path);
  });
  return html + (left.length ? '<div class="talk-imgs">' + left.map(function(p) { return talkPicHtml(p.n, false, p.path); }).join('') + '</div>' : '');
}
function talkFilesHere() { return typeof TALK !== 'undefined' && !!TALK.job && typeof detOpenFile === 'function' && typeof document !== 'undefined' && !!document.getElementById('det-host'); }
function talkRawUrl(path) { return '/sessions/' + encodeURIComponent((typeof TALK !== 'undefined' && TALK.job) || '') + '/file?raw=1&path=' + encodeURIComponent(path); }
// a picture opened large, in the page; Escape or a click closes it and focus goes back
function talkLightbox(url, alt, from) {
  talkLightboxClose();
  var box = document.createElement('div'); box.id = 'talk-lightbox'; box.className = 'talk-lightbox'; box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-label', alt || 'Picture');
  box.innerHTML = '<button type="button" class="home-act talk-lightbox-x" data-talk-lightbox-close>Close</button><img src="' + homeText(url) + '" alt="' + homeText(alt || 'picture') + '">';
  box.addEventListener('click', function(e) { if (e.target.tagName !== 'IMG') talkLightboxClose(); });
  talkLightbox.from = from || null; document.body.appendChild(box); box.querySelector('button').focus();
}
function talkLightboxClose() {
  var box = typeof document !== 'undefined' && document.getElementById('talk-lightbox'); if (!box) return false;
  box.remove(); if (talkLightbox.from && document.contains(talkLightbox.from)) talkLightbox.from.focus(); talkLightbox.from = null; return true;
}

// Steps an agent took one after another are one quiet line that opens; words are what you read.
function talkGroups(items) {
  var out = [];
  items.forEach(function(it) {
    var last = out[out.length - 1];
    if (it.who === 'tool' || it.who === 'note') {
      if (last && last.kind === it.who) last.items.push(it);
      else out.push({ kind: it.who, id: it.id, items: [it] });
    } else out.push({ kind: it.who, id: it.id, items: [it] });
  });
  return out;
}
// ── The calmer chat ─────────────────────────────────────────────────────────
// The server says what each item is (kind). Everything between two real messages is one quiet line;
// what the operator wrote, the answer, a question to the operator and a failure are never folded.
const TALK_SAYS = { operator: 1, peer: 1, answer: 1, question: 1, failure: 1 };
function talkClock(iso) {
  var d = new Date(iso); return isNaN(d) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
function talkSpan(a, b) {
  var s = Math.max(0, Math.round((Date.parse(b) - Date.parse(a)) / 1000));
  return isNaN(s) ? '' : s < 60 ? s + ' s' : s < 3600 ? Math.round(s / 60) + ' min' : Math.floor(s / 3600) + ' h ' + Math.round((s % 3600) / 60) + ' min';
}
// Only what the transcript proves: steps counted, files only from writes, tests only from their own summary.
function talkFacts(items) {
  var f = { steps: 0, failed: 0, files: {}, ran: 0, passed: 0, testFailed: 0, auto: 0, from: null, to: null };
  items.forEach(function(i) {
    if (i.at) { if (!f.from) f.from = i.at; f.to = i.at; }
    if (i.kind === 'automatic') f.auto++;
    if (i.kind !== 'step') return;
    f.steps++;
    var t = i.tool || {};
    if (t.ok === false) f.failed++;
    (t.files || []).forEach(function(x) { f.files[x] = 1; });
    if (t.test) { f.ran++; f.passed += t.test.passed; f.testFailed += t.test.failed; }
  });
  f.nfiles = Object.keys(f.files).length;
  return f;
}
function talkStretchLine(f, live, last) {
  var bits = [];
  if (live) bits.push('<span class="talk-live-dot" aria-hidden="true"></span>Now: ' + (function() { var t = (last && last.tool) || {}; // a command is its own words; the others say what they touch
      return t.name === 'Command' && t.summary ? homeText(t.summary) : homeText(t.name || 'working') + (t.summary ? ' ' + homeText(t.summary) : ''); })());
  else if (f.from && f.to && f.from !== f.to) bits.push('Worked ' + talkSpan(f.from, f.to));
  else bits.push('Worked');
  if (f.steps) bits.push(f.steps + (f.steps === 1 ? ' step' : ' steps'));
  if (f.nfiles) bits.push(f.nfiles + (f.nfiles === 1 ? ' file changed' : ' files changed'));
  if (f.ran) bits.push(f.testFailed ? 'tests failed (' + f.testFailed + ')' : 'tests passed (' + f.passed + ')');
  if (f.failed) bits.push('<span class="talk-step-state failed">' + f.failed + ' failed</span>');
  if (f.auto) bits.push(f.auto + (f.auto === 1 ? ' automatic message' : ' automatic messages'));
  return bits.join(' · ');
}
// running: the agent is on this turn now, so its notes while it works are shown; once the answer is
// there they fold into the line with the rest.
function talkStretches(items, running) {
  var out = [], cur = null;
  items.forEach(function(it) {
    if (it.kind === 'condensed') { cur = null; out.push({ kind: 'condensed', id: it.id, items: [it] }); return; }
    if (TALK_SAYS[it.kind]) { cur = null; out.push({ kind: 'say', id: it.id, items: [it] }); return; }
    if (!cur) { cur = { kind: 'stretch', id: it.id, items: [] }; out.push(cur); }
    cur.items.push(it);
  });
  var last = out[out.length - 1];
  if (running && last && last.kind === 'stretch') last.live = true;
  return out;
}
// The agent's memory was condensed: a quiet line, with what it held before and after in plain numbers
function talkCondensedHtml(it, name) {
  var c = it.condensed || {}, k = function(v) { return Math.round(v / 1000) + 'k'; };
  var size = typeof c.before === 'number' && typeof c.after === 'number' ? ' It held about ' + k(c.before) + ' tokens before and about ' + k(c.after) + ' after.' : '';
  var words = talkClock(it.at) + ' ' + name + ' condensed its memory' + (c.by === 'you' ? ' (asked to).' : ' (it ran full).') + size;
  return '<div class="talk-condensed" role="separator" data-item="' + homeText(it.id) + '" aria-label="' + homeText(name + ' condensed its memory') + '"><span>' + homeText(words) + '</span></div>';
}
function talkPartHtml(it) {
  if (it.kind === 'step') return talkStepHtml(it);
  if (it.kind === 'automatic') return '<pre class="talk-auto" data-item="' + homeText(it.id) + '">' + homeText(it.text) + '</pre>';
  return '<div class="talk-working" data-item="' + homeText(it.id) + '">' + talkMarkdown(it.text) + '</div>';
}
function talkStretchHtml(g, now) {
  var f = talkFacts(g.items), last = g.items.slice().reverse().find(function(i) { return i.kind === 'step'; });
  var line = '<span class="talk-clock">' + homeText(talkClock(g.items[0].at)) + '</span> ' + talkStretchLine(f, g.live, last);
  // notes written while it works are shown only while this turn is running
  var notes = g.live ? g.items.filter(function(i) { return i.kind === 'note'; }).map(function(i) { return '<div class="talk-working" data-item="' + homeText(i.id) + '">' + talkMarkdown(i.text) + '</div>'; }).join('') : '';
  return '<details class="talk-stretch' + (g.live ? ' live' : '') + '" data-key="t' + homeText(g.id) + '"><summary>' + line + '</summary>' + g.items.map(talkPartHtml).join('') + '</details>' + notes;
}
function talkSayHtml(g, name, now, you) {
  var it = g.items[0], mine = it.kind === 'operator', peer = it.kind === 'peer';
  var when = '<span class="talk-when" title="' + homeText(new Date(it.at).toLocaleString()) + '">' + homeText(talkClock(it.at)) + ' · ' + homeText(homeAgo(it.at, now)) + '</span>';
  var tag = it.kind === 'question' ? ' question' : it.kind === 'failure' ? ' failure' : '';
  var head = mine ? homeText(you || 'You') : peer ? homeText(it.from || 'An agent') + ' <span class="talk-agentmark">agent</span>' : it.kind === 'question' ? 'Question for you from ' + homeText(name) : it.kind === 'failure' ? 'It stopped' : homeText(name);
  if (it.kind === 'question') {
    var t = it.tool || {};
    return '<article class="talk-turn agent' + tag + '"><header>' + head + ' ' + when + '</header><div class="talk-plain">' + homeText(t.summary || t.detail || '') + '</div></article>';
  }
  return '<article class="talk-turn ' + (mine ? 'you' : peer ? 'agent peer' : 'agent') + tag + '" data-item="' + homeText(it.id) + '"' + (it.kind === 'failure' ? ' role="alert"' : '') + '><header>' + head + ' ' + when + '</header>' +
    (mine || peer ? (it.text ? '<div class="talk-plain">' + (mine ? talkMineHtml(it.text) : homeText(it.text)) + '</div>' : '') : talkMarkdown(it.text)) + talkImagesHtml(it.images) + '</article>';
}
// Where the operator last looked: a thin line, and the chat opens there.
function talkNewLine(items, looked) {
  if (!looked) return -1;
  var at = items.findIndex(function(i) { return i.at && i.at > looked; });
  return at > 0 ? at : -1;
}
// pictures a transcript carries inside itself: small, bounded, click to enlarge (the bytes come from /sessions/<job>/image)
function talkImagesHtml(images) {
  if (!images || !images.length || typeof TALK === 'undefined' || !TALK.job) return '';
  return '<div class="talk-imgs">' + images.map(function(im) {
    var u = '/sessions/' + encodeURIComponent(TALK.job) + '/image?ref=' + encodeURIComponent(im.ref) + talkHelper('&');
    return '<button type="button" class="talk-img" data-talk-img="' + homeText(u) + '" aria-label="Enlarge this picture"><img src="' + homeText(u) + '" alt="A picture in this conversation" loading="lazy"></button>';
  }).join('') + '</div>';
}
function talkStepHtml(it) {
  var t = it.tool || {}, state = t.ok === false ? 'failed' : t.ok == null ? 'running' : '';
  var line = '<span class="talk-step-name">' + homeText(t.name) + '</span> ' + homeText(t.summary) +
    (state ? ' <span class="talk-step-state ' + state + '">' + (state === 'failed' ? 'failed' : 'running…') + '</span>' : '');
  return t.detail ? '<details data-key="s' + homeText(it.id) + '" data-item="' + homeText(it.id) + '"><summary>' + line + '</summary><pre>' + homeText(t.detail) + '</pre>' + talkImagesHtml(t.images) + '</details>' : '<div class="talk-step" data-item="' + homeText(it.id) + '">' + line + talkImagesHtml(t.images) + '</div>';
}
function talkGroupHtml(g, name, now, you) {
  var first = g.items[0], when = '<span class="talk-when">' + homeAgo(first.at, now) + '</span>';
  if (g.kind === 'tool') {
    var failed = g.items.filter(function(i) { return i.tool && i.tool.ok === false; }).length;
    var last = g.items[g.items.length - 1].tool || {};
    if (g.items.length === 1) return '<div class="talk-steps">' + talkStepHtml(first) + '</div>';
    return '<details class="talk-steps" data-key="g' + homeText(g.id) + '"><summary>' + g.items.length + ' steps' +
      (failed ? ', ' + failed + ' failed' : '') + ' · last: ' + homeText(last.name) + ' ' + homeText(last.summary) + '</summary>' +
      g.items.map(talkStepHtml).join('') + '</details>';
  }
  if (g.kind === 'note') {
    return '<details class="talk-note" data-key="n' + homeText(g.id) + '"><summary>' + (g.items.length === 1 ? 'Automatic message' : g.items.length + ' automatic messages') + '</summary>' +
      g.items.map(function(i) { return '<pre>' + homeText(i.text) + '</pre>'; }).join('') + '</details>';
  }
  return '<article class="talk-turn ' + (g.kind === 'you' ? 'you' : 'agent') + '"><header>' + (g.kind === 'you' ? homeText(you || 'You') : homeText(name)) + ' ' + when + '</header>' +
    (g.kind === 'you' ? '<div class="talk-plain">' + talkMineHtml(first.text) + '</div>' : talkMarkdown(first.text)) + '</article>';
}
// A new id goes at the end. A known id is the same item further along: a step's result brings
// only what changed, so it is laid over what is there.
function talkMerge(items, fresh) {
  var at = {}, out = items.slice();
  out.forEach(function(i, n) { at[i.id] = n; });
  fresh.forEach(function(i) {
    if (i.id in at) {
      var was = out[at[i.id]];
      var tool = i.tool && Object.assign({}, was.tool, i.tool), had = (was.tool || {}).detail;
      // a step begun before the page opened gets its result alone: keep the command above it
      if (tool && had && tool.detail && tool.detail.indexOf(had) !== 0) tool.detail = had + '\n\n' + tool.detail;
      out[at[i.id]] = Object.assign({}, was, i, tool ? { tool: tool } : {});
    } else if (i.who) { at[i.id] = out.length; out.push(i); }
  });
  // A text that was the last word of the turn so far stops being the answer when a step follows it.
  var step = false;
  for (var n = out.length - 1; n >= 0; n--) {
    if (out[n].kind === 'operator' || out[n].kind === 'peer') break;
    if (out[n].kind === 'step' || out[n].kind === 'question') step = true;
    else if (step && out[n].kind === 'answer') out[n] = Object.assign({}, out[n], { kind: 'note' });
  }
  return out;
}

// ── Page ────────────────────────────────────────────────────────────────────
// One row: state, name, project (opens the project), then on the right the model and how full its memory is, Details and one menu.
function talkHeadHtml(a, line, now, ui) {
  if (!a) return '';
  var wide = !!TALK.project, id = homeText(a.id || '');
  var menu = '';
  if (!wide) {
    var can = a.can || [], runs = can.indexOf('send') >= 0, ended = can.indexOf('resume') >= 0, item = function(what, words, cls) {
      return '<button type="button" class="det-menu-item' + (cls || '') + '" role="menuitem" data-crew="ask" data-act="' + what + '" data-id="' + id + '">' + words + '</button>';
    };
    // the generation is here (and in Details, with the ones before it); on a phone the project and the model too, so the header is one row
    var phone = (a.project ? '<button type="button" class="det-menu-item det-phone" role="menuitem" data-crew="project" data-id="' + homeText(a.project) + '">Project: ' + homeText(a.project) + '</button>' : '') +
      (line && line.generation && line.generation.number && typeof lineageNumber === 'function' ? '<div class="det-menu-note">' + homeText(lineageNumber(line.generation)) + '</div>' : '') +
      (line && line.model ? '<div class="det-menu-note det-phone">Model: ' + (typeof modelPickHtml === 'function' ? modelPickHtml(a, crewModel(line.model), line) : homeText(crewModel(line.model))) + '</div>' : '');
    menu = '<details class="det-more"><summary class="home-act" aria-label="More">More</summary><div class="det-menu" role="menu">' + phone +
      (a.object ? '<button type="button" class="det-menu-item" role="menuitem" data-talk="map">On the map</button>' : '') +
      (/^https:\/\/claude\.ai\//.test(a.url || '') ? '<a class="det-menu-item" role="menuitem" href="' + homeText(a.url) + '" target="_blank" rel="noopener">Open on the web</a>' : '') +
      (runs ? item('restart', 'Restart') + item('stop', 'Stop', ' danger') : ended ? item('remove', 'Remove', ' danger') : '') + '</div></details>';
  }
  var asking = !wide && ui && ui.acting && ui.acting.job === a.id ? crewActsHtml(a, ui) : '';
  return '<button type="button" class="home-act talk-all" data-talk="list" aria-label="All agents"><span class="talk-all-long">All agents</span><span class="talk-all-short" aria-hidden="true">←</span></button><h2 class="det-name' + (TALK.project === '*' ? ' det-sr' : '') + '">' + (a.state ? '<span class="home-dot ' + (a.state === 'finished' && a.open ? 'idle' : a.state) + '" title="' + homeText(TALK_STATE[a.state] || '') + '"></span> ' : '') + homeText(a.name) + '</h2>' +
    '<span class="talk-when det-role">' + (a.project && !wide ? '<button type="button" class="crew-link" data-crew="project" data-id="' + homeText(a.project) + '" title="Open the project">' + homeText(a.project) + '</button>' : '') + '</span><span class="talk-space"></span>' +
    (line && line.model && !wide ? '<span class="det-model"><span class="det-modelname">' + (typeof modelPickHtml === 'function' ? modelPickHtml(a, crewModel(line.model), line) : homeText(crewModel(line.model))) + '</span>' + (line.context != null ? '<span class="det-modelname">, </span>' + pctHtml(line.context, 'det-pct', 'How much of its memory this conversation fills') : '') + '</span>' : '') +
    (wide ? '' : '<button type="button" class="home-act" data-det-toggle aria-pressed="' + !!(typeof DET !== 'undefined' && DET.shown) + '" aria-controls="det-side">Details</button>') + menu + asking;
}
// A touch screen of phone width: Enter writes a new line there, and the round Send button sends.
function talkPhone() { return !!(window.matchMedia && window.matchMedia('(max-width: 720px) and (pointer: coarse)').matches); }
function talkHasContent(a, talk) { return !!(a && ((talk.drafts[a.id] || '').trim() || (typeof pasteCount === 'function' && pasteCount(a.id)))); }
function talkSendMark() { var b = document.querySelector('.talk-send'); if (b) b.hidden = !!TALK.busy || !talkHasContent(TALK.about, TALK); }
function talkBoxHtml(a, talk) {
  if (!a || talk.project) return '';
  if (talk.sub) return '<p class="home-quiet">' + (talk.sub.kind === 'shell' ? 'This is what a command printed. ' : 'A helper answers only to the agent that started it. ') + '<button type="button" class="crew-link" data-job="' + homeText(talk.job) + '">Go to ' + homeText(a.of) + '</button></p>';
  var send = homeCan(a, 'send'), resume = homeCan(a, 'resume');
  var said = talk.said ? '<div class="home-result ' + (talk.said.ok ? 'ok' : 'bad') + '" role="' + (talk.said.ok ? 'status' : 'alert') + '">' + homeText(talk.said.detail) + '</div>' : '';
  if (!send && !resume) return said + '<p class="home-quiet">This session is open in a window of its own, so it can only be read here.</p>';
  // the whole strip is the text: no label, button or hint around it (the name is there for a screen reader)
  return said + (talk.busy === 'Starting…' ? '<p class="home-quiet" role="status">Starting ' + homeText(a.name) + '…</p>' : '') +
    '<form class="talk-form"><div id="slash-list" class="slash-list" role="listbox" aria-label="Commands" hidden></div>' + '<div id="paste-host">' + (typeof pasteStripHtml === 'function' ? pasteStripHtml(a.id) : '') + '</div>' +
    '<textarea id="talk-text" class="talk-input" rows="1" enterkeyhint="send" aria-label="Message ' + homeText(a.name) + '" aria-controls="slash-list" aria-expanded="false" aria-autocomplete="list"' +
    (send ? '' : ' placeholder="' + homeText(a.name) + ' is not running. Sending starts it again."') + (talk.busy ? ' readonly aria-busy="true"' : '') + '>' + homeText(talk.drafts[a.id] || '') + '</textarea>' +
    // on a phone the keyboard's Enter is a new line, so this round button sends; it shows only while there is something to send
    '<button type="submit" class="talk-send" aria-label="Send"' + (talk.busy || !talkHasContent(a, talk) ? ' hidden' : '') + '><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button></form>';
}
function talkBodyGroups(talk, name, now, a) { return talkBodyGroupParts(talk, name, now, a).join(''); }
// one string for each group, so a long conversation is patched from the first group that changed, not redrawn whole
function talkBodyGroupParts(talk, name, now, a) {
  if (!talk.items.some(function(i) { return i.kind; })) return talkGroups(talk.items).map(function(g) { return talkGroupHtml(g, name, now, a && a.of); });
  var last = talk.items[talk.items.length - 1], running = !!(a && a.state === 'working' && last && last.kind !== 'answer') || (last && (last.kind === 'step' || last.kind === 'note'));
  var groups = talkStretches(talk.items, running), mark = talkNewLine(talk.items, talk.looked), seen = 0, out = [];
  groups.forEach(function(g) {
    var html = '';
    if (mark >= 0 && seen <= mark && mark < seen + g.items.length) html += '<div class="talk-new" role="separator" aria-label="New since ' + homeText(talkClock(talk.looked)) + '"><span>New since ' + homeText(talkClock(talk.looked)) + '</span></div>';
    seen += g.items.length;
    out.push(html + talkGroupMemo(talk, g, name, now, a));
  });
  return out;
}
// A group whose items are the very same objects, drawn for the same words ("5 minutes ago" changes by the minute),
// is not worked out again: a long conversation took 110 ms to build 1,200 groups for one new line. talkMerge keeps
// the object of every item that did not change, so identity is the proof.
function talkGroupMemo(talk, g, name, now, a) {
  var key = [TALK.job, TALK.sub && TALK.sub.id].join('/'), memo = TALK.memo && TALK.memo.key === key ? TALK.memo : (TALK.memo = { key: key, by: {} });
  var sig = [Math.floor(now / 60000), name, a && a.of, g.kind, g.live ? 1 : 0, Object.keys(talk.pics || {}).length].join('|'), had = memo.by[g.id];
  if (had && had.sig === sig && had.items.length === g.items.length && had.items.every(function(it, k) { return it === g.items[k]; })) return had.html;
  var html = g.kind === 'stretch' ? talkStretchHtml(g, now) : g.kind === 'condensed' ? talkCondensedHtml(g.items[0], name) : talkSayHtml(g, name, now, a && a.of);
  if ((memo.n = (memo.n || 0) + 1) > 6000) { memo.by = {}; memo.n = 1; }   // a bound, for a conversation that goes on for days
  memo.by[g.id] = { sig: sig, items: g.items.slice(), html: html };
  return html;
}
// The whole body as parts: the line above the first message, each group, then what is waiting. null where the body is not a conversation.
function talkBodyParts(talk, now) {
  if (talk.project || (talk.sub && talk.sub.kind === 'shell')) return null;
  var a = talk.about, name = a ? a.name : ''; talk.pics = talkPicsKnown(talk.items);
  return [talk.older ? '<p class="home-quiet talk-older" role="status">Loading earlier…</p>' : talk.items.length ? '<p class="home-quiet talk-older">This is where it began.</p>' : '']
    .concat(talkBodyGroupParts(talk, name, now, a),
      [(talk.job && !talk.sub ? crewPermHtml(CREW, talk.job) : '') + (talk.pending ? '<article class="talk-turn you waiting"><header>You <span class="talk-when">delivered, not read yet</span></header><div class="talk-plain">' + homeText(talk.pending) + '</div></article>' : '') +
       (!talk.items.length && !talk.pending ? '<p class="home-quiet">Nothing has been said here yet.</p>' : '') + talkWorkingLine(talk, name)]);
}
// An agent at work with nothing live on the page yet (it has read your message, or finished a line and is on to the next)
// says so, quietly and not aloud: no step or note stands open at the end.
function talkWorkingLine(talk, name) {
  var a = talk.about, last = talk.items[talk.items.length - 1];
  if (!a || a.state !== 'working' || talk.sub || !last || last.kind === 'step' || last.kind === 'note' || last.kind === 'question') return '';
  return '<p class="home-quiet talk-writing" role="presentation"><span class="talk-live-dot" aria-hidden="true"></span>' + homeText(name) + ' is working on it.</p>';
}
// Patch the body: a group whose html is unchanged is left alone (and keeps its folds, scroll and selection);
// only groups that changed are replaced.
function talkPatch(box, parts, open, drawn) {
  var old = TALK.drawn, fresh = [];
  // anything else that wrote into the body since (a loading line, a retry note) means the counts are not to be trusted
  if (!old || old.job !== TALK.job || old.sub !== (TALK.sub && TALK.sub.id) || !box.firstChild || box.firstChild !== old.first || box.lastChild !== old.last) { box.innerHTML = ''; old = { parts: [], counts: [] }; }
  // what is the same at the top and the same at the bottom is left alone: earlier messages added above, or one
  // line added below, change only the new groups, however long the conversation is
  var P = old.parts, C = old.counts, p = 0, q = 0, node = box.firstChild, i, k;
  while (p < parts.length && p < P.length && P[p] === parts[p]) p++;
  while (q < parts.length - p && q < P.length - p && P[P.length - 1 - q] === parts[parts.length - 1 - q]) q++;
  for (i = 0; i < p; i++) for (k = 0; k < C[i]; k++) node = node.nextSibling;
  // between the two, a group that is the same at its place stays: once a minute "5 minutes ago" changes in several
  // messages, and the open steps between them are not to be written again
  var counts = C.slice(0, p), drop = function(n) { for (var d = 0; d < n; d++) { var gone = node; node = node.nextSibling; box.removeChild(gone); } };
  for (i = p; i < parts.length - q; i++) {
    if (i < P.length - q) {
      if (P[i] === parts[i]) { for (k = 0; k < C[i]; k++) node = node.nextSibling; counts.push(C[i]); continue; }
      drop(C[i]);
    }
    var t = document.createElement('template'); t.innerHTML = parts[i];
    var made = Array.from(t.content.childNodes); counts.push(made.length);
    made.forEach(function(n) { box.insertBefore(n, node); if (n.nodeType === 1) { fresh.push(n); } });
  }
  for (i = Math.max(p, parts.length - q); i < P.length - q; i++) drop(C[i]);
  counts = counts.concat(C.slice(P.length - q));
  // Out of view a message is not drawn and only has a guessed height, so what came in above would push the text
  // about. Each new one is drawn once, for two frames: the browser then knows its height and keeps it.
  fresh.forEach(function(n) { n.style.contentVisibility = 'visible'; });
  requestAnimationFrame(function() { requestAnimationFrame(function() { fresh.forEach(function(n) { n.style.contentVisibility = ''; }); }); });
  TALK.drawn = { job: TALK.job, sub: TALK.sub && TALK.sub.id, parts: parts, counts: counts, first: box.firstChild, last: box.lastChild };
  fresh.forEach(function(n) {
    (n.tagName === 'DETAILS' ? [n] : []).concat(Array.from(n.querySelectorAll('details'))).forEach(function(e) { e.open = drawn ? open.has(e.dataset.key) : e.hasAttribute('data-open'); });
  });
}
function talkBodyHtml(talk, now) {
  if (talk.project) return crewWorkHtml(CREW.work, CREW, now);
  if (talk.sub && talk.sub.kind === 'shell') return crewShellHtml(CREW.shell);
  var a = talk.about, name = a ? a.name : '';
  return (talk.older ? '<p class="home-quiet talk-older" role="status">Loading earlier…</p>' : talk.items.length ? '<p class="home-quiet talk-older">This is where it began.</p>' : '') +
    talkBodyGroups(talk, name, now, a) +
    (talk.job && !talk.sub ? crewPermHtml(CREW, talk.job) : '') +
    (talk.pending ? '<article class="talk-turn you waiting"><header>You <span class="talk-when">delivered, not read yet</span></header><div class="talk-plain">' + homeText(talk.pending) + '</div></article>' : '') +
    (!talk.items.length && !talk.pending ? '<p class="home-quiet">Nothing has been said here yet.</p>' : '');
}

// The context bar under the header, and the side panel: open or shut, its width, and who it covers.
const DET_WIDTH_KEY = 'osiris.details.width', DET_OPEN_KEY = 'osiris.details.open', DET_CHAT_MIN = 480;
function detLayout(status) {
  var main = document.querySelector('.talk-main'); if (!main) return;
  var wide = !!TALK.project;
  DET.shown = wide || (DET.userOpen == null ? (function() { if (window.matchMedia && matchMedia('(max-width: 720px)').matches) return false; /* a phone opens on the chat */ try { return sessionStorage.getItem(DET_OPEN_KEY) !== 'no'; } catch (e) { return true; } })() : DET.userOpen);
  if (typeof firstdayHidesDetails === 'function' && firstdayHidesDetails()) DET.shown = false;
  document.body.classList.toggle('firstday-bare', typeof firstdayHidesDetails === 'function' && firstdayHidesDetails());   // an install with no seats: nothing to show there yet
  main.classList.toggle('det-wide', wide); main.classList.toggle('det-shut', !DET.shown);
  var avail = main.clientWidth || 1200, narrow = avail < 900;   // a narrow page shares its width: 320 px of details, the rest chat
  var w = DET.width || (function() { try { return Number(sessionStorage.getItem(DET_WIDTH_KEY)) || (narrow ? 320 : 420); } catch (e) { return narrow ? 320 : 420; } })();
  var over = !wide && DET.shown && avail - w < (narrow ? 340 : DET_CHAT_MIN);
  main.classList.toggle('det-over', over);
  main.style.setProperty('--det-w', Math.max(300, Math.min(w, Math.max(300, avail - 80))) + 'px');
  var bar = talkEl('talk-ctx'), pct = status && status.context != null && !wide ? status.context : null;
  if (bar) {
    bar.hidden = pct == null;
    if (pct != null) {
      bar.style.setProperty('--ctx', pct + '%'); bar.setAttribute('aria-valuenow', pct); bar.setAttribute('aria-valuetext', pct + ' percent'); bar.dataset.level = pctLevel(pct);
      bar.textContent = '';
    }
  }
  document.querySelectorAll('[data-det-tab]').forEach(function(b) { var on = (b.dataset.detTab === 'details') === !!DET.shown; b.setAttribute('aria-selected', String(on)); b.classList.toggle('on', on); });
  var tog = document.querySelector('[data-det-toggle]'); if (tog) tog.setAttribute('aria-pressed', String(!!DET.shown));
}
// ── The address says what is open: back, forward and reload work ────────────
// ?open=global | project:NAME | who:NAME | agent:JOB, v=list|chat|details, f=filter, i=open row
const ADDR = { busy: false, last: null, applied: false };
function talkAddress() {
  var q = new URLSearchParams(location.search);
  return { open: q.get('open'), v: q.get('v'), f: q.get('f'), i: q.get('i'), at: q.get('at'), sub: q.get('sub') };
}
function talkAddressHere() {
  var open = TALK.project ? (TALK.project === '*' ? 'global' : (CREW.who ? 'who:' : 'project:') + TALK.project) : TALK.job ? 'agent:' + TALK.job : '';
  var page = talkEl('talk-list') && talkEl('talk-list').closest('.talk');
  var v = page && page.classList.contains('picking') ? 'list' : (TALK.project || DET.shown) ? 'details' : 'chat';
  return { open: open, v: v, f: DET.filter, i: DET.sel, at: TALK.job && !TALK.project ? TALK.at : null, sub: TALK.job && TALK.sub ? TALK.sub.kind + ':' + TALK.sub.id : null };
}
// A new entry for each place the reader goes; the same place twice is one.
function talkAddressPush(replace) {
  if (ADDR.busy || typeof history === 'undefined') return;
  if (typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE !== 'conversations') return;   // the Map's address is the Map's, whatever is opened behind it
  var here = talkAddressHere(); if (!here.open) return;
  var q = new URLSearchParams(); q.set('open', here.open); q.set('v', here.v); if (here.f) q.set('f', here.f); if (here.i) q.set('i', here.i); if (here.at) q.set('at', here.at); if (here.sub) q.set('sub', here.sub);
  var next = '?' + q.toString(); if (next === ADDR.last) return;
  var first = ADDR.last === null; ADDR.last = next;
  try { history[replace || first ? 'replaceState' : 'pushState']({ osiris: 'conversations' }, '', next + location.hash); } catch (e) { /* a page that cannot change its address */ }
}
// Open what an address says, without adding to the history.
function talkApplyAddress(a) {
  ADDR.busy = true;
  try {
    var o = a.open || '', here = talkAddressHere();
    DET.want = { f: a.f, i: a.i }; TALK.want = a.at || null; var sp = /^(helper|shell):(.+)$/.exec(a.sub || ''); TALK.wantSub = sp ? { kind: sp[1], id: sp[2] } : null;
    if (a.v === 'list') { if (!here.open) talkOpenProject('*', false); talkPicking(true); }
    else {
      talkPicking(false);
      if (o !== here.open) {
        if (o === 'global') talkOpenProject('*', false);
        else if (o.indexOf('project:') === 0) talkOpenProject(o.slice(8), false);
        else if (o.indexOf('who:') === 0) talkOpenProject(o.slice(4), true);
        else if (o.indexOf('agent:') === 0) talkOpen(o.slice(6), false, TALK.wantSub || undefined);
      } else if (a.at && o.indexOf('agent:') === 0) { talkGoTo(a.at); } else { DET.filter = detGroupOf(a.f); DET.sel = a.i || null; DET.file = null; detPaint(true); if (a.i) detOpenRow(a.i); }
      if (o.indexOf('agent:') === 0) { DET.userOpen = a.v === 'details'; detLayout(); }
    }
  } finally { ADDR.busy = false; ADDR.last = location.search; }
}
// From anywhere in the console: open Details on one scope, filter and row, by its own address.
// `open` is global, project:NAME, who:NAME or agent:JOB; f the filter; i the row (m:<exchange> for mail).
async function openDetails(open, f, i) { return openAddress({ open: open, v: 'details', f: f, i: i }); }
// Any place of the page by its address: {open, v: list|chat|details, f, i, at, sub}. `at` is an item of a
// conversation (v=chat), `sub` a helper of that agent. The search opens every hit through this.
async function openAddress(a) {
  if (typeof closeOverlay === 'function') closeOverlay(true); // a page open over this one gives way
  var q = new URLSearchParams(); q.set('open', a.open); q.set('v', a.v || 'details');
  ['f', 'i', 'at', 'sub'].forEach(function(k) { if (a[k]) q.set(k, a[k]); });
  try { history.pushState({ osiris: 'conversations' }, '', '?' + q.toString() + location.hash); } catch (e) { /* a page that cannot change its address */ }
  var here = { open: a.open, v: a.v || 'details', f: a.f || null, i: a.i || null, at: a.at || null, sub: a.sub || null };
  if (talkOpenNow() && talkEl('talk-list')) { ADDR.applied = true; talkApplyAddress(here); return; }
  ADDR.applied = false; // Agents is drawn next, and reads the address
  await switchSurface('conversations');
}
function talkEl(id) { return document.getElementById(id); }
function talkOpenNow() { return typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE === 'conversations'; }
function talkClose() { talkKeepPlace(); if (TALK.reads) TALK.reads.abort(); TALK.reads = new AbortController(); if (TALK.source) { TALK.source.close(); TALK.source = null; } TALK.turn++; }
function talkSessions() { return (typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.sessions) || []; }

// Where the reader is: the first items in view and how far each stands from the top. Several, because the
// first may be folded away when earlier steps are joined to it.
function talkPlace(box) {
  var r0 = box.getBoundingClientRect(), all = box.querySelectorAll('[data-item]'), seen = [];
  for (var i = 0; i < all.length && seen.length < 12; i++) {
    var r = all[i].getBoundingClientRect(); if (r.top > r0.bottom) break;
    if (r.height && r.bottom > r0.top + 1) seen.push({ id: all[i].dataset.item, top: r.top - r0.top });
  }
  return seen.length ? seen : null;
}
// The first of a place's items that can still be seen: {el, top}.
function talkStand(box, place) {
  for (var i = 0; i < place.length; i++) { var el = talkItem(box, place[i].id); if (el && el.getBoundingClientRect().height) return { el: el, top: place[i].top }; }
  return null;
}
function talkItem(box, id) { return Array.from(box.querySelectorAll('[data-item]')).find(function(e) { return e.dataset.item === String(id); }); }
// Stay there while the page settles. A message that was not drawn yet has a guessed height, so one jump to "the
// end" landed far above it once the real heights came. `place` null is the end. The reader's own scrolling ends it.
function talkHold(place) {
  var box = talkEl('talk-body'), mine = TALK.hold = (TALK.hold || 0) + 1, still = 0, n = 0, last = -1; if (!box) return;
  TALK.holding = true;
  var step = function() {
    if (mine !== TALK.hold) return;
    if (!box.isConnected) { TALK.holding = false; return; }
    if (place) { var at = talkStand(box, place); if (at) box.scrollTop += at.el.getBoundingClientRect().top - box.getBoundingClientRect().top - at.top; }
    else if (TALK.follow) box.scrollTop = box.scrollHeight;
    still = box.scrollHeight === last ? still + 1 : 0; last = box.scrollHeight;
    if (still < 4 && ++n < 60) { requestAnimationFrame(step); return; }
    TALK.holding = false; talkLatestShow(); talkFill();
  };
  step();
}
function talkLetGo() { if (TALK.holding) { TALK.hold++; TALK.holding = false; talkScrolled(); } }
function talkScrolled() {
  var box = talkEl('talk-body'); if (!box || TALK.holding || TALK.project) return;
  TALK.follow = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  talkLatestShow(); talkFill();
  clearTimeout(TALK.placeTimer); TALK.placeTimer = setTimeout(talkKeepPlace, 150);
}
// Every conversation is found again where it was left; one left at its end opens at its end.
function talkKeepPlace() {
  var box = talkEl('talk-body'); if (!box || !TALK.job || TALK.sub || !TALK.drawn || TALK.drawn.job !== TALK.job || !box.clientHeight || TALK.holding) return;
  (TALK.places = TALK.places || {})[TALK.job] = TALK.follow ? null : talkPlace(box);
}
// Earlier messages come by themselves, before the top is reached and while the page is not full.
function talkFill() {
  var box = talkEl('talk-body'); if (!box || !TALK.older || TALK.reading || !box.clientHeight || Date.now() < (TALK.olderWait || 0)) return;
  if (box.scrollTop < Math.max(600, box.clientHeight)) talkOlder();
}
// A small arrow at the edge of the text, only while the end is out of sight; it is marked when something new came.
function talkLatestShow() {
  var b = talkEl('talk-latest'); if (!b) return;
  if (TALK.follow) TALK.unseen = false;
  b.hidden = TALK.follow || !!TALK.project; b.classList.toggle('new', !!TALK.unseen);
  b.setAttribute('aria-label', TALK.unseen ? 'Something new: go to the newest' : 'Go to the newest');
}
function talkToEnd() { TALK.follow = true; talkHold(null); talkLatestShow(); }

// Redraw the words. Whoever is reading further up stays where they are.
function talkPaint(older) {
  var box = talkEl('talk-body'); if (!box) return;
  if (TALK.project) { talkLatestShow(); return; } // the details fill the whole space
  var sel = window.getSelection();
  if (String(sel) && box.contains(sel.anchorNode) && !older) { TALK.behind = true; return; } // a selection is not pulled away
  TALK.behind = false;
  var open = new Set(Array.from(box.querySelectorAll('details[open]')).map(function(e) { return e.dataset.key; }));
  var drawn = !!box.querySelector('details'), was = document.activeElement;
  var typed = was && box.contains(was) && was.tagName === 'TEXTAREA' ? { id: was.id, at: was.selectionStart } : null;
  var place = TALK.follow ? null : talkPlace(box), top = box.scrollTop;
  var parts = talkBodyParts(TALK, (typeof netNow === 'function' ? netNow() : Date.now()));
  if (parts) talkPatch(box, parts, open, drawn);
  else { TALK.drawn = null; box.innerHTML = talkBodyHtml(TALK, (typeof netNow === 'function' ? netNow() : Date.now())); box.querySelectorAll('details').forEach(function(e) { e.open = drawn ? open.has(e.dataset.key) : e.hasAttribute('data-open'); }); }
  if (typed) { var back = document.getElementById(typed.id); if (back) { back.focus({ preventScroll: true }); back.setSelectionRange(typed.at, typed.at); } }
  if (!TALK.follow) box.scrollTop = top;
  talkHold(place); talkLatestShow();
}
function talkPaintFrame() {
  var now = (typeof netNow === 'function' ? netNow() : Date.now()), list = talkEl('talk-list'); if (!list) return;
  var at = { job: TALK.job, sub: TALK.sub && TALK.sub.id, project: CREW.who ? null : TALK.project }, here = [at.job, at.sub, at.project].join('/');
  var page = list.closest('.talk'); if (page) page.classList.toggle('wide', !!LIST.wide);
  listApplyWidth();
  LIST.hold = list.matches(':hover') || list.contains(document.activeElement);
  var html = (typeof homeitemsUnsureHtml === 'function' ? homeitemsUnsureHtml(typeof HOME_DATA !== 'undefined' ? HOME_DATA : null) : '') + crewTreeHtml(typeof HOME_DATA !== 'undefined' && HOME_DATA ? talkSessions() : null, typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.startable, CREW, at);
  if (TALK.listed !== html) {
    var open = new Set(Array.from(list.querySelectorAll('details[open]')).map(function(e) { return e.dataset.key; })), top = list.scrollTop;
    var had = list.contains(document.activeElement) && document.activeElement.dataset, key = had && [had.crew, had.of, had.id, had.job, had.list, had.kind, had.key].join('/');
    list.innerHTML = html; TALK.listed = html;
    list.querySelectorAll('details').forEach(function(e) { e.open = open.has(e.dataset.key); });
    list.scrollTop = top;
    if (had && key.replace(/\//g, '')) list.querySelectorAll('button, input').forEach(function(e) { var d = e.dataset; if ([d.crew, d.of, d.id, d.job, d.list, d.kind, d.key].join('/') === key) e.focus({ preventScroll: true }); });
  }
  if (list.dataset.here !== here) { // show which one is open, once, and never fight the reader's scrolling
    var mark = list.querySelector('[aria-current]');
    if (mark) { var fold = mark.closest('details'); if (fold) fold.open = true; mark.scrollIntoView({ block: 'nearest' }); list.dataset.here = here; }
  }
  var live = !TALK.sub && CREW.live && CREW.live.sessions[TALK.job], head = talkHeadHtml(TALK.about, live && Object.assign({}, live.status, { generation: live.generation }), now, CREW);
  detLayout(live && live.status);
  if (TALK.headed !== head) { talkEl('talk-head').innerHTML = head; TALK.headed = head; }
}
// Puts words where the caret stands, as if they were typed, so Ctrl+Z takes them back.
function talkType(t, words) {
  t.focus({ preventScroll: true });
  if (!(document.execCommand && document.execCommand('insertText', false, words))) { t.setRangeText(words, t.selectionStart, t.selectionEnd, 'end'); t.dispatchEvent(new Event('input', { bubbles: true })); }
  if (t.selectionEnd === t.value.length) t.scrollTop = t.scrollHeight;
}
// One line, taller as more is typed. The style does it (field-sizing) where the browser knows how.
function talkGrow(t) {
  if (!t || (window.CSS && CSS.supports && CSS.supports('field-sizing', 'content'))) return;
  t.style.height = 'auto'; t.style.height = t.scrollHeight + 'px';
}
function talkPaintBox(focus) {
  var box = talkEl('talk-box'); if (!box) return;
  var had = document.activeElement && document.activeElement.id === 'talk-text' ? document.activeElement.selectionStart : null;
  box.innerHTML = talkBoxHtml(TALK.about, TALK);
  var t = talkEl('talk-text');
  // on a touch screen the keyboard would cover half the page unasked
  if (focus && window.matchMedia && window.matchMedia('(pointer: coarse)').matches) focus = false;
  talkGrow(t);
  if (t && typeof slashPaint === 'function') setTimeout(slashPaint, 0);
  if (t && (focus || had != null)) { t.focus({ preventScroll: true }); if (had != null) t.setSelectionRange(had, had); }
}
// Home is read every few seconds anyway; its rows say who is running and what can be done.
function talkFromHome() {
  if (!talkOpenNow()) return;
  crewTick();
  var row = !TALK.sub && talkSessions().find(function(s) { return s.id === TALK.job; });
  if (row && TALK.about) {
    var could = JSON.stringify(TALK.about.can);
    TALK.about = Object.assign({}, TALK.about, row);
    if (JSON.stringify(row.can) !== could && !TALK.busy) talkPaintBox();
  }
  talkPaintFrame();
}

function talkHelper(mark) { return TALK.sub && TALK.sub.kind === 'helper' ? mark + 'helper=' + encodeURIComponent(TALK.sub.id) : ''; }
// every read of a conversation goes through the one helper that survives a dropped network
function talkNet(url, init) { return typeof netFetch === 'function' ? netFetch(url, init) : fetch(url, init); }
async function talkRead(job, before) {
  var res = await talkNet('/sessions/' + encodeURIComponent(job) + '/conversation?limit=60' + (before ? '&before=' + encodeURIComponent(before) : '') + talkHelper('&'), { signal: TALK.reads.signal });
  var out = null; try { out = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || !out || !Array.isArray(out.items)) throw new Error((out && typeof out.detail === 'string' && out.detail) || 'The console answered with error ' + res.status + '.');
  return out;
}
async function talkOpen(job, focus, sub) {
  talkClose();
  var turn = TALK.turn;
  var row = talkSessions().find(function(s) { return s.id === job; });
  if (sub) { // a helper or a command of this session: its name comes from the tree
    var kids = CREW.live && CREW.live.sessions[job] ? CREW.live.sessions[job].children : [], kid = kids.find(function(c) { return c.id === sub.id; }) || {}, owner = row ? row.name : 'the agent';
    row = { id: job, name: kid.name || (sub.kind === 'shell' ? 'Command' : 'Helper'), state: kid.running ? 'working' : 'finished', project: (sub.kind === 'shell' ? 'Command of ' : 'Helper of ') + owner, of: owner, can: [], url: '', object: null };
  }
  detScope(sub ? 'agent' : 'agent', job, row ? row.name : job);
  Object.assign(TALK, { at: TALK.job === job ? TALK.at : null, job: job, sub: sub || null, project: null, about: row || null, items: [], older: null, pending: null, busy: '', said: null, follow: true });
  try { sessionStorage.setItem(TALK_KEY, job); } catch (e) { /* a reload then asks again */ }
  talkPicking(false); talkPaintFrame(); talkPaintBox(); talkAddressPush();
  var body = talkEl('talk-body'); if (body) body.innerHTML = '<p class="home-quiet">Loading…</p>';
  if (sub && sub.kind === 'shell') { CREW.shell = null; crewShell(job, sub.id, turn); return; }
  try {
    var got = await talkRead(job);
    if (turn !== TALK.turn) return;
    TALK.tries = 0; TALK.about = Object.assign({}, got, { items: null }, row || {});
    TALK.items = got.items; TALK.older = got.older;
    TALK.looked = null; try { TALK.looked = (await (await talkNet('/sessions/' + encodeURIComponent(job) + '/looked')).json()).at; } catch (e) { /* no mark: open at the end */ }
    if (turn !== TALK.turn) return;
    var place = !sub && TALK.places && TALK.places[job];
    TALK.follow = !place; TALK.unseen = false;
    talkPaintFrame(); talkPaintBox(focus); talkPaint();
    talkListen(job, got.latest, turn);
    if (place && !TALK.want) talkBackTo(place, turn);
    if (TALK.want) { var want = TALK.want; TALK.want = null; talkGoTo(want); }
  } catch (e) {
    if (turn !== TALK.turn || !body) return;
    // it tries again by itself, with a growing pause, and says so in one quiet line
    TALK.tries = (TALK.tries || 0) + 1; var wait = Math.min(60, 2 * Math.pow(2, TALK.tries - 1));
    body.innerHTML = '<p class="home-quiet" role="status">Could not read this conversation (' + homeText(String(e.message).replace(/Failed to fetch/i, 'the console did not answer')) + '). Trying again in ' + wait + ' s. <button type="button" class="home-act" data-talk="retry">Try now</button></p>';
    clearTimeout(TALK.retryTimer); TALK.retryTimer = setTimeout(function() { if (turn === TALK.turn && talkOpenNow()) talkOpen(job, false, TALK.sub); }, wait * 1000);
  }
}
// Back to where this conversation was left, reading back as far as that takes.
async function talkBackTo(place, turn) {
  var box = talkEl('talk-body');
  for (var n = 0; n < 10 && box && !talkStand(box, place) && TALK.older && turn === TALK.turn; n++) { TALK.olderWait = 0; await talkOlder(); }
  if (turn !== TALK.turn || !box) return;
  if (talkStand(box, place)) { TALK.follow = false; talkHold(place); } else talkToEnd();
}
// A project instead of a session: everything open in it, to act on here.
// With `who`, an agent's own open work in every project.
function talkOpenProject(name, who) {
  talkClose();
  Object.assign(TALK, { job: null, sub: null, project: name, about: { name: who ? 'Open work of ' + name : name === '*' ? 'Global' : name, project: '' }, items: [], older: null, pending: null, busy: '', said: null, follow: false });
  CREW.work = null; CREW.undo = null; CREW.who = !!who;
  detScope(name === '*' ? 'global' : who ? 'agent' : 'project', name === '*' ? null : name, name === '*' ? 'Everything' : name);
  var body = talkEl('talk-body'); if (body) { body.innerHTML = ''; body.scrollTop = 0; }
  talkPicking(false); talkPaintFrame(); talkPaintBox(); talkPaint(); crewWork(name); talkAddressPush();
}
// On a phone the tree and the conversation take turns.
// The list a phone starts on is the first place in the history: the first conversation opened from it is a new
// entry, so Back comes to the list and not out of the console. (A conversation restored at the start replaces.)
function talkPicking(on) { var page = talkEl('talk-list') && talkEl('talk-list').closest('.talk'); if (page) page.classList.toggle('picking', on); if (on) { if (ADDR.last === null && !talkAddress().open) ADDR.last = location.search; talkAddressPush(); } }
function talkListen(job, after, turn) {
  var take = function(ev) {
    if (turn !== TALK.turn) return;
    var it; try { it = JSON.parse(ev.data); } catch (e) { return; }
    if (it.who === 'you') TALK.pending = null;
    if (!TALK.follow && !TALK.items.some(function(i) { return i.id === it.id; })) TALK.unseen = true;
    TALK.items = talkMerge(TALK.items, [it]); talkAnnounce(it, turn);
    // a long conversation is not redrawn for every line that streams in: at most four times a second once it is long
    cancelAnimationFrame(TALK.frame); clearTimeout(TALK.frameTimer);
    var wait = TALK.items.length > 300 ? Math.max(0, 250 - (Date.now() - (TALK.paintedAt || 0))) : 0;
    TALK.frameTimer = setTimeout(function() { TALK.frame = requestAnimationFrame(function() { TALK.paintedAt = Date.now(); talkPaint(); }); }, wait);
  };
  var helper = talkHelper('&');
  TALK.source = liveStream(function(last) {
    return '/sessions/' + encodeURIComponent(job) + '/conversation/stream?after=' + encodeURIComponent(last || after || '0') + helper;
  }, {
    item: take, update: take,
    reset: function() { if (turn === TALK.turn) talkOpen(job, false, TALK.sub); }
  }, {
    wanted: function() { return turn === TALK.turn && talkOpenNow(); },
    refused: function() {
      if (turn !== TALK.turn) return;
      TALK.said = { ok: false, detail: 'New words no longer arrive here. Open the conversation again to carry on.' }; talkPaintBox();
    }
  });
}
// What a screen reader hears for something new: one short polite line, never the text itself. A line that may still turn out
// to be a note (a step follows it) is said only once it has settled.
function talkAnnounce(it, turn) {
  if (!it || !it.id || (it.kind !== 'answer' && it.kind !== 'question' && it.kind !== 'failure' && it.kind !== 'peer')) return;
  setTimeout(function() {
    if (turn !== TALK.turn || document.hidden) return;
    var now = TALK.items.find(function(i) { return i.id === it.id; }); if (!now || TALK.said_ids && TALK.said_ids[it.id]) return;
    var kind = now.kind, name = (TALK.about && TALK.about.name) || 'The agent';
    var say = kind === 'answer' ? name + ' answered.' : kind === 'question' ? name + ' has a question for you.' : kind === 'failure' ? name + ' stopped.' : kind === 'peer' ? (now.from || 'An agent') + ' sent a message.' : '';
    if (!say) return;
    (TALK.said_ids = TALK.said_ids || {})[it.id] = 1;
    var live = talkEl('talk-live'); if (live) { live.textContent = ''; setTimeout(function() { live.textContent = say; }, 50); }
  }, 3000);
}
// A place inside the open conversation: read back as far as it takes, open every fold around it, bring it into view.
async function talkGoTo(id) {
  var turn = TALK.turn, box = talkEl('talk-body'), find = function() { return box && Array.from(box.querySelectorAll('[data-item]')).find(function(e) { return e.dataset.item === String(id); }); };
  for (var n = 0; n < 40 && !find() && TALK.older && turn === TALK.turn; n++) await talkOlder();
  if (turn !== TALK.turn) return;
  var el = find();
  if (!el) { TALK.said = { ok: false, detail: 'That place could not be found in this conversation.' }; talkPaintBox(); return; }
  TALK.at = String(id); TALK.follow = false;
  for (var up = el.parentElement; up && up !== box; up = up.parentElement) if (up.tagName === 'DETAILS') up.open = true;
  if (el.tagName === 'DETAILS') el.open = true;
  talkHold([{ id: id, top: box.clientHeight / 3 }]);
  el.classList.add('talk-at'); setTimeout(function() { el.classList.remove('talk-at'); }, 3000);
  talkLatestShow(); talkAddressPush(true);
}
async function talkOlder() {
  var turn = TALK.turn, before = TALK.older; if (!before) return;
  if (TALK.reading) { await new Promise(function(done) { setTimeout(done, 120); }); return; }
  TALK.reading = true;
  try {
    var got = await talkRead(TALK.job, before);
    if (turn !== TALK.turn) return;
    TALK.items = got.items.concat(TALK.items); TALK.older = got.older; talkPaint(true);
  } catch (e) { TALK.olderWait = Date.now() + 5000; if (turn === TALK.turn) { TALK.said = { ok: false, detail: 'Earlier messages could not be read: ' + e.message }; talkPaintBox(); } }
  finally { TALK.reading = false; }
}
// A send whose answer never came (the console restarted, the link dropped).
function talkLost(out) { return /^Could not reach the console|answered with error 5/.test(String((out && out.detail) || '')); }
// How long after a send with no answer the page looks (the wait before each look, ms).
const TALK_LOOKS = [1500, 3000, 5000];
// Did these words arrive? true: they are in the conversation; false: the conversation was read and they are not;
// null: it could not be read (the console may still be starting). Tried over about ten seconds.
// `mark` is the id of the newest item there was when the send began: only what stands after it can be this send.
// (The same words earlier, "yes" and "continue" are the usual ones, are an older message and prove nothing.)
async function talkArrived(job, text, mark) {
  var looked = null;   // not there at the first look is not lost yet: every look is made
  for (var i = 0; i < TALK_LOOKS.length; i++) {
    await new Promise(function(done) { setTimeout(done, TALK_LOOKS[i]); });
    try {
      var got = await talkRead(job), items = got.items, at = mark == null ? -1 : items.findIndex(function(it) { return String(it.id) === String(mark); });
      looked = (at >= 0 ? items.slice(at + 1) : items).some(function(it) { return (it.kind === 'operator' || it.who === 'you') && String(it.text || '').trim() === text; });
      if (looked) return true;
    } catch (e) { /* not back yet */ }
  }
  return looked;
}
async function talkSend() {
  var a = TALK.about, text = a && (TALK.drafts[a.id] || '').trim(), turn = TALK.turn, pics = a && typeof pasteCount === 'function' ? pasteCount(a.id) : 0;
  if ((!text && !pics) || TALK.busy) return;
  TALK.said = null;
  var done = function(out) { if (turn !== TALK.turn) return false; TALK.busy = ''; TALK.said = out; talkPaintBox(true); return true; };
  if (!homeCan(a, 'send')) {
    TALK.busy = 'Starting…'; talkPaintBox();
    var woke = await homePost('/home/resume', { sessions: [a.id] }), first = (woke.results || [])[0] || woke;
    if (!first.ok) { done({ ok: false, detail: first.detail || 'It could not be started.' }); return; }
    if (turn === TALK.turn) TALK.about = Object.assign({}, TALK.about, { can: ['send'], state: 'idle' });
  }
  TALK.busy = 'Sending…'; if (turn === TALK.turn) talkPaintBox();
  var newest = TALK.items.length ? TALK.items[TALK.items.length - 1].id : null;   // what stood last when this send began
  var out = pics ? await pasteSend(a.id, text) : await homePost('/home/send', { session: a.id, text: text });
  if (!out.ok && !pics && talkLost(out)) {   // the answer was lost, maybe the words were not: look before it can be sent twice
    if (turn === TALK.turn) { TALK.busy = 'Checking whether it arrived…'; talkPaintBox(); }
    var arrived = await talkArrived(a.id, text, newest);
    var busy = (turn === TALK.turn && TALK.about ? TALK.about : a).state === 'working';
    if (arrived === false && busy) arrived = null;   // in the middle of a step an agent takes words in only after it: not seen is not lost
    if (arrived === true) out = { ok: true };
    else out = Object.assign({}, out, { detail: out.detail + (arrived === null ? ' It may still have arrived: look in the conversation before sending it again.' : ' It did not arrive; what you wrote is kept.') });
  }
  if (out.ok) { delete TALK.drafts[a.id]; talkDraftsSave(); }  // kept on failure, so nothing typed is ever lost
  if (done(out.ok ? null : { ok: false, detail: out.detail || 'It was not delivered.' }) && out.ok) { TALK.pending = text || (pics > 1 ? pics + ' pictures' : 'A picture'); TALK.follow = true; talkPaint(); }
}

function talkClick(e) {
  if (e.target.closest && e.target.closest('#talk-lightbox')) return;
  var cp = e.target.closest && e.target.closest('[data-talk-copy]');
  if (cp) {
    var code = cp.parentNode.querySelector('code'), text = code ? code.textContent.replace(/\n$/, '') : '';
    var said = function(w) { cp.textContent = w; setTimeout(function() { cp.textContent = 'Copy'; }, 1600); };
    try { navigator.clipboard.writeText(text).then(function() { said('Copied'); }, function() { said('Not copied'); }); } catch (x) { said('Not copied'); }
    return;
  }
  var pth = e.target.closest && e.target.closest('[data-talk-path]'); if (pth) { e.preventDefault(); detOpenFile(pth.dataset.talkPath, Number(pth.dataset.line) || 0); return; }
  var img = e.target.closest && e.target.closest('[data-talk-img]'); if (img) { talkLightbox(img.dataset.talkImg, (img.querySelector('img') || {}).alt, img); return; }
  if (!e.target.closest || !e.target.closest('.talk')) return;
  var tab = e.target.closest('[data-det-tab]'); if (tab) { DET.userOpen = tab.dataset.detTab === 'details'; detLayout(); talkAddressPush(); return; }
  if (e.target.closest('[data-det-toggle]')) { DET.userOpen = !DET.shown; try { sessionStorage.setItem(DET_OPEN_KEY, DET.userOpen ? 'yes' : 'no'); } catch (x) { /* private window */ } detLayout(); talkAddressPush(); return; }
  var pick = e.target.closest('[data-job]'); if (pick) { talkOpen(pick.dataset.job, true); return; }
  var b = e.target.closest('[data-talk]'); if (!b) return;
  var what = b.dataset.talk;
  if (what === 'retry') talkOpen(TALK.job, false, TALK.sub);
  else if (what === 'list') talkPicking(true);
  else if (what === 'latest') { talkToEnd(); talkPaint(); }
  else if (what === 'map' && TALK.about) homeOnMap(TALK.about.object);
}
// From anywhere in the console: open this session's conversation.
async function openConversation(job) {
  try { sessionStorage.setItem(TALK_KEY, job); } catch (e) { /* private window */ }
  TALK.job = job; TALK.sub = null; TALK.project = null;
  if (typeof closeOverlay === 'function') closeOverlay(true);
  // Agents already drawn is kept as it is: the agent is opened in it, not drawn again
  if (talkOpenNow() && talkEl('talk-list')) { talkOpen(job, true); return; }
  await switchSurface('conversations');
}
// The session that was active most recently, running ones before ended ones.
function talkLatest(sessions) {
  var live = (sessions || []).filter(function(s) { return s.state !== 'finished' && s.state !== 'stopped'; });
  var pool = live.length ? live : (sessions || []);
  var best = null;
  pool.forEach(function(s) { if (!best || String(s.at || '') > String(best.at || '')) best = s; });
  return best ? best.id : null;
}
// The first draw can come before every script has arrived (a slow connection, or an address that
// opens this page at once). It waits for what it needs, for up to half a minute, and says so.
function talkParts() {
  return typeof DET !== 'undefined' && typeof detScope === 'function' && typeof detPaint === 'function' && typeof crewTreeHtml === 'function' && typeof homeLoad === 'function';
}
function talkWhenReady() {
  return new Promise(function(resolve) {
    var tries = 0, t = setInterval(function() { if (talkParts() || ++tries > 300) { clearInterval(t); resolve(talkParts()); } }, 100);
    if (talkParts()) { clearInterval(t); resolve(true); }
  });
}
async function renderConversations() {
  showPanel();
  var turn = PANEL_TURN;
  if (!talkParts()) {
    $('result').innerHTML = '<p class="home-quiet" role="status">Loading the page…</p>';
    if (!(await talkWhenReady())) { $('result').innerHTML = '<p class="home-result bad" role="alert">Part of this page did not arrive. <button type="button" class="home-act" onclick="location.reload()">Reload</button></p>'; return; }
    if (turn !== PANEL_TURN) return;
  }
  TALK.ready = false;   // a second visit while this one is still being drawn must draw it again, not trust a half-built page
  try { await talkRender(turn); if (turn === PANEL_TURN) TALK.ready = true; }
  catch (e) { // one broken part never leaves the page empty
    if (turn === PANEL_TURN) $('result').innerHTML = '<p class="home-result bad" role="alert">This page could not be drawn: ' + homeText((e && e.message) || e) + ' <button type="button" class="home-act" onclick="renderConversations()">Try again</button></p>';
  }
}
async function talkRender(turn) {
  $('result').innerHTML = '<div class="talk crew"><h2 class="det-sr">Agents</h2><nav id="talk-list" class="talk-list" aria-label="Projects and agents"></nav><div class="talk-resize" role="separator" aria-orientation="vertical" tabindex="0" aria-label="Resize the agent list" aria-valuemin="64" aria-valuemax="480" aria-valuenow="290" title="Drag, or press Left and Right"></div><section class="talk-main"><div id="talk-head" class="talk-head"></div>' +
    '<div class="det-tabs" role="tablist" aria-label="Chat or details"><button type="button" role="tab" data-det-tab="chat">Chat</button><button type="button" role="tab" data-det-tab="details">Details</button></div><div class="talk-split"><div class="talk-chat"><p id="talk-live" class="det-sr" role="status" aria-live="polite" aria-atomic="true"></p><div id="talk-ctx" class="det-ctx" role="progressbar" aria-label="How much of its memory this conversation fills" aria-valuemin="0" aria-valuemax="100" hidden></div><div id="talk-body" class="talk-body" tabindex="0" aria-label="Conversation"></div><div class="talk-edge"><button type="button" id="talk-latest" class="talk-latest" data-talk="latest" aria-label="Go to the newest" title="Newest (End)" hidden><span aria-hidden="true">↓</span></button></div><div id="talk-box" class="talk-box"></div></div>' +
    '<aside id="det-side" class="det-side" aria-label="Details"><div id="det-grip" class="det-grip" role="separator" aria-orientation="vertical" aria-label="Resize the details" tabindex="0"></div><div id="det-host" class="det-hostbox"></div></aside></div></section></div>';
  delete $('result').dataset.home; TALK.listed = null; TALK.headed = null;
  var body = talkEl('talk-body');
  body.addEventListener('scroll', talkScrolled, { passive: true });
  ['wheel', 'touchstart', 'pointerdown', 'keydown'].forEach(function(k) { body.addEventListener(k, talkLetGo, { passive: true }); });
  body.addEventListener('load', function() { if (TALK.follow) talkHold(null); }, true);   // a picture that came later
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(function() { if (TALK.follow && TALK.job) talkHold(null); }).observe(body);
  var homeReady = null;
  var wait = '<p class="home-quiet" role="status">Loading…</p>'; body.innerHTML = wait;   // never an empty middle
  if (typeof HOME_DATA !== 'undefined' && !HOME_DATA) { talkEl('talk-list').innerHTML = wait; 
    // Home's read is NOT waited for: the list draws when it arrives, and the conversation, the details and
    // the list's own reads start at once. Only the choices that need the session list wait for it, below.
    homeReady = homeLoad().catch(function() { /* the list stays empty until the next read */ });
    homeReady.then(function() { if (turn === PANEL_TURN) { TALK.listed = null; talkPaintFrame(); if (!HOME_DATA) { talkPicking(true); talkEl('talk-list').innerHTML = '<p class="home-quiet warn" role="alert">The agents could not be read. This tries again by itself.</p>'; } } });
  }
  if (turn !== PANEL_TURN) return;
  // laid out at once, before any answer: until then the middle has no height and "Loading…" is not seen
  // (after a restart the first answer can take seconds). A phone with nothing to open shows its list.
  var kept = null; try { kept = sessionStorage.getItem(TALK_KEY); } catch (e) { /* none kept */ }
  if (!talkAddress().open && !TALK.job && !TALK.project && !kept && window.matchMedia && matchMedia('(max-width: 720px)').matches) talkPicking(true);
  talkPaintFrame();
  crewTick();
  var addr = talkAddress();
  // the page was just drawn empty: nothing in it is open yet, whatever was open before (else going to the
  // Map and back found "already open" and left the conversation blank)
  if (addr.open && !ADDR.applied) { ADDR.applied = true; TALK.job = null; TALK.sub = null; TALK.project = null; talkApplyAddress(addr); return; }
  if (TALK.project) { talkOpenProject(TALK.project, CREW.who); return; }
  if (TALK.job && TALK.sub) { talkOpen(TALK.job, false, TALK.sub); return; }
  var job = TALK.job; if (!job) try { job = sessionStorage.getItem(TALK_KEY); } catch (e) { /* none kept */ }
  if (!job && homeReady) { await homeReady; if (turn !== PANEL_TURN) return; } // picking the latest needs the session list
  // nothing picked yet: a phone opens on the list; a wider screen on the most recently active session
  if (!job && window.matchMedia && matchMedia('(max-width: 720px)').matches && !(typeof firstdayReady === 'function' && await firstdayReady() && firstdayOn())) { talkPicking(true); talkPaintFrame(); body.innerHTML = (typeof firstdayOn === 'function' && firstdayOn() ? firstdayPanelHtml() : '') || '<p class="home-quiet">Pick a session to read it and talk to it.</p>'; return; }
  if (!job) job = talkLatest(typeof HOME_DATA !== 'undefined' && HOME_DATA ? HOME_DATA.sessions : []);
  if (job) talkOpen(job, true);
  else { talkPaintFrame(); body.innerHTML = (typeof firstdayOn === 'function' && firstdayOn() ? firstdayPanelHtml() : '') || '<p class="home-quiet">Pick a session to read it and talk to it.</p>'; }
}
if (typeof document !== 'undefined') {
  // Looking counts only when the page is visible and that agent is open and read to its end.
  setInterval(function() {
    if (document.hidden || !talkOpenNow() || !TALK.job || TALK.project || TALK.sub || !TALK.follow) return;
    fetch('/sessions/' + encodeURIComponent(TALK.job) + '/looked', { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' }).catch(function() { /* tried again */ });
  }, 15000);
  // the side panel is resized with the mouse or the arrow keys, and remembers its width
  var detSetWidth = function(w) { DET.width = Math.max(300, Math.min(900, Math.round(w))); try { sessionStorage.setItem(DET_WIDTH_KEY, String(DET.width)); } catch (x) { /* private window */ } detLayout(); };
  document.addEventListener('pointerdown', function(e) {
    var g = e.target.closest && e.target.closest('#det-grip'); if (!g) return;
    e.preventDefault(); var main = document.querySelector('.talk-main'), move = function(m) { detSetWidth(main.getBoundingClientRect().right - m.clientX); },
      up = function() { document.removeEventListener('pointermove', move); document.removeEventListener('pointerup', up); };
    document.addEventListener('pointermove', move); document.addEventListener('pointerup', up);
  });
  document.addEventListener('keydown', function(e) {
    if (e.target.id !== 'det-grip' || (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight')) return;
    e.preventDefault(); detSetWidth((DET.width || 420) + (e.key === 'ArrowLeft' ? 24 : -24));
  });
  window.addEventListener('popstate', function() {
    var a = talkAddress();
    if (!a.open) {   // an entry with no conversation: the Map's (or the very first); go where it says
      var toMap = new URLSearchParams(location.search).get('page') === 'map';
      if (toMap !== (typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE === 'browse')) { ADDR.busy = true; Promise.resolve(switchSurface(toMap ? 'browse' : 'conversations')).finally(function() { ADDR.busy = false; ADDR.last = location.search; }); }
      else if (!toMap && talkOpenNow() && window.matchMedia && matchMedia('(max-width: 720px)').matches) {   // Back from a conversation on a phone: the list, as it was
        ADDR.last = location.search; var page = talkEl('talk-list') && talkEl('talk-list').closest('.talk'); if (page) page.classList.add('picking');
      }
      return;
    }
    if (!talkOpenNow()) { ADDR.applied = true; ADDR.busy = true; switchSurface('conversations').then(function() { talkApplyAddress(a); }, function() { ADDR.busy = false; }); return; }
    talkApplyAddress(a);
  });
  document.addEventListener('click', talkClick);
  // pressing Send keeps the box focused: losing focus brings the bottom bar back and moves the button from under the finger
  document.addEventListener('mousedown', function(e) { if (e.target.closest && e.target.closest('.talk-send')) e.preventDefault(); });
  document.addEventListener('keydown', function(e) { if (e.key === 'Escape' && talkLightboxClose()) { e.preventDefault(); e.stopPropagation(); } }, true);
  document.addEventListener('submit', function(e) { if (e.target.matches('.crew .talk-form')) { e.preventDefault(); talkSend(); } });
  document.addEventListener('input', function(e) { if (e.target.id === 'talk-text') talkGrow(e.target); if (e.target.id === 'talk-text' && TALK.about) { TALK.drafts[TALK.about.id] = e.target.value; talkSendMark(); talkDraftsSave(); } });
  // Enter sends; with Shift, Ctrl, Alt or Command it starts a new line and the box grows
  document.addEventListener('keydown', function(e) {
    if (e.target.id !== 'talk-text' || e.key !== 'Enter' || e.isComposing || e.shiftKey) return;
    if (talkPhone()) return;   // a phone's Enter is a new line; the Send button sends
    e.preventDefault();
    if (e.ctrlKey || e.metaKey || e.altKey) { if (!TALK.busy) talkType(e.target, '\n'); } else talkSend();
  });
  // a keyboard may send its Enter as text only (not on a phone's width, where it is a new line)
  document.addEventListener('beforeinput', function(e) { if (e.target.id === 'talk-text' && e.inputType === 'insertLineBreak' && window.matchMedia && matchMedia('(pointer: coarse)').matches && !talkPhone()) { e.preventDefault(); talkSend(); } });
  document.addEventListener('keydown', function(e) { if (e.key === 'End' && talkOpenNow() && TALK.job && !/^(INPUT|TEXTAREA|SELECT)$/.test((e.target || {}).tagName || '')) { e.preventDefault(); talkToEnd(); } });
  // a picture is pasted into the box, or dropped anywhere on the conversation
  document.addEventListener('paste', function(e) { if (e.target.id === 'talk-text' && !TALK.busy) pasteTake(e); });
  var drops = function(e) { return !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).indexOf('Files') >= 0 && e.target.closest && e.target.closest('.talk-chat, .talk-main') && document.getElementById('talk-text')); };
  var mark = function(on) { var box = talkEl('talk-box'); if (box) box.classList.toggle('dropping', on); };
  document.addEventListener('dragover', function(e) { var on = drops(e); if (on) e.preventDefault(); mark(on); });
  document.addEventListener('dragleave', function(e) { if (!e.relatedTarget) mark(false); });
  document.addEventListener('drop', function(e) { mark(false); if (drops(e)) { e.preventDefault(); if (!TALK.busy) pasteTake(e); } });
  document.addEventListener('selectionchange', function() { if (TALK.behind && !String(window.getSelection())) talkPaint(); });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { TALK, TALK_LOOKS, talkArrived, talkPasted, talkPicsKnown, talkMineHtml, openAddress, openDetails, talkStretches, talkStretchHtml, talkNewLine, talkFacts, talkSayHtml, detLayout, talkLatest, talkMarkdown, talkGroups, talkGroupHtml, talkMerge, talkBoxHtml, talkBodyParts, talkBodyHtml, talkHeadHtml, talkLinkPaths, talkIsPath, talkLocalPath, talkImagesHtml, talkCondensedHtml };
