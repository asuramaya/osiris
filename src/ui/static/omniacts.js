// ── Ctrl+K does things as well as finds them ─────────────────────────────────────────
// Only what already has a button, and through the button's own code: Start (crewStart), Stop (the same
// question and crewSure), New project (newFormOpen), Settings (openSettings), Open / Fold every project
// (listClick). The finding stays first: these rows come last, under their own heading, in words.

function omniEnded(s) { return s.state === 'finished' || s.state === 'stopped'; }

// Which actions the words ask for. Pure: `data` is { startable, sessions }, so a test can call it alone.
function omniActionsFor(q, data) {
  var ql = String(q || '').toLowerCase().replace(/\s+/g, ' ').trim(), out = [];
  if (ql.length < 3) return out;
  // an agent without a name cannot be asked for by name: left out
  var nameless = function(a) { return String((a && a.name) || '').trim() !== ''; };
  var seats = ((data && data.startable) || []).filter(nameless), sessions = ((data && data.sessions) || []).filter(nameless);
  var rest = function(verb) { // the words after the verb, when the first word is the verb or the start of it
    var w = ql.split(' '), first = w[0];
    if (first.length < 3 || verb.indexOf(first) !== 0) return null;
    return w.slice(1).join(' ');
  };
  var named = function(list, text) { return list.filter(function(a) { return !text || String(a.name || '').toLowerCase().indexOf(text) >= 0; }).slice(0, 5); };
  // a whole command: the verb typed in full and a name that fits ONE agent among all of them, the ones that
  // cannot be started or stopped now included: a prefix that also fits a running Adam must not start Ada.
  // Its row stands first.
  var whole = function(verb, all, found) { return ql.split(' ')[0] === verb && all.length === 1 && found.length === 1; };
  var r = rest('launch');
  if (r !== null) {
    var running = {};
    sessions.forEach(function(s) { if (!omniEnded(s)) running[String(s.name).toLowerCase()] = true; });
    var can = named(seats.filter(function(a) { return !running[String(a.name).toLowerCase()]; }), r);
    can.forEach(function(a) { out.push({ act: 'launch', id: a.id, label: 'Launch ' + a.name, hint: a.project || '', first: !!r && whole('launch', named(seats, r), can) }); });
  }
  r = rest('stop');
  if (r !== null) {
    var live = named(sessions.filter(function(s) { return !omniEnded(s); }), r);
    live.forEach(function(s) { out.push({ act: 'stop', id: s.id, name: s.name, label: 'Stop ' + s.name, hint: 'Asks first', first: !!r && whole('stop', named(sessions, r), live) }); });
  }
  if ('new project'.indexOf(ql) === 0) out.push({ act: 'newproject', label: 'New project', first: ql === 'new project' });
  if (ql.indexOf('settings') === 0 || ql.indexOf('open settings') === 0 || 'open settings'.indexOf(ql) === 0) {
    var sec = ql.replace(/^(open )?(settings)?:?\s*/, '');
    if (!sec || 'backups'.indexOf(sec) === 0) out.push({ act: 'settings', section: 'backups', label: 'Open settings: backups', first: !!sec });
    if (!sec) out.push({ act: 'settings', section: '', label: 'Open settings' });
  }
  if ('fold every project'.indexOf(ql) === 0) out.push({ act: 'foldall', key: 'fold', label: 'Fold every project', first: ql === 'fold every project' });
  // a bare "open" offers nothing: the words "open " and something are needed
  if (ql.indexOf('open ') === 0 && 'open every project'.indexOf(ql) === 0) out.push({ act: 'foldall', key: 'open', label: 'Open every project', first: ql === 'open every project' });
  return out;
}

// Stop asks first, in the page's own small box (never a browser dialog), with the button's own words.
function omniStopAsk(id, name) {
  openPeek('Stop ' + name + '?',
    '<p>' + esc(CREW_ASK.stop.ask(name)) + '</p><div id="omni-ask-said" role="status"></div>' +
    '<button type="button" class="home-act" id="omni-ask-yes">Stop</button> <button type="button" class="home-act" onclick="closePeek()">Cancel</button>');
  var yes = document.getElementById('omni-ask-yes');
  yes.onclick = async function() {
    yes.disabled = true;
    CREW.acting = { job: id, ask: 'stop' };
    await crewSure(id); // the button's own code
    var of = CREW.acting || {}, said = document.getElementById('omni-ask-said');
    if (of.ok) { closePeek(); return; }
    yes.disabled = false;
    if (said) said.textContent = of.said || 'It was refused.';
  };
}

// Launch is the Start button's call; a folder not yet trusted asks the button's own question, in a small box.
async function omniLaunch(seat) {
  await crewStart(seat);
  var said = CREW.said['start:' + seat] || {};
  if (said.ok) return;
  var row = ((typeof HOME_DATA !== 'undefined' && HOME_DATA.startable) || []).find(function(a) { return a.id === seat; }) || { id: seat, name: 'this agent' };
  if (said.trust) {
    openPeek('Trust this folder?', crewTrustHtml(row, said.trust, false).replace('data-crew="trust"', 'id="omni-trust"').replace('data-crew="distrust"', 'onclick="closePeek()"'));
    var t = document.getElementById('omni-trust');
    if (t) t.onclick = async function() {
      closePeek(); await crewTrust(seat);
      var again = CREW.said['start:' + seat];
      if (again && !again.ok) openPeek('Not started', '<p>' + esc(again.detail || 'It could not be started.') + '</p>');
    };
  } else {
    openPeek('Not started', '<p>' + esc(said.detail || 'It could not be started.') + '</p>');
  }
}

function omniActRun(a) {
  if (a.act === 'launch') return omniLaunch(a.id);
  if (a.act === 'stop') return omniStopAsk(a.id, a.name);
  if (a.act === 'newproject') return newFormOpen('project');
  if (a.act === 'settings') return openSettings(a.section || undefined);
  if (a.act === 'foldall') {
    var go = function() { listClick({ target: { closest: function(sel) { return sel === '[data-list]' ? { dataset: { list: 'foldall', key: a.key } } : null; } } }); };
    return Promise.resolve(switchSurface('conversations')).then(function() { setTimeout(go, 50); });
  }
}

// What a row is, so the selection can follow it when rows come in around it.
function omniItemKey(i) { return i ? [i.cat, i.label, i.hint].join('|') : ''; }

// The rows the search box shows, after everything it found.
function omniActionItems(q) {
  var data = typeof HOME_DATA !== 'undefined' ? HOME_DATA : null;
  return omniActionsFor(q, data).map(function(a) { return { cat: 'Do', first: !!a.first, label: a.label, hint: a.hint || '', run: function() { omniActRun(a); } }; });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { omniActionsFor, omniItemKey };
