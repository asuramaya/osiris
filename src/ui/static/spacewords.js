// The words on the map's big-hub captions, in plain language. A caption that would have to
// show an internal name ("analyst:operator", a canonical id) is left out instead.
const OPERATOR = /(^|:)operator$/i;
const INTERNAL = /^[a-z][a-z0-9_-]*:[^\s]+$/i;

// type: the edge type (acts_for, authored_by). who: the label of the hub object. n: how many.
// Returns the caption, or null to show none.
export function hubCaption(type, who, n) {
  const name = String(who || '').trim();
  const count = Number(n).toLocaleString('en-US');
  if (!name || !Number.isFinite(Number(n))) return null;
  const you = OPERATOR.test(name);
  if (!you && INTERNAL.test(name)) return null;
  if (type === 'acts_for') return count + ' agents worked for ' + (you ? 'you' : name);
  if (type === 'authored_by') return count + ' commits by ' + (you ? 'you' : name);
  return null;
}

// Where a caption goes: at its object, below any caption already there, and never under the period
// bar. Once the bar is in the way it steps upwards only, so dodging a caption cannot push it back
// under the bar. Boxes are [left, top, right, bottom]; a caption's box starts 7 px above its y.
export function captionY(x, y, w, h, taken, bar) {
  const meets = (b, yy) => x - w / 2 < b[2] && b[0] < x + w / 2 && yy - 7 < b[3] && b[1] < yy - 7 + h;
  const above = (b) => b[1] - h + 7 - 2;
  let up = false;
  for (let guard = 0; guard < 12; guard++) {
    if (bar && meets(bar, y)) { up = true; y = above(bar); continue; }
    const clash = taken.find((b) => meets(b, y));
    if (!clash) break;
    y = up ? above(clash) : clash[3] + 7 + 2;
  }
  return Math.max(h, y);
}
