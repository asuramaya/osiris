/* Global, under what waits for you: what finished or failed since the person last looked, one line each.
 *
 * Nothing here is guessed from words. A line says Failed only for a failure the console lists as one (a service whose last
 * run failed), and Done only for an agent whose own state is finished. Lines are the shared kind (lines.css): a line that
 * opens to the whole report, and a word before it. "Last looked" is kept in this browser only. */
const GL_KEY = 'osiris.global.looked';

function glEsc(s) { return typeof homeText === 'function' ? homeText(s) : String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
function glLooked() { try { return Number(localStorage.getItem(GL_KEY)) || 0; } catch (e) { return 0; } }
function glLook(at) { try { localStorage.setItem(GL_KEY, String(at || Date.now())); } catch (e) { /* not kept */ } }
function glFailed(needs) { return (needs || []).filter(function(n) { return n && n.source === 'failure'; }); }
// Finished agents whose report is newer than the last look, the newest first. A page never looked at before shows none: it has no "since".
function glFinished(sessions, looked) {
  if (!looked) return [];
  return (sessions || []).filter(function(s) { return s && s.state === 'finished' && s.at && Date.parse(s.at) > looked; })
    .sort(function(a, b) { return Date.parse(b.at) - Date.parse(a.at); });
}
function glFailLine(n) {
  var body = String(n.text || '').trim(), cmd = n.command ? '<p class="home-quiet">To see why: <code>' + glEsc(n.command) + '</code></p>' : '';
  return '<details class="rm-line gl-line"><summary><span class="rm-word fail">Failed</span><span class="rm-t">' + glEsc(n.title || n.label || 'Something failed') + '</span></summary><div class="rm-body">' + (body ? '<p>' + glEsc(body) + '</p>' : '') + cmd + '</div></details>';
}
function glDoneLine(s, now) {
  var whole = String(s.whole || s.line || ''), ago = typeof homeAgo === 'function' ? homeAgo(s.at, now) : '';
  return '<details class="rm-line gl-line"><summary><span class="rm-word done">Done</span><b class="gl-who">' + glEsc(s.name || '') + '</b><span class="rm-t">' + glEsc(s.line || 'Finished') + '</span><span class="rm-m">' + glEsc([s.project, ago].filter(Boolean).join(' · ')) + '</span></summary><div class="rm-body">' +
    (whole && whole !== s.line ? '<p>' + glEsc(whole) + '</p>' : '') + '<button type="button" class="ov-word" data-ov="conversation" data-id="' + glEsc(s.id || '') + '">Open conversation</button></div></details>';
}
// The block under the questions: failed first (they are still so), then finished since the last look. '' when there is nothing to say.
function glHtml(needs, sessions, looked, now) {
  var fails = glFailed(needs), done = glFinished(sessions, looked);
  if (!fails.length && !done.length) return '';
  return '<div class="gl" id="gl"><p class="gl-head">' + (looked && typeof homeAgo === 'function' ? 'Since you last looked, ' + glEsc(homeAgo(new Date(looked).toISOString(), now)) : 'Failed') + '</p>' +
    fails.map(glFailLine).join('') + done.map(function(s) { return glDoneLine(s, now); }).join('') +
    '</div>';
}
if (typeof module !== 'undefined' && module.exports) module.exports = { glFailed, glFinished, glHtml, glFailLine, glDoneLine, glLooked, glLook };
