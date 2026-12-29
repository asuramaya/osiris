/* Pictures and documents in the message box: a file is pasted, dropped or picked, shown small with a way to take it out, and
 * goes with the message to a running session. The console saves it in the session's own folder and puts its path in the message
 * (POST /sessions/<job>/picture; the rules are in orchestrator/pasted.py).
 * The files of a message stand as a row of small thumbnails above the words (each with a quiet x), and each has a name in the
 * words: "Image 3" or "Document 1", really typed into the box at the caret, with a normal space after it. Nothing is drawn in
 * its place: a layer above the box only COLOURS those same letters (blue, underlined), so width, line breaks and the caret are
 * the box's own. Only the name of a file that is in the row counts; a person's own "Image 9" with no such file stays plain.
 * Taking a file out of the row takes its name out of the words; deleting the name leaves the file in the row.
 * Numbers go on through a conversation (pictures and documents counted apart). When sent, the names of the row's files become
 * {image 3} or {document 1} where they stand, and the files the words do not name go first in the message; the console adds the
 * list of paths. So "image 3" is one picture for the person and the agent alike, and the agent learns where each was meant.
 *
 * This file is the whole of it, so the message box only has to call it in a few places:
 *   pasteStripHtml(jobId)        html for the strip above the text field: a refusal in words, and the files with a button each
 *   pasteTake(event[, jobId])    for a paste, a drop or a file input's change: takes the files in it, true when the event held
 *                                files (it has then said yes or no itself); jobId defaults to the open conversation
 *   pasteSend(jobId, text)       sends the words and the files together: resolves {ok, detail}; the files are cleared on ok
 *   pasteCount(jobId)            how many wait (so a message of files alone can be sent)
 *   pasteChoose(jobId)           opens the file picker
 *   pasteMirror(box)             colours the names in the box (called when the box is drawn; the input handlers are here)
 * The strip is drawn again in its own place (#paste-host), never the box, so typing and undo are left alone. */
const PASTE = { by: {}, said: {}, kinds: ['image/png', 'image/jpeg', 'image/gif', 'image/webp'], max: 8 * 1024 * 1024, most: 10, n: 0 };
// What a file is taken for, by what the browser says it is and its name; the console decides again by what is in it.
// A web page or a drawing is never taken: it can run code.
PASTE.text = 'txt md markdown csv tsv json jsonl yaml yml toml ini cfg conf log diff patch py js mjs cjs ts tsx jsx css scss sh bash zsh sql rs go java kt c h cpp hpp cc cs rb php swift lua r pl ex exs hs scala dart vue svelte tf proto graphql gradle cmake makefile dockerfile'.split(' ');
PASTE.markup = 'html htm xhtml svg svgz xml xsl xslt mht mhtml'.split(' ');
PASTE.textTypes = ['text/plain', 'text/markdown', 'text/csv', 'text/tab-separated-values', 'application/json', 'application/x-ndjson', 'application/yaml', 'text/yaml', 'application/toml', 'application/x-sh', 'text/x-python', 'text/javascript', 'application/javascript', 'text/css', 'text/x-log'];
function pasteKindOf(f) {
  var name = String(f.name || ''), ext = /\.([A-Za-z0-9]+)$/.exec(name), e = ext ? ext[1].toLowerCase() : '', type = String(f.type || '').toLowerCase();
  if (PASTE.kinds.indexOf(type) >= 0) return 'image';
  if (PASTE.markup.indexOf(e) >= 0 || type === 'text/html' || type === 'image/svg+xml' || /xml/.test(type)) return 'markup';
  if (type === 'application/pdf' || e === 'pdf') return 'document';
  if (PASTE.text.indexOf(e) >= 0 || PASTE.textTypes.indexOf(type) >= 0 || (/^text\//.test(type) && type !== 'text/html')) return 'document';
  return '';
}
function pasteWord(kind) { return kind === 'document' ? 'document' : 'image'; }
function pasteMark(kind, n) { return '{' + pasteWord(kind) + ' ' + n + '}'; }

// ── The names in the words ──
function pasteBox(key) { return typeof document !== 'undefined' && document.getElementById && key === pasteJob() ? document.getElementById('talk-text') : null; }
function pasteWords(key) { var t = pasteBox(key); return t ? t.value : (typeof TALK !== 'undefined' && TALK.drafts ? TALK.drafts[key] || '' : ''); }
// where the words name a file that is in the row: [{at, end, kind, n, p}]
function pasteNames(key, words) {
  var out = [], re = /(^|[^\w])((Image|Document) (\d+))(?!\w)/g, m, list = PASTE.by[key] || [];
  while ((m = re.exec(words))) {
    var kind = m[3] === 'Document' ? 'document' : 'image', p = list.find(function(x) { return x.kind === kind && String(x.n) === m[4]; });
    if (p) out.push({ at: m.index + m[1].length, end: m.index + m[0].length, kind: kind, n: m[4], p: p });
  }
  return out;
}
function pasteMirrorHtml(key, words) {
  var html = '', at = 0;
  pasteNames(key, words).forEach(function(m) { html += homeText(words.slice(at, m.at)) + '<mark class="talk-mark" data-kind="' + m.kind + '" data-n="' + m.n + '">' + homeText(words.slice(m.at, m.end)) + '</mark>'; at = m.end; });
  return html + homeText(words.slice(at)) + '\u200b';   // the last line of the box has a height of its own
}
// The layer above the box: the same words, in the box's own letters, transparent but for the names, which are coloured.
function pasteMirror(t) {
  t = t || (typeof document !== 'undefined' && document.getElementById && document.getElementById('talk-text')); if (!t || !t.parentNode || !t.parentNode.querySelector) return;
  var field = t.parentNode, mirror = field.querySelector('.talk-mirror'), key = pasteJob(); if (!mirror) return;
  var on = pasteNames(key, t.value).length > 0;
  field.classList.toggle('has-marks', on);
  if (!on) { mirror.textContent = ''; mirror.dataset.html = ''; return; }
  var html = pasteMirrorHtml(key, t.value);
  if (mirror.dataset.html !== html) { mirror.innerHTML = html; mirror.dataset.html = html; }
  mirror.style.paddingRight = (parseFloat(getComputedStyle(t).paddingRight) || 0) + Math.max(0, t.offsetWidth - t.clientWidth) + 'px';   // the box's scroll bar takes the same width
  mirror.scrollTop = t.scrollTop;
}
// the name under a point of the screen, or null
function pasteMarkAt(t, x, y) {
  var mirror = t.parentNode && t.parentNode.querySelector && t.parentNode.querySelector('.talk-mirror'); if (!mirror || !t.parentNode.classList.contains('has-marks')) return null;
  var hit = Array.from(mirror.querySelectorAll('.talk-mark')).find(function(el) {
    return Array.from(el.getClientRects()).some(function(r) { return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom; });
  });
  return hit ? { kind: hit.dataset.kind, n: hit.dataset.n } : null;
}
// Words put in or taken out of the box as if typed, so Ctrl+Z takes them back; without a box in the draft.
function pasteEdit(key, from, to, words) {
  var t = pasteBox(key);
  if (!t) { if (typeof TALK !== 'undefined' && TALK.drafts) { var w = TALK.drafts[key] || ''; TALK.drafts[key] = w.slice(0, from) + words + w.slice(to); } return; }
  t.focus({ preventScroll: true }); t.setSelectionRange(from, to);
  if (!(words ? document.execCommand && document.execCommand('insertText', false, words) : document.execCommand && document.execCommand('delete'))) { t.setRangeText(words, from, to, 'end'); t.dispatchEvent(new Event('input', { bubbles: true })); }
}
// Puts the names in the words where the caret is, a normal space between them and the words around.
function pasteInsert(key, names) {
  var t = pasteBox(key), words = pasteWords(key), from = t ? t.selectionStart : words.length, to = t ? t.selectionEnd : words.length;
  var before = words.slice(0, from), after = words.slice(to);
  pasteEdit(key, from, to, (/\S$/.test(before) ? ' ' : '') + names.join(' ') + (/^\s/.test(after) ? '' : ' '));
  if (t && t.selectionEnd === t.value.length) t.scrollTop = t.scrollHeight;
}
// Takes the names of a file out of the words, and the one space that stood beside each.
function pasteUnname(key, p) {
  var words = pasteWords(key), t = pasteBox(key), caret = t ? t.selectionStart : null;   // the typing mark stays where it was, moved by what went out before it
  pasteNames(key, words).filter(function(m) { return m.p === p; }).reverse().forEach(function(m) {
    var from = m.at, to = m.end, w = pasteWords(key);
    if (w.charAt(to) === ' ') to++; else if (from > 0 && w.charAt(from - 1) === ' ') from--;
    if (caret != null) caret = caret >= to ? caret - (to - from) : caret > from ? from : caret;
    pasteEdit(key, from, to, '');
  });
  if (t && caret != null && t.setSelectionRange) t.setSelectionRange(Math.min(caret, t.value.length), Math.min(caret, t.value.length));
}

function pasteJob(jobId) { return jobId || (typeof TALK !== 'undefined' && TALK.about && TALK.about.id) || ''; }
// the files waiting for this conversation, in the order they were added
function pasteLive(key) { return (PASTE.by[key] || []).slice(); }
function pasteCount(jobId) { return pasteLive(pasteJob(jobId)).length; }
function pasteRepaint() { var host = typeof document !== 'undefined' && document.getElementById && document.getElementById('paste-host'); if (host) { var html = pasteStripHtml(); if (host.innerHTML !== html && host.dataset.html !== html) { host.innerHTML = html; host.dataset.html = html; } } pasteMirror(); if (typeof talkSendMark === 'function') talkSendMark(); }
const PASTE_KEY = 'osiris.pictures';
function pasteTop(key, n, kind) {   // the highest number sent in this conversation, kept in this browser (pictures and documents apart)
  var kept = {}, at = kind === 'document' ? key + '#document' : key; try { kept = JSON.parse(localStorage.getItem(PASTE_KEY)) || {}; } catch (e) { /* none kept */ }
  if (n) { kept[at] = Math.max(n, kept[at] || 0); try { localStorage.setItem(PASTE_KEY, JSON.stringify(kept)); } catch (e) { /* private window */ } }
  return kept[at] || 0;
}
function pasteNext(key, kind) {
  var known = typeof talkPicsKnown === 'function' && typeof TALK !== 'undefined' && TALK.job === key ? talkPicsKnown(TALK.items) : {};
  var seen = Object.keys(known).filter(function(k) { return kind === 'document' ? k.charAt(0) === 'd' : /^\d+$/.test(k); }).map(function(k) { return Number(k.replace(/^d/, '')); });
  return Math.max.apply(null, [0, pasteTop(key, 0, kind)].concat(seen, (PASTE.by[key] || []).filter(function(p) { return p.kind === kind; }).map(function(p) { return p.n; }))) + 1;
}
function pasteAdd(files, jobId) {
  var id = pasteJob(jobId); if (!id) return false;
  var list = PASTE.by[id] = PASTE.by[id] || [], why = '', took = [], have = pasteLive(id).length;
  Array.from(files || []).forEach(function(f) {
    var kind = pasteKindOf(f);
    if (kind === 'markup') why = 'Web pages and SVG drawings are not sent: they can run code. Send the text as a .txt file if it is the words you mean.';
    else if (!kind) why = 'Only pictures (png, jpeg, gif, webp), PDF and plain text files (text, Markdown, CSV, JSON, source code) can be sent.';
    else if (f.size > PASTE.max) why = (kind === 'image' ? 'A picture' : 'A file') + ' is over 8 MB.';
    else if (have + took.length >= PASTE.most) why = 'At most ' + PASTE.most + ' files go in one message.';
    else { var n = pasteNext(id, kind); list.push({ id: 'pic' + (++PASTE.n), kind: kind, n: n, file: f, name: String(f.name || ''), size: f.size || 0, url: kind === 'image' ? URL.createObjectURL(f) : '' }); took.push(pasteLabel({ kind: kind, n: n })); }
  });
  if (why) PASTE.said[id] = why; else delete PASTE.said[id];
  if (took.length) pasteInsert(id, took);
  pasteRepaint();
  return took.length > 0;
}
function pasteTake(e, jobId) {
  var files = [];
  if (e && e.clipboardData) files = Array.from(e.clipboardData.files || []);
  else if (e && e.dataTransfer) files = Array.from(e.dataTransfer.files || []);
  else if (e && e.target && e.target.files) { files = Array.from(e.target.files); }
  if (!files.length) return false;
  if (e.preventDefault) e.preventDefault();
  pasteAdd(files, jobId);
  if (e.target && e.target.type === 'file') e.target.value = '';
  return true;
}
function pasteChoose(jobId) {
  var input = document.getElementById('paste-file');
  if (!input) {
    input = document.createElement('input'); input.type = 'file'; input.id = 'paste-file'; input.hidden = true; input.multiple = true; input.accept = PASTE.kinds.concat(['application/pdf', 'text/*', 'application/json'], PASTE.text.map(function(x) { return '.' + x; })).join(',');
    input.addEventListener('change', function(e) { pasteTake(e, input.dataset.job); });
    document.body.appendChild(input);
  }
  input.dataset.job = pasteJob(jobId); input.click();
}
function pasteRemove(id, jobId) {
  var key = pasteJob(jobId), list = PASTE.by[key] || [], at = list.findIndex(function(p) { return p.id === id; });
  if (at >= 0) {
    pasteUnname(key, list[at]);
    var p = list.splice(at, 1)[0], t = typeof document !== 'undefined' && document.getElementById ? document.getElementById('talk-text') : null;
    try { if (p.url) URL.revokeObjectURL(p.url); } catch (e) { /* gone already */ }
    if (t && t.focus) t.focus({ preventScroll: true });
  }
  delete PASTE.said[key]; pasteRepaint(); pasteMirror();
}
function pasteClear(jobId) {
  var key = pasteJob(jobId); (PASTE.by[key] || []).forEach(function(p) { try { if (p.url) URL.revokeObjectURL(p.url); } catch (e) { /* gone already */ } });
  delete PASTE.by[key]; delete PASTE.said[key];
}
function pasteSizeWords(n) { n = Number(n) || 0; return n < 1024 ? n + ' B' : n < 1048576 ? Math.round(n / 1024) + ' KB' : (n / 1048576).toFixed(1) + ' MB'; }
// the kind of a document by its name: PDF, MD, TXT, PY ...
function pasteKindWord(p) { var m = /\.([A-Za-z0-9]+)$/.exec(String(p.name || '')); return /\.pdf$/i.test(p.name || '') || (p.file && p.file.type === 'application/pdf') ? 'PDF' : m ? m[1].toUpperCase() : 'TEXT'; }
function pasteLabel(p) { return (p.kind === 'document' ? 'Document ' : 'Image ') + p.n; }
function pasteStripHtml(jobId) {
  var key = pasteJob(jobId), list = pasteLive(key), said = PASTE.said[key];
  if (!list.length && !said) return '';
  return '<div class="paste-strip">' + (said ? '<p class="paste-said" role="alert">' + homeText(said) + '</p>' : '') + (list.length ? '<div class="paste-pics" role="group" aria-label="Files to send">' + list.map(function(p) {
    var x = '<button type="button" class="paste-x" data-paste-remove="' + homeText(p.id) + '" data-paste-job="' + homeText(key) + '" aria-label="Take ' + homeText(pasteLabel(p).toLowerCase()) + ' out">×</button>';
    if (p.kind === 'document') {
      var pdf = /\.pdf$/i.test(p.name);
      return '<span class="paste-pic paste-doc"><button type="button" class="paste-open" data-paste-open="' + homeText(p.id) + '" data-paste-job="' + homeText(key) + '" aria-label="' + (pdf ? 'Save ' : 'Open ') + homeText(pasteLabel(p).toLowerCase()) + ', ' + homeText(p.name) + '"><span class="paste-docname">' + homeText(p.name || 'file') + '</span><span class="paste-docinfo" title="' + (pdf ? 'A PDF: it is saved to your computer when opened' : 'A text file: it opens here') + '">' + homeText(pasteKindWord(p)) + ' · ' + homeText(pasteSizeWords(p.size)) + '</span></button>' + x + '</span>';
    }
    return '<span class="paste-pic"><button type="button" class="paste-open" data-talk-img="' + homeText(p.url) + '" aria-label="Enlarge image ' + p.n + '"><img src="' + homeText(p.url) + '" alt="image ' + p.n + '"></button>' + x + '</span>';
  }).join('') + '</div>' : '') + '</div>';
}
// A text too long to go as words is never refused: it goes as an attached document (or a few, cut at line ends), and the
// words that go with it are its first lines. {words, line} for the message and the one plain line said to the person, or
// {refused} when even the files could not take it, or null when the text is short enough as it is.
const PASTE_BIG = 512 * 1024, PASTE_ONE = 7 * 1024 * 1024, PASTE_PART = 2000000, PASTE_HEAD = 600;   // a file is 8 MB at most: one document up to 7 MB, else parts of 2 million letters
function pasteBigText(jobId, text) {
  text = String(text || ''); if (typeof Blob === 'undefined' || new Blob([text]).size <= PASTE_BIG) return null;
  var parts = [], rest = text, whole = new Blob([text]).size;
  while (whole > PASTE_ONE && rest.length > PASTE_PART) { var cut = rest.lastIndexOf('\n', PASTE_PART); if (cut < PASTE_PART / 2) cut = PASTE_PART; parts.push(rest.slice(0, cut)); rest = rest.slice(cut); }
  parts.push(rest);
  var key = pasteJob(jobId), have = pasteLive(key).length;
  if (parts.length + have > PASTE.most) return { refused: 'That is more text than one message can carry, even as documents. Send it in parts.' };
  var files = parts.map(function(p, i) { return new File([p], parts.length > 1 ? 'pasted-text-' + (i + 1) + '.txt' : 'pasted-text.txt', { type: 'text/plain' }); });
  pasteAdd(files, key);
  if (pasteLive(key).length < have + parts.length) return { refused: PASTE.said[key] || 'The text could not be attached.' };
  var ids = pasteLive(key).slice(-parts.length).map(function(p) { return p.id; });
  var head = text.split('\n').slice(0, 12).join('\n'); if (head.length > PASTE_HEAD) head = head.slice(0, PASTE_HEAD).replace(/\s+\S*$/, '');
  var mb = Math.max(1, Math.round(new Blob([text]).size / 1048576 * 10) / 10);
  return { ids: ids, key: key, words: head + '\n…\n(The whole text is attached as ' + (parts.length > 1 ? parts.length + ' documents' : 'a document') + '.)', line: 'Your text is ' + mb + ' MB, more than words can carry, so it went as ' + (parts.length > 1 ? parts.length + ' attached documents' : 'an attached document') + '. The agent was given the first lines and where to read the rest.' };
}
function pasteKnown(key, kind, n) { return (PASTE.by[key] || []).find(function(p) { return p.kind === kind && String(p.n) === String(n); }) || null; }
// A picture opens enlarged where it is; a text file in the file viewer (read from the file here, it has not been sent yet);
// a PDF is only ever saved, never opened by the page.
function pasteOpen(key, kind, n, from) {
  var p = pasteKnown(key, kind, n); if (!p) return;
  if (p.kind === 'image') { if (typeof talkLightbox === 'function') talkLightbox(p.url, pasteLabel(p).toLowerCase(), from); return; }
  if (/\.pdf$/i.test(p.name) || (p.file && p.file.type === 'application/pdf')) {
    var u = URL.createObjectURL(p.file), a = document.createElement('a'); a.href = u; a.download = p.name || 'document.pdf'; document.body.appendChild(a); a.click(); a.remove(); setTimeout(function() { URL.revokeObjectURL(u); }, 4000); return;
  }
  p.file.slice(0, 256 * 1024).text().then(function(text) {
    if (typeof detShowText === 'function') detShowText(p.name || pasteLabel(p), text, p.size);
  });
}
function pasteReadOne(file) {
  return new Promise(function(done, fail) {
    var r = new FileReader(); r.onload = function() { done(String(r.result).split(',')[1] || ''); }; r.onerror = function() { fail(new Error('A file could not be read.')); }; r.readAsDataURL(file);
  });
}
// The words and the files go together. A failure keeps everything (the words are the caller's, the files stay here).
// `{ask}` in the answer: a file looks like it holds a key, nothing was sent, and sending anyway is the operator's to say (opts.allowKeys).
// a small picture of a picture (72 px), to show while it waits; '' where it cannot be made
function pasteThumb(p) {
  return new Promise(function(done) {
    if (p.kind !== 'image' || !p.url || typeof document === 'undefined' || !document.createElement) { done(''); return; }
    var img = new Image();
    img.onload = function() {
      try { var c = document.createElement('canvas'), k = Math.min(1, 72 / Math.max(img.width, img.height, 1)); c.width = Math.max(1, Math.round(img.width * k)); c.height = Math.max(1, Math.round(img.height * k)); c.getContext('2d').drawImage(img, 0, 0, c.width, c.height); done(c.toDataURL('image/jpeg', 0.6)); } catch (e) { done(''); }
    };
    img.onerror = function() { done(''); }; img.src = p.url;
  });
}
async function pasteSend(jobId, text, opts) {
  var key = pasteJob(jobId), list = pasteLive(key);
  if (!list.length) return { ok: false, detail: 'There is no file here.' };
  // what the agent gets: each name of a file of the row in the words becomes its mark where it stands; the files the words do not
  // name go first (the person's own "Image 9" with no such file is never touched)
  var said = String(text || '').trim(), named = {};
  said = said.replace(/(^|[^\w])(Image|Document) (\d+)(?!\w)/g, function(all, lead, word, n) {
    var kind = word === 'Document' ? 'document' : 'image', p = list.find(function(x) { return x.kind === kind && String(x.n) === n; });
    if (!p) return all; named[p.id] = true; return lead + pasteMark(p.kind, p.n);
  });
  var first = list.filter(function(p) { return !named[p.id]; }).map(function(p) { return pasteMark(p.kind, p.n); }).join(' ');
  text = first + (first && said ? '\n' : '') + said;
  var out;
  try {
    var body = { text: text || '', numbers: list.map(function(p) { return p.n; }), kinds: list.map(function(p) { return p.kind; }), names: list.map(function(p) { return p.name || ''; }), pictures: await Promise.all(list.map(function(p) { return pasteReadOne(p.file); })), allow_keys: !!(opts && opts.allowKeys) };
    // when the console is away the message waits (outbox.js) with its files, which are kept in the browser; a small picture of each stands with it
    var wait = { said: said, list: await Promise.all(list.map(async function(p) { return { kind: p.kind, n: p.n, name: p.name || '', type: (p.file && p.file.type) || '', thumb: await pasteThumb(p) }; })) };
    // to an agent that does not run (opts.seat) the files go with the first words of its start, in one request
    if (opts && opts.seat) body.seat = opts.seat;
    out = await homePost(opts && opts.seat ? '/home/start' : '/sessions/' + encodeURIComponent(key) + '/picture', body, Object.assign({ session: (opts && opts.seat) || key, files: wait }, opts && opts.hold ? { hold: opts.hold } : {}));
  }
  catch (e) { out = { ok: false, detail: (e && e.message) || 'A file could not be read.' }; }
  if (out && out.ok) { ['image', 'document'].forEach(function(k) { var ns = list.filter(function(p) { return p.kind === k; }).map(function(p) { return p.n; }); if (ns.length) pasteTop(key, Math.max.apply(null, ns), k); }); pasteClear(key); }
  return out || { ok: false, detail: 'It was not sent.' };
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('[data-paste-remove]'); if (b) pasteRemove(b.dataset.pasteRemove, b.dataset.pasteJob);
    var o = e.target.closest && e.target.closest('[data-paste-open]');
    if (o) { var p = (PASTE.by[o.dataset.pasteJob] || []).find(function(x) { return x.id === o.dataset.pasteOpen; }); if (p) pasteOpen(o.dataset.pasteJob, p.kind, p.n, o); }
  });
  document.addEventListener('input', function(e) { if (e.target.id === 'talk-text') pasteMirror(e.target); });
  document.addEventListener('scroll', function(e) { if (e.target && e.target.id === 'talk-text') pasteMirror(e.target); }, true);
  if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('resize', function() { pasteMirror(); });
  // a click or a tap on "Image 3" opens it where it is; a drag over it is a selection and opens nothing
  document.addEventListener('click', function(e) {
    var t = e.target; if (!t || t.id !== 'talk-text') return;
    var hit = pasteMarkAt(t, e.clientX, e.clientY); if (!hit) return;
    var m = pasteNames(pasteJob(), t.value).find(function(x) { return x.kind === hit.kind && String(x.n) === String(hit.n) && t.selectionStart >= x.at && t.selectionEnd <= x.end; });
    if (m) pasteOpen(pasteJob(), hit.kind, hit.n, t);   // a caret in the name, or the name itself selected; a drag across more is a selection
  });
  document.addEventListener('mousemove', function(e) { var t = e.target; if (t && t.id === 'talk-text') t.style.cursor = pasteMarkAt(t, e.clientX, e.clientY) ? 'zoom-in' : ''; });   // the same pointer as the name in the chat
  // a name goes in one press of Backspace (the caret just behind it) or Delete (just before it), like one letter, and Ctrl+Z brings it back
  document.addEventListener('keydown', function(e) {
    var t = e.target; if (t.id !== 'talk-text' || (e.key !== 'Backspace' && e.key !== 'Delete') || t.readOnly || t.selectionStart !== t.selectionEnd || e.ctrlKey || e.metaKey || e.altKey) return;
    var at = t.selectionStart, m = pasteNames(pasteJob(), t.value).find(function(x) { return e.key === 'Backspace' ? x.end === at : x.at === at; });
    if (m) { e.preventDefault(); pasteEdit(pasteJob(), m.at, m.end, ''); }
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { PASTE, pasteBigText, pasteKindOf, pasteNames, pasteMirrorHtml, pasteMirror, pasteMarkAt, pasteRemove, pasteStripHtml, pasteTake, pasteSend, pasteCount, pasteChoose, pasteAdd, pasteClear };
if (typeof document !== 'undefined') {
  // files that waited in the outbox and were taken back: they stand in the box again, as they were
  document.addEventListener('osiris-outbox-back', function(e) {
    var it = e.detail; if (!it || !it.files || !it.restore || !it.restore.pictures) return;
    var b = it.restore, files = b.pictures.map(function(data, i) {
      var raw = atob(data), bytes = new Uint8Array(raw.length); for (var k = 0; k < raw.length; k++) bytes[k] = raw.charCodeAt(k);
      var meta = it.files[i] || {}; return new File([bytes], b.names[i] || meta.name || 'file', { type: meta.type || '' });
    });
    if (typeof pasteAdd === 'function') pasteAdd(files, it.session);
  });
}
