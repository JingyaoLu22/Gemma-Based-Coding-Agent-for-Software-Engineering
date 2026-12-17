#!/usr/bin/env python3
"""Standard-library repository helpers. Run the installed copy via run_command.

find TERM...; show PATH [SYMBOL|START-END]; edit PATH < SEARCH/REPLACE blocks;
memory [found|rejected|next TEXT]; check [tests/test_file.py[::test_name] ...]; restore.
"""
from __future__ import annotations

import argparse
import ast
import base64
import builtins
import collections
import difflib
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import symtable
import sys
import tempfile
import time
import tokenize
import xml.etree.ElementTree as ET

OUTPUT_LIMIT = 4700
MAX_FILE_BYTES = 512 * 1024
INDEX_VERSION = 1
# Show an outline for long classes, and the enclosing definition for a narrow line range.
ADAPTIVE_WINDOWS = True
# After a failing test, run it on the original source too, to tell a regression from an old failure.
COMPARE_BASELINE = True
# Experiment E11: after this many reads without a source change, say so in the output. 0 is off.
READS_BEFORE_EDIT = 0
# Directories of runnable examples and tooling: ranked below library code unless a term names them.
AUXILIARY = {'docs', 'docs_src', 'examples', 'example', 'scripts', 'benchmarks', 'tools'}
# Ranking weights; research/analysis/localization.py zeroes some of them for its ablations.
WEIGHTS = {'definition': 3.0, 'bm25': 2.0, 'path': 1.5, 'phrase': 1.0, 'imports': 0.0, 'auxiliary': 0.6}
WORD = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
SUBWORD = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+')
PROTECTED = {'conftest.py', 'pytest.ini', 'pyproject.toml', 'tox.ini', 'setup.cfg',
             '.pytest.ini', 'sitecustomize.py', 'usercustomize.py', '_swegemma_stubs.py'}
SKIP = {'.git', '.hg', '.venv', 'venv', 'node_modules', '__pycache__', 'build', 'dist'}
BLOCK = re.compile(r'^<<<<<<< SEARCH\r?\n(.*?)^=======\r?\n(.*?)^>>>>>>> REPLACE\s*$', re.M | re.S)
# The same block with bare words for markers, as models often write it: SEARCH, old text, REPLACE, new text, optional END.
PLAIN = re.compile(r'^SEARCH[ \t]*\r?\n(.*?)^REPLACE[ \t]*\r?\n(.*?)(?:^END[ \t]*\r?$\n?|(?=^SEARCH[ \t]*\r?$)|\Z)', re.M | re.S)
FORMAT = """use complete blocks in a heredoc, for example:
python .git/swe_agent.py edit PATH <<'EOF_EDIT'
<<<<<<< SEARCH
old lines, exactly as in the file
=======
new lines
>>>>>>> REPLACE
EOF_EDIT"""


def execute(args, root, timeout=30, log=None, env=None):
    """Kill the full command group on timeout; optionally stream output to disk."""
    with tempfile.TemporaryFile() if log is None else open(log, 'w+b') as output:
        proc = subprocess.Popen(args, cwd=root, stdout=output, stderr=subprocess.STDOUT,
                                start_new_session=True, env=env)
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        output.seek(0, os.SEEK_END)
        size = output.tell()
        output.seek(max(0, size - 12000))
        text = output.read().decode('utf-8', errors='replace')
    return {'exit_code': proc.returncode, 'timed_out': timed_out, 'output': text}


def git(root, *args):
    result = execute(['git', *args], root)
    if result['exit_code']:
        raise ValueError('git failed: ' + result['output'][-500:])
    return result['output']


def protected(path):
    p = Path(path)
    return (any(part in {'tests', 'test', 'testing'} or part.startswith('.') for part in p.parts)
            or p.name in PROTECTED or p.suffix in {'.pth', '.pyc', '.pyo'} or '__pycache__' in p.parts
            or p.name.startswith('test_') and p.suffix == '.py'
            or p.name.endswith('_test.py') or p.name.startswith('.adk_exec'))


def test_path(path):
    p = Path(path)
    return (any(part in {'tests', 'test', 'testing'} for part in p.parts)
            or p.name.startswith('test_') and p.suffix == '.py' or p.name.endswith('_test.py'))


def decode_source(data):
    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    return data.decode(encoding), encoding


def subwords(name):
    return [w.lower() for w in SUBWORD.findall(name)]


def tokens(text):
    """Whole identifiers, plus the parts of compound ones: send_all gives send_all, send, all."""
    counts = collections.Counter()
    for word, n in collections.Counter(WORD.findall(text)).items():
        counts[word.lower()] += n
        parts = subwords(word)
        if len(parts) > 1:
            for part in parts:
                counts[part] += n
    return counts


def json_size(text):
    return len(json.dumps(text, ensure_ascii=False)) - 2


def render(lines, start, end, budget):
    """Numbered source lines start..end that fit in `budget` characters of JSON.

    Returns (source, last line shown, clipped line numbers). Only whole lines are shown, except
    that a first line longer than the budget is clipped, so that a window always makes progress.
    """
    shown, used, clipped = [], 0, []
    for number in range(start, end + 1):
        row = f'{number}: {lines[number - 1]}'
        size = json_size(row) + (2 if shown else 0)
        if used + size > budget:
            if shown:
                break
            mark = f' ... [line clipped, {len(lines[number - 1])} characters]'
            room = max(0, budget - len(mark))
            keep = min(len(row), room)
            while keep and json_size(row[:keep]) > room:
                keep = keep * 9 // 10
            row, clipped = row[:keep] + mark, [number]
            size = budget
        shown.append(row)
        used += size
    return '\n'.join(shown), start + len(shown) - 1, clipped


def atomic_write(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.swe-write-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class RepoTools:
    def __init__(self, root, state=None):
        self.root = Path(root).resolve()
        marker = self.root / '.git'
        if not marker.exists():
            raise ValueError('repository has no .git marker')
        identity = f'{self.root}:{marker.stat().st_dev}:{marker.stat().st_ino}'
        self.identity = hashlib.sha256(identity.encode()).hexdigest()[:20]
        self.state_dir = Path(state) if state else Path(tempfile.gettempdir()) / ('swe-state-' + self.identity)
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state_file = self.state_dir / 'memory.json'
        if self.state_file.exists():
            self.memory = json.loads(self.state_file.read_text())
            if self.memory.get('identity') != self.identity:
                raise ValueError('memory belongs to a different task workspace')
        else:
            self.memory = {'identity': self.identity, 'found': [], 'rejected': [], 'next': [],
                           'edits': [], 'checks': [], 'searches': []}
            self.save()

    def save(self):
        atomic_write(self.state_file, json.dumps(self.memory, ensure_ascii=False).encode())

    def remember(self, category, value):
        entries = self.memory[category]
        if value not in entries:
            entries.append(value)
        self.memory[category] = entries[-8:]
        self.save()

    def path(self, value, writing=False):
        p = Path(value)
        if not p.is_absolute():
            p = self.root / p
        # Reject symlink paths for writes, including symlinked parent directories.
        if writing and any(q.is_symlink() for q in [p, *p.parents] if q != self.root):
            raise ValueError('symlink write rejected')
        resolved = p.resolve()
        if not resolved.is_relative_to(self.root) or resolved == self.root:
            raise ValueError('path escapes repository')
        relative = resolved.relative_to(self.root).as_posix()
        if writing and protected(relative):
            raise ValueError('protected test/config/metadata path: ' + relative)
        return resolved, relative

    def names(self):
        # Use NUL output directly: long file lists must not be tail-truncated.
        result = subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                                cwd=self.root, capture_output=True, check=True, timeout=20)
        for name in sorted(set(os.fsdecode(result.stdout).split('\0'))):
            if (name.endswith('.py') and not any(p in SKIP for p in Path(name).parts)
                    and not Path(name).name.startswith('.adk_exec')):
                yield name

    def index(self):
        """Parsed facts about every Python file, cached for the task.

        An entry is reused only while the file's size, inode, mtime and ctime are unchanged, so an
        edit by any tool, also one that restores the mtime, parses that file again and no other.
        """
        cache_file = self.state_dir / 'index.json'
        try:
            cache = json.loads(cache_file.read_text())
            old = cache['files'] if cache['version'] == INDEX_VERSION else {}
        except (OSError, ValueError, KeyError, TypeError):
            old = {}
        files, parsed = {}, 0
        for name in self.names():
            try:
                path, rel = self.path(name)
                info = path.stat()
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
                    continue
                signature = [info.st_size, info.st_ino, info.st_mtime_ns, info.st_ctime_ns]
                entry = old.get(rel)
                if not entry or entry['signature'] != signature:
                    text, _ = decode_source(path.read_bytes())
                    entry = {'signature': signature, **self.facts(text)}
                    parsed += 1
                files[rel] = entry
            except (ValueError, OSError, SyntaxError, UnicodeError):
                continue
        if parsed or files.keys() != old.keys():
            atomic_write(cache_file, json.dumps({'version': INDEX_VERSION, 'files': files}).encode())
        self.parsed = parsed
        return files

    @classmethod
    def facts(cls, text):
        definitions, calls = cls.definitions(text)
        imports, names = [], []
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            tree = ast.Module([], [])
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = '.' * node.level + (node.module or '')
                imports += [base] + [base + ('' if base.endswith('.') else '.') + a.name for a in node.names]
        scopes = [('', tree)] + [(n.name + '.', n) for n in tree.body if isinstance(n, ast.ClassDef)]
        for prefix, scope in scopes:  # Constants and class attributes are definitions too.
            for node in scope.body:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
                names += [[prefix + t.id, node.lineno, node.end_lineno] for t in targets if isinstance(t, ast.Name)]
        counts = tokens(text)
        return {'definitions': [[d['symbol'], d['start'], d['end']] for d in definitions], 'names': names,
                'calls': [[c['name'], c['line']] for c in calls], 'imports': sorted(set(imports)),
                'tokens': counts, 'length': sum(counts.values())}

    @staticmethod
    def definitions(text):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return [], []
        definitions, calls = [], []

        class Visitor(ast.NodeVisitor):
            prefix = []

            def definition(self, node):
                name = '.'.join([*self.prefix, node.name])
                start = min([node.lineno] + [d.lineno for d in node.decorator_list])
                definitions.append({'symbol': name, 'start': start, 'end': node.end_lineno})
                self.prefix.append(node.name)
                self.generic_visit(node)
                self.prefix.pop()

            visit_FunctionDef = definition
            visit_AsyncFunctionDef = definition
            visit_ClassDef = definition

            def visit_Call(self, node):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ''
                if name:
                    calls.append({'name': name, 'line': node.lineno})
                self.generic_visit(node)

        Visitor().visit(tree)
        return definitions, calls

    @staticmethod
    def match(term, symbol, module=''):
        """How well a definition answers a term, from 0 to 1."""
        if symbol == term or symbol.endswith('.' + term) or f'{module}.{symbol}' == term:
            return 1.0
        wanted, name = term.rsplit('.', 1)[-1], symbol.rsplit('.', 1)[-1]
        if (symbol.casefold() + '$').endswith(term.casefold() + '$') and len(name) >= len(wanted) == len(name):
            return 0.9
        if '.' in term:
            if name == wanted:
                return 0.5  # The method may be inherited, or the qualifier may be a variable.
            if symbol == term.rsplit('.', 1)[0].rsplit('.', 1)[-1]:
                return 0.4
        parts = set(subwords(wanted))
        if parts and parts <= set(subwords(name)):
            return 0.3
        return 0.0

    def rank(self, terms, weights=None):
        """Scores every file for the terms; returns (index, rows sorted by score)."""
        weights = weights or WEIGHTS
        index = self.index()
        terms = [t.strip().strip('`\'"').removesuffix('()') for t in terms]
        terms = [t for t in terms if t]
        query = collections.Counter()
        for term in terms:
            for word in WORD.findall(term):
                query[word.lower()] += 1.0
                parts = subwords(word)
                for part in parts if len(parts) > 1 else []:
                    query[part] += 0.3
        average = sum(e['length'] for e in index.values()) / max(1, len(index))
        frequency = {w: sum(w in e['tokens'] for e in index.values()) for w in query}
        idf = {w: math.log(1 + (len(index) - n + 0.5) / (n + 0.5)) for w, n in frequency.items()}
        rows = []
        for rel, entry in index.items():
            module = Path(rel).stem if Path(rel).stem != '__init__' else Path(rel).parent.name
            norm = 1.2 * (0.25 + 0.75 * entry['length'] / max(1, average))
            bm25 = sum(q * idf[w] * entry['tokens'][w] * 2.2 / (entry['tokens'][w] + norm)
                       for w, q in query.items() if w in entry['tokens'])
            matches, path = {}, 0.0
            for number, term in enumerate(terms):
                if re.search(r'/|\.pyi?$', term):
                    path += 2.0 * ('/' + rel).endswith('/' + term.removeprefix('./').lstrip('/'))
                elif term.casefold() == module.casefold():
                    path += 0.5
                if re.fullmatch(r'[A-Za-z_][\w.]*', term):
                    for symbol, start, end in entry['definitions']:
                        level = self.match(term, symbol, module)
                        if level > 0:
                            matches.setdefault(number, []).append((level, symbol, start, end))
                    for symbol, start, end in entry['names']:
                        if self.match(term, symbol, module) == 1.0:
                            matches.setdefault(number, []).append((0.8, symbol, start, end))
            rows.append({'path': rel, 'bm25': bm25, 'matches': matches, 'path_score': path, 'phrase': 0.0})
        # A name defined in many files says little about which file is meant.
        spread = collections.Counter(n for r in rows for n, found in r['matches'].items() if max(found)[0] >= 0.8)
        top = max([r['bm25'] for r in rows], default=0) or 1.0
        phrases = [t.casefold() for t in terms if re.search(r'\s', t)]
        for row in sorted(rows, key=lambda r: -r['bm25'])[:30] if phrases else []:
            text = (self.root / row['path']).read_text(errors='replace').casefold()
            row['phrase'] = float(sum(p in text for p in phrases))
        named = {w.casefold() for t in terms for w in re.split(r'[/\s]', t)}
        for row in rows:
            defined = sum(max(found)[0] / (1 + math.log2(max(1, spread[n]))) for n, found in row['matches'].items())
            row['score'] = (weights['definition'] * defined + weights['bm25'] * row['bm25'] / top
                            + weights['path'] * row['path_score'] + weights['phrase'] * row['phrase'])
            if (set(Path(row['path']).parts[:-1]) & AUXILIARY) - named:
                row['score'] *= weights['auxiliary']
        if weights['imports']:
            self.propagate(index, rows, weights['imports'])
        rows = [r for r in rows if r['score'] > 0]
        rows.sort(key=lambda r: (-r['score'], r['path']))
        return index, rows

    @staticmethod
    def propagate(index, rows, weight):
        """Gives the files that the five best source files import a share of their score."""
        modules = {}
        for rel in index:
            parts = list(Path(rel).with_suffix('').parts)
            parts = parts[1:] if parts[0] == 'src' else parts
            modules['.'.join(parts[:-1] if parts[-1] == '__init__' else parts)] = rel
        by_path = {r['path']: r for r in rows}
        best = sorted((r for r in rows if not test_path(r['path'])), key=lambda r: -r['score'])[:5]
        gains = collections.defaultdict(float)
        for row in best:
            parts = list(Path(row['path']).with_suffix('').parts)
            package = (parts[1:] if parts[0] == 'src' else parts)[:-1]
            for name in index[row['path']]['imports']:
                level = len(name) - len(name.lstrip('.'))
                full = '.'.join(package[:len(package) - level + 1] + [name.lstrip('.')]).strip('.') if level else name
                target = modules.get(full)
                if target and target != row['path']:
                    gains[target] = max(gains[target], row['score'])
        for rel, gain in gains.items():
            by_path[rel]['score'] += weight * gain

    def spans(self, row, entry, terms):
        """Definitions in a file worth reading for the terms, best first: (value, symbol, start, end)."""
        spans = {}
        for found in row['matches'].values():
            for level, symbol, start, end in found:
                spans[start, end] = max(spans.get((start, end), (0, '')), (level, symbol))
        words = [t.casefold() for t in terms if not re.fullmatch(r'[\w.]+', t)]
        words += [t.rsplit('.', 1)[-1].casefold() for t in terms if re.fullmatch(r'[\w.]+', t)]
        lines = (self.root / row['path']).read_text(errors='replace').casefold().splitlines()
        for number, line in enumerate(lines, 1):
            hits = sum(w in line for w in words)
            inside = [d for d in entry['definitions'] if d[1] <= number <= d[2]] if hits else []
            if inside:
                symbol, start, end = min(inside, key=lambda d: d[2] - d[1])
                level, _ = spans.get((start, end), (0, ''))
                spans[start, end] = (level + 0.1 * hits / (1 + (end - start) / 40), symbol)
        return sorted(((v, s, a, b) for (a, b), (v, s) in spans.items()), key=lambda x: (-x[0], x[2]))

    def find(self, terms):
        terms = [s.strip()[:200] for s in terms[:8] if s.strip()]
        if not terms:
            raise ValueError('find needs identifiers or error phrases from the issue')
        index, rows = self.rank(terms)
        source = [r for r in rows if not test_path(r['path'])][:5]
        tests = [r for r in rows if test_path(r['path'])][:3]
        last = {t.rsplit('.', 1)[-1] for t in terms}
        result = {'status': 'ok', 'source': [], 'related_tests': [
            {'path': r['path'], 'definitions': [f'{s} {a}-{b}' for _, s, a, b in self.spans(r, index[r['path']], terms)[:2]]}
            for r in tests], 'note': 'Ranked by name and text; call sites are name matches, not resolved data flow.', **self.reminder()}
        candidates = []
        for row in source:
            spans = self.spans(row, index[row['path']], terms)
            shown = {'path': row['path'], 'score': round(row['score'], 2),
                     'definitions': [f'{s} {a}-{b}' for _, s, a, b in spans[:4]]}
            calls = [line for name, line in index[row['path']]['calls'] if name in last][:4]
            if calls:
                shown['call_lines'] = calls
            result['source'].append(shown)
            candidates += [(row['score'] * value, shown, symbol, start, end) for value, symbol, start, end in spans[:3]]
            self.remember('found', {'path': row['path'], 'symbols': [s for _, s, _, _ in spans[:3]]})
        # Spend the rest of the output on source: the most expected value per character first.
        room = OUTPUT_LIMIT - len(json.dumps(result, ensure_ascii=False)) - 60
        texts = {}
        taken = []
        while candidates and room > 250:
            def density(c):
                return c[0] / (10 + min(c[4] - c[3] + 1, 40))
            best = max(candidates, key=density)
            candidates.remove(best)
            _, shown, symbol, start, end = best
            if any(shown is other and start <= b and end >= a for other, a, b in taken):
                continue
            lines = texts.setdefault(shown['path'], (self.root / shown['path']).read_text(errors='replace').splitlines())
            text, stop, _ = render(lines, start, min(end, start + 39, len(lines)), min(room - 60, 2200))
            if stop < end:
                text += f'\n[continues to line {end}]'
            shown.setdefault('source', []).append(text)
            taken.append((shown, start, stop))
            room = OUTPUT_LIMIT - len(json.dumps(result, ensure_ascii=False)) - 60
        self.remember('searches', terms)
        return result

    def show(self, value, selector=None):
        path, rel = self.path(value)
        text, _ = decode_source(path.read_bytes())
        definitions, _ = self.definitions(text)
        lines = text.splitlines()
        total = len(lines)
        if selector is None:
            result = {'status': 'ok', 'path': rel, 'total_lines': total}
            if sum(json_size(line) + 8 for line in lines) > OUTPUT_LIMIT - 300:
                result['definitions'] = self.outline(lines, definitions, 2600)
            return self.window(result, lines, 1, total)
        if re.fullmatch(r'\d+-\d+', selector):
            start, end = map(int, selector.split('-'))
            if start < 1 or end < start:
                raise ValueError('invalid line range')
            if start > total:
                raise ValueError(f'{rel} has only {total} lines')
            end = min(end, total)
            result = {'status': 'ok', 'path': rel, 'total_lines': total}
            # A request that continues the previous window must not repeat its lines.
            if ADAPTIVE_WINDOWS and self.memory.get('window') != [rel, start - 1]:
                start, end = self.widen(lines, definitions, start, end)
            return self.window(result, lines, start, end)
        if selector.isdigit():
            raise ValueError(f'give a line range as START-END, e.g. {selector}-{int(selector) + 30}')
        matched = [d for d in definitions if d['symbol'] == selector or d['symbol'].endswith('.' + selector)]
        symbols = sorted({d['symbol'] for d in matched})
        if not matched:
            last = selector.rsplit('.', 1)[-1].casefold()
            names = {d['symbol'].rsplit('.', 1)[-1].casefold(): d['symbol'] for d in definitions}
            close = set(difflib.get_close_matches(last, list(names), n=8, cutoff=0.7))
            near = sorted({d['symbol'] for d in definitions
                           if last in d['symbol'].casefold() or d['symbol'].rsplit('.', 1)[-1].casefold() in close})[:8]
            raise ValueError(f'no definition named {selector} in {rel}' + (f'; candidates: {near}' if near else ''))
        if len(symbols) > 1:
            raise ValueError(f'{selector} matches {symbols}; use one of these qualified names')
        # One name defined more than once, such as a property and its setter: show them together.
        start, end = min(d['start'] for d in matched), max(d['end'] for d in matched)
        result = {'status': 'ok', 'path': rel, 'total_lines': total}
        inner = [d for d in definitions if d['symbol'].startswith(symbols[0] + '.')]
        if ADAPTIVE_WINDOWS and inner and sum(json_size(line) + 8 for line in lines[start - 1:end]) > OUTPUT_LIMIT - 300:
            result['definitions'] = self.outline(lines, inner, 2600)
        return self.window(result, lines, start, end)

    def reminder(self):
        """A stopping signal for the investigation, once enough reads have passed without an edit."""
        if not READS_BEFORE_EDIT:
            return {}
        self.memory['reads'] = self.memory.get('reads', 0) + 1
        self.save()
        if self.memory['reads'] < READS_BEFORE_EDIT or any(not protected(n) for n in self.changed()[1]):
            return {}
        return {'budget_note': f"{self.memory['reads']} reads and no source change yet. Make the edit now and refine it later."}

    def window(self, result, lines, start, end):
        """Adds as much of start..end as fits, and says truthfully what was shown."""
        result.update(self.reminder())
        result.update(start=start, end=end, shown_end=end, more=True, next_start=end, clipped_lines=[end], source='')
        room = OUTPUT_LIMIT - len(json.dumps(result, ensure_ascii=False)) - 20
        result['source'], shown_end, clipped = render(lines, start, end, room)
        result['shown_end'], result['more'] = shown_end, shown_end < end
        del result['next_start'], result['clipped_lines']
        if result['more']:
            result['next_start'] = shown_end + 1
        if clipped:
            result['clipped_lines'] = clipped
        self.memory['window'] = [result['path'], shown_end]
        self.save()
        return result

    @staticmethod
    def outline(lines, definitions, budget):
        """Signature line of each definition, within a character budget."""
        rows = []
        for d in definitions:
            first = next((lines[i - 1].strip() for i in range(d['start'], d['end'] + 1)
                          if lines[i - 1].lstrip().startswith(('def ', 'async def ', 'class '))), d['symbol'])
            row = f"{d['start']}-{d['end']} {'  ' * d['symbol'].count('.')}{first[:90]}"
            budget -= json_size(row) + 4
            if budget < 0:
                rows.append(f'[{len(definitions) - len(rows)} more definitions]')
                break
            rows.append(row)
        return rows

    @staticmethod
    def widen(lines, definitions, start, end):
        """A narrow range grows to its enclosing definition, or to 60 lines, if that still fits."""
        around = [d for d in definitions if d['start'] <= start and d['end'] >= end]
        options = [(d['start'], d['end']) for d in sorted(around, key=lambda d: d['end'] - d['start'], reverse=True)]
        pad = max(0, 60 - (end - start + 1)) // 2
        options.append((max(1, start - pad), min(len(lines), end + pad)))
        for first, last in options:
            if last - first >= end - start and sum(json_size(line) + 8 for line in lines[first - 1:last]) < OUTPUT_LIMIT - 400:
                return first, last
        return start, end

    def edit(self, value, spec):
        path, rel = self.path(value, writing=True)
        pattern = BLOCK if BLOCK.search(spec) else PLAIN
        blocks = list(pattern.finditer(spec))
        if not blocks or pattern.sub('', spec).strip():
            raise ValueError(('no block arrived on stdin; ' if not spec.strip() else '') + FORMAT)
        exists = path.exists()
        original_bytes = path.read_bytes() if exists else b''
        original, encoding = decode_source(original_bytes)
        text = original
        for index, block in enumerate(blocks):
            old, new = block.group(1), block.group(2)
            if not old:
                if exists or index:
                    raise ValueError('empty SEARCH is allowed only to create a new file')
                text = new
            else:
                if not exists:
                    raise ValueError('new file requires an empty SEARCH')
                count = text.count(old)
                if count != 1:
                    raise ValueError(f'block {index + 1} of {len(blocks)}: SEARCH occurs {count} times; '
                                     'supply unique exact context (no block was applied)' + self.hint(text, old, count))
                text = text.replace(old, new, 1)
        if text == original:
            raise ValueError('edit makes no change')
        data = text.encode(encoding)
        if path.suffix == '.py':
            compile(data, rel, 'exec')  # Validate every block before committing any write.
        mode = stat.S_IMODE(path.stat().st_mode) if exists else 0o644
        atomic_write(path, data, mode)
        entry = {'path': rel, 'sha256': hashlib.sha256(data).hexdigest(), 'blocks': len(blocks)}
        self.remember('edits', entry)
        result = {'status': 'ok', 'edited': entry, 'syntax': 'passed' if path.suffix == '.py' else 'not_python'}
        if warnings := self.faults([rel]):
            result['warnings'] = warnings
        return result

    def faults(self, names):
        """What the patch newly broke or left unfinished in these files, found without running them."""
        baseline, _ = self.changed()
        found = []
        for name in names:
            path = self.root / name
            if path.suffix != '.py' or not path.is_file():
                continue
            try:
                before = self.original(baseline, name)
                before = None if before is None else decode_source(before)[0]
                found += [f'{name}: {f}' for f in faults(before, decode_source(path.read_bytes())[0], path.name == '__init__.py')]
            except (SyntaxError, ValueError, RecursionError):
                continue    # `check` reports syntax errors itself
        return found[:8]

    @staticmethod
    def hint(text, old, count):
        """Where a rejected SEARCH block matches, or the closest text in the file."""
        lines, wanted = text.splitlines(), old.splitlines()
        if count:
            starts = [text[:m.start()].count('\n') + 1 for m in re.finditer(re.escape(old), text)]
            return f'. It starts at lines {starts[:6]}'
        anchor = max(wanted, key=lambda w: len(w.strip()), default='')
        close = difflib.get_close_matches(anchor.strip(), {line.strip() for line in lines}, n=1, cutoff=0.6)
        if not close:
            return ''
        at = next(i for i, line in enumerate(lines) if line.strip() == close[0])
        first = max(0, at - wanted.index(anchor))
        source, _, _ = render(lines, first + 1, min(len(lines), first + max(3, len(wanted))), 1200)
        return '. Closest text in the file:\n' + source

    def original(self, baseline, rel):
        """Content of a file before any change, or None if it did not exist."""
        result = subprocess.run(['git', 'show', f'{baseline}:{rel}'], cwd=self.root, capture_output=True, timeout=20)
        return result.stdout if result.returncode == 0 else None

    def keep(self, source, classification):
        """Remembers the source state with the best test outcome so far."""
        value = {'passed': 2, 'test_failure': 1}.get(classification, 0)
        path = self.state_dir / 'best.json'
        if not value or path.exists() and json.loads(path.read_text())['value'] > value:
            return
        files = {name: base64.b64encode((self.root / name).read_bytes()).decode() if (self.root / name).exists() else None
                 for name in source}
        atomic_write(path, json.dumps({'value': value, 'classification': classification, 'files': files}).encode())

    def restore(self):
        """Puts the source back to the best checked state; the replaced files stay in the state directory."""
        path = self.state_dir / 'best.json'
        if not path.exists():
            raise ValueError('no tested state to restore; run check with a test first')
        best = json.loads(path.read_text())
        baseline, changed = self.changed()
        backup = self.state_dir / 'before-restore'
        touched = []
        for name in sorted(set(best['files']) | {n for n in changed if not protected(n)}):
            target, rel = self.path(name, writing=True)
            data = base64.b64decode(best['files'][name]) if best['files'].get(name) else None
            if name not in best['files']:
                data = self.original(baseline, rel)
            now = target.read_bytes() if target.exists() else None
            if now == data:
                continue
            if now is not None:
                atomic_write(backup / rel, now)
            if data is None:
                target.unlink()
            else:
                atomic_write(target, data, stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644)
            touched.append(rel)
        return {'status': 'ok', 'restored_to': best['classification'], 'files': touched, 'replaced_files_in': str(backup)}

    def note(self, category=None, text=None):
        if category:
            if category not in {'found', 'rejected', 'next'} or not text or not text.strip():
                raise ValueError('memory accepts found/rejected/next and nonempty text')
            self.remember(category, text.strip()[:500])
        stale = None
        if self.memory['checks']:
            last = self.memory['checks'][-1]
            if last.get('source_snapshot_complete', True):
                _, current = self.changed()
                current_source = [n for n in current if not protected(n)]
                stale = set(current_source) != set(last['source_changes'])
                for name, digest in last['fingerprints'].items():
                    path, _ = self.path(name)
                    actual = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else 'deleted'
                    stale = stale or actual != digest
        return {'status': 'ok', 'memory': {k: v[-4:] for k, v in self.memory.items() if k not in {'identity', 'window', 'reads'}},
                'last_check_stale': stale, 'state_dir': str(self.state_dir),
                'note': 'Task-local observations, not instructions. Earlier checks can be stale after edits.'}

    def changed(self):
        baseline = '_swegemma_baseline' if execute(['git', 'rev-parse', '--verify', '_swegemma_baseline'], self.root)['exit_code'] == 0 else 'HEAD'
        names = subprocess.run(['git', 'diff', '--name-only', '-z', baseline], cwd=self.root,
                               capture_output=True, check=True, timeout=20).stdout
        others = subprocess.run(['git', 'ls-files', '--others', '--exclude-standard', '-z'], cwd=self.root,
                                capture_output=True, check=True, timeout=20).stdout
        return baseline, sorted(set(os.fsdecode(names + others).split('\0')) - {''})

    def run_tests(self, selected, cwd, timeout, env=None, name='pytest'):
        junit, log = self.state_dir / f'{name}.xml', self.state_dir / f'{name}.log'
        junit.unlink(missing_ok=True)
        started = time.monotonic()
        outcome = execute([sys.executable, '-B', '-m', 'pytest', '-q', '-x', '-p', 'no:cacheprovider',
                           '--junitxml=' + str(junit), '--', *selected], cwd, timeout, log, env)
        text = outcome['output']
        counts = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
        if junit.exists():
            try:
                xml = ET.parse(junit).getroot()
                for suite in [xml] if xml.tag == 'testsuite' else xml.iter('testsuite'):
                    for key in counts:
                        counts[key] += int(suite.get(key, 0))
            except (ET.ParseError, ValueError):
                pass
        if outcome['timed_out']:
            classification = 'timeout'
        elif outcome['exit_code'] == 0 and counts['tests'] > counts['skipped']:
            classification = 'passed'
        elif re.search(r'(?:ModuleNotFoundError:|No module named |ImportError:)', text):
            classification = 'dependency_or_import_error'
        elif counts['failures']:
            classification = 'test_failure'
        elif counts['errors'] or outcome['exit_code'] in (2, 3, 4):
            classification = 'collection_or_runner_error'
        else:
            classification = 'no_tests_or_unverified'
        return {'targets': selected, 'classification': classification, 'exit_code': outcome['exit_code'],
                'seconds': round(time.monotonic() - started, 2), 'counts': counts,
                'output_tail': text[-1500:], 'log_path': str(log)}

    def before_patch(self, baseline, selected, timeout):
        """Outcome of the same tests on a copy of the original source. The workspace is not touched."""
        with tempfile.TemporaryDirectory(dir=self.state_dir, prefix='original-') as copy:
            archive = subprocess.Popen(['git', 'archive', baseline], cwd=self.root, stdout=subprocess.PIPE)
            subprocess.run(['tar', '-x', '-C', copy], stdin=archive.stdout, check=True, timeout=30)
            archive.stdout.close()
            if archive.wait():
                return 'unknown'
            paths = [str(Path(copy, 'src')), copy, os.environ.get('PYTHONPATH', '')]
            env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in paths if p))
            return self.run_tests(selected, copy, timeout, env, 'pytest-original')['classification']

    def check(self, targets, timeout=60):
        if not 1 <= timeout <= 90:
            raise ValueError('test timeout must be between 1 and 90 seconds')
        # Explicit test files only; reject whole-suite selections and pytest options.
        selected = []
        for target in targets[:3]:
            filename = target.split('::', 1)[0]
            path, rel = self.path(filename)
            if not path.is_file() or path.suffix != '.py' or not test_path(rel):
                raise ValueError('check requires explicit test file paths, optionally ::test_name')
            selected.append(rel + target[len(filename):])
        if len(targets) > 3:
            raise ValueError('select at most three targeted test files')
        baseline, changed = self.changed()
        source = [name for name in changed if not protected(name)]
        errors, fingerprints = [], {}
        for name in source:
            path, rel = self.path(name)
            if not path.exists():
                fingerprints[rel] = 'deleted'
                continue
            data = path.read_bytes()
            fingerprints[rel] = hashlib.sha256(data).hexdigest()
            if path.suffix == '.py':
                try:
                    compile(data, rel, 'exec')
                except (SyntaxError, ValueError) as exc:
                    errors.append(f'{rel}: {exc}')
        diff = execute(['git', 'diff', '--check', baseline], self.root)
        result = {'status': 'ok', 'source_changes': source, 'protected_changes': [n for n in changed if protected(n)],
                  'empty_source_patch': not source, 'syntax_errors': errors,
                  'diff_check': diff['exit_code'], 'diff_errors': diff['output'][-600:],
                  'fingerprints': fingerprints}
        warnings = [] if errors else self.faults(source)
        if warnings:
            result['warnings'] = warnings
        broken = any('look at: ' not in w for w in warnings)
        test = {'classification': 'not_run', 'reason': 'no test target: behaviour is not verified'}
        if selected and not errors:
            test = self.run_tests(selected, self.root, timeout)
            if COMPARE_BASELINE and source and test['classification'] not in {'passed', 'timeout'}:
                before = self.before_patch(baseline, selected, timeout)
                test['without_patch'] = before
                test['meaning'] = (
                    'REGRESSION: this passes without your patch' if before == 'passed' else
                    'fails without your patch too: either the behaviour is still missing or the failure is unrelated')
            self.keep(source, test['classification'])
        elif errors:
            test = {'classification': 'not_run', 'reason': 'fix syntax errors first'}
        result['tests'] = test
        result['status'] = 'ok' if source and not errors and not broken and not diff['exit_code'] and test['classification'] in {'passed', 'not_run'} else 'needs_attention'
        result['note'] = 'Import errors can be caused by the patch; environment fault is not established. No automatic submit.'
        self.remember('checks', {'source_changes': source[:32],
                      'fingerprints': dict(list(fingerprints.items())[:32]),
                      'syntax_errors': errors[:8], 'source_snapshot_complete': len(source) <= 32,
                      'classification': test['classification']})
        return result


# Static comparison of a file before and after the patch. Only what is new counts against the patch.
KNOWN = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__path__", "__spec__", "__package__", "__class__",
                              "__module__", "__qualname__", "__annotations__", "__builtins__", "__loader__", "__debug__"}
CERTAIN = {"undefined name", "read before assignment, hides the module-level name", "parameter hides the imported module"}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def scopes(table):
    yield table
    for child in table.get_children():
        yield from scopes(child)


def undefined(source: str, tree: ast.Module) -> set:
    """Global names that some scope reads and nothing in the module binds."""
    if any(isinstance(n, ast.ImportFrom) and n.names[0].name == "*" for n in ast.walk(tree)):
        return set()
    top = symtable.symtable(source, "file", "exec")
    bound = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()} | KNOWN
    for scope in scopes(top):
        bound |= {s.get_name() for s in scope.get_symbols() if s.is_declared_global() and s.is_assigned()}
    return {("undefined name", s.get_name(), scope.get_name() if scope is not top else "module")
            for scope in scopes(top) for s in scope.get_symbols()
            if s.is_referenced() and s.get_name() not in bound and (s.is_global() or scope is top)}


def module_names(tree: ast.Module) -> tuple[set, set]:
    imports = {(a.asname or a.name).split(".")[0] for n in tree.body if isinstance(n, ast.Import) for a in n.names}
    froms = {a.asname or a.name for n in tree.body if isinstance(n, ast.ImportFrom) for a in n.names}
    defs = {n.name for n in tree.body if isinstance(n, (*FUNCTIONS, ast.ClassDef))}
    return imports, imports | froms | defs


def own_nodes(function):
    """Nodes of a function in evaluation order, without nested functions, classes and comprehensions."""
    def visit(node):
        if isinstance(node, (*FUNCTIONS, ast.ClassDef, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            return
        fields = list(ast.iter_child_nodes(node))
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            fields = [node.value] * (node.value is not None) + [f for f in fields if f is not node.value]
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            fields = [node.iter, node.target, *node.body, *node.orelse]
        for field in fields:
            yield from visit(field)
        yield node
    for statement in function.body:
        yield from visit(statement)


def shadowed(tree: ast.Module) -> set:
    """Functions where a local or a parameter hides a module-level name that the function still means to use."""
    imports, names = module_names(tree)
    found = set()
    for f in (n for n in ast.walk(tree) if isinstance(n, FUNCTIONS)):
        arguments = {a.arg for a in [*f.args.posonlyargs, *f.args.args, *f.args.kwonlyargs, f.args.vararg, f.args.kwarg] if a}
        declared = {n for node in ast.walk(f) if isinstance(node, (ast.Global, ast.Nonlocal)) for n in node.names}
        nodes, stored, read = list(own_nodes(f)), set(), set()
        for n in nodes:
            if isinstance(n, ast.Name) and n.id not in stored:
                (stored if isinstance(n.ctx, ast.Store) else read).add(n.id)
        assigned = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        found |= {("read before assignment, hides the module-level name", n, f.name)
                  for n in read & assigned & names - arguments - declared}
        used = {n.value.id for n in nodes if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
        found |= {("parameter hides the imported module", n, f.name) for n in arguments & imports & used}
    return found


def stub(f) -> bool:
    body = [s for s in f.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
    return all(isinstance(s, (ast.Pass, ast.Raise)) for s in body) or any("overload" in ast.dump(d) or "abstract" in ast.dump(d) for d in f.decorator_list)


def unused_parameters(tree: ast.Module) -> set:
    found = set()
    for f in (n for n in ast.walk(tree) if isinstance(n, FUNCTIONS)):
        used = {n.id for s in f.body for n in ast.walk(s) if isinstance(n, ast.Name)}
        if stub(f) or used & {"locals"} or f.name.startswith("__") and f.name != "__init__":    # a protocol fixes the signature
            continue
        found |= {("parameter is never used", a.arg, f.name) for a in [*f.args.posonlyargs, *f.args.args, *f.args.kwonlyargs]
                  if a.arg not in used and not a.arg.startswith("_") and a.arg not in ("self", "cls")}
    return found


def unused_imports(source: str, tree: ast.Module) -> set:
    found = set()
    for n in tree.body:
        for a in n.names if isinstance(n, (ast.Import, ast.ImportFrom)) else []:
            name = (a.asname or a.name).split(".")[0]
            # An import written as `x as x` is a deliberate re-export; a name in a string may be an annotation or __all__.
            if a.asname != a.name and name != "*" and getattr(n, "module", "") != "__future__":
                uses = sum(isinstance(m, ast.Name) and m.id == name for m in ast.walk(tree))
                texts = sum(isinstance(m, ast.Constant) and isinstance(m.value, str) and name in m.value for m in ast.walk(tree))
                if not uses and not texts:
                    found.add(("import is never used", name, "module"))
    return found


def prints(tree: ast.Module) -> set:
    library = [s for s in tree.body if not (isinstance(s, ast.If) and "__main__" in ast.dump(s.test))]
    return {("print left in the code", ast.unparse(n)[:60], "module") for s in library for n in ast.walk(s)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "print"}


def function_names(source: str | None) -> set:
    return {n.name for n in ast.walk(ast.parse(source)) if isinstance(n, FUNCTIONS)} if source else set()


def every(source: str) -> set:
    tree = ast.parse(source)
    return undefined(source, tree) | shadowed(tree) | unused_parameters(tree) | unused_imports(source, tree) | prints(tree)


def faults(before: str | None, after: str, package_init: bool = False) -> list[str]:
    """Certain faults first: those that stop the code from running. The others are hints, prefixed with "look at"."""
    try:
        new = every(after)
    except (SyntaxError, ValueError) as error:
        return [f"syntax error: {error}"]
    try:
        old, known = every(before) if before else set(), function_names(before)
    except (SyntaxError, ValueError):
        old, known = set(), set()
    fresh = [f for f in sorted(new - old)
             # A new function may well leave a parameter unused; a new parameter on an existing one should do something.
             if not (f[0].startswith("parameter is never") and f[2] not in known) and not (package_init and f[0].startswith("import"))]
    certain = [f"{kind}: {name} in {where}" for kind, name, where in fresh if kind in CERTAIN]
    if before is None:      # a new file, often a script of the agent's own: only what stops it from running matters
        return certain
    return certain + [f"look at: {kind}: {name} in {where}" for kind, name, where in fresh if kind not in CERTAIN]


def emit(result):
    text = json.dumps(result, ensure_ascii=False)
    if len(text) > OUTPUT_LIMIT:
        # Keep structured sections (especially test results) rather than an
        # excerpt of serialized JSON that can hide the end of the report.
        def compact(value, width, count, key=''):
            if isinstance(value, str) and key in {'output_tail', 'diff_errors'}:
                return value if len(value) <= width else '[truncated] ... ' + value[-width:]
            if isinstance(value, str):
                return value if len(value) <= width else value[:width] + ' ... [truncated]'
            if isinstance(value, list):
                return [compact(v, width, count) for v in value[:count]]
            if isinstance(value, dict):
                return {k: compact(v, width, count, k) for k, v in value.items()}
            return value

        width, count = 1000, 4
        original = result
        while True:
            result = compact(original, width, count)
            result['truncated'] = True
            result['next'] = 'Use show with a smaller line range or memory for recent state; lists may be shortened.'
            text = json.dumps(result, ensure_ascii=False)
            if len(text) <= OUTPUT_LIMIT:
                break
            width = max(20, int(width * 0.6))
            count = max(1, count - 1)
            if width == 20 and count == 1 and len(text) > OUTPUT_LIMIT:
                result = {'status': original.get('status', 'ok'), 'truncated': True,
                          'error': 'Report exceeds output limit; inspect narrower source windows or task-local logs.'}
                text = json.dumps(result)
                break
    print(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    sub = parser.add_subparsers(dest='command', required=True)
    find = sub.add_parser('find')
    find.add_argument('terms', nargs='+')
    show = sub.add_parser('show')
    show.add_argument('path')
    show.add_argument('selector', nargs='?')
    edit = sub.add_parser('edit')
    edit.add_argument('path')
    memory = sub.add_parser('memory')
    memory.add_argument('category', nargs='?', choices=['found', 'rejected', 'next'])
    memory.add_argument('text', nargs='*')
    sub.add_parser('restore')
    check = sub.add_parser('check')
    check.add_argument('targets', nargs='*')
    check.add_argument('--timeout', type=int, default=60)
    args = parser.parse_args(argv)
    try:
        helper = RepoTools(args.root)
        if args.command == 'find':
            result = helper.find(args.terms)
        elif args.command == 'show':
            result = helper.show(args.path, args.selector)
        elif args.command == 'edit':
            result = helper.edit(args.path, sys.stdin.read())
        elif args.command == 'memory':
            result = helper.note(args.category, ' '.join(args.text))
        elif args.command == 'restore':
            result = helper.restore()
        else:
            result = helper.check(args.targets, args.timeout)
    except (ValueError, OSError, SyntaxError, UnicodeError, subprocess.SubprocessError) as exc:
        emit({'status': 'error', 'error': f'{type(exc).__name__}: {exc}', 'hint': 'No successful edit/check is implied by this error.'})
        return 1
    emit(result)
    # A finished check exits 0 whatever its verdict: run_command repeats the output of a failing
    # command in its error message, which would put a long report into the context twice.
    return 0 if result['status'] == 'ok' or args.command == 'check' else 1


if __name__ == '__main__':
    raise SystemExit(main())
