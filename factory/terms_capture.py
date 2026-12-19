"""Capture the publisher terms document once, at discovery, and verify the quote.

The worker used to re-fetch the terms page at build time and require the quote
recorded at discovery to appear verbatim in a second, differently-extracted
reading. That failed on reformatted and script-rendered pages and cost a paid
attempt each time. Capture once here, keep the bytes, and let the worker verify
the stored snapshot instead.
"""
import hashlib
import html
from html.parser import HTMLParser
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .header_probe import _public_host

MAX_BYTES = 8 * 1024 * 1024
TIMEOUT_SECONDS = 20
USER_AGENT = 'dataset-factory-terms-capture/1'


def normalize(value):
    value = ' '.join(html.unescape(value).split())
    return re.sub(r'\s+([,;:.!?])', r'\1', value)


def excerpt_match(text, excerpt):
    """Same contract as the worker's matcher: contiguous, or ordered spans."""
    # Protect ellipses before tightening punctuation, or '...' becomes '....'.
    text = normalize((text or '').replace('...', ' … '))
    excerpt = normalize((excerpt or '').replace('...', ' … '))
    if excerpt and excerpt in text:
        return 'contiguous'
    spans = [span.strip() for span in excerpt.split('…') if span.strip()]
    if len(spans) < 2:
        return None
    offset = 0
    for span in spans:
        found = text.find(span, offset)
        if found < 0:
            return None
        offset = found + len(span)
    return 'ordered-verbatim-spans-with-explicit-omissions'


def extract_text(raw):
    if raw.startswith(b'%PDF-'):
        from pypdf import PdfReader
        import io
        return '\n'.join(page.extract_text() or '' for page in PdfReader(io.BytesIO(raw)).pages)

    class Text(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []

        def handle_data(self, data):
            self.parts.append(data)

    parser = Text()
    parser.feed(raw.decode('utf-8', errors='replace'))
    return ' '.join(parser.parts)


def fetch(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or not _public_host(parsed.hostname):
        raise ValueError('terms URL is not public HTTPS')
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('terms document exceeds the capture budget')
    return raw


def capture(root, source):
    """Return evidence for the source, never raising on transport failure."""
    outer = source or {}
    inner = outer.get('source') if isinstance(outer.get('source'), dict) else outer
    url = inner.get('terms_url') or ''
    excerpt = inner.get('terms_excerpt') or ''
    try:
        raw = fetch(url)
    except Exception as exc:
        return {'ok': False, 'url': url, 'error': type(exc).__name__}
    try:
        text = extract_text(raw)
    except Exception as exc:
        return {'ok': False, 'url': url, 'error': 'extract:' + type(exc).__name__}
    match = excerpt_match(text, excerpt)
    directory = Path(root) / '.factory/terms'
    directory.mkdir(parents=True, exist_ok=True)
    identifier = outer.get('dataset_id') or inner.get('dataset_id') or 'source'
    name = re.sub(r'[^a-z0-9._-]+', '-', str(identifier)).strip('-')[:80]
    path = directory / (name + '.snapshot')
    path.write_bytes(raw)
    return {'ok': True, 'url': url, 'path': str(path.relative_to(root)),
            'sha256': hashlib.sha256(raw).hexdigest(), 'match': match,
            'excerpt': excerpt[:2000]}
