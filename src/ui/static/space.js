// NAVIGABLE SPACE, THE RENDERER: the entity-graph view, mounted inside /ui/'s own browse
// stage in place of the old #cy cytoscape container, not a separate page. The interaction
// shape settles on two rules: (1) zoom is LOOKING only, never a data-tier switch; navigation
// is a CLICK; (2) a click doesn't change what's loaded either, it works more like clicking to
// highlight; every positioned object is drawn at once (an engine that can handle all objects
// at once), and a click only lights the clicked object's focus, dims everything else, and
// opens the inspector. There is no tier concept in this file.
//
// Labels: DOM label positions used to be recomputed only on a debounce, so they visibly fell
// behind the WebGL scene during a drag. Fixed by splitting "which nodes are labeled"
// (nearest-N, genuinely expensive, stays debounced) from "where do the already-chosen labels
// sit on screen" (cheap, one Vector3.project() per label, no resort), which now runs every
// render frame, not just after panning/zooming settles.
//
// Data source: GET /graph/stream (wire format frozen), one binary snapshot, decoded
// client-side (decodeSnapshot below), no client-side tiling/pagination. GET /graph/stream/
// deltas SSE-polls the outbox for incremental moves/retirements after the initial snapshot
// lands (op:'moved'|'retired'). Positions and collision avoidance (rings) come entirely from
// the server's own layout heartbeat; this module reads x/y as given and never relaxes them
// client-side.
//
// KNOWN GAP (not blocking): the wire header's `types`/`projects` arrays resolve node
// type_code/project_code, but edge_type_code has no matching name array yet; edge
// color-coding below hashes the raw int until that lands, then swaps to real relationship
// names with no shape change on this side.
//
// Mounts via initSpace(container) rather than running as a page-load IIFE, so console.js
// (the live /ui/ shell) can own the container lifecycle; space.html keeps working as a
// standalone dev harness by calling initSpace() against its own fixed ids.

import * as THREE from "./vendor/three.module.js";

// colour-code an edge by its relationship type: a stable hash-to-hue, since no link-type
// palette exists server-side yet (only /schema's own object_types carry colours). Falls back
// to hashing the raw edge_type_code int until the server's own edge_types name array lands.
const _edgeColorCache = new Map();
function colorForEdgeType(type) {
  const key = String(type);
  if (_edgeColorCache.has(key)) return _edgeColorCache.get(key);
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  const hue = h % 360;
  const c = `hsl(${hue}, 55%, 55%)`;
  _edgeColorCache.set(key, c);
  return c;
}

// THE READING LAYER, part A: EDGE CLASSES. Structural edges are pure containment/membership
// (an object belongs to a repo, an agent operates in a project, a seat holds a mind): real,
// but not what a reader is tracing when they ask "how did we get here"; their degree dwarfs
// everything else (repo:osiris alone: 20,352). Semantic edges are the actual provenance/
// evidence trail (possible_upstream, cites, derived_from, spawned_by, succeeded_from,
// supersedes, resolves, grounded_by, and the rest): what a real focus walk needs to trace
// and show.
//
// DEFAULT: every link type in src/ontology/schema.py whose own docstring reads as "X belongs
// to / operates in / is a member or officer of Y" is structural; everything else defaults to
// semantic (the safer default: an edge that's actually structural but misclassified just
// draws a bit more clutter, while one that's actually meaningful but misclassified as
// structural would go invisible, the worse failure).
// THE WIRE EDGE CLASSES FIX: this table is a fallback now, used only for a type the header's
// own `link_type_class` (fetchStreamSnapshot's own edgeClassByType) doesn't carry a value
// for, not the primary source any more. A stale earlier version of this fallback logic read
// a field (`edge_classes`) the wire never actually sent, so it ran unconditionally; kept
// here in case a future snapshot genuinely omits the header key.
const STRUCTURAL_EDGE_TYPES = new Set([
  "in_repo", "works_in", "governs", "holds", "acts_for", "member_of", "employs",
  "worktree_of", "succeeds_seat", "owns", "owned_by", "subsidiary_of", "ultimate_parent",
  "sent_by", "addressed_to", "broadcast_to", "in_thread",
]);
function classOfEdgeType(type) {
  return STRUCTURAL_EDGE_TYPES.has(type) ? "structural" : "semantic";
}
// "container" is its own distinct edgeClass now (see the wire classification comment above,
// in fetchStreamSnapshot), but every pre-existing check that used to rely on container
// reading as "structural" (membership-degree detection: a real container-focus walk, the
// drill's own focus-type gate) still needs to treat the two alike; this is the one place
// that equivalence lives now, instead of re-normalizing at ingest.
function isStructuralLike(edgeClass) {
  return edgeClass === "structural" || edgeClass === "container";
}

// THE READING LAYER, part B: the curated provenance/evidence edge-type allowlist a real
// focus walk traces, the actual long paths leading back and upstream, as opposed to part A's
// structural containment edges, which never widen a path. Pure, DOM-free module-level
// functions (not closures inside initSpace) so an acceptance test (a synthetic 5-hop chain
// where focus at the tail lights exactly the chain and nothing else) can exercise the real
// algorithm directly via Node, not a string-presence proof.
// The lens is the tree to source: grounded_by, decided_in, answers are added to the walk so
// a decision's own grounding trail is reachable, not just its narrower derivation chain.
export const PATH_EDGE_TYPES = new Set([
  "cites", "derived_from", "spawned_by",
  "succeeded_from", "supersedes", "resolves", "grounded_by", "decided_in", "answers",
]);
// GUESSED, NOT DECLARED: possible_upstream only records that an author had read something
// before writing. It is over a third of all relationships and mostly messages, so walking it
// buried what a decision actually cites or replaces. It stays one click away, as a folded
// count beside the declared path, never mixed into it.
export const GUESSED_EDGE_TYPES = new Set(["possible_upstream"]);
export function groupLabel(type, direction, count) {
  if (!GUESSED_EDGE_TYPES.has(type)) return `${type} (${direction}) ${count}`;
  return direction === "out" ? `read before writing this: ${count}` : `read this before writing: ${count}`;
}
export function buildPathAdjacency(edges) {
  const outAdj = new Map(), inAdj = new Map(); // node id -> [neighbor ids]
  for (const e of edges) {
    if (!PATH_EDGE_TYPES.has(e.type)) continue;
    if (!outAdj.has(e.source)) outAdj.set(e.source, []);
    outAdj.get(e.source).push(e.target);
    if (!inAdj.has(e.target)) inAdj.set(e.target, []);
    inAdj.get(e.target).push(e.source);
  }
  return { outAdj, inAdj };
}
// ---- the period in view -----------------------------------------------------------------
// The graph opens on what is new since the reader last looked. A look lasts until half an hour
// passes without the graph being open, so a reload or a quick return keeps the same period
// instead of declaring everything already seen. Times are epoch seconds.
const LOOK_GAP_SECONDS = 1800;
export function continueLook(saved, now) {
  if (!saved || !(saved.at > 0)) return { since: null, at: now }; // first visit: nothing to compare
  return { since: now - saved.at > LOOK_GAP_SECONDS ? saved.at : saved.since, at: now };
}
export function periodStart(period, look, now) {
  if (period === "all") return null;
  if (period === "week") return now - 7 * 86400;
  if (period === "last" && look.since) return look.since;
  return new Date(now * 1000).setHours(0, 0, 0, 0) / 1000; // today
}

// ---- live changes ----------------------------------------------------------------------
// One /graph/stream/deltas message is a LIST of {op, id}. Returns the ids it names, or null
// for a message that is not one.
export function changedIdsOf(data) {
  let deltas;
  try { deltas = JSON.parse(data); } catch { return null; }
  if (!Array.isArray(deltas)) return null;
  const changed = [], retired = [];
  for (const d of deltas) (d.op === "retired" ? retired : changed).push(d.id);
  return { changed, retired };
}
// Folds the answer to POST /graph/stream/objects into the graph this tab holds. `asked` is
// {ids, newIds, retired}; an asked-for id missing from the answer is no longer drawable and is
// dropped. Known nodes are updated in place so nothing holding one goes stale, except their
// position, which is only reported in `moved`: a focused graph is temporarily rearranged and
// its caller knows where the real position belongs.
export function mergeLiveObjects(nodesById, edges, asked, answer) {
  const fresh = new Map(answer.nodes.map((n) => [n.id, n]));
  const removed = new Set();
  for (const id of [...asked.ids, ...asked.newIds, ...asked.retired]) {
    if (!fresh.has(id) && nodesById.delete(id)) removed.add(id);
  }
  const added = [], moved = [];
  let restyled = false;
  for (const [id, n] of fresh) {
    const nd = nodesById.get(id);
    if (!nd) { const made = { communityCode: 0, ...n }; nodesById.set(id, made); added.push(made); continue; }
    // float32 on the wire of the snapshot, float64 here: compare with room for the rounding
    if (Math.abs(nd.x - n.x) > 0.01 || Math.abs(nd.y - n.y) > 0.01) moved.push({ id, x: n.x, y: n.y });
    if (nd.degree !== n.degree || nd.project !== n.project) restyled = true;
    nd.label = n.label; nd.degree = n.degree; nd.project = n.project; nd.statusFlag = n.statusFlag;
  }
  const key = (e) => `${e.source}|${e.target}|${e.type}`;
  const current = new Map(answer.edges.map((e) => [key(e), e]));
  const asksFrom = new Set([...asked.ids, ...asked.newIds]);
  const present = new Set();
  let edgesChanged = false;
  const kept = edges.filter((e) => {
    if (removed.has(e.source) || removed.has(e.target)) { edgesChanged = true; return false; }
    if (!asksFrom.has(e.source)) return true;
    const k = key(e);
    if (!current.has(k)) { edgesChanged = true; return false; }
    present.add(k);
    return true;
  });
  for (const [k, e] of current) {
    if (present.has(k) || !nodesById.has(e.source) || !nodesById.has(e.target)) continue;
    kept.push(e);
    edgesChanged = true;
    // the far end of a new edge is not itself a change the server announces
    for (const end of [e.source, e.target]) {
      const nd = fresh.has(end) ? null : nodesById.get(end);
      if (nd) nd.degree = (nd.degree || 0) + 1;
    }
  }
  return { added, removed, moved, restyled, edgesChanged, edges: edgesChanged ? kept : edges };
}
// bidirectional BFS, depth-limited (a widen control raises depth interactively rather than
// a hardcoded ceiling). Osiris convention: from_id = the dependent/newer fact, to_id = what
// it points at, so "upstream" follows outAdj (X.source -> target) and "downstream" follows
// the same relation reversed, via inAdj.
export function walkPath(outAdj, inAdj, startId, depth) {
  const seen = new Set([startId]);
  let frontier = [startId];
  for (let d = 0; d < depth && frontier.length; d++) {
    const next = [];
    for (const cur of frontier) {
      for (const t of outAdj.get(cur) || []) { if (!seen.has(t)) { seen.add(t); next.push(t); } }
      for (const t of inAdj.get(cur) || []) { if (!seen.has(t)) { seen.add(t); next.push(t); } }
    }
    frontier = next;
  }
  return seen;
}

// Which running agents get a ring: the sessions Home already reports (src/orchestrator/home.py),
// each with the Agent object the session mounted as, in the same three states Home shows.
// Ended sessions get none, and neither does a session Osiris cannot place on the map.
export const RING_STATES = new Set(["waiting", "working", "idle"]);
export function ringsFor(sessions) {
  const rings = [];
  for (const s of sessions || []) {
    if (s && s.object && RING_STATES.has(s.state)) {
      rings.push({ job: s.id, object: s.object, state: s.state, name: s.name });
    }
  }
  return rings;
}

// ---- GET /graph/stream wire decode (a JS twin of graph_stream.decode_snapshot) ---------
// 4-byte LE uint32 header length, that many bytes of UTF-8 JSON header, then the raw arrays
// back to back at the byte offsets the header's own `arrays` map names.
const _DTYPE_CTOR = { f: Float32Array, H: Uint16Array, B: Uint8Array, I: Uint32Array };
function decodeSnapshot(buf) {
  const dv = new DataView(buf);
  const headerLen = dv.getUint32(0, true);
  const headerBytes = new Uint8Array(buf, 4, headerLen);
  const header = JSON.parse(new TextDecoder().decode(headerBytes));
  const bodyStart = 4 + headerLen;
  const out = { ...header, arrays: undefined };
  for (const [name, meta] of Object.entries(header.arrays)) {
    const Ctor = _DTYPE_CTOR[meta.dtype];
    // typed-array views need an offset that's a multiple of their own element size. The wire
    // format packs arrays back to back with no padding, so a Float32/Uint32 view at a
    // non-4-aligned offset throws; slice+copy is the safe general case (arrays here are a
    // few hundred KB at most, not worth hand-padding the server's own byte layout for).
    const byteOff = bodyStart + meta.offset;
    const bytes = buf.slice(byteOff, byteOff + meta.length * Ctor.BYTES_PER_ELEMENT);
    out[name] = new Ctor(bytes);
  }
  return out;
}

// `fresh` asks the server for a snapshot built AFTER this request instead of its cached one
// (served at once, up to a few minutes old): used when this tab has just learned of a change the
// cached snapshot may not hold, or found the graph empty. The returned `watermark` is where the
// delta stream resumes, so nothing between the snapshot and now is missed.
async function fetchStreamSnapshot(fresh = false) {
  const buf = await fetch("/graph/stream" + (fresh ? "?fresh=1" : "")).then(
    (r) => r.arrayBuffer());
  const snap = decodeSnapshot(buf);
  const nodes = [];
  for (let i = 0; i < snap.count; i++) {
    nodes.push({
      id: snap.object_ids[i],
      type: snap.types[snap.type_code[i]],
      project: snap.projects[snap.project_code[i]],
      x: snap.x[i], y: snap.y[i],
      degree: snap.weight[i],
      statusFlag: snap.status_flag[i],
      // LINEAGES ARE TIME: epoch seconds, float32 on the wire (see graph_stream.py's own
      // docstring item 11); fine for a timeline spanning weeks/months/years, not sub-minute
      // precision.
      createdAt: snap.created_at ? snap.created_at[i] : 0,
      // COMMUNITY REGIONS: index-aligned, 0 = no real community (a small project, or a
      // Leiden-detected community too small to be a real project-refinement); comes from the
      // server's own graph_physics._detect_communities, unchanged, the same partition the
      // compact-arrangement layout is built on.
      communityCode: snap.community_code ? snap.community_code[i] : 0,
      // The header's own labels array (index-aligned to object_ids) is the label now,
      // computed server-side with the exact same per-type rule and 40-char truncation the
      // legibility pass specified. Falls back to a client-built string only if an older
      // snapshot lacks the field.
      label: snap.labels ? snap.labels[i] : undefined,
    });
  }
  // THE WIRE EDGE CLASSES FIX: the client's own STRUCTURAL_EDGE_TYPES table was never
  // anything but a fallback, but it ran 100% of the time; the code read `snap.edge_classes`,
  // a field the wire never actually sends. The real field is `link_type_class`,
  // index-aligned to `edge_types` the same way (values semantic/structural/container), which
  // is exactly why the browser marked authored_by/spawned_by "semantic" and drew them at
  // rest (6,413 authored_by edges over 20k units read as the yellow beam) while the header's
  // own link_type_class says authored_by is structural.
  // "container" (membership/containment, distinct from ordinary structural) used to
  // normalize to "structural" here; every existing check in this file only ever
  // distinguished "structural" from everything else, so collapsing it avoided special-casing
  // every call site. The lens panel asks for container as its own lens toggle, alongside
  // semantic/structural, kept distinct now; every call site that relied on container reading
  // as structural (isContainerFocus, containerMembersByType, the pathReachable one-hop widen
  // fallback) goes through isStructuralLike() instead, below, so their own behavior is
  // unchanged. Built once from the type vocabulary itself (edge_types), not per-edge, so a
  // type with zero edges in this snapshot still has a real effective class to report on the
  // debug API.
  const edgeClassByType = {};
  if (snap.edge_types) {
    for (let i = 0; i < snap.edge_types.length; i++) {
      const t = snap.edge_types[i];
      const cls = snap.link_type_class && snap.link_type_class[i];
      edgeClassByType[t] = cls || classOfEdgeType(t); // no header value -- the client fallback
    }
  }
  const edges = [];
  for (let i = 0; i < snap.edge_count; i++) {
    const type = (snap.edge_types && snap.edge_types[snap.edge_type_code[i]]) ?? snap.edge_type_code[i];
    const edgeClass = edgeClassByType[type] || classOfEdgeType(type);
    edges.push({
      source: snap.object_ids[snap.edge_src[i]],
      target: snap.object_ids[snap.edge_dst[i]],
      type, edgeClass,
    });
  }
  // THE LAST RENDERER killed LOD entirely; project_aggregates/type_aggregates/cluster_edges/
  // type_pair_edges still ride the same wire header. type_aggregates/cluster_edges/
  // type_pair_edges remain unread client-side, but the drawing tip reuses project_aggregates
  // as exactly the project geometry it needs (a real centroid plus exact
  // member-distance-bound radius per project, already computed server-side from the same
  // positions); it resolves its numeric project code back to a name off the same `projects`
  // table node.project already reads, rather than re-deriving anything. THE NAME, NEVER THE
  // SLUG: `projects[]` is the wire's own canonical string (repo:<name>); `canonical` keeps
  // the full thing for hover/identity, `name` is the reader-facing text this pseudo-node's
  // own label actually shows.
  const projectAggregates = (snap.project_aggregates || []).map((a) => ({
    name: Osiris.projectDisplayName(snap.projects[a.project]), canonical: snap.projects[a.project],
    count: a.count, cx: a.cx, cy: a.cy, radius: a.radius,
  }));
  // COMMUNITY REGIONS: `communities` is the server's own header table, the same shape as
  // project_aggregates/type_aggregates; one row per real (non-zero) community code, project
  // resolved back to a name off the same `projects` table projects already use, so a
  // community's own project membership is a plain string comparison, never a second id space
  // to reconcile. `projectName` is reader-facing (the name, never the slug) the same way
  // projectAggregates' own `name` above is.
  const communityAggregates = (snap.communities || []).map((c) => ({
    code: c.community, projectName: Osiris.projectDisplayName(snap.projects[c.project]),
    count: c.count, cx: c.cx, cy: c.cy, radius: c.radius,
  }));
  return { nodes, edges, edgeClassByType, projectAggregates, communityAggregates,
           watermark: snap.watermark };
}

// resolves DOM refs from a passed-in container map, falling back to the same fixed ids
// space.html's own standalone page has always used, letting console.js mount this against
// its own #cy-replacement markup while space.html keeps working unchanged.
function resolveContainer(container) {
  const byId = (id) => document.getElementById(id);
  return {
    wrap: (container && container.wrap) || byId("canvas-wrap"),
    labelsEl: (container && container.labels) || byId("labels"),
    statusEl: (container && container.status) || byId("status-line"),
    levelBadge: (container && container.levelBadge) || byId("graph-level-badge"),
    rightRail: (container && container.rightRail) || byId("right"),
    fitBtn: (container && container.fitBtn) || byId("fit-btn"),
    upBtn: (container && container.upBtn) || byId("up-btn"),
    legendBtn: (container && container.legendBtn) || byId("legend-btn"),
    legendPanel: (container && container.legendPanel) || byId("legend-panel"),
    backBtn: (container && container.backBtn) || byId("back-btn"),
    // TIP 1 AMENDMENT: "Widen" is retired -- depth is unlimited by default now ("until
    // roots"), so raising a capped depth is moot. The same button/id is repurposed as the
    // downstream toggle ("downstream is a toggle, off by default").
    downstreamBtn: (container && container.downstreamBtn) || byId("downstream-btn"),
    onFocus: (container && container.onFocus) || null, // (id) => void, shares selection with the table
  };
}

export async function initSpace(container) {
  const { wrap, labelsEl, statusEl, levelBadge, rightRail, fitBtn, upBtn,
    legendBtn, legendPanel, backBtn, downstreamBtn, onFocus } =
    resolveContainer(container);
  function setStatus(text) { statusEl.textContent = text; }

  const typeColors = await loadTypeColors();

  // ---- renderer / scene / camera -----------------------------------------------------
  // pixel ratio capped at 1.5 and antialias only below/at native DPR: AA is a real GPU cost
  // that scales with resolution, and stacking it on top of an already-high device pixel
  // ratio was part of what made a real laptop GPU choke on this scene (measured on an Iris
  // Xe box).
  const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
  const renderer = new THREE.WebGLRenderer({ antialias: dpr <= 1 });
  // three.js's ColorManagement converts every hex colour (THREE.Color.set('#8ab4f8')) from
  // sRGB into LINEAR space internally; without this, the renderer displays those linear
  // values as-is, reading systematically darker than the real colour.
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.setPixelRatio(dpr);
  renderer.setSize(wrap.clientWidth, wrap.clientHeight);
  wrap.appendChild(renderer.domElement);

  // A BLACK CANVAS IS NOT A LOADING STATE: the WebGL scene is a dark navy background
  // (0x0d1219) whether it holds thousands of nodes or none at all, and a freshly
  // installed graph's own objects are always unpositioned for the first few seconds
  // (the layout worker's own startup batch, see the delta-handler comment below) --
  // indistinguishable, to a newcomer's eye, from the product being simply broken. This
  // overlay is the only visible difference between the two.
  const emptyOverlay = document.createElement("div");
  emptyOverlay.style.cssText = "position:absolute;inset:0;display:none;align-items:center;" +
    "justify-content:center;text-align:center;padding:24px;pointer-events:none;" +
    "color:var(--muted,#8b949e);font-size:13px;line-height:1.5";
  emptyOverlay.textContent = "Positioning the graph… nodes appear here as the layout " +
    "worker places them, usually within a few seconds of startup.";
  wrap.appendChild(emptyOverlay);
  function updateEmptyOverlay(count) { emptyOverlay.style.display = count ? "none" : "flex"; }

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0d1219);
  const pickScene = new THREE.Scene();
  // THEME: the scene colours follow the console's tokens (theme.js picks light, dark or the OS
  // setting). Dark keeps the original navy canvas. Light renders the same additive density on
  // black into the HDR target and the tone-map pass draws it as ink on the paper colour; with
  // no HDR target (old GPU) the canvas just takes the paper colour.
  function themeIsLight() {
    return !!(window.OsirisTheme && window.OsirisTheme.effective() === "light");
  }
  function cssRgb(name, fallback) {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    const m = /^#([0-9a-f]{6})$/i.exec(v);
    return m ? parseInt(m[1], 16) : fallback;
  }
  function applyThemeToScene() {
    const light = themeIsLight();
    const paper = cssRgb("--panel", light ? 0xffffff : 0x0d1219);
    if (light) {
      scene.background = new THREE.Color(sceneTarget ? 0x000000 : paper);
    } else {
      scene.background = new THREE.Color(paper);
    }
    if (toneMapScene) {
      const u = toneMapScene.children[0].material.uniforms;
      u.uLight.value = light ? 1 : 0;
      u.uPaper.value.set(((paper >> 16) & 255) / 255, ((paper >> 8) & 255) / 255, (paper & 255) / 255);
    }
  }

  // THE LAST RENDERER: a per-pixel saturation cap (tone-map the additive pass) so overlap
  // reads as brightness and never as white. Additive blending alone can sum well past 1.0
  // per channel and hard-clip to flat white the moment enough points/edges overlap the same
  // pixel; a genuine HDR render target (HalfFloatType, values free to exceed 1.0) plus a
  // Reinhard tone-map full-screen pass (color / (color + 1), mathematically bounded in
  // [0, 1) for any non-negative input, no matter how many instances overlap) makes "never
  // white" a property of the math, not a heuristic. Falls back to rendering straight to the
  // canvas if the render target can't be created (an old GPU lacking float render-target
  // support); the additive brightness cap this buys is a real improvement, never a hard
  // requirement to render at all.
  let sceneTarget = null, toneMapScene = null, toneMapCamera = null;
  try {
    sceneTarget = new THREE.WebGLRenderTarget(1, 1, {
      type: THREE.HalfFloatType, depthBuffer: true, stencilBuffer: false,
    });
    toneMapCamera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    toneMapScene = new THREE.Scene();
    const toneMapMaterial = new THREE.ShaderMaterial({
      uniforms: {
        tDiffuse: { value: sceneTarget.texture },
        uLight: { value: 0 },
        uPaper: { value: new THREE.Vector3(1, 1, 1) },
      },
      depthTest: false, depthWrite: false,
      vertexShader: `
        varying vec2 vUv;
        void main() { vUv = uv; gl_Position = vec4(position, 1.0); }
      `,
      fragmentShader: `
        uniform sampler2D tDiffuse;
        uniform float uLight;
        uniform vec3 uPaper;
        varying vec2 vUv;
        void main() {
          vec3 color = texture2D(tDiffuse, vUv).rgb;
          if (uLight > 0.5) {
            // LIGHT THEME: the scene is still summed additively on black (density = how much
            // is drawn), then drawn as ink on paper: coverage is the same bounded Reinhard
            // curve on the brightest channel, and the ink keeps the summed hue at full
            // strength, a little deepened so it holds contrast on a light ground.
            float L = max(max(color.r, color.g), color.b);
            float cover = clamp(1.5 * L / (L + 1.0), 0.0, 1.0);
            vec3 hue = L > 0.00001 ? pow(color / L, vec3(1.0 / 2.2)) : vec3(0.0);
            gl_FragColor = vec4(mix(uPaper, hue * 0.78, cover), 1.0);
          } else {
            vec3 mapped = color / (color + vec3(1.0)); // Reinhard: bounded in [0,1) always
            gl_FragColor = vec4(mapped, 1.0);
          }
        }
      `,
    });
    toneMapScene.add(new THREE.Mesh(new THREE.PlaneGeometry(2, 2), toneMapMaterial));
  } catch (err) {
    console.error("tone-map render target unavailable, rendering without a saturation cap", err);
    sceneTarget = null;
  }
  function resizeSceneTarget() {
    if (!sceneTarget) return;
    sceneTarget.setSize(
      Math.max(1, Math.round(wrap.clientWidth * dpr)),
      Math.max(1, Math.round(wrap.clientHeight * dpr)));
  }

  // world extent depends entirely on the server's own layout heartbeat (deterministic hash
  // placement, piece A) and is not a fixed constant; a project-center hash can land
  // anywhere. fitToNodes() (below) frames the camera from the real loaded bbox instead of a
  // guessed number the moment the first snapshot lands, and Fit re-measures live rather than
  // resetting to a stale guess. minViewSize/maxViewSize are likewise derived from the real
  // fitted bbox, not the old hardcoded [8, 2000] clamp; that clamp predated the deterministic
  // layout and let one wheel tick snap a 259,779-unit-wide view down to 2,862 (a 90x jump
  // into a single dense group, which read as "zoom does not work").
  let viewSize = 1300;
  let minViewSize = 20, maxViewSize = 2000;
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 10);
  camera.position.set(0, 0, 5);
  camera.lookAt(0, 0, 0);
  function updateFrustum() {
    const a = wrap.clientWidth / wrap.clientHeight;
    camera.left = (-viewSize * a) / 2;
    camera.right = (viewSize * a) / 2;
    camera.top = viewSize / 2;
    camera.bottom = -viewSize / 2;
    camera.updateProjectionMatrix();
  }
  updateFrustum();
  resizeSceneTarget();
  // The picture must always be exactly as large as the space it is in: names are placed, and
  // clicks are read, by that space. It changes without the window changing (coming from Home,
  // hiding a side panel, dragging an edge), so the space itself is watched.
  const spaceWatch = new ResizeObserver(() => {
    if (!wrap.clientWidth || !wrap.clientHeight) return; // not on screen
    renderer.setSize(wrap.clientWidth, wrap.clientHeight);
    updateFrustum();
    resizeSceneTarget();
    edgeFadeUniforms.uViewportPx.value.set(wrap.clientWidth, wrap.clientHeight);
    markDirty();
  });

  // ---- render ON DEMAND: the render loop used to run every frame forever (rAF plus a 50ms
  // setTimeout fallback), even when browse isn't the active surface or the tab is hidden;
  // pure waste, and on top of the per-wheel-event instance-buffer rewrite this fix removes
  // below, it compounded into a real performance problem. Now a frame only renders when
  // something actually changed (camera move, data, focus, label pick); the loop stops
  // scheduling itself entirely once idle rather than polling at 20fps forever.
  let dirty = true, running = true, rafPending = false;
  // declared here, with the render state, because a frame can fire at any await during setup and
  // positionFocusRing runs in it: a const further down is not yet initialised at that point
  let focusRingEl = null;
  // positionLabels' own declutter state used to sit right next to positionLabels itself, far
  // below markDirty/renderIfDirty/forceRender, all of which can reach positionLabels
  // (forceRender directly; markDirty via its requestAnimationFrame(renderIfDirty) chain).
  // `positionLabels`/`overlapsPlaced` are function declarations (hoisted, callable from
  // anywhere in this scope from the first line), but `_placed` was a `const`, in the
  // temporal dead zone until its own line ran. An early forceRender() call (or, in a
  // headless/fake-timer test harness, an rAF firing sooner than a real browser's next paint)
  // reached positionLabels() before that line executed and threw "Cannot access '_placed'
  // before initialization" at its very first statement. Hoisted here, before every path that
  // can reach positionLabels, closes that window for good.
  const _placed = []; // [x0,y0,x1,y1] boxes already shown this frame
  const LABEL_W = 90, LABEL_H = 16, LABEL_GAP = 4;
  // labeledNodes/labelDivs/labelWidths/labelPickTimer/N_LABELS hit the identical TDZ class
  // as _placed above: positionLabels() (reachable the same way, from the same early
  // forceRender()/rAF paths) reads labeledNodes, and a `let` declared down near
  // positionLabels itself was still in the temporal dead zone on that first call. Hoisted
  // here for the same reason.
  const N_LABELS = 40;
  let labeledNodes = [];
  const labelDivs = new Map(); // node -> div, reused across frames instead of rebuilt
  const labelWidths = new Map(); // node -> real rendered px width, measured once at creation
  let labelPickTimer = null;
  // `w` defaults to LABEL_W for any caller that doesn't have a real measured width handy
  // (e.g. a synthetic probe); every real call site below always passes the label's own
  // cached labelWidths entry.
  const labelBoxes = []; // where each name was last drawn, for labelAt
  function overlapsPlaced(x, y, w = LABEL_W) {
    const x0 = x - w / 2, x1 = x + w / 2, y0 = y - LABEL_H, y1 = y;
    for (const b of _placed) {
      if (x0 < b[2] + LABEL_GAP && x1 > b[0] - LABEL_GAP && y0 < b[3] + LABEL_GAP && y1 > b[1] - LABEL_GAP) return true;
    }
    return false;
  }
  function markDirty() {
    dirty = true;
    if (!running || rafPending) return;
    rafPending = true;
    requestAnimationFrame(renderIfDirty);
  }
  // shared by the render-on-demand loop and the api's own forceRender debug hook -- one
  // place decides whether the tone-map pass runs, never duplicated.
  function renderScene() {
    if (sceneTarget) {
      if (window.__spaceWheelTiming) {
        const t0 = performance.now();
        renderer.setRenderTarget(sceneTarget);
        renderer.render(scene, camera);
        const t1 = performance.now();
        renderer.setRenderTarget(null);
        renderer.render(toneMapScene, toneMapCamera);
        console.debug("[wheel] renderScene: HDR pass", (t1 - t0).toFixed(2), "ms; tone-map pass", (performance.now() - t1).toFixed(2), "ms");
      } else {
        renderer.setRenderTarget(sceneTarget);
        renderer.render(scene, camera);
        renderer.setRenderTarget(null);
        renderer.render(toneMapScene, toneMapCamera);
      }
    } else {
      renderer.render(scene, camera);
    }
  }
  applyThemeToScene();
  function onThemeChange() {
    applyThemeToScene();
    // the fills carry a per-theme tone, so they are rebuilt, not just repainted
    try { buildProjectFillMeshes(); buildCommunityFills(); } catch (e) { /* not built yet */ }
    markDirty();
  }
  window.addEventListener("osiris-theme", onThemeChange);
  function renderIfDirty() {
    rafPending = false;
    if (!running || !dirty) return;
    // WHEEL HANG INSTRUMENTATION: temporary, gated behind window.__spaceWheelTiming;
    // per-stage performance.now() around the two costs a wheel tick actually pays for (this
    // render call, and positionLabels' own tail of drill/anchor/stub positioning), logged so
    // a single real tick's own cost is visible stage-by-stage rather than guessed at.
    if (window.__spaceWheelTiming) {
      const t0 = performance.now();
      renderScene();
      const t1 = performance.now();
      positionLabels();
      const t2 = performance.now();
      console.debug("[wheel] renderScene", (t1 - t0).toFixed(2), "ms; positionLabels", (t2 - t1).toFixed(2), "ms");
    } else {
      renderScene();
      positionLabels();
    }
    dirty = false;
  }
  function pause() { running = false; }
  function resume() { running = true; markDirty(); }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) pause(); else resume();
  });

  // WebGL context loss: a real load was once refused outright ("Web page caused context
  // loss and was blocked"), and a later tab vanished after a GPU reset Chrome then blocks
  // the page from reusing. preventDefault on loss keeps the browser from tearing the canvas
  // down permanently; rebuild GPU resources on restore instead of leaving a dead black
  // canvas or crashing the tab.
  renderer.domElement.addEventListener("webglcontextlost", (ev) => {
    ev.preventDefault();
    pause();
    setStatus("Graphics context lost. Recovering…");
  }, false);
  renderer.domElement.addEventListener("webglcontextrestored", () => {
    setStatus("Graphics context restored. Rebuilding…");
    if (idToNode.length) {
      buildScene(idToNode, edges);
      fitToNodes(idToNode);
      setStatus(`${idToNode.length} objects, ${edges.length} edges (recovered)`);
    }
    resume();
  }, false);

  let mesh = null, pickMesh = null, edgeLines = null, ribbonLines = null;
  let meshUniforms = null, pickUniforms = null;
  let visibleAttr = null;
  let idToNode = [];
  // one id->node index, rebuilt only when the node set itself changes (buildScene). Worth
  // the cost: rebuilding a 49k-entry Map costs ~15ms each, and focusObject used to build
  // four of them (ego layout, restore, path edges, camera fit) on every single click.
  let idById = new Map();
  // header taxonomy-pill type filters hide instances through the same per-instance aVisible
  // flag focus uses; empty means nothing filtered, everything shown.
  let hiddenNodeTypes = new Set();
  // THE LENS PANEL: two more reader-opt-OUT toggles alongside the legend's existing
  // node-type/edge-class/edge-type checkboxes; default false (shown), same "a reader's lens,
  // never a default hide" convention. Declared here, not down by their own build functions,
  // for the same TDZ-safety reason as every other early-block state this file already
  // collects (syncCommunityVisibility/buildHighDegreeBadges run during initSpace's own
  // synchronous setup, before a `let` declared near those functions' own definitions would
  // have executed yet).
  let communitiesHiddenByLens = false;
  let highDegreeBadgesHiddenByLens = false;
  // THE LENS PANEL: state on the URL hash so a view is shareable; one JSON blob under its
  // own hash param (never the whole hash, so other hash consumers keep their own space),
  // sorted arrays so two sessions with the same lens produce the same hash text, not just an
  // equivalent one. Read once at load (applyLensStateFromHash, before the first
  // buildScene/renderLegend), written after every toggle (renderLegend's own last line).
  // THE HASH-RESTORE FIX: a same-document navigation to a different #lens fragment never
  // re-runs this file's own init path, so a live hashchange listener (below, near the
  // initial buildScene call) reapplies the hash and rebuilds the same way a toggle does;
  // opening a shared link in an already-open tab now restores correctly too, not just a
  // genuinely fresh load.
  const LENS_HASH_PARAM = "lens";
  function readLensStateFromHash() {
    const params = new URLSearchParams(location.hash.replace(/^#/, ""));
    const raw = params.get(LENS_HASH_PARAM);
    if (!raw) return null;
    try {
      return JSON.parse(raw);
    } catch {
      return null;
    }
  }
  function writeLensStateToHash() {
    const state = {
      hiddenNodeTypes: [...hiddenNodeTypes].sort(),
      hiddenEdgeClasses: [...hiddenEdgeClasses].sort(),
      hiddenEdgeTypes: [...hiddenEdgeTypes].sort(),
      hideCommunities: communitiesHiddenByLens,
      hideHighDegree: highDegreeBadgesHiddenByLens,
    };
    const params = new URLSearchParams(location.hash.replace(/^#/, ""));
    params.set(LENS_HASH_PARAM, JSON.stringify(state));
    history.replaceState(null, "", `#${params.toString()}`);
  }
  function applyLensStateFromHash() {
    const state = readLensStateFromHash();
    if (!state) return;
    hiddenNodeTypes.clear();
    for (const t of state.hiddenNodeTypes || []) hiddenNodeTypes.add(t);
    hiddenEdgeClasses.clear();
    for (const c of state.hiddenEdgeClasses || []) hiddenEdgeClasses.add(c);
    hiddenEdgeTypes.clear();
    for (const t of state.hiddenEdgeTypes || []) hiddenEdgeTypes.add(t);
    communitiesHiddenByLens = !!state.hideCommunities;
    highDegreeBadgesHiddenByLens = !!state.hideHighDegree;
  }
  // The header's repo selector drives the same aVisible flag through this sibling set;
  // nd.project (already carried on every node since the snapshot's own project_code lookup,
  // line ~148) is the field it filters on, empty means nothing filtered, everything shown.
  let hiddenProjects = new Set();
  // THE DRILL: ids a project-filter stub click revealed, without unhiding the project
  // itself, so this stays a narrow override, never merged into hiddenProjects. Reset
  // whenever the filter itself changes (setHiddenProjects).
  let revealedStubIds = new Set();
  // THE READING LAYER, part B: FOCUS = PATH LENS. SELECT (a plain click) and FOCUS
  // (double-click, Enter, or the inspector's Focus button) are two different acts;
  // selectedId just shows the inspector, while pathFocusId/pathReachable are the real
  // path-lens state (only non-empty while an actual focus is active).
  let selectedId = null;
  // A click only selects: the object keeps its place, its direct links draw bright, and the rest
  // dims. `selNeighbors` is who it links to directly; `selectionLines` is the bright overlay.
  const SELECT_DIM = 0.22;
  let selNeighbors = new Set();
  let selectionLines = null;
  const undoStack = []; // the state before each step, newest last: Back and Esc pop it
  let connectionsBase = null; // how deep the undo stack was when the connections view opened
  const unplacedLabels = new Map(); // a name for a selected object that has no dot yet
  let pathFocusId = null;
  let pathReachable = new Set();
  let focusStack = [];
  // The trail: {id, open} per step, most recent last. `open` is which group was unfolded there, so
  // going back shows the step as it was left. Clearing the focus returns to the map and keeps the
  // trail, so Back undoes a stray click; the next focus started from the map begins a new one.
  let mapView = null; // where the camera was on the map before the focus
  let frameCeil = 0; // how far out the wheel may go in a framed view; maxViewSize itself sets the layout's scale and must not drift
  // THE DRILL: cross-project anchor click targets. Declared here (not next to
  // buildProjectObjectIndex/buildProjectAnchors further down) because buildScene calls
  // buildProjectObjectIndex() on every load; a `let` declared below buildScene's own call
  // site is still in its temporal dead zone at that point, a real crash-on-every-load bug
  // live verification caught (ReferenceError: Cannot access 'projectObjectByName' before
  // initialization).
  let projectObjectByName = new Map(); // "repo:foo" -> that SoftwareProject object's own id
  // shared world->screen scratch vector for every per-frame div-positioning pass (labels,
  // drill entries, project anchors, project stubs), same TDZ reasoning as
  // projectObjectByName above: positionDrillDivs/positionProjectAnchors/
  // positionProjectStubs are all reachable during a container focus called well before a
  // declaration placed down near positionLabels would have run. One shared instance is also
  // just correct: it's pure per-call scratch, never carries state between calls.
  const _screenV = new THREE.Vector3();

  function disposeCurrent() {
    for (const m of [mesh, pickMesh, edgeLines, ribbonLines]) {
      if (!m) continue;
      scene.remove(m); pickScene.remove(m);
      m.geometry.dispose();
      if (Array.isArray(m.material)) m.material.forEach((x) => x.dispose());
      else m.material.dispose();
    }
    mesh = pickMesh = edgeLines = ribbonLines = null;
  }

  // THE LAST RENDERER: points at a constant screen size in px on a steep degree curve
  // (~2px leaf, ~8px@100 links, ~16px@1000, ~32px@10000; no world-unit sizing, no 48px cap).
  // A full circle back to this file's own original pre-legibility-pass scheme (aRadiusPx *
  // uWorldPerPx, a constant screen size regardless of zoom); what changed since is the
  // curve, not the mechanism: px = 2 * degree^log10(2) hits all four anchors exactly
  // (degree 1 -> 2px, 100 -> 8px, 1,000 -> 16px, 10,000 -> 32px, verified algebraically:
  // d^log10(2) = 10^(log10(d)*log10(2)) = 2^log10(d), so at d=10^k the curve is exactly
  // 2*2^k), left uncapped past that; no world-unit sizing, no LOD tiers standing in for a
  // floor once zoomed out (LOD is killed entirely).
  const DEGREE_PX_BASE = 2;
  const DEGREE_PX_EXPONENT = Math.log10(2); // ≈0.30103
  function nodeScreenPx(nd) {
    return DEGREE_PX_BASE * Math.pow(Math.max(nd.degree || 0, 1), DEGREE_PX_EXPONENT);
  }
  function worldPerPx() { return viewSize / wrap.clientHeight; }

  // DENSITY NOT DISCS: every object draws at every zoom as an additive point sprite, so a
  // project far out is a haze whose brightness is its count. `additive` is true for the draw
  // mesh only, never the pick mesh; GPU picking decodes an exact RGB-encoded instance id out
  // of the render target, which additive blending would corrupt the moment two picked
  // instances' colours overlap in that tiny readback, so the pick mesh stays fully opaque.
  // THE LAST RENDERER caps overall saturation with a tone-map post-process pass instead (see
  // makeToneMapPass below) rather than a per-instance opacity ceiling, so raw additive
  // brightness here can exceed 1.0 without a hard per-material alpha limiting it.
  const NODE_POINT_OPACITY = 0.85;
  function makeInstancedCircleMaterial(opts) {
    const additive = !!(opts && opts.additive);
    const uniforms = { uWorldPerPx: { value: worldPerPx() } };
    const matOpts = { vertexColors: true };
    if (additive) {
      Object.assign(matOpts, {
        transparent: true, opacity: NODE_POINT_OPACITY,
        depthWrite: false, blending: THREE.AdditiveBlending,
      });
    }
    const mat = new THREE.MeshBasicMaterial(matOpts);
    mat.onBeforeCompile = (shader) => {
      shader.uniforms.uWorldPerPx = uniforms.uWorldPerPx;
      shader.vertexShader =
        "attribute float aRadiusPx;\nattribute float aVisible;\n" +
        "uniform float uWorldPerPx;\n" + shader.vertexShader;
      shader.vertexShader = shader.vertexShader.replace(
        "#include <begin_vertex>",
        "#include <begin_vertex>\n\ttransformed *= aRadiusPx * uWorldPerPx * aVisible;"
      );
    };
    mat.customProgramCacheKey = () => "circleInstancedScreenPx";
    return { material: mat, uniforms };
  }

  // THE READING LAYER, part A: edges fade by screen length, not by zoom level; a long line
  // crossing most of the view (two groups that happen to be linked) reads as noise, while a
  // short local one is the actual signal. Same GPU-uniform discipline as node sizing: each
  // vertex carries the other endpoint's world position too (`otherPosition`), so the vertex
  // shader can project both ends to screen pixels and compute the segment's own on-screen
  // length using nothing but modelViewMatrix/projectionMatrix, already updated by three.js
  // every frame for free. No per-zoom CPU work, no material.opacity scalar to keep in sync
  // (replaces the old viewSize-based updateEdgeStyle entirely).
  // THE LAST RENDERER: an edge draws only when both ends are visible, no structural-hop
  // exception, with an alpha floor (~0.06) so any drawn edge is faintly visible. uMinAlpha
  // raised from 0.04 to that floor; the earlier density-scale multiplier (uDensityScale) is
  // gone, overall saturation is now bounded by the tone-map post-process pass
  // (makeToneMapPass) instead of thinning every edge's own alpha by how many are on screen.
  const edgeFadeUniforms = {
    uViewportPx: { value: new THREE.Vector2(wrap.clientWidth, wrap.clientHeight) },
    uMaxFadePx: { value: 320 },
    uMinAlpha: { value: 0.06 },
    uMaxAlpha: { value: 0.5 },
  };
  function makeEdgeFadeMaterial() {
    return new THREE.ShaderMaterial({
      uniforms: edgeFadeUniforms,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      vertexShader: `
        attribute vec3 color;
        attribute vec3 otherPosition;
        uniform vec2 uViewportPx;
        uniform float uMaxFadePx;
        uniform float uMinAlpha;
        uniform float uMaxAlpha;
        varying vec3 vColor;
        varying float vAlpha;
        void main() {
          vColor = color;
          vec4 clip = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
          vec4 otherClip = projectionMatrix * modelViewMatrix * vec4(otherPosition, 1.0);
          vec2 pxA = (clip.xy / clip.w * 0.5 + 0.5) * uViewportPx;
          vec2 pxB = (otherClip.xy / otherClip.w * 0.5 + 0.5) * uViewportPx;
          float screenLen = distance(pxA, pxB);
          vAlpha = mix(uMaxAlpha, uMinAlpha, clamp(screenLen / uMaxFadePx, 0.0, 1.0));
          gl_Position = clip;
        }
      `,
      fragmentShader: `
        varying vec3 vColor;
        varying float vAlpha;
        void main() { gl_FragColor = vec4(vColor, vAlpha); }
      `,
    });
  }

  // THE DRAWING TIP: nothing hidden, nothing drawn twice. Caps and hides (structural hidden
  // by default) were the old answer to graph density; this tip replaces the answer, not just
  // the renderer. Membership is a fill (a project fill), the two universal fans are
  // high-degree objects with a count, every other edge draws at rest (same-project as a
  // line, cross-project aggregated into a per-(project,project,type) ribbon that resolves to
  // individual lines once that specific ribbon's own endpoints are far enough apart on
  // screen). Confirmed by two numbers-first spikes this model builds on: this
  // project/ribbon/high-degree-object model measured at frame 0.77ms with exact accounting,
  // and a separate check confirming high-degree objects are already excluded as membership
  // containers, not a separate concern for this renderer.
  //
  // THE PROJECT FILL MODEL: `projectFills` is project_aggregates (already computed
  // server-side, a real centroid plus exact member-distance-bound radius per project, no new
  // query). `PROJECT_FILL_TYPES` are the five membership link types (the original four plus
  // `owned_by`), never drawn as lines at all; the project fill is the membership claim,
  // drawn once as a filled region instead of once per member as a spoke. `highDegreeTargets`
  // are the two universal-fan targets, found data-driven (the single node receiving the most
  // edges of that type), not hardcoded by canonical id. Every edge landing on a high-degree
  // target's own target, of that target's own type, is excluded from line-drawing and folded
  // into that node's own badge count instead.
  const PROJECT_FILL_TYPES = new Set(["in_repo", "works_in", "holds", "member_of", "owned_by"]);
  const HIGH_DEGREE_EDGE_TYPES = ["acts_for", "authored_by"];
  let projectFills = []; // [{name, count, cx, cy, radius}]
  let projectFillByName = new Map();
  let highDegreeTargets = {}; // {acts_for: {id,count}|null, authored_by: {id,count}|null}
  let ribbons = []; // [{a, b, type, count}] -- a/b are project names, a <= b
  let ribbonsResolvedKeys = new Set(); // "a|b|type" keys currently resolved to individual lines
  let projectLabelCandidates = []; // pseudo-nodes for pickLabels' own shared budget, below
  // THE STORYLINE: declared here, well before fitToNodes' own initial synchronous call site
  // (below) reads storylineActive via syncStorylineAxis; the exact TDZ crash class
  // projectLabelCandidates above already hit once; see renderStoryline's
  // own docstring, further down, for what these actually mean.
  let storylineActive = false;
  let storylineChainIds = new Set();
  let storylineSubAgentOf = new Map();
  let storylineTickOf = new Map();
  let storylineMinT = 0, storylineMaxT = 1, storylineAxisWidthWorld = 1;
  let storylineLines = null;
  let storylineAxisEntries = []; // [{t, x, y, div}]
  let storylineMaxSubrowOffsetPx = 0; // deepest sub-agent arc offset (raw px) used this render (THE SPAWN ROW)
  // COMMUNITY REGIONS: declared here for the same reason as the storyline state just above;
  // syncCommunityVisibility (further down) is read from fitToNodes' own initial synchronous
  // call site, well before this point in the file would otherwise execute a `let` declared
  // near its own function.
  let communities = []; // [{code, projectName, count, cx, cy, radius}]
  let communityByCode = new Map();
  let communityRegionsVisible = false;
  let communityRibbons = []; // [{a, b, type, count}] -- a/b are community codes, a <= b
  let communityRibbonsResolvedKeys = new Set();
  let communityLabelCandidates = [];
  let communityMeshGroup = null;
  function ribbonKey(r) { return `${r.a}|${r.b}|${r.type}`; }
  function findHighDegreeTarget(type) {
    const counts = new Map();
    for (const e of edges) { if (e.type === type) counts.set(e.target, (counts.get(e.target) || 0) + 1); }
    let bestId = null, bestN = 0;
    for (const [id, n] of counts) { if (n > bestN) { bestN = n; bestId = id; } }
    return bestId ? { id: bestId, count: bestN } : null;
  }
  function buildProjectFillModel(projectAggregates, edgeList) {
    projectFills = projectAggregates || [];
    projectFillByName = new Map(projectFills.map((d) => [d.name, d]));
    edges = edgeList; // findHighDegreeTarget reads the module-level `edges` closure
    highDegreeTargets = {};
    for (const t of HIGH_DEGREE_EDGE_TYPES) highDegreeTargets[t] = findHighDegreeTarget(t);
    // the real per-project-pair aggregation (computeRibbons) needs idById, not built yet
    // at this fetch/parse stage; deferred to buildRibbonLines, called after buildScene.
    ribbonsResolvedKeys = new Set();
    buildProjectLabelCandidates();
  }
  function computeRibbons() {
    const counts = new Map(); // "a|b|type" -> count
    const meta = new Map();
    for (const e of edges) {
      if (PROJECT_FILL_TYPES.has(e.type)) continue;
      const lm = highDegreeTargets[e.type];
      if (lm && e.target === lm.id) continue;
      const na = idById.get(e.source), nb = idById.get(e.target);
      if (!na || !nb || na.project === nb.project) continue; // same-project: drawn individually
      const [a, b] = na.project <= nb.project ? [na.project, nb.project] : [nb.project, na.project];
      if (!projectFillByName.has(a) || !projectFillByName.has(b)) continue;
      const key = `${a}|${b}|${e.type}`;
      counts.set(key, (counts.get(key) || 0) + 1);
      meta.set(key, { a, b, type: e.type });
    }
    ribbons = [...counts.entries()]
      .map(([key, count]) => ({ ...meta.get(key), count }))
      .sort((x, y) => y.count - x.count);
    return ribbons;
  }
  // THE PER-RIBBON RESOLVE: resolving per ribbon by its own screen-space centroid distance,
  // not one global viewSize scalar. "Nothing drawn twice" needs a ribbon never co-drawn
  // beside the lines it summarises, either (a) hierarchy-routed splines that separate on
  // zoom, or (b) a strict LOD swap, one or the other per ribbon, never both. Picked (b): a
  // ribbon in `ribbonsResolvedKeys` is dropped from the ribbon mesh entirely and its own
  // edges draw as individual lines instead; a ribbon not in the set draws only in the ribbon
  // mesh. edgeAccounting()'s own line/ribbon counts are exactly this swap, verified live
  // never double-counting the same edge either way.
  //
  // An earlier single median-radius-derived threshold flipped every ribbon at once
  // regardless of how far apart its own two projectFills actually sit; a ribbon between two
  // adjacent small projectFills resolved at the exact same zoom step as one spanning the
  // whole graph. Each ribbon's own two project centroids are projected to real screen pixels
  // (the same camera.project convention positionHighDegreeBadges already uses); a ribbon
  // resolves once its own on-screen centroid distance crosses the threshold. Recomputed on
  // the same deliberate-step cadence buildEdgeLines' other callers already follow (a zoom
  // step or a camera fit, never per pointermove), cheap, and consistent with "rebuild on a
  // deliberate step, never per frame."
  const RIBBON_RESOLVE_SCREEN_PX = 900;
  function projectFillScreenPx(d) {
    _screenV.set(d.cx, d.cy, 0).project(camera);
    return { x: (_screenV.x * 0.5 + 0.5) * wrap.clientWidth, y: (-_screenV.y * 0.5 + 0.5) * wrap.clientHeight };
  }
  function computeResolvedRibbonKeys() {
    const resolved = new Set();
    for (const r of ribbons) {
      const da = projectFillByName.get(r.a), db = projectFillByName.get(r.b);
      if (!da || !db) continue;
      const pa = projectFillScreenPx(da), pb = projectFillScreenPx(db);
      if (Math.hypot(pa.x - pb.x, pa.y - pb.y) > RIBBON_RESOLVE_SCREEN_PX) resolved.add(ribbonKey(r));
    }
    return resolved;
  }
  function ribbonKeySetsEqual(a, b) {
    if (a.size !== b.size) return false;
    for (const k of a) if (!b.has(k)) return false;
    return true;
  }
  // "accounting exact": every live edge counted into exactly one of fill/highDegree/line/
  // ribbon; a live-verification receipt hook, not consulted by the renderer itself.
  function edgeAccounting() {
    let fill = 0, highDegree = 0, line = 0, ribbon = 0, communityRibbon = 0, other = 0;
    for (const e of edges) {
      if (PROJECT_FILL_TYPES.has(e.type)) { fill++; continue; }
      const lm = highDegreeTargets[e.type];
      // THE LENS PANEL: a hidden badge still isn't "gone"; its own edges just draw (and
      // count) as ordinary lines instead, same "nothing hidden" promise the community bucket
      // below already keeps under its own visibility gate.
      if (lm && e.target === lm.id) {
        if (highDegreeBadgesHiddenByLens) { line++; } else { highDegree++; }
        continue;
      }
      const na = idById.get(e.source), nb = idById.get(e.target);
      if (na && nb && na.project !== nb.project &&
        projectFillByName.has(na.project) && projectFillByName.has(nb.project)) {
        const a = na.project <= nb.project ? na.project : nb.project;
        const b = na.project <= nb.project ? nb.project : na.project;
        if (ribbonsResolvedKeys.has(`${a}|${b}|${e.type}`)) line++; else ribbon++;
        continue;
      }
      // The same swap one level down, only live once communities are actually visible
      // (mid zoom); below that, this bucket stays empty and every same-project edge counts
      // as an ordinary "line", matching what's actually drawn.
      if (communityRegionsVisible && na && nb && na.project === nb.project &&
        na.communityCode && nb.communityCode && na.communityCode !== nb.communityCode) {
        const ca = na.communityCode <= nb.communityCode ? na.communityCode : nb.communityCode;
        const cb = na.communityCode <= nb.communityCode ? nb.communityCode : na.communityCode;
        if (communityRibbonsResolvedKeys.has(`${ca}|${cb}|${e.type}`)) line++; else communityRibbon++;
        continue;
      }
      if (na && nb) { line++; continue; }
      other++; // an endpoint missing from idById -- should never happen, disclosed not hidden
    }
    return { total: edges.length, fill, highDegree, line, ribbon, communityRibbon, other,
      accounted: fill + highDegree + line + ribbon + communityRibbon + other };
  }
  // recomputes the resolved set and rebuilds ONLY when it actually changed -- same
  // "rebuild on a deliberate step, not per frame" discipline as syncRibbonResolve's own
  // callers (a zoom step, a camera fit), never wired to pointermove/pan.
  function syncRibbonResolve() {
    if (!ribbons.length) return;
    const resolved = computeResolvedRibbonKeys();
    if (ribbonKeySetsEqual(resolved, ribbonsResolvedKeys)) return;
    ribbonsResolvedKeys = resolved;
    buildEdgeLines(idToNode, edges);
    buildRibbonLines();
    markDirty();
  }
  const RIBBON_ALPHA_FLOOR = 0.25;
  function buildRibbonLines() {
    if (ribbonLines) { scene.remove(ribbonLines); ribbonLines.geometry.dispose(); ribbonLines.material.dispose(); ribbonLines = null; }
    computeRibbons();
    // "nothing drawn twice": a ribbon that has resolved to individual lines this frame is
    // redundant geometry -- drop it from the ribbon mesh entirely rather than layering both.
    const unresolved = ribbons.filter((r) => !ribbonsResolvedKeys.has(ribbonKey(r)));
    if (!unresolved.length) return;
    const positions = new Float32Array(unresolved.length * 6);
    const otherPositions = new Float32Array(unresolved.length * 6);
    const colors = new Float32Array(unresolved.length * 6);
    const maxCount = Math.max(...unresolved.map((r) => r.count));
    const ec = new THREE.Color();
    let vi = 0;
    for (const r of unresolved) {
      const da = projectFillByName.get(r.a), db = projectFillByName.get(r.b);
      if (!da || !db) continue;
      // Reinhard-shaped brightness by count, same convention as the bundled-curve alpha
      // falloff (BUNDLE_ALPHA_FLOOR) elsewhere in this file -- baked into vertex color
      // since LineBasicMaterial has no per-vertex width/alpha attribute.
      const bright = Math.max(RIBBON_ALPHA_FLOOR, Math.log1p(r.count) / Math.log1p(maxCount));
      ec.set(colorForEdgeType(r.type)).multiplyScalar(bright);
      positions[vi] = da.cx; positions[vi + 1] = da.cy; positions[vi + 2] = -0.2;
      otherPositions[vi] = db.cx; otherPositions[vi + 1] = db.cy; otherPositions[vi + 2] = -0.2;
      vi += 3;
      positions[vi] = db.cx; positions[vi + 1] = db.cy; positions[vi + 2] = -0.2;
      otherPositions[vi] = da.cx; otherPositions[vi + 1] = da.cy; otherPositions[vi + 2] = -0.2;
      vi += 3;
      colors[vi - 6] = ec.r; colors[vi - 5] = ec.g; colors[vi - 4] = ec.b;
      colors[vi - 3] = ec.r; colors[vi - 2] = ec.g; colors[vi - 1] = ec.b;
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions.subarray(0, vi), 3));
    geo.setAttribute("otherPosition", new THREE.BufferAttribute(otherPositions.subarray(0, vi), 3));
    geo.setAttribute("color", new THREE.BufferAttribute(colors.subarray(0, vi), 3));
    ribbonLines = new THREE.LineSegments(geo, makeEdgeFadeMaterial());
    scene.add(ribbonLines);
  }
  // THE PROJECT LABEL BUDGET: project labels earn their place by size, one shared label
  // budget with object labels, declutter with the same overlapsPlaced, small projectFills
  // under a threshold unlabelled at rest and folded into an "other" wash. Project labels no
  // longer own a permanent div per project (an earlier always-on per-project label divs
  // approach); they compete for the same N_LABELS slots and the same overlapsPlaced
  // declutter pass pickLabels/positionLabels already run for object labels, entered as
  // label-pool candidates (see pickLabels' own PROJECT_LABEL_MIN_COUNT gate and
  // positionLabels' own project-label pass). `projectFillMeshGroup` (the fill geometry
  // itself) is unaffected; every project still fills, labelled or not; only the text is
  // budget-gated, and an unlabelled small project is what "folded into an 'other' wash"
  // means here: its fill alone, unlabeled, reads as background texture rather than a named
  // place.
  const PROJECT_LABEL_MIN_COUNT = 8; // below this member count, a project never labels at rest
  let projectFillMeshGroup = null;
  function buildProjectFillMeshes() {
    if (projectFillMeshGroup) { scene.remove(projectFillMeshGroup); projectFillMeshGroup = null; }
    if (!projectFills.length) return;
    projectFillMeshGroup = new THREE.Group();
    const dc = new THREE.Color("#2a3f5f");
    if (themeIsLight()) dc.set("#58a6ff").multiplyScalar(0.3); // ink on paper: a wash, never a block
    for (const d of projectFills) {
      const geo = new THREE.CircleGeometry(Math.max(d.radius, 1), 32);
      const mat = new THREE.MeshBasicMaterial({ color: dc, transparent: true, opacity: 0.14, depthWrite: false });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.set(d.cx, d.cy, -0.5); // behind both edges and nodes
      projectFillMeshGroup.add(mesh);
    }
    scene.add(projectFillMeshGroup);
  }
  let highDegreeBadgeEntries = []; // [{id, type, div}]
  function buildHighDegreeBadges() {
    for (const e of highDegreeBadgeEntries) e.div.remove();
    highDegreeBadgeEntries = [];
    // THE LENS PANEL: the lens's own hide, no divs at all, same "rare, deliberate rebuild"
    // convention every other legend checkbox already uses (not a per-frame CSS hide).
    // buildEdgeLines/edgeAccounting's own highDegreeBadgesHiddenByLens checks are what keep
    // those edges drawn as ordinary lines instead of vanishing outright.
    if (highDegreeBadgesHiddenByLens) return;
    for (const t of HIGH_DEGREE_EDGE_TYPES) {
      const lm = highDegreeTargets[t];
      if (!lm) continue;
      const div = document.createElement("div");
      div.className = "lod-glyph-label";
      const nd = idById.get(lm.id);
      // plain words: "asuramaya wrote 11,048", never the raw edge name
      const who = (nd ? labelTextFor(nd) : "this object").replace(/^\d+\+/, "");
      const n = lm.count.toLocaleString();
      div.textContent = t === "authored_by" ? `${who} wrote ${n}` : `${n} act for ${who}`;
      labelsEl.appendChild(div);
      highDegreeBadgeEntries.push({ id: lm.id, type: t, div });
    }
  }
  function positionHighDegreeBadges() {
    for (const e of highDegreeBadgeEntries) {
      const nd = idById.get(e.id);
      if (!nd) continue;
      e.div.hidden = !nodeVisible(nd); // a total belongs to its object: neither shows alone
      if (e.div.hidden) continue;
      _screenV.set(nd.x || 0, nd.y || 0, 0).project(camera);
      e.div.style.left = `${(_screenV.x * 0.5 + 0.5) * wrap.clientWidth}px`;
      e.div.style.top = `${(-_screenV.y * 0.5 + 0.5) * wrap.clientHeight}px`;
    }
  }

  // COMMUNITY REGIONS: at mid zoom inside a project, each community is a labelled region
  // refined from the project fill, never replacing it. The server's own `communities`
  // header table is the same Leiden partition its compact-arrangement layout is already
  // built on: reused, never re-derived. Nested inside the project model, not a peer of it: a
  // community only ever exists within one project (a small project never has one at all,
  // community_code stays 0 for every one of its members), so every community-level check
  // below runs on top of an edge/node that already passed its own project-level check
  // first.
  const COMMUNITY_LABEL_MIN_COUNT = 20; // below this member count, a community never labels
  function buildCommunityModel(communityAggregates) {
    communities = communityAggregates || [];
    communityByCode = new Map(communities.map((c) => [c.code, c]));
    communityRibbonsResolvedKeys = new Set();
    communityLabelCandidates = communities
      .filter((c) => c.count >= COMMUNITY_LABEL_MIN_COUNT)
      .map((c) => ({
        __isCommunity: true, id: `community:${c.code}`, name: `${c.projectName} · community ${c.code}`,
        x: c.cx, y: c.cy, degree: c.count,
      }));
    computeCommunityZoomViewSize();
  }
  // "AT MID ZOOM": a single global viewSize gate (not per-community -- the ask is "zoomed
  // into roughly a project's own scale," a whole-view state, not a per-region one) --
  // the median community radius is the same "one outlier project dominates the extent"
  // defence THE DRAWING TIP's own spike used for its first (later replaced) ribbon
  // threshold, reused here because visibility genuinely IS a single yes/no at this zoom,
  // unlike ribbon resolution (which stays per-ribbon, computeResolvedCommunityRibbonKeys
  // below).
  let communityZoomViewSize = 0;
  function computeCommunityZoomViewSize() {
    if (!communities.length) { communityZoomViewSize = 0; return; }
    const radii = communities.map((c) => c.radius).sort((a, b) => a - b);
    communityZoomViewSize = radii[Math.floor(radii.length / 2)] * 3;
  }
  function buildCommunityFills() {
    if (communityMeshGroup) { scene.remove(communityMeshGroup); communityMeshGroup = null; }
    if (!communities.length) return;
    communityMeshGroup = new THREE.Group();
    const cc = new THREE.Color("#3a2f5f"); // a distinct, warmer tone from the project fill's
    if (themeIsLight()) cc.set("#bc8cff").multiplyScalar(0.4); // ink on paper: a wash
    for (const c of communities) {          // #2a3f5f -- nesting must read visually, not just logically
      const geo = new THREE.CircleGeometry(Math.max(c.radius, 1), 24);
      const mat = new THREE.MeshBasicMaterial({ color: cc, transparent: true, opacity: 0.22, depthWrite: false });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.set(c.cx, c.cy, -0.45); // between the project fill (-0.5) and edges (-0.1)
      communityMeshGroup.add(mesh);
    }
    communityMeshGroup.visible = communityRegionsVisible;
    scene.add(communityMeshGroup);
  }
  function computeCommunityRibbons() {
    const counts = new Map(); // "a|b|type" -> count
    const meta = new Map();
    for (const e of edges) {
      if (PROJECT_FILL_TYPES.has(e.type)) continue;
      const lm = highDegreeTargets[e.type];
      if (lm && e.target === lm.id) continue;
      const na = idById.get(e.source), nb = idById.get(e.target);
      if (!na || !nb || na.project !== nb.project) continue; // community ribbons are SAME-project only
      const ca = na.communityCode, cb = nb.communityCode;
      if (!ca || !cb || ca === cb) continue; // same-community: drawn individually, like same-project
      const [a, b] = ca <= cb ? [ca, cb] : [cb, ca];
      const key = `${a}|${b}|${e.type}`;
      counts.set(key, (counts.get(key) || 0) + 1);
      meta.set(key, { a, b, type: e.type });
    }
    communityRibbons = [...counts.entries()]
      .map(([key, count]) => ({ ...meta.get(key), count }))
      .sort((x, y) => y.count - x.count);
    return communityRibbons;
  }
  // per-ribbon screen-distance resolve, same convention as computeResolvedRibbonKeys:
  // ribbons between communities resolve the same way project ribbons do.
  function pointScreenPx(x, y) {
    _screenV.set(x, y, 0).project(camera);
    return { x: (_screenV.x * 0.5 + 0.5) * wrap.clientWidth, y: (-_screenV.y * 0.5 + 0.5) * wrap.clientHeight };
  }
  function computeResolvedCommunityRibbonKeys() {
    const resolved = new Set();
    if (!communityRegionsVisible) return resolved; // hidden entirely below mid zoom
    for (const r of communityRibbons) {
      const ca = communityByCode.get(r.a), cb = communityByCode.get(r.b);
      if (!ca || !cb) continue;
      const pa = pointScreenPx(ca.cx, ca.cy), pb = pointScreenPx(cb.cx, cb.cy);
      if (Math.hypot(pa.x - pb.x, pa.y - pb.y) > RIBBON_RESOLVE_SCREEN_PX) resolved.add(ribbonKey(r));
    }
    return resolved;
  }
  let communityRibbonLines = null;
  function buildCommunityRibbonLines() {
    if (communityRibbonLines) {
      scene.remove(communityRibbonLines);
      communityRibbonLines.geometry.dispose();
      communityRibbonLines.material.dispose();
      communityRibbonLines = null;
    }
    computeCommunityRibbons();
    const unresolved = communityRegionsVisible
      ? communityRibbons.filter((r) => !communityRibbonsResolvedKeys.has(ribbonKey(r)))
      : []; // never drawn at all below mid zoom: the plain same-project line covers it
    if (!unresolved.length) return;
    const positions = new Float32Array(unresolved.length * 6);
    const otherPositions = new Float32Array(unresolved.length * 6);
    const colors = new Float32Array(unresolved.length * 6);
    const maxCount = Math.max(...unresolved.map((r) => r.count));
    const ec = new THREE.Color();
    let vi = 0;
    for (const r of unresolved) {
      const ca = communityByCode.get(r.a), cb = communityByCode.get(r.b);
      if (!ca || !cb) continue;
      const bright = Math.max(RIBBON_ALPHA_FLOOR, Math.log1p(r.count) / Math.log1p(maxCount));
      ec.set(colorForEdgeType(r.type)).multiplyScalar(bright);
      positions[vi] = ca.cx; positions[vi + 1] = ca.cy; positions[vi + 2] = -0.15;
      otherPositions[vi] = cb.cx; otherPositions[vi + 1] = cb.cy; otherPositions[vi + 2] = -0.15;
      vi += 3;
      positions[vi] = cb.cx; positions[vi + 1] = cb.cy; positions[vi + 2] = -0.15;
      otherPositions[vi] = ca.cx; otherPositions[vi + 1] = ca.cy; otherPositions[vi + 2] = -0.15;
      vi += 3;
      colors[vi - 6] = ec.r; colors[vi - 5] = ec.g; colors[vi - 4] = ec.b;
      colors[vi - 3] = ec.r; colors[vi - 2] = ec.g; colors[vi - 1] = ec.b;
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions.subarray(0, vi), 3));
    geo.setAttribute("otherPosition", new THREE.BufferAttribute(otherPositions.subarray(0, vi), 3));
    geo.setAttribute("color", new THREE.BufferAttribute(colors.subarray(0, vi), 3));
    communityRibbonLines = new THREE.LineSegments(geo, makeEdgeFadeMaterial());
    scene.add(communityRibbonLines);
  }
  // recomputes visibility + the resolved set, rebuilding only when either actually changed,
  // same "deliberate step, never per frame" discipline as syncRibbonResolve.
  function syncCommunityVisibility() {
    if (!communities.length) return;
    const wasVisible = communityRegionsVisible;
    // THE LENS PANEL: the lens toggle is a hard AND on top of the zoom gate; hidden means
    // hidden regardless of scale, same call site either way (a checkbox change re-invokes
    // this function directly, so the existing wasVisible/resolvedChanged early-return
    // already covers "did anything actually change" for both triggers).
    communityRegionsVisible = !communitiesHiddenByLens &&
      communityZoomViewSize > 0 && viewSize < communityZoomViewSize;
    const resolved = computeResolvedCommunityRibbonKeys();
    const resolvedChanged = !ribbonKeySetsEqual(resolved, communityRibbonsResolvedKeys);
    if (wasVisible === communityRegionsVisible && !resolvedChanged) return;
    communityRibbonsResolvedKeys = resolved;
    if (communityMeshGroup) communityMeshGroup.visible = communityRegionsVisible;
    buildEdgeLines(idToNode, edges);
    buildCommunityRibbonLines();
    if (wasVisible !== communityRegionsVisible) scheduleLabelPick(); // label pool membership changed
    markDirty();
  }

  // legend state: which edge classes/types are hidden from the base render. Structural used
  // to be hidden by default under the old "not drawn at rest" rule; THE DRAWING TIP retires
  // that rule outright: nothing hidden, caps and hides are escape hatches. Structural edges
  // that aren't already folded into a project fill or a high-degree badge (the five newer
  // types: recorded_by, owned_by [also a fill type], admitted_by, vendor_of) now draw at
  // rest same as anything else; the legend remains how a reader opts back out.
  const hiddenEdgeClasses = new Set();
  const hiddenEdgeTypes = new Set();
  // Focus hides unreachable nodes and edges: an edge whose endpoint is currently invisible
  // (focus-unreachable or type-filtered, same aVisible flag applyDim maintains) is dropped
  // from the base layer too, not just faded; the bright path overlay (updatePathEdges) draws
  // the reachable ones on top regardless.
  function nodeVisible(nd) {
    if (!nd) return false;
    if (hiddenNodeTypes.has(nd.type)) return false;
    // THE DRILL: revealedStubIds overrides a project's own hidden state for the specific
    // nodes a stub click revealed, without unhiding the project itself, only this one path.
    if (hiddenProjects.size > 0 && hiddenProjects.has(nd.project) && !revealedStubIds.has(nd.id)) return false;
    if (pathFocusId && nd.id !== pathFocusId && !pathReachable.has(nd.id)) return false;
    return true;
  }
  // THE LAST RENDERER: an edge draws only when both ends are visible, no structural-hop
  // exception. Every prior tier/budget/bundling mechanism (an earlier LOD cutoff, an earlier
  // density scale, an earlier cross-group Bezier bundling) is gone: one universal rule,
  // straight lines, nodeVisible on both ends, same at every zoom.
  function buildEdgeLines(nodes, edgeList) {
    if (edgeLines) { scene.remove(edgeLines); edgeLines.geometry.dispose(); edgeLines.material.dispose(); edgeLines = null; }
    const byId = new Map(nodes.map((nd) => [nd.id, nd]));
    // THE DRAWING TIP: project-fill types never draw as individual lines at all (the fill is
    // the claim); a high-degree target's own incoming edges of its own type fold into that
    // node's badge count instead of a spoke; a cross-project edge of any other type is
    // represented once, either as a ribbon (its own key not yet in ribbonsResolvedKeys) or
    // individually (its own ribbon has resolved), never both, per "nothing drawn twice."
    const visible = edgeList.filter((e) => {
      if (PROJECT_FILL_TYPES.has(e.type)) return false;
      const lm = highDegreeTargets[e.type];
      // THE LENS PANEL: hiding the badge falls through to an ordinary line, never
      // to the project/community ribbon logic below (a high-degree type's edges were never
      // part of any ribbon aggregate -- computeRibbons excludes them unconditionally, badge
      // shown or not -- so routing them through that swap here would misclassify them).
      if (lm && e.target === lm.id) {
        if (!highDegreeBadgesHiddenByLens) return false;
        return !hiddenEdgeClasses.has(e.edgeClass) && !hiddenEdgeTypes.has(e.type) &&
          nodeVisible(byId.get(e.source)) && nodeVisible(byId.get(e.target));
      }
      const na = byId.get(e.source), nb = byId.get(e.target);
      if (na && nb && na.project !== nb.project &&
        projectFillByName.has(na.project) && projectFillByName.has(nb.project)) {
        const a = na.project <= nb.project ? na.project : nb.project;
        const b = na.project <= nb.project ? nb.project : na.project;
        if (!ribbonsResolvedKeys.has(`${a}|${b}|${e.type}`)) return false;
      } else if (communityRegionsVisible && na && nb && na.project === nb.project &&
        na.communityCode && nb.communityCode && na.communityCode !== nb.communityCode) {
        // A same-project edge refines one level further once the
        // reader is zoomed to community scale -- the same "line unless the ribbon hasn't
        // resolved" swap, one level down, only checked at all when communities are
        // actually showing (never below mid zoom, where the plain same-project line
        // this `else` skips is exactly right).
        const ca = na.communityCode <= nb.communityCode ? na.communityCode : nb.communityCode;
        const cb = na.communityCode <= nb.communityCode ? nb.communityCode : na.communityCode;
        if (!communityRibbonsResolvedKeys.has(`${ca}|${cb}|${e.type}`)) return false;
      }
      return !hiddenEdgeClasses.has(e.edgeClass) && !hiddenEdgeTypes.has(e.type) &&
        nodeVisible(byId.get(e.source)) && nodeVisible(byId.get(e.target));
    });
    const positions = new Float32Array(visible.length * 6);
    const otherPositions = new Float32Array(visible.length * 6);
    const edgeColors = new Float32Array(visible.length * 6);
    const ec = new THREE.Color();
    let vi = 0;
    for (const e of visible) {
      const na = byId.get(e.source), nb = byId.get(e.target);
      if (!na || !nb) continue;
      // colour-coded by relationship type: no link-type palette exists server-side, so a
      // stable hash-to-hue keeps a given edge type the same colour across reloads without
      // inventing new server state.
      ec.set(colorForEdgeType(e.type));
      if (outsidePeriod(na) && outsidePeriod(nb)) ec.multiplyScalar(PERIOD_DIM);
      const ax = na.x || 0, ay = na.y || 0, bx = nb.x || 0, by = nb.y || 0;
      positions[vi] = ax; positions[vi + 1] = ay; positions[vi + 2] = -0.1;
      otherPositions[vi] = bx; otherPositions[vi + 1] = by; otherPositions[vi + 2] = -0.1;
      vi += 3;
      positions[vi] = bx; positions[vi + 1] = by; positions[vi + 2] = -0.1;
      otherPositions[vi] = ax; otherPositions[vi + 1] = ay; otherPositions[vi + 2] = -0.1;
      vi += 3;
      edgeColors[vi - 6] = ec.r; edgeColors[vi - 5] = ec.g; edgeColors[vi - 4] = ec.b;
      edgeColors[vi - 3] = ec.r; edgeColors[vi - 2] = ec.g; edgeColors[vi - 1] = ec.b;
    }
    const edgeGeo = new THREE.BufferGeometry();
    edgeGeo.setAttribute("position", new THREE.BufferAttribute(positions.subarray(0, vi), 3));
    edgeGeo.setAttribute("otherPosition", new THREE.BufferAttribute(otherPositions.subarray(0, vi), 3));
    edgeGeo.setAttribute("color", new THREE.BufferAttribute(edgeColors.subarray(0, vi), 3));
    edgeLines = new THREE.LineSegments(edgeGeo, makeEdgeFadeMaterial());
    scene.add(edgeLines);
    renderLegend(edgeList, nodes);
    markDirty();
  }

  // legend: lists every class + type actually present in the loaded data, checkbox per row,
  // toggling straight into hiddenEdgeClasses/hiddenEdgeTypes and rebuilding the edge
  // geometry; a legend toggle is a rare, deliberate act, never a per-frame cost. Node types
  // sit alongside edge classes, driving the same aVisible flag the header taxonomy pills
  // drive (setHiddenTypes); either control moves the one underlying filter.
  function renderLegend(edgeList, nodeList) {
    if (!legendPanel) return;
    const classOf = new Map();
    for (const e of edgeList) classOf.set(e.type, e.edgeClass);
    const byClass = { semantic: [], structural: [], container: [] };
    for (const [type, cls] of classOf) (byClass[cls] || (byClass[cls] = [])).push(type);
    for (const k of Object.keys(byClass)) byClass[k].sort();
    const nodeTypes = [...new Set((nodeList || []).map((nd) => nd.type))].sort();

    const classRow = (cls) => {
      const checked = hiddenEdgeClasses.has(cls) ? "" : "checked";
      const count = (byClass[cls] || []).length;
      return `<label class="legend-row legend-class"><input type="checkbox" data-legend-class="${cls}" ${checked} /> <strong>${cls}</strong> <span class="o-faint">(${count})</span></label>`;
    };
    const typeRow = (type) => {
      const checked = hiddenEdgeTypes.has(type) ? "" : "checked";
      const esc = String(type).replace(/"/g, "&quot;");
      return `<label class="legend-row legend-type"><input type="checkbox" data-legend-type="${esc}" ${checked} /> <span class="legend-swatch" style="background:${colorForEdgeType(type)}"></span>${esc}</label>`;
    };
    const nodeTypeRow = (type) => {
      const checked = hiddenNodeTypes.has(type) ? "" : "checked";
      const esc = String(type).replace(/"/g, "&quot;");
      return `<label class="legend-row legend-node-type"><input type="checkbox" data-legend-node-type="${esc}" ${checked} /> <span class="legend-swatch" style="background:${typeColors.get(type) || "#6e7681"}"></span>${esc}</label>`;
    };
    // THE LENS PANEL: two more opt-OUT rows past the edge/node type checkboxes above, same
    // convention (checked = shown, the default), same rebuild-on-toggle discipline, just
    // gating a mesh/badge group instead of hiddenEdgeClasses/Types.
    const lensRow = (key, label, checked) =>
      `<label class="legend-row legend-lens"><input type="checkbox" data-legend-lens="${key}" ${checked ? "checked" : ""} /> ${label}</label>`;
    legendPanel.innerHTML =
      `<div class="legend-row legend-class"><strong>node types</strong></div>` +
      nodeTypes.map(nodeTypeRow).join("") +
      classRow("semantic") + (byClass.semantic || []).map(typeRow).join("") +
      classRow("structural") + (byClass.structural || []).map(typeRow).join("") +
      classRow("container") + (byClass.container || []).map(typeRow).join("") +
      `<div class="legend-row legend-class"><strong>lens</strong></div>` +
      lensRow("communities", "communities", !communitiesHiddenByLens) +
      lensRow("highDegree", "high-degree objects", !highDegreeBadgesHiddenByLens);

    legendPanel.querySelectorAll("[data-legend-node-type]").forEach((el) => {
      el.addEventListener("change", () => {
        const type = el.dataset.legendNodeType;
        if (el.checked) hiddenNodeTypes.delete(type); else hiddenNodeTypes.add(type);
        applyDim();
        buildEdgeLines(idToNode, edges);
        scheduleLabelPick(); // review flaw #5
      });
    });
    legendPanel.querySelectorAll("[data-legend-class]").forEach((el) => {
      el.addEventListener("change", () => {
        const cls = el.dataset.legendClass;
        if (el.checked) hiddenEdgeClasses.delete(cls); else hiddenEdgeClasses.add(cls);
        buildEdgeLines(idToNode, edges);
      });
    });
    legendPanel.querySelectorAll("[data-legend-type]").forEach((el) => {
      el.addEventListener("change", () => {
        const type = el.dataset.legendType;
        if (el.checked) hiddenEdgeTypes.delete(type); else hiddenEdgeTypes.add(type);
        buildEdgeLines(idToNode, edges);
      });
    });
    legendPanel.querySelectorAll("[data-legend-lens]").forEach((el) => {
      el.addEventListener("change", () => {
        const key = el.dataset.legendLens;
        if (key === "communities") {
          communitiesHiddenByLens = !el.checked;
          syncCommunityVisibility();
        } else if (key === "highDegree") {
          highDegreeBadgesHiddenByLens = !el.checked;
          buildHighDegreeBadges();
          buildEdgeLines(idToNode, edges);
        }
        // syncCommunityVisibility bails out before reaching buildEdgeLines/renderLegend's
        // own writeLensStateToHash call when this graph has zero communities at all
        // (communities.length === 0) -- the toggle's own state must still reach the hash
        // even then, so this doesn't rely on that indirect path alone.
        writeLensStateToHash();
      });
    });
    writeLensStateToHash();
  }
  if (legendBtn && legendPanel) {
    legendBtn.addEventListener("click", () => { legendPanel.hidden = !legendPanel.hidden; });
  }

  function buildScene(nodes, edges) {
    disposeCurrent();
    idToNode = nodes;
    idById = new Map(nodes.map((nd) => [nd.id, nd]));
    buildProjectObjectIndex(); // THE DRILL: project-anchor click targets, kept current

    const n = nodes.length;
    const geo = new THREE.CircleGeometry(1, 10);
    // this three.js build's fragment shader only multiplies by vColor (and so only shows
    // instanceColor) when USE_COLOR/USE_COLOR_ALPHA is defined, which is driven by a
    // geometry-level `color` attribute, not instanceColor alone. The vertex shader computes
    // the right colour into vColor but the fragment shader silently drops it without this,
    // rendering flat black regardless of instanceColor.
    geo.setAttribute("color", new THREE.Float32BufferAttribute(
      new Float32Array(geo.attributes.position.count * 3).fill(1), 3));
    const radiusAttr = new THREE.InstancedBufferAttribute(new Float32Array(Math.max(n, 1)), 1);
    geo.setAttribute("aRadiusPx", radiusAttr); // shared by mesh + pickMesh, same geometry instance
    visibleAttr = new THREE.InstancedBufferAttribute(new Float32Array(Math.max(n, 1)).fill(1), 1);
    geo.setAttribute("aVisible", visibleAttr); // per-instance hide, updated in place by applyDim

    const built = makeInstancedCircleMaterial({ additive: true });
    const mat = built.material;
    meshUniforms = built.uniforms;
    mesh = new THREE.InstancedMesh(geo, mat, Math.max(n, 1));
    mesh.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(Math.max(n, 1) * 3), 3);

    const builtPick = makeInstancedCircleMaterial();
    const pickMat = builtPick.material;
    pickUniforms = builtPick.uniforms;
    pickMesh = new THREE.InstancedMesh(geo, pickMat, Math.max(n, 1));
    pickMesh.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(Math.max(n, 1) * 3), 3);

    const dummy = new THREE.Object3D();
    const color = new THREE.Color();
    const idColor = new THREE.Color();
    for (let i = 0; i < n; i++) {
      const nd = nodes[i];
      nd.radiusPx = nodeScreenPx(nd);
      radiusAttr.setX(i, nd.radiusPx);
      visibleAttr.setX(i, 1);
      // sizing more intuitive where high-degree nodes stand out without obfuscating smaller
      // nodes: a bigger circle can still sit behind a smaller one drawn later in the same
      // z-plane; give every node a tiny z bias proportional to its own radius so the
      // important (bigger) ones are always nearer the camera and never occluded.
      // Scale stays 1 here deliberately; the shader (aRadiusPx * uWorldPerPx) owns sizing.
      dummy.position.set(nd.x || 0, nd.y || 0, nd.radiusPx * 0.002);
      dummy.scale.setScalar(1);
      dummy.updateMatrix();
      mesh.setMatrixAt(i, dummy.matrix);
      pickMesh.setMatrixAt(i, dummy.matrix);
      color.set(typeColors.get(nd.type) || "#6e7681");
      mesh.instanceColor.setXYZ(i, color.r, color.g, color.b);
      const id = i + 1;
      idColor.setRGB((id & 0xff) / 255, ((id >> 8) & 0xff) / 255, ((id >> 16) & 0xff) / 255);
      pickMesh.instanceColor.setXYZ(i, idColor.r, idColor.g, idColor.b);
    }
    radiusAttr.needsUpdate = true;
    mesh.instanceMatrix.needsUpdate = true;
    pickMesh.instanceMatrix.needsUpdate = true;
    scene.add(mesh);
    pickScene.add(pickMesh);

    buildProjectFillMeshes();
    buildHighDegreeBadges();
    buildRibbonLines(); // needs idById, built above -- first real call after buildProjectFillModel
    buildCommunityFills();
    buildCommunityRibbonLines(); // needs idById too, same reason
    buildEdgeLines(nodes, edges);
    applyDim();
    markDirty();
  }

  // Focus hides unreachable nodes outright (per-instance aVisible flag), never a dim.
  // Reachable-but-not-focused nodes stay visible at their normal type colour (still legible
  // as part of the path); the focused node alone gets the accent colour. A type hidden via
  // the header/legend filter (hiddenNodeTypes) is invisible regardless of focus state.
  // THE PERIOD: what is new in the chosen period keeps its colour and the rest of the map stays
  // where it is, dimmed. A focus is its own question, so nothing is dimmed inside one.
  // Drawing is additive and tens of thousands of objects overlap, so a dim that looks right on
  // one dot still sums to a glare. New objects also get a minimum size: most are the smallest
  // dots there are, having had no time to gather relationships.
  const PERIOD_DIM = 0.03, PERIOD_MIN_PX = 5;
  const LOOK_KEY = "osiris.graph.look";
  const nowSeconds = () => Date.now() / 1000;
  const look = continueLook((() => {
    try { return JSON.parse(localStorage.getItem(LOOK_KEY)); } catch { return null; }
  })(), nowSeconds());
  function saveLook() {
    look.at = nowSeconds();
    try { localStorage.setItem(LOOK_KEY, JSON.stringify(look)); } catch { /* private window */ }
  }
  saveLook();
  setInterval(() => { if (running) saveLook(); }, 60000);
  let period = look.since ? "last" : "today";
  let periodSince = periodStart(period, look, nowSeconds());
  function outsidePeriod(nd) {
    return !pathFocusId && periodSince != null && !(nd.createdAt > periodSince);
  }
  const periodBar = document.createElement("div");
  periodBar.className = "graph-period";
  periodBar.style.cssText = "position:absolute;left:14px;bottom:68px;z-index:10;display:flex;" +
    "gap:6px;align-items:center;font-size:12px;color:var(--muted);background:var(--panel);" +
    "border:1px solid var(--border2);border-radius:9px;padding:4px 10px 4px 4px";
  const periodButtons = new Map();
  for (const [key, text] of [["last", "Since you last looked"], ["today", "Today"],
    ["week", "This week"], ["all", "Everything"]]) {
    if (key === "last" && !look.since) continue;
    const btn = document.createElement("button");
    btn.className = "iconbtn";
    btn.textContent = text;
    if (key === "last") btn.title = new Date(look.since * 1000).toLocaleString();
    btn.addEventListener("click", () => setPeriod(key));
    periodButtons.set(key, btn);
    periodBar.appendChild(btn);
  }
  const periodCount = document.createElement("span");
  periodBar.appendChild(periodCount);
  wrap.parentElement.appendChild(periodBar);
  function setPeriod(key) {
    period = key;
    periodSince = periodStart(key, look, nowSeconds());
    applyDim();
    buildEdgeLines(idToNode, edges);
    scheduleLabelPick();
  }
  function updatePeriodBar() {
    // the toolbar is Fit, Back and Legend; "what came after" only means something in the
    // connections view, so it only shows there
    levelBadge.hidden = true;
    if (downstreamBtn) downstreamBtn.hidden = !pathFocusId;
    periodBar.style.display = pathFocusId || !idToNode.length ? "none" : "flex";
    for (const [key, btn] of periodButtons) {
      btn.setAttribute("aria-pressed", String(key === period));
      btn.style.borderColor = key === period ? "var(--accent)" : "";
      btn.style.color = key === period ? "var(--text)" : "";
    }
    if (periodSince == null) { periodCount.textContent = ""; return; }
    let fresh = 0;
    for (const nd of idToNode) if (nd.createdAt > periodSince) fresh++;
    periodCount.textContent = fresh
      ? `${fresh.toLocaleString()} new of ${idToNode.length.toLocaleString()}` : "nothing new";
  }

  function applyDim() {
    if (!mesh) return;
    updatePeriodBar();
    const color = new THREE.Color();
    const focused = !!pathFocusId;
    const selectionOn = !!selectedId && idById.has(selectedId);
    for (let i = 0; i < idToNode.length; i++) {
      const nd = idToNode[i];
      const typeHidden = hiddenNodeTypes.has(nd.type);
      const projectHidden = hiddenProjects.size > 0 && hiddenProjects.has(nd.project) &&
        !revealedStubIds.has(nd.id);
      const focusHidden = focused && nd.id !== pathFocusId && !pathReachable.has(nd.id);
      visibleAttr.setX(i, (typeHidden || projectHidden || focusHidden) ? 0 : 1);
      if (!focused && periodSince != null && nd.radiusPx < PERIOD_MIN_PX &&
          visibleAttr.getX(i) && !outsidePeriod(nd)) visibleAttr.setX(i, PERIOD_MIN_PX / nd.radiusPx);
      color.set(typeColors.get(nd.type) || "#6e7681");
      if (focused && nd.id === pathFocusId) color.set("#58a6ff");
      else if (nd.id === selectedId) color.set("#58a6ff");
      else if (outsidePeriod(nd)) color.multiplyScalar(PERIOD_DIM);
      if (selectionOn && nd.id !== selectedId && !selNeighbors.has(nd.id)) color.multiplyScalar(SELECT_DIM);
      mesh.instanceColor.setXYZ(i, color.r, color.g, color.b);
    }
    mesh.instanceColor.needsUpdate = true;
    visibleAttr.needsUpdate = true;
    markDirty();
  }

  // the header taxonomy pills' own type filter (SELECTED_ENTITY_TYPES in console.js) drives
  // this, called with the full set of types that should stay hidden (console.js translates
  // its own allowlist semantics before calling). The legend's own node-type checkboxes
  // (renderLegend, below) call this too, so both controls drive the exact same aVisible flag
  // rather than two independent mechanisms.
  function setHiddenTypes(types) {
    hiddenNodeTypes.clear(); // in place, like hiddenEdgeClasses/hiddenEdgeTypes
    for (const t of types || []) hiddenNodeTypes.add(t);
    applyDim();
    buildEdgeLines(idToNode, edges);
    scheduleLabelPick(); // labels never re-picked on a filter change before this fix
    // THE FILTER-FIT FIX: a filter change refits the camera to what's now actually visible;
    // the camera used to just sit wherever it was, which reads as a black screen when the
    // old view center falls inside newly-hidden content.
    fitToNodes(visibleNodesForFit());
  }

  // the header's repo pill's own sibling to setHiddenTypes above; same "caller hands the
  // full hidden set, translated from whatever allowlist/selection semantics that caller
  // owns" convention (console.js's selectRepos()/applyRepoFilter() do the
  // selected-repos-to-hidden-repos translation, same shape toggleEntityType already does for
  // types).
  function setHiddenProjects(projects) {
    hiddenProjects = new Set(projects || []);
    // THE DRILL: a fresh filter change starts from a clean reveal state; a stub reveal was
    // scoped to the old filter's own boundary, not guaranteed to still make sense against a
    // new one.
    revealedStubIds = new Set();
    applyDim();
    buildEdgeLines(idToNode, edges);
    buildProjectStubs();
    // THE LAST RENDERER (measured leak): a project filter hides points, edges and labels of
    // hidden projects completely. applyDim/buildEdgeLines already gate points/edges via
    // nodeVisible; labels are a separate pool (pickLabels) that needs its own re-pick to
    // drop a just-hidden project's own labels immediately, not on the next debounced
    // pan/zoom.
    scheduleLabelPick();
    // THE FILTER-FIT FIX: a live review once found the canvas rendered fully black until
    // Fit; the camera used to just sit wherever it was before the filter, which reads as a
    // black screen when the old view center falls inside newly-hidden content. Refit to the
    // now-visible set immediately.
    fitToNodes(visibleNodesForFit());
  }

  async function loadTypeColors() {
    const cat = await fetch("/schema").then((r) => r.json());
    const m = new Map();
    for (const t of cat.object_types) m.set(t.name, t.color || "#6e7681");
    return m;
  }

  // frames the camera around the real bounding box of whatever's currently loaded; the
  // fixed viewSize=1300 default this used to reset to was measured against the old
  // force-relax layout's small extent and reads as "zoomed into one dense group" against the
  // newer deterministic hash-placement layout, whose extent can run tens of thousands of
  // world units wide depending on how far apart two project hashes land.
  // THE FILTER-FIT FIX: a live review once found the canvas rendered fully black until Fit,
  // and Fit must fit the visible set, not the whole graph. fitToNodes itself stays a pure
  // bbox-over-a-list function (still used for the initial whole-graph load and
  // context-restore, where "the whole graph" is the visible set); this is what both the Fit
  // button and a filter change now pass it, instead of raw idToNode.
  function visibleNodesForFit() {
    return idToNode.filter(nodeVisible);
  }
  // Frames a box so every part of it is on screen: both axes are checked against the real
  // aspect (viewSize is the height), the zoom ceiling grows to allow it, and a margin keeps
  // names clear of the toolbar and trail along the top.
  function frameBox(minX, maxX, minY, maxY, { min = 400, pad = 40, labelPx = 0, topPx = 0, botPx = 0 } = {}) {
    // names hang off the right of their dot and above it: `labelPx` is the width they need on
    // the right, `topPx` the strip under the toolbar and trail, `botPx` the strip above the
    // table drawer; all of it must fit on screen too
    const W = wrap.clientWidth, H = Math.max(1, wrap.clientHeight);
    const w = maxX - minX + pad, h = maxY - minY + pad;
    const roomX = Math.max(80, W * 0.94 - labelPx), roomY = Math.max(60, H * 0.96 - topPx - botPx);
    viewSize = Math.max(min, (h * H) / roomY, (w * H) / roomX);
    frameCeil = Math.max(frameCeil, viewSize * 2); // see zoomAt: the layout's scale stays put
    const wpp = viewSize / H;
    camera.position.x = (minX + maxX) / 2 + (labelPx * wpp) / 2 - 20 * wpp;
    camera.position.y = (minY + maxY) / 2 + ((topPx - botPx) * wpp) / 2;
    updateFrustum();
    camera.updateMatrixWorld(true); // projections below read it before the next render
    rescaleForZoom();
  }
  // After a view is built and its names are on screen, measure them and, if any sits outside
  // the usable area, zoom out and re-centre until they all fit. The framing above is only an
  // estimate of how wide the names are; this is the check on what is really drawn.
  function settleFrame(topPx = 70, botPx = 40) {
    const W = wrap.clientWidth, H = wrap.clientHeight, m = 12;
    for (let pass = 0; pass < 6; pass++) {
      pickLabels();
      positionLabels();
      positionEgoGroups();
      const base = wrap.getBoundingClientRect();
      let l = Infinity, r = -Infinity, t = Infinity, b = -Infinity;
      for (const d of labelsEl.children) {
        if (d.hidden || !d.offsetParent) continue;
        const q = d.getBoundingClientRect();
        if (!q.width) continue;
        l = Math.min(l, q.left - base.left); r = Math.max(r, q.right - base.left);
        t = Math.min(t, q.top - base.top); b = Math.max(b, q.bottom - base.top);
      }
      // the dots count too: a name is only picked for a dot already inside the view, so a
      // dot out of frame has no name to measure yet; its name hangs about 110px either side
      for (const rid of pathReachable) {
        const nd = idById.get(rid);
        if (!nd || !nodeVisible(nd)) continue;
        _screenV.set(nd.x || 0, nd.y || 0, 0).project(camera);
        const x = (_screenV.x * 0.5 + 0.5) * W, y = (-_screenV.y * 0.5 + 0.5) * H;
        l = Math.min(l, x - 110); r = Math.max(r, x + 110); t = Math.min(t, y - 28); b = Math.max(b, y + 8);
      }
      if (!Number.isFinite(l)) return;
      const fits = l >= m && r <= W - m && t >= topPx - 20 && b <= H - botPx + 20;
      if (window.__spaceDebugSettle) (window.__settleLog ||= []).push({ pass, l, r, t, b, W, H, fits, vs: viewSize });
      if (fits) return;
      const wpp = viewSize / H;
      const ty = (topPx + (H - botPx)) / 2;
      camera.position.x += ((l + r) / 2 - W / 2) * wpp;
      camera.position.y -= ((t + b) / 2 - ty) * wpp;
      const scale = Math.max((r - l) / (W - 2 * m), (b - t) / (H - topPx - botPx + 40), 1) * 1.06;
      viewSize *= scale;
      frameCeil = Math.max(frameCeil, viewSize * 2); // see zoomAt: the layout's scale stays put
      updateFrustum();
      camera.updateMatrixWorld(true);
      rescaleForZoom();
      positionEgoGroups();
    }
  }
  function fitToNodes(list) {
    // THE 98TH-PERCENTILE FIT FIX: a handful of far outliers in the visible set stretched
    // the exact min/max bbox enough that the actual group sat in one corner at a
    // much-too-zoomed-out view (measured live: osiris at 67 wpp). Trim the outermost 1% on
    // each axis before framing; still the real bbox, just not held hostage by a few stray
    // points.
    const xs = [], ys = [];
    for (const nd of list) {
      if (nd.x == null || nd.y == null) continue;
      xs.push(nd.x); ys.push(nd.y);
    }
    if (!xs.length) return;
    xs.sort((a, b) => a - b);
    ys.sort((a, b) => a - b);
    const lo = Math.floor(xs.length * 0.01);
    const hi = Math.max(lo, Math.ceil(xs.length * 0.99) - 1);
    const minX = xs[lo], maxX = xs[hi], minY = ys[lo], maxY = ys[hi];
    camera.position.x = (minX + maxX) / 2;
    camera.position.y = (minY + maxY) / 2;
    // viewSize is the height in view; in a space taller than wide, the width is what runs out
    const aspect = wrap.clientWidth / wrap.clientHeight || 1;
    const span = Math.max((maxX - minX) / Math.min(1, aspect), maxY - minY, 0);
    viewSize = Math.max(30, span * 1.1 + 40);
    // the wheel clamp's own bounds, derived from this fit's real span, not a guess: a floor
    // small enough to inspect one dense group, a ceiling about 2x the whole fitted graph so
    // "zoom out" can't run away past anything meaningful.
    minViewSize = 20;
    maxViewSize = Math.max(span * 2, 200);
    updateFrustum();
    rescaleForZoom();
    syncRibbonResolve();
    syncStorylineAxis();
    syncCommunityVisibility();
    markDirty();
  }

  // ---- THE LAST RENDERER retired the whole LOD/tier/group/halo machinery this comment
  // block used to introduce: LOD killed entirely, removing zoomLOD, label tiers,
  // cluster_edges at far, group rings, the halo texture, per-tier alpha, and every
  // far/mid/near branch, tests deleted along with them. See positionLabels/pickLabels below
  // for the one label rule that replaces it (viewport top-N by degree, de-overlapped, at
  // every zoom, no separate project-label pass).
  setStatus("loading the whole graph…");
  let { nodes, edges, edgeClassByType, projectAggregates, communityAggregates, watermark } =
    await fetchStreamSnapshot();
  applyLensStateFromHash(); // before the first buildScene/fitToNodes so the initial render already reflects a shared link
  buildProjectFillModel(projectAggregates, edges);
  buildCommunityModel(communityAggregates);
  buildScene(nodes, edges);
  fitToNodes(nodes);
  setStatus(`${nodes.length} objects, ${edges.length} edges`);
  updateEmptyOverlay(nodes.length);
  levelBadge.hidden = true;

  // THE LENS PANEL hash-restore bug, root cause: applyLensStateFromHash only ran once, at
  // the top of this async function, on the assumption that a shared #lens link always means
  // a full page load. It doesn't: navigating to the same page with a different #lens
  // fragment is a same-document hash navigation (no reload), so this whole function never
  // re-runs and the new hash's state was silently ignored until the next manual toggle
  // overwrote it with stale in-memory state. Listening for hashchange and re-running the
  // same restore + rebuild a toggle already does closes that gap.
  window.addEventListener("hashchange", () => {
    applyLensStateFromHash();
    applyDim();
    buildEdgeLines(idToNode, edges);
    scheduleLabelPick();
    syncCommunityVisibility();
    buildHighDegreeBadges();
  });

  // THE OUTBOX NEVER HEARS ABOUT A LAYOUT TICK: graph_layout._bulk_assert_positions writes
  // graph_x/graph_y/graph_layout_v with one raw multi-row UPDATE+INSERT per tick, straight
  // against the assertions table, specifically BYPASSING actions.assert_property (the only
  // thing that ever inserts an outbox row) for bulk-write efficiency at scale -- a
  // deliberate, documented tradeoff (see that module's own WRITE PATH note), not a bug
  // there. The practical effect here: the very first time this graph is ever positioned
  // (every fresh install, since nothing has a graph_x/graph_y/graph_layout_v assertion
  // until the layout worker's own startup batch runs), NO outbox event -- and therefore no
  // '/graph/stream/deltas' message -- ever announces it, no matter how long this tab waits.
  // The delta stream genuinely cannot self-heal an empty-at-load graph; only re-fetching
  // the snapshot can. Polls only while the graph is still empty (a real graph, once
  // populated, goes back to the ordinary delta-driven live view below); stops the moment a
  // snapshot comes back non-empty or after a bounded number of tries, so a genuinely
  // project-less install (no graph_layout_v ever wrote here) doesn't poll forever.
  let nodesById = new Map(nodes.map((nd) => [nd.id, nd]));
  if (nodes.length === 0) {
    let triesLeft = 40; // ~2 minutes at 3s, well past the worker's own startup-batch window
    const pollTimer = setInterval(async () => {
      if (--triesLeft <= 0) { clearInterval(pollTimer); return; }
      let fresh;
      try { fresh = await fetchStreamSnapshot(true); } catch { return; }
      if (!fresh.nodes.length) return;
      clearInterval(pollTimer);
      ({ nodes, edges, edgeClassByType, projectAggregates, communityAggregates, watermark } =
        fresh);
      nodesById = new Map(nodes.map((nd) => [nd.id, nd]));
      refreshPathAdjacency();
      applyLensStateFromHash();
      buildProjectFillModel(projectAggregates, edges);
      buildCommunityModel(communityAggregates);
      buildScene(nodes, edges);
      fitToNodes(nodes);
      setStatus(`${nodes.length} objects, ${edges.length} edges`);
      updateEmptyOverlay(nodes.length);
    }, 3000);
  }

  // ---- deltas: GET /graph/stream/deltas is an SSE poll-diff over the outbox, keyed by
  // object id (not array index, see the module docstring). Applied live so the canvas
  // never needs a full reload after the first snapshot; a 'retired' delta drops the node
  // from the next full rebuild rather than trying to hide a single InstancedMesh instance
  // (there is no per-instance visibility toggle cheaper than a rebuild at this node count).
  // nodesById is declared above, next to the empty-graph poll that also needs it.
  // A delta only says WHICH objects changed. Their ids collect here and one small request asks
  // for their current state, which is folded into the graph already on screen: no reload, no
  // camera move, and a focus stays as it was. Most changes alter nothing drawn (a property was
  // written) and end there without touching the scene.
  const liveIds = new Set(), liveRetired = new Set();
  const LIVE_BATCH = 400;
  let liveTimer = null;
  function scheduleLive(ms) {
    if (!liveTimer) liveTimer = setTimeout(() => { liveTimer = null; applyLive(); }, ms);
  }
  async function applyLive() {
    const batch = [...liveIds].slice(0, LIVE_BATCH);
    const retired = [...liveRetired];
    for (const id of batch) liveIds.delete(id);
    liveRetired.clear();
    const asked = {
      ids: batch.filter((id) => nodesById.has(id)),
      newIds: batch.filter((id) => !nodesById.has(id)), retired,
    };
    let answer = { nodes: [], edges: [] };
    if (batch.length) {
      try {
        const res = await fetch("/graph/stream/objects", {
          method: "POST", headers: { "content-type": "application/json" },
          body: JSON.stringify({ ids: asked.ids, new_ids: asked.newIds }),
        });
        if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
        answer = await res.json();
      } catch (err) {
        console.error("live update failed, will retry", err);
        for (const id of batch) liveIds.add(id);
        for (const id of retired) liveRetired.add(id);
        scheduleLive(5000);
        return;
      }
    }
    const change = mergeLiveObjects(nodesById, edges, asked, answer);
    for (const m of change.moved) {
      const nd = nodesById.get(m.id);
      if (egoSaved && egoSaved.has(m.id)) egoSaved.set(m.id, { x: m.x, y: m.y });
      else { nd.x = m.x; nd.y = m.y; }
    }
    if (change.added.length || change.removed.size || change.moved.length ||
        change.restyled || change.edgesChanged) {
      for (const e of answer.edges) edgeClassByType[e.type] ??= e.edgeClass;
      nodes = Array.from(nodesById.values());
      buildProjectFillModel(projectAggregates, change.edges); // also makes these the live edges
      refreshPathAdjacency();
      if (selectedId && !nodesById.has(selectedId)) selectedId = null;
      buildScene(nodes, edges);
      if (pathFocusId && !nodesById.has(pathFocusId)) clearFocus();
      else if (pathFocusId) updatePathEdges();
      else setStatus(`${nodes.length} objects, ${edges.length} edges (live)`);
      scheduleLabelPick();
      updateEmptyOverlay(nodes.length);
    }
    if (liveIds.size || liveRetired.size) scheduleLive(1000);
  }

  // THE READING LAYER, part B: the lens is the tree to source. Upstream (X's outgoing edges,
  // X.source -> target, Osiris's own from_id->to_id convention) walks by default, until
  // roots (no depth cap; focusDepth is Infinity now, not a fixed 4); downstream (incoming
  // edges) is a toggle, off by default (includeDownstream). Structural containment (in_repo,
  // works_in, ...) never widens the walk itself, per part A; only the "focus is never
  // empty" one-hop fallback below reaches into it.
  // buildPathAdjacency/walkPath are pure, DOM-free, module-level functions (below the module
  // docstring) precisely so an acceptance test (a synthetic 5-hop chain where focus at the
  // tail lights exactly the chain and nothing else) can exercise the real algorithm directly
  // via Node, not a string-presence proof.
  const FOCUS_DEPTH_DEFAULT = Infinity; // "until roots": walkPath/bfsHops stop naturally
  let focusDepth = FOCUS_DEPTH_DEFAULT;
  let includeDownstream = false;
  let outAdjPath, inAdjPath;
  function refreshPathAdjacency() {
    ({ outAdj: outAdjPath, inAdj: inAdjPath } = buildPathAdjacency(edges));
  }
  refreshPathAdjacency();

  // EGO RELAYOUT: while a focus is on, the reachable set is relaid out locally; focus at
  // centre, ancestors ranked leftward by hop (roots farthest left), siblings spread within
  // their own rank; downstream (when toggled) ranked rightward the same way. Spacing is
  // fixed in screen pixels, converted to world units at the current zoom so the fan-out
  // reads the same size regardless of viewSize. Temporary: the real stored x/y (the
  // server's own layout heartbeat) is saved before the first move and restored by
  // clearFocus or before laying out a new focus, never written back anywhere.
  const EGO_COL_SPACING_PX = 150;
  const EGO_ROW_SPACING_PX = 34;
  // "until roots" with no cap once let a real high-degree object (repo:osiris, degree
  // 20,560) reach 20,266 nodes in 3.1s and light the whole graph, not a lens any more.
  // Rank-capped now: the walk still goes to genuine roots for an ordinary object, but never
  // surfaces more than this many nodes for one direction, so a high-degree focus stays a
  // legible tree.
  const MAX_EGO_NODES = 300;
  let egoSaved = null; // Map<id, {x,y}> of positions the active relayout overwrote
  // THE ONE-HOP FOCUS FIX: measured defect, focus walked PATH_EDGE_TYPES only, so focusing a
  // real high-degree agent object (degree 402) reached 43 nodes over
  // succeeded_from/succeeds_seat and nothing else; a reader saw a wall of same-named labels
  // and never what the agent actually did. focusBasePathReachable is the original
  // provenance-path walk's own reachable set (upstream/downstream over PATH_EDGE_TYPES,
  // unchanged); the one-hop-all-types focus is additive on top of it, grouped per (type,
  // direction) into a paged count node when a bucket exceeds DRILL_PAGE_SIZE, added as real
  // objects otherwise.
  let focusBasePathReachable = new Set();
  let focusHopsUp = new Map(), focusHopsDown = new Map();
  function bfsHops(adj, startId, depth) {
    const hops = new Map([[startId, 0]]);
    let frontier = [startId];
    for (let d = 1; d <= depth && frontier.length && hops.size < MAX_EGO_NODES; d++) {
      const next = [];
      for (const cur of frontier) {
        for (const t of adj.get(cur) || []) {
          if (hops.size >= MAX_EGO_NODES) break;
          if (!hops.has(t)) { hops.set(t, d); next.push(t); }
        }
      }
      frontier = next;
    }
    return hops;
  }
  function restoreEgoLayout() {
    if (!egoSaved) return;
    for (const [id, pos] of egoSaved) {
      const nd = idById.get(id);
      if (nd) { nd.x = pos.x; nd.y = pos.y; }
    }
    egoSaved = null;
  }
  function applyEgoLayout(focusId, hopsUp, hopsDown, extraSeed) {
    restoreEgoLayout(); // a fresh focus always starts from the real stored positions
    const idx = idById;
    const focusNode = idx.get(focusId);
    if (!focusNode) return;
    const cx = focusNode.x || 0, cy = focusNode.y || 0;
    // using the current (pre-focus) worldPerPx made the ego layout's own scale track
    // whatever zoom the camera happened to be at; a small reachable set following another
    // tight focus could spiral the fit down to a near-empty viewSize, where the 48px screen
    // cap then dominates the whole frame. maxViewSize (the whole graph's own fitted scale,
    // stable since fitToNodes) gives a reference wpp that never shrinks just because the
    // camera was already zoomed in.
    const wpp = maxViewSize / wrap.clientHeight;
    const colW = EGO_COL_SPACING_PX * wpp, rowH = EGO_ROW_SPACING_PX * wpp;
    const chainW = CHAIN_SPACING_PX * wpp;
    egoSaved = new Map();
    const byRank = new Map(); // signed hop (-left/+right) -> [ids]
    for (const [id, hop] of hopsUp) {
      if (id === focusId || hop === 0) continue;
      (byRank.get(-hop) || (byRank.set(-hop, []), byRank.get(-hop))).push(id);
    }
    for (const [id, hop] of hopsDown) {
      if (id === focusId || hop === 0) continue;
      (byRank.get(hop) || (byRank.set(hop, []), byRank.get(hop))).push(id);
    }
    // SUCCESSION CHAIN COLUMN COMPRESSION: live-verified root cause of "the camera does not
    // refit to something legible" for a long-lineage agent. A pure single-file succession
    // run (rank K has exactly one member, connected to rank K-1's own single member by a
    // succession edge) used to pay the full EGO_COL_SPACING_PX every hop, same as any
    // unrelated provenance hop. A real 43-generation agent succession chain measured a
    // 544,433-world-unit span from that alone. Adjacent succession-only ranks now use the
    // same tight CHAIN_SPACING_PX the one-hop groups use; a branching or mixed-type rank
    // still gets the normal column width.
    const successionAdj = new Map(); // id -> Set of ids reachable by one succession edge
    for (const e of edges) {
      if (!SUCCESSION_EDGE_TYPES.has(e.type)) continue;
      (successionAdj.get(e.source) || (successionAdj.set(e.source, new Set()), successionAdj.get(e.source))).add(e.target);
      (successionAdj.get(e.target) || (successionAdj.set(e.target, new Set()), successionAdj.get(e.target))).add(e.source);
    }
    const colX = new Map([[0, cx]]);
    const chainRankIds = new Set(); // rank members whose column used the tight chain width
    for (const [side, cmp] of [[-1, (a, b) => b - a], [1, (a, b) => a - b]]) {
      const ranks = [...byRank.keys()].filter((r) => Math.sign(r) === side).sort(cmp);
      let x = cx, prevSingle = focusId;
      for (const r of ranks) {
        const ids = byRank.get(r);
        const isChainStep = ids.length === 1 && prevSingle && successionAdj.get(ids[0])?.has(prevSingle);
        x += side * (isChainStep ? chainW : colW);
        colX.set(r, x);
        if (isChainStep) chainRankIds.add(ids[0]);
        prevSingle = ids.length === 1 ? ids[0] : null;
      }
    }
    const seed = new Map([[focusId, { x: cx, y: cy }]]);
    for (const [signedHop, ids] of byRank) {
      const x = colX.get(signedHop);
      ids.sort(); // deterministic, not otherwise meaningful
      ids.forEach((id, i) => {
        const nd = idx.get(id);
        if (!nd) return;
        egoSaved.set(id, { x: nd.x, y: nd.y });
        seed.set(id, { x, y: cy + (i - (ids.length - 1) / 2) * rowH });
      });
    }
    // ONE-HOP FOCUS: real neighbour objects a (type, direction) bucket was small enough to
    // place directly, seeded radially around the center by buildEgoGroups; merged into the
    // same seed/relax pass so real edges between them and the path-ranked members still
    // pull toward each other, not just toward the center. A node already placed by the path
    // walk keeps its ranked-column seed; the one-hop walk never fights it.
    // pinned ids (SUCCESSION CHAIN LAYOUT): a chain member's own position is a deliberate,
    // ordered-by-generation placement, not a physics seed; exempted from repulsion/springs
    // entirely, or the same O(n^2) spread that unfolds a wide rank into a fan would just as
    // happily unfold a 50-member chain back into the "40-wide row of labels" this layout
    // exists to prevent.
    const fixedIds = new Set([focusId, ...chainRankIds]);
    if (extraSeed) {
      for (const [id, p] of extraSeed) {
        if (seed.has(id)) continue;
        const nd = idx.get(id);
        if (!nd) continue;
        egoSaved.set(id, { x: nd.x, y: nd.y });
        seed.set(id, p);
        if (p.pinned) fixedIds.add(id);
      }
    }
    // THE DRILL, item 6: relax the rank layout's own output -- a wide rank (many siblings
    // at the same hop) used to stack in one straight column, reading as a solid bar/disc
    // once density-not-discs made every one of them a real point; the physics step spreads
    // them apart while real edges among the reachable set still pull related nodes toward
    // each other.
    const springs = [];
    for (const e of edges) {
      if (seed.has(e.source) && seed.has(e.target)) springs.push([e.source, e.target]);
    }
    const relaxed = relaxedOrSeed(seed, relaxPositions(seed, springs, fixedIds));
    for (const [id, p] of relaxed) {
      if (id === focusId) continue;
      const nd = idx.get(id);
      if (nd) { nd.x = p.x; nd.y = p.y; }
    }
  }

  // THE ONE-HOP FOCUS: focus = the clicked object plus its one-hop focus over all link
  // types, both directions; container-class neighbours appear as one anchor each. Groups
  // every real one-hop neighbour by (edge type, direction relative to id); a container-scale
  // neighbour (isContainerFocus of its own) gets pulled out separately, one anchor each,
  // never grouped into a bucket.
  function oneHopByTypeDirection(id) {
    const byKey = new Map(); // "type|direction" -> Map<id, nd>
    const containerNeighbors = new Map(); // id -> nd
    for (const e of edges) {
      let otherId, direction;
      if (e.source === id && e.target !== id) { otherId = e.target; direction = "out"; }
      else if (e.target === id && e.source !== id) { otherId = e.source; direction = "in"; }
      else continue;
      const nd = idById.get(otherId);
      if (!nd) continue;
      if (isContainerFocus(otherId)) { containerNeighbors.set(otherId, nd); continue; }
      const key = `${e.type}|${direction}`;
      let m = byKey.get(key);
      if (!m) { m = new Map(); byKey.set(key, m); }
      m.set(otherId, nd);
    }
    const groups = new Map();
    for (const [key, m] of byKey) groups.set(key, [...m.values()]);
    return { groups, containerNeighbors: [...containerNeighbors.values()] };
  }

  // SUCCESSION CHAIN LAYOUT: a succession chain renders as a chain (ordered by generation,
  // spaced by pixels), never overlapping. Live-verified without this: focusing a real
  // 402-degree agent's "spawned_by (in)" bucket spread 381 same-named lineage members via
  // generic repulsion into one wide horizontal smear, exactly the "40-wide row of labels"
  // problem this layout exists to prevent. A succession edge type gets a real linear order
  // (BFS outward from the focus over only that edge type, among this bucket's own members)
  // instead of a radial fan; distance from focus doubles as generation.
  const SUCCESSION_EDGE_TYPES = new Set(["succeeded_from", "succeeds_seat"]);
  function orderSuccessionChain(focusId, members, edgeType) {
    const memberIds = new Set(members.map((m) => m.id));
    const universe = new Set([focusId, ...memberIds]);
    const adj = new Map();
    for (const e of edges) {
      if (e.type !== edgeType) continue;
      if (!universe.has(e.source) || !universe.has(e.target)) continue;
      (adj.get(e.source) || (adj.set(e.source, []), adj.get(e.source))).push(e.target);
      (adj.get(e.target) || (adj.set(e.target, []), adj.get(e.target))).push(e.source);
    }
    const dist = new Map([[focusId, 0]]);
    const queue = [focusId];
    for (let qi = 0; qi < queue.length; qi++) {
      const cur = queue[qi];
      for (const n of adj.get(cur) || []) {
        if (dist.has(n)) continue;
        dist.set(n, dist.get(cur) + 1);
        queue.push(n);
      }
    }
    // members the chain walk never reached (a disconnected outlier within the same edge
    // type/direction bucket) still need a slot; appended past the real chain, sorted by
    // degree so at least the ordering stays deterministic.
    const ordered = members.filter((m) => dist.has(m.id))
      .sort((a, b) => dist.get(a.id) - dist.get(b.id));
    const unreached = members.filter((m) => !dist.has(m.id))
      .sort((a, b) => (b.degree || 0) - (a.degree || 0) || (a.id < b.id ? -1 : 1));
    return [...ordered, ...unreached].map((nd) => ({ nd, generation: dist.get(nd.id) ?? null }));
  }

  let egoGroupFocusId = null; // which focus these groups belong to
  let egoGroupExpandedKey = null; // "type|direction" currently paged open, or null
  let egoGroupPageCount = 1;
  let egoGroupEntries = []; // [{key, kind:'group'|'more', type, direction, count, x, y, div}]
  let egoContainerAnchorEntries = []; // [{id, label, x, y, div}]
  function disposeEgoGroupDivs() {
    for (const e of egoGroupEntries) e.div.remove();
    egoGroupEntries = [];
  }
  function disposeEgoContainerAnchors() {
    for (const e of egoContainerAnchorEntries) e.div.remove();
    egoContainerAnchorEntries = [];
  }
  function clearEgoGroupState() {
    disposeEgoGroupDivs();
    disposeEgoContainerAnchors();
    egoGroupFocusId = null;
    egoGroupExpandedKey = null;
    egoGroupPageCount = 1;
  }
  function buildEgoGroupDivs() {
    for (const entry of egoGroupEntries) {
      const div = document.createElement("div");
      div.className = "lod-glyph-label ego-drill-label";
      div.style.cursor = "pointer";
      div.textContent = entry.kind === "more"
        ? `more, ${groupLabel(entry.type, entry.direction, entry.count)}`
        : groupLabel(entry.type, entry.direction, entry.count);
      div.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (entry.kind === "more") { egoGroupPageCount++; } else { egoGroupExpandedKey = entry.key; egoGroupPageCount = 1; }
        renderFocusEgoGroups(pathFocusId, focusHopsUp, focusHopsDown);
      });
      labelsEl.appendChild(div);
      entry.div = div;
    }
  }
  function buildEgoContainerAnchorDivs() {
    for (const entry of egoContainerAnchorEntries) {
      const div = document.createElement("div");
      div.className = "lod-glyph-label ego-drill-label";
      div.style.cursor = "pointer";
      div.textContent = entry.label || entry.id.slice(0, 8);
      div.addEventListener("click", (ev) => { ev.stopPropagation(); focusObject(entry.id); });
      labelsEl.appendChild(div);
      entry.div = div;
    }
  }
  function positionEgoGroups() {
    for (const entry of egoGroupEntries) {
      if (!entry.div) continue;
      _screenV.set(entry.x, entry.y, 0).project(camera);
      entry.div.style.left = `${(_screenV.x * 0.5 + 0.5) * wrap.clientWidth}px`;
      entry.div.style.top = `${(-_screenV.y * 0.5 + 0.5) * wrap.clientHeight}px`;
    }
    for (const entry of egoContainerAnchorEntries) {
      if (!entry.div) continue;
      _screenV.set(entry.x, entry.y, 0).project(camera);
      entry.div.style.left = `${(_screenV.x * 0.5 + 0.5) * wrap.clientWidth}px`;
      entry.div.style.top = `${(-_screenV.y * 0.5 + 0.5) * wrap.clientHeight}px`;
    }
  }
  // computes this focus's own one-hop groups/anchors and returns the real member ids to
  // seed into applyEgoLayout's own relax pass; small buckets (<= DRILL_PAGE_SIZE, and
  // budget-permitting) place directly; a bucket over the page size (or one that would blow
  // the MAX_EGO_NODES budget) becomes a paged count node instead, same mechanic THE DRILL's
  // own container buckets use.
  const CHAIN_SPACING_PX = 22; // tighter than EGO_ROW_SPACING_PX (34): lineage siblings, not the ranked tree
  function buildEgoGroups(id, center) {
    disposeEgoGroupDivs();
    disposeEgoContainerAnchors();
    const { groups, containerNeighbors } = oneHopByTypeDirection(id);
    const cx = center.x || 0, cy = center.y || 0;
    const wpp = maxViewSize / wrap.clientHeight;
    const ringR = EGO_COL_SPACING_PX * wpp * 1.6;
    const chainStep = CHAIN_SPACING_PX * wpp;
    const extraSeed = new Map(); // id -> {x,y,pinned?}
    const keys = [...groups.keys()].sort();
    const slotCount = keys.length + containerNeighbors.length;
    const angleStep = slotCount ? (2 * Math.PI / slotCount) : 0;
    let slot = 0;
    for (const key of keys) {
      // THE NO-OP EXPANSION FIX: oneHopByTypeDirection walks all edges touching id,
      // including ones the original PATH_EDGE_TYPES walk already reached (a real Thread's
      // own "possible_upstream|out" one-hop bucket can be entirely a subset of
      // focusBasePathReachable); offering, and letting a reader page open, a group that
      // adds zero new nodes to the reachable set is a dead click. Filter to members not
      // already reachable; a group left with none is never offered at all.
      const members = groups.get(key).filter((nd) => !focusBasePathReachable.has(nd.id));
      if (members.length === 0) continue;
      const [type, direction] = key.split("|");
      const angle = slot * angleStep; slot++;
      const tx = cx + Math.cos(angle) * ringR, ty = cy + Math.sin(angle) * ringR;
      const isChain = SUCCESSION_EDGE_TYPES.has(type);
      const dirX = Math.cos(angle), dirY = Math.sin(angle);
      const budgetLeft = MAX_EGO_NODES - focusBasePathReachable.size - extraSeed.size;
      if (key === egoGroupExpandedKey) {
        const ranked = isChain
          ? orderSuccessionChain(id, members, type).map((c) => c.nd)
          : members.slice().sort((a, b) => (b.degree || 0) - (a.degree || 0) || (a.id < b.id ? -1 : 1));
        const take = Math.min(ranked.length, DRILL_PAGE_SIZE * egoGroupPageCount, Math.max(0, budgetLeft));
        for (let k = 0; k < take; k++) {
          const nd = ranked[k];
          if (isChain) {
            const d = ringR + (k + 1) * chainStep;
            extraSeed.set(nd.id, { x: cx + dirX * d, y: cy + dirY * d, pinned: true });
          } else {
            // THE PHYSICS DIVERGENCE FIX: a page angle step of 0.08 rad wraps past a full
            // 2*PI revolution once `take` (DRILL_PAGE_SIZE * egoGroupPageCount, unbounded by
            // repeated "more" clicks) exceeds ~79, at a constant radius that puts two
            // genuinely different members at the exact same seed (x,y). A small per-index
            // radius growth (a spiral, not a circle) makes that structurally impossible
            // regardless of how many pages are open.
            const a2 = angle + (k - (take - 1) / 2) * 0.08;
            const r2 = ringR * 1.3 + k * 2;
            extraSeed.set(nd.id, { x: cx + Math.cos(a2) * r2, y: cy + Math.sin(a2) * r2, fan: angle });
          }
        }
        if (ranked.length > take) {
          egoGroupEntries.push({ key: `more:${key}`, kind: "more", type, direction, count: ranked.length - take, x: tx, y: ty, div: null });
        }
        continue;
      }
      const folded = GUESSED_EDGE_TYPES.has(type);
      if (!folded && members.length <= DRILL_PAGE_SIZE && members.length <= budgetLeft) {
        if (isChain) {
          const chain = orderSuccessionChain(id, members, type);
          chain.forEach(({ nd }, i) => {
            const d = ringR + (i + 1) * chainStep;
            extraSeed.set(nd.id, { x: cx + dirX * d, y: cy + dirY * d, pinned: true });
          });
        } else {
          members.forEach((nd, i) => {
            const a2 = angle + (i - (members.length - 1) / 2) * 0.1;
            const r2 = ringR + i * 2; // same spiral defence as the expanded-page branch
            extraSeed.set(nd.id, { x: cx + Math.cos(a2) * r2, y: cy + Math.sin(a2) * r2 });
          });
        }
        continue;
      }
      egoGroupEntries.push({ key, kind: "group", type, direction, count: members.length, x: tx, y: ty, div: null });
    }
    containerNeighbors.forEach((nd, i) => {
      const angle = (keys.length + i) * angleStep;
      const tx = cx + Math.cos(angle) * ringR, ty = cy + Math.sin(angle) * ringR;
      egoContainerAnchorEntries.push({ id: nd.id, label: nd.label, x: tx, y: ty, div: null });
    });
    buildEgoGroupDivs();
    buildEgoContainerAnchorDivs();
    return extraSeed;
  }
  // the shared render path for both the initial focus and any group/"more" click after it;
  // never resets egoGroupExpandedKey/egoGroupPageCount itself (the caller, focusObject or a
  // click handler, decides that), the exact bug an earlier clearDrillState hit if this had
  // reset unconditionally instead.
  const EGO_GROUP_MIN_RING = 160; // world units; the closest fit is 400 across
  function renderFocusEgoGroups(id, hopsUp, hopsDown) {
    const center = idById.get(id);
    if (!center) return;
    const extraSeed = buildEgoGroups(id, center);
    pathReachable = new Set([...focusBasePathReachable, ...extraSeed.keys()]);
    // THE STALE TABLE FIX: onFocus (console.js's own onSpaceFocus, wired through to
    // renderEntityExplorerStage/hydrateFocusReachable) used to fire only from focusObject's
    // own initial call; a group/"more" click re-renders through this shared path directly,
    // never notifying the table that pathReachable just grew, so it stayed at the original
    // row count after an expansion. Every call here re-notifies, same id or not.
    if (onFocus) onFocus(id);
    applyEgoLayout(id, hopsUp, hopsDown, extraSeed);
    const reachOf = (skip) => {
      let r = 0;
      for (const rid of pathReachable) {
        const nd = idById.get(rid);
        if (nd && !skip.has(rid)) r = Math.max(r, Math.hypot(nd.x - center.x, nd.y - center.y));
      }
      return r;
    };
    // An opened group sits beside the declared path as an even disc in its own direction. Every
    // member shares one link to the focus, so left to the springs they pile up on it.
    const fan = [...extraSeed].filter(([, p]) => p.fan != null);
    const reach = reachOf(new Set(fan.map(([fid]) => fid)));
    let beyondFan = 0;
    if (fan.length) {
      const gap = Math.max(36, reach * 0.12), discR = gap * 0.6 * Math.sqrt(fan.length);
      const dist = Math.max(reach, EGO_GROUP_MIN_RING) + discR + gap;
      beyondFan = dist + discR + gap;
      fan.forEach(([fid, p], k) => {
        const nd = idById.get(fid);
        const r = gap * 0.6 * Math.sqrt(k + 0.5), a = k * 2.39996; // sunflower spacing
        nd.x = center.x + Math.cos(p.fan) * dist + Math.cos(a) * r;
        nd.y = center.y + Math.sin(p.fan) * dist + Math.sin(a) * r;
      });
    }
    syncMovedInstancePositions(egoSaved ? new Set(egoSaved.keys()) : null);
    // zoom-to-fit: frame the camera around exactly the reachable set's own (now relaid-out)
    // bounding box -- every focus (and every group expand within it) refits, per mail
    // 11272 item 2 ("the operator reports it does not").
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const rid of pathReachable) {
      const nd = idById.get(rid);
      if (!nd || nd.x == null || nd.y == null) continue;
      minX = Math.min(minX, nd.x); maxX = Math.max(maxX, nd.x);
      minY = Math.min(minY, nd.y); maxY = Math.max(maxY, nd.y);
    }
    // The folded counts are placed before the members are arranged, at whole-graph distance,
    // which left the members a speck between them. Draw them in to just outside the members,
    // then frame both: a count framed out of view cannot be opened.
    for (const g of [...egoGroupEntries, ...egoContainerAnchorEntries]) {
      const dx = g.x - center.x, dy = g.y - center.y;
      const ring = g.kind === "more" && beyondFan ? beyondFan : Math.max(reach * 1.25, EGO_GROUP_MIN_RING);
      const pull = Math.min(1, ring / (Math.hypot(dx, dy) || 1));
      g.x = center.x + dx * pull; g.y = center.y + dy * pull;
    }
    for (const g of [...egoGroupEntries, ...egoContainerAnchorEntries]) {
      minX = Math.min(minX, g.x); maxX = Math.max(maxX, g.x);
      minY = Math.min(minY, g.y); maxY = Math.max(maxY, g.y);
    }
    if (Number.isFinite(minX)) frameBox(minX, maxX, minY, maxY, { labelPx: 240, topPx: 70, botPx: 40 });
    applyDim();
    buildEdgeLines(idToNode, edges); // review flaw #1: base layer must hide too, see clearFocus
    updatePathEdges();
    buildProjectAnchors(id);
    positionEgoGroups();
    settleFrame();
    rememberOpenGroup();
    setStatus(`focused: ${pathReachable.size} reachable` +
      (includeDownstream ? " (upstream+downstream)" : " (upstream)") +
      (pathReachable.size >= MAX_EGO_NODES ? `, stopped at the ${MAX_EGO_NODES} limit` : ""));
    scheduleLabelPick();
    markDirty();
  }

  // THE DRILL: physics on the visible set only, a small force step (repulsion + springs, a
  // few hundred iterations, seeded) over the expanded nodes, nothing else moves. `seed` is a
  // Map<id,{x,y}> of starting positions (the rank layout's own output, or a simple radial
  // scatter for the drill); a good seed matters far more than iteration count for this to
  // converge quickly and legibly; `edges` is a list of [aId, bId] pairs to spring together
  // (real reachable-set edges for an ego tree, synthetic center-to-child pairs for a drill's
  // star topology). `fixedId` (usually the focus/center) never moves. O(n^2) repulsion is
  // fine at this scale: the whole point of THE DRILL and the ego cap is that n never exceeds
  // MAX_EGO_NODES.
  const EGO_FORCE_ITERATIONS = 180;
  const EGO_REPULSION = 3200;
  const EGO_SPRING = 0.02;
  // THE PHYSICS DIVERGENCE FIX: live-verified, focusing a real 223-degree Thread (177
  // reachable, 154 Message) or 125-degree Decision (213 reachable, 211 Message) left
  // camera.position at 3.6e83 / -1.0e85, canvas black. Root cause: buildEgoGroups' own
  // small-bucket seeding fans members by angle alone at a constant radius (`a2 = angle + i *
  // step`); once a bucket's own member count pushes the total angular spread past 2*PI (154
  // members * a 0.1 rad step ~= 15.4 rad, 2.4 full turns), cos/sin periodicity puts
  // genuinely different members at the exact same (x,y). The old `d2 = max(d2, 1)` clamp
  // bounds any one pair's force, but dozens of exactly-coincident pairs at one point still
  // sum to an enormous single-iteration displacement, and 180 iterations of that compounds
  // into non-finite territory. Three independent guards, not just one, since seeding is only
  // one of several places a coincidence or a runaway sum could originate: a real
  // minimum-separation floor (not 1 world unit, big enough that even a full pile-up sums to
  // a bounded force), a hard per-iteration displacement cap (so a raw force spike can never
  // move a point further than a fraction of the graph's own real scale in one step
  // regardless of how many neighbours pile onto it), and a finite-position assertion at the
  // caller (renderFocusEgoGroups/renderContainerDrill) with a fallback to the pre-relax
  // seed.
  const EGO_MIN_SEP2 = 400; // d2 floor: max single-pair force EGO_REPULSION/400 = 8
  const EGO_MAX_DISPLACEMENT = 400; // per node, per iteration, in world units
  function relaxPositions(seed, springs, fixedId) {
    const ids = [...seed.keys()];
    if (ids.length < 2) return seed;
    const pos = new Map(ids.map((id) => [id, { x: seed.get(id).x, y: seed.get(id).y }]));
    for (let iter = 0; iter < EGO_FORCE_ITERATIONS; iter++) {
      const force = new Map(ids.map((id) => [id, { x: 0, y: 0 }]));
      for (let i = 0; i < ids.length; i++) {
        const a = pos.get(ids[i]);
        for (let j = i + 1; j < ids.length; j++) {
          const b = pos.get(ids[j]);
          let dx = a.x - b.x, dy = a.y - b.y;
          let d2 = dx * dx + dy * dy;
          if (d2 < EGO_MIN_SEP2) d2 = EGO_MIN_SEP2;
          const d = Math.sqrt(d2);
          const f = EGO_REPULSION / d2;
          const fx = (dx / d) * f, fy = (dy / d) * f;
          const fa = force.get(ids[i]), fb = force.get(ids[j]);
          fa.x += fx; fa.y += fy;
          fb.x -= fx; fb.y -= fy;
        }
      }
      for (const [aId, bId] of springs) {
        const a = pos.get(aId), b = pos.get(bId);
        if (!a || !b) continue;
        const dx = b.x - a.x, dy = b.y - a.y;
        const fa = force.get(aId), fb = force.get(bId);
        if (fa) { fa.x += dx * EGO_SPRING; fa.y += dy * EGO_SPRING; }
        if (fb) { fb.x -= dx * EGO_SPRING; fb.y -= dy * EGO_SPRING; }
      }
      for (const id of ids) {
        if (id === fixedId || (fixedId instanceof Set && fixedId.has(id))) continue;
        const p = pos.get(id), f = force.get(id);
        const mag = Math.hypot(f.x, f.y);
        if (mag > EGO_MAX_DISPLACEMENT) {
          const scale = EGO_MAX_DISPLACEMENT / mag;
          f.x *= scale; f.y *= scale;
        }
        p.x += f.x; p.y += f.y;
      }
    }
    return pos;
  }
  // last-resort safety net: a non-finite position anywhere in the relaxed set means the
  // physics genuinely diverged (a real bug, not something to paper over silently); the
  // caller falls back to the pre-relax seed rather than feeding NaN/Infinity into the camera
  // fit, which is what actually produced the black-canvas symptom.
  function relaxedOrSeed(seed, relaxed) {
    for (const p of relaxed.values()) {
      if (!Number.isFinite(p.x) || !Number.isFinite(p.y)) return seed;
    }
    return relaxed;
  }

  // pushes the (few) moved nodes' new positions into the GPU buffers directly; never a full
  // buildScene rebuild, so this stays well inside the 100ms budget below regardless of total
  // graph size (cost is O(moved), not O(49k)).
  function syncMovedInstancePositions(movedIds) {
    if (!mesh || !movedIds || !movedIds.size) return;
    const dummy = new THREE.Object3D();
    let touched = false;
    for (let i = 0; i < idToNode.length; i++) {
      const nd = idToNode[i];
      if (!movedIds.has(nd.id)) continue;
      dummy.position.set(nd.x || 0, nd.y || 0, (nd.radiusPx || 0) * 0.002);
      dummy.scale.setScalar(1);
      dummy.updateMatrix();
      mesh.setMatrixAt(i, dummy.matrix);
      pickMesh.setMatrixAt(i, dummy.matrix);
      touched = true;
    }
    if (touched) { mesh.instanceMatrix.needsUpdate = true; pickMesh.instanceMatrix.needsUpdate = true; }
  }

  // ---- THE DRILL ----------------------------------------------------------------------
  // A container is any object whose own structural (containment/membership) degree exceeds
  // MAX_EGO_NODES: a project, an agent with a huge working set, any high-degree object the
  // ordinary ego walk could never show in full. The server's own `container` value in
  // link_type_class is normalized into "structural" at decode time (fetchStreamSnapshot's
  // own edgeClassByType), the exact set every other container-shaped check in this file
  // already uses. Focusing a container is a drill, not the ordinary ego tree: the center
  // plus one count node per member type, sorted by count, real members hidden until a
  // reader clicks a type open. Acceptance: focusing repo:osiris opens under 30 nodes,
  // confirmed live.
  function containerMembersByType(id) {
    const byType = new Map(); // type -> nd[]
    for (const e of edges) {
      if (!isStructuralLike(e.edgeClass)) continue;
      const other = e.source === id ? e.target : e.target === id ? e.source : null;
      if (other == null) continue;
      const nd = idById.get(other);
      if (!nd) continue;
      (byType.get(nd.type) || (byType.set(nd.type, []), byType.get(nd.type))).push(nd);
    }
    return byType;
  }
  // THE MEMBERSHIP-CLASS FIX: a high structural degree alone is not a container; since
  // spawned_by went structural, a busy Agent seat's own structural degree can exceed
  // MAX_EGO_NODES the same way a real project's membership degree does, and the drill
  // wrongly ate the whole focus (three count stubs, "0 shown", none of the agent's own
  // succession/messages visible). Only genuine membership-container types ever take the
  // drill; everything else, however high its structural degree, goes through the ordinary
  // one-hop ego groups (which already page a huge bucket).
  const CONTAINER_FOCUS_TYPES = new Set(["SoftwareProject", "Seat"]);
  function isContainerFocus(id) {
    const nd = idById.get(id);
    if (!nd || !CONTAINER_FOCUS_TYPES.has(nd.type)) return false;
    let n = 0;
    for (const e of edges) {
      if (!isStructuralLike(e.edgeClass)) continue;
      if (e.source === id || e.target === id) { n++; if (n > MAX_EGO_NODES) return true; }
    }
    return false;
  }

  let drillContainerId = null;
  let drillMembersByType = null;
  let drillExpandedType = null; // the one type currently paged open, or null
  let drillPageCount = 1; // pages of DRILL_PAGE_SIZE shown for drillExpandedType
  const DRILL_PAGE_SIZE = 50;
  let drillNodeEntries = []; // [{key, kind:'type'|'more', type, count, x, y, div}]
  function disposeDrillDivs() {
    for (const e of drillNodeEntries) e.div.remove();
    drillNodeEntries = [];
  }
  function clearDrillState() {
    disposeDrillDivs();
    drillContainerId = null;
    drillMembersByType = null;
    drillExpandedType = null;
    drillPageCount = 1;
  }
  function buildDrillDivs() {
    for (const entry of drillNodeEntries) {
      const div = document.createElement("div");
      div.className = "lod-glyph-label ego-drill-label";
      div.style.cursor = "pointer";
      div.textContent = entry.kind === "more"
        ? `+${entry.count} more ${entry.type}`
        : `${entry.type} ${entry.count}`;
      div.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (entry.kind === "more") { drillPageCount++; } else { drillExpandedType = entry.type; drillPageCount = 1; }
        renderContainerDrill(drillContainerId, { skipStackPush: true });
      });
      labelsEl.appendChild(div);
      entry.div = div;
    }
  }
  function positionDrillDivs() {
    for (const entry of drillNodeEntries) {
      if (!entry.div) continue;
      _screenV.set(entry.x, entry.y, 0).project(camera);
      entry.div.style.left = `${(_screenV.x * 0.5 + 0.5) * wrap.clientWidth}px`;
      entry.div.style.top = `${(-_screenV.y * 0.5 + 0.5) * wrap.clientHeight}px`;
    }
  }
  // "top 50 by degree then recency" -- recency isn't on the wire (fetchStreamSnapshot's own
  // node shape carries no timestamp), so degree desc with a stable id tiebreak stands in
  // until a real recency field exists to sort by; noted rather than faked.
  async function renderContainerDrill(id, opts) {
    const t0 = performance.now();
    const options = opts || {};
    const restored = egoSaved ? new Set(egoSaved.keys()) : null;
    restoreEgoLayout();
    if (restored) syncMovedInstancePositions(restored);
    disposeProjectAnchors(); // a drill replaces the normal focus view entirely
    clearEgoGroupState(); // including the previous focus's folded counts
    // THE DRILL EXPANSION FIX: clearDrillState() used to run unconditionally on every call
    // here, wiping drillExpandedType/drillPageCount the same turn a type/"more" click had
    // just set them (buildDrillDivs' own click handler sets one then calls straight back
    // into this function); expanding a type or paging "more" always looked like nothing
    // happened, because the state that was supposed to drive the new render was destroyed
    // before this function ever read it. Only reset the expand state when the container
    // itself is actually changing; a same-container re-render (the expand/page click's own
    // path) just needs its stale divs disposed, not its just-set intent wiped.
    if (drillContainerId !== id) clearDrillState();
    else disposeDrillDivs();
    if (options.open) { drillExpandedType = options.open.type; drillPageCount = options.open.typePages; }
    selectedId = id;
    pathFocusId = id;
    drillContainerId = id;
    drillMembersByType = containerMembersByType(id);
    if (!options.skipStackPush) pushFocusStack(id);

    const center = idById.get(id);
    const cx = center.x || 0, cy = center.y || 0;
    const wpp = maxViewSize / wrap.clientHeight;
    const ringR = EGO_COL_SPACING_PX * wpp;

    pathReachable = new Set([id]);
    egoSaved = new Map();
    const seed = new Map([[id, { x: cx, y: cy }]]);
    const springs = [];
    const typeEntries = [...drillMembersByType.entries()].sort((a, b) => b[1].length - a[1].length);
    const angleStep = typeEntries.length ? (2 * Math.PI / typeEntries.length) : 0;

    typeEntries.forEach(([type, members], i) => {
      const angle = i * angleStep;
      const tx = cx + Math.cos(angle) * ringR, ty = cy + Math.sin(angle) * ringR;
      if (type === drillExpandedType) {
        const ranked = members.slice().sort((a, b) =>
          (b.degree || 0) - (a.degree || 0) || (a.id < b.id ? -1 : 1));
        const budget = MAX_EGO_NODES - pathReachable.size;
        const take = Math.min(ranked.length, DRILL_PAGE_SIZE * drillPageCount, Math.max(0, budget));
        for (let k = 0; k < take; k++) {
          const nd = ranked[k];
          pathReachable.add(nd.id);
          egoSaved.set(nd.id, { x: nd.x, y: nd.y });
          const a2 = angle + (k - (take - 1) / 2) * 0.12;
          seed.set(nd.id, { x: cx + Math.cos(a2) * ringR * 1.8, y: cy + Math.sin(a2) * ringR * 1.8 });
          springs.push([id, nd.id]);
        }
        if (ranked.length > take) {
          const key = `more:${type}`;
          seed.set(key, { x: tx, y: ty });
          springs.push([id, key]);
          drillNodeEntries.push({ key, kind: "more", type, count: ranked.length - take, x: tx, y: ty, div: null });
        }
      } else {
        const key = `type:${type}`;
        seed.set(key, { x: tx, y: ty });
        springs.push([id, key]);
        drillNodeEntries.push({ key, kind: "type", type, count: members.length, x: tx, y: ty, div: null });
      }
    });

    const relaxed = relaxedOrSeed(seed, relaxPositions(seed, springs, id));
    for (const [key, p] of relaxed) {
      if (key === id) continue;
      const nd = idById.get(key);
      if (nd) { nd.x = p.x; nd.y = p.y; continue; }
      const entry = drillNodeEntries.find((e) => e.key === key);
      if (entry) { entry.x = p.x; entry.y = p.y; }
    }
    syncMovedInstancePositions(new Set(egoSaved.keys()));
    buildDrillDivs();
    rememberOpenGroup();
    if (onFocus) onFocus(id); // after the members are known: the table and counts read them

    let minX = cx, maxX = cx, minY = cy, maxY = cy;
    for (const rid of pathReachable) {
      const nd = idById.get(rid);
      if (!nd) continue;
      minX = Math.min(minX, nd.x); maxX = Math.max(maxX, nd.x);
      minY = Math.min(minY, nd.y); maxY = Math.max(maxY, nd.y);
    }
    for (const e of drillNodeEntries) {
      minX = Math.min(minX, e.x); maxX = Math.max(maxX, e.x);
      minY = Math.min(minY, e.y); maxY = Math.max(maxY, e.y);
    }
    frameBox(minX, maxX, minY, maxY, { labelPx: 240, topPx: 70, botPx: 40 });

    applyDim();
    buildEdgeLines(idToNode, edges);
    updatePathEdges();
    setStatus(`container: ${drillMembersByType.size} member types, ` +
      `${pathReachable.size - 1} shown`);
    settleFrame();
    scheduleLabelPick();
    markDirty();
    if (window.__spaceDebugTiming) console.debug("renderContainerDrill sync ms:", performance.now() - t0);
    paintSelection();
    await showPanel(id);
  }

  // THE STORYLINE: every lineage gets a lane, since lineages are time. Focusing an Agent
  // lays its own succession chain (succeeded_from/succeeds_seat, both directions from the
  // focus, up to 100+ generations) out on a real horizontal time axis instead of the
  // ordinary ranked-column ego tree; x from each body's own `createdAt` (on the wire, see
  // graph_stream.py item 11), one row for the chain itself, a sub-agent (spawned_by a chain
  // member, but not itself in the chain, a fork, not a successor) hangs as a short branch
  // off its own parent's row at its own spawn time, and a Decision/Thread `recorded_by` a
  // chain member or sub-agent sits as a tick directly on that body's own row at its own
  // time, literally a ruler tick, the node's own ontology color already distinguishing it
  // from an Agent body without any separate styling. "Nothing hidden" (a standing rule,
  // carried over from THE DRAWING TIP): every chain member, every sub-agent, every tick is
  // positioned and drawn, none paged/capped by count; MAX_STORYLINE_NODES below is a
  // crash-guard against a pathological/cyclic graph, never a designed display budget.
  function isAgentFocus(id) {
    const nd = idById.get(id);
    return !!nd && nd.type === "Agent";
  }
  const MAX_STORYLINE_NODES = 4000;
  const STORYLINE_LINE_TYPES = new Set(["succeeded_from", "succeeds_seat", "spawned_by"]);
  const STORYLINE_AXIS_WIDTH_PX = 3600;
  const STORYLINE_ROW_OFFSET_PX = 90;
  const STORYLINE_SUBROW_STEP_PX = 26;
  const STORYLINE_AXIS_TICK_COUNT = 6;
  // THE SPAWN ROW: a real burst-spawned parent (50 sub-agents minted within the same short
  // window) collapsed onto a handful of rows once the old tier count wrapped modulo a fixed
  // cap (5); two siblings 10 apart in spawn order landed on the exact same (dir, tier), and
  // with near-identical createdAt too, the exact same (x, y). No amount of label
  // decluttering can separate two coincident points. First attempt (live-caught regression,
  // kept here as a warning): uncapping the tier linearly (tier * STEP_PX) fixes the
  // collision but a real fleet burst (measured live: one parent, 1188 siblings) then
  // explodes the vertical extent to +-12,000 world units, zooming the whole storyline down
  // to a handful of visible pixels; "0 label overlaps" only because nothing is legible. The
  // offset below grows with sqrt(tier) instead: still strictly monotonic (no two siblings of
  // one parent ever share a position, sqrt is injective on non-negative integers), but a
  // burst 100x bigger only needs ~10x the height, not 100x. storylineMaxSubrowOffsetPx
  // tracks the deepest offset actually used this render (in raw, pre-wpp pixels) so the axis
  // (below) clears whatever extent really occurred, instead of assuming a fixed constant.
  function buildSuccessionAdjacency() {
    const adj = new Map();
    for (const e of edges) {
      if (!SUCCESSION_EDGE_TYPES.has(e.type)) continue;
      (adj.get(e.source) || (adj.set(e.source, new Set()), adj.get(e.source))).add(e.target);
      (adj.get(e.target) || (adj.set(e.target, new Set()), adj.get(e.target))).add(e.source);
    }
    return adj;
  }
  function buildStorylineChain(focusId, adj) {
    const chain = new Set([focusId]);
    let frontier = [focusId];
    while (frontier.length && chain.size < MAX_STORYLINE_NODES) {
      const next = [];
      for (const id of frontier) {
        for (const other of adj.get(id) || []) {
          if (chain.has(other)) continue;
          chain.add(other);
          next.push(other);
          if (chain.size >= MAX_STORYLINE_NODES) break;
        }
        if (chain.size >= MAX_STORYLINE_NODES) break;
      }
      frontier = next;
    }
    return chain;
  }
  // one pass each for branches (spawned_by INTO a chain member, from a non-chain-member --
  // a fork off that body) and ticks (recorded_by INTO a chain member or a sub-agent) --
  // first-writer-wins on a rare double attribution, same convention as the rest of this
  // file's grouping passes (oneHopByTypeDirection et al).
  function buildStorylineBranchesAndTicks(chainIds) {
    const subAgentOf = new Map(); // subAgentId -> parent chain-member id
    for (const e of edges) {
      if (e.type !== "spawned_by" || !chainIds.has(e.target) || chainIds.has(e.source)) continue;
      if (!subAgentOf.has(e.source)) subAgentOf.set(e.source, e.target);
    }
    const bodyIds = new Set([...chainIds, ...subAgentOf.keys()]);
    const ticksOf = new Map(); // tickId -> body id (chain member or sub-agent) it's recorded_by
    for (const e of edges) {
      if (e.type !== "recorded_by" || !bodyIds.has(e.target)) continue;
      if (!ticksOf.has(e.source)) ticksOf.set(e.source, e.target);
    }
    return { subAgentOf, ticksOf };
  }
  function disposeStorylineAxis() {
    for (const e of storylineAxisEntries) e.div.remove();
    storylineAxisEntries = [];
  }
  function clearStorylineState() {
    if (storylineLines) {
      scene.remove(storylineLines);
      storylineLines.geometry.dispose();
      storylineLines.material.dispose();
      storylineLines = null;
    }
    disposeStorylineAxis();
    storylineActive = false;
    storylineChainIds = new Set();
    storylineSubAgentOf = new Map();
    storylineTickOf = new Map();
    storylineMaxSubrowOffsetPx = 0;
  }
  // a dedicated straight-line overlay -- NOT updatePathEdges (its own cross-project bow/
  // bundle logic answers a different question, "how far apart are two projects", which
  // means nothing on a time axis where every body sits in the same single view).
  function buildStorylineLines() {
    if (storylineLines) {
      scene.remove(storylineLines);
      storylineLines.geometry.dispose();
      storylineLines.material.dispose();
      storylineLines = null;
    }
    const segs = [];
    for (const e of edges) {
      if (!STORYLINE_LINE_TYPES.has(e.type)) continue;
      if (!pathReachable.has(e.source) || !pathReachable.has(e.target)) continue;
      const a = idById.get(e.source), b = idById.get(e.target);
      if (!a || !b) continue;
      segs.push(a, b);
    }
    if (!segs.length) return;
    const positions = new Float32Array(segs.length * 3);
    const otherPositions = new Float32Array(segs.length * 3);
    const colors = new Float32Array(segs.length * 3);
    const ec = new THREE.Color("#58a6ff");
    for (let i = 0; i < segs.length; i += 2) {
      const a = segs[i], b = segs[i + 1];
      positions[i * 3] = a.x || 0; positions[i * 3 + 1] = a.y || 0; positions[i * 3 + 2] = -0.1;
      positions[(i + 1) * 3] = b.x || 0; positions[(i + 1) * 3 + 1] = b.y || 0; positions[(i + 1) * 3 + 2] = -0.1;
      otherPositions[i * 3] = b.x || 0; otherPositions[i * 3 + 1] = b.y || 0; otherPositions[i * 3 + 2] = -0.1;
      otherPositions[(i + 1) * 3] = a.x || 0; otherPositions[(i + 1) * 3 + 1] = a.y || 0; otherPositions[(i + 1) * 3 + 2] = -0.1;
      colors[i * 3] = ec.r; colors[i * 3 + 1] = ec.g; colors[i * 3 + 2] = ec.b;
      colors[(i + 1) * 3] = ec.r; colors[(i + 1) * 3 + 1] = ec.g; colors[(i + 1) * 3 + 2] = ec.b;
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geo.setAttribute("otherPosition", new THREE.BufferAttribute(otherPositions, 3));
    geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    storylineLines = new THREE.LineSegments(geo, makeEdgeFadeMaterial());
    scene.add(storylineLines);
  }
  // "the axis carries date labels; zoom scrubs time": regenerated (not just repositioned)
  // on every deliberate zoom step (syncStorylineAxis, called from zoomAt/fitToNodes) over
  // whatever time window the camera's own current frustum actually covers -- a reader
  // zoomed into one decade of a long chain sees date labels for that decade, not the
  // whole span. Cheap to fully rebuild: STORYLINE_AXIS_TICK_COUNT+1 divs, never more.
  function buildStorylineAxis(fromT, toT) {
    disposeStorylineAxis();
    if (!Number.isFinite(fromT) || !Number.isFinite(toT) || toT <= fromT) return;
    const wpp = maxViewSize / wrap.clientHeight;
    const axisY = -((storylineMaxSubrowOffsetPx + 40) * wpp);
    for (let i = 0; i <= STORYLINE_AXIS_TICK_COUNT; i++) {
      const frac = i / STORYLINE_AXIS_TICK_COUNT;
      const t = fromT + frac * (toT - fromT);
      const x = ((t - storylineMinT) / (storylineMaxT - storylineMinT || 1)) * storylineAxisWidthWorld;
      const div = document.createElement("div");
      div.className = "lod-glyph-label storyline-axis-label";
      div.textContent = new Date(t * 1000).toISOString().slice(0, 10);
      labelsEl.appendChild(div);
      storylineAxisEntries.push({ t, x, y: axisY, div });
    }
  }
  function positionStorylineAxis() {
    for (const e of storylineAxisEntries) {
      _screenV.set(e.x, e.y, 0).project(camera);
      e.div.style.left = `${(_screenV.x * 0.5 + 0.5) * wrap.clientWidth}px`;
      e.div.style.top = `${(-_screenV.y * 0.5 + 0.5) * wrap.clientHeight}px`;
    }
  }
  function syncStorylineAxis() {
    if (!storylineActive) return;
    const halfW = (camera.right - camera.left) / 2;
    const visLeft = camera.position.x - halfW, visRight = camera.position.x + halfW;
    const clamp = (v) => Math.max(0, Math.min(storylineAxisWidthWorld, v));
    const fromT = storylineMinT +
      (clamp(visLeft) / (storylineAxisWidthWorld || 1)) * (storylineMaxT - storylineMinT);
    const toT = storylineMinT +
      (clamp(visRight) / (storylineAxisWidthWorld || 1)) * (storylineMaxT - storylineMinT);
    buildStorylineAxis(fromT, toT);
  }
  async function renderStoryline(id, opts) {
    const t0 = performance.now();
    const options = opts || {};
    const restored = egoSaved ? new Set(egoSaved.keys()) : null;
    restoreEgoLayout();
    if (restored) syncMovedInstancePositions(restored);
    clearDrillState();
    clearEgoGroupState();
    disposeProjectAnchors();
    clearStorylineState();

    selectedId = id;
    pathFocusId = id;
    if (!options.skipStackPush) pushFocusStack(id);

    const adj = buildSuccessionAdjacency();
    const chainIds = buildStorylineChain(id, adj);
    const { subAgentOf, ticksOf } = buildStorylineBranchesAndTicks(chainIds);
    pathReachable = new Set([...chainIds, ...subAgentOf.keys(), ...ticksOf.keys()]);
    focusBasePathReachable = new Set(pathReachable);

    let minT = Infinity, maxT = -Infinity;
    for (const rid of pathReachable) {
      const nd = idById.get(rid);
      if (!nd) continue;
      const t = nd.createdAt || 0;
      if (t < minT) minT = t;
      if (t > maxT) maxT = t;
    }
    if (!Number.isFinite(minT) || !Number.isFinite(maxT)) { minT = 0; maxT = 1; }
    const timeSpan = Math.max(maxT - minT, 1);
    const wpp = maxViewSize / wrap.clientHeight;
    const axisWidth = STORYLINE_AXIS_WIDTH_PX * wpp;
    const timeToX = (t) => ((t - minT) / timeSpan) * axisWidth;
    storylineMinT = minT; storylineMaxT = maxT; storylineAxisWidthWorld = axisWidth;

    egoSaved = new Map();
    for (const rid of pathReachable) {
      const nd = idById.get(rid);
      if (nd) egoSaved.set(rid, { x: nd.x, y: nd.y });
    }
    for (const rid of chainIds) {
      const nd = idById.get(rid);
      if (!nd) continue;
      nd.x = timeToX(nd.createdAt || minT);
      nd.y = 0;
    }
    const subAgentRow = new Map(); // parentId -> siblings placed so far (staggers them)
    storylineMaxSubrowOffsetPx = STORYLINE_ROW_OFFSET_PX;
    for (const [subId, parentId] of subAgentOf) {
      const nd = idById.get(subId);
      if (!nd) continue;
      const n = subAgentRow.get(parentId) || 0;
      subAgentRow.set(parentId, n + 1);
      const dir = n % 2 === 0 ? 1 : -1;
      const tier = Math.floor(n / 2); // sqrt(tier) is injective on tier -- never repeats
      const offsetPx = STORYLINE_ROW_OFFSET_PX + Math.sqrt(tier) * STORYLINE_SUBROW_STEP_PX;
      if (offsetPx > storylineMaxSubrowOffsetPx) storylineMaxSubrowOffsetPx = offsetPx;
      nd.x = timeToX(nd.createdAt || minT);
      nd.y = dir * offsetPx * wpp;
    }
    for (const [tickId, bodyId] of ticksOf) {
      const nd = idById.get(tickId), body = idById.get(bodyId);
      if (!nd || !body) continue;
      nd.x = timeToX(nd.createdAt || minT);
      nd.y = body.y;
    }
    syncMovedInstancePositions(new Set(egoSaved.keys()));
    storylineChainIds = chainIds;
    storylineSubAgentOf = subAgentOf;
    storylineTickOf = ticksOf;
    storylineActive = true;
    buildStorylineLines();
    buildStorylineAxis(minT, maxT);

    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const rid of pathReachable) {
      const nd = idById.get(rid);
      if (!nd || nd.x == null || nd.y == null) continue;
      minX = Math.min(minX, nd.x); maxX = Math.max(maxX, nd.x);
      minY = Math.min(minY, nd.y); maxY = Math.max(maxY, nd.y);
    }
    if (Number.isFinite(minX)) { frameBox(minX, maxX, minY, maxY, { pad: 200, labelPx: 240, topPx: 70, botPx: 40 }); syncStorylineAxis(); }

    applyDim();
    buildEdgeLines(idToNode, edges);
    if (onFocus) onFocus(id);
    setStatus(`storyline: ${chainIds.size} chain, ${subAgentOf.size} sub-agents, ` +
      `${ticksOf.size} ticks`);
    settleFrame();
    syncStorylineAxis();
    scheduleLabelPick();
    markDirty();
    if (window.__spaceDebugTiming) console.debug("renderStoryline sync ms:", performance.now() - t0);
    paintSelection();
    await showPanel(id);
  }

  // THE DRILL, items 2/4: "the walk stops at a container... containers passed through are
  // single anchor nodes, so a thread-to-decision walk across two projects reads as two
  // anchors and the path." The ordinary ego walk (bfsHops over outAdjPath/inAdjPath) only
  // ever follows PATH_EDGE_TYPES, never structural/container edges, so it already never
  // walks INTO a container -- nothing to enforce there. What's new: when the reachable set
  // spans more than one real project, each distinct project gets one small anchor label
  // (not per member) so a cross-project path still reads as "which project is this part of"
  // at a glance; clicking an anchor drills into that project's own container view.
  let projectAnchorEntries = [];
  function disposeProjectAnchors() {
    for (const e of projectAnchorEntries) e.div.remove();
    projectAnchorEntries = [];
  }
  // "unfiled" and "system" are where objects without a project are drawn, not projects
  function isProjectKey(key) { return !!key && key !== "unfiled" && key !== "system"; }
  function buildProjectObjectIndex() {
    projectObjectByName = new Map();
    for (const nd of idToNode) {
      if (nd.type === "SoftwareProject" && nd.label) projectObjectByName.set(`repo:${nd.label}`.toLowerCase(), nd.id);
    }
  }
  function buildProjectAnchors(focusId) {
    disposeProjectAnchors();
    const byProject = new Map(); // project name -> {sumX,sumY,count}
    for (const rid of pathReachable) {
      const nd = idById.get(rid);
      if (!nd || !isProjectKey(nd.project)) continue;
      const agg = byProject.get(nd.project) || { sumX: 0, sumY: 0, count: 0 };
      agg.sumX += nd.x || 0; agg.sumY += nd.y || 0; agg.count++;
      byProject.set(nd.project, agg);
    }
    if (byProject.size < 2) return; // one project (or none) -- nothing to distinguish
    for (const [proj, agg] of byProject) {
      const x = agg.sumX / agg.count, y = agg.sumY / agg.count;
      const targetId = projectObjectByName.get(proj.toLowerCase());
      const div = document.createElement("div");
      div.className = "lod-glyph-label ego-drill-label";
      div.style.cursor = targetId ? "pointer" : "default";
      div.textContent = `${Osiris.projectDisplayName(proj)} (${agg.count})`;
      if (targetId) {
        div.addEventListener("click", (ev) => { ev.stopPropagation(); focusObject(targetId); });
      }
      labelsEl.appendChild(div);
      projectAnchorEntries.push({ x, y, div });
    }
  }
  function positionProjectAnchors() {
    for (const e of projectAnchorEntries) {
      _screenV.set(e.x, e.y, 0).project(camera);
      e.div.style.left = `${(_screenV.x * 0.5 + 0.5) * wrap.clientWidth}px`;
      e.div.style.top = `${(-_screenV.y * 0.5 + 0.5) * wrap.clientHeight}px`;
    }
  }

  // THE DRILL: under a project filter a visible node with hidden cross-project links shows
  // a small counted stub; clicking the stub reveals that project's part of the path without
  // unhiding the project. Computed once per filter change (setHiddenProjects calls
  // buildProjectStubs), never per-frame; a full edge scan is a rare, deliberate act's cost,
  // not a render one.
  //
  // MAX_PROJECT_STUBS: live verification (repo:osiris filtered to itself) caught a real
  // freeze here: osiris's own cross-project fan-out (works_in: 8,363 edges) produced 12,273
  // distinct (node, hiddenProject) boundary pairs, one real DOM div each, repositioned via
  // positionProjectStubs() on every render frame. That's the same declutter problem labels
  // already solve (pickLabels' own top-N-by-degree-in-viewport): keep the biggest,
  // most-informative stubs, drop the rest, same as the doc comment above already promises
  // ("a small counted stub") but the code never actually bounded. THE STUB AGGREGATION FIX
  // went further: even capped, 80 divs reading "+N in unfiled" all stacked on the same spot
  // was still noise, not signal; two problems, not one. "unfiled" is never a real, pickable
  // project (the repo dropdown never lists it), so it should never read as a hidden-project
  // boundary at all. And the per-node grouping was the wrong unit: a visible project can
  // have hundreds of individual boundary nodes into the same one hidden project; the
  // legible fact is "this project has N links into that project," not N separate one-node
  // stubs. Regrouped to (visible node's own project, hidden project), capped tighter now
  // that aggregation already does most of the decluttering.
  const MAX_PROJECT_STUBS = 20;
  let projectStubEntries = []; // [{x, y, visibleProject, hiddenProject, count, div}]
  function disposeProjectStubs() {
    for (const e of projectStubEntries) e.div.remove();
    projectStubEntries = [];
  }
  function buildProjectStubDivs() {
    for (const entry of projectStubEntries) {
      const div = document.createElement("div");
      div.className = "lod-glyph-label ego-drill-label";
      div.style.cursor = "pointer";
      div.textContent = `+${entry.count} in ${Osiris.projectDisplayName(entry.hiddenProject)}`;
      div.title = entry.hiddenProject; // THE NAME, NEVER THE SLUG: full canonical on hover
      div.addEventListener("click", (ev) => { ev.stopPropagation(); revealProjectStub(entry); });
      labelsEl.appendChild(div);
      entry.div = div;
    }
  }
  function buildProjectStubs() {
    disposeProjectStubs();
    if (hiddenProjects.size === 0) return;
    // one entry per (visible node's own PROJECT, hidden project) pair -- not per node.
    const groups = new Map(); // key -> {visibleProject, hiddenProject, count}
    for (const e of edges) {
      const na = idById.get(e.source), nb = idById.get(e.target);
      if (!na || !nb) continue;
      const aHidden = hiddenProjects.has(na.project), bHidden = hiddenProjects.has(nb.project);
      if (aHidden === bHidden) continue; // both or neither hidden -- not a filter boundary
      const visible = aHidden ? nb : na, hiddenNd = aHidden ? na : nb;
      if (!nodeVisible(visible)) continue; // the visible side must actually be shown itself
      if (!isProjectKey(hiddenNd.project)) continue; // never a real, pickable project
      const key = `${visible.project}|${hiddenNd.project}`;
      const g = groups.get(key) || { visibleProject: visible.project, hiddenProject: hiddenNd.project, count: 0 };
      g.count++;
      groups.set(key, g);
    }
    if (!groups.size) { projectStubEntries = []; return; }
    // THE STUB PLACEMENT FIX: place each at the project boundary toward its hidden
    // project's centroid; every project's own centroid and radius, in one pass over
    // idToNode (real positions exist regardless of visibility), so a stub for (osiris,
    // projA) and one for (osiris, projB) fan out toward projA's and projB's own real
    // direction instead of both landing on osiris's own centroid and stacking there.
    const sums = new Map(); // project -> {sx, sy, n}
    for (const nd of idToNode) {
      const s = sums.get(nd.project) || { sx: 0, sy: 0, n: 0 };
      s.sx += nd.x || 0; s.sy += nd.y || 0; s.n++;
      sums.set(nd.project, s);
    }
    const centroids = new Map();
    for (const [project, s] of sums) centroids.set(project, { x: s.sx / s.n, y: s.sy / s.n });
    // radius = the SAME 98th-percentile trim fitToNodes' own camera fit uses, not the raw
    // max: osiris's own real max distance runs tens of thousands of units past its own
    // tightly-fit view (a few far outliers), which placed every stub for it off-screen
    // entirely -- worse than the "stacked in one column" this fix set out to cure.
    const visibleProjects = new Set([...groups.values()].map((g) => g.visibleProject));
    const distances = new Map(); // project -> sorted distances, only for projects we need
    for (const p of visibleProjects) distances.set(p, []);
    for (const nd of idToNode) {
      const arr = distances.get(nd.project);
      if (!arr) continue;
      const c = centroids.get(nd.project);
      arr.push(Math.hypot((nd.x || 0) - c.x, (nd.y || 0) - c.y));
    }
    const radii = new Map();
    for (const [project, arr] of distances) {
      if (!arr.length) { radii.set(project, 0); continue; }
      arr.sort((a, b) => a - b);
      radii.set(project, arr[Math.min(arr.length - 1, Math.floor(arr.length * 0.98))]);
    }
    const all = [...groups.values()].map((g) => {
      const vc = centroids.get(g.visibleProject), hc = centroids.get(g.hiddenProject);
      let x = vc ? vc.x : 0, y = vc ? vc.y : 0;
      if (vc && hc) {
        const dx = hc.x - vc.x, dy = hc.y - vc.y;
        const dist = Math.hypot(dx, dy) || 1;
        const r = (radii.get(g.visibleProject) || 0) + 60; // a small margin past the project edge
        x = vc.x + (dx / dist) * r;
        y = vc.y + (dy / dist) * r;
      }
      return { x, y, visibleProject: g.visibleProject, hiddenProject: g.hiddenProject, count: g.count, div: null };
    });
    all.sort((a, b) => b.count - a.count);
    projectStubEntries = all.slice(0, MAX_PROJECT_STUBS);
    buildProjectStubDivs();
  }
  function positionProjectStubs() {
    // de-overlap: aggregation alone still leaves every hidden-project stub rooted in the
    // same visible project at roughly the same centroid (once measured as 80 stubs stacked
    // on one spot); nudge a colliding stub straight down past whatever already claimed that
    // screen slot, same greedy idea positionLabels' own overlapsPlaced uses, kept
    // local/independent since stubs are a bounded (<=20), separate pass.
    const placed = [];
    const W = 90, H = 16, GAP = 4;
    for (const entry of projectStubEntries) {
      if (!entry.div) continue;
      _screenV.set(entry.x, entry.y, 0).project(camera);
      let x = (_screenV.x * 0.5 + 0.5) * wrap.clientWidth;
      let y = (-_screenV.y * 0.5 + 0.5) * wrap.clientHeight;
      let tries = 0;
      while (tries < 12 && placed.some((b) => Math.abs(b.x - x) < W && Math.abs(b.y - y) < H + GAP)) {
        y += H + GAP;
        tries++;
      }
      placed.push({ x, y });
      entry.div.style.left = `${x}px`;
      entry.div.style.top = `${y}px`;
    }
  }
  // reveals every hidden-project-side node this stub's own (visibleProject, hiddenProject)
  // pair touches -- adds them to revealedStubIds (nodeVisible/applyDim's own override),
  // never touches hiddenProjects itself, so the rest of that project stays hidden.
  function revealProjectStub(entry) {
    for (const e of edges) {
      const na = idById.get(e.source), nb = idById.get(e.target);
      if (!na || !nb) continue;
      if (na.project === entry.visibleProject && nb.project === entry.hiddenProject) revealedStubIds.add(nb.id);
      if (nb.project === entry.visibleProject && na.project === entry.hiddenProject) revealedStubIds.add(na.id);
    }
    applyDim();
    buildEdgeLines(idToNode, edges);
    buildProjectStubs(); // this stub's own count may now be satisfied and disappear
    markDirty();
  }

  // a second LineSegments drawn over the dim base edges: the reachable path edges (bright,
  // with direction, a vertex-colour gradient, brighter at the source/dependent end, dimmer
  // at the target/depended-on end, per Osiris's own from_id->to_id convention). An earlier
  // "the focused object's structural edges draw on focus only" carve-out is gone (THE LAST
  // RENDERER: an edge draws only when both ends are visible, no structural-hop exception);
  // it used to draw every structural edge touching the focus regardless of whether the
  // other end was ever positioned or visible, which for a container-scale focus
  // (repo:osiris, ~20k structural neighbours) meant thousands of lines fanning to scattered
  // original positions, a solid disc of edges. A structural edge among the reachable set
  // (e.g. a drill's own center-to-member link) still draws through the ordinary base layer
  // (buildEdgeLines) if the legend's own structural checkbox is opted back in; no separate
  // exception needed or wanted any more.
  let pathHighlightEdges = null;
  const PATH_EDGE_BRIGHT = new THREE.Color(0x58a6ff);
  const PATH_EDGE_DIM = new THREE.Color(0x58a6ff).multiplyScalar(0.35);
  // CROSS-PROJECT FOCUS EDGE BUNDLING: cross-project edges longer than a threshold in
  // screen pixels draw as bundled quadratic curves with alpha falling with length. Scoped
  // to the focus overlay only (this function); THE LAST RENDERER's own "no bundling,
  // straight lines" rule stays in force for the base dim layer (buildEdgeLines); this
  // reopens rendering for focus/preview specifically, not a blanket reversal.
  const BUNDLE_SCREEN_PX_THRESHOLD = 220;
  const BUNDLE_CURVE_SEGMENTS = 14;
  const BUNDLE_BOW_PX = 60; // how far the curve's own midpoint bows off the straight line
  const BUNDLE_ALPHA_FLOOR = 0.15; // never fades a real edge to invisible, same spirit as uMinAlpha
  function updatePathEdges() {
    if (pathHighlightEdges) {
      scene.remove(pathHighlightEdges);
      pathHighlightEdges.geometry.dispose();
      pathHighlightEdges.material.dispose();
      pathHighlightEdges = null;
    }
    markDirty();
    if (!pathFocusId) return;
    const wpp = worldPerPx();
    const pos = [], col = [];
    for (const e of edges) {
      const onPath = PATH_EDGE_TYPES.has(e.type) && pathReachable.has(e.source) && pathReachable.has(e.target);
      if (!onPath) continue;
      const a = idById.get(e.source), b = idById.get(e.target);
      if (!a || !b) continue;
      const ax = a.x || 0, ay = a.y || 0, bx = b.x || 0, by = b.y || 0;
      const worldLen = Math.hypot(bx - ax, by - ay);
      const screenLen = worldLen / wpp;
      const crossProject = a.project && b.project && a.project !== b.project;
      if (!crossProject || screenLen <= BUNDLE_SCREEN_PX_THRESHOLD) {
        pos.push(ax, ay, -0.05, bx, by, -0.05);
        col.push(PATH_EDGE_BRIGHT.r, PATH_EDGE_BRIGHT.g, PATH_EDGE_BRIGHT.b,
          PATH_EDGE_DIM.r, PATH_EDGE_DIM.g, PATH_EDGE_DIM.b);
        continue;
      }
      // alpha falls with length past the threshold, baked into the vertex color here (this
      // material has no separate alpha attribute), scaling the bright/dim endpoints toward
      // black so additive blending reads as dimmer without ever hitting true zero.
      const over = (screenLen - BUNDLE_SCREEN_PX_THRESHOLD) / BUNDLE_SCREEN_PX_THRESHOLD;
      const alpha = Math.max(BUNDLE_ALPHA_FLOOR, 1 / (1 + over)); // Reinhard-shaped falloff, bounded
      const midX = (ax + bx) / 2, midY = (ay + by) / 2;
      const nx = -(by - ay) / worldLen, ny = (bx - ax) / worldLen; // unit perpendicular
      const bow = BUNDLE_BOW_PX * wpp;
      const ctrlX = midX + nx * bow, ctrlY = midY + ny * bow;
      let px = ax, py = ay;
      for (let s = 1; s <= BUNDLE_CURVE_SEGMENTS; s++) {
        const t = s / BUNDLE_CURVE_SEGMENTS;
        const omt = 1 - t;
        const x = omt * omt * ax + 2 * omt * t * ctrlX + t * t * bx;
        const y = omt * omt * ay + 2 * omt * t * ctrlY + t * t * by;
        pos.push(px, py, -0.05, x, y, -0.05);
        const t0 = (s - 1) / BUNDLE_CURVE_SEGMENTS;
        const c0 = PATH_EDGE_DIM.clone().lerp(PATH_EDGE_BRIGHT, 1 - t0).multiplyScalar(alpha);
        const c1 = PATH_EDGE_DIM.clone().lerp(PATH_EDGE_BRIGHT, 1 - t).multiplyScalar(alpha);
        col.push(c0.r, c0.g, c0.b, c1.r, c1.g, c1.b);
        px = x; py = y;
      }
    }
    if (!pos.length) return;
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(new Float32Array(pos), 3));
    geo.setAttribute("color", new THREE.Float32BufferAttribute(new Float32Array(col), 3));
    pathHighlightEdges = new THREE.LineSegments(
      geo, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.85 }));
    scene.add(pathHighlightEdges);
  }

  // ---- pan + zoom: looking only, never changes what's loaded --------------------------
  // a browser fires a real "click" event at pointerup even after a long drag, as long as it
  // lands back on the same element: dragging and releasing used to refocus on a random
  // object. Track total drag distance and only treat the click handler's pick as genuine
  // below a small pixel threshold; anything past that was a pan, not a click, and the
  // trailing click event is swallowed.
  let dragging = false, lastX = 0, lastY = 0, dragDistance = 0;
  const CLICK_SLOP_PX = 4;
  renderer.domElement.addEventListener("pointerdown", (ev) => {
    dragging = true; lastX = ev.clientX; lastY = ev.clientY; dragDistance = 0;
  });
  window.addEventListener("pointerup", () => { dragging = false; });
  window.addEventListener("pointermove", (ev) => {
    if (!dragging) return;
    const dx = ev.clientX - lastX, dy = ev.clientY - lastY;
    lastX = ev.clientX; lastY = ev.clientY;
    dragDistance += Math.hypot(dx, dy);
    const wpx = (camera.right - camera.left) / wrap.clientWidth;
    const wpy = (camera.top - camera.bottom) / wrap.clientHeight;
    camera.position.x -= dx * wpx;
    camera.position.y += dy * wpy;
    // no scheduleLabelUpdate() here: label positions are repainted on every render this
    // markDirty() triggers (render-on-demand, see the loop below); only which labels show
    // is still debounced (scheduleLabelPick).
    markDirty();
    scheduleLabelPick();
  });

  // O(1) regardless of node count now: sizing lives in the shader (aRadiusPx * a live
  // uWorldPerPx uniform, see makeInstancedCircleMaterial), so a zoom step only ever writes
  // one float per material (the draw mesh's and pick mesh's own uWorldPerPx) instead of
  // rewriting 49,019 instance matrices.
  function rescaleForZoom() {
    const wpp = worldPerPx();
    if (meshUniforms) meshUniforms.uWorldPerPx.value = wpp;
    if (pickUniforms) pickUniforms.uWorldPerPx.value = wpp;
    // no edge-style call here any more: the edge-fade shader (makeEdgeFadeMaterial) reads
    // screen length straight off projectionMatrix/modelViewMatrix every render, already
    // current every frame with zero extra work on a zoom step.
  }

  // wheel = looking only, cursor-anchored (zoom used to not be anchored at the cursor),
  // coalesced to one update per animation frame no matter how many wheel events land in
  // that frame (a real trackpad/mouse burst is 20-60 events, each one used to trigger its
  // own full rescale; now each just accumulates a delta, and one zoomAt() runs per frame).
  let pendingWheelDelta = 0, wheelClientX = 0, wheelClientY = 0, wheelRafPending = false;
  let wheelReceivedAt = 0; // wheel-hang instrumentation only
  function zoomAt(clientX, clientY, deltaY) {
    const t = window.__spaceWheelTiming ? performance.now() : 0;
    const rect = wrap.getBoundingClientRect();
    const nx = rect.width ? (clientX - rect.left) / rect.width : 0.5;
    const ny = rect.height ? (clientY - rect.top) / rect.height : 0.5;
    const worldX = camera.position.x + THREE.MathUtils.lerp(camera.left, camera.right, nx);
    const worldY = camera.position.y + THREE.MathUtils.lerp(camera.top, camera.bottom, ny);
    viewSize = Math.max(minViewSize, Math.min(Math.max(maxViewSize, frameCeil), viewSize * Math.exp(deltaY * 0.001)));
    updateFrustum();
    const t1 = window.__spaceWheelTiming ? performance.now() : 0;
    // re-anchor: keep the same world point under the cursor after the frustum resize.
    camera.position.x = worldX - THREE.MathUtils.lerp(camera.left, camera.right, nx);
    camera.position.y = worldY - THREE.MathUtils.lerp(camera.top, camera.bottom, ny);
    rescaleForZoom();
    syncRibbonResolve();
    syncStorylineAxis();
    syncCommunityVisibility();
    const t2 = window.__spaceWheelTiming ? performance.now() : 0;
    scheduleLabelPick();
    markDirty();
    if (window.__spaceWheelTiming) {
      console.debug("[wheel] zoomAt: frustum", (t1 - t).toFixed(2), "ms; rescale", (t2 - t1).toFixed(2), "ms; total", (performance.now() - t).toFixed(2), "ms");
    }
  }
  function applyPendingWheel() {
    wheelRafPending = false;
    if (pendingWheelDelta === 0) return;
    const deltaY = pendingWheelDelta;
    pendingWheelDelta = 0;
    if (window.__spaceWheelTiming) console.debug("[wheel] applyPendingWheel fired, rAF delay from wheel event:", (performance.now() - wheelReceivedAt).toFixed(2), "ms");
    zoomAt(wheelClientX, wheelClientY, deltaY);
  }
  renderer.domElement.addEventListener(
    "wheel",
    (ev) => {
      ev.preventDefault();
      if (window.__spaceWheelTiming && !wheelRafPending) wheelReceivedAt = performance.now();
      pendingWheelDelta += ev.deltaY;
      wheelClientX = ev.clientX; wheelClientY = ev.clientY;
      if (!wheelRafPending) { wheelRafPending = true; requestAnimationFrame(applyPendingWheel); }
    },
    { passive: false }
  );

  // ---- GPU picking (nearest-within-tolerance) ------------------------------------------
  // the original 1x1 pick was exact-pixel, no tolerance: two real clicks on genuinely
  // visible small nodes (4px, 8px) missed outright (selectedId/pickAt both null). Same root
  // cause made the hover card read empty on a real hover: it calls this same function.
  // Fixed by rendering a small box around the cursor instead of one pixel and picking
  // whichever hit id sits closest to the box's own centre; an exact hit still wins
  // immediately (distance 0), a near-miss within PICK_BOX/2 px now resolves too.
  const PICK_BOX = 33; // device px, odd: generous tolerance, still a trivial GPU readback
  const PICK_HALF = (PICK_BOX - 1) / 2;
  const pickTarget = new THREE.WebGLRenderTarget(PICK_BOX, PICK_BOX);
  const pickBuf = new Uint8Array(PICK_BOX * PICK_BOX * 4);
  // How many different dots sit within this many screen pixels of the pointer: when it is
  // more than one the dots cannot be told apart by aiming, and a click means their project.
  const CROWD_PX = 5;
  // Counts the dots within CROWD_PX of the pointer by position, so a dot hidden under another
  // still counts. Looks at what is shown (hidden types and projects, a focus's unreachable
  // objects are not under the pointer), dimmed ones included.
  function dotsUnder(clientX, clientY) {
    const rect = wrap.getBoundingClientRect();
    const wpp = viewSize / wrap.clientHeight;
    const wx = camera.position.x + (clientX - rect.left - wrap.clientWidth / 2) * wpp;
    const wy = camera.position.y - (clientY - rect.top - wrap.clientHeight / 2) * wpp;
    const reach = CROWD_PX * wpp, reach2 = reach * reach;
    let count = 0, project = null;
    for (const nd of idToNode) {
      const dx = nd.x - wx;
      if (dx > reach || dx < -reach) continue;
      const dy = nd.y - wy;
      if (dx * dx + dy * dy > reach2 || !nodeVisible(nd)) continue;
      count++;
      if (!project) project = nd.project;
    }
    return { count, project };
  }
  function pickAt(clientX, clientY) {
    const rect = renderer.domElement.getBoundingClientRect();
    // setViewOffset's (x,y) origin is top-left (matching a mouse event's own coordinates,
    // per its own docstring's tile-grid example: A/B/C at y=0 sit above D/E/F at y=h), not
    // WebGL's bottom-left convention. The earlier flip here was the real cause of clicks
    // missing the node visually under the cursor.
    const px = (clientX - rect.left) * (window.devicePixelRatio || 1);
    const py = (clientY - rect.top) * (window.devicePixelRatio || 1);
    camera.setViewOffset(
      renderer.domElement.width, renderer.domElement.height,
      px - PICK_HALF, py - PICK_HALF, PICK_BOX, PICK_BOX);
    renderer.setRenderTarget(pickTarget);
    renderer.render(pickScene, camera);
    renderer.setRenderTarget(null);
    camera.clearViewOffset();
    renderer.readRenderTargetPixels(pickTarget, 0, 0, PICK_BOX, PICK_BOX, pickBuf);
    let bestId = 0, bestDist = Infinity;
    for (let y = 0; y < PICK_BOX; y++) {
      for (let x = 0; x < PICK_BOX; x++) {
        const o = (y * PICK_BOX + x) * 4;
        const id = pickBuf[o] | (pickBuf[o + 1] << 8) | (pickBuf[o + 2] << 16);
        if (id === 0) continue;
        const dx = x - PICK_HALF, dy = y - PICK_HALF;
        const dist = dx * dx + dy * dy;
        if (dist < bestDist) { bestDist = dist; bestId = id; }
      }
    }
    return bestId === 0 ? null : idToNode[bestId - 1];
  }

  // Labels let the pointer through, so dragging and zooming work over them; what they name is
  // looked up from where they were last drawn. Later boxes are drawn on top.
  const LABEL_SLOP_PX = 5;
  function labelAt(clientX, clientY) {
    let near = null;
    const rect = wrap.getBoundingClientRect();
    const x = clientX - rect.left, y = clientY - rect.top;
    for (let i = labelBoxes.length - 1; i >= 0; i--) {
      const b = labelBoxes[i];
      if (x >= b.x0 && x <= b.x1 && y >= b.y0 && y <= b.y1) return b.nd;
      // just off its edge still means the name, unless another name is squarely under the pointer
      if (!near && x >= b.x0 - LABEL_SLOP_PX && x <= b.x1 + LABEL_SLOP_PX &&
          y >= b.y0 - LABEL_SLOP_PX && y <= b.y1 + LABEL_SLOP_PX) near = b.nd;
    }
    return near;
  }
  function openLabel(nd) {
    if (!nd.__isProjectFill && !nd.__isCommunity) { selectObject(nd.id); return; }
    if (nd.__isProjectFill && fillOfProject(nd.canonical)) { selectProject(nd.canonical); return; }
    // a region with no object of its own (unfiled, a community): go and look at it
    fitToNodes(idToNode.filter((o) => (nd.__isProjectFill
      ? o.project === nd.canonical : `community:${o.communityCode}` === nd.id) && nodeVisible(o)));
    scheduleLabelPick();
  }

  // a single click on a node is focus: select, inspector, hide, fit, one gesture. No
  // double-click, no Enter-to-promote; a click on empty canvas still clears. Back/Escape
  // are the only acts left that navigate history. DENSITY NOT DISCS simplifies this back to
  // an earlier shape: every object is drawn (and so pickable, same GPU pick pass) at every
  // zoom now, no separate glyph layer or drill-in branch to special-case any more.
  renderer.domElement.addEventListener("click", (ev) => {
    if (dragDistance > CLICK_SLOP_PX) return; // the trailing click after a real pan/drag
    const ringed = ringAt(ev.clientX, ev.clientY); // a running agent's ring is the agent
    if (ringed) { selectObject(ringed); return; }
    const named = labelAt(ev.clientX, ev.clientY); // a name is as much the object as its dot
    if (named) { openLabel(named); return; }
    const hit = pickAt(ev.clientX, ev.clientY);
    // every dot under the pointer counts, not only the one drawn on top: dots too close to
    // tell apart (a few pixels) stand for the project around them
    const crowd = dotsUnder(ev.clientX, ev.clientY);
    if (crowd.count >= 2) {
      const project = (hit && hit.project) || crowd.project;
      if (project && fillOfProject(project)) { selectProject(project); return; }
    }
    if (hit && crowd.count >= 1) { selectObject(hit.id); return; }
    const fill = fillAt(ev.clientX, ev.clientY);
    if (fill) selectProject(fill.name);
    else clearSelection();
  });

  // the hover card shows the label line plus type and project; the inspector (click) has
  // the rest. Debounced like the label pick (not every mousemove; pickAt is a real
  // render-target pass, cheap once, not something to run at full mouse-event rate) and
  // skipped entirely while dragging so it never fights a pan.
  let hoverNode = null;
  let hoverTimer = null;
  const hoverEl = document.createElement("div");
  hoverEl.className = "hover-card";
  hoverEl.hidden = true;
  wrap.appendChild(hoverEl);
  // THE UNMISTAKABLE FOCUS: a ring or halo around the clicked object itself; a plain HTML
  // overlay (same pattern as hoverEl above), sized off the focused node's own
  // aRadiusPx-equivalent screen size, never the WebGL scene.
  focusRingEl = document.createElement("div");
  focusRingEl.className = "focus-ring";
  focusRingEl.hidden = true;
  wrap.appendChild(focusRingEl);
  function positionFocusRing() {
    const nd = (selectedId || pathFocusId) ? idById.get(selectedId || pathFocusId) : null;
    if (!focusRingEl) return;
    if (!nd) { focusRingEl.hidden = true; return; }
    _screenV.set(nd.x || 0, nd.y || 0, 0).project(camera);
    const x = (_screenV.x * 0.5 + 0.5) * wrap.clientWidth;
    const y = (-_screenV.y * 0.5 + 0.5) * wrap.clientHeight;
    const r = Math.max(10, (nd.radiusPx || 6) + 6);
    focusRingEl.style.left = `${x}px`;
    focusRingEl.style.top = `${y}px`;
    focusRingEl.style.width = `${r * 2}px`;
    focusRingEl.style.height = `${r * 2}px`;
    focusRingEl.hidden = false;
  }
  // RUNNING AGENTS: a ring on each running agent's own object, coloured by Home's state, with a
  // small link back to its row on Home. One small read of /home every few seconds while the map
  // is showing; the snapshot is never refetched, and a ring is placed from idById each frame, so
  // an agent that arrives through the live feed gets its ring as soon as its dot exists.
  const RING_POLL_MS = 8000;
  const ringEls = new Map(); // job id -> its ring element
  let ringList = [];
  function setRings(sessions) {
    ringList = ringsFor(sessions);
    const keep = new Set(ringList.map((r) => r.job));
    for (const [job, el] of ringEls) if (!keep.has(job)) { el.remove(); ringEls.delete(job); }
    for (const r of ringList) {
      let el = ringEls.get(r.job);
      if (!el) {
        el = document.createElement("div");
        el.hidden = true;
        const tag = document.createElement("span");
        tag.className = "run-ring-name";
        el.appendChild(tag);
        wrap.appendChild(el);
        ringEls.set(r.job, el);
      }
      el.dataset.job = r.job;
      el.className = "run-ring " + r.state;
      el.title = `${r.name}: ${r.state}`;
      el.firstChild.textContent = r.name;
    }
    // an agent newer than the held snapshot is asked for once, through the same in-place fold
    // the live feed uses; one that still never arrives just goes without a ring
    for (const r of ringList) {
      if (!nodesById.has(r.object) && !ringAsked.has(r.object)) {
        ringAsked.add(r.object); liveIds.add(r.object); liveRetired.delete(r.object);
      }
    }
    if (liveIds.size) scheduleLive(0);
    markDirty();
  }
  const ringAsked = new Set();
  // where each ring is on screen, for a click on it to select its agent
  let ringSpots = [];
  const overlaps = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
  function positionRunningRings() {
    ringSpots = [];
    const taken = []; // boxes of the short names already shown, in this canvas's pixels
    for (const r of ringList) {
      const el = ringEls.get(r.job), nd = idById.get(r.object);
      if (!el) continue;
      if (!nd || !nodeVisible(nd)) { el.hidden = true; continue; }
      _screenV.set(nd.x || 0, nd.y || 0, 0).project(camera);
      const rad = Math.max(8, (nd.radiusPx || 6) + 4);
      const x = (_screenV.x * 0.5 + 0.5) * wrap.clientWidth, y = (-_screenV.y * 0.5 + 0.5) * wrap.clientHeight;
      el.style.left = `${x}px`;
      el.style.top = `${y}px`;
      el.style.width = `${rad * 2}px`;
      el.style.height = `${rad * 2}px`;
      el.hidden = false;
      ringSpots.push({ x, y, rad, object: r.object });
      // the short name beside the ring, only where it fits: never over another name, a
      // control, or another agent's tag
      const tag = el.firstChild, w = r.name.length * 6.5 + 10;
      const box = [x + rad + 3, y - 8, x + rad + 3 + w, y + 8];
      const clear = box[2] <= wrap.clientWidth - 4 && !taken.some((b) => overlaps(box, b)) &&
        !labelBoxes.some((b) => overlaps(box, [b.x0, b.y0, b.x1, b.y1])) &&
        !controlBoxes.some((b) => overlaps(box, b));
      tag.hidden = !clear;
      if (clear) taken.push(box);
    }
  }
  function ringAt(clientX, clientY) {
    const rect = wrap.getBoundingClientRect();
    const x = clientX - rect.left, y = clientY - rect.top;
    let best = null;
    for (const s of ringSpots) {
      const d = Math.hypot(x - s.x, y - s.y);
      if (d <= s.rad + 3 && (!best || d < best.d)) best = { d, object: s.object };
    }
    return best && best.object;
  }
  async function readRunning() {
    if (!running || document.hidden) return;
    try {
      const res = await fetch("/home");
      if (res.ok) setRings((await res.json()).sessions);
    } catch (err) { /* the rings stay as they were until the next read */ }
  }
  setInterval(readRunning, RING_POLL_MS);
  readRunning();
  // THE UNMISTAKABLE FOCUS: the hover card shows the same identity string as the label plus
  // type, project and generation; label and card never disagree. labelTextFor(nd) is
  // already the same call pickLabels' own div.textContent uses; label and card were already
  // structurally incapable of disagreeing, since both read the identical function on the
  // identical node.
  // THE HONEST GENERATION FIX: this count is succeeded_from hop depth, not the seat's own
  // generation numeral the label string carries (a roman numeral, seat_generation); for a
  // seat whose own succession chain has gaps or a different root, the two numbers
  // genuinely differ (a real seat measured: label roman numeral XLIV / seat_generation 44,
  // this count 43). Parsing the label's own roman numeral client-side would silently break
  // on every future label-format change the server makes; named for what it actually
  // measures instead of claiming to be the generation.
  let succeededFromNext = null; // built lazily, once: id -> id it succeeded (older)
  let succeededFromMembers = null; // ids appearing anywhere in a succeeded_from edge
  function computeGeneration(nd) {
    if (!succeededFromNext) {
      succeededFromNext = new Map();
      succeededFromMembers = new Set();
      for (const e of edges) {
        if (e.type !== "succeeded_from") continue;
        succeededFromNext.set(e.source, e.target);
        succeededFromMembers.add(e.source);
        succeededFromMembers.add(e.target);
      }
    }
    if (!succeededFromMembers.has(nd.id)) return null;
    let count = 0, cur = nd.id, guard = 0;
    while (succeededFromNext.has(cur) && guard++ < 200) { cur = succeededFromNext.get(cur); count++; }
    return count + 1;
  }
  function updateHoverCard(nd) {
    const generation = computeGeneration(nd);
    hoverEl.innerHTML = `<div class="hover-label">${Osiris.esc(labelTextFor(nd))}</div>` +
      `<div class="hover-meta" title="${nd.project ? Osiris.esc(nd.project) : ""}">${nd.type}` +
      `${nd.project ? " · " + Osiris.esc(Osiris.projectDisplayName(nd.project)) : ""}` +
      `${generation != null ? " · chain depth " + generation : ""}</div>`;
  }
  function positionHoverCard(clientX, clientY) {
    const rect = wrap.getBoundingClientRect();
    hoverEl.style.left = `${clientX - rect.left + 14}px`;
    hoverEl.style.top = `${clientY - rect.top + 14}px`;
  }
  renderer.domElement.addEventListener("mousemove", (ev) => {
    if (dragging) { hoverEl.hidden = true; hoverNode = null; return; }
    positionHoverCard(ev.clientX, ev.clientY);
    const named = labelAt(ev.clientX, ev.clientY);
    renderer.domElement.style.cursor = named || hoverNode ? "pointer" : "";
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => {
      const hit = named && idById.has(named.id) ? named : named ? null : pickAt(ev.clientX, ev.clientY);
      renderer.domElement.style.cursor = named || hit ? "pointer" : "";
      hoverNode = hit || null;
      if (hit) { updateHoverCard(hit); hoverEl.hidden = false; } else { hoverEl.hidden = true; }
    }, 80);
  });
  renderer.domElement.addEventListener("mouseleave", () => {
    clearTimeout(hoverTimer);
    hoverEl.hidden = true;
    hoverNode = null;
  });

  // ---- SELECTION: what a click does. One click selects and nothing moves: the object gets a
  // ring, its direct links draw bright, everything else dims, the panel shows it. The camera
  // shifts only when the object would otherwise be out of sight. Dots too close to tell apart
  // stand for their project: the click selects the project and zooms to fit it. Back and Esc
  // undo one step each, a zoom included. "Show connections" (in the panel) is the only way into
  // the rearranged view, which is focusObject below.
  function fillOfProject(canonical) { return projectFills.find((d) => d.canonical === canonical) || null; }
  function fillAt(clientX, clientY) {
    const rect = wrap.getBoundingClientRect();
    const nx = (clientX - rect.left) / rect.width, ny = (clientY - rect.top) / rect.height;
    const wx = camera.position.x + THREE.MathUtils.lerp(camera.left, camera.right, nx);
    const wy = camera.position.y + THREE.MathUtils.lerp(camera.top, camera.bottom, ny);
    let best = null;
    for (const d of projectFills) {
      if (Math.hypot(wx - d.cx, wy - d.cy) > Math.max(d.radius, 1)) continue;
      if (!best || d.radius < best.radius) best = d; // the innermost circle
    }
    return best;
  }
  function cameraState() { return { x: camera.position.x, y: camera.position.y, viewSize }; }
  function setCamera(c) {
    camera.position.x = c.x; camera.position.y = c.y; viewSize = c.viewSize;
    frameCeil = Math.max(frameCeil, viewSize * 2); // see zoomAt: the layout's scale stays put
    updateFrustum();
    camera.updateMatrixWorld(true);
    rescaleForZoom();
    syncRibbonResolve();
    syncStorylineAxis();
    syncCommunityVisibility();
    scheduleLabelPick();
    markDirty();
  }
  function pushStep() {
    undoStack.push({ sel: selectedId, cam: cameraState() });
    if (undoStack.length > 50) undoStack.shift();
  }
  function paintSelection() {
    selNeighbors = new Set();
    const pairs = [];
    if (selectedId && idById.has(selectedId)) {
      for (const e of edges) {
        const other = e.source === selectedId ? e.target : e.target === selectedId ? e.source : null;
        if (other == null || other === selectedId || !idById.has(other)) continue;
        if (!selNeighbors.has(other)) pairs.push(other);
        selNeighbors.add(other);
      }
    }
    applyDim();
    if (selectionLines) {
      scene.remove(selectionLines);
      selectionLines.geometry.dispose();
      selectionLines.material.dispose();
      selectionLines = null;
    }
    const a = selectedId ? idById.get(selectedId) : null;
    if (a && pairs.length) {
      const pos = [], col = [];
      for (const id of pairs.slice(0, 6000)) {
        const b = idById.get(id);
        if (!nodeVisible(b)) continue;
        pos.push(a.x || 0, a.y || 0, -0.04, b.x || 0, b.y || 0, -0.04);
        col.push(PATH_EDGE_BRIGHT.r, PATH_EDGE_BRIGHT.g, PATH_EDGE_BRIGHT.b,
          PATH_EDGE_BRIGHT.r, PATH_EDGE_BRIGHT.g, PATH_EDGE_BRIGHT.b);
      }
      if (pos.length) {
        const geo = new THREE.BufferGeometry();
        geo.setAttribute("position", new THREE.Float32BufferAttribute(new Float32Array(pos), 3));
        geo.setAttribute("color", new THREE.Float32BufferAttribute(new Float32Array(col), 3));
        selectionLines = new THREE.LineSegments(
          geo, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.9 }));
        scene.add(selectionLines);
      }
    }
    markDirty();
  }
  // Pan, never zoom, and only when the object is out of sight or under the toolbar strip.
  function keepInView(id) {
    const nd = idById.get(id);
    if (!nd || !nodeVisible(nd)) return;
    _screenV.set(nd.x || 0, nd.y || 0, 0).project(camera);
    const w = wrap.clientWidth, h = wrap.clientHeight;
    const x = (_screenV.x * 0.5 + 0.5) * w, y = (-_screenV.y * 0.5 + 0.5) * h;
    const m = 48;
    if (x >= m && x <= w - m && y >= m + 24 && y <= h - m) return;
    setCamera({ x: nd.x || 0, y: nd.y || 0, viewSize });
  }
  async function selectObject(id, opts = {}) {
    if (!id) { clearSelection(); return; }
    if (!opts.noPush && id !== selectedId) pushStep();
    if (!selectedId && !pathFocusId && !opts.fromTrail) focusStack = [];
    if (!opts.fromTrail) pushFocusStack(id);
    selectedId = id;
    paintSelection();
    if (!opts.keepCamera) keepInView(id);
    if (onFocus) onFocus(id);
    await showPanel(id);
  }
  function selectProject(canonical) {
    const d = fillOfProject(canonical);
    if (!d) return;
    const pid = projectObjectByName.get(canonical.toLowerCase());
    if (!pid || pid === selectedId) { // no object of its own, or already chosen: just frame it
      if (!pid) pushStep();
      frameBox(d.cx - d.radius, d.cx + d.radius, d.cy - d.radius, d.cy + d.radius,
        { min: 60, pad: d.radius * 0.1 });
      setCamera(cameraState());
      if (!pid) clearSelection({ noPush: true });
      return;
    }
    pushStep();
    frameBox(d.cx - d.radius, d.cx + d.radius, d.cy - d.radius, d.cy + d.radius,
      { min: 60, pad: d.radius * 0.1 });
    setCamera(cameraState());
    return selectObject(pid, { noPush: true, keepCamera: true });
  }
  function clearSelection(opts = {}) {
    if (!selectedId) return;
    if (!opts.noPush) pushStep();
    inspectTurn++; // an answer still on its way belongs to what was just cleared
    selectedId = null;
    paintSelection();
    showEmptyPanel();
    if (onFocus) onFocus(null);
  }
  function showEmptyPanel() {
    rightRail.className = "rail";
    rightRail.innerHTML =
      '<div class="insp-empty" id="insp">Click anything on the map to see what it is.</div>';
  }
  function leaveConnections() { clearFocus({ keepSelection: true }); }
  function goBack() {
    if (pathFocusId) { leaveConnections(); return; }
    const step = undoStack.pop();
    if (!step) { clearSelection({ noPush: true }); return; }
    setCamera(step.cam);
    if (step.sel) {
      const at = focusStack.map((f) => f.id).lastIndexOf(step.sel);
      focusStack.length = at < 0 ? 0 : at + 1;
      selectObject(step.sel, { noPush: true, keepCamera: true, fromTrail: true });
    } else { focusStack = []; clearSelection({ noPush: true }); }
  }
  // Esc is Back, unless something else on the page wants it first.
  window.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape" || !running || ev.defaultPrevented) return;
    const t = ev.target;
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return;
    if (document.querySelector(".peek-overlay.on")) return;
    if (!pathFocusId && !selectedId && !undoStack.length) return;
    ev.stopImmediatePropagation();
    goBack();
  }, true);

  function clearFocus(opts = {}) {
    inspectTurn++; // an inspector answer still on its way belongs to what was just cleared
    if (!opts.keepSelection) selectedId = null;
    pathFocusId = null;
    includeDownstream = false; // "what came after" belongs to one connections view
    if (downstreamBtn) downstreamBtn.textContent = "Show what came after";
    pathReachable = new Set();
    const restored = egoSaved ? new Set(egoSaved.keys()) : null;
    restoreEgoLayout();
    if (restored) syncMovedInstancePositions(restored);
    clearDrillState();
    clearEgoGroupState();
    clearStorylineState();
    focusBasePathReachable = new Set();
    disposeProjectAnchors();
    applyDim();
    // review flaw #1: the BASE edge layer is its own static geometry (built once from
    // node x/y at buildEdgeLines time) -- hiding a NODE's own instance (aVisible=0) never
    // touched its EDGES, so the whole unreachable graph stayed drawn in faint lines after a
    // focus. Rebuilding here (nodeVisible already gates on pathReachable/hiddenNodeTypes)
    // is what actually drops them; clearing needs it too, to restore the full base layer.
    buildEdgeLines(idToNode, edges);
    updatePathEdges();
    frameCeil = 0;
    if (connectionsBase != null) { undoStack.length = Math.min(undoStack.length, connectionsBase); connectionsBase = null; }
    if (!opts.keepSelection) showEmptyPanel();
    setStatus(`${idToNode.length} objects, ${edges.length} edges`);
    if (mapView) {
      camera.position.x = mapView.x; camera.position.y = mapView.y; viewSize = mapView.viewSize;
      mapView = null;
      updateFrustum();
      rescaleForZoom();
      syncRibbonResolve();
      syncCommunityVisibility();
      scheduleLabelPick();
      markDirty();
    }
    paintSelection(); // the bright links follow the dots back to where they were
    if (onFocus) onFocus(opts.keepSelection ? selectedId : null); // shares the clear with the table (console.js)
    if (opts.keepSelection && selectedId) showPanel(selectedId); // its button reads "Show connections" again
  }

  fitBtn.addEventListener("click", () => {
    fitToNodes(visibleNodesForFit());
    scheduleLabelPick();
  });
  if (upBtn) upBtn.addEventListener("click", clearFocus);
  if (backBtn) backBtn.addEventListener("click", goBack);
  // the downstream toggle (was "Widen": depth is unlimited by default now, so raising a cap
  // is moot). Off by default; re-runs the current focus on toggle.
  if (downstreamBtn) {
    downstreamBtn.textContent = "Show what came after";
    downstreamBtn.addEventListener("click", () => {
      includeDownstream = !includeDownstream;
      downstreamBtn.textContent = includeDownstream ? "Hide what came after" : "Show what came after";
      if (pathFocusId) focusObject(pathFocusId, { skipStackPush: true });
    });
  }
  function pushFocusStack(id) {
    if (focusStack.length && focusStack[focusStack.length - 1].id === id) return;
    focusStack.push({ id, open: null });
    if (focusStack.length > 50) focusStack.shift();
  }
  function rememberOpenGroup() {
    const here = focusStack[focusStack.length - 1];
    if (!here || here.id !== pathFocusId) return;
    here.open = { type: drillExpandedType, typePages: drillPageCount,
      key: egoGroupExpandedKey, keyPages: egoGroupPageCount };
  }
  function openTrailStep(i) {
    if (i < 0) { clearFocus(); return; }
    if (i >= focusStack.length) return;
    focusStack.length = i + 1;
    if (pathFocusId) { focusObject(focusStack[i].id, { skipStackPush: true, open: focusStack[i].open }); return; }
    selectObject(focusStack[i].id, { fromTrail: true });
  }
  // ---- FOCUS = THE TREE TO SOURCE: a single click is the whole gesture now, select,
  // inspector, hide, fit, all synchronous, all client-side off the already-loaded edge list
  // (never a network wait; `inspect(id)`'s own fetch is awaited last, below, and never
  // gates any of this). Walks upstream by default until roots, downstream only when
  // toggled on, hides everything unreachable (no dim), relays out the reachable set
  // locally (the ego-layout amendment), fits the camera, then the inspector fetch fills in
  // after.
  const WIDEN_CAP = 12;
  async function focusObject(id, opts) {
    // focusObject(null) (a stray call with no real hit, the footer's own "focused-badge"
    // onclick, or a failed pick) used to set pathFocusId=null yet still walk and report
    // "focused: 1 reachable" against a degenerate single-null-entry set.
    if (!id) { clearFocus(); return; }
    if (!pathFocusId) {
      mapView = { x: camera.position.x, y: camera.position.y, viewSize };
      connectionsBase = undoStack.length;
      if ((!opts || !opts.skipStackPush) && !selectedId) focusStack = [];
    }
    // THE DRILL: a container-scale focus never runs the ordinary ego walk at all; it would
    // either blow straight past MAX_EGO_NODES or (worse, an observed bug) silently
    // truncate while updatePathEdges still drew every one of the focus's own uncapped
    // structural edges, a solid disc.
    if (isContainerFocus(id)) { await renderContainerDrill(id, opts); return; }
    // THE STORYLINE: an Agent focus lays out on a time axis instead of the ordinary
    // ranked-column ego tree; checked after the container gate (an Agent is never a
    // CONTAINER_FOCUS_TYPES member, so this never races it).
    if (isAgentFocus(id)) { await renderStoryline(id, opts); return; }
    if (storylineActive) clearStorylineState(); // leaving a storyline for an ordinary focus
    clearDrillState(); // leaving a drill (if any) for an ordinary small-object focus
    const t0 = performance.now();
    const options = opts || {};
    selectedId = id;
    pathFocusId = id;
    focusDepth = options.depth || FOCUS_DEPTH_DEFAULT;
    const hopsUp = bfsHops(outAdjPath, id, focusDepth);
    const hopsDown = includeDownstream ? bfsHops(inAdjPath, id, focusDepth) : new Map([[id, 0]]);
    pathReachable = new Set([...hopsUp.keys(), ...hopsDown.keys()]);
    // "focus is never empty": live measurement found a degree-8 Decision with no
    // PATH_EDGE_TYPES links reaching only itself and collapsing the camera fit to a point.
    // When the walk finds nothing beyond the focused node itself, widen one hop over its
    // own structural edges instead (ranked as upstream, hop 1, for the ego layout below),
    // still just this node's real neighbours, never a synthetic minimum. This loop once had
    // no cap at all: a real high-degree object (repo:osiris, structural degree 20k+) has
    // few/no PATH_EDGE_TYPES links of its own, so pathReachable.size<=1 was true and this
    // fallback alone reproduced the exact same whole-graph blowup the rank cap above was
    // built to prevent. Same MAX_EGO_NODES cap.
    if (pathReachable.size <= 1) {
      // a handful only: the folded counts beside the object already stand for the rest, and a
      // column of three hundred names cannot be read or framed
      for (const e of edges) {
        if (pathReachable.size >= WIDEN_CAP) break;
        if (!isStructuralLike(e.edgeClass)) continue;
        const other = e.source === id ? e.target : e.target === id ? e.source : null;
        if (other == null || pathReachable.has(other)) continue;
        pathReachable.add(other);
        hopsUp.set(other, 1);
      }
    }
    if (!options.skipStackPush) pushFocusStack(id);
    if (onFocus) onFocus(id); // shares the selection with an embedding table (console.js)

    // ONE-HOP FOCUS: the provenance-path walk above stays the base reachable set (unchanged
    // semantics); the one-hop-all-types focus is additive on top of it. A fresh focus onto
    // a different object resets the group/page expand state; re-focusing the same one (or a
    // group/"more" click within it) keeps it.
    focusBasePathReachable = new Set(pathReachable);
    focusHopsUp = hopsUp; focusHopsDown = hopsDown;
    if (egoGroupFocusId !== id) { egoGroupExpandedKey = null; egoGroupPageCount = 1; }
    if (options.open) { egoGroupExpandedKey = options.open.key; egoGroupPageCount = options.open.keyPages; }
    egoGroupFocusId = id;

    // EGO RELAYOUT: focus at centre, ancestors ranked leftward by hop (roots farthest
    // left), downstream (if on) ranked rightward; distance rational instead of the
    // world-unit spread. The one-hop groups/anchors, camera refit, edge rebuild and status
    // line all live in renderFocusEgoGroups now, shared with every group/"more" click after
    // this one so they behave identically.
    renderFocusEgoGroups(id, hopsUp, hopsDown);
    // everything above is client-side and synchronous, within a 100ms budget; only the
    // inspector's own network fetch happens after, unawaited by the visual. Logged, not
    // asserted, since a live DevTools/CPU throttle can't be simulated in a unit test; the
    // discipline is the guarantee, not this one measurement.
    if (window.__spaceDebugTiming) console.debug("focusObject sync ms:", performance.now() - t0);
    paintSelection();
    await showPanel(id);
  }

  let inspectTurn = 0;
  // The panel on the right is the one shared detail panel (osiris.js).
  function objectName(obj) {
    return obj.name || obj.title || obj.label || obj.summary || (obj.canonical || "").replace(/^[a-z]+:/, "") || obj.type;
  }
  async function showPanel(id) {
    const turn = ++inspectTurn;
    rightRail.className = "rail";
    await Osiris.showObject(rightRail, id, {
      onPick: (pickId) => selectObject(pickId),
      onShowConnections: (pickId) => focusObject(pickId),
      onOpenConversation: (job) => { if (typeof window.openConversation === "function") window.openConversation(job); },
    });
    if (turn !== inspectTurn || idById.has(id)) return;
    // an object with no dot yet still selects; say so, and name it in the trail
    const note = document.createElement("div");
    note.className = "insp-empty";
    note.style.cssText = "margin-bottom:10px";
    note.textContent = "This object has no dot on the map yet. New ones are placed every few minutes.";
    rightRail.prepend(note);
    try {
      const obj = await (await fetch(`/objects/${id}`)).json();
      if (turn === inspectTurn) {
        unplacedLabels.set(id, String(objectName(obj)).slice(0, 40));
        if (typeof window.renderBreadcrumbs === "function") window.renderBreadcrumbs();
      }
    } catch (err) { /* the trail keeps its placeholder */ }
  }
  const inspect = showPanel;

  // no double-click or Enter: a click already is focus, so the old Enter-promotes-selection
  // listener (and the dblclick listener above it) are retired outright, not left as
  // harmless redundancy.

  // one search, one gesture: the in-canvas "Find a node" box is gone; the header omnibox
  // (console.js's own runOmniSearch/execOmniItem) drives the graph directly now, a hit
  // always focuses (click and Enter no longer differ, matching the canvas's own "one
  // gesture").

  // LABELS ARE NAMES: Agent by handle/name, SoftwareProject by repo name, Person by name,
  // everything else type + short title. One line, hard-truncated at 40 chars with an
  // ellipsis. The server's own `labels` wire header (fixed live to resolve a real
  // summary/title/subject/name assertion for every type; a Commit's own label now carries
  // its real subject line straight off the wire) computes exactly this rule server-side,
  // index-aligned to object_ids; nd.label is already the final text, synchronous, no
  // per-node network fetch for any type. The earlier Commit-only client-side upgrade
  // (fetchCommitSubject) is retired outright now that the gap it patched is closed at the
  // source.
  function fallbackLabel(nd) { return `${nd.type} ${nd.id.slice(0, 8)}`; }
  function labelTextFor(nd) { return nd.label || fallbackLabel(nd); }

  // THE LAST RENDERER: labels for the top-N objects by degree inside the current viewport,
  // de-overlapped, at every zoom. No separate project-label pass any more; a project's own
  // name just is whatever object in it has the highest degree in view. Candidacy is
  // nodeVisible(nd) (already the single source of truth for hidden types/hidden
  // projects/focus-reachability everywhere else in this file) intersected with the
  // camera's own world-space frustum bounds; a node must genuinely be on screen to be a
  // label candidate, not merely "near the camera centre" (the old rule, which could label
  // something off past the edge of the viewport).
  // N_LABELS/labeledNodes/labelDivs/labelWidths/labelPickTimer are declared much earlier in
  // this function now (with _placed); see that declaration's own comment for why.
  function scheduleLabelPick() {
    if (labelPickTimer) return;
    labelPickTimer = setTimeout(() => { labelPickTimer = null; pickLabels(); }, 150);
  }
  // THE PROJECT LABEL BUDGET: a project earns its place by size in the same N_LABELS pool
  // object labels compete for; built as a stable pseudo-node per project (own
  // .x/.y/.degree so it drops into the identical sort/slice/declutter path with no
  // special-casing there), never real graph nodes, so `.id` is namespaced
  // (`project:<name>`) and `isLit` naturally never matches one. Rebuilt only when the
  // project model itself changes (buildProjectFillModel/buildProjectFillMeshes), not per
  // pick; identity stays stable across picks so labelDivs doesn't churn DOM nodes for a
  // project that stays labeled from one pick to the next. `projectLabelCandidates` itself
  // is declared up in THE PROJECT MODEL block, not here; buildProjectFillModel calls this
  // function during initSpace's own synchronous setup, well before this point in the file
  // would otherwise execute; declaring the `let` down here hit the exact TDZ crash class
  // THE LAST RENDERER's own commit message already named once (projectObjectByName).
  function buildProjectLabelCandidates() {
    projectLabelCandidates = projectFills
      .filter((d) => d.count >= PROJECT_LABEL_MIN_COUNT)
      .map((d) => ({
        __isProjectFill: true, id: `project:${d.name}`, name: d.name, canonical: d.canonical,
        x: d.cx, y: d.cy, degree: d.count,
      }));
  }
  // the controls drawn over the canvas, in its own pixels: a name under a button can be neither
  // read nor clicked. Measured when labels are picked, not on every frame.
  let controlBoxes = [];
  function measureControls() {
    const base = wrap.getBoundingClientRect();
    const over = [periodBar, levelBadge.parentElement, document.getElementById("graph-breadcrumbs"),
      statusEl];
    // the trail ends where the toolbar begins, however wide the toolbar is just now
    const tools = levelBadge.parentElement, trail = document.getElementById("graph-breadcrumbs");
    if (tools && trail && tools.offsetWidth) trail.style.right = `${wrap.clientWidth - (tools.getBoundingClientRect().left - base.left) + 10}px`;
    controlBoxes = over.filter((el) => el && el.offsetWidth).map((el) => {
      const r = el.getBoundingClientRect();
      return [r.left - base.left, r.top - base.top, r.right - base.left, r.bottom - base.top + LABEL_H];
    });
  }
  function pickLabels() {
    measureControls();
    const halfW = (camera.right - camera.left) / 2, halfH = (camera.top - camera.bottom) / 2;
    const minX = camera.position.x - halfW, maxX = camera.position.x + halfW;
    const minY = camera.position.y - halfH, maxY = camera.position.y + halfH;
    const inView = (nd) => nd.x >= minX && nd.x <= maxX && nd.y >= minY && nd.y <= maxY;
    // names go to what is lit; a dimmed object is named on hover
    const pool = idToNode.filter((nd) => nodeVisible(nd) && inView(nd) &&
      (nd.id === selectedId || !outsidePeriod(nd)));
    // a focus rearranges its own objects, so whole-graph region names would sit over nothing
    const projectPool = pathFocusId ? [] : projectLabelCandidates.filter(inView);
    // community labels only ever compete for a slot once communities are actually visible
    // (mid zoom); below that they'd just be noise nobody asked for yet, the exact same
    // reasoning the fill/ribbon gates above already use.
    const communityPool = communityRegionsVisible && !pathFocusId ? communityLabelCandidates.filter(inView) : [];
    // THE FOCUS LABEL POOL FIX: a plain top-N-by-degree sort ignores the focus entirely; a
    // real focus's own reachable set is mostly low-natural-degree nodes (Message, chain
    // members), so the pool filled with whatever happened to have the highest degree
    // elsewhere in the viewport, leaving most of what the reader actually focused on
    // unlabeled. Lit (focused/reachable/selected) nodes fill the pool first,
    // highest-degree-first among themselves; only remaining slots go to the ordinary
    // degree ranking. Acceptance: every reachable node gets a label slot up to N_LABELS.
    const isLit = (nd) => nd.id === pathFocusId || pathReachable.has(nd.id) || nd.id === selectedId;
    // live-verification finding: a project's own count (thousands) always beat an ordinary
    // node's degree by luck, so it never needed special priority; a community's own count
    // (order 10s-100s, same order as plenty of individual node degrees) does not have that
    // luck, and the plain degree sort silently crowded every community label out (0 ever
    // won a slot against ordinary high-degree nodes in the same view). A project/community
    // pseudo-node now sits in its own tier, between lit and ordinary; ranked by its own
    // size within that tier, never competing against unrelated object degree.
    const tier = (nd) => (nd.id === pathFocusId ? 3 : isLit(nd) ? 2 : (nd.__isProjectFill || nd.__isCommunity) ? 1 : 0);
    labeledNodes = pool.concat(projectPool, communityPool)
      .sort((a, b) => tier(b) - tier(a) || (b.degree || 0) - (a.degree || 0))
      .slice(0, N_LABELS);
    // reconcile DOM: remove divs for nodes no longer labeled, add for newly labeled ones;
    // reuses existing elements instead of an innerHTML rebuild every pick.
    const wanted = new Set(labeledNodes);
    for (const [nd, div] of labelDivs) {
      if (!wanted.has(nd)) { div.remove(); labelDivs.delete(nd); labelWidths.delete(nd); }
    }
    for (const nd of labeledNodes) {
      if (labelDivs.has(nd)) continue;
      const div = document.createElement("div");
      div.className = nd.__isProjectFill ? "lbl project-label"
        : nd.__isCommunity ? "lbl community-label" : "lbl";
      // fallback text now, swapped for the real name async (real nodes only)
      div.textContent = (nd.__isProjectFill || nd.__isCommunity)
        ? `${nd.name} (${nd.degree})` : labelTextFor(nd);
      // THE NAME, NEVER THE SLUG: the full canonical on hover, secondary
      if (nd.__isProjectFill) div.title = nd.canonical || "";
      labelsEl.appendChild(div);
      labelDivs.set(nd, div);
      // THE REAL-WIDTH DECLUTTER FIX: a long label (a Decision title can run 200px+) was
      // always boxed at the same fixed LABEL_W=90 for overlap purposes, regardless of its
      // own real rendered width; a genuine visual overlap the fixed-box declutter had no
      // way to catch. Measured once, right here, before the div is ever hidden (offsetWidth
      // reads 0 once `hidden`, display:none, applies, so this is the only safe moment).
      labelWidths.set(nd, div.offsetWidth || LABEL_W);
    }
    markDirty(); // newly (un)labeled divs need one more positionLabels() pass to place them
  }
  // runs on every render (render-on-demand now, not an unconditional per-frame loop, see
  // below), cheap (one project() + style write per already-chosen label, no sort, no DOM
  // create/destroy) so labels track the scene with zero perceptible lag whenever it fires.
  // DECLUTTER: present text without it looking like garbage. labeledNodes is already
  // nearest-to-camera-first (from pickLabels' own sort), so a plain greedy pass, show a
  // label unless its screen box would overlap one already placed this frame, keeps the
  // closest/most-relevant labels and silently drops the rest, rather than stacking dozens
  // of overlapping strings into an unreadable wall of text. _placed/overlapsPlaced
  // themselves are declared much earlier in this function now; see that declaration's own
  // comment for why.
  const LABEL_ROW_STEPS = [2, -1, 3, -2, 4, -3, 5, -4, 6, -5]; // +1 would cover the dot itself
  function placeLabel(nd, div, x, y, w, h) {
    div.style.left = `${x}px`;
    div.style.top = `${y}px`;
    // .lbl is drawn translate(-50%, -140%) from its anchor
    labelBoxes.push({ nd, x0: x - w / 2, x1: x + w / 2, y0: y - 1.4 * h, y1: y - 0.4 * h });
  }
  function reserveCounts() {
    for (const box of controlBoxes) _placed.push(box);
    for (const e of [...highDegreeBadgeEntries.filter((b) => idById.has(b.id)).map((b) =>
      ({ div: b.div, x: idById.get(b.id).x, y: idById.get(b.id).y })), ...drillNodeEntries, ...egoGroupEntries, ...egoContainerAnchorEntries,
      ...projectAnchorEntries]) {
      if (!e.div) continue;
      e.w = e.w || e.div.offsetWidth;
      _screenV.set(e.x, e.y, 0).project(camera);
      const x = (_screenV.x * 0.5 + 0.5) * wrap.clientWidth;
      const y = (-_screenV.y * 0.5 + 0.5) * wrap.clientHeight;
      _placed.push([x - e.w / 2, y - 7, x + e.w / 2, y + 17]);
    }
  }
  function positionLabels() {
    _placed.length = 0;
    labelBoxes.length = 0;
    reserveCounts(); // a count is a button: names go around it
    // THE LAST RENDERER: object titles show at every zoom now, no tier gate; the same
    // top-N-by-degree-in-viewport pool pickLabels() computed applies universally.
    for (const nd of labeledNodes) {
      const div = labelDivs.get(nd);
      if (!div) continue;
      _screenV.set(nd.x || 0, nd.y || 0, 0).project(camera);
      const x = (_screenV.x * 0.5 + 0.5) * wrap.clientWidth;
      let y = (-_screenV.y * 0.5 + 0.5) * wrap.clientHeight;
      const w = labelWidths.get(nd) || LABEL_W;
      // a project (or community) pseudo-node is never focus-reachable and never the
      // succession-chain declutter's own concern; it just competes for a slot and yields to
      // overlap like any ordinary (non-lit) label, keeping its own class untouched.
      if (nd.__isProjectFill || nd.__isCommunity) {
        if (overlapsPlaced(x, y, w)) { div.hidden = true; continue; }
        div.hidden = false;
        placeLabel(nd, div, x, y, w, LABEL_H);
        _placed.push([x - w / 2, y - LABEL_H, x + w / 2, y]);
        continue;
      }
      const lit = nd.id === pathFocusId || pathReachable.has(nd.id) || nd.id === selectedId;
      // THE CHAIN LABEL DECLUTTER: "lit labels always win their spot" is right for an
      // ordinary small reachable set, but a real succession chain (up to 50+ pinned
      // members, all lit since they're all in pathReachable) flooded the view into an
      // unbroken wall of identical labels; lit never used to yield to anything. A chain
      // member keeps that guarantee only at generation 1 (nearest the focus) or a multiple
      // of 5; every other generation declutters like an ordinary label instead.
      const generation = lit ? computeGeneration(nd) : null;
      const chainDeclutters = generation != null && generation !== 1 && generation % 5 !== 0;
      // THE STORYLINE (live-verification finding): in a storyline, pathReachable is the
      // whole chain+sub-agent+tick population, often thousands, so every storyline node
      // reads "lit," and the generation-modulo-5 exception above only ever fires for true
      // succeeded_from chain members, not the sub-agents/ticks that make up most of that
      // population. The result was 780 overlap pairs measured live against the real DOM. A
      // storyline never gets the "lit always wins" guarantee at all; every storyline label
      // declutters like an ordinary one; the focus node still wins its own slot in practice
      // because pickLabels' own isLit-first sort already places it first into an empty
      // _placed.
      const alwaysShown = lit && !storylineActive;
      // a lit label is always shown, but never on top of another: it steps to the nearest free
      // row above or below its object. With no row free it hides like any other: hovering the
      // object still names it, and a label nobody can read names nothing
      if (alwaysShown && !chainDeclutters && overlapsPlaced(x, y, w)) {
        const free = LABEL_ROW_STEPS.find((k) => !overlapsPlaced(x, y + k * LABEL_H, w));
        if (free) y += free * LABEL_H;
        else { div.hidden = true; continue; }
      }
      // lit/focused labels always win their spot (never declutter the thing you asked to
      // see) UNLESS this chain rule (or being in a storyline) says otherwise; ordinary
      // labels yield to anything already placed.
      if ((!alwaysShown || chainDeclutters) && overlapsPlaced(x, y, w)) { div.hidden = true; continue; }
      div.hidden = false;
      placeLabel(nd, div, x, y, nd.id === pathFocusId ? w * 1.4 : w, nd.id === pathFocusId ? 20 : 15);
      // THE UNMISTAKABLE FOCUS: the clicked object's own label is strictly bigger than a
      // merely-lit one, never just bold-and-bright; pinned is already true for it via `lit`
      // above, this is the "larger" half of the same ask.
      div.className = "lbl" + (lit ? " lit" : "") + (nd.id === pathFocusId ? " focus-label" : "");
      // the focus label is set larger than the text its width was measured in
      const grow = nd.id === pathFocusId ? 1.4 : 1;
      _placed.push([x - (w * grow) / 2, y - LABEL_H * grow, x + (w * grow) / 2, y]);
    }
    positionFocusRing();
    positionRunningRings();
    positionHighDegreeBadges();
    positionStorylineAxis();
    if (window.__spaceWheelTiming) {
      const t0 = performance.now();
      positionDrillDivs();
      const t1 = performance.now();
      positionProjectAnchors();
      const t2 = performance.now();
      positionProjectStubs();
      const t3 = performance.now();
      positionEgoGroups();
      const t4 = performance.now();
      console.debug("[wheel] positionLabels tail: drillDivs", (t1 - t0).toFixed(2),
        "ms; projectAnchors", (t2 - t1).toFixed(2), "ms; projectStubs", (t3 - t2).toFixed(2),
        "ms; egoGroups", (t4 - t3).toFixed(2), "ms");
    } else {
      positionDrillDivs();
      positionProjectAnchors();
      positionProjectStubs();
      positionEgoGroups();
    }
  }

  // the render loop itself is defined above (markDirty/renderIfDirty, right after the
  // camera/resize setup); render-on-demand per a live measurement: the old unconditional
  // rAF-plus-50ms-fallback loop rendered forever regardless of whether anything changed or
  // the tab/surface was even visible, which is real waste this fix removes rather than
  // papering over.
  pickLabels();
  markDirty();

  spaceWatch.observe(wrap); // measures at once, and draws: so not before everything above exists
  const api = {
    // from outside (search, table rows, Home) focusing an object selects it
    focusObject: selectObject, selectObject, showConnections: focusObject, leaveConnections,
    clearFocus, inspect, pause, resume, goBack, setHiddenTypes, setPeriod,
    openTrailStep, setRings,
    // Home's "On the map": a just-started agent has details before it has a dot
    showAgent(id) {
      return selectObject(id);
    },
    get view() { return cameraState(); },
    get undoDepth() { return undoStack.length; },
    get rings() { return ringList.map((r) => ({ ...r, shown: !!ringEls.get(r.job) && !ringEls.get(r.job).hidden })); },
    get trail() {
      return focusStack.map(({ id }) => ({
        id, label: idById.has(id) ? labelTextFor(idById.get(id)) : unplacedLabels.get(id) || "Loading…" }));
    },
    get period() { return { key: period, since: periodSince }; },
    setHiddenProjects,
    get idToNode() { return idToNode; },
    get edges() { return edges; },
    // THE WIRE EDGE CLASSES FIX: the effective per-type classification, the header's own
    // link_type_class when the wire carries one for that type (container already
    // normalized to structural), the client's classOfEdgeType fallback otherwise. Same
    // live-verification convention as the rest of this debug surface.
    effectiveEdgeClass(type) { return edgeClassByType[type] || classOfEdgeType(type); },
    get edgeClassByType() { return { ...edgeClassByType }; },
    get pathReachable() { return pathReachable; },
    get pathFocusId() { return pathFocusId; },
    get selectedId() { return selectedId; },
    // DRAWING THE WHOLE GRAPH: live-verification/report hooks, same convention as the rest
    // of this debug surface.
    get projectFills() { return projectFills.map((d) => ({ ...d })); },
    get highDegreeTargets() { return { ...highDegreeTargets }; },
    get ribbons() { return ribbons.map((r) => ({ ...r })); },
    get ribbonsResolvedKeys() { return [...ribbonsResolvedKeys]; },
    get projectLabelCandidateCount() { return projectLabelCandidates.length; },
    edgeAccounting,
    // THE STORYLINE: live-verification hooks, same convention.
    isAgentFocus,
    get storylineActive() { return storylineActive; },
    get storylineChainLength() { return storylineChainIds.size; },
    get storylineSubAgentCount() { return storylineSubAgentOf.size; },
    get storylineTickCount() { return storylineTickOf.size; },
    get storylineTimeSpanSeconds() { return storylineMaxT - storylineMinT; },
    get storylineAxisLabelCount() { return storylineAxisEntries.length; },
    get storylineMaxSubrowOffsetPx() { return storylineMaxSubrowOffsetPx; },
    // COMMUNITY REGIONS: live-verification hooks.
    get communities() { return communities.map((c) => ({ ...c })); },
    get communityRegionsVisible() { return communityRegionsVisible; },
    get communityRibbons() { return communityRibbons.map((r) => ({ ...r })); },
    get communityRibbonsResolvedKeys() { return [...communityRibbonsResolvedKeys]; },
    get communityLabelCandidateCount() { return communityLabelCandidates.length; },
    get communityZoomViewSize() { return communityZoomViewSize; },
    get communityRegionsDrawn() { return communityRegionsVisible ? communities.length : 0; },
    // THE LENS PANEL: live-verification hooks, same convention.
    isStructuralLike,
    get communitiesHiddenByLens() { return communitiesHiddenByLens; },
    get highDegreeBadgesHiddenByLens() { return highDegreeBadgesHiddenByLens; },
    get highDegreeBadgeEntryCount() { return highDegreeBadgeEntries.length; },
    get lensHashParam() { return new URLSearchParams(location.hash.replace(/^#/, "")).get(LENS_HASH_PARAM); },
    get hiddenNodeTypes() { return [...hiddenNodeTypes]; },
    readLensStateFromHash, applyLensStateFromHash,
    get edgeSegmentsDrawn() { return edgeLines ? edgeLines.geometry.attributes.position.count / 2 : 0; },
    get ribbonSegmentsDrawn() { return ribbonLines ? ribbonLines.geometry.attributes.position.count / 2 : 0; },
    camera, pickAt, mesh: () => mesh, worldPerPx, nodeScreenPx, renderer,
    // debug/test hooks only (same convention as window.__space always being exposed):
    // zoomAt bypasses the rAF-coalesced wheel path for direct exercise; forceRender skips
    // the dirty check for a synchronous frame.
    zoomAt, forceRender: () => { renderScene(); positionLabels(); },
    // same "debug/test hooks only" convention as forceRender above: skips
    // scheduleLabelPick's own 150ms debounce for direct live-verification exercise.
    pickLabelsNow: () => pickLabels(),
    // live-verification/test hooks for the top-N-by-degree label pool, same "debug hooks
    // alongside the real api" convention as zoomAt/forceRender above.
    get toneMapActive() { return !!sceneTarget; },
    get labeledNodeCount() { return labeledNodes.length; },
    get visibleLabelCount() { return [...labelDivs.values()].filter((d) => !d.hidden).length; },
    // THE DRILL: live-verification/test hooks for the container drill, cross-project
    // anchors, and the project-filter stub reveal.
    isContainerFocus, containerMembersByType,
    get drillContainerId() { return drillContainerId; },
    get drillNodeEntries() { return drillNodeEntries.map((e) => ({ key: e.key, kind: e.kind, type: e.type, count: e.count })); },
    get drillExpandedType() { return drillExpandedType; },
    expandDrillType(type) { drillExpandedType = type; drillPageCount = 1; return renderContainerDrill(drillContainerId, { skipStackPush: true }); },
    get projectAnchorCount() { return projectAnchorEntries.length; },
    get projectStubEntries() { return projectStubEntries.map((e) => ({ visibleProject: e.visibleProject, hiddenProject: e.hiddenProject, count: e.count })); },
    revealProjectStub,
    // THE ONE-HOP FOCUS: live-verification/test hooks, same convention as the container
    // drill's own hooks above.
    oneHopByTypeDirection,
    get egoGroupEntries() { return egoGroupEntries.map((e) => ({ key: e.key, kind: e.kind, type: e.type, direction: e.direction, count: e.count, x: e.x, y: e.y })); },
    get egoContainerAnchorEntries() { return egoContainerAnchorEntries.map((e) => ({ id: e.id, label: e.label })); },
    get egoGroupExpandedKey() { return egoGroupExpandedKey; },
    expandEgoGroup(key) { egoGroupExpandedKey = key; egoGroupPageCount = 1; renderFocusEgoGroups(pathFocusId, focusHopsUp, focusHopsDown); },
    get focusBasePathReachable() { return focusBasePathReachable; },
  };
  // Connected last: every binding applyLive touches exists by now. Resumes from the snapshot's
  // own watermark: the snapshot may come from the server's cache, so "now" would silently skip
  // whatever changed between it and this connection.
  try {
    const es = new EventSource(
      "/graph/stream/deltas" + (watermark != null ? `?since=${watermark}` : ""));
    es.onmessage = (ev) => {
      const change = changedIdsOf(ev.data);
      if (!change) return;
      for (const id of change.changed) { liveIds.add(id); liveRetired.delete(id); }
      for (const id of change.retired) { liveRetired.add(id); liveIds.delete(id); }
      scheduleLive(1000);
    };
    es.onerror = () => { /* browser auto-reconnects an EventSource; nothing to do here */ };
  } catch (err) {
    console.error("graph/stream/deltas unavailable", err);
  }
  window.__space = api; // kept for existing debugging/test scripts, same shape as before
  return api;
}
