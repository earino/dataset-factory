"""Bounded, read-only probe of a source URL to capture the observed header line.

The builder is write-only and cannot read the source. A small coordinator-side
probe (at most 64 KiB, HTTPS, public hosts only, no credentials) gives the
construction prompt the real column names instead of guessed ones. The probe is
advisory evidence: worker qualification and semantic review still decide.
"""
import ipaddress
import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit

MAX_BYTES = 65536
TIMEOUT_SECONDS = 12


def _public_host(host):
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True


def probe_source(source):
    """Return {'url','status','content_type','kind','header'} or None.

    Never raises; an unavailable or opaque source simply omits the probe.
    """
    urls = ((source or {}).get('source') or {}).get('urls') or []
    for url in urls[:2]:
        try:
            parsed = urlsplit(url)
            if parsed.scheme != 'https' or not parsed.hostname or not _public_host(parsed.hostname):
                continue
            request = urllib.request.Request(
                url, headers={'Range': f'bytes=0-{MAX_BYTES - 1}',
                              'User-Agent': 'dataset-factory-header-probe/1'})
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                data = response.read(MAX_BYTES)
                content_type = response.headers.get('Content-Type', '') or ''
                status = getattr(response, 'status', None)
            if data[:2] in (b'PK', b'\x1f\x8b'):
                return {'url': url, 'status': status, 'content_type': content_type,
                        'kind': 'archive', 'header': None}
            text = data.decode('utf-8', errors='replace').lstrip('\ufeff')
            first = text.splitlines()[0].strip() if text else ''
            if not first or first.startswith('<') or len(first) > 4096 or ',' not in first:
                return {'url': url, 'status': status, 'content_type': content_type,
                        'kind': 'not-tabular' if first else 'empty', 'header': None}
            return {'url': url, 'status': status, 'content_type': content_type,
                    'kind': 'text', 'header': first[:2000]}
        except (urllib.error.URLError, OSError, ValueError, UnicodeError):
            continue
    return None
