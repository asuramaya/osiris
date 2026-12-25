/* Pictures in the message box: a picture is pasted, dropped or picked, shown small with a way to take it out, and goes with
 * the message to a running session. The console saves it in the session's own folder and puts its path in the message
 * (POST /sessions/<job>/picture; the rules are in orchestrator/pasted.py).
 * Each picture has a number and stands in the words as {image 3}, where the caret was: it goes with the message as long as
 * those words are in it, so deleting them takes it out and Ctrl+Z brings it back. Numbers go on through a conversation, so
 * "image 3" is one picture for you and the agent alike.
 *
 * This file is the whole of it, so the message box only has to call it in three places:
 *   pasteStripHtml(jobId)        html for the strip above the text field: a refusal in words, and the pictures with a button each
 *   pasteTake(event[, jobId])    for a paste, a drop or a file input's change: takes the pictures in it, true when the event held
 *                                files (it has then said yes or no itself); jobId defaults to the open conversation
 *   pasteSend(jobId, text)       sends the words and the pictures together: resolves {ok, detail}; the pictures are cleared on ok
 *   pasteCount(jobId)            how many wait (so a message of pictures alone can be sent)
 *   pasteChoose(jobId)           opens the file picker
 * The strip is drawn again in its own place (#paste-host), never the box, so typing and undo are left alone. */
const PASTE = { caret: null, by: {}, said: {}, kinds: ['image/png', 'image/jpeg', 'image/gif', 'image/webp'], max: 8 * 1024 * 1024, most: 10, n: 0 };

function pasteJob(jobId) { return jobId || (typeof TALK !== 'undefined' && TALK.about && TALK.about.id) || ''; }
// the words being written to this agent, or null where there is no message box
function pasteBox(key) { return typeof document !== 'undefined' && document.getElementById && key === pasteJob() ? document.getElementById('talk-text') : null; }
function pasteWords(key) {
  var t = pasteBox(key); if (t) return t.value;
  return typeof TALK !== 'undefined' ? TALK.drafts[key] || '' : null;
}
function pasteMark(n) { return '{image ' + n + '}'; }
// the pictures the words still name, in the order they are named
function pasteLive(key) {
  var list = PASTE.by[key] || [], words = pasteWords(key); if (words === null) return list;
  return list.filter(function(p) { return words.indexOf(pasteMark(p.n)) >= 0; }).sort(function(a, b) { return words.indexOf(pasteMark(a.n)) - words.indexOf(pasteMark(b.n)); });
}
function pasteCount(jobId) { return pasteLive(pasteJob(jobId)).length; }
function pasteRepaint() { var host = typeof document !== 'undefined' && document.getElementById && document.getElementById('paste-host'); if (host) { var html = pasteStripHtml(); if (host.innerHTML !== html && host.dataset.html !== html) { host.innerHTML = html; host.dataset.html = html; } } pasteMirror(); if (typeof talkSendMark === 'function') talkSendMark(); }
const PASTE_KEY = 'osiris.pictures';
function pasteTop(key, n) {   // the highest number sent in this conversation, kept in this browser
  var kept = {}; try { kept = JSON.parse(localStorage.getItem(PASTE_KEY)) || {}; } catch (e) { /* none kept */ }
  if (n) { kept[key] = Math.max(n, kept[key] || 0); try { localStorage.setItem(PASTE_KEY, JSON.stringify(kept)); } catch (e) { /* private window */ } }
  return kept[key] || 0;
}
function pasteNext(key) {
  var seen = typeof talkPicsKnown === 'function' && typeof TALK !== 'undefined' && TALK.job === key ? Object.keys(talkPicsKnown(TALK.items)).map(Number) : [];
  return Math.max.apply(null, [0, pasteTop(key)].concat(seen, (PASTE.by[key] || []).map(function(p) { return p.n; }))) + 1;
}
// Puts the numbers into the words where the caret is, with a space on each side where there is none.
function pasteInsert(key, marks) {
  var t = pasteBox(key), words = marks.join(' ');
  if (!t) { if (typeof TALK !== 'undefined') TALK.drafts[key] = ((TALK.drafts[key] || '').replace(/(\S)$/, '$1 ')) + words + ' '; return; }
  var before = t.value.slice(0, t.selectionStart), after = t.value.slice(t.selectionEnd);
  talkType(t, (/\S$/.test(before) ? ' ' : '') + words + (/^\s/.test(after) ? '' : ' '));
}
function pasteAdd(files, jobId) {
  var id = pasteJob(jobId); if (!id) return false;
  var list = PASTE.by[id] = PASTE.by[id] || [], why = '', took = [], have = pasteLive(id).length;
  Array.from(files || []).forEach(function(f) {
    if (PASTE.kinds.indexOf(f.type) < 0) why = 'Only png, jpeg, gif and webp pictures can be sent.';
    else if (f.size > PASTE.max) why = 'A picture is over 8 MB.';
    else if (have + took.length >= PASTE.most) why = 'At most ' + PASTE.most + ' pictures go in one message.';
    else { var n = pasteNext(id); list.push({ id: 'pic' + (++PASTE.n), n: n, file: f, url: URL.createObjectURL(f) }); took.push(pasteMark(n)); }
  });
  if (why) PASTE.said[id] = why; else delete PASTE.said[id];
  if (took.length) pasteInsert(id, took);
  pasteRepaint();
  return took.length > 0;
}
function pasteTake(e, jobId) {
  var files = [];
  if (e && e.clipboardData) files = Array.from(e.clipboardData.files || []).filter(function(f) { return /^image\//.test(f.type); });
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
    input = document.createElement('input'); input.type = 'file'; input.id = 'paste-file'; input.hidden = true; input.multiple = true; input.accept = PASTE.kinds.join(',');
    input.addEventListener('change', function(e) { pasteTake(e, input.dataset.job); });
    document.body.appendChild(input);
  }
  input.dataset.job = pasteJob(jobId); input.click();
}
function pasteRemove(id, jobId) {
  var key = pasteJob(jobId), list = PASTE.by[key] || [], at = list.findIndex(function(p) { return p.id === id; });
  if (at >= 0) {
    var p = list.splice(at, 1)[0], t = pasteBox(key), out = function(w) { return w.split(pasteMark(p.n) + ' ').join('').split(pasteMark(p.n)).join(''); };
    try { URL.revokeObjectURL(p.url); } catch (e) { /* gone already */ }
    if (t) { t.value = out(t.value); t.dispatchEvent(new Event('input', { bubbles: true })); t.focus({ preventScroll: true }); }
    else if (typeof TALK !== 'undefined' && TALK.drafts[key]) TALK.drafts[key] = out(TALK.drafts[key]);
  }
  delete PASTE.said[key]; pasteRepaint();
}
function pasteClear(jobId) {
  var key = pasteJob(jobId); (PASTE.by[key] || []).forEach(function(p) { try { URL.revokeObjectURL(p.url); } catch (e) { /* gone already */ } });
  delete PASTE.by[key]; delete PASTE.said[key];
}
function pasteStripHtml(jobId) {
  var key = pasteJob(jobId), list = pasteLive(key), said = PASTE.said[key];
  if (!list.length && !said) return '';
  return '<div class="paste-strip">' + (said ? '<p class="paste-said" role="alert">' + homeText(said) + '</p>' : '') + (list.length ? '<div class="paste-pics" role="group" aria-label="Pictures to send">' + list.map(function(p) {
    return '<span class="paste-pic"><button type="button" class="paste-open" data-talk-img="' + homeText(p.url) + '" aria-label="Enlarge image ' + p.n + '"><img src="' + homeText(p.url) + '" alt="image ' + p.n + '"><span>image ' + p.n + '</span></button><button type="button" class="paste-x" data-paste-remove="' + homeText(p.id) + '" data-paste-job="' + homeText(key) + '" aria-label="Take image ' + p.n + ' out">×</button></span>';
  }).join('') + '</div>' : '') + '</div>';
}
// ── The words as links ──────────────────────────────────────────────────────
// The box stays one plain textarea holding {image 3}: typing, undo, drafts, paste, the phone's keyboard and a screen reader
// all keep working on the real words. While a picture is named in them, the same words are drawn by a layer behind the box
// (#talk-mirror, same font, padding and width, so every letter lies where the box's own letter would) and the box's own
// letters go transparent: {image 3} is drawn there as the link "Image 3", the caret and the selection stay the box's own.
// With no picture in the words the layer is off and the box is untouched.
function pasteKnown(key, n) { return (PASTE.by[key] || []).find(function(p) { return String(p.n) === String(n); }) || null; }
function pasteLabel(p) { return (/^image\//.test((p.file && p.file.type) || 'image/png') ? 'Image ' : 'Document ') + p.n; }
// where the marks of known pictures stand in the words: [{at, end, n}]
function pasteMarksIn(key, words) {
  var out = [], re = /\{image (\d+)\}/g, m;
  while ((m = re.exec(words))) if (pasteKnown(key, m[1])) out.push({ at: m.index, end: m.index + m[0].length, n: m[1] });
  return out;
}
function pasteMirrorHtml(key, words) {
  var html = '', at = 0;
  pasteMarksIn(key, words).forEach(function(m) {
    html += homeText(words.slice(at, m.at)) + '<span class="talk-mark" data-n="' + m.n + '" data-label="' + homeText(pasteLabel(pasteKnown(key, m.n))) + '">' + homeText(words.slice(m.at, m.end)) + '</span>'; at = m.end;
  });
  return html + homeText(words.slice(at)) + '\u200b';   // the last line of the box has a height of its own
}
function pasteMirror(t) {
  t = t || (typeof document !== 'undefined' && document.getElementById && document.getElementById('talk-text')); if (!t || !t.parentNode || !t.parentNode.querySelector) return;
  var field = t.parentNode, mirror = field.querySelector('.talk-mirror'), key = pasteJob(); if (!mirror) return;
  var on = pasteMarksIn(key, t.value).length > 0;
  field.classList.toggle('has-marks', on);
  if (!on) { mirror.textContent = ''; return; }
  var html = pasteMirrorHtml(key, t.value);
  if (mirror.dataset.html !== html) { mirror.innerHTML = html; mirror.dataset.html = html; }
  mirror.style.paddingRight = (parseFloat(getComputedStyle(t).paddingRight) || 0) + Math.max(0, t.offsetWidth - t.clientWidth) + 'px';
  mirror.scrollTop = t.scrollTop;
}
function pasteOpen(key, n, from) {
  var p = pasteKnown(key, n); if (p && typeof talkLightbox === 'function') talkLightbox(p.url, pasteLabel(p).toLowerCase(), from);
}
// the mark under a point of the screen, or null
function pasteMarkAt(t, x, y) {
  var mirror = t.parentNode && t.parentNode.querySelector && t.parentNode.querySelector('.talk-mirror'); if (!mirror || !t.parentNode.classList.contains('has-marks')) return null;
  var hit = Array.from(mirror.querySelectorAll('.talk-mark')).find(function(el) {
    return Array.from(el.getClientRects()).some(function(r) { return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom; });
  });
  return hit ? hit.dataset.n : null;
}
// Enter on a mark that is selected whole opens it (true), so Enter sends only when it has nothing of this kind to open
function pasteOpenSelected(t) {
  if (!t || t.selectionStart === t.selectionEnd) return false;
  var key = pasteJob(), m = pasteMarksIn(key, t.value).find(function(x) { return x.at === t.selectionStart && x.end === t.selectionEnd; });
  if (!m) return false;
  pasteOpen(key, m.n, t); return true;
}
// the caret never rests inside a mark and a selection takes a mark whole, like one letter
function pasteSnap(t) {
  var key = pasteJob(), s = t.selectionStart, e = t.selectionEnd, ns = s, ne = e, prev = PASTE.caret;
  pasteMarksIn(key, t.value).forEach(function(m) {
    if (s === e) { if (s > m.at && s < m.end) ns = ne = (prev != null && prev <= m.at) ? m.end : m.at; }
    else { if (s > m.at && s < m.end) ns = m.at; if (e > m.at && e < m.end) ne = m.end; }
  });
  if (ns !== s || ne !== e) t.setSelectionRange(ns, ne, t.selectionDirection || 'none');
  PASTE.caret = ns === ne ? ns : null;
}
function pasteReadOne(file) {
  return new Promise(function(done, fail) {
    var r = new FileReader(); r.onload = function() { done(String(r.result).split(',')[1] || ''); }; r.onerror = function() { fail(new Error('A picture could not be read.')); }; r.readAsDataURL(file);
  });
}
// The words and the pictures go together. A failure keeps everything (the words are the caller's, the pictures stay here).
async function pasteSend(jobId, text) {
  var key = pasteJob(jobId), list = pasteLive(key);
  if (!list.length) return { ok: false, detail: 'There is no picture here.' };
  var out;
  try { out = await homePost('/sessions/' + encodeURIComponent(key) + '/picture', { text: text || '', numbers: list.map(function(p) { return p.n; }), pictures: await Promise.all(list.map(function(p) { return pasteReadOne(p.file); })) }); }
  catch (e) { out = { ok: false, detail: (e && e.message) || 'A picture could not be read.' }; }
  if (out && out.ok) { pasteTop(key, Math.max.apply(null, list.map(function(p) { return p.n; }))); pasteClear(key); }
  return out || { ok: false, detail: 'It was not delivered.' };
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('[data-paste-remove]'); if (b) pasteRemove(b.dataset.pasteRemove, b.dataset.pasteJob);
  });
  document.addEventListener('input', function(e) { if (e.target.id === 'talk-text' && (PASTE.by[pasteJob()] || []).length) pasteRepaint(); });
  document.addEventListener('input', function(e) { if (e.target.id === 'talk-text') pasteMirror(e.target); });
  document.addEventListener('scroll', function(e) { if (e.target && e.target.id === 'talk-text') pasteMirror(e.target); }, true);
  if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('resize', function() { pasteMirror(); });
  // a click or a tap on "Image 3" opens it where it is; a drag over it is a selection and opens nothing
  document.addEventListener('click', function(e) {
    var t = e.target; if (!t || t.id !== 'talk-text' || t.selectionStart !== t.selectionEnd) return;
    var n = pasteMarkAt(t, e.clientX, e.clientY); if (n) { var m = pasteMarksIn(pasteJob(), t.value).find(function(x) { return String(x.n) === String(n); }); if (m) t.setSelectionRange(m.end, m.end); pasteOpen(pasteJob(), n, t); }
  });
  document.addEventListener('mousemove', function(e) { var t = e.target; if (t && t.id === 'talk-text') t.style.cursor = pasteMarkAt(t, e.clientX, e.clientY) ? 'pointer' : ''; });
  document.addEventListener('selectionchange', function() { var t = document.activeElement; if (t && t.id === 'talk-text') pasteSnap(t); });
  // {image 3} goes in one press of Backspace or Delete, like one letter
  document.addEventListener('keydown', function(e) {
    var t = e.target; if (t.id !== 'talk-text' || (e.key !== 'Backspace' && e.key !== 'Delete') || t.readOnly || t.selectionStart !== t.selectionEnd) return;
    var at = t.selectionStart, m = e.key === 'Backspace' ? /\{image \d+\}$/.exec(t.value.slice(0, at)) : /^\{image \d+\}/.exec(t.value.slice(at));
    if (m) { if (e.key === 'Backspace') t.setSelectionRange(at - m[0].length, at); else t.setSelectionRange(at, at + m[0].length); }
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { PASTE, pasteMirrorHtml, pasteMirror, pasteMarksIn, pasteSnap, pasteOpenSelected, pasteMarkAt, pasteStripHtml, pasteTake, pasteSend, pasteCount, pasteChoose, pasteAdd, pasteClear };
