"""One discovery decision from the publisher's dataset record. No quote matching."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
import urllib.request

from .header_probe import _public_host

# The identifiers select a reviewed grant for both raw data and derivatives.
# Always preserve supplied credit, designation, citation and a notice of changes.
REGISTRY = {
    'PDDL-1.0': ('https://opendatacommons.org/licenses/pddl/1-0/', {
        'PDDL', 'odc-pddl', 'PDDL-1.0'}),
    'CC0-1.0': ('https://creativecommons.org/publicdomain/zero/1.0/', {
        'CC0-1.0', 'cc-zero', 'CC0_10'}),
    'CC-BY-4.0': ('https://creativecommons.org/licenses/by/4.0/', {
        'CC-BY-4.0', 'cc-by-4.0', 'CC_BY_40'}),
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url):
    if not _public_host(urlsplit(url).hostname):
        raise ValueError('Non-public catalog host')
    with urllib.request.build_opener(NoRedirect).open(url, timeout=20) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError('Oversized catalog record')
    return raw


def resolve(source, raw):
    """Match only dataset-level identifiers and the downloads they cover."""
    url = source['metadata_url']
    parsed = urlsplit(url)
    record = json.loads(raw)
    urls = source['urls']
    view = re.fullmatch(r'/api/views/([a-z0-9]{4}-[a-z0-9]{4})(?:\.json)?', parsed.path)
    if view and record.get('id') == view[1]:
        key = view[1]
        pattern = rf'/(?:resource/{key}\.(?:csv|json)|api/(?:v3/)?views/{key}/(?:rows\.csv|export\.csv))'
        if any(urlsplit(u).netloc != parsed.netloc or not re.fullmatch(pattern, urlsplit(u).path)
               for u in urls):
            raise ValueError('Unmatched view download')
        identifier = record.get('licenseId')
        licence = record.get('license') or {}
        title, link = licence.get('name'), licence.get('termsLink')
    elif parsed.path == '/api/3/action/package_show' and record.get('success') is True:
        record = record['result']
        if parsed.query not in ('id=' + record['name'], 'id=' + record['id']):
            raise ValueError('Unmatched package')
        resources = {r['url']: r for r in record['resources']}
        if any(u not in resources or resources[u].get('license_id') not in
               (None, '', record.get('license_id')) for u in urls):
            raise ValueError('Unmatched package resource')
        identifier = record.get('license_id')
        title, link = record.get('license_title'), record.get('license_url')
    else:
        raise ValueError('Unsupported catalog or mismatched dataset')
    if not identifier or identifier in ('notspecified', 'other-closed', 'other-nc'):
        return 'skip', 'No supported redistribution grant'
    for code, (terms, aliases) in REGISTRY.items():
        if identifier in aliases:
            break
    else:
        return 'review', 'Custom or ambiguous designation'
    links = {terms.rstrip('/')}
    if code == 'PDDL-1.0':
        links.update({'https://opendatacommons.org/licenses/pddl/1.0',
                      'https://www.opendefinition.org/licenses/odc-pddl'})
    if not title or not link or link.replace('http://', 'https://', 1).rstrip('/') not in links:
        return 'review', 'Missing or conflicting license link'
    credit = record.get('attribution') or source['attribution']
    if not isinstance(credit, str) or not credit.strip():
        return 'review', 'Missing attribution'
    return 'ready', dict(license=title, license_id=code, terms_url=terms,
                          attribution=credit, redistribution=True,
                          metadata_sha256=hashlib.sha256(raw).hexdigest())


def decide(root, source):
    url = source.get('metadata_url')
    if not url:
        return 'skip', 'No dataset license record'
    try:
        p = urlsplit(url)
        if (p.scheme != 'https' or not p.hostname or p.username is not None or p.fragment
                or p.netloc != urlsplit(source['documentation_url']).netloc
                or not (re.fullmatch(r'/api/views/[a-z0-9]{4}-[a-z0-9]{4}(?:\.json)?', p.path)
                        and not p.query or p.path == '/api/3/action/package_show'
                        and re.fullmatch(r'id=[\w.-]+', p.query))):
            return 'review', 'Unsupported publisher record'
        raw = fetch(url)
        verdict, result = resolve(source, raw)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return 'review', 'Could not verify dataset rights: ' + type(exc).__name__
    if verdict == 'ready':
        directory = Path(root) / '.factory/terms'
        directory.mkdir(parents=True, exist_ok=True)
        source.update(result)
        source.pop('terms_excerpt', None)
        source.pop('approval', None)
        source['approval'] = fingerprint(source)
        (directory / source['approval']).write_bytes(raw)
    return verdict, 'Verified dataset license' if verdict == 'ready' else result


def fingerprint(source):
    fields = {k: v for k, v in source.items() if k != 'approval'}
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def verified(root, source):
    """Match the entire approved record and stored bytes without redoing research."""
    digest = fingerprint(source)
    if source.get('approval') != digest:
        return False
    try:
        raw = (Path(root) / '.factory/terms' / digest).read_bytes()
    except OSError:
        return False
    return hashlib.sha256(raw).hexdigest() == source.get('metadata_sha256')
