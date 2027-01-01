"""Research records and bounded remote workers. doctor/candidate/plan are offline."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import subprocess

from . import candidates, worker
from .common import FactoryError, read_json
from .diagnostics import benchmark_status, memory_status
from .http import credential_status


def doctor(root):
    usage = shutil.disk_usage(root)
    return {
        "python": sys.version.split()[0],
        "project_root": str(root),
        "disk_free_gib": round(usage.free / 2**30, 2),
        "coordinator_constraints": {"ram_gib": 1.9, "disk_gb": 6, "bulk_data_allowed": False},
        "memory": memory_status(),
        "worker_credentials": {name: credential_status(name) for name in ("HCLOUD_TOKEN", "FACTORY_GITHUB_TOKEN")},
        "github_cli_environment": {name: bool(os.environ.get(name, "").strip()) for name in ("GH_TOKEN", "GITHUB_TOKEN")},
        "credential_note": "Presence/readability only; no API authentication checked. gh may use its stored login.",
        "cli_available": {name: shutil.which(name) is not None for name in ("git", "gh", "ssh", "hcloud")},
        "native_capabilities": "Inspect Scout's tools/connectors; absent CLIs do not prove unavailable capabilities",
        "capability_inventory_present": (root / "deployment" / "capabilities.md").exists(),
        "worker_policy_present": (root / "config" / "local.json").exists(),
        "worker_integration": "stdlib API + SSH; live smoke test required before unattended use",
        "benchmark": benchmark_status(root),
        "next_action": "Read STATE.md and docs/HANDOFF.md; start source research",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("doctor", help="Offline environment summary; never prints credentials")
    check.add_argument("--require-worker-credentials", action="store_true",
                       help="Exit nonzero if either worker credential is missing or unreadable; no API calls")
    run = commands.add_parser('run', help='One deterministic autonomous factory tick')
    run.add_argument('--once', action='store_true', required=True)
    run.add_argument('--config', type=Path)
    paired = commands.add_parser('paired', help='Fixed private five-source trial')
    paired.add_argument('mode', choices=['run', 'blind', 'reveal'])
    private = commands.add_parser('private', help='Rebuild a published candidate into private staging only')
    private.add_argument('source_id')
    private.add_argument('trial', help='Reuse this ID to resume the same private build')
    commands.add_parser('status', help='Read replacement lifecycle state without a model')
    candidate = commands.add_parser("candidate", help="Track source investigations")
    actions = candidate.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create")
    create.add_argument("id")
    actions.add_parser("list")
    audit = commands.add_parser("audit", help="Bounded autonomous release audit; never a publication approval")
    audit.add_argument("audit_args", nargs=argparse.REMAINDER)
    workers = commands.add_parser("worker", help="Plan, run, reconcile, collect and delete workers")
    workers.add_argument("--config", type=Path, help="Defaults to ROOT/config/local.json")
    operations = workers.add_subparsers(dest="action", required=True)
    for name in ("plan", "launch"):
        operations.add_parser(name).add_argument("job_file", type=Path)
    for name in ("status", "collect", "destroy", "retry-upload", "bookkeep"):
        operations.add_parser(name).add_argument("id")
    resume = operations.add_parser("resume")
    resume.add_argument("id")
    resume.add_argument("--job-file", type=Path, required=True)
    operations.add_parser("sweep").add_argument("--project", required=True)
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve()
        if not root.is_dir():
            raise FactoryError("Project root must exist")
        if args.command == "doctor":
            result = doctor(root)
            if args.require_worker_credentials:
                result["errors"] = [f"{name}: missing or unusable" for name, state in result["worker_credentials"].items()
                                    if not state["ready"]]
        elif args.command == 'paired':
            from . import paired_trial
            result = (paired_trial.run(root) if args.mode == 'run'
                      else paired_trial.report(root, reveal=args.mode == 'reveal'))
        elif args.command == 'private':
            from .engine import private_replay
            result = private_replay(root, args.source_id, args.trial)
        elif args.command == 'run':
            from .engine import run
            from .pipeline import enabled
            policy = read_json(args.config or root / 'config/pipeline.json')
            if args.config is None:
                policy['enabled'] = enabled(root)
            result = run(root, policy)
        elif args.command == 'status':
            from .state import Store
            result = {'candidates': [{k: c[k] for k in ('id', 'stage', 'updated', 'next_run', 'reason')}
                                     for c in Store(root).listing()]}
        elif args.command == "candidate":
            result = candidates.create(root, args.id) if args.action == "create" else candidates.listing(root)
        elif args.command == "audit":
            from .audit_workflow import main as audit_main
            return audit_main(root, args.audit_args)
        elif args.action == "sweep":
            result = worker.sweep(args.project)
        else:
            config = read_json(args.config or root / "config" / "local.json")
            if args.action in ("plan", "launch"):
                result = getattr(worker, args.action)(root, args.job_file, config)
            elif args.action == "resume":
                bundle = worker.source_bundle(args.job_file.resolve(), read_json(args.job_file))
                result = worker.resume(root, args.id, config, bundle=bundle)
            elif args.action == 'bookkeep':
                from .reconciliation import bookkeep
                result = bookkeep(root, args.id, config)
            else:
                function = {"status": worker.reconcile, "collect": worker.collect,
                            "destroy": worker.destroy, "retry-upload": worker.retry_upload}[args.action]
                result = function(root, args.id, config)
        print(json.dumps(result, indent=2, allow_nan=False))
        return 1 if isinstance(result, dict) and result.get("errors") else 0
    except FactoryError as exc:
        print(f"factory: {exc}", file=sys.stderr)
        return 1
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"factory: {type(exc).__name__}; check configuration and reconcile before retrying paid operations", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
