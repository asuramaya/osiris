/* Colour for code, wherever the console shows it: a block in an answer, a command and what it printed, the lines of a
 * change, a file. Our own and small: no library, nothing fetched. Colour only: a letter is the same letter, a line is
 * the same line and nothing changes its height or width, so nothing on the page moves.
 *
 *   codeHtml(text, language)  an array with one html string per line of `text`. `language` is a word ('python', 'js',
 *                             'diff', 'sh' ...) or a file name or path ('src/a.py', 'Makefile'); unknown, too big or
 *                             '' gives plain lines. Every letter went through homeText: a file or a command is never html.
 *   codeLanguage(word or name) the family ('python', 'js', 'css', 'html', 'json', 'yaml', 'ini', 'sh', 'sql', 'md',
 *                             'diff') or ''
 *   codeGuess(text)           a family only when it is sure (json, a diff, a shebang, a page), else ''
 *   codeOutputHtml(text)      what a command printed: json and diffs coloured, the rest plain except the words error,
 *                             warning and passed
 * A multi-line string or comment keeps its state over the lines of one text; each line closes its own spans, so a line
 * can be cut or clipped on its own. Classes: cx-k keyword, cx-s string, cx-n number, cx-c comment, cx-f name (a function,
 * a key, a tag), cx-p marked (a decorator, a variable, an attribute, a heading), cx-add / cx-del in a diff, and
 * cx-e / cx-w / cx-o for the words of an output. The colours are variables in osiris.css, for both themes. */
if (typeof require !== 'undefined' && typeof module !== 'undefined') {
  var { homeText } = require('./home.js');
}
const CX_LINE = 2000, CX_LINES = 3000;

function cxSet(words) { var o = {}; words.split(' ').forEach(function(w) { o[w] = 1; }); return o; }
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

// ── the scanner ─────────────────────────────────────────────────────────────────────────────────────────────────
// rules: [sticky regex, class | function(match, state, put) -> class], tried in order at each place; the last one eats a character.
function cxScan(text, rules, state) {
  var out = [], cur = '', i = 0, n = text.length, m, k, rule, cls;
  var put = function(c, s) {
    var parts = s.split('\n');
    for (var p = 0; p < parts.length; p++) {
      if (p) { out.push(cur); cur = ''; }
      if (parts[p]) cur += c ? '<span class="cx-' + c + '">' + homeText(parts[p]) + '</span>' : homeText(parts[p]);
    }
  };
  while (i < n) {
    for (k = 0; k < rules.length; k++) {
      rule = rules[k]; rule[0].lastIndex = i; m = rule[0].exec(text);
      if (!m || !m[0].length) continue;
      cls = typeof rule[1] === 'function' ? rule[1](m, state, put) : rule[1];
      if (cls !== false) put(cls || '', m[0]);
      i += m[0].length; break;
    }
    if (k === rules.length) { put('', text.charAt(i)); i++; }
  }
  out.push(cur);
  return out;
}
const CX_ANY = [/\s+|\w+|[\s\S]/y, ''];
function cxStr(q) { return new RegExp(q + '(?:[^' + q + '\\\\\\n]|\\\\[\\s\\S])*' + q + '?', 'y'); }
const CX_NUM = /(?:0[xX][\da-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)(?![\w.])/y;
const CX_PY = cxSet('and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield True False None self cls match case');
const CX_JS = cxSet('abstract as async await break case catch class const continue debugger declare default delete do else enum export extends finally for from function get if implements import in instanceof interface let namespace new of private protected public readonly return set static super switch this throw try type typeof var void while with yield null undefined true false NaN Infinity');
const CX_SH = cxSet('if then else elif fi for while until do done case esac in function select return exit export local readonly unset source alias set shift break continue time trap eval exec');
const CX_SQL = cxSet('select from where and or not null insert into values update set delete create table alter drop index join left right inner outer full cross on group by order having limit offset as distinct union all primary key foreign references default case when then else end in like ilike between is exists with returning begin commit rollback if unique check constraint view using asc desc true false cascade add column');
const CX_JSON = cxSet('true false null');
const CX_YAML = cxSet('true false null yes no on off True False Null ~');

function cxRules(lang, text) {
  if (lang === 'python') return [
    [/#[^\n]*/y, 'c'],
    [/[rRbBuUfF]{0,2}(?:"""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$))/y, 's'],
    [/[rRbBuUfF]{0,2}"(?:[^"\\\n]|\\[\s\S])*"?/y, 's'], [/[rRbBuUfF]{0,2}'(?:[^'\\\n]|\\[\s\S])*'?/y, 's'],
    [/@[\w.]+/y, 'p'], [CX_NUM, 'n'],
    [/[A-Za-z_]\w*/y, function(m, st) { var w = m[0]; if (CX_PY[w]) { st.last = w; return 'k'; } var was = st.last; st.last = ''; return was === 'def' || was === 'class' || st.call(m) ? 'f' : ''; }],
    CX_ANY];
  if (lang === 'js') return [
    [/\/\/[^\n]*/y, 'c'], [/\/\*[\s\S]*?(?:\*\/|$)/y, 'c'],
    [/`(?:[^`\\]|\\[\s\S])*`?/y, 's'], [cxStr('"'), 's'], [cxStr("'"), 's'],
    [/@\w+/y, 'p'], [/#!.*/y, 'c'], [CX_NUM, 'n'], [/\d[\d_]*n\b/y, 'n'],
    [/[A-Za-z_$][\w$]*/y, function(m, st) { var w = m[0]; if (CX_JS[w]) { st.last = w; return 'k'; } var was = st.last; st.last = ''; return was === 'function' || was === 'class' || was === 'interface' || was === 'type' || was === 'enum' || st.call(m) ? 'f' : ''; }],
    CX_ANY];
  if (lang === 'css') return [
    [/\/\*[\s\S]*?(?:\*\/|$)/y, 'c'], [cxStr('"'), 's'], [cxStr("'"), 's'],
    [/@[\w-]+/y, 'k'], [/#[0-9a-fA-F]{3,8}\b/y, function(m, st) { return st.depth ? 'n' : 'f'; }],
    [/-?(?:\d*\.\d+|\d+)(?:%|[a-zA-Z]+)?/y, function(m, st) { return st.depth ? 'n' : ''; }],
    [/\{/y, function(m, st) { st.depth++; return ''; }], [/\}/y, function(m, st) { st.depth = Math.max(0, st.depth - 1); return ''; }],
    [/-?-?[A-Za-z_][\w-]*(?=\s*:)/y, function(m, st) { return st.depth ? 'f' : ''; }],
    [/[.#][A-Za-z_][\w-]*/y, function(m, st) { return st.depth ? '' : 'f'; }],
    [/[\w-]+\(/y, function(m, st, put) { put('p', m[0].slice(0, -1)); put('', '('); return false; }],
    CX_ANY];
  if (lang === 'html') return [
    [/<!--[\s\S]*?(?:-->|$)/y, 'c'], [/<![^>]*>?|<\?[\s\S]*?(?:\?>|$)/y, 'c'],
    [/<\/?[A-Za-z][\w:.-]*/y, function(m, st) { st.tag = 1; return 'f'; }],
    [/\/?>/y, function(m, st) { st.tag = 0; return ''; }],
    [/"[^"]*"?|'[^']*'?/y, function(m, st) { return st.tag ? 's' : ''; }],
    [/[\w:@.-]+(?=\s*=)/y, function(m, st) { return st.tag ? 'p' : ''; }],
    [/&[#\w]+;/y, 'n'],
    CX_ANY];
  if (lang === 'json') return [
    [/"(?:[^"\\\n]|\\[\s\S])*"?(?=\s*:)/y, 'f'], [cxStr('"'), 's'],
    [/\/\/[^\n]*/y, 'c'], [/\/\*[\s\S]*?(?:\*\/|$)/y, 'c'],
    [/-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?![\w.])/y, 'n'], [/true|false|null/y, 'k'], CX_ANY];
  if (lang === 'yaml') return [
    [/#[^\n]*/y, 'c'], [/^(?:---|\.\.\.)(?=\s|$)/my, 'p'],
    [/^[ \t]*(?:-[ \t]+)*(?:"[^"\n]*"|'[^'\n]*'|[^\s#:'"{}[\],&*!|>%@`-][^:#\n]*?)(?=[ \t]*:(?:[ \t]|$))/my, function(m, st, put) { var ws = /^[ \t-]*/.exec(m[0])[0]; put('', ws); put('f', m[0].slice(ws.length)); return false; }],
    [cxStr('"'), 's'], [cxStr("'"), 's'], [/[&*][\w-]+|![\w!]*/y, 'p'],
    [/-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?![\w.:-])/y, 'n'], [/[A-Za-z~][\w~]*/y, function(m) { return CX_YAML[m[0]] ? 'k' : ''; }], CX_ANY];
  if (lang === 'ini') return [
    [/[#;][^\n]*/y, 'c'], [/^[ \t]*\[\[?[^\]\n]+\]\]?/my, 'k'],
    [/^[ \t]*[\w.\-"']+(?=[ \t]*=)/my, function(m, st, put) { var ws = /^[ \t]*/.exec(m[0])[0]; put('', ws); put('f', m[0].slice(ws.length)); return false; }],
    [/"""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$)/y, 's'], [cxStr('"'), 's'], [cxStr("'"), 's'],
    [CX_NUM, 'n'], [/true|false/y, 'k'], CX_ANY];
  if (lang === 'sh') return [
    [/(?:^|(?<=[\s;&|(]))#[^\n]*/y, 'c'],
    [/^[ \t]*[$>] (?=\S)/my, function(m, st, put) { put('', m[0].slice(0, m[0].search(/[$>]/))); put('p', m[0].slice(m[0].search(/[$>]/))); st.cmd = 1; return false; }],
    [/'[^']*'?/y, 's'], [/"(?:[^"\\]|\\[\s\S])*"?/y, 's'],
    [/\$(?:\{[^}\n]*\}?|\([^)\n]*\)?|[A-Za-z_]\w*|[0-9@#?*$!-])/y, 'p'],
    [/(?:\\\n|\s+)/y, function(m, st) { if (/\n/.test(m[0]) && !/\\/.test(m[0])) st.cmd = 1; return ''; }],
    [/&&|\|\||[|;(]/y, function(m, st) { st.cmd = 1; return ''; }],
    [/-{1,2}[A-Za-z][\w-]*/y, ''],
    [CX_NUM, 'n'],
    [/[A-Za-z_][\w.\/-]*/y, function(m, st) { var w = m[0]; if (CX_SH[w]) { st.cmd = w === 'if' || w === 'then' || w === 'do' || w === 'else' || w === 'while' || w === 'until' || w === 'elif' ? 1 : 0; return 'k'; } var c = st.cmd; st.cmd = 0; return c && !/=/.test(w) ? 'f' : ''; }],
    CX_ANY];
  if (lang === 'sql') return [
    [/--[^\n]*/y, 'c'], [/\/\*[\s\S]*?(?:\*\/|$)/y, 'c'], [/'(?:[^']|'')*'?/y, 's'], [/"[^"\n]*"?|`[^`\n]*`?/y, 'f'],
    [CX_NUM, 'n'], [/\$\d+|:\w+/y, 'p'],
    [/[A-Za-z_]\w*/y, function(m, st) { var w = m[0].toLowerCase(); if (CX_SQL[w]) return 'k'; return st.call(m) ? 'f' : ''; }], CX_ANY];
  if (lang === 'md') return [
    [/^#{1,6}[ \t].*/my, 'p'], [/^(?:```|~~~).*/my, 'k'], [/^>[ \t]?/my, 'c'], [/^[ \t]*(?:[-*+]|\d+[.)])[ \t]+/my, 'p'],
    [/`[^`\n]+`/y, 's'], [/\[[^\]\n]+\]\([^)\n]*\)/y, 'f'], [/\*\*[^*\n]+\*\*|__[^_\n]+__/y, 'p'], CX_ANY];
  return null;
}

function cxPlain(text) { return String(text).split('\n').map(function(l) { return homeText(l); }); }
// one block that is all of one family, scanned as one text
function cxBlock(text, lang) {
  var rules = cxRules(lang, text);
  if (!rules) return cxPlain(text);
  var state = { last: '', cmd: 1, depth: 0, tag: 0, call: null };
  state.call = function(m) { return /^[ \t]*\(/.test(text.slice(m.index + m[0].length, m.index + m[0].length + 6)); };
  return cxScan(text, rules, state);
}
function cxDiff(text) {
  return String(text).split('\n').map(function(l) {
    var cls = /^(?:\+\+\+|---) /.test(l) ? 'f' : l[0] === '+' ? 'add' : l[0] === '-' ? 'del' : /^@@/.test(l) ? 'p' : /^(?:diff |index |new file|deleted file|similarity|rename )/.test(l) ? 'c' : '';
    return cls ? '<span class="cx-' + cls + '">' + homeText(l) + '</span>' : homeText(l);
  });
}

var CODE_MEMO = { size: 0, by: {} };   // the last blocks drawn: a repaint does not scan them again
function codeHtml(text, language) {
  text = String(text == null ? '' : text);
  var lang = codeLanguage(language);
  var lines = text.split('\n');
  if (!lang || lines.length > CX_LINES) return cxPlain(text);
  if (lang === 'diff') return cxDiff(text);
  var key = lang + '\u0001' + text, hit = CODE_MEMO.by[key];
  if (hit) return hit;
  var out;
  if (!lines.some(function(l) { return l.length > CX_LINE; })) out = cxBlock(text, lang);
  else {   // a line that long stays plain; what is between such lines is scanned on its own
    out = []; var run = [];
    var flush = function() { if (run.length) { out = out.concat(cxBlock(run.join('\n'), lang)); run = []; } };
    lines.forEach(function(l) { if (l.length > CX_LINE) { flush(); out.push(homeText(l)); } else run.push(l); });
    flush();
  }
  if (CODE_MEMO.size > 60) { CODE_MEMO = { size: 0, by: {} }; }
  CODE_MEMO.by[key] = out; CODE_MEMO.size++;
  return out;
}

// What a command printed stays plain, but json and a diff are coloured, and the words that say how it went, quietly.
const CX_WORDS = /\b(?:(error|Error|ERROR|errors|fatal|Fatal|FATAL|failed|Failed|FAILED|failure|Failure|FAILURE|Traceback|panic|exception|Exception)|(warning|Warning|WARNING|warnings|WARN|deprecated|Deprecated|DEPRECATED)|(passed|PASSED|succeeded|success|successfully|Success))\b/g;
function codeOutputHtml(text) {
  text = String(text == null ? '' : text);
  var lines = text.split('\n');
  if (lines.length > CX_LINES) return cxPlain(text);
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
if (typeof module !== 'undefined' && module.exports) module.exports = { codeHtml, codeLanguage, codeGuess, codeOutputHtml };
