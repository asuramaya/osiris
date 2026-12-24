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
