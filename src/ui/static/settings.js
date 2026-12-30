/* Settings: how the console looks, the state of this computer, and every setting by its plain name.
 * The names come from GET /settings (src/config/settings_words.py). Nothing here belongs to another
 * page: backups and keys are on Backups, mail on Messages, suggestions to judge on Work. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
}
const SET_KEY = 'osiris.settings.at';
const SET_THEMES = [['system', 'Same as this device'], ['light', 'Light'], ['dark', 'Dark']];
// drafts: values typed but not saved, kept while moving between sections. why: the reasons typed.
// What the two set-up steps done in a terminal still need after the command.
const SET_TIPS = { recovery_verified: 'It asks for your PIN and a touch of your security key, and changes nothing.', key_tpm_sealed: 'Then log out and back in. Osiris does the rest by itself.' };
const PREFS = { at: 'look', items: null, groups: [], repairs: [], drafts: {}, why: {}, busy: {}, said: {}, more: {}, checked: {}, box: null, condense: null, condenseSay: null, failed: null };

// ── Text ────────────────────────────────────────────────────────────────────
function setShown(s, v) { return s.type === 'int' && s.scale > 1 ? Math.round(v / s.scale * 100) / 100 : v; }
function setSay(s, v) {
  if (s.type === 'bool') return v ? 'on' : 'off';
  var pick = (s.choices || []).find(function(c) { return c[0] === v; });
  if (pick) return pick[1];
  if (v === null || v === undefined || v === '') return s.empty ? s.empty.charAt(0).toLowerCase() + s.empty.slice(1) : 'empty';
  return setShown(s, v) + (s.unit ? ' ' + s.unit : '');
}
function setAsks(s) { return !!(s.requires_because || s.consequence === 'high' || s.type === 'secret_ref'); }
function setIsDraft(set, s) { return Object.prototype.hasOwnProperty.call(set.drafts, s.key); }
// What a typed value means, or why it cannot be saved.
function setRead(s, typed) {
  if (s.type === 'bool') return { value: !!typed };
  var t = String(typed).trim();
  if (s.type === 'int' || s.type === 'float') {
    var n = Number(t);
    if (!t || !isFinite(n)) return { error: 'Type a number.' };
    if (n < 0) return { error: 'Type 0 or more.' };
    n = n * (s.scale || 1);
    if (s.type === 'int') { if (s.scale === 1 && n !== Math.round(n)) return { error: 'Type a whole number.' }; n = Math.round(n); }
    return { value: n };
  }
  if (s.type === 'secret_ref') return t ? { value: t } : { error: 'Paste the new key first.' };
  if (s.type === 'path' || s.type === 'schedule') return { value: t || null };
  return { value: t };
}
function setInputHtml(set, s) {
  var id = 'set-' + s.key, draft = setIsDraft(set, s), v = draft ? set.drafts[s.key] : setShown(s, s.value), off = set.busy[s.key] ? ' disabled' : '';
  var tie = ' id="' + homeText(id) + '" data-set="' + homeText(s.key) + '" aria-describedby="' + homeText(id) + '-help"' + off;
  if (s.type === 'bool') return '<button type="button" role="switch" class="set-switch"' + tie + ' aria-labelledby="' + homeText(id) + '-name" aria-checked="' + !!v + '"><span></span></button>';
  if (s.type === 'secret_ref') return '<input type="password" autocomplete="off"' + tie + ' placeholder="' + (s.value && s.value.set ? 'Set. Paste a new one to replace it' : 'Not set') + '" value="' + homeText(draft ? v : '') + '">';
  if (s.choices && s.choices.length) return '<select' + tie + '>' + s.choices.map(function(c) { return '<option value="' + homeText(c[0]) + '"' + (c[0] === v ? ' selected' : '') + '>' + homeText(c[1]) + '</option>'; }).join('') + '</select>';
  var num = s.type === 'int' || s.type === 'float';
  return '<input type="text"' + (num ? ' inputmode="decimal" class="num"' : ' spellcheck="false" autocapitalize="off"') + tie + ' value="' + homeText(v === null || v === undefined ? '' : v) + '" placeholder="' + homeText(s.empty) + '">' + (s.unit ? '<span class="set-unit">' + homeText(s.unit) + '</span>' : '');
}
// Under a setting: the save form while something is typed, otherwise what differs from the usual.
function setFootHtml(set, s) {
  var said = set.said[s.key], key = homeText(s.key), busy = set.busy[s.key];
  var out = said ? '<p class="home-result ' + (said.ok ? 'ok' : 'bad') + '" role="' + (said.ok ? 'status' : 'alert') + '">' + homeText(said.text) + '</p>' : '';
  if (setIsDraft(set, s)) {
    var asks = setAsks(s), verb = s.type === 'bool' ? (set.drafts[s.key] ? 'Turn on' : 'Turn off') : s.type === 'secret_ref' ? 'Replace the key' : 'Save';
    return out + '<form class="set-form" data-set-form="' + key + '">' + (asks ? '<label for="set-why-' + key + '">Why are you changing this? It is kept with the change.</label><input id="set-why-' + key + '" data-set-why="' + key + '" class="home-text" value="' + homeText(set.why[s.key] || '') + '"' + (busy ? ' disabled' : '') + '>' : '') +
      '<div class="home-formrow"><button type="submit" class="home-act"' + (busy ? ' disabled aria-busy="true"' : '') + '>' + (busy ? 'Saving…' : verb) + '</button><button type="button" class="home-act" data-set-do="cancel" data-key="' + key + '"' + (busy ? ' disabled' : '') + '>Cancel</button><span class="home-hint">' + homeText(s.when) + '</span></div></form>';
  }
  if (s.type === 'secret_ref') return out;
  if (s.live !== null && s.live !== undefined && s.live !== s.value) out += '<p class="set-note">Now: ' + homeText(setSay(s, s.live)) + '</p>';
  if (JSON.stringify(s.value) !== JSON.stringify(s['default'])) out += '<p class="set-note">Usually ' + homeText(setSay(s, s['default'])) + '. <button type="button" class="set-link" data-set-do="usual" data-key="' + key + '">Put it back</button></p>';
  return out;
}
function setRowHtml(set, s) {
  var id = homeText('set-' + s.key), name = s.type === 'bool' ? '<span id="' + id + '-name" class="set-name">' + homeText(s.label) + '</span>' : '<label class="set-name" for="' + id + '">' + homeText(s.label) + '</label>';
  return '<div class="set-row" data-row="' + homeText(s.key) + '"><div class="set-words">' + name + '<p id="' + id + '-help">' + homeText(s.help) + '</p></div>' +
    '<div class="set-control">' + setInputHtml(set, s) + '</div><div class="set-foot" id="' + id + '-foot">' + setFootHtml(set, s) + '</div></div>';
}
function setGroupHtml(set, g) {
  var mine = (set.items || []).filter(function(s) { return s.group === g.key; });
  var rare = mine.filter(function(s) { return s.seldom; }), rows = function(l) { return l.map(function(s) { return setRowHtml(set, s); }).join(''); };
  var often = mine.filter(function(s) { return !s.seldom; });
  return '<p class="home-quiet">' + homeText(g.help) + (g.key === 'storage' ? ' <button type="button" class="set-link" data-set-do="backups">Open Backups</button>' : '') + '</p>' + rows(often) +
    (rare.length && often.length ? '<details class="set-more" data-more="' + g.key + '"' + (set.more[g.key] ? ' open' : '') + '><summary>Seldom needed (' + rare.length + ')</summary>' + rows(rare) + '</details>' : rows(rare));
}
function setLookHtml(now) {
  return '<div class="set-row"><div class="set-words"><span class="set-name" id="set-theme">Colours</span><p>Remembered in this browser.</p></div><div class="set-control"><div class="set-pick" role="group" aria-labelledby="set-theme">' +
    SET_THEMES.map(function(c) { return '<button type="button" data-set-theme="' + c[0] + '" aria-pressed="' + (c[0] === now) + '">' + c[1] + '</button>'; }).join('') + '</div></div></div>';
}
function setStepHtml(s) {
  var act = s.action || {}, cmd = { verify_recovery: 'osiris soul-key verify-recovery' }[act.kind] || (act.commands && act.commands[0]);
  var p = s.progress && s.progress.total ? ' ' + Math.round(100 * s.progress.done / s.progress.total) + '% done.' : '';
  return '<li class="' + (s.status === 'done' ? 'done' : s.status === 'needs_attention' ? 'bad' : '') + '"><span class="set-name">' + homeText(s.label) + '</span>' + (s.status === 'done' ? '' : '<p>' + homeText(s.reason || (s.mode === 'auto' ? 'Osiris does this by itself.' : '')) + p + (cmd && SET_TIPS[s.key] ? ' ' + SET_TIPS[s.key] : '') + '</p>' +
    (cmd ? '<button type="button" class="home-act" data-copy="' + homeText(cmd) + '" data-set-do="copy">Copy the command</button>' : act.kind ? '<button type="button" class="home-act" data-set-do="backups">Open Backups</button>' : '')) + '</li>';
}
function setBoxHtml(box) {
  if (!box) return '<p class="home-quiet">Checking…</p>';
  // an install that keeps no version set aside for updates has nothing to compare: then nothing is said about it
  var v = box.version, none = !!v && v.deploy_snapshot_sha === null;
  var ver = !v || v.error || !v.running_sha ? 'The running version could not be read.' : v.in_sync ? 'The running version is up to date.' : 'An update is ready but not running yet.';
  var out = (none ? '' : '<h3 class="set-head">Version</h3><p>' + ver + '</p>') + '<h3 class="set-head">Set-up</h3>';
  if (!box.steps) return out + '<p class="home-result bad" role="alert">The set-up could not be checked.</p>';
  // a step this install cannot do is not shown (each says what it needs); one line says what the full install adds
  var can = box.can || {}, steps = box.steps.filter(function(s) { return !s.needs || can[s.needs] !== false; });
  // an optional step left out is a choice, not something waiting
  var left = steps.filter(function(s) { return s.status !== 'done' && !s.optional; }), rest = steps.filter(function(s) { return left.indexOf(s) < 0; });
  return out + (left.length ? '<ul class="set-steps">' + left.map(setStepHtml).join('') + '</ul>' : '<p>Everything is set up.</p>') +
    (rest.length ? '<details class="set-more"><summary>' + (left.length ? 'Already done' : 'What was set up') + '</summary><ul class="set-steps">' + rest.map(setStepHtml).join('') + '</ul></details>' : '') +
    (can.deploy_units === false ? '<p>Copies of your records are made by hand here. <button type="button" class="set-link" data-set-do="backups">Open Backups</button></p>' : '') +
    (box.adds ? '<p class="home-quiet">' + homeText(box.adds).replace(/`([^`]+)`/g, '<code>$1</code>') + '</p>' : '') + setDialHtml(PREFS.condense) + setConnectedHtml(PREFS.connected);
}
// Where a chat is asked to hand over and condense, for each model in use: Osiris's own point, and the program's own beside it.
function setDialWords(t) { return !t ? 'Automatic' : (t % 1000000 === 0 ? (t / 1000000) + 'M' : Math.round(t / 1000) + 'k'); }
const SET_DIAL_STEPS = [100000, 150000, 200000, 300000, 400000, 500000, 700000, 1000000];
function setDialChoices(m, now, automaticWords) {
  var steps = SET_DIAL_STEPS.filter(function(x) { return x <= m.maximum; });
  if (now && steps.indexOf(now) < 0) steps = steps.concat([now]).sort(function(x, y) { return x - y; });
  return '<option value="auto"' + (now ? '' : ' selected') + '>' + automaticWords + '</option>' +
    steps.map(function(x) { return '<option value="' + x + '"' + (now === x ? ' selected' : '') + '>' + setDialWords(x) + '</option>'; }).join('');
}
function setDialHtml(c) {
  if (!c || !c.models || !c.models.length) return '';
  var say = PREFS.condenseSay;
  return '<h3 class="set-head">Where chats condense</h3><p class="home-quiet">A chat is asked to hand over what it knows and is then condensed. Osiris asks at the first point; the program condenses by itself at the second. A new value counts at the next hand-over; nothing is condensed by changing it. The program\u2019s value counts for a chat from its next start.</p>' +
    c.models.map(function(m) {
      var prog = m.program_text !== null && m.program_text !== undefined;
      return '<div class="set-dial"><strong>' + homeText(m.model) + '</strong> ' +
        '<label>Osiris asks at <select data-dial-model="' + homeText(m.model) + '">' + setDialChoices(m, m.tokens, 'Automatic (' + homeText(m.osiris_text) + ')') + '</select></label> <label>or a number of thousands <input type="text" inputmode="numeric" size="5" data-dial-own="' + homeText(m.model) + '" aria-label="Own number, in thousands of tokens"></label> ' +
        (prog && m.program !== null ? '<label>The program at <select data-dial-prog="' + homeText(m.model) + '">' + setDialChoices(m, typeof m.program === 'number' ? m.program : null, 'Automatic') + '</select></label>' :
          prog ? '<span class="home-quiet">The program condenses by itself, at its own point.</span>' : '<span class="home-quiet">The program\u2019s point is not known.</span>') +
        (m.env_wins ? '<p class="home-quiet">The environment of this service sets the program\u2019s point and wins over its settings file.</p>' : '') + '</div>';
    }).join('') +
    (c.kept ? '<p><button type="button" class="set-link" data-set-do="dial-undo">Put the program\u2019s settings file back as it was before the last change</button></p>' : '') +
    (say ? '<p class="' + (say.ok ? 'home-quiet' : 'home-result bad') + '" role="status">' + homeText(say.detail) + '</p>' : '');
}
async function setDialRead() {
  try { var r = await fetch('/condense/points'); PREFS.condense = r.ok ? await r.json() : null; } catch (e) { PREFS.condense = null; }
}
async function setDialPost(path, body) {
  try {
    var r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    var out = await r.json();
    PREFS.condenseSay = { ok: !!out.ok, detail: out.detail || (out.ok ? 'Done.' : 'It could not be done.') };
  } catch (e) { PREFS.condenseSay = { ok: false, detail: 'The console did not answer.' }; }
  await setDialRead(); setPaint(true);
}
// What is connected to the program on this computer, to look at: tools it can use and plugins it has. Nothing here changes them.
function setConnectedHtml(c) {
  if (!c || !c.known) return '';
  var tools = c.tools || [], plugins = c.plugins || [];
  var toolRows = tools.map(function(t) {
    return '<li><strong>' + homeText(t.name) + '</strong> ' + homeText(t.how) + (t.what ? ' (' + homeText(t.what) + ')' : '') + ', ' + homeText(t.where) + '</li>';
  }).join('');
  var plugRows = plugins.map(function(p) {
    return '<li><strong>' + homeText(p.name) + '</strong>' + (p.version && p.version !== 'unknown' ? ' ' + homeText(p.version) : '') + ', ' + (p.on ? 'on' : 'off') + (p.from ? ', from ' + homeText(p.from) : '') + '</li>';
  }).join('');
  return '<h3 class="set-head">Connected tools and plugins</h3><p class="home-quiet">What Claude Code has connected on this computer. This only shows them: nothing is started to ask, and nothing here changes them.</p>' +
    '<h4 class="set-head">Tools</h4>' + (toolRows ? '<ul class="set-steps">' + toolRows + '</ul>' : '<p class="home-quiet">None are connected.</p>') +
    '<h4 class="set-head">Plugins</h4>' + (plugRows ? '<ul class="set-steps">' + plugRows + '</ul>' : '<p class="home-quiet">' + homeText(c.why || 'None are installed.') + '</p>');
}
async function setConnectedRead() {
  try { var r = await fetch('/computer/connected'); PREFS.connected = r.ok ? await r.json() : null; } catch (e) { PREFS.connected = null; }
}
// A repair answers with counts under program names: read the plain numbers out, keep the rest folded.
function setCounts(out) {
  return Object.keys(out).filter(function(k) { return typeof out[k] === 'number'; }).map(function(k) { return k.replace(/_/g, ' ') + ': ' + out[k].toLocaleString(); });
}
function setRepairHtml(set, r) {
  var c = set.checked[r.key] || {}, key = homeText(r.key), busy = c.busy, out = '';
  if (c.error) out = '<p class="home-result bad" role="alert">' + homeText(c.error) + '</p>';
  else if (c.out) {
    var n = setCounts(c.out);
    out = '<p class="' + (c.done ? 'home-result ok' : 'set-note') + '" role="status">' + (c.done ? 'Done. ' : 'Nothing was changed yet. ') + homeText(n.join(', ')) + '</p><details class="set-more"><summary>Full answer</summary><pre>' + homeText(JSON.stringify(c.out, null, 2)) + '</pre></details>' +
      (c.done ? '' : r.command ? '<p class="set-note">This one is carried out from a terminal. <button type="button" class="set-link" data-set-do="copy" data-copy="' + homeText(r.command) + '">Copy the command</button></p>' :
        '<form class="set-form" data-repair-form="' + key + '"><label for="set-repair-' + key + '">Why are you doing this? It is kept with the change.</label><input id="set-repair-' + key + '" data-set-why="' + key + '" class="home-text" value="' + homeText(set.why[r.key] || '') + '"><div class="home-formrow"><button type="submit" class="home-act"' + (busy ? ' disabled' : '') + '>Carry it out</button></div></form>');
  }
  return '<div class="set-row" data-row="' + key + '"><div class="set-words"><span class="set-name">' + homeText(r.label) + '</span><p>' + homeText(r.help) + '</p></div><div class="set-control"><button type="button" class="home-act" data-set-do="check" data-key="' + key + '"' + (busy ? ' disabled aria-busy="true"' : '') + '>' + (busy ? 'Working…' : 'Check') + '</button></div><div class="set-foot">' + out + '</div></div>';
}
function setRepairsHtml(set) {
  return '<details class="set-more" data-more="repairs"' + (set.more.repairs ? ' open' : '') + '><summary>Repairs</summary><p class="home-quiet">Each looks for one known kind of damage. Checking changes nothing.</p>' + set.repairs.map(function(r) { return setRepairHtml(set, r); }).join('') + '</details>';
}
function setMenuHtml(set) {
  var row = function(k, n) { return '<button type="button" class="talk-pick" data-set-at="' + k + '"' + (set.at === k ? ' aria-current="true"' : '') + '><span class="talk-pick-name">' + homeText(n) + '</span></button>'; };
  return row('look', 'Appearance') + row('box', 'This computer') + set.groups.map(function(g) { return row(g.key, g.name); }).join('');
}
function setPageHtml(set, theme) {
  if (set.at === 'look') return setLookHtml(theme);
  if (set.at === 'box') return setBoxHtml(set.box) + (set.items && set.repairs.length ? setRepairsHtml(set) : '');
  if (set.failed) return '<p class="home-result bad" role="alert">Could not read the settings. ' + homeText(set.failed) + '</p><button type="button" class="home-act" data-set-do="retry">Try again</button>';
  if (!set.items) return '<p class="home-quiet">Loading…</p>';
  var g = set.groups.find(function(x) { return x.key === set.at; });
  return g ? setGroupHtml(set, g) : '';
}

// ── Page ────────────────────────────────────────────────────────────────────
function setEl(id) { return document.getElementById(id); }
function setItem(key) { return (PREFS.items || []).find(function(s) { return s.key === key; }); }
function setTitle() {
  var g = PREFS.groups.find(function(x) { return x.key === PREFS.at; });
  return { look: 'Appearance', box: 'This computer' }[PREFS.at] || (g ? g.name : 'Settings');
}
function setPaint(keep) {
  var body = setEl('set-body'); if (!body) return;
  var top = body.scrollTop;
  setEl('set-menu').innerHTML = setMenuHtml(PREFS);
  setEl('set-title').textContent = setTitle();
  body.innerHTML = setPageHtml(PREFS, window.OsirisTheme ? window.OsirisTheme.get() : 'system');
  body.scrollTop = keep ? top : 0;
}
// One row at a time, so typing elsewhere on the page is never disturbed.
function setPaintRow(key, focus) {
  var row = document.querySelector('.set-row[data-row="' + key + '"]'), s = setItem(key), r = PREFS.repairs.find(function(x) { return x.key === key; });
  if (row && (s || r)) row.outerHTML = s ? setRowHtml(PREFS, s) : setRepairHtml(PREFS, r);
  var f = focus && setEl(focus); if (f) f.focus({ preventScroll: true });
}
function setPaintFoot(s) { var f = setEl('set-' + s.key + '-foot'); if (f) f.innerHTML = setFootHtml(PREFS, s); }
async function setLoad() {
  try {
    var res = await fetch('/settings'); if (!res.ok) throw new Error((typeof homeFailWords === 'function' ? homeFailWords(res.status) : 'The console did not accept that. Try again.'));
    var got = await res.json();
    // an install with no seats runs no background jobs, no filing, no layout worker: those groups have nothing to act on
    var small = typeof firstdayReady === 'function' && await firstdayReady() && firstdayOn();
    Object.assign(PREFS, { items: got.settings, groups: small ? [] : got.groups, repairs: small ? [] : got.repairs, failed: null });
  } catch (e) { PREFS.failed = e.message; }
}
async function setLoadBox() {
  var read = function(path) { return fetch(path).then(function(r) { return r.ok ? r.json() : {}; }).catch(function() { return {}; }); };
  var got = await Promise.all([read('/readiness'), read('/deploy-status')]);
  await setDialRead();
  PREFS.box = { steps: got[0].steps, can: got[0].can, adds: got[0].full_adds, version: got[1] };
  if (!setBoxOpen()) return;
  setPaint(true);
  if (!PREFS.connected) setConnectedRead().then(function() { if (PREFS.connected && setBoxOpen()) setPaint(true); });   // the program needs a moment to list its plugins: the page does not wait for it
  // steps Osiris is still working on are read again, sooner while one reports its progress
  var can = got[0].can || {}, left = (got[0].steps || []).filter(function(s) { return (!s.needs || can[s.needs] !== false) && s.mode === 'auto' && s.status !== 'done'; });
  clearTimeout(PREFS.again);
  if (left.length) PREFS.again = setTimeout(function() { if (setBoxOpen()) setLoadBox(); }, left.some(function(s) { return s.progress; }) ? 10000 : 60000);
}
function setBoxOpen() { return typeof overlayIs === 'function' && overlayIs('settings') && PREFS.at === 'box'; }
function setGo(at) {
  PREFS.at = at; PREFS.said = {};
  try { sessionStorage.setItem(SET_KEY, at); } catch (e) { /* a reload then starts at the top */ }
  setPaint(); if (at === 'box') setLoadBox();
}
// Something was typed or switched. Back at the saved value means there is nothing to save.
function setDraft(key, typed) {
  var s = setItem(key); if (!s || PREFS.busy[key]) return;
  var was = setIsDraft(PREFS, s), same = s.type === 'secret_ref' ? !typed : String(typed) === String(setShown(s, s.value === null ? '' : s.value));
  if (same) delete PREFS.drafts[key]; else PREFS.drafts[key] = typed;
  delete PREFS.said[key];
  if (s.type === 'bool') {
    if (!same && !setAsks(s)) { setSave(key); return; }
    setPaintRow(key, same ? 'set-' + key : 'set-why-' + key);
  } else if (was !== setIsDraft(PREFS, s)) setPaintFoot(s);
}
async function setSave(key) {
  var s = setItem(key); if (!s || PREFS.busy[key] || !setIsDraft(PREFS, s)) return;
  var read = setRead(s, PREFS.drafts[key]), why = (PREFS.why[key] || '').trim();
  if (read.error || (setAsks(s) && !why)) {
    PREFS.said[key] = { ok: false, text: read.error || 'Say in a few words why. It helps whoever wonders later.' };
    setPaintRow(key, read.error ? 'set-' + key : 'set-why-' + key); return;
  }
  PREFS.busy[key] = true; delete PREFS.said[key]; setPaintRow(key);
  var out;
  try { out = await (await fetch('/settings', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ key: key, value: read.value, because: why }) })).json(); }
  catch (e) { out = { error: 'The console did not answer. Check the value before trying again.' }; }
  delete PREFS.busy[key];
  if (out.error || out.detail) {
    // a refused switch goes back to what is true; typed text stays, so it can be corrected
    if (s.type === 'bool' && !setAsks(s)) delete PREFS.drafts[key];
    PREFS.said[key] = { ok: false, text: 'Not saved: ' + (typeof out.error === 'string' ? out.error : 'the console refused it') + '.' };
  } else {
    delete PREFS.drafts[key]; delete PREFS.why[key];
    s.value = s.type === 'secret_ref' ? { set: true } : read.value;
    if (s.effect === 'immediate') s.live = null;
    PREFS.said[key] = { ok: true, text: 'Saved. ' + s.when };
  }
  setPaintRow(key, 'set-' + key);
}
async function setRepair(key, apply) {
  var c = PREFS.checked[key] || {}, why = (PREFS.why[key] || '').trim(); if (c.busy) return;
  if (apply && !why) { var i = setEl('set-repair-' + key); if (i) { i.setAttribute('aria-invalid', 'true'); i.placeholder = 'Say in a few words why'; i.focus(); } return; }
  PREFS.checked[key] = Object.assign({}, c, { busy: true, error: null }); setPaintRow(key);
  var out;
  try { out = await (await fetch('/backfill', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(apply ? { target: key, dry_run: false, because: why } : { target: key, dry_run: true }) })).json(); }
  catch (e) { out = { error: 'The console did not answer. Check again before trying once more.' }; }
  PREFS.checked[key] = out.error || out.detail ? { error: typeof out.error === 'string' ? out.error : 'The console refused it.' } : { out: out, done: apply };
  if (apply && !PREFS.checked[key].error) delete PREFS.why[key];
  setPaintRow(key);
}
function setClick(e) {
  if (!e.target.closest || !e.target.closest('.settings')) return;
  var at = e.target.closest('[data-set-at]'); if (at) { setGo(at.dataset.setAt); return; }
  var theme = e.target.closest('[data-set-theme]');
  if (theme) { if (window.OsirisTheme) window.OsirisTheme.set(theme.dataset.setTheme); setPaint(true); var b = document.querySelector('[data-set-theme="' + theme.dataset.setTheme + '"]'); if (b) b.focus(); return; }
  var sw = e.target.closest('.set-switch'); if (sw) { setDraft(sw.dataset.set, sw.getAttribute('aria-checked') !== 'true'); return; }
  var act = e.target.closest('[data-set-do]'); if (!act) return;
  var key = act.dataset.key, s = key && setItem(key);
  switch (act.dataset.setDo) {
    case 'cancel': delete PREFS.drafts[key]; delete PREFS.why[key]; delete PREFS.said[key]; setPaintRow(key, 'set-' + key); break;
    case 'usual': PREFS.drafts[key] = s.type === 'bool' ? s['default'] : s['default'] === null ? '' : setShown(s, s['default']); if (setAsks(s)) setPaintRow(key, 'set-why-' + key); else setSave(key); break;
    case 'check': setRepair(key, false); break;
    case 'dial-undo': setDialPost('/condense/program/undo', {}); break;
    case 'copy': homeCopy(act); break;
    case 'backups': openSettings('backups'); break;
    case 'retry': PREFS.failed = null; setPaint(); setLoad().then(function() { setPaint(); });
  }
}
// `host` is the page that opens over the one in view (console.js, openOverlay).
async function renderSettings(host) {
  var box = host || $('result');
  if (!host) showPanel();
  box.innerHTML = '<div class="talk settings"><nav id="set-menu" class="talk-list" aria-label="Settings"></nav><section class="talk-main"><div class="talk-head"><h2 id="set-title"></h2><span class="talk-space"></span>' +
    '</div><div id="set-body" class="talk-body" tabindex="0" aria-labelledby="set-title"></div></section></div>';
  delete box.dataset.home;
  try { PREFS.at = sessionStorage.getItem(SET_KEY) || PREFS.at; } catch (e) { /* private window */ }
  setPaint(); if (PREFS.at === 'box') setLoadBox();
  await setLoad();
  if (['look', 'box'].concat(PREFS.groups.map(function(g) { return g.key; })).indexOf(PREFS.at) < 0 && !PREFS.failed) PREFS.at = 'look';
  setPaint(true);
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', setClick);
  document.addEventListener('keydown', function(e) {
    var d = e.target.dataset || {};
    if (e.key === 'Enter' && !e.isComposing && d.dialOwn) {
      e.preventDefault(); var k = Number(String(e.target.value).replace(/[^0-9]/g, ''));
      if (k > 0) setDialPost('/condense/points', { scope: 'model', key: d.dialOwn, tokens: k * 1000 });
    }
  });
  document.addEventListener('change', function(e) {
    var d = e.target.dataset || {}, v = e.target.value === 'auto' ? 'auto' : Number(e.target.value);
    if (d.dialOwn) return;
    if (d.dialModel) setDialPost('/condense/points', { scope: 'model', key: d.dialModel, tokens: v });
    else if (d.dialProg) setDialPost('/condense/program', { model: d.dialProg, tokens: v });
  });
  document.addEventListener('submit', function(e) {
    var f = e.target.dataset || {}; if (!f.setForm && !f.repairForm) return;
    e.preventDefault(); if (f.setForm) setSave(f.setForm); else setRepair(f.repairForm, true);
  });
  document.addEventListener('input', function(e) {
    var d = e.target.dataset || {};
    if (d.setWhy) PREFS.why[d.setWhy] = e.target.value;
    else if (d.set) setDraft(d.set, e.target.value);
  });
  document.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && !e.isComposing && e.target.matches && e.target.matches('.set-control input')) { e.preventDefault(); setSave(e.target.dataset.set); }
  });
  document.addEventListener('toggle', function(e) { var k = e.target.dataset && e.target.dataset.more; if (k) PREFS.more[k] = e.target.open; }, true);
}
if (typeof module !== 'undefined' && module.exports) module.exports = { PREFS, setDialHtml, setConnectedHtml, setInputHtml, setPageHtml, setRead, setShown, setSay, setRowHtml, setGroupHtml, setMenuHtml, setBoxHtml, setRepairHtml };
