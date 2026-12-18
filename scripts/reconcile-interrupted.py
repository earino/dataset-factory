#!/usr/bin/env python3
"""Close model attempts whose process died before recording a result.

Attempts left 'running' by a killed tick block their candidates forever. This
operator action closes them as deferred, with an explicit interrupted reason,
while leaving any attempt that still has a live worker untouched.
"""
import argparse
import datetime
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATABASE = ROOT / '.factory/pipeline.sqlite3'
MIN_AGE_HOURS = 2


def inflight(attempt_id):
    path = ROOT / 'jobs' / (attempt_id + '.json')
    if not path.exists():
        return False
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return True
    return str(record.get('status')) not in ('completed', 'deleted', 'failed', 'lost', 'expired')


def live_jobs():
    try:
        from factory.cloud import Cloud
        servers = Cloud().list_resources('servers', 'earino-dataset-factory')
        return {s.get('labels', {}).get('job') for s in servers if s.get('status') == 'running'}
    except Exception:
        return set()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    now = datetime.datetime.now(datetime.timezone.utc)
    cutoff = (now - datetime.timedelta(hours=MIN_AGE_HOURS)).timestamp()
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    running = connection.execute(
        "SELECT id, candidate, stage, started FROM attempts WHERE status='running' ORDER BY started").fetchall()
    live = live_jobs()
    receipt = {'at': now.isoformat().replace('+00:00', 'Z'), 'live_jobs': sorted(j for j in live if j),
               'closed': [], 'skipped_live': []}
    for row in running:
        if row['started'] >= cutoff:
            continue
        if row['id'] in live or inflight(row['id']):
            receipt['skipped_live'].append({'attempt': row['id'], 'reason': 'live worker'})
            continue
        receipt['closed'].append({'attempt': row['id'], 'candidate': row['candidate'],
                                  'stage': row['stage'],
                                  'age_hours': round((now.timestamp() - row['started']) / 3600, 1)})
        if not args.dry_run:
            connection.execute(
                "UPDATE attempts SET status='defer', finished=?, result=? WHERE id=? AND status='running'",
                (now.timestamp(), json.dumps({'status': 'defer',
                                              'reason': 'Interrupted: no result recorded (process ended)'}),
                 row['id']))
            connection.execute(
                'UPDATE candidates SET stage=?, updated=?, next_run=0, reason=? WHERE id=?',
                ('deferred', now.timestamp(),
                 'Interrupted: no result recorded (process ended)', row['candidate']))
    if not args.dry_run:
        connection.commit()
    print(json.dumps(receipt, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
