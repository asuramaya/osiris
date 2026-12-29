// ── The Backups page ────────────────────────────────────────────────────────────────
// Backups and keys on one page. The top answers five questions in one plain line each: is my
// work backed up, when last, where are the copies, could I get it back, is anything wrong. Below
// are the copies, the restore points, the tidy-up of old copies, the keys and the recovery codes.
//
// Nothing here changes a backup by itself. The buttons are the ones that already existed in
// Settings, reached through the same routes and the same confirm steps (console.js and
// athome.js own them; this page only gives them a home). Key material is never shown: only
// which keys exist, and when each was last proved.
//
// The facts come from the backup status the server already works out (the `backup_status`
// Function, via /compositions/run-spec) and GET /at-home/restore-test. The pure helpers below
// also run under node (tests/test_backups_page.py).

var BACKUPS_NOW = function () { return (typeof netNow === 'function' ? netNow() : Date.now()); };

function bkText(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}
function bkMs(iso) { var t = Date.parse(iso); return isNaN(t) ? null : t; }
// "12 minutes ago", "3 hours ago", "2 days ago"
function bkAgo(iso, nowMs) {
  var t = bkMs(iso);
  if (t == null) return '';
  var m = Math.max(0, Math.round((nowMs - t) / 60000));
  if (m < 1) return 'just now';
  if (m < 60) return m + (m === 1 ? ' minute ago' : ' minutes ago');
  var h = Math.round(m / 60);
  if (h < 48) return h + (h === 1 ? ' hour ago' : ' hours ago');
  var d = Math.round(h / 24);
  return d + ' days ago';
}
// "23 Dec, 08:15"
var BK_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function bkDay(iso) {
  var t = bkMs(iso);
  if (t == null) return '';
  var d = new Date(t);
  var hh = ('0' + d.getHours()).slice(-2), mm = ('0' + d.getMinutes()).slice(-2);
  return d.getDate() + ' ' + BK_MONTHS[d.getMonth()] + ', ' + hh + ':' + mm;
}
// systemd writes "Sun 2026-12-27 05:30:00 CST"; say "27 Dec, 05:30"
function bkSystemd(text) {
  var m = /(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})/.exec(String(text || ''));
  return m ? (+m[3]) + ' ' + BK_MONTHS[(+m[2]) - 1] + ', ' + m[4] + ':' + m[5] : String(text || '');
}
// "*-*-* 04:30:00" -> "every day at 04:30"; "*:0/15" -> "every 15 minutes"; a weekday names it
function bkCalendar(c) {
  c = String(c || '');
  var every = /^\*:0\/(\d+)$/.exec(c);
  if (every) return 'every ' + every[1] + ' minutes';
  var m = /^(?:(\w{3}) )?\*-\*-\* (\d{2}):(\d{2})/.exec(c);
  if (!m) return c;
  var days = { Mon: 'Mondays', Tue: 'Tuesdays', Wed: 'Wednesdays', Thu: 'Thursdays', Fri: 'Fridays', Sat: 'Saturdays', Sun: 'Sundays' };
  return (m[1] ? days[m[1]] || m[1] : 'every day') + ' at ' + m[2] + ':' + m[3];
}
function bkGB(bytes) {
  if (bytes == null) return '';
  var g = bytes / 1e9;
  return (g >= 100 ? g.toFixed(0) : g.toFixed(1)) + ' GB';
}
function bkCount(n, one, many) { return n + ' ' + (n === 1 ? one : many); }
function bkOk(x) { return x && typeof x === 'object' && !x.error; }

// The offload targets that are switched on.
function bkTargets(status) {
  var o = status && status.offbox;
  return ((o && o.offload_targets) || []).filter(function (t) { return t && t.enabled !== false; });
}
// "Not copied to nas since 23 Dec, 02:15: this computer is not on the home network." when a copy was
// skipped and the last good one is more than six hours old; empty otherwise.
function bkSkipped(targets, nowMs) {
  var out = [];
  targets.forEach(function (t) {
    var last = bkMs(t.last_successful_offload);
    if (!t.skipped_since || (last != null && nowMs - last < 6 * 3600 * 1000)) return;
    var why = String(t.last_skip_reason || '');
    why = /^not on the local network/.test(why) ? 'this computer is not on the home network' : (why || 'it was skipped');
    out.push('Not copied to ' + t.name + ' since ' + (last ? bkDay(t.last_successful_offload) : 'ever') + ': ' + why + '.');
  });
  return out.join(' ');
}
function bkTargetKind(t) { return t.kind === 'local' ? 'a drive' : 'a remote repository'; }

// The five answers and the list of what is wrong. `status` is the server's backup status,
// `restoreTest` is GET /at-home/restore-test. Either may be missing or carry an error.
function backupsAnswers(status, restoreTest, nowMs) {
  var s = status || {};
  var rp = bkOk(s.restore_points) ? s.restore_points : null;
  var vault = bkOk(s.vault) ? s.vault : null;
  var targets = bkTargets(s);
  var problems = [];

  // 1. is my work backed up
  var backed;
  if (!rp) backed = { ok: null, text: 'I cannot tell. The backup status could not be read.' };
  else if (rp.overdue) backed = { ok: false, text: 'No. The newest copy is overdue.' };
  else if (!rp.last_backup) backed = { ok: false, text: 'Not yet. No copy has been made.' };
  else {
    var age = nowMs - bkMs(rp.last_backup);
    backed = age < 36 * 3600 * 1000
      ? { ok: true, text: 'Yes. Your work has been copied in the last day and a half.' }
      : { ok: false, text: 'Not recently. The newest copy is ' + bkAgo(rp.last_backup, nowMs).replace(' ago', '') + ' old.' };
    // a copy to the home storage that was skipped is said here, in one line, not left to a section
    var skipped = bkSkipped(targets, nowMs);
    if (skipped && backed.ok === true) backed = { ok: 'warn', text: 'Yes, on this computer. ' + skipped };
    else if (skipped) backed.text += ' ' + skipped;
  }

  // 2. when last
  var last = [];
  if (rp && rp.last_backup) last.push('Newest copy: ' + bkDay(rp.last_backup) + ' (' + bkAgo(rp.last_backup, nowMs) + ').');
  if (vault && vault.dumps && vault.dumps.newest_at) {
    last.push('Newest full copy of the database on this computer: ' + bkDay(vault.dumps.newest_at) + ' (' + bkAgo(vault.dumps.newest_at, nowMs) + ').');
  }
  var when = { ok: last.length ? true : null, text: last.length ? last.join(' ') : 'No copy has been made yet.' };

  // 3. where are the copies
  var where = [];
  if (vault) {
    var d = vault.dumps || {}, b = vault.base_backups || {};
    where.push('On this computer: ' + bkCount(d.count || 0, 'full copy', 'full copies') +
      (d.newest_size_bytes ? ' (the newest is ' + bkGB(d.newest_size_bytes) + ')' : '') + ' and ' +
      bkCount(b.count || 0, 'base copy', 'base copies') + '.');
  }
  if (targets.length) {
    where.push('Somewhere else: ' + targets.map(function (t) {
      return t.name + ' (' + bkTargetKind(t) + ')' + (t.last_successful_offload ? ', last copied ' + bkAgo(t.last_successful_offload, nowMs) : ', never copied');
    }).join('; ') + '.');
  } else where.push('Nowhere else yet. Every copy is on this computer.');
  var wherePlace = { ok: targets.length ? true : false, text: where.join(' ') };

  // 4. could I get it back
  var tests = [];
  var restoreOk = null;
  if (restoreTest && restoreTest.ok != null) {
    tests.push('A copy from the home storage was restored and checked ' + bkAgo(restoreTest.when, nowMs) + ': ' + (restoreTest.ok ? 'it passed.' : 'it failed.'));
    restoreOk = !!restoreTest.ok;
  }
  var pitr = bkOk(s.pitr_drill) && s.pitr_drill.last_result;
  if (pitr && pitr.last_attempt_at) {
    tests.push('The weekly restore drill on this computer ' + (pitr.ok ? 'passed' : 'failed') + ' ' + bkAgo(pitr.last_attempt_at, nowMs) + '.');
    if (restoreOk === null || !pitr.ok) restoreOk = !!pitr.ok;
  }
  if (rp && rp.oldest_restorable) tests.push('The oldest point you can go back to is ' + bkDay(rp.oldest_restorable) + '.');
  var back = { ok: restoreOk, text: tests.length ? tests.join(' ') : 'No restore test has run yet, so nobody has shown that a copy can be restored.' };

  // 5. is anything wrong
  if (rp && rp.overdue) problems.push('The newest copy is overdue.');
  if (rp && rp.last_error) problems.push('The last copy ran into an error: ' + rp.last_error);
  if (rp && rp.stale) problems.push('The list of restore points is more than a week old.');
  if (rp && rp.gaps && rp.gaps.length) problems.push(bkCount(rp.gaps.length, 'gap', 'gaps') + ' in the history, where no restore is possible.');
  if (restoreTest && restoreTest.ok === false) problems.push('The last restore test failed.');
  if (pitr && pitr.ok === false) problems.push('The weekly restore drill failed' + (pitr.error ? ': ' + pitr.error : '.'));
  targets.forEach(function (t) {
    if (t.last_error) problems.push(t.name + ': the last copy failed: ' + t.last_error);
    var v = String(t.offload_verdict || '');
    if (v && v.indexOf('current') !== 0) problems.push(t.name + ': ' + v);
  });
  ((s.offbox && s.offbox.warnings) || []).forEach(function (w) { problems.push(w); });
  ((bkOk(s.missed_runs) && s.missed_runs.problems) || []).forEach(function (p) { problems.push('Late: ' + p); });
  if (bkOk(s.disk) && s.disk.headroom_ok === false) problems.push('This computer is short of space for the next full copy.');
  if (bkOk(s.storage_brake) && s.storage_brake.paused) problems.push('Writing is paused to protect disk space' + (s.storage_brake.reason ? ': ' + s.storage_brake.reason : '.'));
  if (bkOk(s.prune_hold) && s.prune_hold.state && s.prune_hold.state.over_ceiling) problems.push('Old copies are being kept back past their size limit.');
  var env = bkOk(s.envelope) ? s.envelope : null;
  if (env && env.ok === false) {
    problems.push((env.unproven && env.unproven.length
      ? bkCount(env.unproven.length, 'key has', 'keys have') + ' never been proved to open the vault.'
      : 'The vault keys have a problem.'));
  }
  var wait = bkOk(s.at_home) ? s.at_home.pending : 0;
  var wrong = { ok: problems.length === 0, text: problems.length ? bkCount(problems.length, 'thing needs', 'things need') + ' a look.' : 'Nothing is wrong.' };
  return { backedUp: backed, when: when, where: wherePlace, back: back, wrong: wrong, problems: problems, waiting: wait || 0 };
}

function bkAnswerHtml(label, a) {
  var dot = a.ok === true ? 'ok' : a.ok === false ? 'bad' : a.ok === 'warn' ? 'warn' : 'unknown';
  return '<div class="bk-answer"><span class="bk-dot ' + dot + '" aria-hidden="true"></span>' +
    '<div class="bk-answer-body"><div class="bk-q">' + bkText(label) + '</div><div class="bk-a">' + bkText(a.text) + '</div></div></div>';
}
function backupsTopHtml(ans) {
  var wrong = bkAnswerHtml('Is anything wrong?', ans.wrong);
  var list = ans.problems.length
    ? '<ul class="bk-problems">' + ans.problems.map(function (p) { return '<li>' + bkText(p) + '</li>'; }).join('') + '</ul>' : '';
  return bkAnswerHtml('Is my work backed up?', ans.backedUp) +
    bkAnswerHtml('When was the last copy?', ans.when) +
    bkAnswerHtml('Where are the copies?', ans.where) +
    bkAnswerHtml('Could I get it back?', ans.back) +
    wrong + list;
}

// ── the sections below the answers ───────────────────────────────────────────────────
function bkSection(id, title, hint, inner) {
  return '<section class="bk-section" id="bk-sec-' + id + '"><h3>' + bkText(title) + '</h3>' +
    (hint ? '<div class="o-faint bk-hint">' + bkText(hint) + '</div>' : '') + inner + '</section>';
}
function bkRow(k, v) { return '<div class="bk-row"><span class="bk-k">' + bkText(k) + '</span><span class="bk-v">' + v + '</span></div>'; }

function bkComputerHtml(s, now) {
  if (!bkOk(s.vault)) return '<div class="o-empty">The copies on this computer could not be read.</div>';
  var v = s.vault, d = v.dumps || {}, b = v.base_backups || {}, rows = '';
  rows += bkRow('Full copies of the database', bkText(bkCount(d.count || 0, 'copy', 'copies') + (d.newest_at ? ', newest ' + bkDay(d.newest_at) + (d.newest_size_bytes ? ', ' + bkGB(d.newest_size_bytes) : '') : '')));
  rows += bkRow('Base copies', bkText(bkCount(b.count || 0, 'copy', 'copies') + (b.newest_at ? ', newest ' + bkDay(b.newest_at) : '')));
  rows += bkRow('Change log kept', bkText(bkCount(v.wal_segments_kept || 0, 'piece', 'pieces') + (v.wal_segments_prunable ? ', ' + v.wal_segments_prunable + ' ready to tidy' : '')));
  if (v.held_files && v.held_files.length) rows += bkRow('Held back from tidying', bkText(v.held_files.join('; ')));
  if (bkOk(s.disk)) rows += bkRow('Free space on this computer', bkText((s.disk.free_gb != null ? s.disk.free_gb + ' GB' : '') + (s.disk.headroom_ok === false ? ', not enough for the next full copy' : ', enough for the next full copy')));
  if (bkOk(s.storage_brake)) {
    var br = s.storage_brake;
    rows += bkRow('Disk protection', bkText(br.paused ? 'Paused' + (br.reason ? ': ' + br.reason : '') : 'Running') +
      bkText(br.floor_gb != null ? ' (it pauses writing below ' + br.floor_gb + ' GB free)' : ''));
  }
  var comp = bkOk(s.compaction) ? s.compaction : null;
  if (comp && comp.tables) {
    var names = Object.keys(comp.tables);
    rows += bkRow('Database upkeep (' + (comp.window || 'nightly') + ')', bkText(names.map(function (n) {
      return n.replace(/_/g, ' ') + ' ' + comp.tables[n].total_gb + ' GB';
    }).join(', ')));
  }
  return rows;
}

function bkElsewhereHtml(s, now) {
  var targets = bkTargets(s);
  var html = '';
  if (!targets.length) html += '<div class="o-empty">No second place is set up. Add one below.</div>';
  targets.forEach(function (t) {
    var presence = t.presence ? (t.presence.present ? 'connected' : 'not connected') : '';
    var skip = t.last_skip_reason ? '<div class="o-faint">Skipped the last try: ' + bkText(t.last_skip_reason) + '</div>' : '';
    html += '<div class="bk-target"><div><strong>' + bkText(t.name) + '</strong> <span class="o-faint">' + bkText(bkTargetKind(t)) +
      (presence ? ', ' + bkText(presence) : '') + '</span></div>' +
      '<div class="o-faint">Last copied: ' + bkText(t.last_successful_offload ? bkDay(t.last_successful_offload) + ' (' + bkAgo(t.last_successful_offload, now) + ')' : 'never') + '. ' +
      bkText(t.offload_verdict || '') + '</div>' +
      (t.last_error ? '<div class="bk-bad">Last error: ' + bkText(t.last_error) + '</div>' : '') + skip + '</div>';
  });
  var attempts = (s.offbox && s.offbox.recent_attempts) || [];
  if (attempts.length) {
    html += '<h4 class="bk-sub">Recent tries</h4><ul class="bk-list">' + attempts.map(function (a) {
      return '<li>' + bkText(bkDay(a.at) + ': ' + a.name + ' ' + (a.outcome === 'ok' ? 'copied' : String(a.outcome).replace(/_/g, ' ')) +
        (a.duration_s != null ? ' in ' + a.duration_s + ' s' : '') + (a.detail ? '. ' + a.detail : '')) + '</li>';
    }).join('') + '</ul>';
  }
  return html;
}

function bkRestorePointsHtml(s, now) {
  var rp = s.restore_points;
  if (!bkOk(rp)) return '<div class="o-empty">The restore points could not be read.</div>';
  var rows = '';
  rows += bkRow('Newest copy', bkText(rp.last_backup ? bkDay(rp.last_backup) + ' (' + bkAgo(rp.last_backup, now) + ')' : 'never'));
  if (rp.next_expected) rows += bkRow('Next copy expected', bkText(bkDay(rp.next_expected) + (rp.next_expected_note ? ', ' + rp.next_expected_note : '')));
  if (rp.known !== false) {
    rows += bkRow('Oldest point you can go back to', bkText(rp.oldest_restorable ? bkDay(rp.oldest_restorable) : 'none yet'));
    rows += bkRow('Restorable stretches', bkText(bkCount((rp.windows || []).length, 'stretch', 'stretches')));
    rows += bkRow('Gaps', bkText((rp.gaps || []).length ? (rp.gaps || []).map(function (g) { return bkDay(g.from) + ' to ' + bkDay(g.to); }).join('; ') : 'none'));
    if (rp.days_without_a_dump && rp.days_without_a_dump.length) rows += bkRow('Days with no full copy', bkText(bkCount(rp.days_without_a_dump.length, 'day', 'days')));
    if (rp.snapshots != null) rows += bkRow('Restore points kept', bkText(rp.snapshots + (rp.repo_bytes ? ', ' + bkGB(rp.repo_bytes) + ' in all' : '')));
    if (rp.as_of) rows += bkRow('This list was made', bkText(bkDay(rp.as_of) + (rp.stale ? ' (more than a week ago)' : '')));
  } else rows += '<div class="o-faint">' + bkText(rp.text || 'The restore map has not been built yet.') + '</div>';
  var pitr = bkOk(s.pitr_drill) ? s.pitr_drill : null;
  if (pitr) {
    var r = pitr.last_result;
    rows += bkRow('Weekly restore drill', bkText(r && r.last_attempt_at ? (r.ok ? 'passed ' : 'failed ') + bkAgo(r.last_attempt_at, now) : 'has not run yet') +
      bkText(pitr.next_elapse ? ', next ' + bkSystemd(pitr.next_elapse) : ''));
  }
  return rows;
}

function bkTidyHtml(s, now) {
  var rp = bkOk(s.restore_points) ? s.restore_points : null, rows = '';
  if (bkOk(s.prune_hold)) {
    var hold = s.prune_hold.state || {};
    rows += bkRow('Kept back for the home storage', bkText(hold.files
      ? bkCount(hold.files, 'old file', 'old files') + ' (' + bkGB(hold.bytes) + ') kept until the home storage has confirmed them' +
        (hold.over_ceiling ? ', past the size limit' : '')
      : 'Nothing'));
  }
  if (bkOk(s.ladder)) {
    var l = s.ladder;
    rows += bkRow('How long copies are kept', bkText('Every copy for ' + l.hot_window_hours + ' hours, one a day for ' + l.daily_window_days + ' days, one a week for ' + l.weekly_window_days + ' days.'));
  }
  if (bkOk(s.prune_manifest)) rows += bkRow('Tidy-up of this computer', bkText(s.prune_manifest.clear_to_apply ? 'A plan is ready and will run at the next tidy-up' : 'The newest plan is not old enough to apply yet. It waits about a day so a mistake can be caught.'));
  if (rp && rp.thinning) {
    var t = rp.thinning;
    rows += bkRow('Tidy-up of the home storage', bkText(t.last_run ? 'Last run ' + bkDay(t.last_run.at) + (t.last_run.failure ? ', did not finish: ' + t.last_run.failure : ', removed ' + (t.last_run.forgot == null ? 'some' : t.last_run.forgot) + ' old copies') : 'Has not run yet'));
  }
  return rows;
}

function bkScheduleHtml(s, now) {
  var rows = (s.timers || []).map(function (t) {
    return '<div class="bk-row"><span class="bk-k">' + bkText(t.label || t.unit) + '</span><span class="bk-v">' + bkText(bkCalendar(t.schedule)) +
      (t.next_elapse ? '; next ' + bkText(bkSystemd(t.next_elapse)) : '') + (t.active_state && t.active_state !== 'active' ? ' <span class="bk-bad">(' + bkText(t.active_state) + ')</span>' : '') + '</span></div>';
  }).join('');
  var late = (bkOk(s.missed_runs) && s.missed_runs.problems) || [];
  return rows + (late.length ? '<h4 class="bk-sub">Ran late</h4><ul class="bk-list">' + late.map(function (p) { return '<li>' + bkText(p) + '</li>'; }).join('') + '</ul>' : '');
}

// ── the page ─────────────────────────────────────────────────────────────────────────
var BACKUPS_TURN = 0;
async function bkReadStatus() {
  try {
    var res = await fetch('/compositions/run-spec', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ spec: { op: 'function', name: 'backup_status', args: {} }, name: 'backup_status' }),
    }).then(function (r) { return r.json(); });
    return res.error ? { error: res.error } : (res.items || {});
  } catch (e) { return { error: 'The backup status could not be reached.' }; }
}
async function bkReadRestoreTest() {
  try {
    var r = await fetch('/at-home/restore-test');
    return r.ok ? await r.json() : null;
  } catch (e) { return null; }
}

// `host` is the page that opens over the one in view (console.js, openOverlay).
async function renderBackups(host) {
  var turn = ++BACKUPS_TURN;
  var box = host || $('result');
  if (!host) showPanel();
  // an install with no seats has no remote copies, no vault keys and no restore points to show: one plain page instead
  if (typeof firstdayReady === 'function' && await firstdayReady() && firstdayOn()) { box.innerHTML = firstdayBackupsHtml(); return; }
  if (typeof athomeClearCode === 'function') athomeClearCode();
  box.innerHTML =
    '<div class="bk-page">' +
    '<h2 class="bk-title">Backups and keys</h2>' +
    '<div id="bk-top" class="bk-top o-faint">Reading the backup status…</div>' +
    bkSection('copies', 'The copies', 'Where your work is copied to.',
      '<h4 class="bk-sub">On this computer</h4><div id="bk-computer" class="o-faint">Loading…</div>' +
      '<h4 class="bk-sub">Somewhere else</h4><div id="bk-elsewhere" class="o-faint">Loading…</div>' +
      '<div id="settings-restic-credential" class="o-faint" style="margin-top:10px">Loading remote backup password…</div>' +
      '<div id="settings-offload-targets" style="margin-top:12px"></div>' +
      '<details class="adv-section"><summary>Copy now</summary><div style="margin-top:8px">' +
      '<button class="iconbtn" onclick="runOffloadTick()">Copy to the other place now</button></div></details>' +
      '<h4 class="bk-sub">When copies are made</h4><div id="bk-schedule" class="o-faint">Loading…</div>' +
      '<div id="settings-backup-status" class="o-faint" style="margin-top:8px"></div>') +
    bkSection('points', 'Restore points', 'What you could go back to, and proof that it works.',
      '<div id="bk-points" class="o-faint">Loading…</div>' +
      (typeof athomeRestoreBlockHtml === 'function' ? athomeRestoreBlockHtml() : '') +
      (typeof tmSlotHtml === 'function' ? tmSlotHtml() : '<div id="settings-past-moment"></div>')) +
    bkSection('tidy', 'Tidy-up of old copies', 'Old copies are thinned by rule. A plan waits for your approval before anything is removed.',
      '<div id="bk-tidy" class="o-faint">Loading…</div><div id="settings-thinning" style="margin-top:8px"></div>') +
    bkSection('keys', 'Keys and recovery codes', 'Nothing secret is shown here.',
      (typeof athomeKeysBlockHtml === 'function' ? athomeKeysBlockHtml() : '')) +
    bkSection('waiting', 'What waits on you at home',
      'Every step here has its button on this page except two, which need a terminal: checking a recovery key by touch, because it asks for your PIN and a touch of the key, and the rebuild probe, because it makes a model call.',
      (typeof athomeWaitingHtml === 'function' ? athomeWaitingHtml() : '')) +
    '</div>';
  // Every part loads at once and paints when it arrives. The last good status is kept in this
  // browser and shown straight away (marked as old) while a fresh one is read.
  var STATE = { status: null, restore: null, fresh: false };
  var top = $('bk-top');
  function paint() {
    if (turn !== BACKUPS_TURN || !overlayIs('backups') || !STATE.status) return;
    var status = STATE.status, now = BACKUPS_NOW();
    top.className = 'bk-top';
    if (status.error) {
      top.innerHTML = bkAnswerHtml('Is my work backed up?', { ok: null, text: 'I cannot tell. ' + status.error });
      return;
    }
    top.innerHTML = (STATE.fresh ? '' : '<div class="o-faint bk-hint">Showing what was read ' + bkText(bkAgo(STATE.at, now)) + '. Reading it again…</div>') +
      backupsTopHtml(backupsAnswers(status, STATE.restore, now));
    $('bk-computer').innerHTML = bkComputerHtml(status, now);
    $('bk-elsewhere').innerHTML = bkElsewhereHtml(status, now);
    $('bk-schedule').innerHTML = bkScheduleHtml(status, now);
    $('bk-points').innerHTML = bkRestorePointsHtml(status, now);
    $('bk-tidy').innerHTML = bkTidyHtml(status, now);
  }
  var cached = bkCacheGet();
  if (cached) { STATE.status = cached.status; STATE.restore = cached.restore; STATE.at = cached.at; paint(); }
  bkReadRestoreTest().then(function (r) { STATE.restore = r; paint(); });
  var statusDone = bkReadStatus().then(function (st) {
    STATE.status = st; STATE.fresh = true; STATE.at = new Date().toISOString(); paint();
    if (!st.error) bkCachePut(st, STATE.restore);
  });
  // the existing widgets, unchanged: each reads and acts through its own route
  if (typeof renderResticCredentialWidget === 'function') renderResticCredentialWidget();
  if (typeof renderOffloadInto === 'function') renderOffloadInto('settings-offload-targets');
  if (typeof renderThinningApproval === 'function') renderThinningApproval();
  if (typeof tmInit === 'function') tmInit();
  if (typeof athomeLoadAll === 'function') await athomeLoadAll();
  if (BACKUPS_FOCUS) { // a link (an at-home request, say) lands on the step, not the top of the page
    await statusDone; // the page stops growing once every part is in, so scroll last
    var target = BACKUPS_FOCUS; BACKUPS_FOCUS = null;
    var el = $(target);
    if (el && turn === BACKUPS_TURN) { el.scrollIntoView({ block: 'start' }); el.classList.add('bk-flash'); setTimeout(function () { el.classList.remove('bk-flash'); }, 1800); }
  }
}
var BACKUPS_FOCUS = null;
// Opens the Backups page and scrolls to one of its parts once it has loaded.
function openBackupsAt(anchor) { BACKUPS_FOCUS = anchor; return switchSurface('backups'); }
var BK_CACHE_KEY = 'osiris.backups.status';
function bkCacheGet() {
  try {
    var c = JSON.parse(localStorage.getItem(BK_CACHE_KEY) || 'null');
    return c && c.status && c.at && Date.now() - Date.parse(c.at) < 7 * 24 * 3600 * 1000 ? c : null;
  } catch (e) { return null; }
}
function bkCachePut(status, restore) {
  try { localStorage.setItem(BK_CACHE_KEY, JSON.stringify({ status: status, restore: restore, at: new Date().toISOString() })); }
  catch (e) { /* a full or locked store: the page just reads fresh every time */ }
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { backupsAnswers: backupsAnswers, backupsTopHtml: backupsTopHtml, bkAgo: bkAgo, bkDay: bkDay,
    bkComputerHtml: bkComputerHtml, bkElsewhereHtml: bkElsewhereHtml, bkRestorePointsHtml: bkRestorePointsHtml,
    bkTidyHtml: bkTidyHtml, bkScheduleHtml: bkScheduleHtml, bkSkipped: bkSkipped };
}
