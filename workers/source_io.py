"""Reproducible public source downloads, with bounded transport retries."""
import hashlib
import json
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_BYTES = 1024 * 1024 * 1024


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def fetch(url, cache, name):
    cache = Path(cache)
    if (urllib.parse.urlsplit(url).scheme != 'https' or not name
            or Path(name).name != name or name in ('.', '..', 'sources.json')):
        raise ValueError('Use an HTTPS source and a plain cache filename')
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / name
    lock = cache / 'sources.json'
    records = json.loads(lock.read_text()) if lock.exists() else {}
    if path.is_symlink():
        raise ValueError('Source cache symlink refused')
    if name in records:
        entry = records[name]
        if entry['url'] != url or not path.is_file() or sha(path) != entry['sha256']:
            raise ValueError('Cached source changed or filename reused')
        return path
    temporary = cache / (name + '.part')
    if temporary.is_symlink():
        raise ValueError('Source temporary path is a symlink')
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'DatasetFactory/1.0 (research; reproducible public data)'})
            with urllib.request.urlopen(request, timeout=45) as response, temporary.open('wb') as out:
                if urllib.parse.urlsplit(response.url).scheme != 'https':
                    raise ValueError('Source redirect downgraded HTTPS')
                total = 0
                for block in iter(lambda: response.read(1024 * 1024), b''):
                    total += len(block)
                    if total > MAX_BYTES:
                        raise ValueError('Source file exceeds 1 GiB bounded download')
                    out.write(block)
            if not total:
                raise ValueError('Source download is empty')
            temporary.replace(path)
            records[name] = {'url': url, 'bytes': total, 'sha256': sha(path),
                             'retrieved_at_unix': time.time(), 'transport_attempts': attempt + 1}
            pending = cache / 'sources.json.part'
            pending.write_text(json.dumps(records, indent=2) + '\n')
            pending.replace(lock)
            return path
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    raise
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)

