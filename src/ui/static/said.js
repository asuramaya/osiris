/* What agents say to each other, and what an agent hands over, in a conversation (src/orchestrator/said_between.py says
 * which items these are). A message between agents is one line with its title, and opens to the whole text; it never goes
 * into the count of steps. Pictures and videos an agent sent stand open in the chat with its words about them. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
}
function saidWhen(iso) {
  var d = new Date(iso); if (isNaN(d)) return '';
  return '<time class="said-when" title="' + homeText(d.toLocaleString()) + '">' + homeText(d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })) + '</time>';
}
// The text of an agent is Markdown, as its answers are; without the reader it is plain.
function saidWords(text) { return typeof talkMarkdown === 'function' ? talkMarkdown(text) : '<div class="talk-plain">' + homeText(text) + '</div>'; }
function saidFailed(it) { var t = it.tool || {}; return t.ok === false || !!(t.view || {}).refused; }
// '' for an item that is drawn elsewhere
function saidHtml(it) { return it.kind === 'peer' || it.kind === 'sent' ? saidLineHtml(it) : it.kind === 'files' ? saidFilesHtml(it) : ''; }
function saidLineHtml(it) {
  var out = it.kind === 'sent', view = (it.tool || {}).view || {}, failed = out && saidFailed(it), id = homeText(it.id), text = it.text || '';
  var title = it.title || text.split('\n')[0] || ((it.images || []).length ? 'A picture' : '');
  var who = out ? '<span class="said-to">to ' + homeText(it.to || view.sent_to || 'an agent') + '</span>'
    : '<span class="said-who">' + homeText(it.from || 'An agent') + '</span> <span class="said-to">' + (it.helper ? 'helper' : 'agent') + '</span>';
  var line = who + ' <span class="said-title">' + homeText(title) + '</span>' + (failed ? ' <span class="talk-step-state failed">not sent</span>' : '') + ' ' + saidWhen(it.at);
  var why = failed && view.output ? '<p class="st-quiet">' + homeText(view.output) + '</p>' : '';
  var pics = typeof talkImagesHtml === 'function' ? talkImagesHtml(it.images) : '';
  if (text.trim() === title && !pics && !why) return '<div class="said" data-item="' + id + '"><div class="said-line">' + line + '</div></div>';   // the title is all of it
  return '<details class="said" data-key="m' + id + '" data-item="' + id + '"><summary class="said-line">' + line + '</summary><div class="said-body talk-turn agent">' + why + saidWords(text) + pics + '</div></details>';
}
// ── Files an agent sent ─────────────────────────────────────────────────────
function saidUrl(ref) { return '/sessions/' + encodeURIComponent(TALK.job) + '/sent?ref=' + encodeURIComponent(ref) + (typeof talkHelper === 'function' ? talkHelper('&') : ''); }
function saidSize(n) { return typeof n !== 'number' ? '' : n < 1e6 ? Math.max(1, Math.round(n / 1000)) + ' KB' : (n < 1e7 ? (n / 1e6).toFixed(1) : Math.round(n / 1e6)) + ' MB'; }
function saidLinkHtml(f, size, why) {
  return '<span class="said-file"><a href="#" class="talk-path" data-talk-path="' + homeText(f.path) + '">' + homeText(f.name) + '</a>' + (size ? ' <span class="said-size">' + size + '</span>' : '') + (why ? ' <span class="said-size">' + homeText(why) + '</span>' : '') + '</span>';
}
// No words like "5 minutes ago" in here: they would draw it again every minute, and a playing video would begin anew.
function saidFilesHtml(it) {
  var t = it.tool || {}, sizes = (t.view || {}).sizes || {}, here = t.ok === true && typeof TALK !== 'undefined' && !!TALK.job, pics = [], vids = [], files = [];
  (it.files || []).forEach(function(f) {
    var s = sizes[f.path] || {}, size = saidSize(s.size), name = homeText(f.name);
    if (f.why) files.push('<span class="said-file">' + name + ' <span class="said-size">Not shown. ' + homeText(f.why) + '</span></span>');
    else if (!here || f.kind === 'file') files.push(saidLinkHtml(f, size));
    else {
      var u = homeText(saidUrl(f.ref)), shape = s.width > 0 && s.height > 0 ? ' width="' + Number(s.width) + '" height="' + Number(s.height) + '"' : '';
      if (f.kind === 'picture') pics.push('<button type="button" class="talk-img said-pic" data-talk-img="' + u + '" data-said-path="' + homeText(f.path) + '" aria-label="Enlarge ' + name + '"><img src="' + u + '" alt="' + name + '" loading="lazy"' + shape + '></button>');
      else vids.push('<figure class="said-vid" data-said-path="' + homeText(f.path) + '"><video controls playsinline preload="none" src="' + u + '" aria-label="' + name + '"></video><figcaption>' + name + (size ? ' <span class="said-size">' + size + '</span>' : '') + '</figcaption></figure>');
    }
  });
  var state = saidFailed(it) ? ' <span class="talk-step-state failed">not sent</span>' : t.ok == null ? ' <span class="talk-step-state running">sending…</span>' : '';
  return '<article class="said-sent talk-turn agent" data-item="' + homeText(it.id) + '"><div class="said-line"><span class="said-to">sent you ' + ((it.files || []).length === 1 ? 'a file' : (it.files || []).length + ' files') + '</span>' + state + ' ' + saidWhen(it.at) + '</div>' +
    (it.text ? saidWords(it.text) : '') + (pics.length ? '<div class="said-pics">' + pics.join('') + '</div>' : '') + (vids.length ? '<div class="said-vids">' + vids.join('') + '</div>' : '') + (files.length ? '<div class="said-files">' + files.join('') + '</div>' : '') + '</article>';
}
// A video asks for nothing until it comes near the view; then only for its beginning, so its first frame shows. The rest
// comes when play is pressed.
function saidWatch(root) {
  var vids = root && root.querySelectorAll ? root.querySelectorAll('video[preload="none"]') : []; if (!vids.length) return;
  if (typeof IntersectionObserver !== 'function') return;
  var io = saidWatch.io = saidWatch.io || new IntersectionObserver(function(seen) {
    seen.forEach(function(e) { if (e.isIntersecting) { saidWatch.io.unobserve(e.target); e.target.preload = 'metadata'; } });
  }, { rootMargin: '200px 0px' });
  Array.prototype.forEach.call(vids, function(v) { io.observe(v); });
}
if (typeof document !== 'undefined') {
  // one that cannot be shown (moved since, or a kind this browser does not play) becomes its name, which opens in the middle
  document.addEventListener('error', function(e) {
    var el = e.target, box = el && el.closest && (el.tagName === 'IMG' || el.tagName === 'VIDEO') ? el.closest('[data-said-path]') : null; if (!box) return;
    var path = box.dataset.saidPath, tmp = document.createElement('template');
    tmp.innerHTML = saidLinkHtml({ path: path, name: path.split('/').pop() }, '', el.tagName === 'VIDEO' ? 'This video cannot be played here.' : 'This picture cannot be shown.');
    box.replaceWith(tmp.content);
  }, true);
  // a video that lies on its side gets a frame that does too
  document.addEventListener('loadedmetadata', function(e) { var v = e.target; if (v.closest && v.closest('.said-vid') && v.videoWidth > v.videoHeight) v.style.aspectRatio = v.videoWidth + ' / ' + v.videoHeight; }, true);
  // one video plays at a time
  document.addEventListener('play', function(e) {
    if (e.target.closest && e.target.closest('.said-vid')) document.querySelectorAll('.said-vid video').forEach(function(v) { if (v !== e.target) v.pause(); });
  }, true);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { saidHtml, saidSize };
