"""One-coordinator worker lifecycle. Heavy data never traverses this host."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import time

from .worker_budget import monthly_usage
from .cloud import Cloud
from .admission import require as require_admission
from .common import FactoryError, identifier, locked, read_json, utcnow, write_json
from .http import API, credential_status, secret

REPORT_LIMIT = 262144
BUNDLE_LIMIT = 2 * 1024 * 1024
# Standard checksum-file names carry no suffix. Kept to an explicit list rather than allowing
# arbitrary extension-less files, so the bundle rule stays meaningful.
BARE_ALLOWED_NAMES = {"SHA256SUMS", "SHA256SUMS.txt", "publisher-terms.snapshot"}


def number(value, name, positive=True):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise FactoryError(f"{name} must be a number") from None
    if not result.is_finite() or (result <= 0 if positive else result < 0):
        raise FactoryError(f"Invalid {name}")
    return result


def validate(job, config):
    identifier(job["id"])
    identifier(config["project"])
    identifier(job["candidate"])
    if job["server_type"] not in config["server_types"] or job["location"] not in config["allowed_locations"]:
        raise FactoryError("Worker type/location is not in the configured allowance")
    for key in ("cpus", "memory_mb", "timeout_minutes", "lifetime_minutes", "max_disk_mb", "max_artifact_mb"):
        if type(job[key]) is not int or job[key] <= 0:
            raise FactoryError(f"{key} must be a positive integer")
    if job["timeout_minutes"] > config["max_job_minutes"]:
        raise FactoryError("Job runtime exceeds policy")
    if not job["timeout_minutes"] + 15 <= job["lifetime_minutes"] <= config["max_lifetime_minutes"]:
        raise FactoryError("Lifetime must include at least 15 minutes for boot/upload and fit policy")
    # A transfer job moves already-built artifacts between releases, an hf_publish job pushes
    # them to Hugging Face, and a smoke_adapter job runs the integration smoke host-side:
    # none runs a container, so none needs argv or an image.
    if sum(bool(job.get(mode)) for mode in ("transfer", "hf_publish", "smoke_adapter", "release_publish")) > 1:
        raise FactoryError("Host operation modes are mutually exclusive")
    runs_container = not (job.get("transfer") or job.get("hf_publish") or job.get("smoke_adapter") or job.get('release_publish'))
    if job.get('release_publish'):
        from workers.release_publish import validate as validate_publication
        try:
            validate_publication(job['release_publish'])
        except (ValueError, KeyError, TypeError) as exc:
            raise FactoryError('Invalid automatic publication job: ' + str(exc)) from exc
    if job.get("smoke_adapter"):
        smoke = job.get("smoke")
        if not isinstance(smoke, dict):
            raise FactoryError("smoke_adapter job needs a smoke spec object")
        for name in ("harness_commit", "image_tag", "release_tag", "artifact_version",
                     "time_column", "target"):
            if not isinstance(smoke.get(name), str) or not smoke[name]:
                raise FactoryError(f"smoke.{name} must be a non-empty string")
        if not re.fullmatch(r"[0-9a-f]{40}", smoke["harness_commit"]):
            raise FactoryError("smoke.harness_commit must be a 40-hex commit ID")
        if not re.fullmatch(r"[0-9a-f]{64}", smoke["artifact_version"]):
            raise FactoryError("smoke.artifact_version must be a 64-hex digest")
        if type(smoke.get("positive_label")) is not int or type(smoke.get("dev_months")) is not int \
                or not 1 <= smoke["dev_months"] <= 24:
            raise FactoryError("smoke.positive_label and smoke.dev_months must be ints (1..24 months)")
        if type(smoke.get("tolerance")) is not float or not 0 < smoke["tolerance"] <= 1e-6:
            raise FactoryError("smoke.tolerance must be a small positive float for vector agreement")
        expected = smoke.get("expected_sha256")
        if not isinstance(expected, dict) or sorted(expected) != ["meta.json", "public/eval.csv",
                                                                  "public/train.csv", "quality.json"]:
            raise FactoryError("smoke.expected_sha256 must pin train/eval/meta/quality digests")
        if any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in expected.values()):
            raise FactoryError("smoke.expected_sha256 values must be 64-hex digests")
        if job.get("dataset") != "austin-911-response" or job["candidate"] != job["dataset"]:
            raise FactoryError("Smoke adapter is reviewed only for the Austin public-source derivative")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._/-]*:[a-zA-Z0-9_.-]+", smoke["image_tag"]):
            raise FactoryError("Invalid smoke image tag")
        if not re.fullmatch(r"v[0-9]{4}\.[0-9]{2}", smoke["release_tag"]):
            raise FactoryError("Invalid smoke release tag")
        if type(smoke.get("score_timeout")) is not int or not 1 <= smoke["score_timeout"] <= job["timeout_minutes"]*60:
            raise FactoryError("Smoke scoring deadline must fit the job")
        pins = smoke.get("pinned_sources")
        required = {"image/Dockerfile", "image/.dockerignore", "image/uv.lock", "image/pyproject.toml",
                    "image/task_template/train.py", "image/bench/score_holdout.py",
                    "adapter/score_holdout.py", "gate/qualify_dataset.py", "workers/smoke_artifact.py"}
        if not isinstance(pins, dict) or not required <= pins.keys():
            raise FactoryError("Smoke sources must pin the real harness, adapter and gate")
        for name, digest in pins.items():
            if (not isinstance(name, str) or name.startswith("/") or "\\" in name
                    or any(part in ("", ".", "..") for part in name.split("/"))
                    or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                raise FactoryError("Invalid pinned smoke source path/digest")
    command = job.get("command")
    if runs_container and (not isinstance(command, list) or not command
                           or not all(isinstance(x, str) and x and "\0" not in x
                                      for x in command)):
        raise FactoryError("command must be a nonempty argv array")
    image = job.get("image")
    if runs_container and (not isinstance(image, str)
                           or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:@-]*", image)):
        raise FactoryError("Invalid Docker image reference")
    recognised = {"transfer": ("source_repo", "target_repo", "target_release", "assets"),
                  "fetch": ("repo", "assets"),
                  "hf_publish": ("repo", "revision", "source_repo", "assets")}
    asset_keys = {"transfer": ("source_asset_id", "target_name", "size", "sha256"),
                  "fetch": ("asset_id", "dest", "sha256"),
                  "hf_publish": ("asset_id", "dest", "target", "size", "sha256")}
    for key, required in recognised.items():
        if key not in job:
            continue
        spec = job[key]
        if key == "hf_publish" and "verify_only" in spec and type(spec["verify_only"]) is not bool:
            raise FactoryError("hf_publish.verify_only must be a boolean")
        missing = [name for name in required if name not in spec]
        if missing:
            raise FactoryError(f"{key} spec is missing {missing}")
        if not isinstance(spec["assets"], list) or not spec["assets"]:
            raise FactoryError(f"{key} spec needs a non-empty assets list")
        for item in spec["assets"]:
            absent = [name for name in asset_keys[key] if name not in item]
            if absent:
                raise FactoryError(f"{key} asset entry is missing {absent}")
    needs_publish = ((job.get("transfer") and job["transfer"]["target_repo"] != config["staging_repo"])
                     or (job.get("fetch") and job["fetch"]["repo"] != config["staging_repo"])
                     or bool(job.get("hf_publish")) or bool(job.get('release_publish')))
    if needs_publish:
        # The staging token is scoped to the staging repository alone, so reaching another
        # repository needs its own credential. Refused here, before provisioning, rather than on
        # a paid worker - that mistake once cost a worker that died without a report.
        if not credential_status("FACTORY_PUBLISH_TOKEN")["ready"]:
            raise FactoryError(
                "Reaching a repository other than staging needs FACTORY_PUBLISH_TOKEN (or "
                "FACTORY_PUBLISH_TOKEN_FILE): the staging token cannot see it")
    if job.get("hf_publish") or job.get('release_publish'):
        # Same lesson as the publish token: refuse before provisioning rather than on a paid
        # worker. The inference credential is a different one and is never used to publish.
        if not credential_status("FACTORY_HF_WRITE_TOKEN")["ready"]:
            raise FactoryError(
                "An hf_publish job needs FACTORY_HF_WRITE_TOKEN (or FACTORY_HF_WRITE_TOKEN_FILE); "
                "the inference credential does not grant repository access")
    if config["max_workers"] != 1:
        raise FactoryError("This first version supports one worker at a time")
    if not 1 <= config["max_report_bytes"] <= REPORT_LIMIT:
        raise FactoryError("Report limit must be at most 256 KiB")
    if not 1 <= config["max_coordinator_reports_bytes"] <= 1024 * 1024 * 1024:
        raise FactoryError("Coordinator reports budget must be between 1 byte and 1 GiB")
    if not 15 <= config["cleanup_grace_minutes"] <= 60:
        raise FactoryError("Cleanup grace must be 15–60 minutes")
    rate = number(config["server_types"][job["server_type"]], "hourly rate ceiling")
    hours = math.ceil((job["lifetime_minutes"] + config["cleanup_grace_minutes"]) / 60)
    return {"job": job, "reservation_eur": str(rate * hours), "rate_ceiling_eur": str(rate),
            "reserved_hours": hours, "note": "Conservative reservation, not a provider billing guarantee"}


def source_bundle(job_path, job):
    """Explicit job-directory source only; no credentials/data/private factory tree."""
    buffer = io.BytesIO()
    total = 0
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        def add(name, content):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(content), 0o600
            archive.addfile(info, io.BytesIO(content))

        for path in sorted(job_path.parent.rglob("*")):
            if path.is_symlink():
                raise FactoryError("Job source may not contain symlinks")
            if not path.is_file() or path == job_path:
                continue
            relative = path.relative_to(job_path.parent)
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                raise FactoryError("Job directory must contain only explicit source files, no hidden files/caches")
            if path.suffix not in (".py", ".sh", ".json", ".txt", ".toml", ".yaml", ".yml", ".md") \
                    and path.name not in BARE_ALLOWED_NAMES:
                raise FactoryError(f"Unexpected source file: {relative}; keep data off Scout")
            total += path.stat().st_size
            if total > BUNDLE_LIMIT:
                raise FactoryError("Job source exceeds 2 MiB; source bundle is not a data transport")
            add("source/" + relative.as_posix(), path.read_bytes())
        add("job.json", json.dumps(job, sort_keys=True).encode())
        runtime_files = ["executor.py", "upload.py", "hf_publish.py", "smoke_runner.py"]
        if job.get('release_publish'):
            runtime_files += ['release_publish.py', 'get_dataset.py']
        for name in runtime_files:
            add(name, (Path(__file__).resolve().parents[1] / "workers" / name).read_bytes())
    if len(buffer.getvalue()) > BUNDLE_LIMIT + 256 * 1024:
        raise FactoryError("Job bundle too large")
    return buffer.getvalue()


def github(config):
    repo = config["staging_repo"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise FactoryError("Configure staging_repo as owner/repository")
    api = API("https://api.github.com", secret("FACTORY_GITHUB_TOKEN"))
    if api.request("GET", f"repos/{repo}").get("private") is not True:
        raise FactoryError("Staging repository must be private")
    return api


def check_price(cloud, job, ceiling):
    # Fail closed on an unknown price/schema. Ceiling includes IPv4 and VAT.
    pricing = cloud.request("GET", "pricing")["pricing"]
    if pricing.get("currency") != "EUR":
        raise FactoryError("Only EUR billing is supported by the initial reservation policy")
    def price(entries, field, value):
        for entry in entries:
            if entry.get(field) == value:
                for location in entry.get("prices", []):
                    if location.get("location") == job["location"]:
                        return number(location["price_hourly"]["gross"], "provider price", positive=False)
        raise FactoryError("Could not establish current hourly price for this resource/location")
    server = price(pricing["server_types"], "name", job["server_type"])
    ipv4 = price(pricing["primary_ips"], "type", "ipv4")
    if server + ipv4 > Decimal(ceiling):
        raise FactoryError("Current server + IPv4 hourly price exceeds configured ceiling")
    return str(server + ipv4)


def ssh_args(config, record):
    key = Path(config["ssh_private_key"]).expanduser()
    if not key.is_file():
        raise FactoryError("Configured SSH private key is missing")
    ip = record["ipv4"]
    import ipaddress
    ipaddress.IPv4Address(ip)
    return ["ssh", "-i", str(key), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={record['known_hosts']}", f"root@{ip}"]


def remote(config, record, command, data=None, timeout=60):
    result = subprocess.run(ssh_args(config, record) + [command], input=data, capture_output=True, timeout=timeout)
    if result.returncode:
        # Do not echo arbitrary remote output or credentials into the conversation.
        raise FactoryError(f"Remote command failed (exit {result.returncode}); use worker status")
    if len(result.stdout) > REPORT_LIMIT:
        raise FactoryError("Unexpected large remote response")
    return result.stdout


def plan(root, job_path, config):
    job = read_json(job_path)
    report = validate(job, config)
    reserved = (Path(root) / ".factory" / job["id"]).resolve()
    if Path(job_path).resolve().is_relative_to(reserved):
        raise FactoryError("Job source overlaps the reserved runtime directory; "
                           "use .factory/job-sources/<job-id>/job.json")
    bundle = source_bundle(Path(job_path).resolve(), job)
    return {**report, "source_bytes": len(bundle), "source_sha256": hashlib.sha256(bundle).hexdigest(),
            "cloud_calls": 0, "enabled": config.get("enabled") is True}


def release_work_pending(root):
    """Candidates that are packaged and waiting on *us*, not on the operator.

    A candidate with `awaiting_operator: true` is blocked on the private-to-public flip;
    blocking construction for it would starve the queue on a human. The same starvation
    applies to a release blocked on an operator DECISION rather than the flip - e.g. a
    DO-NOT-PUBLISH audit verdict whose reopen path (repair, re-describe or drop) is the
    operator's to choose - so such records carry `operator_decision_pending: true` and
    are exempt here too. Preemption applies to work we can do, never to a human wait.
    """
    pending = []
    candidates_dir = Path(root) / "candidates"
    for path in sorted(candidates_dir.glob("*/record.json")):
        try:
            record = read_json(path)
        except FactoryError:
            continue  # check-candidate owns record validity; a broken record must not block work
        if not isinstance(record, dict) or record.get("status") != "packaged":
            continue
        from .audit_workflow import queue_ready
        if record.get("operator_decision_pending") or queue_ready(root, record):
            continue
        pending.append(record.get("id") or path.parent.name)
    return pending


def is_release_job(job, pending):
    """A job is release work if it says so explicitly or belongs to a pending candidate."""
    if job.get("release") is True:
        return True
    return bool(job.get("candidate")) and job["candidate"] in pending


def launch(root, job_path, config, cloud=None):
    if config.get("enabled") is not True or config.get("cleanup_configured") is not True:
        raise FactoryError("Worker launch disabled; configure policy and independent cleanup first")
    if not shutil.which("ssh"):
        raise FactoryError("SSH client is required")
    job_path = Path(job_path).resolve()
    proposal = plan(root, job_path, config)
    job, now = proposal["job"], utcnow()
    bundle = source_bundle(job_path, job)
    if hashlib.sha256(bundle).hexdigest() != proposal["source_sha256"]:
        raise FactoryError("Job source changed after planning; re-plan before launch")
    require_admission(root, "worker", job_id=job["id"],
                      bundle_sha256=proposal["source_sha256"])
    if not Path(config["ssh_private_key"]).expanduser().is_file() or not config["ssh_key_name"]:
        raise FactoryError("Configure an existing SSH key and its registered Hetzner name")
    github(config)  # Verify upload access's repository visibility before paid resources.
    cloud = cloud or Cloud()
    with locked(root):
        require_admission(root, "worker", job_id=job["id"],
                          bundle_sha256=proposal["source_sha256"])
        record_path = Path(root) / "jobs" / (job["id"] + ".json")
        if record_path.exists():
            raise FactoryError("Job ID already recorded; use status/reconcile, never relaunch it")
        records = [read_json(p) for p in (Path(root) / "jobs").glob("*.json")]
        if any(r["status"] != "deleted" for r in records) or cloud.list_resources("servers", config["project"]):
            raise FactoryError("An active or interrupted job exists; reconcile it before launching another")
        pending = release_work_pending(root)
        release_job = is_release_job(job, pending)
        if config.get("release_preempts", True) and pending and not release_job:
            raise FactoryError(
                "Release work is pending for " + ", ".join(pending)
                + "; ship it before starting " + job["id"])
        budget = number(config["monthly_budget_eur"], "monthly budget")
        # A release may spend the whole allowance; construction may not touch the reserve.
        reserve = number(config.get("release_reserve_eur", 0), "release reserve", positive=False)
        if reserve >= budget:
            raise FactoryError("release reserve must be smaller than the monthly allowance")
        cap = budget if release_job else budget - reserve
        month = now.strftime("%Y-%m")
        # Reserve against both months if a job could straddle a month boundary.
        expires = int(now.timestamp()) + job["lifetime_minutes"] * 60
        end_month = datetime.fromtimestamp(expires + config["cleanup_grace_minutes"] * 60, timezone.utc).strftime("%Y-%m")
        months = sorted({month, end_month})
        for period in months:
            # Settle confirmed deletions at the recorded provider rate: the ceiling
            # overstates Hetzner's billed rate by ~27% and blocked work with real headroom.
            usage = monthly_usage(records, period, 'provider_hourly_eur')
            spent = Decimal(usage["charged_eur"])
            if spent + Decimal(proposal["reservation_eur"]) > cap:
                if release_job or reserve == 0:
                    raise FactoryError("Conservative monthly worker charges would exceed allowance")
                raise FactoryError(
                    f"Conservative monthly worker charges would exceed the construction allowance "
                    f"(EUR {cap} after the EUR {reserve} release reserve; "
                    f"charged EUR {spent}, proposed EUR {proposal['reservation_eur']})")
        actual_rate = check_price(cloud, job, proposal["rate_ceiling_eur"])
        folder = Path(root) / ".factory" / job["id"]
        folder.mkdir(parents=True)
        record = {**proposal, "status": "provisioning", "project": config["project"],
                  "created_at": now.isoformat(), "expires": expires, "budget_months": months,
                  "cleanup_grace_minutes": config["cleanup_grace_minutes"],
                  "provider_hourly_eur": actual_rate, "server_id": None,
                  "known_hosts": str((folder / "known_hosts").resolve()), "staging_repo": config["staging_repo"]}
        write_json(record_path, record)  # Before any mutation: survives ambiguous responses.
        labels = {"factory": config["project"], "job": job["id"], "expires": str(expires)}
        response = cloud.request("POST", "servers", {
            "name": "scout-" + job["id"], "server_type": job["server_type"], "location": job["location"],
            "image": "ubuntu-24.04", "ssh_keys": [config["ssh_key_name"]], "labels": labels,
            "public_net": {"enable_ipv4": True, "enable_ipv6": False},
            "user_data": "#cloud-config\npackage_update: true\npackages: [docker.io, python3]\nruncmd:\n  - [systemctl, enable, --now, docker]\n",
        })
        server = response["server"]
        record.update(server_id=server["id"], ipv4=server["public_net"]["ipv4"]["ip"])
        write_json(record_path, record)
        cloud.label_ips(server)
        cloud.wait_action(response["action"])
    # Lock does not span boot wait; the durable job blocks competing launches.
    return resume(root, job["id"], config, cloud, bundle=bundle)


def load_record(root, job_id):
    return read_json(Path(root) / "jobs" / (identifier(job_id) + ".json"))


def reconcile(root, job_id, config, cloud=None):
    cloud = cloud or Cloud()
    record = load_record(root, job_id)
    if record["project"] != config["project"]:
        raise FactoryError("Policy project differs from recorded job")
    matches = [s for s in cloud.list_resources("servers", config["project"]) if s.get("labels", {}).get("job") == job_id]
    if len(matches) > 1:
        raise FactoryError("Multiple workers share a job ID; inspect before further operations")
    if matches:
        server = matches[0]
        if record.get("server_id") not in (None, server["id"]):
            raise FactoryError("Provider ID differs from job record")
        if record.get("status") == "deleted":
            raise FactoryError("Ledger says deleted but the owned worker still exists; cleanup is not verified")
        record.update(server_id=server["id"], ipv4=server["public_net"]["ipv4"]["ip"])
    elif record.get("server_id"):
        # A filtered list alone is not proof of deletion: a label may have changed.
        if cloud.server(record["server_id"]) is not None:
            raise FactoryError("Worker still exists with changed labels; inspect ownership")
        cloud.clean_job_ips(config["project"], job_id)
        record["status"] = "deleted"
        record.setdefault("deleted_at", utcnow().isoformat())
    else:
        if time.time() > record["expires"] + record["cleanup_grace_minutes"] * 60:
            cloud.clean_job_ips(config["project"], job_id)
            record.update(status="deleted",
                          reconciliation="No server found after expiry and cleanup grace; reservation retained")
            record.setdefault("deleted_at", utcnow().isoformat())
        else:
            record["status"] = "creation-unresolved"
    write_json(Path(root) / "jobs" / f"{job_id}.json", record)
    return record


def resume(root, job_id, config, cloud=None, bundle=None):
    record = reconcile(root, job_id, config, cloud)
    if not record.get("server_id") or record["status"] == "deleted":
        raise FactoryError("No live worker to resume")
    if record["expires"] <= int(time.time()) + record["job"]["timeout_minutes"] * 60 + 300:
        raise FactoryError("Insufficient worker lifetime remains; collect/clean up and use a new job")
    if bundle is None:
        raise FactoryError("Use status/collect for existing runs; bootstrap resume requires --job-file")
    if hashlib.sha256(bundle).hexdigest() != record["source_sha256"]:
        raise FactoryError("Source bundle changed since launch")
    deadline = min(time.monotonic() + 600, time.monotonic() + record["expires"] - time.time() - 300)
    while True:
        try:
            remote(config, record, "cloud-init status --wait >/dev/null && docker info >/dev/null", timeout=45)
            break
        except (FactoryError, subprocess.TimeoutExpired):
            if time.monotonic() >= deadline:
                raise FactoryError("Worker not ready; use resume with the same source or let expiry clean it up")
            time.sleep(10)
    # Never rerun a dispatched job after a lost SSH reply.
    started = remote(config, record, "test -f /opt/scout/started && echo yes || echo no").strip()
    if started == b"yes":
        record["status"] = "running"
    else:
        remote(config, record, "umask 077; mkdir -p /opt/scout/source /opt/scout/output && cat > /opt/scout/source.tar && tar -xf /opt/scout/source.tar -C /opt/scout", bundle)
        credentials = {"token": secret("FACTORY_GITHUB_TOKEN"), "repo": record["staging_repo"]}
        if (record["job"].get("transfer") or record["job"].get("fetch")
                or record["job"].get("hf_publish") or record['job'].get('release_publish')):
            # Kept deliberately separate: staging reads use the staging token, and only a reach
            # into another repository uses this one, which is the narrower of the two available.
            credentials["publish_token"] = secret("FACTORY_PUBLISH_TOKEN")
        if record["job"].get("hf_publish") or record['job'].get('release_publish'):
            # The publishing credential, delivered the same way as the others: a root-only file on
            # the worker, never in the bundle, the job source, a mount, a log or an argument.
            credentials["hf_write_token"] = secret("FACTORY_HF_WRITE_TOKEN")
        remote(config, record, "umask 077; cat > /opt/scout/credentials.json",
               json.dumps(credentials).encode())
        # Root-only token is outside all container mounts and never put in cloud-init.
        remote(config, record, "systemctl is-active --quiet scout-job || systemd-run --collect --unit=scout-job --property=Restart=no /usr/bin/python3 /opt/scout/executor.py")
        record["status"] = "running"
    write_json(Path(root) / "jobs" / f"{job_id}.json", record)
    return record


def retry_upload(root, job_id, config, cloud=None):
    record = reconcile(root, job_id, config, cloud)
    if record["status"] == "deleted" or record["expires"] < time.time() + 180:
        raise FactoryError("No live worker with enough time for upload recovery")
    remote(config, record, "test -f /opt/scout/started && systemd-run --collect --unit=scout-upload /usr/bin/python3 /opt/scout/executor.py")
    return {"job_id": job_id, "status": "upload recovery dispatched; collect again shortly"}


def collect(root, job_id, config, cloud=None):
    record = reconcile(root, job_id, config, cloud)
    if record["status"] == "deleted":
        raise FactoryError("Worker is gone; recover artifacts from the recorded staging release")
    folder = Path(root) / ".factory" / job_id
    limit = min(config["max_report_bytes"], REPORT_LIMIT)
    # wc checks prevent transferring an unexpected data file to the small host.
    cmd = f"if test -f /opt/scout/result.json; then test $(wc -c < /opt/scout/result.json) -le {limit} && cat /opt/scout/result.json; else printf '%s' '{{\"status\":\"running\"}}'; fi"
    raw = remote(config, record, cmd)
    if len(raw) > limit:
        raise FactoryError("Report exceeds configured limit")
    report = json.loads(raw)
    if report.get("status") == "running":
        return {"job": job_id, "status": "running", "expires": record["expires"]}
    if report.get("job_id") != job_id:
        raise FactoryError("Remote report belongs to a different job")
    total = sum(p.stat().st_size for p in (Path(root) / ".factory").glob("*/result.json") if p != folder / "result.json")
    if total + len(json.dumps(report, indent=2).encode()) + 1 > config["max_coordinator_reports_bytes"]:
        raise FactoryError("Local report budget exhausted; preserve and prune old reports")
    api = github(config)
    if report.get("uploaded") is not True or report.get("repo") != record["staging_repo"]:
        write_json(folder / "result.json", report)
        raise FactoryError("Artifacts not preserved; inspect local compact report; expiry still applies")
    verify_preserved_report(record, report, api)
    write_json(folder / "result.json", report)
    record.update(status="collected", result=report, collected_at=utcnow().isoformat())
    write_json(Path(root) / "jobs" / f"{job_id}.json", record)
    return report


def verify_preserved_report(record, report, api):
    """Shared live staging verification for collection and repeated bookkeeping."""
    job_id = record['job']['id']
    if (report.get('job_id') != job_id or report.get('uploaded') is not True
            or report.get('repo') != record['staging_repo']):
        raise FactoryError('Preserved report does not match the job and staging repository')
    release = api.request("GET", f"repos/{record['staging_repo']}/releases/{int(report['release_id'])}")
    if release["tag_name"] != "job-" + job_id:
        raise FactoryError("Staging release tag differs from this job")
    expected = report["assets"]
    if not expected or len(expected) > 400 or len({a["id"] for a in expected}) != len(expected):
        raise FactoryError("Invalid artifact manifest")
    actual_assets = {}
    for page in range(1, 12):
        batch = api.request("GET", f"repos/{record['staging_repo']}/releases/{int(report['release_id'])}/assets?per_page=100&page={page}")
        actual_assets.update({a["id"]: a for a in batch})
        if len(batch) < 100:
            break
    for asset in expected:
        actual = actual_assets.get(asset["id"], {})
        if actual.get("size") != asset["size"] or actual.get("digest") != "sha256:" + asset["sha256"]:
            raise FactoryError("Uploaded artifact size/digest mismatch")
    return {'release_id': report['release_id'], 'assets_verified': len(expected)}


def destroy(root, job_id, config, cloud=None):
    cloud = cloud or Cloud()
    record = reconcile(root, job_id, config, cloud)
    if record["status"] == "deleted":
        return record
    if record["status"] != "collected" and record["expires"] > int(time.time()):
        raise FactoryError("Collect and verify artifacts before normal deletion; expired jobs are cleaned by sweep")
    if not record.get("server_id"):
        raise FactoryError("Creation unresolved; no confirmed server ID to delete")
    cloud.delete_owned({"id": record["server_id"]}, config["project"], job_id)
    cloud.clean_job_ips(config["project"], job_id)
    record.update(status="deleted", deleted_at=utcnow().isoformat())
    write_json(Path(root) / "jobs" / f"{job_id}.json", record)
    return record


def sweep(project, cloud=None, now=None):
    identifier(project)
    cloud, now = cloud or Cloud(), int(time.time()) if now is None else now
    removed, errors = [], []
    for server in cloud.list_resources("servers", project):
        labels = server.get("labels", {})
        try:
            job_id = identifier(labels["job"])
            if labels.get("factory") != project or int(labels["expires"]) > now:
                continue
            cloud.delete_owned(server, project, job_id)
            removed.append(server["id"])
        except (KeyError, ValueError, FactoryError) as exc:
            errors.append({"server_id": server["id"], "error": str(exc)})
    ips = cloud.clean_expired_ips(project, now)
    return {"deleted_servers": removed, "deleted_primary_ips": ips, "errors": errors}
