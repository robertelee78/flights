#!/usr/bin/env python3
"""Validate the portable flights procedure tree without external dependencies."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

LINK = re.compile(r'(?<!!)\[[^\]]+\]\(([^)]+)\)')
HEADING = re.compile(r'^#{1,6}\s+(.+?)\s*#*\s*$', re.M)
KEBAB = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
SEMVER = re.compile(r'^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$')
CLIENT = re.compile(r'\b(?i:claude|codex|opencode|omp|anthropic)\b|\bCursor\b|\.cursor/')
ABSOLUTE = re.compile(r'(?<![\w:])/(?:Users|home|opt|tmp|var|root|private|workspace|mnt)/|[A-Za-z]:\\', re.I)


def frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith('---\n') or '\n---\n' not in text[4:]:
        return {}, text
    raw, body = text[4:].split('\n---\n', 1)
    fields: dict[str, str] = {}
    section = ''
    for line in raw.splitlines():
        match = re.fullmatch(r'(\s*)([\w.-]+):\s*(.*?)\s*', line)
        if not match:
            continue
        indent, key, value = match.groups()
        if not indent:
            section = key if not value else ''
            fields[key] = value.strip('"\'')
        elif section:
            fields[f'{section}.{key}'] = value.strip('"\'')
    return fields, body


def anchors(text: str) -> set[str]:
    counts: dict[str, int] = {}
    found = set(re.findall(r'<a\s+[^>]*id=["\']([^"\']+)["\']', text, re.I))
    for heading in HEADING.findall(text):
        heading = re.sub(r'\[([^]]+)\]\([^)]+\)', r'\1', heading).lower()
        slug = re.sub(r'[^\w\- ]', '', heading).replace(' ', '-')
        count = counts.get(slug, 0)
        counts[slug] = count + 1
        found.add(f'{slug}-{count}' if count else slug)
    return found


def validate(root: Path) -> list[str]:
    root = root.resolve()
    errors: list[str] = []
    def fail(path: Path, message: str) -> None:
        errors.append(f'{path.relative_to(root) if path != root else "."}: {message}')

    if not root.is_dir():
        return [f'{root}: skill directory missing']
    files = []
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            fail(path, 'unexpected link within portable artifact')
        elif path.is_file() and path != root / '.flights-install.json':
            files.append(path)
    entries = [p for p in files if p.name == 'SKILL.md']
    entry = root / 'SKILL.md'
    if entries != [entry]:
        fail(root, 'exactly one root SKILL.md is required')
    texts: dict[Path, str] = {}
    for path in files:
        if not path.resolve().is_relative_to(root):
            fail(path, 'file escapes skill directory')
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except (UnicodeError, OSError):
            fail(path, 'cannot read as UTF-8')
            continue
        texts[path] = text
        relative = path.relative_to(root)
        if ABSOLUTE.search(text):
            fail(path, 'machine-specific absolute path')
        if relative.parts[0] != 'agents' and CLIENT.search(text):
            fail(path, 'client-specific dependency outside agents')
        if relative.parts[0] == 'scripts' and re.search(r'\b(?:orchestrator|agentic|mcp)\b', text, re.I):
            fail(path, 'orchestrator dependency in packaged script')
        if relative.parts[0] == 'agents' and not re.search(r'^\s*default_prompt:\s*.*\$flights\b', text, re.M):
            fail(path, 'adapter does not invoke flights by name')

    guides = {p for p in texts if p.name in ('SKILL.md', 'GUIDE.md')}
    graph: dict[Path, set[Path]] = {p: set() for p in guides}
    routes: dict[Path, set[Path]] = {p: set() for p in guides}
    for path, text in texts.items():
        rel = path.relative_to(root)
        if path in guides:
            meta, body = frontmatter(text)
            if not meta:
                fail(path, 'byte-zero frontmatter required')
            desc = meta.get('description', '')
            if not desc or len(desc) > 1024:
                fail(path, 'description required and limited to 1024 characters')
            if path == entry:
                if meta.get('name') != root.name or not KEBAB.fullmatch(meta.get('name', '')):
                    fail(path, 'root name must match directory and be kebab-case')
                if not SEMVER.fullmatch(meta.get('metadata.version', '')):
                    fail(path, 'metadata.version must be a semantic version')
                if sum(bool(line.strip()) for line in text.splitlines()) > 120:
                    fail(path, 'root exceeds 120 nonblank lines')
                if re.search(r'^\s*```', body, re.M):
                    fail(path, 'root must not contain command sequences')
            else:
                if len(rel.parts) not in (2, 3):
                    fail(path, 'guide exceeds domain/operation depth')
                expected = '-'.join(rel.parts[:-1])
                if meta.get('name') != expected or not KEBAB.fullmatch(expected):
                    fail(path, f'guide name must be {expected}')
                if len(rel.parts) == 2:
                    if not re.match(r'^Domain for .+\. Open to .+', desc):
                        fail(path, 'domain description must start Domain for ... Open to ...')
                elif len(rel.parts) == 3:
                    if not re.match(r'^Open when .+\. Teaches .+', desc):
                        fail(path, 'leaf description must start Open when ... Teaches ...')
                    domain = root / rel.parts[0] / 'GUIDE.md'
                    if domain not in guides or not re.search(r'MUST also follow the \[[^]]+\]\(\.\./GUIDE\.md\)', body):
                        fail(path, 'leaf must bind existing domain rules')
                    for heading in ('Steps', 'What the results mean', 'Dropping down a level'):
                        if not re.search(r'^## ' + re.escape(heading) + r'\s*$', body, re.M):
                            fail(path, f'leaf missing {heading} section')
            route_match = re.search(r'^## Route\s*$([\s\S]*?)(?=^## |\Z)', body, re.M)
            if route_match:
                route_body = route_match.group(1)
                before_table = route_body.split('|', 1)[0]
                if not re.search(r'\bMUST\b[^\n]*(?:open|read)\b', before_table):
                    fail(path, 'route table requires a MUST lead-in')
            elif path == entry or (len(rel.parts) == 2 and any(p.parent.parent == path.parent for p in guides if p != path)):
                fail(path, 'domain with operations requires a route table')
        else:
            route_match = None
        for match in LINK.finditer(text):
            raw = match.group(1).strip().partition(' ')[0].strip('<>')
            if not raw:
                fail(path, 'empty link')
                continue
            url = urlsplit(raw)
            if url.scheme or url.netloc or raw.startswith('/'):
                fail(path, f'non-relative link: {raw}')
                continue
            target = (path.parent / unquote(url.path)).resolve() if url.path else path
            if not target.is_relative_to(root) or not target.is_file():
                fail(path, f'missing or escaping link: {raw}')
                continue
            if url.fragment:
                try:
                    target_text = target.read_text(encoding='utf-8')
                except (UnicodeError, OSError):
                    fail(path, f'unreadable link: {raw}')
                    continue
                if unquote(url.fragment) not in anchors(target_text):
                    fail(path, f'missing anchor: {raw}')
            if path in graph and target in graph:
                graph[path].add(target)
                if route_match and route_match.start(1) <= match.start() - (len(text) - len(body)) < route_match.end(1) and target != path:
                    routes[path].add(target)
    seen: set[Path] = set()
    def visit(path: Path) -> None:
        if path in seen:
            return
        seen.add(path)
        for target in graph.get(path, ()):
            visit(target)
    visit(entry)
    for path in guides - seen:
        fail(path, 'guide unreachable from root')
    active: set[Path] = set()
    done: set[Path] = set()
    def route_visit(path: Path) -> None:
        if path in active:
            fail(path, 'circular route')
            return
        if path in done:
            return
        active.add(path)
        for target in routes.get(path, ()):
            route_visit(target)
        active.remove(path)
        done.add(path)
    for path in routes:
        route_visit(path)
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('skill', nargs='?', type=Path, default=Path(__file__).resolve().parent.parent / 'skills' / 'flights')
    args = parser.parse_args()
    errors = validate(args.skill)
    if errors:
        print('\n'.join(errors), file=sys.stderr)
        return 1
    print('pack valid')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
