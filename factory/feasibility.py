"""Decide at discovery whether a source can support a usable prediction task.

`splits.enough_clustered_positives` and the leakage checks were failing at the
most expensive stage: after a worker had built the dataset. The dominant cause
is the source itself — too few positives, or positives that are not clustered
by an entity. Screen the source from a bounded sample before admitting it to
build, and defer infeasible sources with the measured reason.
"""
import csv
import io
import re
import urllib.request
import zipfile
from urllib.parse import urlsplit

from .header_probe import _public_host

SAMPLE_BYTES = 8 * 1024 * 1024
MAX_FULL_BYTES = 64 * 1024 * 1024
TIMEOUT_SECONDS = 30
USER_AGENT = 'dataset-factory-feasibility/1'
MIN_ROWS = 200
MIN_POSITIVES = 20
MIN_CLUSTERED = 5


def tabular_url(urls):
    for url in urls or []:
        path = urlsplit(url).path.lower()
        if path.endswith(('.csv', '.tsv', '.txt', '.zip')):
            return url
    return None


def fetch(url, range_header=None):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or not _public_host(parsed.hostname):
        raise ValueError('source URL is not public HTTPS')
    headers = {'User-Agent': USER_AGENT}
    if range_header:
        headers['Range'] = range_header
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read(MAX_FULL_BYTES + 1), response.headers.get('Content-Range') or ''


def total_size(content_range):
    match = re.search(r'/(\d+)$', content_range or '')
    return int(match.group(1)) if match else None


def rows_from_text(text, delimiter=','):
    reader = csv.reader(io.StringIO(text, newline=''), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration:
        return [], []
    return header, [row for row in reader if row]


def sample_rows(url):
    data, content_range = fetch(url, 'bytes=0-%d' % (SAMPLE_BYTES - 1))
    total = total_size(content_range)
    if len(data) > MAX_FULL_BYTES:
        return None, None, 'source exceeds the sampling budget'
    if total and total <= MAX_FULL_BYTES:
        full, _ = fetch(url)
        data = full
    if data[:2] == b'PK':
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = [m for m in archive.infolist()
                           if m.filename.lower().endswith(('.csv', '.tsv', '.txt')) and not m.is_dir()]
                if not members:
                    return None, None, 'archive has no tabular member'
                member = min(members, key=lambda m: m.file_size)
                with archive.open(member) as handle:
                    text = handle.read(MAX_FULL_BYTES).decode('utf-8', errors='replace')
        except (zipfile.BadZipFile, OSError):
            return None, None, 'archive could not be read'
    else:
        text = data.decode('utf-8', errors='replace')
        if total and total > MAX_FULL_BYTES:
            tail, _ = fetch(url, 'bytes=-%d' % SAMPLE_BYTES)
            tail_text = tail.decode('utf-8', errors='replace')
            text = text + '\n' + tail_text.split('\n', 1)[-1]
    delimiter = '\t' if url.lower().split('?')[0].endswith('.tsv') else ','
    header, rows = rows_from_text(text, delimiter)
    return header, rows, None


def _value(row, header, name):
    try:
        return row[header.index(name)]
    except (ValueError, IndexError):
        return None


def _day(value):
    match = re.match(r'(\d{4})-(\d{2})-(\d{2})', (value or '').strip())
    if not match:
        return None
    import datetime
    try:
        return datetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def assess(source):
    """Return {'status': ok|infeasible|unverified, ...} for a discovery response."""
    outer = source if isinstance(source, dict) else {}
    inner = outer.get('source')
    if not isinstance(inner, dict):
        inner = outer
    task = outer.get('task') or {}
    url = tabular_url(inner.get('urls'))
    if not url:
        return {'status': 'unverified', 'reason': 'no tabular download to sample'}
    target = task.get('target_column')
    event_key = task.get('event_key')
    time_column = task.get('time_column')
    positives = {str(v).strip().lower() for v in (task.get('positive_values') or []) if str(v).strip()}
    if not (target and event_key and time_column and positives):
        return {'status': 'unverified', 'reason': 'task does not declare target, key, time and positive values'}
    try:
        header, rows, error = sample_rows(url)
    except Exception as exc:
        return {'status': 'unverified', 'reason': 'sample failed: ' + type(exc).__name__}
    if error:
        return {'status': 'unverified', 'reason': error}
    if not header or target not in header:
        return {'status': 'infeasible', 'reason': 'declared target column is absent from the source',
                'columns': header[:40] if header else []}
    index = header.index(target)
    positive_rows = [row for row in rows if index < len(row) and row[index].strip().lower() in positives]
    keys = {}
    for row in positive_rows:
        key = _value(row, header, event_key)
        if key:
            keys[key] = keys.get(key, 0) + 1
    clustered = sum(1 for count in keys.values() if count >= 2)
    days = [d for d in (_day(_value(row, header, time_column)) for row in rows) if d]
    span = (max(days) - min(days)).days if days else None
    result = {'status': 'ok', 'sampled_rows': len(rows), 'positives': len(positive_rows),
              'positive_rate': round(len(positive_rows) / len(rows), 5) if rows else None,
              'entities_with_repeated_positives': clustered, 'time_span_days': span}
    if len(rows) < MIN_ROWS:
        return {**result, 'status': 'unverified', 'reason': 'sample too small to judge'}
    if len(positive_rows) < MIN_POSITIVES:
        return {**result, 'status': 'infeasible',
                'reason': 'sample has %d positives (minimum %d)' % (len(positive_rows), MIN_POSITIVES)}
    if clustered < MIN_CLUSTERED:
        return {**result, 'status': 'infeasible',
                'reason': 'positives are not clustered by %s (%d entities with 2+ positives)'
                          % (event_key, clustered)}
    return result
