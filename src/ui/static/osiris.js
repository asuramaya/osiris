/* Osiris UI library: the shared rendering atoms.
 *
 * The surfaces do not own their own renderers. A composition Result (objects / values /
 * rows / data) renders through ONE function here, reusing the same graph, card, table and
 * provenance atoms. The shell (the composer) composes these; it does not redefine them.
 * The type catalog is the SEMANTIC LAYER, read from /schema, never hardcoded. The UI is an
 * application over the ontology; it reads, never defines.
 */
const Osiris = (() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    (s == null ? "" : String(s)).replace(/[<>&]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c]));

  // ---- the semantic layer (object/link types, read from /schema) -----------
  let TYPE = {};
  const DEF = { c: "#6e7681", s: "ellipse", category: "Other", description: "An ontology object." };
  const ty = (t) => TYPE[t] || DEF;
  // read once however many ask (the page start and the map both do); a failed read is asked again next time
  let SCHEMA_READ = null;
  function loadSchema() {
    if (SCHEMA_READ) return SCHEMA_READ;
    SCHEMA_READ = (async () => {
      const cat = await fetch("/schema").then((r) => r.json());
      TYPE = Object.fromEntries(
        cat.object_types.map((t) => [t.name, { c: t.color, s: t.shape, category: t.category, description: t.description }])
      );
      return cat;
    })();
    SCHEMA_READ.catch(() => { SCHEMA_READ = null; });
    return SCHEMA_READ;
  }

  const pct = (v) => (v != null ? Math.round(v * 100) + "%" : "-");
  const OPSYM = { eq: "=", contains: "~", lt: "<", gt: ">" };

  // an op-tree -> a readable pipeline (innermost → outermost), the lineage breadcrumb.
  // Makes a composition self-documenting: `select Organization → aggregate by sector → order ↓`.
  function lineage(spec) {
    if (!spec || typeof spec !== "object") return [];
    const inner = spec.from ? lineage(spec.from) : [];
    const where = (w) => (w && w.length ? " where " + w.map((c) => c.property + (OPSYM[c.op] || c.op) + c.value).join(" ∧ ") : "");
    switch (spec.op) {
      case "subject": return ["subject"];
      case "select": return [`select ${spec.object_type || "any"}${spec.canonical_prefix ? " " + spec.canonical_prefix + "*" : ""}${where(spec.where)}`];
      case "traverse": return [...inner, `traverse ${spec.direction || "both"} ${spec.hops || 1}↦`];
      case "collect": return [...inner, `collect ${(spec.properties || []).join(", ")}${spec.transform && spec.transform !== "identity" ? " (" + spec.transform + ")" : ""}`];
      case "subtract": return ["subtract"];
      case "union": return ["union"];
      case "intersect": return ["intersect"];
      case "aggregate": return [...inner, `aggregate by ${(spec.group_by || []).join(", ") || "all"} (${(spec.metric || {}).type || "count"})`];
      case "bundle": return [...inner, `⑂ fan out by ${spec.by || "project"}`];
      case "order": return [...inner, `order ${spec.dir || "asc"}`];
      case "take": return [...inner, `take ${spec.n}`];
      case "function": return [`${spec.name}()`];
      default: return [spec.op || "?"];
    }
  }

  // the innermost `select` node (where filter chips attach); null if the tree has none
  function innerSelect(spec) {
    let n = spec;
    while (n && typeof n === "object") {
      if (n.op === "select") return n;
      n = n.from;
    }
    return null;
  }

  // ---- atoms ---------------------------------------------------------------
  // a graded property row: value + WHERE IT CAME FROM (source · how · confidence). A long
  // value (a commit rationale, a doc body) is CLAMPED to a few lines; click to expand, so
  // the inspector stays scannable instead of a 400-word wall in a narrow column.
  // agreement/distinct_upstreams/disputed ride beside the existing grade line. Absent (an
  // old cached fetch, or a route that hasn't picked them up), it renders nothing extra,
  // never an error; agreement === "single" is the common case and stays silent (nothing to
  // mark). `upstream_ids` (may be empty) drives the "who else read this" click-through
  // against the upstream_readers Function.
  function provenanceSignals(p) {
    const bits = [];
    if (p.agreement === "contradicting") bits.push('<span class="o-faint" style="color:var(--err)" title="sources disagree on this value">contradicting</span>');
    else if (p.agreement === "agreeing") bits.push('<span class="o-faint" title="multiple sources, same value">agreeing</span>');
    if (p.disputed) bits.push('<span class="o-faint" style="color:var(--err)" title="a spawned/succeeded ancestor genuinely disagreed, per the independence oracle">disputed</span>');
    if (typeof p.distinct_upstreams === "number") {
      bits.push(`<span class="o-faint" title="independence-oracle collapse: this many DISTINCT upstream witnesses, not just source count">${p.distinct_upstreams} upstream${p.distinct_upstreams === 1 ? "" : "s"}</span>`);
    }
    if (p.upstream_ids && p.upstream_ids.length) {
      bits.push(`<span class="o-upstream-link" data-upstream="${esc(p.upstream_ids[0])}" style="cursor:pointer;text-decoration:underline" title="who else read this upstream?">who else read this →</span>`);
    }
    return bits.length ? `<div class="o-pv" style="margin-top:2px">${bits.join(" · ")}</div>` : "";
  }

  function propRow(p) {
    const v = String(p.value);
    const cls = v.length > 200 ? "o-v clamp" : "o-v";
    const val = v.length > 200
      ? `<div class="${cls}" onclick="this.classList.toggle('clamp')" title="click to expand">${esc(v)}</div>`
      : `<div class="o-v">${esc(v)}</div>`;
    return `<div class="o-k">${esc(p.name)}</div>${val}
      <div class="o-pv">${esc(p.source_label || p.source_id || "-")} · ${esc(p.how || "-")} · ${pct(p.confidence)}</div>
      ${provenanceSignals(p)}
      <div class="o-upstream-expansion" data-for="${esc(p.name)}" style="display:none;grid-column:1/4"></div>`;
  }

  // THE NAME, NEVER THE SLUG: a rename migrates the canonical too (repo:<new_name>), so a
  // project's own reader-facing name is simply its canonical with the `repo:` scheme
  // stripped, a pure display transform, never a resolve. graph_stream.py's own
  // _short_label already does this for an ordinary SoftwareProject node's label on the
  // space canvas ("SoftwareProject by repo name"); resolve_label (ontology/labels.py,
  // every OTHER surface: /objects, /objects/{id}, /search, /objects/{id}/graph) has no
  // such SoftwareProject-specific rule and falls straight to the raw canonical when no
  // `name` property is asserted, which is the normal case for a repo. This is that same
  // rule, client-side, for every one of those surfaces at once instead of teaching each
  // one Python's own special case.
  function projectDisplayName(canonical) {
    return typeof canonical === "string" && canonical.startsWith("repo:")
      ? canonical.slice(5) : canonical;
  }
  // the generic "what text represents this object" a table Name column, a board card's
  // own title, and a search hit's own label all want: SoftwareProject routed through
  // projectDisplayName above, everything else trusting the server's own resolve_label
  // output (display_label/label) unchanged.
  function objectDisplayLabel(o) {
    if (!o) return "";
    if (o.type === "SoftwareProject") {
      return projectDisplayName(o.canonical || o.display_label || o.label || o.id || "");
    }
    return o.display_label || o.label || "";
  }

  // the object detail (the one noun): type chip, title, provenance box, graded facts, slots for rels.
  // `acts` is HTML for action buttons the shell injects (search-around, dossier, …).
  function objectDetail(o, acts = "") {
    const demo = o.properties.some((p) => p.name === "demo" && String(p.value).toLowerCase() === "true");
    const title = o.name || (o.type === "SoftwareProject" ? projectDisplayName(o.canonical) : o.canonical);
    const m = ty(o.type);
    // supersedes/superseded_by render as relationship rows now (loadRels, below), not a
    // bare unclickable uuid string in the property grid.
    const facts = o.properties.filter((p) =>
      !["name", "demo", "tag", "supersedes", "superseded_by"].includes(p.name));
    const pv = facts.map(propRow).join("") || `<div class="o-muted" style="grid-column:1/4">No properties.</div>`;
    
    // Extract top provenance fact for the provenance badge
    const topProp = facts.find(p => p.confidence != null) || facts[0] || {};
    const grade = (topProp.evidence_class || "self_declared").toLowerCase();
    const source = topProp.source_label || topProp.source_id || "system";
    const conf = topProp.confidence != null ? topProp.confidence : 1.0;
    
    return `
      <div class="o-top">
        <span class="o-type" style="color:${m.c};background:${m.c}1e;border:1px solid ${m.c}55">${esc(o.type)}</span>
        ${demo ? '<span class="o-demo">DEMO</span>' : ""}
        <div class="o-title">${esc(title)}</div>
        <div class="o-canon">${esc(o.canonical)}</div>
        <div class="prov-box">
          <div class="prov-row">
            <span class="o-faint">Evidence Grade</span>
            <span class="grade-chip grade-${esc(grade)}">${esc(grade.replace(/_/g, ' '))}</span>
          </div>
          <div class="prov-row">
            <span class="o-faint">Attribution</span>
            <span class="o-v" style="font-size:11px">${esc(source)}</span>
          </div>
          <div class="prov-row">
            <span class="o-faint">Confidence</span>
            <span class="o-v" style="font-size:11px">${pct(conf)}</span>
          </div>
          <div class="conf-bar"><div class="conf-fill" style="width:${Math.round(conf * 100)}%"></div></div>
        </div>
        ${acts ? `<div class="o-acts">${acts}</div>` : ""}
      </div>
      <div class="o-sect"><h3>Properties · what &amp; how</h3><div class="o-pvgrid">${pv}</div></div>
      <div class="o-sect"><h3>Relationships (1-Hop)</h3><div data-rels class="o-muted">…</div></div>`;
  }

  // walk the 1-hop focus, GROUPED by (direction, link type) with counts.
  // The flat 80-row dump becomes `→ authored_by (80) ▸`, collapsed, expand on demand, and
  // "open as set" promotes the group into the center as a result set (a typed pivot).
  // `onOpenSet(type, dir, label)` renders that set; `onPick(id)` inspects one neighbour.
  // `obj` (optional, the SAME object objectDetail() already rendered) carries the property-
  // pair relationships below; omitted, this degrades to a link-only walk.
  //
  // Every new relationship type (recorded_by, owned_by, admitted_by, vendor_of, committed_by,
  // etc.) is a REAL link and already flows through the walk above unchanged, no code needed
  // there, by construction (driven by whatever edges actually exist on the wire, never a
  // hardcoded type list, so a new link type appears the moment it starts being minted).
  // `supersedes`/`superseded_by` are the one exception: declared as a LinkType at birth but
  // never actually instantiated as a link row (0 rows ever), shipped later as a PROPERTY
  // PAIR on the Decision objects themselves instead (record_decision(supersedes=...)). The
  // graph walk above can never surface a property value, so it needs its own synthetic
  // group, resolved by a second fetch (the pointer is a bare object id, no label attached).
  const PROPERTY_REL_NAMES = ["supersedes", "superseded_by"];
  async function loadRels(el, id, onPick, onOpenSet, obj) {
    const g = await fetch(`/objects/${id}/graph?hops=1`).then((r) => r.json());
    const lab = {}; g.nodes.forEach((n) => (lab[n.id] = n));
    const groups = {};  // key: dir|type -> {dir, type, members:[{id,label,type}], isProperty?}
    g.edges.filter((e) => e.source === id || e.target === id).forEach((e) => {
      const out = e.source === id, other = out ? e.target : e.source, dir = out ? "out" : "in";
      const k = `${dir}|${e.type}`;
      (groups[k] = groups[k] || { dir, type: e.type, members: [] }).members.push(lab[other] || { id: other, label: other, type: "?" });
    });
    // live-caught duplicate (the LinkType's own "0 rows ever" comment has since gone stale
    // for at least one real Decision: a genuine `supersedes` link now coexists with the
    // property pair, both naming the SAME target, "drawn twice"): a type real links already
    // cover for this object is trusted fully instead, never duplicated by the synthetic row
    // below.
    const realTypes = new Set(Object.values(groups).map((gr) => gr.type));
    for (const p of (obj && obj.properties) || []) {
      if (!PROPERTY_REL_NAMES.includes(p.name) || !p.value || realTypes.has(p.name)) continue;
      const targetId = String(p.value);
      const k = `prop|${p.name}`;
      (groups[k] = groups[k] || { dir: "out", type: p.name, members: [], isProperty: true })
        .members.push({ id: targetId, label: targetId.slice(0, 8), type: "?" });
    }
    const entries = Object.values(groups);
    if (!entries.length) { el.innerHTML = '<span class="o-faint">No links.</span>'; return; }
    el.innerHTML = entries
      .map((gr, i) => {
        const arrow = gr.dir === "out" ? "→" : "←";
        const rows = gr.members
          .map((m) => `<div class="o-rel" style="padding-left:18px"><a data-pick="${m.id}" style="cursor:pointer">${esc(objectDisplayLabel(m) || m.label)}</a>
            <span class="o-faint">${esc(m.id).slice(0,8)}</span></div>`)
          .join("");
        // a property-pair pointer is never a "set" -- exactly one target, no real link type
        // to query against, so the control that promotes a real group to a result set is
        // simply omitted rather than offering a dead click.
        const openSet = gr.isProperty ? "" :
          `<span class="o-openset" data-open="${i}" title="open these as a set">open as set</span>`;
        return `<div class="o-relgrp">
            <div class="o-relhdr" data-grp="${i}">
              <span class="o-faint">${arrow}</span>
              <span class="o-reltype">${esc(gr.type)}</span>
              <span class="o-faint">(${gr.members.length})</span>
              <span class="o-disc">▸</span>
              ${openSet}
            </div>
            <div class="o-relbody" data-body="${i}" style="display:none">${rows}</div>
          </div>`;
      })
      .join("");
    // expand/collapse a group
    el.querySelectorAll("[data-grp]").forEach((h) => (h.onclick = (ev) => {
      if (ev.target.dataset.open != null) return;  // the "open as set" link handles itself
      const i = h.dataset.grp, body = el.querySelector(`[data-body="${i}"]`);
      const open = body.style.display === "none";
      body.style.display = open ? "block" : "none";
      h.querySelector(".o-disc").textContent = open ? "▾" : "▸";
    }));
    el.querySelectorAll("[data-pick]").forEach((a) => (a.onclick = () => onPick && onPick(a.dataset.pick)));
    el.querySelectorAll("[data-open]").forEach((s) => (s.onclick = (ev) => {
      ev.stopPropagation();
      const gr = entries[s.dataset.open];
      onOpenSet && onOpenSet(gr.type, gr.dir, `${gr.type} of this object`);
    }));
    // resolve each property-pair pointer's real label asynchronously -- it starts as a bare
    // id (no `g.nodes` entry exists for it, since it was never a link) and never blocks the
    // rest of the panel, which already has real labels from the graph walk above.
    for (const gr of entries) {
      if (!gr.isProperty) continue;
      for (const m of gr.members) {
        fetch(`/objects/${m.id}`).then((r) => (r.ok ? r.json() : null)).then((resolved) => {
          if (!resolved) return;
          const a = el.querySelector(`[data-pick="${m.id}"]`);
          if (a) a.textContent = resolved.name ||
            (resolved.type === "SoftwareProject" ? projectDisplayName(resolved.canonical) : resolved.canonical) ||
            m.id.slice(0, 8);
        }).catch(() => {});
      }
    }
  }

  // ---- THE GENERIC RENDERER --------------------------------------------------
  // A composition Result -> the right atom, in the chosen VIEW: switchable views over a
  // multi-modal object set. `mounts` = {board, panel}. An OBJECTS set renders as a clean
  // Graph OR a Table; values/rows/data render into the panel. `onPick(id)` focuses a
  // clicked row. Returns the mode the center should show ("graph" | "panel").
  // a composition that ranks/sequences (order / take) or rolls up (aggregate) is a LIST, not
  // a graph: rendering it on the board throws away the very ordering it computed. So intent
  // wins over count (the view follows the data's shape).
  function isRanked(spec) {
    for (let s = spec; s && typeof s === "object"; s = s.from)
      if (s.op === "order" || s.op === "take" || s.op === "aggregate") return true;
    return false;
  }
  // the views an objects result supports: a ranked/sequenced set earns a Timeline (the order
  // it computed is the point); everything keeps Graph + Table. The shell builds the switcher.
  // Universal 3-way view engine: [ Table ] [ Board ] [ Graph ]
  function viewsFor(result) {
    if (result.kind !== "objects") return [];
    return ["table", "board", "graph"];
  }
  function defaultView(result) {
    if (result.kind !== "objects") return "panel";
    if (isRanked(result.spec)) return "table";
    return result.items.length > 35 ? "table" : "graph";
  }
  // THE CANONICAL-RESOLVE LOOKUP, client half: every `[data-canon]` span table()'s own
  // cell() just emitted starts showing the bare canonical (already a correct, if
  // unfriendly, fallback). This batches them into ONE POST and patches each span's own
  // text once the answer comes back, same "starts as a bare id, resolves async, never
  // blocks the rest of the panel" convention loadRels' own property-pair resolution
  // already established (above). A canonical the endpoint couldn't resolve (deleted,
  // mistyped) is left showing itself, already the most honest thing to show.
  async function resolveCanonRefs(el) {
    const spans = [...el.querySelectorAll("[data-canon]")];
    if (!spans.length) return;
    const canonicals = [...new Set(spans.map((s) => s.dataset.canon))];
    try {
      const r = await fetch("/objects/resolve-canonicals", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ canonicals }),
      });
      if (!r.ok) return;
      const { resolved } = await r.json();
      const byCanon = new Map(resolved.map((x) => [x.canonical, x]));
      for (const s of spans) {
        const hit = byCanon.get(s.dataset.canon);
        if (hit && hit.handle_or_name) s.textContent = hit.handle_or_name;
      }
    } catch { /* left showing the canonical -- no worse than before this lookup existed */ }
  }

  async function renderResult(result, mounts, view, onPick, onDrill, onCtx) {
    const { board, panel } = mounts;
    const kind = result.kind, items = result.items;
    if (kind === "objects") {
      if (view === "board" || view === "cards") { spatialBoardGrid(panel, items, onPick, onCtx); return "panel"; }
      if (view === "table") { objectsTable(panel, items, onPick, onCtx); return "panel"; }
      if (view === "timeline") { timelineList(panel, items, onPick, onCtx); return "panel"; }
      if (board) { board.clear(); await board.placeObjects(items); }  // a CLEAN result board
      return "graph";
    }
    if (kind === "values") {
      panel.innerHTML = `<div class="r-head">${items.length} value${items.length === 1 ? "" : "s"}</div>` +
        (items.length ? `<ul class="r-list">${items.map((v) => `<li>${esc(v)}</li>`).join("")}</ul>`
          : `<div class="o-empty">Empty result.</div>`);
      return "panel";
    }
    if (kind === "rows") {
      renderRows(panel, items, result.spec, onDrill);
      resolveCanonRefs(panel);
      return "panel";
    }
    panel.innerHTML = renderData(items);  // a Function's native output, by shape
    resolveCanonRefs(panel);
    return "panel";
  }

  // an ORDERED objects set as a Timeline: a concise read, a date plus the one salient
  // summary per item, in the order the composition computed. NOT a column dump of every
  // property (which buried recent work under full commit rationale).
  // pick the salient DATE / SUMMARY property for a timeline row, domain-NEUTRAL: a couple of
  // common preferred names, then any date-shaped property by pattern (…_date / …_at / date / time)
  // or an ISO-dated value. No hardcoded domain keys. The shell reads the object's shape; it
  // doesn't know what domain it is.
  const _ISO = /^\d{4}-\d{2}-\d{2}/;
  function _pickDate(p) {
    for (const k of ["authored_date", "observed_at", "created_at", "date"]) if (p && p[k]) return p[k];
    for (const k in p) if (p[k] && (/(_date|_at|^date$|time)/i.test(k) || _ISO.test(String(p[k])))) return p[k];
    return null;
  }
  function _pickSummary(p) {
    for (const k of ["summary", "title", "subject", "description", "label"]) if (p && p[k]) return p[k];
    return null;
  }
  function timelineList(panel, items, onPick, onCtx) {
    if (!items.length) { panel.innerHTML = `<div class="o-empty">Empty result.</div>`; return; }
    // NO SILENT CAPS (the same law _capped's own SECTION_CAP/_more enforce for "data" mode,
    // below): "objects" mode used to render every item verbatim, 305 threads, full-paragraph
    // summaries, one unbroken scroll, while "data" mode next to it capped at 12 and SAID what
    // it withheld. Two renderers of the same law reading differently is itself the bug; reusing
    // SECTION_CAP/_more (never a second number, never a second idiom) is what makes them read
    // the same again.
    const shown = items.slice(0, SECTION_CAP);
    const body = shown.map((o, i) => {
      const p = o.props || {};
      const d = _pickDate(p), s = _pickSummary(p);
      const when = d ? esc(String(d).slice(0, 10)) : `#${i + 1}`;
      const sum = s ? `<div class="tl-sum">${esc(String(s).slice(0, 160))}</div>` : "";
      return `<div class="tl-item" data-pick="${o.id}" data-type="${esc(o.type)}" title="${esc(o.canonical || o.label || "")}">
        <span class="tl-when">${when}</span>
        <div class="tl-main"><span class="o-faint">${esc(o.type)}</span> ${esc(objectDisplayLabel(o))}${sum}</div></div>`;
    }).join("");
    panel.innerHTML = `<div class="r-head">${items.length} item${items.length === 1 ? "" : "s"} · in order</div>
      <div class="tl">${body}</div>` + (items.length > shown.length ? _more(items.length - shown.length) : "");
    _wireRows(panel, onPick, onCtx);
  }

  // an objects set as a TABLE: Type · Name · the most-common property columns. The fix for
  // the 80-node hairball: a scannable set, each row clickable into the inspector.
  // wire a result panel's [data-pick] rows: click = select (inspect), right-click = the
  // object's contextual action menu. onCtx(id, type, mouseEvent), same menu as the set list.
  function _wireRows(panel, onPick, onCtx) {
    panel.querySelectorAll("[data-pick]").forEach((el) => {
      el.onclick = () => onPick && onPick(el.dataset.pick);
      el.oncontextmenu = (e) => { if (onCtx) { e.preventDefault(); onCtx(el.dataset.pick, el.dataset.type, e); } };
    });
  }
  // CONTEXTUAL COLUMNS. The old table chose its columns by FREQUENCY, and frequency is
  // exactly backwards: a property that is present on EVERY row with the SAME value scores
  // highest and is worth nothing. Running `open threads` produced six columns of which four
  // were void: TYPE ('Thread' ×974), STATUS ('open' ×974, it was the FILTER), SOURCE_MODEL
  // (empty on every row), and SUMMARY (byte-identical to NAME). Half the width was a mirror
  // of itself.
  //
  // A column now earns its place by VARYING. Constant-across-every-row means it isn't a
  // column, it's a fact about the whole set: it moves to a chip in the header. Empty
  // everywhere means gone. A mirror of Name means gone. What's left is the part of the
  // result that differs, which is the only part anyone reads.
  function _tableShape(items) {
    const skip = new Set(["name", "demo", "tag"]);
    const seen = {}, filled = {};
    items.forEach((o) => Object.entries(o.props || {}).forEach(([k, v]) => {
      if (skip.has(k)) return;
      const s = v == null ? "" : String(v).trim();
      if (!s) return;                                     // empty is not evidence
      (seen[k] = seen[k] || new Set()).add(s);
      filled[k] = (filled[k] || 0) + 1;
    }));
    const mirrorsName = (k) => items.every((o) => {
      const v = (o.props || {})[k];
      const s = v == null ? "" : String(v).trim();
      return !s || s === String(o.label || "").trim();
    });
    const chips = [];
    const cols = Object.keys(seen).filter((k) => {
      if (mirrorsName(k)) return false;                   // a second copy of Name
      // one value, and every row has it → a property of the SET, not of any row
      if (seen[k].size === 1 && filled[k] === items.length) {
        chips.push(`${k}=${[...seen[k]][0]}`);
        return false;
      }
      return true;                                        // it varies: it earns a column
    }).sort((a, b) => filled[b] - filled[a]).slice(0, 4);
    const types = [...new Set(items.map((o) => o.type))];
    if (types.length === 1 && items.length) chips.unshift(types[0]);
    return { cols, chips, showType: types.length > 1 };
  }

  function spatialBoardGrid(panel, items, onPick, onCtx) {
    if (!items.length) { panel.innerHTML = `<div class="o-empty">Empty result.</div>`; return; }
    const shown = items.slice(0, 200);
    
    // Group items into spatial lanes
    const lanes = [
      { id: 'obligations', name: 'Duties & Tasks', items: [] },
      { id: 'decisions', name: 'Rulings & Decisions', items: [] },
      { id: 'entities', name: 'Entities & Codebases', items: [] },
      { id: 'historical', name: 'Historical & Settled', items: [] }
    ];

    shown.forEach(o => {
      const p = o.props || {};
      const status = (o.status || p.status || 'active').toLowerCase();
      const type = (o.type || '').toLowerCase();
      if (status === 'historical' || status === 'retired' || status === 'resolved') {
        lanes[3].items.push(o);
      } else if (type === 'thread' || type === 'obligation' || type === 'task') {
        lanes[0].items.push(o);
      } else if (type === 'decision' || type === 'practice' || type === 'reference' || type === 'blindspot' || type === 'superstition') {
        lanes[1].items.push(o);
      } else {
        lanes[2].items.push(o);
      }
    });

    const activeLanes = lanes.filter(l => l.items.length > 0);
    const lanesToRender = activeLanes.length ? activeLanes : lanes;

    const lanesHtml = lanesToRender.map(l => {
      const cardsHtml = l.items.map(o => {
        const m = ty(o.type);
        const p = o.props || {};
        const source = p.source_id || p.source_label || p.source || "";
        const grade = (p.evidence_class || p.grade || "self_declared").toLowerCase();
        const summary = p.summary || p.rationale || p.statement || p.description || p.title || "";
        const shortId = o.canonical ? (o.canonical.includes(":") ? o.canonical.split(":")[1] : o.canonical) : o.id.slice(0, 8);
        return `<div class="board-card" data-pick="${esc(o.id)}" data-type="${esc(o.type)}" style="border-top: 2px solid ${m.c}">
          <div class="card-tags-top">
            <span class="card-tag card-tag-type" style="color:${m.c};background:${m.c}18;border-color:${m.c}40">${esc(o.type)}</span>
            <span class="card-tag card-tag-id">${esc(shortId)}</span>
          </div>
          <div class="card-title">${esc(objectDisplayLabel(o) || summary.slice(0, 85))}</div>
          ${summary && summary !== o.label ? `<div class="card-desc">${esc(summary)}</div>` : ''}
          <div class="card-tags-bottom">
            <span class="card-tag card-tag-status status-${esc(o.status || p.status || 'active')}">${esc(o.status || p.status || 'active')}</span>
            ${grade ? `<span class="card-tag card-tag-grade grade-${esc(grade)}">${esc(grade.replace(/_/g, ' '))}</span>` : ''}
            ${source ? `<span class="card-tag card-tag-source">by ${esc(source)}</span>` : ''}
          </div>
        </div>`;
      }).join('');

      return `<div class="board-lane">
        <div class="board-lane-head">
          <span class="lane-name">${esc(l.name)}</span>
          <span class="lane-badge">${l.items.length}</span>
        </div>
        <div class="board-lane-items">
          ${cardsHtml || '<div class="lane-empty">No items</div>'}
        </div>
      </div>`;
    }).join('');

    panel.innerHTML = `<div class="spatial-board">${lanesHtml}</div>` + 
      (items.length > shown.length ? _more(items.length - shown.length) : "");
    _wireRows(panel, onPick, onCtx);
  }

  function cardsGrid(panel, items, onPick, onCtx) {
    spatialBoardGrid(panel, items, onPick, onCtx);
  }

  function objectsTable(panel, items, onPick, onCtx) {
    // same NO-SILENT-CAPS treatment as timelineList above, and the same reused SECTION_CAP/
    // _more: column shape is computed from the SHOWN slice, matching _capped's own
    // table(shown) precedent, not the full set a reader never sees past row 12 anyway.
    const shown = items.slice(0, SECTION_CAP);
    const { cols, chips, showType } = _tableShape(shown);
    const head = (showType ? "<th>Type</th>" : "") + "<th>Name</th>" +
      cols.map((c) => `<th>${esc(c)}</th>`).join("");
    const cell = (v, full) => `<td title="${esc(full != null ? full : v)}"><span class="clamp">${esc(v)}</span></td>`;
    const body = shown
      .map((o) => `<tr data-pick="${o.id}" data-type="${esc(o.type)}" style="cursor:pointer">
        ${showType ? `<td><span class="o-faint">${esc(o.type)}</span></td>` : ""}${cell(objectDisplayLabel(o), o.canonical || o.label)}
        ${cols.map((c) => cell((o.props || {})[c] || "")).join("")}</tr>`)
      .join("");
    const chipbar = chips.map((c) => `<span class="r-chip">${esc(c)}</span>`).join("");
    panel.innerHTML =
      `<div class="r-head">${items.length} object${items.length === 1 ? "" : "s"}` +
      (chips.length ? ` <span class="o-faint">, all share</span> ${chipbar}` : "") + "</div>" +
      (items.length ? `<table class="r-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>` +
        (items.length > shown.length ? _more(items.length - shown.length) : "")
        : `<div class="o-empty">Empty result.</div>`);
    _wireRows(panel, onPick, onCtx);
  }

  // aggregate rows: [{group:{prop:val,...}, metric:N}] -> a ranked table where each row DRILLS
  // INTO the objects it counts (the missing interactive primitive: 'changelog by area' was a
  // dead list; now clicking 'composer · 6' opens those 6 commits). onDrill(group, spec) is the
  // shell's hook back to a select filtered by the group.
  function renderRows(panel, rows, spec, onDrill) {
    if (!rows || !rows.length) { panel.innerHTML = `<div class="o-empty">No rows.</div>`; return; }
    // TWO row shapes share the "rows" kind: an `aggregate` yields {group, metric} (a ranked,
    // drill-able table); a `table` op yields a FLAT column dict per object. Render each as
    // itself: the flat table through the generic column renderer, so any `table` composition
    // just works.
    const agg = Object.prototype.hasOwnProperty.call(rows[0], "group")
      && Object.prototype.hasOwnProperty.call(rows[0], "metric");
    if (!agg) {
      panel.innerHTML = `<div class="r-head">${rows.length} row${rows.length === 1 ? "" : "s"}</div>` +
        table(rows);
      return;
    }
    const dims = Object.keys(rows[0].group || {});
    const head = dims.map((d) => `<th>${esc(d)}</th>`).join("") + "<th>metric</th>";
    const body = rows
      .map((r) => `<tr style="cursor:pointer">${dims.map((d) =>
        `<td>${esc(r.group[d] || "(none)")}</td>`).join("")}<td class="r-num">${esc(r.metric)}</td></tr>`)
      .join("");
    panel.innerHTML = `<div class="r-head">${rows.length} group${rows.length === 1 ? "" : "s"} ·
      click a row to open its objects</div>
      <table class="r-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
    panel.querySelectorAll("tbody tr").forEach((tr, i) =>
      (tr.onclick = () => onDrill && onDrill(rows[i].group, spec)));
  }

  // a Function's output, rendered generically by shape (no per-Function knowledge).
  //
  // TWO BUGS THIS FIXES, both visible in one 4K screenshot of `briefing`:
  //  (1) THE SILENTLY DROPPED SECTION. The old grouper kept only ARRAY-valued keys, so the
  //      wall, whose section is a DICT (totals + projects + top_of_wall), was filtered out and
  //      never drawn. The briefing announced "3 sections" and rendered two, and the one it ate
  //      was the most important one. A renderer must never discard a shape it doesn't expect;
  //      it must render it AS ITSELF (scalars → chips, lists → tables, dicts → recurse).
  //  (2) THE UNBOUNDED DUMP. "Resolved, self-healed by later commits" printed all 794 rows
  //      inline, forever. Same rule everywhere else in this UI: LAND ON COUNTS, WALK IN. Every
  //      section is capped, and, per the no-silent-caps rule, it SAYS what it withheld.
  const SECTION_CAP = 12;

  function _more(n) {
    return `<div class="r-more">+${n} more. Filter, or fan out, to see the rest.</div>`;
  }
  function _capped(list) {
    if (!list.length) return `<div class="o-empty">-</div>`;
    const shown = list.slice(0, SECTION_CAP);
    return table(shown) + (list.length > shown.length ? _more(list.length - shown.length) : "");
  }
  function renderData(data, depth = 0) {
    if (data == null) return `<div class="o-empty">Empty.</div>`;
    if (Array.isArray(data)) return data.length ? _capped(data) : `<div class="o-empty">No results.</div>`;
    if (typeof data === "object") {
      const ent = Object.entries(data);
      // a scalar leaf is a FACT ABOUT THE SECTION (974 open · 302 obligations), not a row:
      // it belongs on the header as a chip, the same rule the object table now follows.
      const facts = ent.filter(([, v]) => v == null || typeof v !== "object");
      const blocks = ent.filter(([, v]) => v && typeof v === "object");
      const long = facts.filter(([, v]) => typeof v === "string" && String(v).length > 60);
      const chips = facts.filter((e) => !long.includes(e));
      let out = "";
      if (chips.length)
        out += `<div class="r-facts">${chips.map(([k, v]) =>
          `<span class="r-chip"><b>${esc(v)}</b> ${esc(k)}</span>`).join("")}</div>`;
      if (long.length)
        out += long.map(([, v]) => `<div class="r-note">${esc(v)}</div>`).join("");
      out += blocks.map(([k, v]) => {
        const title = esc(k).replace(/_/g, " ");
        const count = Array.isArray(v) ? `<span class="o-faint" style="font-size:11.5px">(${v.length})</span>` : "";
        if (depth === 0) {
          return `<div class="sec-card">
            <div class="sec-card-head">
              <div class="sec-card-title">${title} ${count}</div>
            </div>
            ${renderData(v, depth + 1)}
          </div>`;
        }
        return `<div class="r-group"><h3 style="font-size:12px;margin:10px 0 6px">${title} ${count}</h3>${renderData(v, depth + 1)}</div>`;
      }).join("");
      return out || `<div class="o-empty">Empty.</div>`;
    }
    return `<div class="r-head">${esc(data)}</div>`;
  }

  // a list of dicts -> a table (columns = union of keys; arrays/objects flattened).
  // Same two rules the object table follows, because they are rules and not special cases:
  //   · a column earns its place by VARYING: an empty column is gone, a constant one becomes
  //     a chip above the table (it is a fact about the SET, not about any row);
  //   · width is decided by CONTENT, never position: a column whose longest value is short is
  //     marked .r-tight and shrinks to fit, so the prose column takes the width it needs
  //     instead of splitting a 4K panel evenly with a one-word `scope`.
  // NESTED CELL VALUES: neither render_composition nor osiris.js's table() used to recurse
  // into a nested list/dict CELL value; a raw JSON.stringify blob or an "[object Object]"-
  // joined mush is worse than not showing it at all. Flattened into the SAME compact
  // "key=value, key=value" prose _fleet_doors_summary/_fleet_ancestors_summary already
  // hand-roll per-Function server-side (compositions.py), generalized here so no Function
  // needs its own summarizer just to keep a nested field out of the generic table's way.
  // Capped at 2 levels deep (a 3rd level collapses to a count or "{…}", never recurses
  // forever) and a few items per list: a genuinely deep structure degrades to a number
  // rather than an unreadable wall, the same economy _fleet_doors_summary's own 4-item cap
  // already established. Lands inside cell()'s EXISTING clamp+tooltip once it runs long
  // (below), nothing new needed there, only the text itself had to stop lying.
  const NEST_ITEMS_CAP = 4;
  // THE RESERVED UNAVAILABLE MARKER: compositions.py's `_unavailable(reason)` nests
  // {"_unavailable": reason} on a field that genuinely could not be computed (a PARTIAL
  // failure: real data sits right beside it in the same row/result), a reserved leading-
  // underscore key, checked by KEY same as this file's own `_action`/`_actions` row-control
  // convention, never by sniffing text content for the word "unavailable" (which a real
  // value could legitimately contain). table()'s cell() strips it to a distinct dimmed
  // marker instead of flattening it as if it were real nested JSON; a programmatic reader
  // checks the raw JSON's own `_unavailable` key.
  const UNAVAILABLE_KEY = "_unavailable";
  const isUnavailable = (v) =>
    !!(v && typeof v === "object" && !Array.isArray(v) && UNAVAILABLE_KEY in v);
  // THE CANONICAL-RESOLVE LOOKUP: a raw canonical (seat:xxxx, agent:xxxx, repo:xxxx, ...)
  // in a table cell is an id, not a name. table()'s own generic cell() has no per-Function
  // knowledge to know a value is one, so it detects the SHAPE instead (a lowercase-starting
  // prefix, a colon, no whitespace) rather than a hardcoded prefix list that drifts every
  // time a new ObjectType lands. Deliberately excludes http(s): those already read fine as
  // urls and are never an object identity.
  const CANON_REF_RE = /^[a-z][a-z0-9_-]*:\S+$/;
  const isCanonicalRef = (v) =>
    typeof v === "string" && CANON_REF_RE.test(v) && !/^https?:/i.test(v);
  function _hasNestedObject(v) {
    return Array.isArray(v) ? v.some((x) => x && typeof x === "object") : !!(v && typeof v === "object");
  }
  function _flatObj(o, depth) {
    const parts = Object.entries(o)
      .filter(([k, val]) => val != null && val !== "" && k !== "_action" && k !== "_actions")
      .map(([k, val]) => `${k}=${_flatVal(val, depth)}`);
    return parts.length ? parts.join(", ") : "(none)";
  }
  function _flatVal(v, depth) {
    if (v == null) return "";
    if (Array.isArray(v)) {
      if (!v.length) return "";
      if (depth >= 2) return `${v.length} item${v.length === 1 ? "" : "s"}`;
      const shown = v.slice(0, NEST_ITEMS_CAP)
        .map((x) => (x && typeof x === "object" ? _flatObj(x, depth + 1) : String(x)));
      return shown.join("; ") + (v.length > NEST_ITEMS_CAP ? `, +${v.length - NEST_ITEMS_CAP} more` : "");
    }
    if (typeof v === "object") return depth >= 2 ? "{…}" : _flatObj(v, depth + 1);
    return String(v);
  }
  const _txt = (v) => {
    if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}T/.test(v)) v = v.slice(0, 10);   // ISO → date
    if (v == null) return "";
    if (isUnavailable(v)) return "unavailable";  // stripped: never flattened as if it were data
    if (Array.isArray(v) && !_hasNestedObject(v)) return v.join(", ");  // unchanged: flat list
    if (Array.isArray(v) || typeof v === "object") return _flatVal(v, 0);
    return String(v);
  };
  const TIGHT = 24;                                // a column whose widest value fits in a glance

  // row_action's CLIENT half: the server half (compositions._table/`function` op) has
  // attached `_action:{action,args}` to a row; table() must treat it as a CONTROL, never a
  // column, or it renders as its own JSON.stringify'd blob. Label map mirrors chrome.py's
  // _ACTION_LABELS verbatim, same registry, same cosmetic names, one less thing to keep in
  // sync by hand than it looks: anything that can't render for whatever reason falls back
  // to its own verb name unlabeled.
  const ACTION_LABELS = { resolve_thread: "resolve", assign_thread: "not mine",
    defer_thread: "later", reclassify_thread: "reclassify", settle: "settle" };
  // esc() alone is not attribute-safe: it never escapes '"', and every value here lands
  // inside a double-quoted data-args attribute carrying raw JSON.stringify output (which is
  // built almost entirely OF '"' characters). The browser decodes &quot; back to '"' when it
  // parses the attribute, so JSON.parse(el.dataset.args) still sees the original string.
  const escAttr = (s) => esc(s).replace(/"/g, "&quot;");
  // A "run:<function>" action is NAVIGATION, not a verb: no fixed cosmetic name belongs in
  // ACTION_LABELS for it (that would mean hardcoding a function name into the frozen module,
  // exactly the per-page special-casing this architecture refuses). Generic instead: strip
  // the prefix, underscores to spaces, so "run:mail_threads" reads as "mail threads".
  function _actionLabel(name) {
    if (name.startsWith("run:")) return name.slice(4).replace(/_/g, " ");
    return ACTION_LABELS[name] || name;
  }
  function _actionButton(action, label) {
    const name = action.action || "";
    // `subject` carries the row's OWN object as a "run:" target's bound subject, mutually
    // exclusive with `args` (an op-tree target has no Function to drill into via run-spec's
    // {"op":"function"} wrapping; see compositions.py's `bind_subject` docstring). Carried
    // as its own data attribute, never folded into data-args, so the click delegate can
    // tell the two navigation modes apart.
    const subjAttr = action.subject ? ` data-subject="${escAttr(action.subject)}"` : "";
    return `<button class="r-act-btn" data-action="${escAttr(name)}" ` +
      `data-args="${escAttr(JSON.stringify(action.args || {}))}"${subjAttr}>` +
      `${esc(label || _actionLabel(name))}</button>`;
  }
  // `_actions` (plural): a row that affords MORE than one verb (chrome's /desk: done/not
  // mine/later on one debt). Same click delegate, same POST /act, same button markup as
  // the singular form: this is N of the same control, not a new mechanism, so no second
  // delegate and no DOM event; unlike "run:" (navigation, page-state, had to hand off), a
  // write stays entirely inside what the click delegate already does per button.
  function _actionsButtons(actions) {
    return actions.map((a) => _actionButton(a, a.label)).join("");
  }
  // a lightweight, self-built toast: this library has no host page to ask for one (osiris.js
  // is the frozen surface the composer just calls into), so it mounts its own corner and cleans
  // up after itself rather than assuming index.html has somewhere to put a message.
  function toast(msg, isError) {
    let box = document.getElementById("o-toast");
    if (!box) {
      box = document.createElement("div");
      box.id = "o-toast";
      document.body.appendChild(box);
    }
    const item = document.createElement("div");
    item.className = "o-toast-item" + (isError ? " err" : "");
    item.textContent = msg;
    box.appendChild(item);
    setTimeout(() => item.remove(), 3000);
  }
  // THE CLICK DELEGATE: mirrors chrome.py's _ACTIONS script exactly (same POST /act shape,
  // same disable-on-click guard against a double-fire before the request resolves). Installed
  // ONCE at module load on `document`, never re-wired per render: every composition run
  // replaces `panel.innerHTML` wholesale, and a delegate on `document` survives that for free,
  // no rebind after each render, no risk of a listener stacking on a node about to be thrown
  // away.
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-action]");
    if (!b) return;
    e.preventDefault();
    let args;
    try { args = JSON.parse(b.dataset.args || "{}"); } catch { args = {}; }
    // NAVIGATION, not a mutation: a "run:<function>" action invokes-and-SHOWS a Result
    // rather than writing through /act, a materially different response shape (a whole new
    // board, not a toast + row removal). This module has no access to RESULT/WORKING/
    // renderCurrent, those are page (index.html) state, same boundary renderResult's own
    // inspectOnly/drillInto callback params already respect, so it only recognizes the
    // prefix and hands off via a DOM event; the shell does the run.
    if (b.dataset.action.startsWith("run:")) {
      document.dispatchEvent(new CustomEvent("osiris:run",
        { detail: { name: b.dataset.action.slice(4), args, subject: b.dataset.subject || null } }));
      return;
    }
    const was = b.textContent;
    b.disabled = true;
    b.textContent = "…";
    try {
      const r = await fetch("/act", {
        method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ action: b.dataset.action, args }),
      }).then((res) => res.json());
      if (r && r.error) { toast(r.error, true); b.disabled = false; b.textContent = was; return; }
      toast(`${_actionLabel(b.dataset.action)}: done`);
      // the row's own fact no longer holds (the graph write already landed, server-confirmed),
      // so remove it now rather than wait on a poll this composition may not even be running.
      b.closest("tr")?.remove();
    } catch (err) {
      toast("Action failed: " + err, true);
      b.disabled = false;
      b.textContent = was;
    }
  });

  function table(list) {
    const keys = [...new Set(list.flatMap((o) => (o && typeof o === "object" ? Object.keys(o) : [])))]
      .filter((k) => k !== "_action" && k !== "_actions");
    if (!keys.length) return `<ul class="r-list">${list.map((v) => `<li>${esc(v)}</li>`).join("")}</ul>`;
    const vals = {}, widest = {};
    keys.forEach((k) => {
      const seen = list.map((o) => _txt(o ? o[k] : "")).filter((s) => s !== "");
      vals[k] = new Set(seen);
      widest[k] = seen.reduce((m, s) => Math.max(m, s.length), 0);
    });
    const chips = [];
    const cols = keys.filter((k) => {
      if (!vals[k].size) return false;                                    // empty everywhere
      if (vals[k].size === 1 && vals[k].size === list.length) return true;  // 1 row: keep it
      if (vals[k].size === 1 && list.length > 1) {                        // constant → a chip
        chips.push(`${k}=${[...vals[k]][0]}`);
        return false;
      }
      return true;
    });
    if (!cols.length) return `<div class="o-empty">-</div>`;
    // .r-table td .clamp (osiris.css) is a proper 2-line clamp+ellipsis, word-wrapped, built
    // for objectsTable's own cells, but table() never applied it, so a MEDIUM string
    // (short of the >160 "wall of text" bar below) sailed through untouched. In a many-column
    // table, table-layout:auto starves a non-tight column thin, and overflow-wrap:anywhere +
    // word-break:break-word then break it mid-word with nowhere else to go: a short label with
    // a timestamp towering into ten near-single-character lines. TIGHT (24, above) is
    // already this file's own line for "short enough to trust at a glance, never wraps": a
    // .r-tight COLUMN's cells are by definition all <= TIGHT chars, so they never cross this
    // same bar and the clamp's own `white-space` never fights a tight column's `nowrap`. Reusing
    // it here (rather than a fresh magic number) means anything past "glanceable" gets two real,
    // word-wrapped lines instead of a starved column's only remaining option: mid-word carnage.
    const cell = (v) => {
      if (isUnavailable(v))  // stripped to a distinct dimmed marker, the real reason on hover
        return `<span class="o-faint" title="${esc(v[UNAVAILABLE_KEY])}">unavailable</span>`;
      const canonSpan = (c) => `<span class="o-canon-ref" data-canon="${esc(c)}" title="${esc(c)}">${esc(c)}</span>`;
      if (isCanonicalRef(v))  // resolved async, after this table lands in the DOM (below)
        return canonSpan(v);
      // a flat array of owner-shaped strings (oldest_owners, and anything else built the
      // same way) mixes real canonicals with plain literals ("operator") -- each canonical
      // gets its own resolvable span, a plain literal passes through untouched, joined the
      // same way _txt's own flat-array branch already joins a non-canonical list.
      if (Array.isArray(v) && !_hasNestedObject(v) && v.some(isCanonicalRef))
        return v.map((x) => (isCanonicalRef(x) ? canonSpan(x) : esc(String(x)))).join(", ");
      const s = _txt(v);
      if (s.length > 160)                       // a genuine wall of text: hard-cap the DOM weight
        return `<span class="clamp" title="${esc(s)}">${esc(s.slice(0, 157))}…</span>`;
      if (s.length > TIGHT)                      // medium prose: 2 lines, word-wrapped, not char-by-char
        return `<span class="clamp" title="${esc(s)}">${esc(s)}</span>`;
      return esc(s);
    };
    const cls = (k) => (widest[k] <= TIGHT ? ' class="r-tight"' : "");
    const rowActions = (o) =>
      (o && o._action && o._action.action ? _actionButton(o._action) : "") +
      (o && Array.isArray(o._actions) && o._actions.length ? _actionsButtons(o._actions) : "");
    const hasAction = list.some((o) => rowActions(o) !== "");
    return (chips.length
      ? `<div class="r-facts">${chips.map((c) => `<span class="r-chip">${esc(c)}</span>`).join("")}</div>`
      : "") +
      `<table class="r-table"><thead><tr>${cols.map((c) => `<th${cls(c)}>${esc(c)}</th>`).join("")}` +
      `${hasAction ? "<th></th>" : ""}</tr></thead>
      <tbody>${list.map((o) => `<tr>${cols.map((c) => `<td${cls(c)}>${cell(o ? o[c] : "")}</td>`).join("")}` +
      `${hasAction ? `<td>${rowActions(o)}</td>` : ""}` +
      `</tr>`).join("")}</tbody></table>`;
  }

  // ---- THE DETAIL PANEL ------------------------------------------------------
  // One panel for every place that shows an object: what it is in human words, its text, what
  // it is linked to (names you can click), buttons only where they work, and every raw property
  // folded away under "Technical details". showObject(container, id, {onPick, onShowConnections,
  // onOpenConversation}) answers with a promise; it says "Loading" at once, says what failed
  // with a retry, and only the newest call for a container may draw.
  const escA = (s) => esc(s).replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  // plain words for a link, said from this object's side: [it points at them, they point at it]
  const LINK_WORDS = {
    authored_by: ["Written by", "Wrote"], committed_by: ["Committed by", "Committed"],
    committer_for: ["Commits for", "Committers"], in_repo: ["In project", "Holds"],
    follows: ["Follows", "Followed by"], sent_by: ["Sent by", "Sent"], addressed_to: ["Sent to", "Received"],
    broadcast_to: ["Broadcast to", "Broadcast received"], replies_to: ["Replies to", "Replied to by"],
    in_thread: ["In thread", "Holds"], answers: ["Answers", "Answered by"], ruled_by: ["Ruled by", "Ruled on"],
    supersedes: ["Replaces", "Replaced by"], revises: ["Revises", "Revised by"], cites: ["Cites", "Cited by"],
    informs: ["Informs", "Informed by"], mentions: ["Mentions", "Mentioned by"],
    decided_in: ["Decided in", "Decided here"], grounded_by: ["Rests on", "Grounds"],
    implements: ["Carries out", "Carried out by"], resolved_by: ["Settled by", "Settles"],
    closed_by: ["Closed by", "Closes"], recorded_by: ["Recorded by", "Recorded"],
    noted_in: ["Noted in", "Notes"], witnesses: ["Witnessed", "Witnessed by"],
    refuted_by: ["Refuted by", "Refutes"], killed_by: ["Ended by", "Ended"], narrows: ["Narrows", "Narrowed by"],
    rediscovers: ["Rediscovers", "Rediscovered by"], derived_from: ["Drawn from", "Source of"],
    produced: ["Produced", "Produced by"], authorized_by: ["Authorized by", "Authorized"],
    evaluated_by: ["Evaluated by", "Evaluated"], admitted_by: ["Admitted by", "Admitted"],
    holds: ["Holds", "Held by"], owned_by: ["Owned by", "Owns"], managed_by: ["Managed by", "Manages"],
    governs: ["Governs", "Governed by"], acts_for: ["Acts for", "Acted for by"],
    works_in: ["Works in", "Worked on by"], spawned_by: ["Started by", "Started"],
    succeeded_from: ["Takes over from", "Handed over to"], succeeds_seat: ["Takes over seat of", "Seat taken over by"],
    forked_from: ["Forked from", "Forked into"], worktree_of: ["Working copy of", "Working copies"],
    peer_of: ["Peer of", "Peer of"], same_as: ["Same as", "Same as"], not_same_as: ["Not the same as", "Not the same as"],
    possible_upstream: ["May come from", "May lead to"], archived_snapshot: ["Archived as", "Archive of"],
    has_observation: ["Observed", "Observation of"], appears_in: ["Appears in", "Contains"],
    related_to: ["Related to", "Related to"], linked_to: ["Linked to", "Linked to"],
  };
  const linkWords = (link, dir) => {
    const w = LINK_WORDS[link];
    if (w) return w[dir === "out" ? 0 : 1];
    const plain = String(link).replace(/[_-]+/g, " ");
    return plain.charAt(0).toUpperCase() + plain.slice(1) + (dir === "out" ? "" : " (from)");
  };
  const typeWords = (t) => {
    if (t === "SoftwareProject") return "Project";
    const w = String(t || "object").replace(/([a-z])([A-Z])/g, "$1 $2");
    return w.charAt(0).toUpperCase() + w.slice(1).toLowerCase();
  };
  const ago = (iso) => {
    const ms = Date.now() - Date.parse(iso);
    if (!iso || isNaN(ms)) return "";
    const m = Math.max(0, Math.round(ms / 60000));
    if (m < 1) return "just now";
    if (m < 60) return m + (m === 1 ? " minute ago" : " minutes ago");
    const h = Math.round(m / 60);
    if (h < 24) return h + (h === 1 ? " hour ago" : " hours ago");
    const d = Math.round(h / 24);
    if (d < 60) return d + (d === 1 ? " day ago" : " days ago");
    const mo = Math.round(d / 30);
    return mo < 24 ? mo + " months ago" : Math.round(d / 365) + " years ago";
  };
  // a name for a person, never its internal form: "person:operator" reads "operator"
  const plain = (it) => {
    const l = firstLine(objectDisplayLabel(it) || it.label);
    return (/^[a-z_]+:[^\s:]+$/.test(l) ? l.replace(/^[a-z_]+:/, "") : l).replace(/^\d+\+/, "");
  };
  const agoHtml = (iso) => {
    const w = ago(iso), d = new Date(iso);
    return w ? `<span title="${escA(isNaN(d) ? "" : d.toLocaleString())}">${esc(w)}</span>` : "";
  };
  const firstLine = (s) => String(s == null ? "" : s).trim().split("\n")[0].trim();
  const clip = (s, n) => (s.length > n ? s.slice(0, n - 1).trimEnd() + "…" : s);
  const textOf = (v) => (typeof v === "string" ? v : v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v));

  // what the object is, in words: its sentence, subject, first line or name
  function panelTitle(o) {
    const pv = (n) => { const p = (o.properties || []).find((q) => q.name === n && textOf(q.value).trim()); return p ? textOf(p.value) : ""; };
    const bare = (s) => !s || s === o.canonical;
    let t = "";
    switch (o.type) {
      case "Decision": case "Thread": t = clip(firstLine(pv("summary")), 160); break;
      case "Commit": t = clip(firstLine(pv("subject")), 160); break;
      case "Message": t = clip(firstLine(pv("summary") || pv("body") || pv("text")), 160); break;
      case "SoftwareProject": t = projectDisplayName(o.canonical); break;
      case "Agent": case "Seat": t = pv("handle") || pv("name") || o.name; break;
      default: t = o.name;
    }
    if (bare(t)) for (const n of ["name", "title", "subject", "summary", "label"]) { t = firstLine(pv(n)); if (!bare(t)) break; }
    if (bare(t)) t = typeWords(o.type) + " " + String(o.canonical || "").replace(/^[^:]*:/, "").slice(0, 12);
    return t;
  }
  // the readable body: the longer texts the object carries, minus the one already used as title
  const TEXT_FIELDS = [["rationale", "Why"], ["body", ""], ["text", ""], ["content", ""], ["summary", ""],
    ["description", "About"], ["notes", "Notes"], ["detail", "Detail"], ];
  function panelTexts(o, title) {
    const out = [], seen = new Set([title]);
    for (const [n, label] of TEXT_FIELDS) {
      const p = (o.properties || []).find((q) => q.name === n && typeof q.value === "string" && q.value.trim());
      if (!p) continue;
      const v = p.value.trim();
      if (seen.has(v) || (v === firstLine(v) && v.length <= title.length + 1 && title.indexOf(v.replace(/…$/, "")) === 0)) continue;
      seen.add(v); out.push({ label, text: v });
    }
    return out;
  }
  const pvText = (o, n) => { const p = (o.properties || []).find((q) => q.name === n && typeof q.value === "string" && q.value.trim()); return p ? p.value.trim() : ""; };
  const FOLD_CHARS = 600, FOLD_LINES = 10;
  function foldHtml(text, i) {
    const long = text.length > FOLD_CHARS || text.split("\n").length > FOLD_LINES;
    return `<div class="dp-text${long ? " folded" : ""}" id="dp-text-${i}">${esc(text)}</div>` +
      (long ? `<button type="button" class="dp-more" data-fold="dp-text-${i}" aria-expanded="false" aria-controls="dp-text-${i}">Show more</button>` : "");
  }
  const WHO_LINKS = ["authored_by", "sent_by", "recorded_by", "committed_by", "ruled_by", "owned_by", "acts_for"];
  function quietLine(o, groups, at) {
    const out = (l) => (groups || []).find((g) => g.link === l && g.dir === "out" && g.items.length);
    const bits = [typeWords(o.type)];
    const repo = o.type === "SoftwareProject" ? null : out("in_repo") || out("works_in");
    // an agent that worked in several projects names the one it is recorded in (its own
    // project, the one the map uses), not whichever project object was created last
    const home = o.type === "Agent" ? pvText(o, "project") : "";
    if (home) bits.push(home);
    else if (repo) bits.push(plain(repo.items[0]));
    const who = WHO_LINKS.map(out).find(Boolean);
    if (who) bits.push(clip(plain(who.items[0]), 40));
    // a seat, agent or project is a long-lived thing: when it was first recorded says nothing of when it was last active
    const when = o.type === "Seat" || o.type === "Agent" || o.type === "SoftwareProject" ? "" : agoHtml(at);
    return bits.map(esc).concat(when || []).join(" · ");
  }
  function whoToWhom(o, groups) {
    if (o.type !== "Message") return "";
    const g = (l) => (groups || []).find((x) => x.link === l && x.dir === "out");
    const from = g("sent_by"), to = g("addressed_to");
    if (!from && !to) return "";
    const name = (it) => clip(plain(it), 40);
    return `<div class="dp-sub">${esc(from ? name(from.items[0]) : "Someone")} → ` +
      `${esc(to ? name(to.items[0]) + (to.count > 1 ? " and " + (to.count - 1) + " more" : "") : "everyone")}</div>`;
  }
  const NAMED_LIMIT = 5;
  function linkItemsHtml(g, items) {
    const mixed = new Set(items.map((it) => it.type)).size > 1;  // a type word only where it tells them apart
    return items.map((it) => `<li><button type="button" class="dp-link" data-pick="${escA(it.id)}" title="${escA(plain(it))}">` +
      `${mixed ? `<span class="dp-linktype">${esc(typeWords(it.type))}</span> ` : ""}${esc(clip(plain(it), 90))}</button></li>`).join("");
  }
  function groupHtml(g, i) {
    const more = g.count > g.items.length
      ? `<button type="button" class="dp-more" data-all="${i}">Show all ${g.count}</button>` : "";
    return `<section class="dp-group" data-group="${i}"><h4>${esc(linkWords(g.link, g.dir))} <span class="dp-count">${g.count}</span></h4>` +
      `<ul class="dp-links">${linkItemsHtml(g, g.items)}</ul>${more}<div class="dp-err" role="alert" hidden></div></section>`;
  }
  function techHtml(o) {
    const rows = (o.properties || []).map((p) => {
      const v = textOf(p.value);
      const val = v.length > 200 ? `<div class="o-v clamp" onclick="this.classList.toggle('clamp')" title="click to expand">${esc(v)}</div>` : `<div class="o-v">${esc(v)}</div>`;
      return `<div class="o-k">${esc(p.name)}</div>${val}
        <div class="o-pv">${esc(p.source_label || p.source_id || "-")} (${esc(p.source_id || "-")}) · ${esc(p.how || "-")} · ${pct(p.confidence)}${p.observed ? " · " + esc(p.observed.slice(0, 16).replace("T", " ")) : ""}</div>
        ${provenanceSignals(p)}
        <div class="o-upstream-expansion" data-for="${escA(p.name)}" style="display:none;grid-column:1/4"></div>`;
    }).join("") || `<div class="o-muted" style="grid-column:1/4">No properties.</div>`;
    return `<details class="dp-tech"><summary>Technical details</summary>
      <div class="dp-ids o-faint">${esc(o.canonical)} · ${esc(o.id)} · ${esc(o.status || "")}${o.merged_into ? " · merged into " + esc(o.merged_into) : ""}</div>
      <div class="o-pvgrid">${rows}</div></details>`;
  }

  const PANEL_TURN = new WeakMap();
  const JSON_OR_THROW = async (res, what) => {
    if (!res.ok) throw new Error(`${what} (error ${res.status})`);
    return res.json();
  };
  async function showObject(container, id, opts = {}) {
    if (!container || !id) return;
    const turn = (PANEL_TURN.get(container) || 0) + 1;
    PANEL_TURN.set(container, turn);
    const stale = () => PANEL_TURN.get(container) !== turn;
    container.innerHTML = `<div class="dp dp-loading" role="status" aria-live="polite">Loading…</div>`;
    try { await loadSchema(); } catch (e) { /* the panel is drawn with plain type words */ }   // read at the first panel, no longer at the page start
    if (stale()) return;
    const again = (nid) => showObject(container, nid, opts);
    let o, links;
    try {
      [o, links] = await Promise.all([
        fetch(`/objects/${encodeURIComponent(id)}`).then((r) => JSON_OR_THROW(r, "The object could not be read")),
        fetch(`/objects/${encodeURIComponent(id)}/links?limit=${NAMED_LIMIT}`).then((r) => JSON_OR_THROW(r, "Its links could not be read")),
      ]);
    } catch (err) {
      if (stale()) return;
      container.innerHTML = `<div class="dp dp-failed" role="alert"><p>${esc((err && err.message) || err)}.</p>
        <button type="button" class="dp-btn" data-retry>Try again</button></div>`;
      container.querySelector("[data-retry]").onclick = () => again(id);
      return;
    }
    if (stale()) return;
    const groups = (links && links.groups) || [];
    // a replaced or replacing decision is a property pair, not a link: shown as one all the same
    const pointers = [];
    for (const [name, link, dir] of [["supersedes", "supersedes", "out"], ["superseded_by", "supersedes", "in"]]) {
      const p = (o.properties || []).find((q) => q.name === name && q.value);
      if (!p || groups.some((g) => g.link === link && g.dir === dir)) continue;
      const item = { id: String(p.value), type: "?", label: "Another decision", at: "" };
      groups.push({ link, dir, count: 1, items: [item] }); pointers.push(item);
    }
    // a guess ("May come from") that repeats a stated link is left out
    const stated = new Set();
    for (const g of groups) if (!String(g.link).startsWith("possible_")) for (const it of g.items || []) stated.add(String(it.id));
    for (let i = groups.length - 1; i >= 0; i--) {
      const g = groups[i];
      if (!String(g.link).startsWith("possible_")) continue;
      const keep = (g.items || []).filter((it) => !stated.has(String(it.id)));
      if (keep.length === (g.items || []).length) continue;
      if (!keep.length) groups.splice(i, 1); else { g.count = Math.max(0, g.count - (g.items.length - keep.length)); g.items = keep; }
    }
    // old records hold only the beginning of the other decision's id: find the whole one
    await Promise.all(pointers.filter((it) => it.id.length !== 36).map((it) => fetch(`/resolve?ref=${encodeURIComponent(it.id)}`)
      .then((r) => (r.ok ? r.json() : null)).then((x) => { if (x && x.id) it.id = x.id; }).catch(() => {})));
    if (stale()) return;
    let title, texts, html;
    try {
      title = panelTitle(o); texts = panelTexts(o, title);
      const m = ty(o.type);
      const state = (o.properties || []).find((q) => q.name === "status");
      const closed = o.type === "Thread" && state && textOf(state.value) !== "open";
      const buttons = (opts.onShowConnections ? `<button type="button" class="dp-btn" data-connections>Show connections</button>` : "") +
        (closed ? `<button type="button" class="dp-btn" data-reopen>Reopen</button>` : "") +
        `<span data-conversation></span>`;
      html = `<div class="dp" data-object="${escA(o.id)}">
        <header class="dp-head" style="border-left:3px solid ${m.c};padding-left:10px">
          <h2 class="dp-title">${esc(title)}</h2>${whoToWhom(o, groups)}
          <div class="dp-quiet">${quietLine(o, groups, links && links.self && links.self.at)}</div>
          <div class="dp-live" data-live></div>
          <div class="dp-acts">${buttons}</div></header>
        ${(o.type === "Seat" || o.type === "Agent") && pvText(o, "stopped_reason")
          ? `<section class="dp-body" data-stopped hidden><h4>Why it stopped</h4>${foldHtml(pvText(o, "stopped_reason"), 90)}</section>` : ""}
        ${texts.map((t, i) => `<section class="dp-body">${t.label ? `<h4>${esc(t.label)}</h4>` : ""}${foldHtml(t.text, i)}</section>`).join("")}
        ${groups.length ? `<div class="dp-groups">${groups.map(groupHtml).join("")}</div>` : `<p class="o-faint">Nothing is linked to this yet.</p>`}
        ${techHtml(o)}</div>`;
    } catch (err) {
      container.innerHTML = `<div class="dp dp-failed" role="alert"><p>This object could not be shown: ${esc((err && err.message) || err)}.</p>
        <button type="button" class="dp-btn" data-retry>Try again</button></div>`;
      container.querySelector("[data-retry]").onclick = () => again(id);
      return;
    }
    container.innerHTML = html;
    container.scrollTop = 0;
    const pick = (nid) => (opts.onPick ? opts.onPick(nid) : again(nid));
    container.querySelectorAll("[data-pick]").forEach((b) => (b.onclick = () => pick(b.dataset.pick)));
    container.querySelectorAll("[data-fold]").forEach((b) => (b.onclick = () => {
      const el = container.querySelector("#" + b.dataset.fold), open = el.classList.toggle("folded") === false;
      b.textContent = open ? "Show less" : "Show more"; b.setAttribute("aria-expanded", String(open));
    }));
    const reopen = container.querySelector("[data-reopen]");
    if (reopen) reopen.onclick = async () => {
      if (reopen.disabled) return;
      reopen.disabled = true; reopen.textContent = "Reopening…";
      let said = "";
      try {
        const out = await fetch("/work/act", { method: "POST", headers: { "content-type": "application/json" },
          body: JSON.stringify({ ids: [o.id], act: "reopen" }) }).then((r) => r.json());
        if (Array.isArray(out.done) && out.done.indexOf(o.id) >= 0) {
          return again(o.id);
        }
        said = ((out.failed || [])[0] || {}).why || out.detail || "It could not be reopened.";
      } catch (e) { said = "Could not reach the console: " + ((e && e.message) || e) + "."; }
      if (stale()) return;
      reopen.disabled = false; reopen.textContent = "Reopen";
      let note = container.querySelector("[data-reopen-said]");
      if (!note) { note = document.createElement("div"); note.dataset.reopenSaid = ""; note.className = "dp-err"; note.setAttribute("role", "alert"); reopen.parentNode.after(note); }
      note.textContent = said;
    };
    const conn = container.querySelector("[data-connections]");
    if (conn) conn.onclick = () => opts.onShowConnections(o.id);
    container.querySelectorAll("[data-all]").forEach((b) => (b.onclick = async () => {
      const g = groups[Number(b.dataset.all)], sec = b.closest(".dp-group"), err = sec.querySelector(".dp-err");
      if (b.disabled) return;
      b.disabled = true; b.textContent = "Loading…"; err.hidden = true;
      try {
        const all = await fetch(`/objects/${encodeURIComponent(id)}/links?link=${encodeURIComponent(g.link)}&dir=${g.dir}&limit=0`)
          .then((r) => JSON_OR_THROW(r, "The full list could not be read"));
        if (stale()) return;
        const items = (all.groups[0] && all.groups[0].items) || g.items;
        sec.querySelector(".dp-links").innerHTML = linkItemsHtml(g, items);
        sec.querySelectorAll("[data-pick]").forEach((x) => (x.onclick = () => pick(x.dataset.pick)));
        b.remove();
        if (items.length < g.count) sec.insertAdjacentHTML("beforeend", `<div class="o-faint">The newest ${items.length} of ${g.count}.</div>`);
      } catch (e) {
        if (stale()) return;
        err.textContent = ((e && e.message) || e) + ".";
        err.hidden = false; b.disabled = false; b.textContent = `Show all ${g.count}, try again`;
      }
    }));
    if (typeof bindUpstreamExpansions === "function") bindUpstreamExpansions(container);
    if (typeof firstdayHistory === "function") firstdayHistory(container, o, pick, stale);   // an install with no seats: the record's history in words
    panelLive(container, o, opts, stale, groups);
    pointers.forEach((it) => fetch(`/objects/${encodeURIComponent(it.id)}`).then((r) => (r.ok ? r.json() : null)).then((x) => {
      const b = x && !stale() && container.querySelector(`[data-pick="${CSS.escape(it.id)}"]`);
      if (b) b.textContent = clip(panelTitle(x), 90);
    }).catch(() => {}));
  }

  // Running now / what happened lately: from Home's own answer, filled in after the panel is
  // up so a slow answer never holds the panel back. Failing, it says so rather than staying quiet.
  async function panelLive(container, o, opts, stale, groups) {
    const slot = container.querySelector("[data-live]");
    if (!slot || !(o.type === "Agent" || o.type === "Seat" || o.type === "SoftwareProject")) return;
    try {
      const since = new Date(Date.now() - 864e5).toISOString();
      const home = await fetch(`/home?since=${encodeURIComponent(since)}`).then((r) => JSON_OR_THROW(r, "Home could not be read"));
      if (stale()) return;
      if (o.type === "SoftwareProject") {
        const name = projectDisplayName(o.canonical), row = (home.happened || []).find((r) => r.project === name);
        const bits = row ? [row.commits && `${row.commits} commit${row.commits === 1 ? "" : "s"}`,
          row.decisions && `${row.decisions} decision${row.decisions === 1 ? "" : "s"}`,
          row.closed && `${row.closed} thread${row.closed === 1 ? "" : "s"} closed`].filter(Boolean) : [];
        slot.textContent = bits.length ? "In the last day: " + bits.join(", ") + "." : "Nothing committed, decided or closed in the last day.";
        return;
      }
      // a seat runs through whoever holds it now: its newest holders are the ones to look for
      const held = o.type === "Seat" ? ((groups || []).find((g) => g.link === "holds" && g.dir === "in") || { items: [] }).items.map((i) => i.id) : [o.id];
      const s = (home.sessions || []).find((x) => held.indexOf(x.object) >= 0);
      const states = { working: "Working", waiting: "Waiting on you", idle: "Idle", finished: "Finished", stopped: "Stopped" };
      const why = container.querySelector("[data-stopped]");
      if (!s) { slot.textContent = "Not running now."; if (why) why.hidden = false; return; }
      slot.textContent = (states[s.state] || s.state) + (s.line ? ": " + clip(firstLine(s.line), 140) : "");
      slot.classList.add(s.state);
      if (opts.onOpenConversation) {
        const host = container.querySelector("[data-conversation]");
        host.innerHTML = `<button type="button" class="dp-btn">Open conversation</button>`;
        host.firstChild.onclick = () => opts.onOpenConversation(s.id);
      }
    } catch (e) {
      if (stale()) return;
      slot.textContent = "Could not tell whether it is running.";
      const why = container.querySelector("[data-stopped]");
      if (why) why.hidden = false;
    }
  }

  return { $, esc, pct, OPSYM, loadSchema, ty, objectDetail, loadRels, showObject,
    renderResult, viewsFor, defaultView, lineage, innerSelect, cardsGrid,
    projectDisplayName, objectDisplayLabel, linkWords, typeWords, panelTitle, plainName: plain };
})();
