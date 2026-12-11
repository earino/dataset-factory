#!/usr/bin/env python3
"""Re-arm deferred build candidates whose attempts were exhausted by old limits.

This is an operator action, not a tick behaviour: it keeps every attempt and the
original reason, records a revival boundary, and lets the per-stage cap start a
fresh window. Selection is deterministic and bounded.
"""
import argparse
import datetime
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATABASE = ROOT / '.factory/pipeline.sqlite3'


def select(connection, limit):
    rows = connection.execute(
        "SELECT id, reason, data FROM candidates WHERE stage='deferred' ORDER BY updated, id").fetchall()
    chosen = []
    for row in rows:
        try:
            data = json.loads(row['data'])
        except (TypeError, ValueError):
            continue
        if not data.get('construction') or not data.get('source'):
            continue
        if not (row['reason'] or '').startswith('Attempt limit reached'):
            continue
        chosen.append((row['id'], row['reason'], data))
        if len(chosen) >= limit:
            break
    return chosen


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit', type=int, default=10)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    iso = stamp.isoformat().replace('+00:00', 'Z')
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    chosen = select(connection, args.limit)
    receipt = {'revived_at': iso, 'limit': args.limit, 'selected': []}
    for candidate_id, reason, data in chosen:
        receipt['selected'].append({'candidate': candidate_id, 'prior_stage': 'deferred',
                                    'prior_reason': reason})
        if args.dry_run:
            continue
        data['revived_at'] = iso
        data['revival_reason'] = reason
        connection.execute(
            'UPDATE candidates SET stage=?, reason=?, next_run=0, data=? WHERE id=?',
            ('build', 'Revived from transient deferral: ' + (reason or '')[:180],
             json.dumps(data, sort_keys=True), candidate_id))
    if not args.dry_run:
        connection.commit()
    print(json.dumps(receipt, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
