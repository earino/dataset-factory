#!/usr/bin/env python3
"""Correct the waiting-state confusion and requeue candidates deferred by it.

Budget holds were stored as attempts with status 'running', which looked like
crashed processes. A recovery pass therefore deferred those candidates as
"interrupted". This marks genuine holds as 'waiting' and returns the wrongly
deferred candidates to their stage, keeping every attempt and reason.
"""
import argparse
import datetime
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATABASE = ROOT / '.factory/pipeline.sqlite3'
INTERRUPTED = 'Interrupted: no result recorded (process ended)'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    now = datetime.datetime.now(datetime.timezone.utc)
    iso = now.isoformat().replace('+00:00', 'Z')
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    receipt = {'at': iso, 'marked_waiting': [], 'revived': [], 'skipped': []}

    for row in connection.execute("SELECT id, result FROM attempts WHERE status='running'").fetchall():
        try:
            result = json.loads(row['result'] or '{}')
        except ValueError:
            continue
        if result.get('status') == 'waiting':
            receipt['marked_waiting'].append(row['id'])
            if not args.dry_run:
                connection.execute("UPDATE attempts SET status='waiting' WHERE id=?", (row['id'],))

    candidates = connection.execute(
        "SELECT id, stage, reason, data FROM candidates WHERE stage='deferred' AND reason LIKE 'Interrupted:%'"
    ).fetchall()
    for candidate in candidates:
        attempt = connection.execute(
            "SELECT id, stage, result FROM attempts WHERE candidate=? ORDER BY started DESC LIMIT 1",
            (candidate['id'],)).fetchone()
        if attempt is None:
            receipt['skipped'].append({'candidate': candidate['id'], 'why': 'no attempt'})
            continue
        try:
            result = json.loads(attempt['result'] or '{}')
        except ValueError:
            result = {}
        if not str(result.get('reason') or '').startswith('Interrupted'):
            receipt['skipped'].append({'candidate': candidate['id'], 'why': 'not an interrupted attempt'})
            continue
        data = json.loads(candidate['data'])
        data['revived_at'] = iso
        data['revival_reason'] = candidate['reason']
        receipt['revived'].append({'candidate': candidate['id'], 'stage': attempt['stage'],
                                   'attempt': attempt['id']})
        if args.dry_run:
            continue
        connection.execute('UPDATE candidates SET stage=?, next_run=0, updated=?, reason=?, data=? WHERE id=?',
                           (attempt['stage'], now.timestamp(), 'Revived: budget hold, not an interruption',
                            json.dumps(data, sort_keys=True), candidate['id']))
        connection.execute("UPDATE attempts SET status='waiting', finished=NULL, result=? WHERE id=?",
                           (json.dumps({'status': 'waiting', 'reason': 'Budget hold (requeued)'}),
                            attempt['id']))
    if not args.dry_run:
        connection.commit()
    print(json.dumps(receipt, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
