#!/usr/bin/env python3
"""Turn-cap measurement experiment.

Runs N discovery sessions with a non-binding turn/time cap (from config/pipeline.json:
research_turns=40, task_seconds=1200) and records, per session: assistant turns, tool
calls, wall time, tokens, exit code, verdict and censoring. Sequential, reuses finished
task dirs on restart, never creates or changes candidates. Sessions are measured
development-window traffic (excluded from the normal weekly ceilings).

Usage: python3 turn_experiment.py [N] [start_index]
"""
import datetime
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path('/opt/data/dataset-factory')
sys.path.insert(0, str(ROOT))
from factory.common import read_json                     # noqa: E402
from factory.model_tasks import ModelTasks               # noqa: E402
from factory.task_prompts import discovery               # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 50
START = int(sys.argv[2]) if len(sys.argv) > 2 else 1
OUT = Path('/opt/data/cache/scratch/turn-experiment')
OUT.mkdir(parents=True, exist_ok=True)
RESULTS = OUT / 'results.jsonl'
policy = read_json(ROOT / 'config/pipeline.json')
FOCUSES = ('Public infrastructure or environmental operations, with independent observations',
           'A different domain: institutions, commerce, transportation or public services')


def titles():
    con = sqlite3.connect(f'file:{ROOT}/.factory/pipeline.sqlite3?mode=ro', uri=True)
    try:
        rows = con.execute("select data from candidates").fetchall()
    finally:
        con.close()
    out = []
    for (data,) in rows:
        try:
            t = (json.loads(data).get('source') or {}).get('title')
        except ValueError:
            t = None
        out.append(t)
    return out


def measure(task_id, started_wall):
    folder = ROOT / '.factory/model-tasks' / task_id
    def rj(path):
        try:
            return json.loads(Path(path).read_text())
        except (FileNotFoundError, ValueError):
            return {}
    attempt = rj(folder / 'attempt.json')
    usage = rj(folder / 'usage.json')
    failure = rj(folder / 'failure.json')
    response = rj(folder / 'response.json')
    verdict = response.get('verdict') if isinstance(response, dict) else None
    sid = usage.get('session_id')
    turns = tools = 0
    if sid:
        con = sqlite3.connect('file:/opt/data/state.db?mode=ro', uri=True)
        try:
            turns = con.execute("select count(*) from messages where session_id=? and role='assistant'", (sid,)).fetchone()[0]
            tools = con.execute("select count(*) from messages where session_id=? and role='tool'", (sid,)).fetchone()[0]
        finally:
            con.close()
    tokens = sum((t.get('input_tokens') or 0) + (t.get('output_tokens') or 0)
                 for t in usage.get('tasks') or [])
    elapsed = usage.get('elapsed_seconds')
    exit_code = usage.get('completion_exit_code', failure.get('exit_code'))
    cap_turns = int(attempt.get('max_turns') or 0)
    cap_seconds = int(attempt.get('seconds') or 0)
    censored = bool((cap_turns and turns > cap_turns) or (cap_seconds and (elapsed or 0) >= cap_seconds - 1))
    return {'task': task_id, 'started': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'wall_seconds': round(time.time() - started_wall, 1), 'turns': turns, 'tool_messages': tools,
            'cap_turns': cap_turns, 'cap_seconds': cap_seconds, 'elapsed_seconds': elapsed,
            'exit_code': exit_code, 'verdict': verdict, 'tokens': tokens, 'censored': censored,
            'failure_reason': (failure.get('diagnostic') or '')[:160]}


def main():
    sel = titles()
    for i in range(START, START + N):
        task_id = f'probe-turncap-{i:03d}'
        folder = ROOT / '.factory/model-tasks' / task_id
        if (folder / 'usage.json').exists():
            print(f'{task_id}: already recorded, skip', flush=True)
            continue
        prompt = discovery({'focus': FOCUSES[(i - 1) % len(FOCUSES)], 'already_selected': sel})
        t0 = time.time()
        try:
            ModelTasks(ROOT, policy['model']).run(task_id, prompt, research=True)
            print(f'{task_id}: done', flush=True)
        except Exception as exc:                                # noqa: BLE001 — record every outcome
            print(f'{task_id}: {type(exc).__name__}: {str(exc)[:180]}', flush=True)
        row = measure(task_id, t0)
        with RESULTS.open('a') as fh:
            fh.write(json.dumps(row) + '\n')
        print(json.dumps(row), flush=True)
    rows = [json.loads(l) for l in RESULTS.read_text().splitlines() if l.strip()]
    print(f'RESULT count={len(rows)}', flush=True)


if __name__ == '__main__':
    main()
