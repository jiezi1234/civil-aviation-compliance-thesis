"""Secondary audit against archived files and PDF pages, separate from the strict QA score."""
from collections import defaultdict
from html.parser import HTMLParser
import hashlib
from pathlib import Path

from .protocol import ROOT, norm, sha, check, load, ARCHIVE


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in {'script', 'style', 'head'}

    def handle_endtag(self, tag):
        if tag in {'script', 'style', 'head'}:
            self.skip = max(0, self.skip-1)

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)


def file_sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_rows(uids):
    """Use the pre-index JSONL file, independent of the Agent's evidence reader."""
    import json
    data = ROOT/'data/caac/articles-v1-2026-12-15/条文集.jsonl'
    check(file_sha(data) == load(ARCHIVE/'freeze.json')['article_release'], 'Article snapshot changed')
    with data.open('rb') as stream:
        rows = {r['unit_id']: r for r in map(json.loads, stream) if r['unit_id'] in uids}
    check(set(rows) == set(uids), 'Unknown citation')
    for r in rows.values():
        check(sha(r['body_text']) == r['body_sha256'], 'Invalid article body digest')
    return rows


def original(row):
    base = (ROOT/'data/caac/2026-12-15').resolve()
    src = (base/row['path']).resolve()
    check(src.is_relative_to(base), 'File must be inside the archived collection')
    return src


def page_text(row):
    path = original(row)
    check(file_sha(path) == row['file_sha256'], 'Original file changed')
    if path.suffix == '.html':
        parser = TextOnly()
        parser.feed(path.read_text(encoding='utf-8-sig'))
        parser.close()
        return ''.join(parser.text)
    if path.suffix == '.pdf':
        import pymupdf
        with pymupdf.open(path) as pdf:
            return ''.join(pdf[n-1].get_text() for n in range(row['page_start'], row['page_end']+1))
    raise ValueError('Unsupported file type')


def compare(quote, text):
    a, b = norm(quote), norm(text)
    if a and a in b:
        return 'normalized'
    # Matching digits and letters is diagnostic only. Do not auto-accept a changed punctuation mark.
    def symbols(s):
        return ''.join(c for c in s if c.isalnum())
    if symbols(a) and symbols(a) in symbols(b):
        return 'punctuation'
    return 'inspect'


def check_originals(rows, runs):
    quotes = defaultdict(set)
    for turns in runs.values():
        for t in turns:
            for c in t['citations']:
                quotes[c['unit_id']].add((c['start'], c['end'], c['focus']))
    results = {}
    for uid, r in sorted(rows.items()):
        text = page_text(r)
        result = dict(title=r['title'], label=r['label'], source=r['url'], page=r['page_start'],
                      end_page=r['page_end'], format=Path(r['path']).suffix[1:], file_verified=True,
                      file_sha256=r['file_sha256'], body_sha256=r['body_sha256'], flags=r['flags'],
                      body_match=compare(r['body_text'], text), excerpts=[])
        for a,b,focus in sorted(quotes[uid]):
            result['excerpts'].append(dict(start=a, end=b, digest=sha(focus), match=compare(focus, text)))
        results[uid] = result
    return results
