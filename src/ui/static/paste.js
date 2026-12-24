/* Pictures in the message box: a picture is pasted, dropped or picked, shown small with a way to take it out, and goes with
 * the message to a running session. The console saves it in the session's own folder and puts its path in the message
 * (POST /sessions/<job>/picture; the rules are in orchestrator/pasted.py).
 *
 * This file is the whole of it, so the message box only has to call it in three places:
 *   pasteStripHtml(jobId)        html for the strip above the text field: a refusal in words, and the pictures with a button each
 *   pasteTake(event[, jobId])    for a paste, a drop or a file input's change: takes the pictures in it, true when the event held
 *                                files (it has then said yes or no itself); jobId defaults to the open conversation
 *   pasteSend(jobId, text)       sends the words and the pictures together: resolves {ok, detail}; the pictures are cleared on ok
 *   pasteCount(jobId)            how many wait (so a message of pictures alone can be sent)
 *   pasteChoose(jobId)           opens the file picker
 * The strip repaints through talkPaintBox() when that exists. */
const PASTE = { by: {}, said: {}, kinds: ['image/png', 'image/jpeg', 'image/gif', 'image/webp'], max: 8 * 1024 * 1024, most: 10, n: 0 };

function pasteJob(jobId) { return jobId || (typeof TALK !== 'undefined' && TALK.about && TALK.about.id) || ''; }
function pasteCount(jobId) { return (PASTE.by[pasteJob(jobId)] || []).length; }
function pasteRepaint() { if (typeof talkPaintBox === 'function') talkPaintBox(true); }
function pasteAdd(files, jobId) {
  var id = pasteJob(jobId); if (!id) return false;
  var list = PASTE.by[id] = PASTE.by[id] || [], why = '', took = 0;
  Array.from(files || []).forEach(function(f) {
    if (PASTE.kinds.indexOf(f.type) < 0) why = 'Only png, jpeg, gif and webp pictures can be sent.';
    else if (f.size > PASTE.max) why = 'A picture is over 8 MB.';
    else if (list.length >= PASTE.most) why = 'At most ' + PASTE.most + ' pictures go in one message.';
    else { list.push({ id: 'pic' + (++PASTE.n), file: f, url: URL.createObjectURL(f) }); took++; }
  });
  if (why) PASTE.said[id] = why; else delete PASTE.said[id];
  pasteRepaint();
  return took > 0;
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
  if (at >= 0) { try { URL.revokeObjectURL(list[at].url); } catch (e) { /* gone already */ } list.splice(at, 1); }
  delete PASTE.said[key]; pasteRepaint();
}
function pasteClear(jobId) {
  var key = pasteJob(jobId); (PASTE.by[key] || []).forEach(function(p) { try { URL.revokeObjectURL(p.url); } catch (e) { /* gone already */ } });
  delete PASTE.by[key]; delete PASTE.said[key];
}
function pasteStripHtml(jobId) {
  var key = pasteJob(jobId), list = PASTE.by[key] || [], said = PASTE.said[key];
  if (!list.length && !said) return '';
  return '<div class="paste-strip">' + (said ? '<p class="paste-said" role="alert">' + homeText(said) + '</p>' : '') + (list.length ? '<div class="paste-pics" role="group" aria-label="Pictures to send">' + list.map(function(p) {
    return '<span class="paste-pic"><img src="' + homeText(p.url) + '" alt="A picture to send"><button type="button" data-paste-remove="' + homeText(p.id) + '" data-paste-job="' + homeText(key) + '" aria-label="Take this picture out">×</button></span>';
  }).join('') + '</div>' : '') + '</div>';
}
function pasteReadOne(file) {
  return new Promise(function(done, fail) {
    var r = new FileReader(); r.onload = function() { done(String(r.result).split(',')[1] || ''); }; r.onerror = function() { fail(new Error('A picture could not be read.')); }; r.readAsDataURL(file);
  });
}
// The words and the pictures go together. A failure keeps everything (the words are the caller's, the pictures stay here).
async function pasteSend(jobId, text) {
  var key = pasteJob(jobId), list = PASTE.by[key] || [];
  if (!list.length) return { ok: false, detail: 'There is no picture here.' };
  var out;
  try { out = await homePost('/sessions/' + encodeURIComponent(key) + '/picture', { text: text || '', pictures: await Promise.all(list.map(function(p) { return pasteReadOne(p.file); })) }); }
  catch (e) { out = { ok: false, detail: (e && e.message) || 'A picture could not be read.' }; }
  if (out && out.ok) pasteClear(key);
  return out || { ok: false, detail: 'It was not delivered.' };
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) {
    var b = e.target.closest && e.target.closest('[data-paste-remove]'); if (b) pasteRemove(b.dataset.pasteRemove, b.dataset.pasteJob);
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { PASTE, pasteStripHtml, pasteTake, pasteSend, pasteCount, pasteChoose, pasteAdd, pasteClear };
