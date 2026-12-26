/* Colour for code, wherever the console shows it: a block in an answer, a command and what it printed, the lines of a
 * change, a file. CodeMirror's own tokenizer (runMode, taken in unchanged under vendor/) finds the words, so the chat, the
 * steps, the changes and the editor colour code one way. Colour only: a letter is the same letter, a line is the same line
 * and nothing changes its height or width, so nothing on the page moves.
 *
 *   codeHtml(text, language)  an array with one html string per line of `text`. `language` is a word ('python', 'js',
 *                             'diff', 'sh' ...) or a file name or path ('src/a.py', 'Makefile'); unknown, too big or
 *                             '' gives plain lines. Every letter went through homeText: a file or a command is never html.
 *                             Until CodeMirror and the mode have come (they are fetched the first time code is to be
 *                             coloured, never at the start of the page) the lines are plain and the page is told when
 *                             they can be coloured: the event "osiris-colour" on the document.
 *   codeReady(language)       whether codeHtml colours that language now
 *   codeWhyPlain(text)        '' or the reason, in words, why a text is not coloured (too many lines, a line too long)
 *   codeLanguage(word or name) the family ('python', 'js', 'css', 'html', 'json', 'yaml', 'ini', 'sh', 'sql', 'md',
 *                             'diff') or ''
 *   codeGuess(text)           a family only when it is sure (json, a diff, a shebang, a page), else ''
 *   codeOutputHtml(text)      what a command printed: json and diffs coloured, the rest plain except the words error,
 *                             warning and passed
 * Classes (CodeMirror's names are put into these, so the colours stay the console's own variables in osiris.css, for both
 * themes): cx-k keyword, cx-s string, cx-n number, cx-c comment, cx-f name (a function, a key, a tag), cx-p marked (a
 * heading, a tag's attribute, a meta word), cx-add / cx-del in a diff, and cx-e / cx-w / cx-o for the words of an output. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
}
const CX_LINE = 2000, CX_LINES = 3000;
const CX_LANG = {
  python: 'python', py: 'python', pyw: 'python', python3: 'python', pyi: 'python',
  js: 'js', javascript: 'js', jsx: 'js', mjs: 'js', cjs: 'js', ts: 'js', typescript: 'js', tsx: 'js', node: 'js',
  css: 'css', scss: 'css', less: 'css',
  html: 'html', htm: 'html', xml: 'html', svg: 'html', xhtml: 'html', vue: 'html',
  json: 'json', jsonc: 'json', json5: 'json', geojson: 'json', jsonl: 'json',
  yaml: 'yaml', yml: 'yaml',
  toml: 'ini', ini: 'ini', cfg: 'ini', conf: 'ini', properties: 'ini', env: 'ini',
  sh: 'sh', bash: 'sh', zsh: 'sh', shell: 'sh', console: 'sh', terminal: 'sh', fish: 'sh', shellscript: 'sh', make: 'sh', makefile: 'sh', dockerfile: 'sh',
  sql: 'sql', psql: 'sql', postgres: 'sql', postgresql: 'sql', sqlite: 'sql',
  md: 'md', markdown: 'md',
  diff: 'diff', patch: 'diff',
};
const CX_NAMES = { makefile: 'sh', dockerfile: 'sh', '.env': 'ini', '.gitignore': '', '.bashrc': 'sh', '.zshrc': 'sh', '.profile': 'sh' };

function codeLanguage(word) {
  var w = String(word || '').trim().toLowerCase();
  if (!w) return '';
  w = w.split(/[\s{,]/)[0];                         // an info string: "python title=x"
  if (CX_LANG[w]) return CX_LANG[w];
  var name = w.replace(/\\/g, '/').split('/').pop();
  if (Object.prototype.hasOwnProperty.call(CX_NAMES, name)) return CX_NAMES[name];
  var dot = name.lastIndexOf('.');
  return dot >= 0 && CX_LANG[name.slice(dot + 1)] ? CX_LANG[name.slice(dot + 1)] : '';
}

// A family only when it is sure; otherwise nothing is guessed and the block stays plain.
function codeGuess(text) {
  var t = String(text || ''), s = t.trim();
  if (!s || t.length > 200000) return '';
  if (/^[[{]/.test(s) && /[\]}]$/.test(s)) { try { JSON.parse(s); return 'json'; } catch (e) { /* not json */ } }
  if (/^(diff --git |--- .+\n\+\+\+ |@@ -\d)/m.test(s) && /^[+-]/m.test(s)) return /^(diff --git |@@ -\d|--- .+\n\+\+\+ )/m.test(s) ? 'diff' : '';
  var first = s.split('\n', 1)[0];
  if (/^#!.*\b(ba|z)?sh\b/.test(first)) return 'sh';
  if (/^#!.*\bpython/.test(first)) return 'python';
  if (/^#!.*\bnode\b/.test(first)) return 'js';
  if (/^<\?xml\b|^<!doctype html|^<html[\s>]/i.test(s)) return 'html';
  var lines = s.split('\n').filter(function(l) { return l.trim(); });
  var cmd = /^\s*(\$ |(?:git|npm|npx|pip|pip3|uv|cd|ls|cat|echo|python3?|docker|curl|make|sudo|cp|mv|rm|mkdir|grep|chmod|export|source|osiris|\.\/osiris|claude|brew|apt|apt-get|pytest|ruff|mypy|node|cargo|go) )/;
  if (lines.length && lines.length <= 40 && lines.every(function(l) { return cmd.test(l) || /^\s*(#|\\$|&&|\||-)/.test(l) || /^\s+\S/.test(l); }) && cmd.test(lines[0])) return 'sh';
  return '';
}


function cxPlain(text) { return String(text).split('\n').map(function(l) { return homeText(l); }); }

// ── CodeMirror, fetched when code is first to be coloured ──────────────────────────────────────────────────────────
const CX_BASE = '/ui/vendor/codemirror/';
const CX_SPEC = { python: 'python', js: 'javascript', css: 'css', html: 'htmlmixed', json: 'application/json', yaml: 'yaml', ini: 'properties',
  sh: 'shell', sql: 'text/x-sql', md: 'markdown', diff: 'diff' };
const CX_MODES = { python: ['python'], js: ['javascript'], css: ['css'], html: ['xml', 'javascript', 'css', 'htmlmixed'], json: ['javascript'], yaml: ['yaml'],
  ini: ['properties'], sh: ['shell'], sql: ['sql'], md: ['xml', 'markdown'], diff: ['diff'] };
var CX_SCRIPTS = {};
function cxScript(src) {   // each file once, however many want it (the editor uses the same)
  return CX_SCRIPTS[src] || (CX_SCRIPTS[src] = new Promise(function(done, fail) {
    var s = document.createElement('script'); s.src = CX_BASE + src; s.onload = done; s.onerror = function() { delete CX_SCRIPTS[src]; fail(new Error('code colour could not be loaded')); };
    document.head.appendChild(s);
  }));
}
function codeReady(language) {
  var lang = codeLanguage(language);
  return !!lang && typeof CodeMirror !== 'undefined' && !!CodeMirror.runMode && CodeMirror.getMode({}, CX_SPEC[lang]).name !== 'null';
}
var CX_WOKE = {};
function codeWake(lang) {
  if (CX_WOKE[lang] || typeof document === 'undefined') return;
  CX_WOKE[lang] = cxScript('lib/codemirror.js').then(function() { return cxScript('addon/runmode/runmode.js'); }).then(function() {
    return (CX_MODES[lang] || []).reduce(function(p, m) { return p.then(function() { return cxScript('mode/' + m + '/' + m + '.js'); }); }, Promise.resolve());
  }).then(function() { document.dispatchEvent(new Event('osiris-colour')); }, function() { delete CX_WOKE[lang]; });   // not loaded: the lines stay plain, and the next code shown asks again
}
// CodeMirror's word for a token, in the console's own classes
function cxClass(style) {
  if (!style) return '';
  var s = ' ' + style + ' ';
  if (/ negative /.test(s)) return 'del';
  if (/ positive /.test(s)) return 'add';
  if (/ error /.test(s)) return 'e';
  if (/ (comment|quote) /.test(s)) return 'c';
  if (/ (string|string-2) /.test(s)) return 's';
  if (/ number /.test(s)) return 'n';
  if (/ (keyword|builtin|atom) /.test(s)) return 'k';
  if (/ (def|property|variable-2|variable-3|type|tag) /.test(s)) return 'f';
  if (/ (header|meta|attribute|qualifier|link|hr) /.test(s)) return 'p';
  return '';
}
function codeWhyPlain(text) {
  var lines = String(text == null ? '' : text).split('\n');
  if (lines.length > CX_LINES) return 'Not coloured: it has more than ' + CX_LINES.toLocaleString('en-US') + ' lines.';
  if (lines.some(function(l) { return l.length > CX_LINE; })) return 'Not coloured: a line is longer than ' + CX_LINE.toLocaleString('en-US') + ' letters.';
  return '';
}
var CODE_MEMO = { size: 0, by: {} };   // the last blocks drawn: a repaint does not run them again
function codeHtml(text, language) {
  text = String(text == null ? '' : text);
  var lang = codeLanguage(language);
  if (!lang || codeWhyPlain(text)) return cxPlain(text);
  if (!codeReady(lang)) { codeWake(lang); return cxPlain(text); }
  var key = lang + '\u0001' + text, hit = CODE_MEMO.by[key];
  if (hit) return hit;
  var out = [], line = '';
  CodeMirror.runMode(text, CX_SPEC[lang], function(tok, style) {
    if (tok === '\n') { out.push(line); line = ''; return; }
    var cls = cxClass(style), h = homeText(tok);
    line += cls ? '<span class="cx-' + cls + '">' + h + '</span>' : h;
  });
  out.push(line);
  if (CODE_MEMO.size > 60) { CODE_MEMO = { size: 0, by: {} }; }
  CODE_MEMO.by[key] = out; CODE_MEMO.size++;
  return out;
}

// What a command printed stays plain, but json and a diff are coloured, and the words that say how it went, quietly.
const CX_WORDS = /\b(?:(error|Error|ERROR|errors|fatal|Fatal|FATAL|failed|Failed|FAILED|failure|Failure|FAILURE|Traceback|panic|exception|Exception)|(warning|Warning|WARNING|warnings|WARN|deprecated|Deprecated|DEPRECATED)|(passed|PASSED|succeeded|success|successfully|Success))\b/g;
function codeOutputHtml(text) {
  text = String(text == null ? '' : text);
  var lines = text.split('\n');
  if (codeWhyPlain(text)) return cxPlain(text);
  var guess = lines.length > 1 || text.length > 1 ? codeGuess(text) : '';
  if (guess === 'json' || guess === 'diff') return codeHtml(text, guess);
  return lines.map(function(l) {
    if (l.length > CX_LINE) return homeText(l);
    var out = '', at = 0, m;
    CX_WORDS.lastIndex = 0;
    while ((m = CX_WORDS.exec(l))) {
      out += homeText(l.slice(at, m.index)) + '<span class="cx-' + (m[1] ? 'e' : m[2] ? 'w' : 'o') + '">' + homeText(m[0]) + '</span>';
      at = m.index + m[0].length;
    }
    return at ? out + homeText(l.slice(at)) : homeText(l);
  });
}
if (typeof module !== 'undefined' && module.exports) module.exports = { codeHtml, codeLanguage, codeGuess, codeOutputHtml, codeReady, codeWhyPlain };
