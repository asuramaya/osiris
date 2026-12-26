/* Lists that read further by themselves. A list that is cut puts a line at its end with data-auto-more; when that line comes into
 * view it is pressed once for the reader, so what comes next is read in as the list is scrolled: no "more" buttons, no pages.
 * The place in the list is kept because the new entries come after the ones in view. */
const LINES = { io: null, seen: typeof WeakSet !== 'undefined' ? new WeakSet() : null, soon: 0 };
function linesWatch(el) {
  if (!LINES.io || LINES.seen.has(el)) return;
  LINES.seen.add(el); LINES.io.observe(el);
}
function linesScan(root) { (root || document).querySelectorAll('[data-auto-more]').forEach(linesWatch); }
function linesStart() {
  if (typeof IntersectionObserver === 'undefined' || typeof MutationObserver === 'undefined' || LINES.io) return;
  LINES.io = new IntersectionObserver(function(hits) {
    hits.forEach(function(h) {
      if (!h.isIntersecting) return;
      LINES.io.unobserve(h.target);
      if (!h.target.disabled && h.target.isConnected) h.target.click();
    });
  }, { rootMargin: '160px' });
  new MutationObserver(function() { if (LINES.soon) return; LINES.soon = requestAnimationFrame(function() { LINES.soon = 0; linesScan(); }); }).observe(document.body, { childList: true, subtree: true });
  linesScan();
}
if (typeof document !== 'undefined' && document.body) linesStart();
else if (typeof document !== 'undefined') document.addEventListener('DOMContentLoaded', linesStart);
if (typeof module !== 'undefined' && module.exports) module.exports = { LINES, linesScan };
