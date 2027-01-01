"""One fixed private comparison. Use the same admission, ledger and cleanup for both arms."""
from datetime import datetime
from functools import lru_cache
import random
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace

from . import engine
from .common import FactoryError, read_json, write_json
from .pipeline import advance, controller_lock, enabled
from .state import Store, STAGES
from .worker_budget import completed_charge

OLD = '38f650fcbb9415b59aceb13dd3973f328a91b702'
NEW = '5e2de189072acbbff2c90531af9b1e1a39abc105'
SOURCES = (
    'Cambridge MA Commonwealth Connect service requests https://data.cambridgema.gov/Public-Works/Commonwealth-Connect-Service-Requests/2z9k-mv9g',
    'Vancouver issued building permits https://opendata.vancouver.ca/explore/assets/issued-building-permits/explore/',
    'San Francisco Fire Incidents https://data.sfgov.org/Public-Safety/Fire-Incidents/wr8u-xric',
    'Austin Code Complaint Cases https://data.austintexas.gov/Public-Safety/Austin-Code-Complaint-Cases/6wtj-zbtb',
    'Boston 311 service requests https://data.boston.gov/dataset/311-service-requests',
)
ROOT = Path(__file__).resolve().parents[1]
PLAN = 'paired-20270101.json'


@lru_cache(None)
def pinned(commit, path):
    return subprocess.check_output(['git', 'show', commit + ':' + path], cwd=ROOT)


def module(commit, name):
    path = 'factory/' + name + '.py'
    mod = ModuleType('factory.' + name)
    mod.__file__, mod.__package__ = str(ROOT / path), 'factory'
    exec(compile(pinned(commit, path), mod.__file__, 'exec'), mod.__dict__)
    return mod


def driver(root, policy, trial):
    # Load only the pinned research/build code. Never roll back the host or copy its ledger.
    commit = trial['commit']
    if commit not in (OLD, NEW):
        raise FactoryError('Unrecognized trial commit')
    if commit == OLD:
        sys.modules['factory.feasibility'] = module(OLD, 'feasibility')
    arm = module(commit, 'engine')
    arm.construction = module(commit, 'construction')
    arm.task_prompts = module(commit, 'task_prompts')

    def copyfile(src, dst):
        if src.parent == root / 'workers':
            return dst.write_bytes(pinned(commit, 'workers/' + src.name))
        return shutil.copyfile(src, dst)

    arm.construction.shutil = SimpleNamespace(copyfile=copyfile)
    # Both original arms used the discovery snapshot added before simplification.
    capture = module(NEW, 'terms_capture')
    arm.terms_capture = SimpleNamespace(capture=lambda base, source: capture.capture(
        base, dict(source, dataset_id=trial['id'])))
    discovery = arm.task_prompts.discovery
    arm.task_prompts.discovery = lambda context: (
        'Use only the following source. Choose a prediction task independently. '
        'If unsuitable, defer without substituting another source.\n' + SOURCES[trial['index']] +
        '\n' + discovery(context))

    class Private(arm.Driver):
        def publish(self, candidate, attempt, data, save):
            if not attempt['id'].startswith('pv-'):
                raise FactoryError('Expected private attempt')
            return engine.Driver.publish(self, candidate, attempt, data, save)

        def execute(self, candidate, attempt, save):
            outcome = super().execute(candidate, attempt, save)
            if outcome['status'] == 'retry' and attempt['ordinal'] >= 3:
                return dict(outcome, status='defer')
            if outcome['status'] == 'repair':
                builds = sum(a['stage'] == 'build' for a in Store(root, private=True).attempts(candidate['id']))
                if builds >= 3:
                    return dict(outcome, status='defer')
            return outcome

    return Private(root, policy)


def plan(root):
    path = root / '.factory' / PLAN
    if not path.exists():
        rng = random.SystemRandom()
        first = [OLD, NEW, OLD, NEW, rng.choice([OLD, NEW])]
        rng.shuffle(first)
        rows = [dict(index=i, commit=c, id='pair-' + format(rng.getrandbits(64), '016x'))
                for i, start in enumerate(first) for c in (start, NEW if start == OLD else OLD)]
        write_json(path, rows)
    rows = read_json(path)
    if (sorted((t['index'], t['commit']) for t in rows) !=
            sorted((i, c) for i in range(len(SOURCES)) for c in (OLD, NEW))
            or len({t['id'] for t in rows}) != 10):
        raise FactoryError('Invalid trial allocation')
    return rows


def run(root):
    with controller_lock(root) as acquired:
        if not acquired:
            return {'status': 'busy'}
        if not enabled(root) or read_json(root / 'config/local.json')['max_workers'] != 1:
            raise FactoryError('Requires the configured single-worker controller')
        store = Store(root, private=True)
        policy = read_json(root / 'config/pipeline.json')
        for index, trial in enumerate(plan(root)):
            arm = driver(root, policy, trial)
            row = store.add(trial['id'], {'focus': SOURCES[trial['index']]})
            if row['data']['focus'] != SOURCES[trial['index']]:
                raise FactoryError('Source changed')
            while row['stage'] in STAGES:
                delay = row['next_run'] - time.time()
                if delay > 120:
                    return {'status': 'waiting', 'next_run': row['next_run'], 'completed': index}
                if delay > 0:
                    time.sleep(delay)
                result = advance(store, arm, row, 3, 3)
                row = store.get(trial['id'])
                print(f"case {index+1}/10 {row['stage']} {result['status']}", flush=True)
        return {'status': 'complete', 'completed': 10}


def report(root, reveal=False):
    store = Store(root, private=True)
    records = []
    for trial in sorted(read_json(root / '.factory' / PLAN), key=lambda t: t['id']):
        key = trial['id']
        row = store.get(key)
        if not row or row['stage'] in STAGES:
            raise FactoryError('Trial incomplete')
        data = row['data']
        if not reveal:
            if row['stage'] == 'staged':
                q = data['construction']['quality']
                evidence = data['evidence']
                meta = read_json(root / '.factory' / data['job']['id'] / 'output/extract/meta.json')
                inputs = evidence['evaluation.json'].get('runner_input_columns',
                    [k for k in meta['columns'] if k not in [meta['target'], *meta['id_columns']]])
                records.append(dict(case=key, inputs=inputs, source=SOURCES[trial['index']], task=data['source']['task'],
                                    contract=q['evaluation_contract'], features=q['features'],
                                    carry=q.get('carry_columns', []), limitations=data['review'].get('limitations'),
                                    notes=data['construction'].get('construction_notes'),
                                    metrics={k:v for k,v in evidence['evaluation.json']['metrics'].items()
                                             if k in ('full_model', 'majority_prior')}))
            continue
        attempts = store.attempts(key)
        seconds = tokens = calls = missing = builds = jobs = 0
        cost = 0.
        for a in attempts:
            builds += a['stage'] == 'build'
            for suffix in ('', '-access'):
                folder = root / '.factory/model-tasks' / (a['id'] + suffix)
                if (folder / 'usage.json').exists():
                    for task in read_json(folder / 'usage.json')['tasks']:
                        tokens += (task['input_tokens'] or 0) + (task['output_tokens'] or 0)
                        calls += task['calls'] or 0
                elif (folder / 'attempt.json').exists():
                    missing += 1
            path = root / 'jobs' / (a['id'] + '.json')
            if path.exists():
                job = read_json(path)
                jobs += 1
                lifetime = (datetime.fromisoformat(job['deleted_at']) -
                            datetime.fromisoformat(job['created_at'])).total_seconds()
                seconds += lifetime
                charge = completed_charge(job, 'provider_hourly_eur')
                if charge is None:
                    raise FactoryError('Unsettled worker charge')
                cost += float(charge)
        records.append(dict(case=key, source=trial['index']+1, arm=trial['commit'][:7], stage=row['stage'],
                            reason=row['reason'][:160], attempts=len(attempts), builds=builds, workers=jobs,
                            tokens=tokens, calls=calls, usage_missing=missing, worker_seconds=round(seconds),
                            estimated_eur=round(cost, 4), elapsed=round(row['updated']-row['created']),
                            receipt=data.get('private_receipt')))
    return records
