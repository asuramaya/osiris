/* What stands under a story (story.js): "Reopen" for a finished work item, and the technical details, folded and read only when
 * they are opened (GET /objects/{id}): every property with its value, where it comes from, how it is known, how sure and when.
 *
 * What a thing is linked with can be read whole: "Show all" under a group (GET /story/links, the newest 500 and how many there are). A
 * decision, a work item, a commit and a mail have "Linked with" folded here, read when it is opened.
 *
 * storyReopen(d), storyAllOf(group, id) and storyFoot(d) give the HTML; the page is drawn again when more of a story is known, so what is open and what
 * was said is kept here for the story that is shown. */
const FOOT = { ref: '', open: false, html: '', linksOpen: false, links: '', said: '', bad: false, busy: false };

function footFor(d) { if (FOOT.ref !== d.ref) Object.assign(FOOT, { ref: d.ref, open: false, html: '', linksOpen: false, links: '', said: '', bad: false, busy: false }); return FOOT; }
function storyReopen(d) {
  var f = footFor(d), shut = d.kind === 'work item' && !!d.id && !!d.state && d.state !== 'open';
  if (!shut && !f.said) return '';
  return '<div class="sty-reopen">' + (shut ? '<button type="button" class="sty-back" data-story-reopen="' + storyEsc(d.id) + '"' + (f.busy ? ' disabled' : '') + '>' + (f.busy ? 'Reopening…' : 'Reopen') + '</button>' : '') +
    (f.said ? '<p class="sty-none" role="' + (f.bad ? 'alert' : 'status') + '">' + storyEsc(f.said) + '</p>' : '') + '</div>';
}
function storyFoot(d) {
  if (!d.id) return ''; var f = footFor(d);
  return (d.thing ? '' : '<details class="sty-tech" data-story-linked="' + storyEsc(d.id) + '"' + (f.linksOpen ? ' open' : '') + '><summary>Linked with</summary><div data-story-groups>' + (f.links || '<p class="sty-none" role="status">Reading…</p>') + '</div></details>') +
    '<details class="sty-tech" data-story-tech="' + storyEsc(d.id) + '"' + (f.open ? ' open' : '') + '><summary>Technical details</summary><div data-story-facts>' + (f.html || '<p class="sty-none" role="status">Reading…</p>') + '</div></details>';
}
function footValue(v) {
  var s = v == null ? '' : typeof v === 'string' ? v : JSON.stringify(v), flat = s.replace(/\s+/g, ' ');
  return s.length <= 200 ? '<p class="sty-fv">' + storyEsc(s) + '</p>' : '<details class="sty-long"><summary>' + storyEsc(flat.slice(0, 160)) + '…</summary><p class="sty-fv">' + storyEsc(s) + '</p></details>';
}
function footHtml(o) {
  var ids = [['Name in the records', o.canonical], ['Id', o.id], ['State of the record', o.status], ['Merged into', o.merged_into]].filter(function(r) { return r[1]; });
  var rows = (o.properties || []).map(function(p) {
    var from = p.source_label || p.source_id || '', src = p.source_id && p.source_id !== from ? from + ' (' + p.source_id + ')' : from;
    var how = [src, p.how, p.confidence == null ? '' : Math.round(p.confidence * 100) + '% sure', p.observed ? storyWhen(p.observed) : '', p.agreement === 'contradicting' ? 'the sources do not agree' : ''].filter(Boolean).join(' · ');
    return '<div><dt>' + storyEsc(p.name) + '</dt><dd>' + footValue(p.value) + '<small>' + storyEsc(how) + '</small></dd></div>';
  }).join('');
  return '<dl class="sty-facts">' + ids.map(function(r) { return '<div><dt>' + r[0] + '</dt><dd><p class="sty-fv">' + storyEsc(r[1]) + '</p></dd></div>'; }).join('') + rows + '</dl>' + (rows ? '' : '<p class="sty-none">Nothing else is recorded.</p>');
}
async function footRead(el) {
  var ref = FOOT.ref, html;
  try { html = footHtml(await netJson('/objects/' + encodeURIComponent(el.dataset.storyTech))); if (FOOT.ref === ref) FOOT.html = html; }
  catch (e) { html = '<p class="sty-none" role="alert">The details could not be read just now. Close and open this to try again.</p>'; }
  var box = FOOT.ref === ref && document.querySelector('#story-page [data-story-facts]'); if (box) box.innerHTML = html;
}
// ── What it is linked with ─────────────────────────────────────────────────
function storyAllOf(g, id) {
  return g.n > (g.examples || []).length ? '<button type="button" class="sty-all" data-story-every="' + storyEsc(id) + '" data-type="' + storyEsc(g.type) + '" data-dir="' + storyEsc(g.direction) + '">Show all ' + Number(g.n).toLocaleString() + '</button>' : '';
}
function footLinksHtml(got, id) {
  return got.links.map(function(g) { return storyGroup(g, id); }).join('') || '<p class="sty-none">Nothing is recorded as linked with this.</p>';
}
async function footLinks(el) {
  var ref = FOOT.ref, html, id = el.dataset.storyLinked;
  try { html = footLinksHtml(await netJson('/story/links?id=' + encodeURIComponent(id)), id); if (FOOT.ref === ref) FOOT.links = html; }
  catch (e) { html = '<p class="sty-none" role="alert">This could not be read just now. Close and open it to try again.</p>'; }
  var box = FOOT.ref === ref && document.querySelector('#story-page [data-story-groups]'); if (box) box.innerHTML = html;
}
async function footEvery(b) {
  var group = b.closest('.sty-group'), old = group.querySelector('[role=alert]'); if (b.disabled) return; if (old) old.remove();
  var words = b.textContent; b.disabled = true; b.textContent = 'Reading…';
  try {
    var got = await netJson('/story/links?id=' + encodeURIComponent(b.dataset.storyEvery) + '&type=' + encodeURIComponent(b.dataset.type) + '&dir=' + b.dataset.dir), box = group.querySelector('.sty-ex'), held = b === document.activeElement || document.activeElement === document.body;
    box.innerHTML = (got.n > got.examples.length ? '<p class="sty-none">There are ' + Number(got.n).toLocaleString() + '. These are the newest ' + got.examples.length + '.</p>' : '') + got.examples.map(storyLink).join('');
    b.remove(); if (held && box.querySelector('[data-story]')) box.querySelector('[data-story]').focus({ preventScroll: true });
    var all = group.closest('[data-story-groups]'); if (all && all.isConnected) FOOT.links = all.innerHTML;   // stays when the page is drawn again
  } catch (e) { b.disabled = false; b.textContent = words; b.insertAdjacentHTML('afterend', '<p class="sty-none" role="alert">They could not be read just now.</p>'); }
}
async function footReopen(b) {
  var ref = FOOT.ref, id = b.dataset.storyReopen, why = ''; if (FOOT.busy) return;
  FOOT.busy = true; b.disabled = true; b.textContent = 'Reopening…';
  try {
    var out = await homePost('/work/act', { ids: [id], act: 'reopen' });
    if (!out || (out.done || []).indexOf(id) < 0) why = ((out && out.failed || [])[0] || {}).why || out && out.detail || 'It could not be reopened.';
  } catch (e) { why = 'The console could not be reached. It was not reopened.'; }
  if (FOOT.ref !== ref) return;   // another story is shown by now
  Object.assign(FOOT, { busy: false, said: why || 'It is open again.', bad: !!why, html: '', open: false, links: '', linksOpen: false });
  if (typeof heldForget === 'function') heldForget('/story?ref=');   // not shown as finished from before
  if (STORY.ref && STORY.data && STORY.data.ref === ref) storyOpen(STORY.ref);
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', function(e) { var b = e.target.closest && e.target.closest('[data-story-reopen]'); if (b) footReopen(b); b = e.target.closest && e.target.closest('[data-story-every]'); if (b) footEvery(b); });
  document.addEventListener('toggle', function(e) {   // does not travel up, so it is heard on the way down
    var el = e.target; if (!el.matches || !el.isConnected) return;
    if (el.matches('[data-story-linked]')) { FOOT.linksOpen = el.open; if (el.open && !FOOT.links) footLinks(el); }
    if (!el.matches('[data-story-tech]')) return;
    FOOT.open = el.open; if (el.open && !FOOT.html) footRead(el);
  }, true);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { FOOT, storyReopen, storyFoot, storyAllOf, footHtml };
