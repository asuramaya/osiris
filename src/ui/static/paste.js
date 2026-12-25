/* Pictures and documents in the message box: a file is pasted, dropped or picked, shown small with a way to take it out, and
 * goes with the message to a running session. The console saves it in the session's own folder and puts its path in the message
 * (POST /sessions/<job>/picture; the rules are in orchestrator/pasted.py).
 * The pictures and documents of a message stand as a row of small thumbnails above the words, in the box while writing
 * (each with a quiet x to take it out) and in the sent message; the words themselves hold no mark and no link. Each file has
 * a number (pictures and documents are counted apart, and numbers go on through a conversation), and what is SENT to the agent
 * names them: {image 3} or {document 1}, in the order of the row, first in the message, then the words; the console adds the list
 * of paths. So "image 3" is one picture for the person and the agent alike.
 *
 * This file is the whole of it, so the message box only has to call it in three places:
 *   pasteStripHtml(jobId)        html for the strip above the text field: a refusal in words, and the pictures with a button each
 *   pasteTake(event[, jobId])    for a paste, a drop or a file input's change: takes the pictures in it, true when the event held
 *                                files (it has then said yes or no itself); jobId defaults to the open conversation
 *   pasteSend(jobId, text)       sends the words and the pictures together: resolves {ok, detail}; the pictures are cleared on ok
 *   pasteCount(jobId)            how many wait (so a message of pictures alone can be sent)
 *   pasteChoose(jobId)           opens the file picker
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

function pasteJob(jobId) { return jobId || (typeof TALK !== 'undefined' && TALK.about && TALK.about.id) || ''; }
// the files waiting for this conversation, in the order they were added
function pasteLive(key) { return (PASTE.by[key] || []).slice(); }
function pasteCount(jobId) { return pasteLive(pasteJob(jobId)).length; }
function pasteRepaint() { var host = typeof document !== 'undefined' && document.getElementById && document.getElementById('paste-host'); if (host) { var html = pasteStripHtml(); if (host.innerHTML !== html && host.dataset.html !== html) { host.innerHTML = html; host.dataset.html = html; } } if (typeof talkSendMark === 'function') talkSendMark(); }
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
    else { var n = pasteNext(id, kind); list.push({ id: 'pic' + (++PASTE.n), kind: kind, n: n, file: f, name: String(f.name || ''), size: f.size || 0, url: kind === 'image' ? URL.createObjectURL(f) : '' }); took.push(n); }
  });
  if (why) PASTE.said[id] = why; else delete PASTE.said[id];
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
    var p = list.splice(at, 1)[0], t = typeof document !== 'undefined' && document.getElementById ? document.getElementById('talk-text') : null;
    try { if (p.url) URL.revokeObjectURL(p.url); } catch (e) { /* gone already */ }
    if (t && t.focus) t.focus({ preventScroll: true });
  }
  delete PASTE.said[key]; pasteRepaint();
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
async function pasteSend(jobId, text, opts) {
  var key = pasteJob(jobId), list = pasteLive(key);
  if (!list.length) return { ok: false, detail: 'There is no file here.' };
  // what the agent gets: the marks of the row, in its order, then the words (the person's own words are never touched)
  var said = String(text || '').trim(), marks = list.map(function(p) { return pasteMark(p.kind, p.n); }).join(' ');
  text = marks + (said ? '\n' + said : '');
  var out;
  try { out = await homePost('/sessions/' + encodeURIComponent(key) + '/picture', { text: text || '', numbers: list.map(function(p) { return p.n; }), kinds: list.map(function(p) { return p.kind; }), names: list.map(function(p) { return p.name || ''; }), pictures: await Promise.all(list.map(function(p) { return pasteReadOne(p.file); })), allow_keys: !!(opts && opts.allowKeys) }); }
  catch (e) { out = { ok: false, detail: (e && e.message) || 'A file could not be read.' }; }
  if (out && out.ok) { ['image', 'document'].forEach(function(k) { var ns = list.filter(function(p) { return p.kind === k; }).map(function(p) { return p.n; }); if (ns.length) pasteTop(key, Math.max.apply(null, ns), k); }); pasteClear(key); }
  return out || { ok: false, detail: 'It was not delivered.' };
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('[data-paste-remove]'); if (b) pasteRemove(b.dataset.pasteRemove, b.dataset.pasteJob);
    var o = e.target.closest && e.target.closest('[data-paste-open]');
    if (o) { var p = (PASTE.by[o.dataset.pasteJob] || []).find(function(x) { return x.id === o.dataset.pasteOpen; }); if (p) pasteOpen(o.dataset.pasteJob, p.kind, p.n, o); }
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { PASTE, pasteKindOf, pasteRemove, pasteStripHtml, pasteTake, pasteSend, pasteCount, pasteChoose, pasteAdd, pasteClear };
