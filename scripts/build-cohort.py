"""Read-only rollout measurement. Capture the boundary between ticks before resuming."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def measure(db, after):
    # started changes when a waiting attempt resumes. Use insertion order and
    # retain pending rows in the fixed cohort to avoid selecting fast finishes.
    rows = db.execute("""SELECT ordinal,status FROM attempts
                         WHERE rowid > ? AND stage='build' ORDER BY rowid LIMIT 50""", (after,)).fetchall()
    counts = Counter(status for ordinal, status in rows if ordinal == 1)
    pending = sum(status in ('running', 'waiting') for _, status in rows)
    n = sum(counts.values())
    complete = len(rows) == 50 and not pending
    return dict(after=after, builds=len(rows), pending=pending, complete=complete,
                build_statuses=dict(Counter(status for _, status in rows)),
                first_attempts=n, first_statuses=dict(counts), first_done=counts['done'],
                first_success_rate=counts['done'] / n if n and complete else None)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--after', type=int, help='Boundary rowid. Omit to read the current boundary.')
    args = parser.parse_args()
    path = Path('.factory/pipeline.sqlite3').resolve()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        if args.after is None:
            print(json.dumps({'after': db.execute('SELECT coalesce(max(rowid),0) FROM attempts').fetchone()[0]}))
        else:
            print(json.dumps(measure(db, args.after)))
