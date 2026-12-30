/* Conversations: read a session and carry it on, without leaving the console. The list is the
 * same one Home shows; the text comes from GET /sessions/{job}/conversation and its stream
 * (src/orchestrator/conversation.py); words go out through POST /home/send, as on Home. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText, homeAgo, homeCan, homePost, pctLevel, pctHtml } = require('./home.js');
  var { harnessModeHtml, harnessTailHtml } = require('./harness.js');
  var { talkThoughtHtml, talkFacts, talkStretches, talkStretchHtml, talkStepHtml, talkPartHtml, talkNoteHtml, talkWorkingLine } = require('./steps.js');
  var { ownOrder, ownMerge, ownFateHtml, ownHanding, ownPendingHtml } = require('./ownwords.js');
  var { saidHtml, saidKeep, saidRecapHtml } = require('./said.js');
  var { markKey, markSvg, markWords } = require('./agentmark.js');
  var { condensedWords, condensingLineHtml } = require('./condensing.js');
  var { crewPermHtml, crewActsHtml, crewStatusHtml, crewTreeHtml, crewWorkHtml, crewShellHtml } = require('./crew.js');
  var { inplaceHelperEnded, inplaceHelperLine, inplaceEndedHtml, inplacePathSteps, inplaceStripPaint, inplaceBoxWatch, inplaceCmdShow, inplaceAboutSync } = require('./inplace.js');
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
    r.code = function(code, info) {
      var t = String(code).replace(/\n$/, '');
      // coloured by the language of the fence, or only when it is sure what it is. It is drawn plain and coloured when it
      // comes near the view (talkColourWatch): thousands of coloured words in a long conversation are what makes a page slow
      var lang = typeof codeHtml === 'function' ? (codeLanguage(info) ? info : codeGuess(t)) : '';
      return '<div class="talk-code"><button type="button" class="talk-copy" data-talk-copy aria-label="Copy this code">Copy</button><pre tabindex="0"><code' + (lang ? ' data-cx="' + homeText(lang) + '"' : '') + '>' + homeText(t) + '\n</code></pre></div>';
    };
    // in a table cell, a line break and a small list are drawn as such: exactly <br>, <ul>, <ol>, <li> (and their ends) without attributes;
    // everything else the cell holds stays the escaped words it arrived as
    r.tablecell = function(content, flags) {
      var tag = flags.header ? 'th' : 'td', shown = String(content).replace(/&lt;(\/?)(br|ul|ol|li)\s*(\/?)&gt;/gi, function(all, close, name, self) {
        name = name.toLowerCase(); return name === 'br' ? (close ? all : '<br>') : self ? all : '<' + close + name + '>';
      });
      return '<' + tag + (flags.align ? ' align="' + flags.align + '"' : '') + '>' + shown + '</' + tag + '>\n';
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
  html = talkFilesHere() ? talkLinkPaths(html) : html;
  return typeof snLink === 'function' ? snLink(html) : html;   // a name the server knows leads to its story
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
    }).replace(/\{(image|document) (\d+)\}/g, function(all, kind, n) { return talkPicHtml(n, true, '', kind) || all; });
  }).join('');
}
// ── Pictures by number ──────────────────────────────────────────────────────
// A pasted picture is {image 3} in the words, where it was put, and its file is named at the end of the message
// (src/api/pictures.py). The console shows it at that place, and wherever the agent writes {image 3} it opens it.
const TALK_PASTED = /\/\.osiris-pasted\/(?:p-[0-9a-f]{24}\.(?:png|jpg|gif|webp)|d-[0-9a-f]{24}\.[a-z0-9]{1,12})$/;
// {kind, n, path} for each line of the file list, and the words before it; the kind is the path's own (p- a picture, d- a document)
function talkPasted(text) {
  text = String(text || '');
  var pics = [], rest = text, took = false, m;
  var docs = /\n*Documents the operator attached:((?:\n- .+)+)\s*$/.exec(rest);
  if (docs) { rest = rest.slice(0, docs.index); took = true; pics = docs[1].trim().split('\n').map(function(l) { return talkPastedLine(l.slice(2)); }); }
  m = /\n*(?:A picture the operator pasted: (.+)|Pictures the operator pasted:((?:\n- .+)+))\s*$/.exec(rest);
  if (m) { took = true; rest = rest.slice(0, m.index); pics = (m[1] ? [m[1]] : m[2].trim().split('\n').map(function(l) { return l.slice(2); })).map(talkPastedLine).concat(pics); }
  if (!took || pics.some(function(p) { return !TALK_PASTED.test(p.path) || (p.n && p.word !== p.kind); })) return { text: text, pics: [] };
  return { text: rest, pics: pics };
}
function talkPastedLine(l) {
  var p = /^(?:\{(image|document) (\d+)\}: )?(.+)$/.exec(l.trim()), path = p[3];
  return { n: p[2] || null, word: p[1] || '', kind: /\/d-[0-9a-f]{24}\.[a-z0-9]+$/.test(path) ? 'document' : 'image', path: path };
}
// "3" for picture 3 and "d1" for document 1: path, from what the operator sent in the messages that are loaded
function talkPicsKnown(items) {
  var known = {};
  (items || []).forEach(function(i) { if ((i.kind === 'operator' || i.who === 'you') && i.text) talkPasted(i.text).pics.forEach(function(p) { if (p.n) known[(p.kind === 'document' ? 'd' : '') + p.n] = p.path; }); });
  return known;
}
// "Image 3", or the name of a document ("Document 3" where it is not known): a link that opens it where it is
function talkPicName(n, kind) { return n ? (kind === 'document' ? 'Document ' : 'Image ') + n : kind === 'document' ? 'Document' : 'Picture'; }
// what a document was called when it was sent, {path: name}: the server says it with the message, where the name was kept
function talkNamesKnown(items) {
  var known = {};
  (items || []).forEach(function(i) { if (i.who === 'you' && i.names) Object.keys(i.names).forEach(function(p) { if (typeof i.names[p] === 'string') known[p] = i.names[p]; }); });
  return known;
}
function talkGiven(path) { var n = typeof TALK !== 'undefined' && TALK.names; return n && Object.prototype.hasOwnProperty.call(n, path) ? n[path] : ''; }
// a long name loses its middle: how it begins and its ending stay
function talkCutName(name, max) {
  var c = Array.from(String(name)); if (c.length <= max) return String(name);
  var tail = Math.min(Math.floor(max / 2), Math.max(8, (/\.[^.]{1,8}$/.exec(name) || [''])[0].length + 4));
  return c.slice(0, max - 1 - tail).join('') + '\u2026' + c.slice(-tail).join('');
}
function talkPicHtml(n, small, path, kind) {
  kind = kind === 'document' ? 'document' : 'image';
  path = path || (typeof TALK !== 'undefined' && TALK.pics && TALK.pics[(kind === 'document' ? 'd' : '') + n]); if (!path || !talkFilesHere()) return '';
  var name = talkPicName(n, kind);
  if (kind === 'document') {
    var pdf = /\.pdf$/i.test(path), given = talkGiven(path), full = homeText(given || name.toLowerCase()), text = homeText(n ? name : given ? talkCutName(given, 36) : name);   // the words say "Document 1" as they said it in the box (the real name is in its tooltip and on the card beside it); a text file opens in the file viewer; a PDF is only saved, the page never opens it
    return pdf ? '<a class="talk-picref" download href="/sessions/' + encodeURIComponent((typeof TALK !== 'undefined' && TALK.job) || '') + '/file?download=1&amp;path=' + encodeURIComponent(path) + '" title="' + (given ? full + '. ' : '') + 'A PDF: it is saved to your computer" aria-label="Save ' + full + ', a PDF">' + text + '</a>'
      : '<button type="button" class="talk-picref" data-talk-path="' + homeText(path) + '"' + (given ? ' title="' + full + '"' : '') + ' aria-label="Open ' + full + '">' + text + '</button>';
  }
  var u = homeText(talkRawUrl(path));
  return '<button type="button" class="' + (small ? 'talk-picref' : 'talk-img talk-pic') + '" data-talk-img="' + u + '" aria-label="Enlarge ' + name.toLowerCase() + '">' + (small ? name : '<img src="' + u + '" alt="' + name.toLowerCase() + '" loading="lazy">' + (n ? '<span>' + name + '</span>' : '')) + '</button>';
}
// What the operator wrote. Pictures and documents stand as a row of small thumbnails above the words, in the order the message
// named them (those it did not name follow); each mark {image n} or {document n} in the words, at its place, is the same blue
// link "Image n" the box shows, old messages too, also at the start. A mark of a file this page cannot show stays what it is:
// words. A person's own "Image 2" is only words.
function talkThumbHtml(p) {
  var path = p.path, kind = p.kind === 'document' ? 'document' : 'image', name = talkPicName(p.n, kind);
  if (kind === 'image') { var u = homeText(talkRawUrl(path)); return '<button type="button" class="talk-thumb" data-talk-img="' + u + '" aria-label="Enlarge ' + name.toLowerCase() + '"><img src="' + u + '" alt="' + homeText(name) + '" loading="lazy"></button>'; }
  var given = talkGiven(path), full = homeText(given || name.toLowerCase());
  var ext = (/\.([a-z0-9]+)$/.exec(path) || [])[1] || '', pdf = ext === 'pdf', label = '<span>' + homeText(given ? talkCutName(given, 36) : name) + '</span><b>' + homeText(pdf ? 'PDF' : ext ? ext.toUpperCase() : 'TEXT') + '</b>';   // the name over the kind, as in the strip above the box
  return pdf ? '<a class="talk-thumb talk-thumbdoc" download href="/sessions/' + encodeURIComponent((typeof TALK !== 'undefined' && TALK.job) || '') + '/file?download=1&amp;path=' + encodeURIComponent(path) + '" title="' + (given ? full + '. ' : '') + 'A PDF: it is saved to your computer" aria-label="Save ' + full + '">' + label + '</a>'
    : '<button type="button" class="talk-thumb talk-thumbdoc" data-talk-path="' + homeText(path) + '"' + (given ? ' title="' + full + '"' : '') + ' aria-label="Open ' + full + '">' + label + '</button>';
}
function talkMineHtml(text) {
  var got = talkPasted(text); if (!got.pics.length || !talkFilesHere()) return homeText(text);
  var order = [], left = got.pics.slice(), re = /\{(image|document) (\d+)\}/g, m, words = got.text.replace(/^\s+|\s+$/g, ''), html = '', at = 0;
  var find = function(list, kind, n) { return list.findIndex(function(p) { return p.kind === kind && p.n === n; }); };
  while ((m = re.exec(words))) { var i = find(left, m[1], m[2]); if (i >= 0) order.push(left.splice(i, 1)[0]); }
  order = order.concat(left);
  re.lastIndex = 0;
  while ((m = re.exec(words))) {
    var k = find(order, m[1], m[2]), link = k >= 0 ? talkPicHtml(order[k].n, true, order[k].path, order[k].kind) : '';
    html += homeText(words.slice(at, m.index)) + (link || homeText(m[0])); at = m.index + m[0].length;
  }
  return '<div class="talk-thumbs">' + order.map(talkThumbHtml).join('') + '</div>' + html + homeText(words.slice(at));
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
    if (it.who === 'tool' || it.who === 'note' || it.who === 'thought') {
      if (last && last.kind === it.who) last.items.push(it);
      else out.push({ kind: it.who, id: it.id, items: [it] });
    } else out.push({ kind: it.who, id: it.id, items: [it] });
  });
  return out;
}
// ── The calmer chat ─────────────────────────────────────────────────────────
// The server says what each item is (kind). Everything between two real messages is one quiet line;
// what the operator wrote, the answer, a question to the operator and a failure are never folded.
function talkClock(iso) {
  var d = new Date(iso); return isNaN(d) ? '' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
// The agent's memory was condensed: a quiet line, with what it held before and after in plain numbers
function talkCondensedHtml(it, name) {
  var words = condensedWords(it, name);
  return '<div class="talk-condensed" role="separator" data-item="' + homeText(it.id) + '" aria-label="' + homeText(name + ' condensed its memory') + '"><span>' + homeText(words) + '</span></div>';
}
function talkSayHtml(g, name, now, you) {
  var it = g.items[0], mine = it.kind === 'operator', own = saidHtml(it);
  if (own) return own;
  var when = '<span class="talk-when" title="' + homeText(new Date(it.at).toLocaleString()) + '">' + homeText(talkClock(it.at)) + ' · ' + homeText(homeAgo(it.at, now)) + '</span>';
  var tag = it.kind === 'question' ? ' question' : it.kind === 'failure' ? ' failure' : '';
  var head = mine ? homeText(you || 'You') : it.kind === 'question' ? homeText(name) + ' <span class="rm-word ask">Question for you</span>' : it.kind === 'failure' ? homeText(name) + ' <span class="rm-word fail">Failed</span>' : homeText(name);
  if (it.kind === 'question') {
    var card = typeof askHtml === 'function' ? askHtml(it, name, now) : ''; if (card) return card;
    var t = it.tool || {};
    return '<article class="talk-turn agent' + tag + '"><header>' + head + ' ' + when + '</header><div class="talk-plain">' + homeText(t.summary || t.detail || '') + '</div></article>';
  }
  var cont = typeof harnessForkLinkHtml === 'function' ? harnessForkLinkHtml(TALK.about, it) : '';
  var forkBox = typeof harnessForkBoxHtml === 'function' ? harnessForkBoxHtml(TALK.about, it, talkKids(typeof CREW !== 'undefined' ? CREW : null, TALK.about && TALK.about.id).filter(function(c) { return c.kind === 'shell'; })) : '';
  return '<article class="talk-turn ' + (mine ? 'you' : 'agent') + tag + '" data-item="' + homeText(it.id) + '"' + (it.kind === 'failure' ? ' role="alert"' : '') + '><header>' + head + ' ' + when + cont + '</header>' +
    (mine ? (it.text ? '<div class="talk-plain">' + talkMineHtml(it.text) + '</div>' : '') : talkMarkdown(it.text)) + talkImagesHtml(it.images) + (mine ? ownFateHtml(it) : '') + forkBox + '</article>';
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
  if (g.kind === 'thought') return talkThoughtHtml(g.items);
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
    if (i.midway || i.gone) { ownMerge(out, i); at = {}; out.forEach(function(o, n) { at[o.id] = n; }); return; }
    if (i.id in at) {
      var was = out[at[i.id]];
      var tool = i.tool && Object.assign({}, was.tool, i.tool, was.tool && was.tool.view ? { view: Object.assign({}, was.tool.view, i.tool.view) } : {}), had = (was.tool || {}).detail;
      // a step begun before the page opened gets its result alone: keep the command above it
      if (tool && had && tool.detail && tool.detail.indexOf(had) !== 0) tool.detail = had + '\n\n' + tool.detail;
      out[at[i.id]] = Object.assign({}, was, i, tool ? { tool: tool } : {});
    } else if (i.who) { at[i.id] = out.length; out.push(i); }
  });
  // A text that was the last word of the turn so far stops being the answer when a step follows it.
  var step = false;
  for (var n = out.length - 1; n >= 0; n--) {
    if (out[n].midway) continue;   // sent in the middle of the turn: it ends none
    if (out[n].kind === 'operator' || out[n].kind === 'peer' || out[n].kind === 'turn') break;
    if (out[n].kind === 'step' || out[n].kind === 'question' || out[n].kind === 'sent' || out[n].kind === 'files') step = true;
    else if (step && out[n].kind === 'answer') out[n] = Object.assign({}, out[n], { kind: 'note' });
  }
  return out;
}

// ── Page ────────────────────────────────────────────────────────────────────
// One quiet line: state, name, project (opens the project), then Details and More. What the agent is doing stands in the
// conversation, and its model, mode and memory at the message box (talkToolsHtml): nothing is said twice.
function talkAsksNow() { return typeof askOpen === 'function' && !TALK.sub && (TALK.items || []).slice(-6).some(function(i) { return i.kind === 'question' && askOf(i) && askOpen(i); }) || typeof askWaits === 'function' && !TALK.sub && !!askWaits(TALK.job); }
function talkHeadHtml(a, line, now, ui) {
  if (!a) return '';
  var wide = !!TALK.project, plain = wide && !CREW.who, id = homeText(a.id || '');   // plain: Global and a project, beside their own page like a conversation
  var menu = '';
  if (!wide) {
    var can = a.can || [], runs = can.indexOf('send') >= 0, ended = can.indexOf('resume') >= 0, item = function(what, words, cls) {
      return '<button type="button" class="det-menu-item' + (cls || '') + '" role="menuitem" data-crew="ask" data-act="' + what + '" data-id="' + id + '">' + words + '</button>';
    };
    // the generation is here (and in Details, with the ones before it); on a phone the project too
    var phone = (a.project ? '<button type="button" class="det-menu-item det-phone" role="menuitem" data-crew="project" data-id="' + homeText(a.project) + '">Project: ' + homeText(a.project) + '</button>' : '') +
      (line && line.generation && line.generation.number && typeof lineageNumber === 'function' ? '<div class="det-menu-note">' + homeText(lineageNumber(line.generation)) + '</div>' : '');
    menu = '<details class="det-more"><summary class="hd-icon" title="More" aria-label="More"><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><circle cx="3.5" cy="8" r="1.4" fill="currentColor"/><circle cx="8" cy="8" r="1.4" fill="currentColor"/><circle cx="12.5" cy="8" r="1.4" fill="currentColor"/></svg></summary><div class="det-menu" role="menu">' + phone +
      (a.object ? '<button type="button" class="det-menu-item" role="menuitem" data-talk="map">On the map</button>' : '') +
      (/^https:\/\/claude\.ai\//.test(a.url || '') ? '<a class="det-menu-item" role="menuitem" href="' + homeText(a.url) + '" target="_blank" rel="noopener">Open on the web</a>' : '') +
      (runs ? item('restart', 'Restart') + item('stop', 'Stop', ' danger') : ended ? item('remove', 'Remove', ' danger') : '') + '</div></details>';
  }
  var asking = !wide && ui && ui.acting && ui.acting.job === a.id ? crewActsHtml(a, ui) : '';
  var state = a.state === 'finished' && a.open ? 'idle' : a.state;
  // One path, in the head and nowhere else: Everything / project / the agent (with its state), each step pressable to that level,
  // the last one bold. The same line at the project and at the global level, shorter.
  var step = function(words, project, title) { return '<button type="button" class="hd-step" data-crew="project" data-id="' + homeText(project) + '" title="' + homeText(title) + '">' + homeText(words) + '</button>'; };
  var slash = '<span class="sd-slash" aria-hidden="true">/</span>', here = function(html) { return '<span class="hd-here" aria-current="page">' + html + '</span>'; };
  var path;
  var inside = TALK.project === '*' && typeof gmProject === 'function' ? gmProject() : '';   // a project seen from the inside on the map
  if (inside) path = '<button type="button" class="hd-step" data-gm="out" title="Global, every project">Global</button>' + slash + here(homeText(inside));
  else if (TALK.project === '*') path = here('Global');
  else if (wide) path = step('Global', '*', 'Global, every project') + slash + here(homeText(TALK.system ? crewSystemName(TALK.project) : TALK.project));
  else path = step('Global', '*', 'Global, every project') + (a.project ? slash + step(a.project, a.project, 'Open the project') : '') + (TALK.sub && typeof inplacePathSteps === 'function' ? inplacePathSteps(a, TALK, slash) : '') + slash +
    here((a.state ? '<span class="hd-mark" title="' + homeText(markWords(a)) + '">' + markSvg(markKey(a)) + '</span> ' : '') + homeText(a.name) + (a.state && markKey(a) !== 'working' ? (markKey(a) === 'waiting' && talkAsksNow() ? ' <button type="button" class="hd-state hd-ask" data-ask-go title="Go to its question">' + homeText(markWords(a)) + '</button>' : ' <small class="hd-state" title="' + homeText(markWords(a) + (a.seat && talkDay(a.last_at) ? ', last at work ' + talkDay(a.last_at) : '')) + '">' + homeText(markWords(a)) + (a.seat && talkDay(a.last_at) ? '<span class="hd-last">' + homeText(', last at work ' + talkDay(a.last_at)) + '</span>' : '') + '</small>') : ''));
  var recap = !wide && typeof harnessSays === 'function' ? harnessSays(a.id, '', talkSessions().find(function(r) { return r.id === a.id; })).text : '';   // shown only while the right side is shut: a press opens it, where the Status stands
  var hint = !wide ? '<button type="button" class="hd-statushint" data-det-toggle title="' + homeText(recap || 'What it is doing: the Status, on the right') + '">Status</button>' : '';
  var left = '<div class="hd-left"><div class="hd-l1"><h2 class="det-name hd-path">' + path + '</h2>' + hint + '</div></div>', view = !wide ? talkViewHtml(a) : CREW.who && !plain ? '<button type="button" class="home-act hd-agentmsgs" data-talk-agent-messages="' + homeText(TALK.project) + '">Messages</button>' : '';
  var details = wide && !plain ? '' : '<button type="button" class="hd-icon" data-det-toggle title="Details" aria-label="Details" aria-pressed="' + !!(typeof DET !== 'undefined' && DET.shown) + '" aria-controls="det-side"><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><rect x="1.75" y="2.75" width="12.5" height="10.5" rx="2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M10 3v10" stroke="currentColor" stroke-width="1.5"/></svg></button>';
  return '<button type="button" class="home-act talk-all" data-talk="list" aria-label="All agents"><span class="talk-all-long">All agents</span><span class="talk-all-short" aria-hidden="true">←</span></button>' + left +
    view + '<span class="talk-space"></span><div class="hd-right">' + (plain && TALK.project !== '*' && typeof tbPhoneSwitch === 'function' ? tbPhoneSwitch() : '') + details + menu + '</div>' + asking;
}
// The foot of the message box: whose model it is, what it may do unasked, the commands it has running, and at the right how full its memory
// is; the bar along the bottom edge (talk-ctx) shows the same number. Drawn apart from the box, so what is being typed is never touched.
// Under the name: the conversations of this agent, its own and one for each helper it started (a helper is somebody it talks
// to, so it is a conversation; a command is not, it stands at the message box), and then the status. Those that have finished
// are one tab, which opens a list of them; the one that is being read keeps its own tab, at its place, until another is opened.
function talkRan(from, to) {
  var s = Math.round(to - from); if (from == null || to == null || !isFinite(s) || s < 0) return '';
  if (s < 60) return 'ran ' + s + ' s';
  var m = Math.round(s / 60); return 'ran ' + (m < 60 ? m + ' min' : Math.floor(m / 60) + ' h' + (m % 60 ? ' ' + m % 60 + ' min' : ''));
}
function talkKids(ui, job) { return (ui && ui.live && ui.live.sessions && ui.live.sessions[job] && ui.live.sessions[job].children) || []; }
function talkStripHtml(talk, ui, session) {
  if (!talk.job || talk.project) return '';
  // The strip holds the open files (with their agent's own tab) and nothing else. A helper opens like a conversation, with its head
  // and the path in the page head, and a command opens in place (inplace.js): neither has a tab to get stuck in.
  var helper = talk.sub && talk.sub.kind === 'helper', a = talk.about || {}, name = a.of || a.name || '';
  var files = typeof filesTabsHtml === 'function' ? filesTabsHtml(talk.job) : '', reading = !!files && FILES.open === talk.job;
  var kid = helper ? talkKids(ui, talk.job).find(function(c) { return c.kind === 'helper' && c.id === talk.sub.id; }) : null;
  var tabs = files && !talk.sub ? '<nav class="hd-tabs" aria-label="Open in ' + homeText(name) + '">' +
    '<button type="button" class="hd-tab" data-job="' + homeText(talk.job) + '" title="' + homeText(name) + '"' + (!reading ? ' aria-current="page"' : '') + '><span>' + homeText(name) + '</span></button>' + files + '</nav>' : '';
  return tabs + (helper ? talkHelperHeadHtml(talk, kid, name) : '');
}
// A helper's conversation opens like an agent's: what it was asked at the top (the first lines, the rest unfolds), then how it stands: its model,
// the words it has used, whether it runs, how long, and the way back to the agent that started it. Nothing is said that its record does not say.
function talkTokens(n) { return n >= 1000000 ? (n / 1000000).toFixed(1) + 'M' : n >= 10000 ? Math.round(n / 1000) + 'k' : n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n); }
function talkHelperHeadHtml(talk, kid, parent) {
  var i = talk.helperInfo; if (!i) return '';
  var now = typeof netNow === 'function' ? netNow() : Date.now(), running = !!(kid && kid.running), waiting = !!(kid && (kid.waiting || kid.state === 'waiting'));
  var from = (kid && kid.started || i.started) * 1000, to = running || waiting ? now : ((kid && kid.ended) || i.last || 0) * 1000;
  var long = from && to >= from && typeof sideLong === 'function' ? sideLong(new Date(from).toISOString(), new Date(to).toISOString()) : '';
  var state = waiting ? 'Waiting' : running ? 'Running' : 'Finished';
  var facts = [i.model ? (typeof crewModel === 'function' ? crewModel(i.model) : i.model) : '', i.tokens ? talkTokens(i.tokens) + ' tokens' : '', long ? (running || waiting ? long + ' so far' : 'ran ' + long) : ''].filter(Boolean);
  // what it was asked is its first message, in the conversation below: it is not said twice
  return '<section class="hd-helper" aria-label="About this helper"><div class="hd-hrow"><span class="hd-hstate ' + (waiting ? 'waiting' : running ? 'working' : 'finished') + '">' + homeText(state) + '</span>' +
    '<p class="hd-facts">' + facts.map(function(f) { return '<span>' + homeText(f) + '</span>'; }).join('') + '</p>' +
    (running && !waiting && homeCan(talkOwner(talk), 'send') ? '<button type="button" class="sd-act hd-stop" data-helper-stop title="Asks ' + homeText(parent || 'its agent') + ' to stop this helper">Stop</button>' : '') + '</div></section>';
}
function talkToolsHtml(a, line, ui) {
  if (!a || TALK.project || TALK.sub) return '';
  var kids = (ui && ui.live && ui.live.sessions && ui.live.sessions[a.id] && ui.live.sessions[a.id].children) || [];
  var runs2 = kids.filter(function(c) { return c.running && c.kind === 'shell'; });
  var ctx = line && line.context != null ? Math.max(0, Math.min(100, line.context)) : null;
  // each part is a real button (or the model's own); a part with no data is left out. Memory opens the earlier memories in Details,
  // commands the running ones; the mode opens its menu (harness.js).
  return '<div class="hd-caps" role="group" aria-label="This conversation">' +
    (line && line.model ? '<span class="hd-seg hd-model"><span class="det-modelname">' + (typeof modelPickHtml === 'function' ? modelPickHtml(a, crewModel(line.model), line) : homeText(crewModel(line.model))) + '</span></span>' : '') +
    (typeof wakeWordHtml === 'function' && (wakeWordHtml(a) || WAKE.open === a.id) ? '<span class="hd-seg hd-model hd-wake">' + wakeWordHtml(a) + wakeBoxHtml(a, line && line.model) + '</span>' : '') +
    (typeof harnessChatHtml === 'function' && harnessChatHtml(a, runs2) ? '<span class="hd-seg hd-model hd-chat">' + harnessChatHtml(a, runs2) + '</span>' : '') +
    (harnessModeHtml(a) ? '<span class="hd-seg hd-model hd-mode">' + harnessModeHtml(a) + '</span>' : '') +
    (runs2.length ? '<button type="button" class="hd-seg hd-helpers" data-head="helpers" title="Commands running now. Open the list." aria-label="' + runs2.length + (runs2.length === 1 ? ' command' : ' commands') + ' running. Open the list"><span class="hd-word">Commands</span><span class="hd-badge">' + runs2.length + '</span></button>' : '') +
    (ctx != null ? '<button type="button" class="hd-seg hd-mem" data-head="memory" title="How much of its memory this conversation fills. A full one is summed up and carries on. Open the earlier memories." aria-label="Memory ' + ctx + ' percent full. Open the earlier memories in Details">' + pctHtml(ctx, 'det-pct') + '</button>' : '') +
    '</div>';
}
// A touch screen of phone width: Enter writes a new line there, and the round Send button sends.
function talkPhone() { return !!(window.matchMedia && window.matchMedia('(max-width: 720px) and (pointer: coarse)').matches); }
function talkHasContent(a, talk) { return !!(a && ((talk.drafts[a.id] || '').trim() || (typeof pasteCount === 'function' && pasteCount(a.id)))); }
function talkSendMark() { var b = document.querySelector('.talk-send'); if (b) b.hidden = !!TALK.busy || !talkHasContent(TALK.about, TALK); }
// Words to a helper. The harness has no door to a helper except the agent that started it, so the box says so and the words go to
// that agent, marked as the operator's and as meant for the helper; below them stands how far each got, as the two records show it:
// handed to the agent, passed on to the helper (the agent's SendMessage), answered (the helper's next reply). Never more than that.
const TALK_HANDED_KEY = 'osiris.helperSaid';
function talkHandedRead() { try { return JSON.parse(localStorage.getItem(TALK_HANDED_KEY)) || {}; } catch (e) { return {}; } }
function talkHandedOf(job, helper, talk) { talk = talk || TALK; talk.handed = talk.handed || talkHandedRead(); return talk.handed[job + '/' + helper] || []; }
function talkHandedSave() { try { var all = TALK.handed || {}, keys = Object.keys(all); keys.slice(0, Math.max(0, keys.length - 40)).forEach(function(k) { delete all[k]; }); localStorage.setItem(TALK_HANDED_KEY, JSON.stringify(all)); } catch (e) { /* private window: kept while this page is open */ } }
function talkHandedState(m, parent, helper, now) {
  var ago = function(at) { return typeof homeAgo === 'function' ? homeAgo(new Date(at * 1000).toISOString(), now) : ''; };
  return m.answered ? 'Answered ' + ago(m.answered) : m.passed ? 'Passed on to the helper ' + ago(m.passed) + ', not answered yet' : 'Handed to ' + parent + ' ' + ago(m.at) + ', not yet passed on';
}
// A helper's own row can do nothing: whether it can be written to is its agent's to say, by the agent's own row
function talkOwner(talk) { return (typeof talkSessions === 'function' && talkSessions().find(function(s) { return s.id === talk.job; })) || talk.about || {}; }
function talkHelperBoxHtml(a, talk) {
  var parent = a.of || a.name || 'its agent', helper = talk.sub.id, sent = talkHandedOf(talk.job, helper, talk), now = typeof netNow === 'function' ? netNow() : Date.now(), draft = talk.drafts['h:' + helper] || '';
  a = talkOwner({ job: talk.job, about: a });
  var can = homeCan(a, 'send'), wake = !can && homeCan(a, 'resume'), said = talk.helperSaid ? '<p class="home-result bad" role="alert">' + homeText(talk.helperSaid) + '</p>' : '';
  // what was said to it stays in sight, with how far each got: handed over, passed on, answered
  var trail = sent.slice(-4).map(function(m) { var s = m.answered ? 'answered' : m.passed ? 'passed' : 'handed'; return '<p class="hd-hmsg ' + s + '"><span class="hd-hwords">' + homeText(m.text.length > 160 ? m.text.slice(0, 157) + '\u2026' : m.text) + '</span><em>' + homeText(talkHandedState(m, parent, helper, now)) + '</em></p>'; }).join('');
  var sentHtml = '<div class="hd-hsent">' + trail + '</div>';
  // a helper that has ended offers the one thing that works: go on in its agent's conversation
  if (typeof inplaceHelperEnded === 'function' && inplaceHelperEnded(talk)) return sentHtml + inplaceEndedHtml(talk, parent);
  var line = inplaceHelperLine(a, talk, can, wake);
  var first = '<p class="rm-line1"><span>' + homeText(line.plain) + '</span><small>' + homeText(line.small) + '</small>' + (line.go ? '<button type="button" class="crew-link" data-job="' + homeText(talk.job) + '">Go to ' + homeText(parent) + '</button>' : '') + '</p>';
  if (!can && !wake) return sentHtml + said + first;
  return sentHtml + said + '<form class="hd-hbox" data-helper-form>' + first +
    '<div class="hd-hfield"><textarea id="helper-say" rows="1" aria-label="Write to this helper, through ' + homeText(parent) + '" placeholder="Message this helper">' + homeText(draft) + '</textarea><button type="submit" class="talk-send" aria-label="Send to ' + homeText(parent) + '"' + (talk.helperBusy ? ' disabled' : '') + '>\u2191</button></div></form>';
}
async function talkHelperSay() {
  var t = document.getElementById('helper-say'); if (!t) return;
  return talkHelperSend(t.value.trim(), false);
}
// Stop is the same road as words: the agent that started the helper is asked, and the three states below show how far it got
function talkHelperStop() { return talkHelperSend('Stop this helper', true); }
async function talkHelperSend(text, stop) {
  var sub = TALK.sub; if (!sub || sub.kind !== 'helper' || TALK.helperBusy || !text) return;
  var job = TALK.job, helper = sub.id; TALK.helperBusy = true; TALK.helperSaid = '';
  if (!homeCan(talkOwner(TALK), 'send')) {   // as for a normal agent: sending starts it again
    var woke = await homePost('/home/resume', { sessions: [job] }), first = (woke.results || [])[0] || woke;
    if (!first.ok) { TALK.helperBusy = false; TALK.helperSaid = 'Not sent. ' + (first.detail || 'It could not be started.'); if (TALK.job === job) talkPaintBox(true); return; }
    TALK.about = Object.assign({}, TALK.about, { can: ['send'], state: 'idle' });
  }
  var out = await homePost('/sessions/' + encodeURIComponent(job) + '/helper/' + encodeURIComponent(helper) + '/say', stop ? { stop: true } : { text: text });
  TALK.helperBusy = false;
  if (out && out.ok) { var list = talkHandedOf(job, helper); list.push({ text: text, at: out.at || Date.now() / 1000, passed: null, answered: null }); TALK.handed[job + '/' + helper] = list; if (!stop) delete TALK.drafts['h:' + helper]; talkHandedSave(); talkHelperWatch(); }
  else TALK.helperSaid = 'Not sent. ' + ((out && out.detail) || 'The console did not say why.');   // the words stay in the box
  if (TALK.job === job && TALK.sub && TALK.sub.id === helper) talkPaintBox(true);
}
// While words to this helper are not answered, the two records are read again every few seconds
async function talkHelperWatch() {
  clearTimeout(TALK.helperTimer); var sub = TALK.sub, job = TALK.job; if (!sub || sub.kind !== 'helper') return;
  var list = talkHandedOf(job, sub.id), open = list.filter(function(m) { return !m.answered; }); if (!open.length) return;
  for (var m of open) {
    try { var got = await netJson('/sessions/' + encodeURIComponent(job) + '/helper/' + encodeURIComponent(sub.id) + '/handoff?since=' + encodeURIComponent(m.at)); if (got.passed) m.passed = got.passed; if (got.answered) m.answered = got.answered; } catch (e) { /* the old state stays */ }
  }
  talkHandedSave();
  if (TALK.job === job && TALK.sub && TALK.sub.id === sub.id) { if (!document.activeElement || document.activeElement.id !== 'helper-say') talkPaintBox(false); else talkHelperTrail(); }
  if (list.some(function(x) { return !x.answered; })) TALK.helperTimer = setTimeout(talkHelperWatch, 5000);
}
function talkHelperTrail() { var h = document.querySelector('.hd-hsent'); if (!h || !TALK.sub) return; var tmp = document.createElement('div'); tmp.innerHTML = talkHelperBoxHtml(TALK.about, TALK); var n = tmp.querySelector('.hd-hsent'); if (n) h.innerHTML = n.innerHTML; }
// Why nothing can be written here. A list that could not be fetched is no window of anybody's: after a restart of the computer the
// page once said so of every agent, while the console only could not find the program
function talkReadOnly(home) {
  return home && home.unsure ? 'Osiris cannot reach the agents at the moment, so nothing can be sent from here. It keeps trying.'
    : 'This session runs in a terminal window of its own, so it can only be read here.';
}
function talkBoxHtml(a, talk) {
  if (!a || talk.project) return '';
  if (talk.sub && talk.sub.kind === 'helper') return talkHelperBoxHtml(a, talk);
  var send = homeCan(a, 'send'), resume = homeCan(a, 'resume');
  var said = talk.said ? '<div class="home-result ' + (talk.said.ok ? 'ok' : 'bad') + '" role="' + (talk.said.ok ? 'status' : 'alert') + '">' + homeText(talk.said.detail) + (talk.said.ask === 'keys' ? ' <button type="button" class="home-act" data-talk-send-anyway>Send anyway</button>' : '') + (talk.said.again ? ' <button type="button" class="home-act" data-talk-again>Try again</button>' : '') + '</div>' : '';
  if (!send && !resume) return said + '<p class="home-quiet">' + talkReadOnly(typeof HOME_DATA !== 'undefined' ? HOME_DATA : null) + '</p>';
  // the whole strip is the text: no label, button or hint around it (the name is there for a screen reader)
  return said + (typeof STARTING !== 'undefined' && STARTING.at[a.id] ? '<p class="home-quiet" role="status" data-starting="' + homeText(a.id) + '">' + homeText(startingWords(a.id)) + '</p>' : '') +
    (send && talkAsksNow() ? '<p class="home-quiet ask-box" role="status">' + homeText(askBoxWords(a.name, talk.job)) + '</p>' : '') +
    '<form class="talk-form"><div id="slash-list" class="slash-list" role="listbox" aria-label="Commands" hidden></div>' + '<div id="paste-host">' + (typeof pasteStripHtml === 'function' ? pasteStripHtml(a.id) : '') + '</div>' +
    '<div class="talk-field"><textarea id="talk-text" class="talk-input" rows="1" enterkeyhint="send" aria-label="Message ' + homeText(a.name) + '" aria-controls="slash-list" aria-expanded="false" aria-autocomplete="list"' +
    (send ? ' placeholder="' + (talkAsksNow() && askBoxAnswers(talk.job) ? 'Answer ' : 'Message ') + homeText(a.name) + '"' : ' placeholder="' + homeText(a.name) + ' is not running. Sending starts it again."') + (talk.busy ? ' readonly aria-busy="true"' : '') + '>' + homeText(ownHanding(talk) ? '' : talk.drafts[a.id] || '') + '</textarea><div class="talk-mirror" aria-hidden="true"></div></div>' +
    // on a phone the keyboard's Enter is a new line, so this round button sends; it shows only while there is something to send
    '<button type="submit" class="talk-send" aria-label="Send"' + (talk.busy || !talkHasContent(a, talk) ? ' hidden' : '') + '><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button></form>';
}
function talkBodyGroups(talk, name, now, a) { return talkBodyGroupParts(talk, name, now, a).join(''); }
// one string for each group, so a long conversation is patched from the first group that changed, not redrawn whole
function talkBodyGroupParts(talk, name, now, a) {
  if (!talk.items.some(function(i) { return i.kind; })) return talkGroups(talk.items).map(function(g) { return talkGroupHtml(g, name, now, a && a.of); });
  var all = saidKeep(ownOrder(typeof inplaceReportLast === 'function' ? inplaceReportLast(talk.items) : talk.items)), items = all.filter(function(i) { return i.kind !== 'turn'; }), here = all.filter(function(i) { return !(i.midway && i.midway.waiting); }), last = here[here.length - 1], running = !!(a && a.state === 'working' && last && last.kind !== 'answer') || (last && (last.kind === 'step' || last.kind === 'note'));
  var groups = talkStretches(all, running), mark = talkNewLine(items, talk.looked), seen = 0, out = [];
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
  var sig = [Math.floor(now / 60000), name, a && a.of, g.kind, g.live ? 1 : 0, Object.keys(talk.pics || {}).length, typeof SN !== 'undefined' ? SN.version : 0, g.items[0].kind === 'question' && typeof askSig === 'function' ? askSig(g.items[0]) : ''].join('|'), had = memo.by[g.id];
  if (had && had.sig === sig && had.items.length === g.items.length && had.items.every(function(it, k) { return it === g.items[k]; })) return had.html;
  var html = g.kind === 'stretch' ? talkStretchHtml(g) : g.kind === 'note' ? talkNoteHtml(g.items[0]) : g.kind === 'condensed' ? talkCondensedHtml(g.items[0], name) : talkSayHtml(g, name, now, a && a.of);
  if ((memo.n = (memo.n || 0) + 1) > 6000) { memo.by = {}; memo.n = 1; }   // a bound, for a conversation that goes on for days
  memo.by[g.id] = { sig: sig, items: g.items.slice(), html: html };
  return html;
}
// The whole body as parts: the line above the first message, each group, then what is waiting. null where the body is not a conversation.
function talkBodyParts(talk, now) {
  if (talk.project) return null;
  var a = talk.about, name = a ? a.name : ''; talk.pics = talkPicsKnown(talk.items); talk.names = talkNamesKnown(talk.items);
  return [talkLastLine(talk) + (talk.older ? '<p class="home-quiet talk-older" role="status">Loading earlier…</p>' : talk.items.length ? '<p class="home-quiet talk-older">This is where it began.</p>' : '')]
    .concat(talkBodyGroupParts(talk, name, now, a), typeof askFootPart === 'function' ? [askFootPart(talk, name)] : [],
      [(talk.job && !talk.sub ? crewPermHtml(CREW, talk.job) : '') + ownPendingHtml(talk) +
       (!talk.items.length && !talk.pending ? '<p class="home-quiet">Nothing has been said here yet.</p>' : '') + saidRecapHtml(talk.items) + harnessTailHtml(talk) + (talk.sub ? '' : condensingLineHtml(a)) + talkWorkingLine(talk, name)]);
}
// Patch the body: a group whose html is unchanged is left alone (and keeps its folds, scroll and selection);
// only groups that changed are replaced.
// A block of code is coloured when it is within a screen or so of the view: the same letters, the same lines, the same height.
function talkColourNow(el) {
  var lang = el.getAttribute('data-cx');
  if (!lang || typeof codeHtml !== 'function') return;
  var text = el.textContent.replace(/\n$/, '');
  var lines = codeHtml(text, lang);   // not ready yet: plain lines, the mode is fetched, and the block is coloured when "osiris-colour" says so
  if (typeof codeReady === 'function' && !codeReady(lang) && !(typeof codeWhyPlain === 'function' && codeWhyPlain(text))) return;
  el.removeAttribute('data-cx');
  var why = typeof codeWhyPlain === 'function' ? codeWhyPlain(text) : ''; if (why) el.title = why;   // too big to colour: said, not silent
  el.innerHTML = lines.join('\n') + '\n';
}
if (typeof document !== 'undefined') document.addEventListener('osiris-colour', function() { var box = typeof talkEl === 'function' && talkEl('talk-body'); if (box) talkColourWatch(box); });
function talkColourWatch(root) {
  var codes = root && root.querySelectorAll ? root.querySelectorAll('code[data-cx]') : [];
  if (!codes.length) return;
  if (typeof IntersectionObserver !== 'function') { Array.prototype.forEach.call(codes, talkColourNow); return; }
  var box = talkEl('talk-body'), io = TALK.colourIO;
  if (!io || io.root !== box) {
    if (io) io.disconnect();
    io = TALK.colourIO = new IntersectionObserver(function(seen) {
      seen.forEach(function(e) { if (e.isIntersecting) { TALK.colourIO.unobserve(e.target); talkColourNow(e.target); } });
    }, { root: box, rootMargin: '1200px 0px' });
  }
  Array.prototype.forEach.call(codes, function(c) { io.observe(c); });
}
// What stands at the foot of a conversation (the steps at work, the tasks, "is working") changes every few seconds. It is
// patched where it stands: a block that is still the same block (same tag, same class, same item) keeps its place, its
// open or shut fold and its ticking time, and only what differs in it is written; a block that became another kind is
// replaced alone. So nothing is made again and nothing jumps because a neighbour was.
function talkSameNode(a, b) { return a.nodeType === b.nodeType && a.nodeName === b.nodeName && (a.nodeType !== 1 || a.className === b.className); }
function talkNodeKey(n) { return n.nodeType === 1 ? (n.getAttribute('data-item') || n.getAttribute('data-key') || '') : ''; }
function talkMorphOne(cur, fresh) {
  if (cur.nodeType !== 1) { if (cur.data !== fresh.data) cur.data = fresh.data; return; }
  Array.from(fresh.attributes).forEach(function(a) { if (a.name !== 'open' && a.name !== 'style' && cur.getAttribute(a.name) !== a.value) cur.setAttribute(a.name, a.value); });
  Array.from(cur.attributes).forEach(function(a) { if (a.name !== 'open' && a.name !== 'style' && a.name !== 'data-cx' && !fresh.hasAttribute(a.name)) cur.removeAttribute(a.name); });
  if (cur.classList.contains('st-tick')) return;                                  // the clock writes its own words
  if (cur.classList.contains('st-body') && cur.parentNode && cur.parentNode.nodeName === 'DETAILS') return;   // a shut step is filled when it is opened
  if (cur.nodeName === 'CODE' && cur.textContent === fresh.textContent) return;     // coloured when it came near: the same letters
  if (cur.innerHTML === fresh.innerHTML) return;
  talkMorphKids(cur, fresh);
}
function talkMorphKids(old, fresh) {
  var olds = Array.from(old.childNodes), news = Array.from(fresh.childNodes), by = {}, keep = new Set(), at = old.firstChild;
  olds.forEach(function(n) { var k = talkNodeKey(n); if (k) by[n.nodeName + ':' + k] = n; });
  news.forEach(function(n) {
    var k = talkNodeKey(n), cur = k ? by[n.nodeName + ':' + k] : (at && !talkNodeKey(at) && !keep.has(at) && talkSameNode(at, n) ? at : null);
    if (cur && !keep.has(cur) && talkSameNode(cur, n)) {
      keep.add(cur);
      if (cur === at) at = at.nextSibling; else old.insertBefore(cur, at);
      talkMorphOne(cur, n);
    } else { old.insertBefore(n, at); keep.add(n); }
  });
  olds.forEach(function(n) { if (!keep.has(n) && n.parentNode === old) old.removeChild(n); });
}
// The nodes of one part drawn again: where they are the same blocks as before, they are patched; true when that was done.
function talkMorphPart(oldNodes, newNodes) {
  if (oldNodes.length !== newNodes.length || !oldNodes.length || !oldNodes.every(function(n, k) { return n.nodeType === 1 && talkSameNode(n, newNodes[k]) && talkNodeKey(n) === talkNodeKey(newNodes[k]); })) return false;
  oldNodes.forEach(function(n, k) { talkMorphOne(n, newNodes[k]); });
  return true;
}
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
      if (i >= parts.length - 3) {   // the foot (the last group, a question that waits, the working line): patched where it stands
        var tm = document.createElement('template'); tm.innerHTML = parts[i];
        var was = [], nd = node; for (k = 0; k < C[i]; k++) { was.push(nd); nd = nd.nextSibling; }
        if (talkMorphPart(was, Array.from(tm.content.childNodes))) { node = nd; counts.push(C[i]); continue; }
      }
      drop(C[i]);
    }
    var t = document.createElement('template'); t.innerHTML = parts[i];
    var made = Array.from(t.content.childNodes); counts.push(made.length);
    made.forEach(function(n) { box.insertBefore(n, node); if (n.nodeType === 1) { fresh.push(n); } });
  }
  for (i = Math.max(p, parts.length - q); i < P.length - q; i++) drop(C[i]);
  counts = counts.concat(C.slice(P.length - q));
  if (typeof askFill === 'function') askFill(box);
  // Out of view a message is not drawn and only has a guessed height, so what came in above would push the text
  // about. Each new one is drawn once, for two frames: the browser then knows its height and keeps it.
  fresh.forEach(function(n) { n.style.contentVisibility = 'visible'; talkColourWatch(n); saidWatch(n); });
  requestAnimationFrame(function() { requestAnimationFrame(function() { fresh.forEach(function(n) { n.style.contentVisibility = ''; }); }); });
  if (typeof inplaceFold === 'function') setTimeout(inplaceFold, 0);
  TALK.drawn = { job: TALK.job, sub: TALK.sub && TALK.sub.id, parts: parts, counts: counts, first: box.firstChild, last: box.lastChild };
  if (typeof stepsTick === 'function') stepsTick();   // a clock made new says its time at once, not a second later
  fresh.forEach(function(n) {
    (n.tagName === 'DETAILS' ? [n] : []).concat(Array.from(n.querySelectorAll('details'))).forEach(function(e) { e.open = drawn ? open.has(e.dataset.key) : e.hasAttribute('data-open'); });
  });
}
function talkBodyHtml(talk, now) {
  if (talk.project) return crewWorkHtml(CREW.work, CREW, now);
  var a = talk.about, name = a ? a.name : '';
  return talkLastLine(talk) + (talk.older ? '<p class="home-quiet talk-older" role="status">Loading earlier…</p>' : talk.items.length ? '<p class="home-quiet talk-older">This is where it began.</p>' : '') +
    talkBodyGroups(talk, name, now, a) +
    (talk.job && !talk.sub ? crewPermHtml(CREW, talk.job) : '') +
    ownPendingHtml(talk) +
    (!talk.items.length && !talk.pending ? '<p class="home-quiet">Nothing has been said here yet.</p>' : '');
}

// The memory bar along the bottom edge of the message box, and the side panel: open or shut, its width, and who it covers.
const DET_WIDTH_KEY = 'osiris.details.width', DET_OPEN_KEY = 'osiris.details.open', DET_CHAT_MIN = 480;
function detLayout(status) {
  var main = document.querySelector('.talk-main'); if (!main) return;
  var wide = !!TALK.project && !!CREW.who;   // the open work of one agent still fills the page; Global and a project have a page of their own beside Details
  DET.shown = wide || (DET.userOpen == null ? (function() { if (window.matchMedia && matchMedia('(max-width: 720px)').matches) return false; /* a phone opens on the chat */ try { return sessionStorage.getItem(DET_OPEN_KEY) !== 'no'; } catch (e) { return true; } })() : DET.userOpen);
  if (typeof firstdayHidesDetails === 'function' && firstdayHidesDetails()) DET.shown = false;
  if (typeof MP !== 'undefined' && MP.open) DET.shown = !!MP.side;   // beside the Map the right side opens when something is pressed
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
      var mark = status.condense_mark;
      if (typeof mark === 'number') { bar.style.setProperty('--mark', mark + '%'); bar.dataset.mark = mark; bar.title = 'Osiris asks this chat to hand over and condenses it at ' + mark + ' percent'; } else { bar.style.removeProperty('--mark'); delete bar.dataset.mark; bar.removeAttribute('title'); }
      bar.textContent = '';
    }
  }
  document.querySelectorAll('[data-det-tab]').forEach(function(b) { var on = (b.dataset.detTab === 'details') === !!DET.shown; b.setAttribute('aria-selected', String(on)); b.classList.toggle('on', on); });
  var chatTab = document.querySelector('[data-det-tab="chat"]'); if (chatTab) chatTab.textContent = TALK.project && !CREW.who ? 'Overview' : 'Chat';
  document.querySelectorAll('[data-det-toggle]').forEach(function(tog) { tog.setAttribute('aria-pressed', String(!!DET.shown)); });
}
// ── The address says what is open: back, forward and reload work ────────────
// ?open=global | project:NAME | who:NAME | agent:JOB, v=list|chat|details, f=filter, i=open row, p=the file in the
// middle (pm=change: its change, pc=the commit it is read from, pt=another worktree than the agent's)
const ADDR = { busy: false, last: null, applied: false };
function talkAddress() {
  var q = new URLSearchParams(location.search);
  return { open: q.get('open'), v: q.get('v'), f: q.get('f'), i: q.get('i'), at: q.get('at'), sub: q.get('sub'), c: q.get('c'), p: q.get('p'), pm: q.get('pm'), pc: q.get('pc'), pt: q.get('pt') };
}
function talkAddressHere() {
  var open = TALK.project ? (TALK.project === '*' ? 'global' : (CREW.who ? 'who:' : TALK.system ? 'system:' : 'project:') + TALK.project) : TALK.job ? 'agent:' + TALK.job : '';
  var page = talkEl('talk-list') && talkEl('talk-list').closest('.talk');
  var v = page && page.classList.contains('picking') ? 'list' : (TALK.project && CREW.who) || DET.shown ? 'details' : 'chat';
  var file = typeof fileHere === 'function' ? fileHere() : {};
  return { p: file.p, pm: file.pm, pc: file.pc, pt: file.pt, open: open, v: v, f: DET.filter, i: DET.sel, at: TALK.job && !TALK.project ? TALK.at : null, sub: TALK.job && TALK.sub ? TALK.sub.kind + ':' + TALK.sub.id : null, c: typeof CONVOS !== 'undefined' ? CONVOS.open : null };
}
// A new entry for each place the reader goes; the same place twice is one.
function talkAddressPush(replace) {
  if (ADDR.busy || typeof history === 'undefined') return;
  if (typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE !== 'conversations') return;   // the Map's address is the Map's, whatever is opened behind it
  var here = talkAddressHere(); if (!here.open) return;
  var q = new URLSearchParams(); q.set('open', here.open); q.set('v', here.v); if (here.f) q.set('f', here.f); if (here.i) q.set('i', here.i); if (here.at) q.set('at', here.at); if (here.sub) q.set('sub', here.sub); if (here.c) q.set('c', here.c); ['p', 'pm', 'pc', 'pt'].forEach(function(k) { if (here[k]) q.set(k, here[k]); });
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
        else if (o.indexOf('system:') === 0) talkOpenProject(o.slice(7), false, true);
        else if (o.indexOf('agent:') === 0) talkOpen(o.slice(6), false, TALK.wantSub || undefined);
      } else if (o.indexOf('agent:') === 0 && (TALK.wantSub ? !TALK.sub || TALK.sub.id !== TALK.wantSub.id : !!TALK.sub)) { talkOpen(o.slice(6), false, TALK.wantSub || undefined); }   // Back and Forward between an agent and its helper
      else if (a.at && o.indexOf('agent:') === 0) { talkGoTo(a.at); } else detWant({ f: a.f, i: a.i });
      if (o.indexOf('agent:') === 0 || o === 'global' || o.indexOf('project:') === 0) { DET.userOpen = a.v === 'details'; detLayout(); }
      if (typeof CONVOS !== 'undefined') { if (!a.c) convoClose(true); else if (CONVOS.open !== a.c) convoOpen(a.c); }
      if (typeof fileApply === 'function') fileApply(a);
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
  ['f', 'i', 'at', 'sub', 'c', 'p', 'pm', 'pc', 'pt'].forEach(function(k) { if (a[k]) q.set(k, a[k]); });
  try { history.pushState({ osiris: 'conversations' }, '', '?' + q.toString() + location.hash); } catch (e) { /* a page that cannot change its address */ }
  var here = { open: a.open, v: a.v || 'details', f: a.f || null, i: a.i || null, at: a.at || null, sub: a.sub || null, c: a.c || null, p: a.p || null, pm: a.pm || null, pc: a.pc || null, pt: a.pt || null };
  if (talkOpenNow() && talkEl('talk-list')) { ADDR.applied = true; talkApplyAddress(here); return; }
  ADDR.applied = false; // Agents is drawn next, and reads the address
  await switchSurface('conversations');
}
function talkEl(id) { return document.getElementById(id); }
function talkOpenNow() { return typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE === 'conversations'; }
function talkClose() { if (typeof convoClose === 'function') convoClose(true); if (typeof fileClose === 'function') fileClose(true); talkKeepPlace(); heldChatKeep(TALK); heldLeave(); if (TALK.reads) TALK.reads.abort(); TALK.reads = new AbortController(); if (TALK.source) { TALK.source.close(); TALK.source = null; } TALK.view = 'chat'; talkViewClass(); if (typeof msgsGuard === 'function') msgsGuard(); TALK.turn++; }
function talkSessions() { return (typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.sessions) || []; }

// Where the reader is: the first items in view and how far each stands from the top. Several, because the
// first may be folded away when earlier steps are joined to it.
function talkPlace(box) {
  var r0 = box.getBoundingClientRect(), seen = [], c = box.children;
  for (var n = backFirst(box, r0.top + 1); n < c.length && seen.length < 12; n++) {
    if (c[n].getBoundingClientRect().top > r0.bottom) break;
    var all = Array.from(c[n].querySelectorAll('[data-item]')); if (c[n].matches('[data-item]')) all.unshift(c[n]);
    for (var i = 0; i < all.length && seen.length < 12; i++) {
      var r = all[i].getBoundingClientRect(); if (r.top > r0.bottom) break;
      // what sits in a closed fold is not on the page, whatever its box says: it cannot be the thing that is held
      if (r.height && r.bottom > r0.top + 1 && !all[i].parentElement.closest('details:not([open])')) seen.push({ id: all[i].dataset.item, top: r.top - r0.top });
    }
  }
  return seen.length ? seen : null;
}
// The first of a place's items that can still be seen: {el, top}.
function talkStand(box, place) {
  for (var i = 0, shut = null; i < place.length; i++) {
    var el = talkItem(box, place[i].id); if (!el || !el.getBoundingClientRect().height) continue;
    // one that was folded into the row above it since has a box and stands nowhere: the next line that can be seen is held
    if (!el.parentElement.closest('details:not([open])')) return { el: el, top: place[i].top };
    shut = shut || { el: el, top: place[i].top };
  }
  return shut;
}
function talkItem(box, id) { return box.querySelector('[data-item="' + CSS.escape(String(id)) + '"]'); }
// Stay there while the page settles. A message that was not drawn yet has a guessed height, so one jump to "the
// end" landed far above it once the real heights came. `place` null is the end. The reader's own scrolling ends it.
function talkHold(place) {
  var box = talkEl('talk-body'), mine = TALK.hold = (TALK.hold || 0) + 1, still = 0, n = 0, last = -1, rest = null; if (!box) return;
  TALK.holding = true; TALK.holdsEnd = !place;
  var step = function() {
    if (mine !== TALK.hold) return;
    if (!box.isConnected) { TALK.holding = false; return; }
    if (place) {
      // `rest` is where this loop left the scroll. If it is somewhere else now, the reader moved it (a wheel, a swipe) or the
      // browser kept its own anchor: that is the place to hold from now on, and nothing is pulled back to the old one.
      if (rest !== null && Math.abs(box.scrollTop - rest) >= 1) place = talkPlace(box) || place;
      else { var at = talkStand(box, place); if (at) { var drift = at.el.getBoundingClientRect().top - box.getBoundingClientRect().top - at.top; if (Math.abs(drift) >= 1) box.scrollTop += drift; } }   // only when it has drifted: a write cancels a wheel or a swipe that is still running
      rest = box.scrollTop;
    }
    else if (TALK.follow && box.scrollHeight - box.clientHeight - box.scrollTop >= 1) box.scrollTop = box.scrollHeight;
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
// Reading on from a place in the middle of a conversation that does not run, towards the newest, over the joints between sessions.
async function talkNewer() {
  var turn = TALK.turn, from = TALK.newer; if (!from || TALK.readingNewer || !talkIsSeat(TALK.job)) return;
  TALK.readingNewer = true;
  try {
    var res = await talkNet('/seats/' + encodeURIComponent(TALK.job) + '/conversation?limit=60&after=' + encodeURIComponent(from));
    var out = await res.json(); if (!res.ok || !Array.isArray(out.items)) throw new Error(out.detail || (typeof homeFailWords === 'function' ? homeFailWords(res.status) : 'The console did not accept that. Try again.'));
    if (turn !== TALK.turn) return;
    TALK.items = talkMerge(TALK.items, out.items); TALK.newer = out.newer || null;
    if (!TALK.newer) TALK.follow = true;
    talkPaint(); talkLatestShow();
  } catch (e) { TALK.newerWait = Date.now() + 5000; }
  finally { TALK.readingNewer = false; }
}
function talkFill() {
  var box = talkEl('talk-body');
  if (box && TALK.newer && talkIsSeat(TALK.job) && !TALK.readingNewer && Date.now() >= (TALK.newerWait || 0) && box.scrollHeight - box.scrollTop - box.clientHeight < Math.max(600, box.clientHeight * 2)) talkNewer(); if (!box || !TALK.older || TALK.reading || !box.clientHeight || Date.now() < (TALK.olderWait || 0)) return;
  if (box.scrollTop < backNear(box)) talkOlder();
}
// A small arrow at the edge of the text, only while the end is out of sight; it is marked when something new came.
function talkLatestShow() {
  var b = talkEl('talk-latest'); if (!b) return;
  if (TALK.follow) TALK.unseen = false;
  if (typeof ownShow === 'function') ownShow();
  b.hidden = TALK.follow || !!TALK.project; b.classList.toggle('new', !!TALK.unseen);
  b.setAttribute('aria-label', TALK.unseen ? 'Something new: go to the newest' : 'Go to the newest');
}
function talkToEnd() { TALK.follow = true; talkHold(null); talkLatestShow(); }

// Redraw the words. Whoever is reading further up stays where they are.
function talkPaint(older) {
  var box = talkEl('talk-body'); if (!box) return;
  if (TALK.view === 'messages' && typeof msgsAgentOn === 'function' && msgsAgentOn()) { msgsPaint(box); return; }   // the agent's Messages stand in the middle (messages.js)
  if (TALK.project) { if (!CREW.who && typeof overviewPaint === 'function') overviewPaint(); talkLatestShow(); return; } // the open work of an agent is Details alone; Global and a project draw their own page (overview.js)
  var sel = window.getSelection();
  if (String(sel) && box.contains(sel.anchorNode) && !older) { TALK.behind = true; return; } // a selection is not pulled away
  TALK.behind = false;
  var open = new Set(Array.from(box.querySelectorAll('details[open]')).map(function(e) { return e.dataset.key; }));
  var drawn = !!box.querySelector('details'), was = document.activeElement;
  var typed = was && box.contains(was) && was.tagName === 'TEXTAREA' ? { id: was.id, at: was.selectionStart } : null;
  var place = TALK.follow ? null : talkPlace(box);
  var parts = talkBodyParts(TALK, (typeof netNow === 'function' ? netNow() : Date.now()));
  if (parts) talkPatch(box, parts, open, drawn);
  else { TALK.drawn = null; box.innerHTML = talkBodyHtml(TALK, (typeof netNow === 'function' ? netNow() : Date.now())); box.querySelectorAll('details').forEach(function(e) { e.open = drawn ? open.has(e.dataset.key) : e.hasAttribute('data-open'); }); talkColourWatch(box); }
  if (typed) { var back = document.getElementById(typed.id); if (back) { back.focus({ preventScroll: true }); back.setSelectionRange(typed.at, typed.at); } }
  talkHold(place); talkLatestShow();
}
function talkStripKey(b) { var d = b.dataset; return d.fvTab ? 'tab:' + d.fvTab : d.fvX ? 'x:' + d.fvX : d.done != null ? 'done' : d.id || d.job || 'status'; }
function talkStripPaint(forced) {
  var strip = talkEl('talk-strip'), stripHtml = talkStripHtml(TALK, CREW, talkSessions().find(function(s) { return s.id === TALK.job; }));
  // until the conversation has come in, the place of the tabs and the Status is kept: when they arrive, nothing below moves
  var hold = !stripHtml && !!TALK.job && !TALK.project && !TALK.sub && !TALK.ready;
  if (strip) { strip.classList.toggle('reserve', hold); strip.hidden = !stripHtml && !hold; }
  if (strip && (forced || TALK.stripped !== stripHtml)) {
    var was = strip.querySelector('.hd-tabs'), left = was ? was.scrollLeft : 0, list = strip.querySelector('.hd-done'), down = list ? list.scrollTop : 0, sat = document.activeElement && strip.contains(document.activeElement) ? talkStripKey(document.activeElement) : '';
    strip.innerHTML = stripHtml; TALK.stripped = stripHtml; strip.hidden = !stripHtml && !hold;
    if (strip.querySelector('.hd-tabs')) strip.querySelector('.hd-tabs').scrollLeft = left;
    if (down && strip.querySelector('.hd-done')) strip.querySelector('.hd-done').scrollTop = down;
    var on = strip.querySelector('.fv-tab[data-on]'); if (on && TALK.stripOn !== on.textContent) on.scrollIntoView({ block: 'nearest', inline: 'nearest' }); TALK.stripOn = on ? on.textContent : '';
    if (sat) { var back = Array.from(strip.querySelectorAll('button')).find(function(b) { return talkStripKey(b) === sat; }); if (back) back.focus({ preventScroll: true }); }
  }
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
  if (typeof inplaceAboutSync === 'function') inplaceAboutSync();
  if (typeof globalmapSync === 'function') globalmapSync();   // Table | Map on Global (globalmap.js)
  var live = !TALK.sub && CREW.live && CREW.live.sessions[TALK.job], status = live && Object.assign({}, live.status, { generation: live.generation }), forced = TALK.headed == null, head = talkHeadHtml(TALK.about, status, now, CREW);
  detLayout(live && live.status);
  if (TALK.project && !CREW.who && typeof overviewPaint === 'function') overviewPaint();   // what the agents are doing is read by the page often
  if (TALK.headed !== head) {
    var top0 = talkEl('talk-head'), more = !!top0.querySelector('.det-more[open]');   // an open menu stays open when the header is drawn again
    top0.innerHTML = head; TALK.headed = head;
    if (more && (more = top0.querySelector('.det-more'))) more.open = true;
  }
  talkStripPaint(forced);
  if (typeof inplaceStripPaint === 'function') { inplaceStripPaint(); inplaceBoxWatch(); }
  var tools = talkEl('talk-tools'), toolsHtml = talkToolsHtml(TALK.about, status, CREW);
  if (tools && (forced || TALK.tooled !== toolsHtml)) { tools.innerHTML = toolsHtml; TALK.tooled = toolsHtml; }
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
  if (TALK.view === 'messages' && typeof msgsAgentOn === 'function' && msgsAgentOn()) { msgsBoxPaint(); return; }
  var had = document.activeElement && document.activeElement.id === 'talk-text' ? document.activeElement.selectionStart : null;
  var hadHelper = document.activeElement && document.activeElement.id === 'helper-say' ? document.activeElement.selectionStart : null;
  box.innerHTML = talkBoxHtml(TALK.about, TALK);
  var hs = talkEl('helper-say'); if (hs) { talkGrow(hs); if (focus && !(window.matchMedia && window.matchMedia('(pointer: coarse)').matches) || hadHelper != null) { hs.focus({ preventScroll: true }); var at = hadHelper != null ? hadHelper : hs.value.length; hs.setSelectionRange(at, at); } }
  var t = talkEl('talk-text');
  // on a touch screen the keyboard would cover half the page unasked
  if (focus && window.matchMedia && window.matchMedia('(pointer: coarse)').matches) focus = false;
  talkGrow(t); if (typeof pasteMirror === 'function') pasteMirror(t);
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

// An agent that is not running is opened by its seat (seat:…): its conversation is read from the file or the store, and nothing starts.
function talkIsSeat(job) { return typeof job === 'string' && job.indexOf('seat:') === 0; }
// On a phone the head has no room for the date: it is the first quiet line of the conversation (hidden where the head says it).
function talkLastLine(talk) { var a = talk && talk.about; return a && a.seat && talkDay(a.last_at) ? '<p class="home-quiet talk-last">Last at work ' + homeText(talkDay(a.last_at)) + '</p>' : ''; }
function talkDay(iso) {
  var d = iso ? new Date(iso) : null; if (!d || isNaN(d.getTime())) return '';
  return d.toLocaleDateString('en-GB', Object.assign({ day: 'numeric', month: 'long' }, d.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }));
}
// The conversation of an agent that does not run, from its last session and the ones before it. Looking starts nothing: Start does that, and so does sending.
async function talkOpenSeat(seat, name, project, agent, from) {
  talkClose();
  var turn = TALK.turn;
  Object.assign(TALK, { at: null, job: seat, sub: null, project: null, about: { id: seat, seat: seat, name: name, project: project || '', state: 'finished', open: false, can: ['resume'], last_at: null }, items: [], older: null, reading: false, pending: null, busy: '', said: null, follow: true, ownFar: null, trimAt: 0, looked: null, tries: 0 });
  detScope('agent', seat, name);
  try { sessionStorage.setItem(TALK_KEY, seat); } catch (e) { /* a reload then asks again */ }
  talkPicking(false); talkPaintFrame(); talkPaintBox(); talkAddressPush();
  var body = talkEl('talk-body'); if (body) body.innerHTML = '<p class="home-quiet">Loading…</p>';
  try {
    TALK.startAgent = agent || ''; TALK.newer = null;
    var got = await talkRead(seat, from && from.cursor);
    if (turn !== TALK.turn) return;
    TALK.about = Object.assign({}, TALK.about, { last_at: got.last_at || null });
    Object.assign(TALK, { items: got.items, older: got.older, newer: got.newer || null });
    if (TALK.newer) TALK.follow = false;   // a place in the middle: the end is further on, and the arrow says so
    talkPaintFrame(); talkPaintBox(); talkPaint(); talkLatestShow();
    if (from && from.at) { TALK.follow = false; talkGoTo(from.at); }   // a place found by the search: read back to it, brought into view
  } catch (e) {
    if (turn !== TALK.turn || !body) return;
    body.innerHTML = '<p class="home-quiet" role="status">' + homeText(String(e.message).replace(/Failed to fetch/i, 'The console did not answer.')) + '</p>';
  }
}
// Words typed to an agent that does not run: it is started with them as its first message, and the page goes to it once it stands in the list.
async function talkSendSeat(a, text, pics, allowKeys) {
  var turn = TALK.turn;
  TALK.busy = 'Starting\u2026'; if (typeof startingBegin === 'function') startingBegin(a.seat, a.name); talkPaintBox(); talkPaintFrame();
  // with words or files it is a message (outbox.js): it waits if the console is away, and goes out once; files go in the same request
  var out = pics ? await pasteSend(a.id, text, { seat: a.seat, allowKeys: allowKeys === true }) : await homePost('/home/start', { seat: a.seat, text: text }, { session: a.seat });
  if (typeof startingEnd === 'function') startingEnd(a.seat);
  if (turn !== TALK.turn) return;
  TALK.busy = '';
  if (!out.ok) {
    // a folder that is not trusted yet: the words are kept for after the answer (homeitems.js offers them again), and the question stands at the agent's row
    if (out.trust) { if (typeof hiFirstKeep === 'function') hiFirstKeep(a.seat, a.name, text); CREW.said['start:' + a.seat] = { ok: false, detail: out.detail || '', trust: out.trust }; talkPaintFrame(); }
    if (typeof ownHanded === 'function') ownHanded(false);   // what was typed goes back into the box: nothing typed is lost
    TALK.said = { ok: false, detail: out.detail || 'It could not be started. Try again in a moment.', again: !out.trust, ask: out.ask || '' }; talkPaintBox(true); return;
  }
  delete TALK.drafts[a.id]; talkDraftsSave(); TALK.said = null;
  if (out.queued) { TALK.waitCid = out.cid; TALK.waitWhy = out.why; TALK.pending = text; talkPaint(); talkPaintBox(); return; }   // it is started when it goes out (talkWaitUp then)
  talkWaitUp(a, turn);
}
// Once the started agent stands in the list the page goes to it.
async function talkWaitUp(a, turn) {
  for (var i = 0; i < 8; i++) {
    await homeLoad().catch(function() { /* the next look shows it */ });
    var up = talkSessions().find(function(r) { return r.name.toLowerCase() === a.name.toLowerCase() && r.state !== 'finished'; });
    if (up) {
      talkOpen(up.id, true); return;
    }
    await new Promise(function(done) { setTimeout(done, 1500); });
    if (turn !== TALK.turn) return;
  }
  talkPaintBox();
}
if (typeof document !== 'undefined') {
  // words that waited to start an agent have gone out: the page goes to the agent once it stands in the list
  document.addEventListener('osiris-outbox-sent', function(e) {
    var it = e.detail && e.detail.item; if (!it || it.path !== '/home/start' || typeof TALK === 'undefined' || !TALK.about || TALK.about.seat !== it.session) return;
    talkWaitUp(TALK.about, TALK.turn);
  });
}
// One agent shows two things in the middle: its conversation and its Messages (the talks it is in). The right side is for what is about it.
// While the talks stand in the middle, what belongs to the conversation (its foot, the way through your own words, the arrow to its end) is not drawn.
function talkViewClass() { var root = typeof document !== 'undefined' && typeof document.querySelector === 'function' && document.querySelector('.talk'); if (root) root.classList.toggle('in-messages', TALK.view === 'messages'); }
function talkView(v) {
  if (!TALK.job || TALK.project || TALK.sub || (TALK.view || 'chat') === v) return;
  TALK.view = v; talkViewClass();
  var box = talkEl('talk-body');
  if (v === 'messages') { talkPaintFrame(); msgsPaint(box); msgsBoxPaint(); return; }
  if (typeof msgsGuard === 'function') msgsGuard();    // the Messages leave, the right side comes back
  TALK.drawn = null; if (box) box.innerHTML = '';
  talkPaintFrame(); talkPaintBox(); talkPaint();
}
// From the page of one agent's open work: the talks of that agent, in the Messages view of its conversation.
async function talkAgentMessages(name) {
  var row = talkSessions().find(function(r) { return String(r.name).toLowerCase() === String(name).toLowerCase() && !(typeof listGone === 'function' && listGone(r)); });
  if (row) await talkOpen(row.id, false);
  else {
    var seat = ((typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.startable) || []).find(function(x) { return String(x.name).toLowerCase() === String(name).toLowerCase(); });
    if (!seat) return;
    await talkOpenSeat(seat.id, seat.name, seat.project || '');
  }
  talkView('messages');
}
function talkViewHtml(a) {
  if (!a || !a.id || TALK.project || TALK.sub) return '';
  var on = TALK.view === 'messages' ? 'messages' : 'chat';   // the number of unread messages stands once, in the bar
  return '<div class="gm-seg hd-view" role="group" aria-label="What is shown of ' + homeText(a.name) + '"><button type="button" data-talk-view="chat" aria-pressed="' + (on === 'chat') + '">Conversation</button>' +
    '<button type="button" data-talk-view="messages" aria-pressed="' + (on === 'messages') + '">Messages</button></div>' +
    // on a phone one word leads to the other of the two and takes no width from the name (as a project's head does)
    '<span class="tb-switch tb-phone"><button type="button" data-talk-view="' + (on === 'chat' ? 'messages' : 'chat') + '">' + (on === 'chat' ? 'Messages' : 'Conversation') + '</button></span>';
}
function talkHelper(mark) { return TALK.sub && TALK.sub.kind === 'helper' ? mark + 'helper=' + encodeURIComponent(TALK.sub.id) : ''; }
// every read of a conversation goes through the one helper that survives a dropped network
function talkNet(url, init) { return typeof netFetch === 'function' ? netFetch(url, init) : fetch(url, init); }
async function talkRead(job, before, many) {
  if (!before && typeof heldAsk === 'function' && !talkHelper('&') && !talkIsSeat(job)) return JSON.parse(await heldAsk(heldChatUrl(job), HELD.page));   // shared with a read ahead of it
  var res = await talkNet((talkIsSeat(job) ? '/seats/' : '/sessions/') + encodeURIComponent(job) + '/conversation?limit=' + (many || 60) + (before ? '&before=' + encodeURIComponent(before) : '') + (talkIsSeat(job) && !before && TALK.startAgent ? '&agent=' + encodeURIComponent(TALK.startAgent) : '') + talkHelper('&'), { signal: TALK.reads.signal });
  var out = null; try { out = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || !out || !Array.isArray(out.items)) throw new Error((out && typeof out.detail === 'string' && out.detail) || (typeof homeFailWords === 'function' ? homeFailWords(res.status) : 'The console did not accept that. Try again.'));
  return out;
}
async function talkOpen(job, focus, sub) {
  if (talkIsSeat(job) && !sub) {   // an address or a press that names an agent that does not run
    var seen = ((typeof HOME_DATA !== 'undefined' && HOME_DATA && HOME_DATA.startable) || []).find(function(x) { return x.id === job; });
    return talkOpenSeat(job, seen ? seen.name : '', seen && seen.project || '');
  }
  // a command is never a page: its agent opens, with the command open in place (inplace.js)
  if (sub && sub.kind === 'shell') { if (typeof inplaceCmdShow === 'function') inplaceCmdShow(job, sub.id); sub = null; }
  talkClose();
  var turn = TALK.turn, kept = sub ? null : heldChatGet(job);   // seen before: it stands at once, and what is new is joined
  var row = talkSessions().find(function(s) { return s.id === job; }), owner = row ? row.name : '';
  if (sub) { // a helper or a command of this session: its name comes from the tree
    var kids = CREW.live && CREW.live.sessions[job] ? CREW.live.sessions[job].children : [], kid = kids.find(function(c) { return c.id === sub.id; }) || {};
    row = { id: job, name: kid.name || 'Helper', state: kid.running ? 'working' : 'finished', project: row ? row.project : '', of: owner, can: [], url: '', object: null };
  }
  // going between an agent and one of its helpers leaves the right side where it is (the Running tab it was pressed from)
  var stays = DET.base && DET.base.kind === 'agent' && DET.base.id === job && (sub || TALK.sub);
  Object.assign(TALK, { at: TALK.job === job ? TALK.at : null, job: job, sub: sub || null, project: null, about: row || (kept && kept.about) || null, items: [], older: null, reading: false, pending: null, busy: '', said: null, follow: true, ownFar: null, trimAt: 0 });
  // the words are asked for before anything beside them, and how far you had read at the same moment
  var reading = null, looked = null;
  reading = talkRead(job); reading.catch(function() { /* said below */ });
  looked = talkNet('/sessions/' + encodeURIComponent(job) + '/looked').then(function(r) { return r.json(); }).then(function(d) { return d.at; }).catch(function() { return null; });   // no mark: open at the end
  if (!stays) detScope('agent', job, sub ? (owner || job) : row ? row.name : job);   // the side of a helper asks for the agent it belongs to
  try { sessionStorage.setItem(TALK_KEY, job); } catch (e) { /* a reload then asks again */ }
  talkPicking(false); talkPaintFrame(); talkPaintBox(); talkAddressPush();
  var body = talkEl('talk-body'); if (body) { body.classList.toggle('placing', !kept && !sub && !!(TALK.places && TALK.places[job])); body.innerHTML = kept ? '' : '<p class="home-quiet">Loading…</p>'; }   // placing: where this reader was is not the end, so the end is not shown first
  if (kept) {
    var left = TALK.places && TALK.places[job];
    Object.assign(TALK, { items: kept.items, older: kept.older, looked: kept.looked, ownFar: kept.own || null, ownLook: { turn: turn, n: kept.ownLooked || 0 }, follow: !left, unseen: false, reading: true });   // reading: nothing older is asked for until the two are joined
    talkPaint(); if (left && !TALK.want) talkHold(left);
    if (left && !TALK.want && body && !talkStand(body, left)) body.classList.add('placing');   // not among what was kept: read back to it, out of sight
  }
  try {
    var got = await reading;
    if (turn !== TALK.turn) return;
    TALK.tries = 0; TALK.about = Object.assign({}, got, { items: null }, row || {});
    // waited for before the words are taken over: a page that is known and not drawn yet stands at its top, and more would be asked for
    if (!kept) TALK.looked = null; var at = await looked; if (turn !== TALK.turn) return; TALK.looked = at;
    if (kept) TALK.reading = false;
    Object.assign(TALK, kept ? heldChatJoin(TALK, kept.whole, got) : { items: got.items, older: got.older }); TALK.helperInfo = got.helper_info || null; if (TALK.sub && !TALK.about.of && TALK.helperInfo && TALK.helperInfo.parent) { TALK.about.of = TALK.helperInfo.parent; } if (TALK.sub && TALK.sub.kind === 'helper') setTimeout(talkHelperWatch, 0);
    var place = !sub && TALK.places && TALK.places[job];
    if ((!place || TALK.want) && body) body.classList.remove('placing');
    if (!kept) { TALK.follow = !place; TALK.unseen = false; }
    talkPaintFrame(); talkPaintBox(focus); talkPaint();
    talkListen(job, got.latest, turn);
    if (place && !TALK.want && (!kept || !talkStand(body, place))) talkBackTo(place, turn);
    if (TALK.want) { var want = TALK.want; TALK.want = null; talkGoTo(want); }
  } catch (e) {
    if (turn !== TALK.turn || !body) return;
    body.classList.remove('placing');
    // it tries again by itself, with a growing pause, and says so in one quiet line
    TALK.tries = (TALK.tries || 0) + 1; var wait = Math.min(60, 2 * Math.pow(2, TALK.tries - 1));
    if (kept) { TALK.reading = false; TALK.said = { ok: false, detail: 'What is new here could not be read. Trying again in ' + wait + ' s.' }; talkPaintBox(); }
    else body.innerHTML = '<p class="home-quiet" role="status">Could not read this conversation (' + homeText(String(e.message).replace(/Failed to fetch/i, 'the console did not answer')) + '). Trying again in ' + wait + ' s. <button type="button" class="home-act" data-talk="retry">Try now</button></p>';
    clearTimeout(TALK.retryTimer); TALK.retryTimer = setTimeout(function() { if (turn === TALK.turn && talkOpenNow()) talkOpen(job, false, TALK.sub); }, wait * 1000);
  }
}
// Back to where this conversation was left, reading back as far as that takes.
async function talkBackTo(place, turn) {
  var box = talkEl('talk-body');
  // The newest page is not where this reader was: it is kept out of sight while the way back is read, so that
  // nothing is seen to move. The way back is read in the largest pages the console gives.
  try {
    var known = place.find(function(p) { return /^\d+\.\d+$/.test(p.id); }); if (known && box && !talkStand(box, place)) await backReach(known.id, turn);
    for (var n = 0; n < 10 && box && !talkStand(box, place) && TALK.older && turn === TALK.turn; n++) {
      if (TALK.reading) { await talkOlder(); continue; }
      TALK.reading = true;
      try {
        var got = await talkRead(TALK.job, TALK.older, 200);
        if (turn !== TALK.turn) return;
        TALK.items = got.items.concat(TALK.items); TALK.older = got.older; talkPaint(true);
      } catch (e) { break; }
      finally { TALK.reading = false; }
    }
    if (turn !== TALK.turn || !box) return;
    if (talkStand(box, place)) { TALK.follow = false; talkHold(place); } else talkToEnd();
  } finally { var now = talkEl('talk-body'); if (box) box.classList.remove('placing'); if (now) now.classList.remove('placing'); }
}
// A project instead of a session: everything open in it, to act on here.
// With `who`, an agent's own open work in every project.
// `system`: the name is a system's (projects led from one place): its page is Global's table and questions narrowed to its projects
function talkOpenProject(name, who, system) {
  talkClose();
  Object.assign(TALK, { job: null, sub: null, project: name, system: !!system && !who, about: { name: who ? 'Open work of ' + name : name === '*' ? 'Global' : system ? crewSystemName(name) : name, project: '' }, items: [], older: null, pending: null, busy: '', said: null, follow: false });
  CREW.work = null; CREW.undo = null; CREW.who = !!who;
  detScope(name === '*' ? 'global' : who ? 'agent' : 'project', name === '*' ? null : name, name === '*' ? 'Global' : name);
  var body = talkEl('talk-body'); if (body) { body.innerHTML = ''; body.scrollTop = 0; }
  talkPicking(false); if (!who && typeof overviewOpen === 'function') overviewOpen(); talkPaintFrame(); talkPaintBox(); talkPaint(); crewWork(name); talkAddressPush();
}
// On a phone the tree and the conversation take turns.
// The list a phone starts on is the first place in the history: the first conversation opened from it is a new
// entry, so Back comes to the list and not out of the console. (A conversation restored at the start replaces.)
function talkPicking(on) { var page = talkEl('talk-list') && talkEl('talk-list').closest('.talk'); var was = page && page.classList.contains('picking'); if (page) page.classList.toggle('picking', on); if (page && was !== on && typeof globalmapSync === 'function') globalmapSync(); if (on) { if (ADDR.last === null && !talkAddress().open) ADDR.last = location.search; talkAddressPush(); } }
function talkListen(job, after, turn) {
  var take = function(ev) {
    if (turn !== TALK.turn) return;
    var it; try { it = JSON.parse(ev.data); } catch (e) { return; }
    if (it.who === 'you') TALK.pending = null;
    if (!TALK.follow && !TALK.items.some(function(i) { return i.id === it.id; })) TALK.unseen = true;
    TALK.items = talkMerge(TALK.items, [it]); talkAnnounce(it, turn);
    // a long conversation is not redrawn for every line that streams in: at most four times a second once it is long
    // (a redraw on its way is left alone: lines that come faster than it would put it off again and again)
    if (TALK.frameDue) return;
    TALK.frameDue = true;
    // (and as soon as the last redraw was cheap: four times what it took, at most a quarter of a second)
    var wait = TALK.items.length > 300 ? Math.max(0, Math.min(250, 4 * (TALK.paintCost || 60)) - (Date.now() - (TALK.paintedAt || 0))) : 0;
    TALK.frameTimer = setTimeout(function() { TALK.frame = requestAnimationFrame(function() { TALK.frameDue = false; TALK.paintedAt = Date.now(); if (typeof heldChatTrim === 'function') heldChatTrim(TALK); talkPaint(); TALK.paintCost = Date.now() - TALK.paintedAt; }); }, wait);
  };
  var helper = talkHelper('&');
  TALK.source = liveStream(function(last) {
    return '/sessions/' + encodeURIComponent(job) + '/conversation/stream?after=' + encodeURIComponent(last || after || '0') + helper;
  }, {
    item: take, update: take,
    reset: function() { if (turn === TALK.turn) talkOpen(job, false, TALK.sub); }
  }, {
    brief: true,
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
  // a message sent in the middle of a turn has a second line in the record, which the search finds: it stands at the first
  var turn = TALK.turn, box = talkEl('talk-body'), find = function() { var own = TALK.items.find(function(i) { return i.alias === String(id); }); if (own) id = own.id; return box && talkItem(box, id); };
  if (!find()) await backReach(id, turn);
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
    var got = await backRead(TALK.job, before);
    if (turn !== TALK.turn) return;
    TALK.items = got.items.concat(TALK.items); TALK.older = got.older; talkPaint(true); backAhead();
  } catch (e) { TALK.olderWait = Date.now() + 5000; if (turn === TALK.turn) { TALK.said = { ok: false, detail: 'Earlier messages could not be read just now. Scroll up again in a moment.' }; talkPaintBox(); } }
  finally { TALK.reading = false; }
}
// A send whose answer never came (the console restarted, the link dropped).
function talkLost(out) { return /^The console did not answer|^The console ran into a problem/.test(String((out && out.detail) || '')); }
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
async function talkSend(allowKeys) {
  var a = TALK.about, text = a && (TALK.drafts[a.id] || '').trim(), turn = TALK.turn, pics = a && typeof pasteCount === 'function' ? pasteCount(a.id) : 0;
  if ((!text && !pics) || TALK.busy) return;
  TALK.said = null;
  var done = function(out) { if (turn !== TALK.turn) return false; TALK.busy = ''; TALK.said = out; ownHanded(!out || out.ok); talkPaintBox(true); return true; };
  // /compact typed in the box is the same act as the Condense now button: it writes its hand-over, then condenses, with its one line in the chat; the typed words are not a message that waits to be read
  var typed = text && !pics && !a.seat && homeCan(a, 'send') ? /^\/compact(?:\s+([\s\S]*))?$/i.exec(text) : null;
  if (typed) {
    TALK.busy = 'Sending…'; talkPaintBox();
    var said = await homePost('/agents/compact', { session: a.id, keep: (typed[1] || '').trim() });
    if (said.ok) { delete TALK.drafts[a.id]; talkDraftsSave(); }   // refused: what was typed stays in the box
    done({ ok: !!said.ok, detail: said.detail || 'It could not be done.' });
    return;
  }
  ownHand(text || (pics > 1 ? pics + ' files' : 'A file'));   // in the conversation at once, not when the session has taken it
  if (a.seat) { TALK.said = null; return talkSendSeat(a, text, pics, allowKeys); }
  var condensing = typeof outboxCondensing === 'function' && outboxCondensing(a.id);   // an agent that condenses its memory takes words in after: they wait for it (outbox.js)
  if (!homeCan(a, 'send') && !condensing) {
    TALK.busy = 'Starting…'; if (typeof startingBegin === 'function') startingBegin(a.id, a.name); talkPaintBox(); if (typeof talkPaintFrame === 'function') talkPaintFrame();   // said in this moment, before the answer
    var woke = await homePost('/home/resume', { sessions: [a.id] }), first = (woke.results || [])[0] || woke;
    if (typeof startingEnd === 'function') startingEnd(a.id);
    if (!first.ok) { done({ ok: false, detail: first.detail || 'It could not be started.', again: true }); talkPaintFrame(); return; }
    if (turn === TALK.turn) TALK.about = Object.assign({}, TALK.about, { can: ['send'], state: 'idle' });
  }
  var big = text && typeof pasteBigText === 'function' ? pasteBigText(a.id, text) : null;   // too long for words: it goes as a document
  if (big && big.refused) { done({ ok: false, detail: big.refused }); return; }
  if (big) { text = big.words; pics = pasteCount(a.id); }
  if (turn === TALK.turn && TALK.pending && text) TALK.pending = text;
  TALK.busy = 'Sending…'; if (turn === TALK.turn) talkPaintBox();
  var newest = TALK.items.length ? TALK.items[TALK.items.length - 1].id : null;   // what stood last when this send began
  var out = pics ? await pasteSend(a.id, text, Object.assign({ allowKeys: allowKeys === true }, condensing ? { hold: 'condensing' } : {})) : await homePost('/home/send', { session: a.id, text: text }, condensing ? { hold: 'condensing', session: a.id } : { session: a.id });
  if (!out.ok && !out.queued && /is not running/i.test(String(out.detail || ''))) {   // the list said it could be written to, but it has no process: started as Start does, then the words go out once
    if (turn === TALK.turn) { TALK.busy = 'Starting…'; if (typeof startingBegin === 'function') startingBegin(a.id, a.name); talkPaintBox(); if (typeof talkPaintFrame === 'function') talkPaintFrame(); }
    var up = await homePost('/home/resume', { sessions: [a.id] }), came = (up.results || [])[0] || up;
    if (typeof startingEnd === 'function') startingEnd(a.id);
    out = came.ok ? (pics ? await pasteSend(a.id, text, { allowKeys: allowKeys === true }) : await homePost('/home/send', { session: a.id, text: text }, { session: a.id })) : { ok: false, detail: came.detail || 'It could not be started.', again: true };
    if (came.ok && turn === TALK.turn) TALK.about = Object.assign({}, TALK.about, { can: ['send'], state: 'idle' });
  }
  if (out.queued) { TALK.waitCid = out.cid; TALK.waitWhy = out.why; TALK.pending = text || TALK.pending; }   // it stands in the conversation and goes out by itself
  if (!out.ok && !pics && talkLost(out)) {   // the answer was lost, maybe the words were not: look before it can be sent twice
    if (turn === TALK.turn) { TALK.busy = 'Checking whether it arrived…'; talkPaintBox(); }
    var arrived = await talkArrived(a.id, text, newest);
    var busy = (turn === TALK.turn && TALK.about ? TALK.about : a).state === 'working';
    if (arrived === false && busy) arrived = null;   // in the middle of a step an agent takes words in only after it: not seen is not lost
    if (arrived === true) out = { ok: true };
    else out = Object.assign({}, out, { detail: out.detail + (arrived === null ? ' It may still have arrived: look in the conversation before sending it again.' : ' It did not arrive; what you wrote is kept.') });
  }
  if (big && !out.ok) big.ids.forEach(function(id) { pasteRemove(id, big.key); });   // the documents made from the text go again: it is sent whole next time
  if (out.ok) { delete TALK.drafts[a.id]; talkDraftsSave(); }  // kept on failure, so nothing typed is ever lost
  done(out.ok ? (big ? { ok: true, detail: big.line } : null) : { ok: false, detail: out.detail || 'It was not sent.', ask: out.ask || '' });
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
  if (e.target.closest && e.target.closest('[data-talk-send-anyway]')) { e.preventDefault(); talkSend(true); return; }
  if (e.target.closest && e.target.closest('[data-talk-again]')) { e.preventDefault(); talkSend(); return; }
  var chg = e.target.closest && e.target.closest('[data-st-files], [data-st-change]'); if (chg && stepsOpenChange(chg)) { e.preventDefault(); return; }
  var pth = e.target.closest && e.target.closest('[data-talk-path]'); if (pth) { e.preventDefault(); detOpenFile(pth.dataset.talkPath, Number(pth.dataset.line) || 0); return; }
  var img = e.target.closest && e.target.closest('[data-talk-img]'); if (img) { talkLightbox(img.dataset.talkImg, (img.querySelector('img') || {}).alt, img); return; }
  if (!e.target.closest || !e.target.closest('.talk')) return;
  var tab = e.target.closest('[data-det-tab]'); if (tab) { DET.userOpen = tab.dataset.detTab === 'details'; detLayout(); talkAddressPush(); return; }
  var hs = e.target.closest && e.target.closest('[data-helper-stop]'); if (hs) { e.preventDefault(); talkHelperStop(); return; }
  var head = e.target.closest('[data-head]');
  if (head) {
    var what0 = head.dataset.head;
    // Details at its memory part (the earlier memories of this agent) or its running part (helpers and commands)
    var group = what0 === 'memory' ? 'lineage' : 'running';
    DET.userOpen = true; DET.want = { f: group };   // read when the panel loads its data, ...
    try { sessionStorage.setItem(DET_OPEN_KEY, 'yes'); } catch (x) { /* private window */ }
    detLayout();
    if (DET.data && DET.data.lineage !== undefined) { DET.want = null; detWant({ f: group }); }   // ... and at once when it has
    talkAddressPush(); return;
  }
  if (e.target.closest('[data-det-toggle]') && typeof MP !== 'undefined' && MP.open) { if (!mpSideClose() || MP.side) mpSideShow(MP.side ? '' : 'details'); return; }
  if (e.target.closest('[data-det-toggle]')) { DET.userOpen = !DET.shown; try { sessionStorage.setItem(DET_OPEN_KEY, DET.userOpen ? 'yes' : 'no'); } catch (x) { /* private window */ } detLayout(); talkAddressPush(); return; }
  var seatPick = e.target.closest('[data-seat-open]'); if (seatPick) { talkOpenSeat(seatPick.dataset.seatOpen, seatPick.dataset.name || (DET.scope && DET.scope.name) || '', seatPick.dataset.project || (TALK.about && TALK.about.project) || '', seatPick.dataset.gen ? ((((DET.data || {}).lineage || {}).rows || []).find(function(g) { return String(g.number) === seatPick.dataset.gen; }) || {}).agent : undefined); return; }
  var pick = e.target.closest('[data-job]'); if (pick) {
    // the agent's own tab, while a file lies over its chat: the chat is still there, nothing is read again
    if (pick.closest('#talk-strip') && typeof fileClose === 'function' && FILES.open === TALK.job && !TALK.sub) { FILES.from = 'chat'; fileClose(); return; }
    talkOpen(pick.dataset.job, true); return;
  }
  var vw = e.target.closest('[data-talk-view]'); if (vw) { talkView(vw.dataset.talkView); return; }
  var am = e.target.closest('[data-talk-agent-messages]'); if (am) { talkAgentMessages(am.dataset.talkAgentMessages); return; }
  var b = e.target.closest('[data-talk]'); if (!b) return;
  var what = b.dataset.talk;
  if (what === 'retry') talkOpen(TALK.job, false, TALK.sub);
  else if (what === 'list') talkPicking(true);
  else if (what === 'latest') { if (talkIsSeat(TALK.job) && TALK.newer && TALK.about) { talkOpenSeat(TALK.job, TALK.about.name, TALK.about.project); return; } talkToEnd(); talkPaint(); }
  else if (what === 'map' && TALK.about) homeOnMap(TALK.about.object, TALK.about);
}
// From anywhere in the console: open this session's conversation.
async function openConversation(job) {
  try { sessionStorage.setItem(TALK_KEY, job); } catch (e) { /* private window */ }
  TALK.job = job; TALK.sub = null; TALK.project = null; TALK.helperInfo = null;
  if (typeof closeOverlay === 'function') closeOverlay(true);
  // Agents already drawn is kept as it is: the agent is opened in it, not drawn again
  if (talkOpenNow() && talkEl('talk-list')) { talkOpen(job, true); return; }
  await switchSurface('conversations');
}
// The session that was active most recently, running ones before ended ones.
function talkLatest(sessions) {
  var live = (sessions || []).filter(function(s) { return s.state !== 'finished' && s.state !== 'stopped'; }), best = null;
  (live.length ? live : (sessions || [])).forEach(function(s) { if (!best || String(s.at || '') > String(best.at || '')) best = s; });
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
    '<div class="det-tabs" role="tablist" aria-label="Chat or details"><button type="button" role="tab" data-det-tab="chat">Chat</button><button type="button" role="tab" data-det-tab="details">Details</button></div><div class="talk-split"><div class="talk-chat"><div id="talk-strip" class="talk-strip" hidden></div><p id="talk-live" class="det-sr" role="status" aria-live="polite" aria-atomic="true"></p><div class="talk-edge"><button type="button" id="own-bar" class="own-bar" title="Go to this message of yours" hidden></button></div><div id="talk-body" class="talk-body" tabindex="0" aria-label="Conversation"></div><div class="talk-edge"><div id="own-jump" class="own-jump" role="group" aria-label="Your messages" hidden><button type="button" data-own-jump="-1" aria-label="Your message before this" title="Your message before this">Earlier</button><span>Yours</span><button type="button" data-own-jump="1" aria-label="Your next message" title="Your next message">Later</button></div><button type="button" id="talk-latest" class="talk-latest" data-talk="latest" aria-label="Go to the newest" title="Newest (End)" hidden><span aria-hidden="true">↓</span></button></div><div id="inplace-cmds" class="rm-host" hidden></div><div id="talk-box" class="talk-box"></div><div id="talk-tools" class="talk-tools"></div><div id="talk-ctx" class="det-ctx" role="progressbar" aria-label="How much of its memory this conversation fills" aria-valuemin="0" aria-valuemax="100" hidden></div></div>' +
    '<aside id="det-side" class="det-side" aria-label="Details"><div id="det-grip" class="det-grip" role="separator" aria-orientation="vertical" aria-label="Resize the details" tabindex="0"></div><div id="det-host" class="det-hostbox"></div></aside></div></section></div>';
  delete $('result').dataset.home; TALK.listed = null; TALK.headed = null; TALK.tooled = null;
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
  if (TALK.project) { talkOpenProject(TALK.project, CREW.who, TALK.system); return; }
  if (TALK.job && TALK.sub) { talkOpen(TALK.job, false, TALK.sub); return; }
  var job = TALK.job; if (!job) try { job = sessionStorage.getItem(TALK_KEY); } catch (e) { /* none kept */ }
  if (!job && homeReady) { await homeReady; if (turn !== PANEL_TURN) return; } // picking the latest needs the session list
  // nothing picked yet: a phone opens on the list; a wider screen on the most recently active session
  if (!job && window.matchMedia && matchMedia('(max-width: 720px)').matches && !(typeof firstdayReady === 'function' && await firstdayReady() && firstdayOn())) { talkPicking(true); talkPaintFrame(); body.innerHTML = (typeof firstdayOn === 'function' && firstdayOn() ? firstdayPanelHtml() : '') || '<p class="home-quiet">Pick a session to read it and talk to it.</p>'; return; }
  // nothing kept and no address: a person who has never been here opens Global, not somebody's conversation; a person who comes back
  // opens where they were (the kept session or the address, above)
  if (!job && !TALK.project && !TALK.job && talkLatest(typeof HOME_DATA !== 'undefined' && HOME_DATA ? HOME_DATA.sessions : [])) { talkOpenProject('*', false); return; }
  if (job) talkOpen(job, true);
  else { talkPaintFrame(); body.innerHTML = (typeof firstdayOn === 'function' && firstdayOn() ? firstdayPanelHtml() : '') || '<p class="home-quiet">Pick a session to read it and talk to it.</p>'; }
}
if (typeof document !== 'undefined') {
  // Looking counts only when the page is visible and that agent is open and read to its end.
  setInterval(function() {
    if (document.hidden || !talkOpenNow() || !TALK.job || talkIsSeat(TALK.job) || TALK.project || TALK.sub || !TALK.follow) return;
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
      if (toMap && typeof MP !== 'undefined' && /[?&]dots=1/.test(location.search)) MP.dots = true;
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
  // a picture that is not there any more is said in words, in the same place and size
  document.addEventListener('error', function(e) {
    var im = e.target, b = im && im.tagName === 'IMG' && im.closest ? im.closest('.talk-thumb') : null; if (!b) return;
    var name = im.getAttribute('alt') || 'Picture'; b.removeAttribute('data-talk-img'); b.classList.add('talk-thumbdoc', 'gone');
    b.setAttribute('aria-label', name + ' is not there any more'); b.innerHTML = '<b>' + homeText(name) + '</b><span>is not there any more</span>';
  }, true);
  // pressing Send, or the x of a picture, keeps the box focused: losing focus brings the bottom bar back and moves it from under the finger
  document.addEventListener('mousedown', function(e) { if (e.target.closest && e.target.closest('.talk-send, .paste-x')) e.preventDefault(); });
  document.addEventListener('keydown', function(e) { if (e.key === 'Escape' && talkLightboxClose()) { e.preventDefault(); e.stopPropagation(); } }, true);
  document.addEventListener('submit', function(e) { if (e.target.matches('.crew .talk-form')) { e.preventDefault(); talkSend(); } else if (e.target.matches('[data-helper-form]')) { e.preventDefault(); talkHelperSay(); } });
  document.addEventListener('keydown', function(e) { if (e.target.id === 'helper-say' && e.key === 'Enter' && !e.shiftKey && !e.isComposing && !talkPhone()) { e.preventDefault(); talkHelperSay(); } });
  document.addEventListener('input', function(e) { if (e.target.id === 'helper-say' && TALK.sub) { TALK.drafts['h:' + TALK.sub.id] = e.target.value; TALK.helperSaid = ''; talkGrow(e.target); } });
  document.addEventListener('input', function(e) { if (e.target.id === 'talk-text') talkGrow(e.target); if (e.target.id === 'talk-text' && TALK.about) { TALK.drafts[TALK.about.id] = e.target.value; talkSendMark(); talkDraftsSave(); } });
  // Enter sends; with Shift, Ctrl, Alt or Command it starts a new line and the box grows
  document.addEventListener('keydown', function(e) {
    if (e.target.id !== 'talk-text' || e.key !== 'Enter' || e.isComposing || e.shiftKey) return;
    if (e.ctrlKey || e.metaKey || e.altKey) { e.preventDefault(); if (!TALK.busy) talkType(e.target, '\n'); return; }   // also on a phone's width: the box grows
    if (talkPhone()) return;   // a phone's Enter is a new line; the Send button sends
    e.preventDefault(); talkSend();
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
if (typeof module !== 'undefined' && module.exports) module.exports = { TALK, talkReadOnly, talkStripHtml, talkHelperSay, talkHelperStop, talkHelperBoxHtml, talkHandedState, talkHelperHeadHtml, talkTokens, talkWorkingLine, talkStepHtml, TALK_LOOKS, talkArrived, talkPasted, talkPicsKnown, talkNamesKnown, talkCutName, talkPicHtml, talkMineHtml, openAddress, openDetails, talkStretches, talkStretchHtml, talkNewLine, talkFacts, talkSayHtml, detLayout, talkLatest, talkMarkdown, talkGroups, talkGroupHtml, talkMerge, talkBoxHtml, talkBodyParts, talkBodyHtml, talkHeadHtml, talkLinkPaths, talkIsPath, talkLocalPath, talkImagesHtml, talkCondensedHtml };
