// Reading back in a long conversation. Four of five lines of a working agent are steps, and steps fold into one row: a
// page of them is a few hundred pixels, so whoever scrolls up stood at "Loading earlier" again and again. While
// somebody reads upwards the page before the first one is therefore already here, in memory, and is drawn at once when
// the top comes near; then the next one is asked for. At the end of a conversation nothing is read ahead.
const BACK = { key: '', page: null };
const BACK_LINES = 120;
function backKey(job, before) { return [TALK.turn, job, TALK.sub ? TALK.sub.id : '', before].join('/'); }
// How near the top may come before earlier messages are drawn: three screens for a reader on the way up.
function backNear(box) { return Math.max(600, box.clientHeight * (TALK.follow ? 1 : 3)); }
// The page before `before`: the one in hand, or read now. A page that could not be read is asked for again.
function backRead(job, before) {
  var key = backKey(job, before), page = BACK.key === key ? BACK.page : null;
  BACK.key = ''; BACK.page = null;
  return page || talkRead(job, before, TALK.follow ? 60 : BACK_LINES);
}
function backAhead() {
  if (TALK.follow || !TALK.older || !TALK.job) return;
  var key = backKey(TALK.job, TALK.older); if (BACK.key === key) return;
  var page = talkRead(TALK.job, TALK.older, BACK_LINES);
  BACK.key = key; BACK.page = page;
  page.catch(function() { if (BACK.page === page) { BACK.key = ''; BACK.page = null; } });
}
// The first child of the chat that reaches below `line`. The children stand one under the other, so it is found by
// halving and not by walking them all. A hidden one stands nowhere and tells nothing: the next one is asked.
function backFirst(box, line) {
  var c = box.children, a = 0, b = c.length;
  while (a < b) {
    var m = (a + b) >> 1, k = m; while (k < b && !c[k].getClientRects().length) k++;
    if (k === b || c[k].getBoundingClientRect().bottom > line) b = m; else a = k + 1;
  }
  return a;
}
