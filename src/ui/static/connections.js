// The connections view: one thing in the middle as a card, what it came from on the left, what
// came after or points to it on the right. Each group is a block with a plain heading, its
// count, up to six cards (newest first) and "and N more". Ordinary HTML laid over the map,
// so names wrap, never overlap, scroll when there are many, and work with the keyboard.
// The words come from Osiris itself (the same ones the detail panel uses), so the map and
// the panel always agree. Read-only: GET /objects/{id}/links.

export const CARDS_PER_BLOCK = 6;
export const NARROW_BELOW_PX = 760;

// Which side a group goes on: what this object points at (it came from them: who wrote it,
// what it follows, which project it is in) is on the left; what points at it is on the right.
export function sideOf(group) { return group.dir === "out" ? "left" : "right"; }

export function moreText(count, shown) {
  const rest = count - shown;
  return rest > 0 ? `and ${rest.toLocaleString()} more` : "";
}

// Split the route's groups into the two columns, biggest first, each cut to its newest few.
export function arrange(groups, perBlock = CARDS_PER_BLOCK) {
  const cols = { left: [], right: [] };
  for (const g of groups || []) {
    const items = (g.items || []).slice(0, perBlock);
    cols[sideOf(g)].push({ ...g, items, more: moreText(g.count, items.length) });
  }
  for (const side of ["left", "right"]) cols[side].sort((a, b) => b.count - a.count);
  return cols;
}

const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};

// words: { linkWords(link, dir), typeWords(type), plainName(item) } from Osiris
// describe(id) -> Promise<{label, type}>; onPick(id): a card was chosen
export function createConnections({ wrap, words, describe, onPick, onOverTime }) {
  const root = el("div", "conn");
  root.hidden = true;
  root.setAttribute("role", "group");
  const scroll = el("div", "conn-scroll");
  const stage = el("div", "conn-stage");
  const lines = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  lines.setAttribute("class", "conn-lines");
  stage.append(lines);
  scroll.append(stage);
  root.append(scroll);
  wrap.append(root);

  let turn = 0, currentId = null, parts = null;

  function say(text, retry) {
    stage.replaceChildren(lines);
    const box = el("div", "conn-say", text);
    if (retry) {
      const b = el("button", "conn-card conn-retry", "Try again");
      b.type = "button";
      b.addEventListener("click", retry);
      box.append(b);
    }
    stage.append(box);
    lines.replaceChildren();
  }

  function card(item) {
    const b = el("button", "conn-card");
    b.type = "button";
    b.append(el("span", "conn-card-type", words.typeWords(item.type)), el("span", "conn-card-name", words.plainName(item) || "(no name)"));
    b.addEventListener("click", () => onPick(item.id));
    return b;
  }

  function block(g, id) {
    const sec = el("section", "conn-block");
    const h = el("h3", "conn-heading");
    h.append(el("span", null, words.linkWords(g.link, g.dir)), el("span", "conn-count", g.count.toLocaleString()));
    const list = el("div", "conn-cards");
    for (const it of g.items) list.append(card(it));
    sec.append(h, list);
    if (g.more) {
      const more = el("button", "conn-more", g.more);
      more.type = "button";
      more.addEventListener("click", async () => {
        more.disabled = true;
        try {
          const res = await fetch(`/objects/${encodeURIComponent(id)}/links?link=${encodeURIComponent(g.link)}&dir=${g.dir}&limit=0`);
          if (!res.ok) throw new Error(String(res.status));
          const all = (await res.json()).groups[0];
          list.replaceChildren(...all.items.map(card));
          const left = g.count - all.items.length;
          if (left > 0) more.textContent = `and ${left.toLocaleString()} more not shown`, more.disabled = true;
          else more.remove();
        } catch (err) {
          more.disabled = false;
          more.textContent = "Could not load the rest. Try again";
        }
        draw();
      });
      sec.append(more);
    }
    sec.dataset.heading = h.textContent;
    return sec;
  }

  // thin lines from the middle card to the edge of each block, in the stage's own pixels
  function draw() {
    if (!parts) return;
    const base = stage.getBoundingClientRect(), mid = parts.middle.getBoundingClientRect();
    const narrow = root.classList.contains("narrow");
    const NS = "http://www.w3.org/2000/svg";
    lines.setAttribute("width", String(stage.scrollWidth));
    lines.setAttribute("height", String(stage.scrollHeight));
    const out = [];
    for (const [side, blocks] of [["left", parts.left], ["right", parts.right]]) {
      for (const b of blocks) {
        const r = b.getBoundingClientRect();
        const path = document.createElementNS(NS, "path");
        let x1, y1, x2, y2;
        if (narrow) { // stacked: the middle on top, every block below it
          x1 = mid.left - base.left + 14; y1 = mid.bottom - base.top;
          x2 = r.left - base.left + 14; y2 = r.top - base.top;
          path.setAttribute("d", `M${x1} ${y1} L${x2} ${y2}`);
        } else {
          x1 = side === "left" ? mid.left - base.left : mid.right - base.left; y1 = mid.top - base.top + mid.height / 2;
          x2 = side === "left" ? r.right - base.left : r.left - base.left; y2 = r.top - base.top + 20;
          const dx = (x2 - x1) / 2;
          path.setAttribute("d", `M${x1} ${y1} C${x1 + dx} ${y1} ${x2 - dx} ${y2} ${x2} ${y2}`);
        }
        out.push(path);
      }
    }
    lines.replaceChildren(...out);
  }

  async function open(id) {
    const mine = ++turn;
    currentId = id;
    root.hidden = false;
    say("Loading…");
    let info, data;
    try {
      [info, data] = await Promise.all([
        describe(id),
        fetch(`/objects/${encodeURIComponent(id)}/links?limit=${CARDS_PER_BLOCK}`).then((r) => {
          if (!r.ok) throw new Error(String(r.status));
          return r.json();
        }),
      ]);
    } catch (err) {
      if (mine === turn) say("Could not load what this is connected to.", () => open(id));
      return;
    }
    if (mine !== turn) return; // only the newest choice may draw
    root.setAttribute("aria-label", `What ${info.label} is connected to`);
    const cols = arrange(data.groups);
    const middle = el("div", "conn-middle");
    const card0 = el("div", "conn-center");
    card0.append(el("span", "conn-card-type", words.typeWords(info.type)), el("span", "conn-center-name", info.label));
    if (info.type === "Agent" && onOverTime) {
      const t = el("button", "conn-over-time", "Show over time");
      t.type = "button";
      t.addEventListener("click", () => onOverTime(id));
      card0.append(t);
    }
    middle.append(card0);
    const left = el("div", "conn-col conn-left"), right = el("div", "conn-col conn-right");
    const lb = cols.left.map((g) => block(g, id)), rb = cols.right.map((g) => block(g, id));
    left.append(...lb); right.append(...rb);
    stage.replaceChildren(lines, left, middle, right);
    if (!lb.length && !rb.length) middle.append(el("p", "conn-quiet", "Nothing is linked to this yet."));
    parts = { middle: card0, left: lb, right: rb };
    layout();
    scroll.scrollTop = 0;
    (root.querySelector(".conn-card") || card0).focus?.({ preventScroll: true });
  }

  function layout() {
    root.classList.toggle("narrow", wrap.clientWidth < NARROW_BELOW_PX);
    requestAnimationFrame(draw);
  }
  new ResizeObserver(layout).observe(wrap);

  return {
    open,
    close() { turn++; currentId = null; parts = null; root.hidden = true; stage.replaceChildren(lines); },
    get isOpen() { return !root.hidden; },
    get current() { return currentId; },
    root,
  };
}
