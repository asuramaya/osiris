/* Names in the chat that lead to their story. Where an agent's words name a decision, a work item, a commit or a mail
 * (its address, the first letters of an id, a commit hash, a mail by its number), a press opens the story of it beside the
 * chat (story.js). Only a name the server knows becomes a link: every name of the lines drawn is asked for in ONE read
 * (POST /story/known, after the drawing, never one by one), and what it says is kept, so a name is asked for once. Nothing
 * is linked inside code or inside another link. A quiet look: the words stay as they are, with a dotted line under them. */
const SN = { known: {}, want: {}, timer: 0, version: 0, asked: 0 };
const SN_NAME = /\b((?:decision|thread|commit):[0-9a-f]{6,12})\b|\b(?:mail|message|DM)\s*#?(\d{3,7})\b|\b((?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,12})\b/gi;
function snLink(html) {
  var skip = 0;
  return String(html).split(/(<[^>]*>)/).map(function(part) {
    if (part.charAt(0) === '<') {
      var t = /^<(\/?)(a|pre|code|button)\b/i.exec(part); if (t) skip += t[1] ? -1 : 1; if (skip < 0) skip = 0;
      return part;
    }
    if (skip || part.length < 7) return part;
    return part.replace(SN_NAME, function(all, full, mail, hex) {
      var key = String(full || mail || hex).toLowerCase(), ref = SN.known[key];
      if (ref) return '<a href="#" class="sty-ref" data-story="' + ref + '">' + all + '</a>';
      if (ref === undefined) { SN.want[key] = 1; snSoon(); }
      return all;
    });
  }).join('');
}
function snSoon() { if (!SN.timer && typeof setTimeout === 'function') SN.timer = setTimeout(snAsk, 80); }
async function snAsk() {
  SN.timer = 0;
  var names = Object.keys(SN.want).filter(function(k) { return SN.known[k] === undefined; }).slice(0, 300); SN.want = {};
  if (!names.length) return;
  names.forEach(function(k) { SN.known[k] = ''; });   // asked once, whatever comes back
  var got = {};
  try {
    var res = await fetch('/story/known', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ names: names }) });
    if (res.ok) got = (await res.json()).known || {};
  } catch (e) { /* the names stay plain */ }
  var found = 0; Object.keys(got).forEach(function(k) { if (got[k] && typeof got[k] === 'string') { SN.known[k] = got[k]; found++; } });
  SN.asked++;
  if (found) {
    SN.version++;
    if (typeof talkPaint === 'function' && typeof TALK !== 'undefined' && TALK.job) talkPaint();
    if (typeof mailPaint === 'function' && typeof MAIL !== 'undefined' && MAIL.open) mailPaint(true);   // the mails of the Messages view too: what others wrote, never the person's own words
  }
}
if (typeof module !== 'undefined' && module.exports) module.exports = { SN, snLink, snAsk };
