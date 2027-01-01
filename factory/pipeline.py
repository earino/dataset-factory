"""One deterministic scheduler tick. No model decides transitions or closeout."""
from contextlib import contextmanager
import fcntl
import json
import os
import time
from pathlib import Path

from .common import FactoryError, read_json
from .state import Store


def enabled(root):
    from .common import read_json
    root = Path(root)
    local = root / 'config/local.json'
    if local.is_file() and read_json(local).get('pipeline_enabled') is True:
        return True
    policy = root / 'config/pipeline.json'
    return policy.is_file() and read_json(policy).get('enabled') is True


@contextmanager
def controller_lock(root):
    folder = Path(root) / '.factory'
    if folder.is_symlink():
        raise FactoryError('Operational directory must not be a symlink')
    folder.mkdir(exist_ok=True)
    fd = os.open(folder / 'pipeline.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def recover_interrupted(store, minutes=30, now=None):
    """Close attempts whose process died, so one crash cannot block the queue."""
    stamp = time.time() if now is None else now
    cutoff = stamp - minutes * 60
    closed = 0
    with store.connect() as db:
        rows = db.execute("SELECT id, candidate FROM attempts WHERE status='running' AND started < ?",
                          (cutoff,)).fetchall()
        for row in rows:
            db.execute("UPDATE attempts SET status='defer', finished=?, result=? "
                       "WHERE id=? AND status='running'",
                       (stamp, json.dumps({'status': 'defer',
                                           'reason': 'Interrupted: no result recorded (process ended)'}),
                        row['id']))
            db.execute("UPDATE candidates SET stage='deferred', updated=?, next_run=0, reason=? WHERE id=?",
                       (stamp, 'Interrupted: no result recorded (process ended)', row['candidate']))
            closed += 1
    return closed


def tick(root, driver, *, max_attempts=3, prepare=None, gate=None, max_pending=None):
    with controller_lock(root) as acquired:
        if not acquired:
            return {'status': 'busy'}
        if prepare is not None:
            prepare()
        if gate is not None:
            allowed, reason = gate()
            if not allowed:
                # Do not park one candidate per minute while the budget is held.
                return {'status': 'waiting', 'reason': reason}
        store = Store(root)
        recover_interrupted(store, 30)
        candidates = store.eligible(limit=1, max_pending=max_pending)
        if not candidates:
            return {'status': 'idle'}
        policy_path = Path(root) / 'config/pipeline.json'
        stage_cap = int(read_json(policy_path).get('max_stage_attempts', 8)) if policy_path.is_file() else 8
        return advance(store, driver, candidates[0], max_attempts, stage_cap)


def advance(store, driver, candidate, max_attempts, stage_cap):
    """Run one operation under the controller lock, with durable checkpoints."""
    attempt = store.begin(candidate['id'])
    # Drivers checkpoint stable operation identities through save before calls.
    # An unhandled crash leaves this attempt running; the next tick resumes it.
    outcome = driver.execute(candidate, attempt, lambda data: store.save(attempt['id'], data))
    current = store.finish(attempt['id'], outcome, max_attempts=max_attempts,
                           max_stage_attempts=stage_cap)
    return {'status': outcome['status'], 'candidate': current['id'],
            'stage': current['stage'], 'attempt': attempt['id'], 'reason': current['reason']}
