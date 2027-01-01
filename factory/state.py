"""Small transactional operational store; research/code remain in Git."""
from contextlib import contextmanager
import datetime
import json
from pathlib import Path
import sqlite3
import time

from .common import FactoryError, identifier

STAGES = ('discover', 'build', 'evaluate', 'publish')
NEXT = dict(zip(STAGES, (*STAGES[1:], 'published')))
REVIEW_CONTRACT_FAILURE = 'Review claims acceptance but retains unresolved findings'


def encoded(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':'))


def record_semantic_repair(data, review, attempt_id):
    history = data.setdefault('semantic_repairs', [])
    if not any(item['attempt'] == attempt_id for item in history):
        history.append({'attempt': attempt_id, 'review': review, 'job': data.get('job'),
                        'artifact_version': data.get('evidence', {}).get('MANIFEST.json', {}).get('artifact_version')})
    data['pending_semantic_review'] = review
    data['failure'] = {'stage': 'semantic_review', 'attempt': attempt_id, 'review': review}


class Store:
    def __init__(self, root, *, private=False):
        self.root = Path(root).resolve()
        folder = self.root / '.factory'
        if folder.is_symlink():
            raise FactoryError('Operational directory must not be a symlink')
        folder.mkdir(exist_ok=True)
        self.private = private
        self.path = folder / ('private.sqlite3' if private else 'pipeline.sqlite3')
        if self.path.is_symlink():
            raise FactoryError('Operational database must not be a symlink')
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS candidates (
                    id TEXT PRIMARY KEY, stage TEXT NOT NULL, data TEXT NOT NULL,
                    created REAL NOT NULL, updated REAL NOT NULL,
                    next_run REAL NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS attempts (
                    id TEXT PRIMARY KEY, candidate TEXT NOT NULL REFERENCES candidates(id),
                    stage TEXT NOT NULL, ordinal INTEGER NOT NULL, status TEXT NOT NULL,
                    started REAL NOT NULL, finished REAL, result TEXT NOT NULL DEFAULT '{}',
                    UNIQUE(candidate, stage, ordinal));
                CREATE UNIQUE INDEX IF NOT EXISTS one_running_attempt
                    ON attempts(candidate) WHERE status = 'running';
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def candidate(row):
        return {**dict(row), 'data': json.loads(row['data'])} if row else None

    def add(self, candidate_id, data):
        identifier(candidate_id)
        stamp = time.time()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            prior = db.execute('SELECT * FROM candidates WHERE id=?', (candidate_id,)).fetchone()
            if prior:
                # An add retry cannot overwrite a progressed candidate.
                return self.candidate(prior)
            db.execute('INSERT INTO candidates(id,stage,data,created,updated) VALUES(?,?,?,?,?)',
                       (candidate_id, 'discover', encoded(data), stamp, stamp))
        return self.get(candidate_id)

    def get(self, candidate_id):
        with self.connect() as db:
            return self.candidate(db.execute('SELECT * FROM candidates WHERE id=?', (candidate_id,)).fetchone())

    def listing(self):
        with self.connect() as db:
            return [self.candidate(row) for row in db.execute('SELECT * FROM candidates ORDER BY created,id')]

    def selected_sources(self, exclude):
        """Read discovery context without decoding every historical build."""
        with self.connect() as db:
            return dict(db.execute("""SELECT json_extract(data,'$.source.dataset_id') AS dataset,
                                      json_extract(data,'$.source.title') FROM candidates
                                      WHERE id != ? AND dataset IS NOT NULL ORDER BY created,id""", (exclude,)))

    def resume_admitted_tasks(self, admitted):
        """Recheck a pre-call admission wait without changing its attempt or stage."""
        with self.connect() as db:
            waiting = []
            for row in db.execute("""SELECT c.id,a.id AS attempt,a.result FROM candidates c
                    JOIN attempts a ON a.candidate=c.id AND a.stage=c.stage
                    WHERE a.status IN ('running','waiting') AND c.next_run>?""", (time.time(),)):
                folder = self.root / '.factory/model-tasks' / identifier(row['attempt'])
                # ModelTasks creates this directory before admission, and writes
                # attempt.json before calling the model. Never replay paid work.
                if (json.loads(row['result']).get('status') == 'waiting' and any(
                        phase.is_dir() and not any((phase / name).exists() for name in
                            ('attempt.json', 'prompt.txt', 'response.json', 'response.txt'))
                        for phase in (folder, folder.with_name(folder.name + '-access')))):
                    waiting.append(row['id'])
            try:
                ready = bool(waiting) and admitted()
            except (RuntimeError, OSError, ValueError):
                # Unavailable admission cannot wake model work or prevent
                # already-running workers from being reconciled this tick.
                ready = False
            if ready:
                db.executemany('UPDATE candidates SET next_run=0 WHERE id=?', [(key,) for key in waiting])
                return waiting
        return []

    def eligible(self, now=None, *, limit=-1, max_pending=None):
        now = time.time() if now is None else now
        # Always resume existing attempts. Admit new discovery only when there
        # is room downstream, even if a large queue predates this policy.
        with self.connect() as db:
            rows = db.execute('''SELECT c.* FROM candidates c
                LEFT JOIN attempts a ON a.candidate=c.id AND a.status IN ('running','waiting')
                LEFT JOIN (SELECT candidate, COUNT(*) AS n FROM attempts WHERE stage='build' GROUP BY candidate) b
                    ON b.candidate=c.id
                WHERE c.stage IN ('discover','build','evaluate','publish') AND c.next_run<=?
                  AND (c.stage!='discover' OR a.id IS NOT NULL OR ? IS NULL OR
                       (SELECT count(*) FROM candidates WHERE stage IN ('build','evaluate','publish')) < ?)
                ORDER BY CASE WHEN a.status='running' THEN 0 WHEN a.status='waiting' THEN 1 ELSE 2 END,
                    CASE c.stage WHEN 'publish' THEN 0 WHEN 'evaluate' THEN 1
                         WHEN 'build' THEN 2 ELSE 3 END,
                    CASE WHEN c.stage='build' THEN -COALESCE(b.n,0) ELSE 0 END,
                    c.next_run, c.updated, c.id LIMIT ?''', (now, max_pending, max_pending, limit))
            return [self.candidate(row) for row in rows]

    def begin(self, candidate_id):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            candidate = db.execute('SELECT * FROM candidates WHERE id=?', (candidate_id,)).fetchone()
            if not candidate or candidate['stage'] not in STAGES:
                raise FactoryError('Candidate is not actionable')
            prior = db.execute("SELECT * FROM attempts WHERE candidate=? AND status IN ('running','waiting')",
                               (candidate_id,)).fetchone()
            if prior:
                if prior['stage'] != candidate['stage']:
                    raise FactoryError('Attempt and candidate stages disagree')
                if prior['status'] == 'waiting':
                    # Resume the same attempt identity; it was parked on a budget
                    # hold, not left behind by a dead process.
                    db.execute("UPDATE attempts SET status='running', started=? WHERE id=?", (time.time(), prior['id']))
                    return dict(db.execute('SELECT * FROM attempts WHERE id=?', (prior['id'],)).fetchone())
                return dict(prior)
            ordinal = db.execute('SELECT COUNT(*) FROM attempts WHERE candidate=? AND stage=?',
                                 (candidate_id, candidate['stage'])).fetchone()[0] + 1
            # Job identifiers use this stable attempt identity, including after a restart.
            import hashlib
            prefix = hashlib.sha256(candidate_id.encode()).hexdigest()[:12]
            namespace = 'pv' if self.private else 'rw'
            attempt_id = f'{namespace}-{prefix}-{candidate["stage"]}-{ordinal}'
            db.execute('INSERT INTO attempts(id,candidate,stage,ordinal,status,started) VALUES(?,?,?,?,?,?)',
                       (attempt_id, candidate_id, candidate['stage'], ordinal, 'running', time.time()))
            return dict(db.execute('SELECT * FROM attempts WHERE id=?', (attempt_id,)).fetchone())

    def save(self, attempt_id, data):
        """Checkpoint operation identities before any external side effect."""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            attempt = db.execute('SELECT * FROM attempts WHERE id=?', (attempt_id,)).fetchone()
            if not attempt or attempt['status'] != 'running':
                raise FactoryError('Attempt is not running')
            db.execute('UPDATE candidates SET data=?,updated=? WHERE id=?',
                       (encoded(data), time.time(), attempt['candidate']))

    def finish(self, attempt_id, outcome, *, max_attempts=3, max_stage_attempts=8, now=None):
        stamp = time.time() if now is None else now
        status = outcome['status']
        if status not in ('done', 'waiting', 'retry', 'reject', 'defer', 'repair'):
            raise FactoryError('Unknown operation outcome')
        scope = outcome.get('retry_scope', 'task')
        if scope not in ('task', 'worker'):
            raise FactoryError('Unknown retry scope')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            attempt = db.execute('SELECT * FROM attempts WHERE id=?', (attempt_id,)).fetchone()
            if not attempt or attempt['status'] != 'running':
                raise FactoryError('Cannot finish an inactive attempt')
            stage = attempt['stage']
            if status == 'repair' and stage != 'evaluate':
                raise FactoryError('Only semantic evaluation can request reconstruction')
            if status == 'retry':
                # Count failures only on retry, never when polling or completing work.
                failures = total = 1
                revived = db.execute("SELECT json_extract(data,'$.revived_at') FROM candidates WHERE id=?",
                                     (attempt['candidate'],)).fetchone()[0]
                try:
                    since = datetime.datetime.fromisoformat(str(revived).replace('Z', '+00:00')).timestamp()
                except ValueError:
                    since = 0
                for row in db.execute("SELECT status,started,result FROM attempts WHERE candidate=? AND stage=? "
                                      "AND status IN ('retry','reject')", (attempt['candidate'], stage)):
                    result = json.loads(row['result'])
                    if row['status'] == 'retry':
                        failures += result.get('retry_scope', 'task') == scope
                        total += row['started'] >= since
                    elif stage == 'evaluate' and scope == 'task' and result.get('reason') == REVIEW_CONTRACT_FAILURE:
                        failures += 1
            if status == 'done':
                stage = 'staged' if self.private and stage == 'publish' else NEXT[stage]
            elif status == 'reject':
                stage = 'rejected'
            elif status == 'defer' or (status == 'retry' and
                                       (failures >= max_attempts or total >= max_stage_attempts)):
                stage = 'deferred'
            elif status == 'repair':
                repairs = 1 + db.execute("SELECT COUNT(*) FROM attempts WHERE candidate=? AND stage='evaluate' "
                                        "AND status IN ('repair','reject')", (attempt['candidate'],)).fetchone()[0]
                stage = 'deferred' if repairs >= max_attempts else 'build'
            reason = outcome.get('reason', '')
            if stage == 'deferred' and status == 'retry':
                limit = ('Stage attempt limit reached (%d)' % total
                         if total >= max_stage_attempts else 'Attempt limit reached')
                reason = limit + ': ' + reason
            elif stage == 'deferred' and status == 'repair':
                reason = 'Semantic repair limit reached: ' + reason
            delay = max(0, float(outcome.get('delay', 30 if status == 'waiting' else 60)))
            db.execute('UPDATE candidates SET stage=?,updated=?,next_run=?,reason=? WHERE id=?',
                       (stage, stamp, stamp + delay if status in ('waiting', 'retry') else 0,
                        reason, attempt['candidate']))
            db.execute('UPDATE attempts SET status=?,finished=?,result=? WHERE id=?',
                       ('waiting' if status == 'waiting' else status,
                        None if status == 'waiting' else stamp, encoded(outcome), attempt_id))
        return self.get(attempt['candidate'])

    def attempts(self, candidate_id=None):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM attempts' + (' WHERE candidate=?' if candidate_id else '')
                              + ' ORDER BY started,id', (candidate_id,) if candidate_id else ())
            return [{**dict(row), 'result': json.loads(row['result'])} for row in rows]
