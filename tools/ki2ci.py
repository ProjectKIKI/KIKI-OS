#!/usr/bin/env python3
"""Small CI/web build console for KIKI OS.

The daemon intentionally uses only Python's standard library so a fresh Rocky
builder can run it before the distribution build environment is mature.
"""

from __future__ import annotations

import argparse
import codecs
import datetime as dt
import html
import json
import tempfile
import os
import platform
import queue
import random
import re
import shlex
import signal
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from ki2git import GitSources, GitError
from ki2git_views import git_page, source_summary
from ki2catalog import Catalog, Conflict
import ki2catalog_views
import ki2assistant
import ki2planning
import ki2catalog
import ki2process
import ki2autobackup
import ki2sources
import ki2buildops
import ki2storage
import ki2clock_view
import ki2audit_view
from contextlib import ExitStack, contextmanager


UTC = dt.timezone.utc
DEFAULT_TOOLCHAIN_ID = "host-bootstrap-v0"
JOB_STATUSES = {"pending", "running", "succeeded", "failed", "cancelled", "interrupted"}
TERMINAL_STATUSES = JOB_STATUSES - {"pending", "running"}


@dataclass(frozen=True)
class CiConfig:
    repo_root: Path
    artifact_root: Path
    arch: str
    jobs: int
    toolchain_id: str
    publish_dir: Path
    git_url: str | None = None
    git_branch: str = "v1.x"


@dataclass(frozen=True)
class Step:
    name: str
    command: list[str]
    allow_failure: bool = False


class CiError(RuntimeError):
    pass


class BuilderLease:
    """One console/CLI runner owns an artifact root; OS releases it on exit."""

    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self.handle = (root / "builder.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                if self.handle.tell() == 0:
                    self.handle.write(b"\0")
                    self.handle.flush()
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.handle.close()
            raise CiError(f"another build console or CLI runner owns {root}") from exc

    def close(self) -> None:
        self.handle.close()


def default_repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def now() -> str:
    return dt.datetime.now(UTC).isoformat()


def python_cmd(config: CiConfig, *args: str) -> list[str]:
    return [sys.executable, *args]


def ki2build_cmd(config: CiConfig, *args: str) -> list[str]:
    return python_cmd(
        config,
        "tools/ki2build.py",
        "--repo-root",
        str(config.repo_root),
        "--arch",
        config.arch,
        "--jobs",
        str(config.jobs),
        "--toolchain-id",
        config.toolchain_id,
        *args,
    )


def ki2iso_cmd(config: CiConfig, profile: str) -> list[str]:
    return python_cmd(
        config,
        "tools/ki2iso.py",
        "--repo-root",
        str(config.repo_root),
        "--arch",
        config.arch,
        "--profile",
        profile,
    )


def ki2bootiso_cmd(config: CiConfig, profile: str, *, mode: str = "smoke") -> list[str]:
    return python_cmd(
        config,
        "tools/ki2bootiso.py",
        "--repo-root",
        str(config.repo_root),
        "--arch",
        config.arch,
        "--profile",
        profile,
        "--mode",
        mode,
    )


def ki2repo_cmd(config: CiConfig, *args: str) -> list[str]:
    return python_cmd(
        config,
        "tools/ki2repo.py",
        "--repo-root",
        str(config.repo_root),
        "--arch",
        config.arch,
        *args,
    )


def stage2_repo_signing_key(config: CiConfig) -> Path:
    return config.artifact_root / "keys" / "stage2-v2-repo.hmac"


def stage2_rootfs_dir(config: CiConfig, profile: str) -> Path:
    if os.name == "posix":
        return Path(os.environ.get("TMPDIR", "/tmp")) / "kiki-ki2ci" / config.artifact_root.name / "rootfs" / profile
    return config.artifact_root / "rootfs" / profile


def ki2publish_cmd(config: CiConfig) -> list[str]:
    return python_cmd(
        config,
        "tools/ki2publish.py",
        "--repo-root",
        str(config.repo_root),
        "--arch",
        config.arch,
        "--target",
        str(config.publish_dir),
    )


def base_smoke_steps(config: CiConfig) -> list[Step]:
    return [
        Step("Go unit tests", ["go", "test", "./cmd/...", "./internal/..."]),
        Step(
            "Python syntax checks",
            python_cmd(
                config,
                "-m",
                "py_compile",
                "tools/ki2build.py",
                "tools/ki2bootiso.py",
                "tools/ki2ci.py",
                "tools/ki2iso.py",
                "tools/kiki_console.py",
                "tools/ki2osbuild.py",
                "tools/ki2publish.py",
                "tools/ki2repo.py",
                "tools/ki2stage2.py",
                "tools/test_ki2build.py",
                "tools/test_ki2bootiso.py",
                "tools/test_ki2ci.py",
                "tools/test_ki2ci_execution.py",
                "tools/test_ki2ctl.py",
                "tools/test_ki2iso.py",
                "tools/test_kiki_console.py",
                "tools/test_ki2osbuild.py",
                "tools/test_ki2publish.py",
                "tools/test_ki2repo.py",
                "tools/test_ki2stage2.py",
            ),
        ),
        Step("ki2build unit tests", python_cmd(config, "tools/test_ki2build.py")),
        Step("ki2bootiso unit tests", python_cmd(config, "tools/test_ki2bootiso.py")),
        Step("ki2ctl unit tests", python_cmd(config, "tools/test_ki2ctl.py")),
        Step("ki2repo unit tests", python_cmd(config, "tools/test_ki2repo.py")),
        Step("ki2stage2 unit tests", python_cmd(config, "tools/test_ki2stage2.py")),
        Step("ki2ci unit tests", python_cmd(config, "tools/test_ki2ci.py")),
        Step("ki2ci queue and execution tests", python_cmd(config, "tools/test_ki2ci_execution.py")),
        Step("KIKI management console unit tests", python_cmd(config, "tools/test_kiki_console.py")),
        Step("KIKI OS build orchestrator unit tests", python_cmd(config, "tools/test_ki2osbuild.py")),
        Step(
            "Core seed profile validation",
            ki2build_cmd(
                config,
                "validate",
                "--profile",
                "distro/profiles/world.toml",
                "--max-packages",
                "96",
            ),
        ),
        Step(
            "minimal-systemd runtime plan",
            ki2build_cmd(config, "plan", "--profile", "distro/profiles/minimal-systemd.toml"),
        ),
        Step(
            "kiki-kube-bootstrap CRI-O runtime plan",
            ki2build_cmd(config, "plan", "--profile", "distro/profiles/kiki-kube-bootstrap.yaml"),
        ),
        Step(
            "kiki-kube-control CRI-O runtime plan",
            ki2build_cmd(config, "plan", "--profile", "distro/profiles/kiki-kube-control.yaml"),
        ),
        Step(
            "kiki-kube-compute CRI-O runtime plan",
            ki2build_cmd(config, "plan", "--profile", "distro/profiles/kiki-kube-compute.yaml"),
        ),
        Step(
            "kiki-kube-bootstrap containerd runtime plan",
            ki2build_cmd(config, "plan", "--profile", "distro/profiles/kiki-kube-bootstrap-containerd.yaml"),
        ),
        Step(
            "kiki-kube-control containerd runtime plan",
            ki2build_cmd(config, "plan", "--profile", "distro/profiles/kiki-kube-control-containerd.yaml"),
        ),
        Step(
            "kiki-kube-compute containerd runtime plan",
            ki2build_cmd(config, "plan", "--profile", "distro/profiles/kiki-kube-compute-containerd.yaml"),
        ),
        Step(
            "Go TUI containerd install plan render",
            ["go", "run", "./cmd/kiki-installer-tui", "--profile", "kiki-kube-compute-containerd", "--render"],
        ),
    ]


def bootstrap_steps(config: CiConfig) -> list[Step]:
    rootfs = config.repo_root / "dist" / "rootfs" / "bootstrap-stage1"
    return [
        Step(
            "Build bootstrap-stage1 packages",
            ki2build_cmd(config, "build", "--profile", "distro/profiles/bootstrap-stage1.toml"),
        ),
        Step("Write package repository index", ki2build_cmd(config, "repo-index")),
        Step(
            "Assemble bootstrap-stage1 rootfs",
            ki2build_cmd(
                config,
                "rootfs",
                "--profile",
                "distro/profiles/bootstrap-stage1.toml",
                "--rootfs-dir",
                str(rootfs),
            ),
        ),
    ]


def minimal_systemd_steps(config: CiConfig) -> list[Step]:
    rootfs = config.repo_root / "dist" / "rootfs" / "minimal-systemd"
    return [
        Step(
            "Build minimal-systemd packages",
            ki2build_cmd(
                config,
                "build",
                "--profile",
                "distro/profiles/minimal-systemd.toml",
                "--allow-unpinned",
            ),
        ),
        Step("Write package repository index", ki2build_cmd(config, "repo-index")),
        Step(
            "Assemble minimal-systemd rootfs",
            ki2build_cmd(
                config,
                "rootfs",
                "--profile",
                "distro/profiles/minimal-systemd.toml",
                "--rootfs-dir",
                str(rootfs),
            ),
        ),
    ]


def iso_steps(config: CiConfig) -> list[Step]:
    return [
        Step("Write package repository index", ki2build_cmd(config, "repo-index")),
        *bootstrap_steps(config)[2:],
        Step("Create bootstrap-stage1 ISO", ki2iso_cmd(config, "bootstrap-stage1")),
    ]


def boot_iso_steps(config: CiConfig) -> list[Step]:
    return [
        Step("Write package repository index", ki2build_cmd(config, "repo-index")),
        *bootstrap_steps(config)[2:],
        Step("Create bootstrap-stage1 bootable ISO", ki2bootiso_cmd(config, "bootstrap-stage1")),
    ]


def installer_iso_steps(config: CiConfig) -> list[Step]:
    return [
        Step("Write package repository index", ki2build_cmd(config, "repo-index")),
        *bootstrap_steps(config)[2:],
        Step(
            "Create bootstrap-stage1 installer ISO",
            ki2bootiso_cmd(config, "bootstrap-stage1", mode="installer"),
        ),
    ]


def security_steps(config: CiConfig) -> list[Step]:
    return [
        Step("Security audit", python_cmd(config, "tools/ki2ci.py", "security-audit", "--repo-root", str(config.repo_root))),
    ]


def publish_steps(config: CiConfig) -> list[Step]:
    return [
        Step("Publish build artifacts", ki2publish_cmd(config)),
    ]


def stage2_steps(config: CiConfig) -> list[Step]:
    signing_key = stage2_repo_signing_key(config)
    crio_rootfs = stage2_rootfs_dir(config, "kiki-kube-compute")
    containerd_rootfs = stage2_rootfs_dir(config, "kiki-kube-compute-containerd")
    go_tui_plan = config.artifact_root / "plans" / "kiki-kube-compute-containerd.install-plan.yaml"
    return [
        Step("Write package repository index", ki2build_cmd(config, "repo-index")),
        Step("Generate Stage 2 repository signing key", ki2repo_cmd(config, "keygen", "--output", str(signing_key), "--force")),
        Step("Generate signed Stage 2 repository metadata", ki2repo_cmd(config, "generate", "--channel", "stage2-v2", "--sign-key", str(signing_key))),
        Step("Verify signed Stage 2 repository metadata", ki2repo_cmd(config, "verify", "--key", str(signing_key))),
        Step(
            "Verify Stage 2 Kubernetes readiness",
            python_cmd(
                config,
                "tools/ki2stage2.py",
                "verify-kubernetes",
                "--repo-root",
                str(config.repo_root),
                "--arch",
                config.arch,
                "--require-signed-metadata",
                "--strict-production",
            ),
        ),
        Step(
            "Verify Stage 2 network userspace package status",
            python_cmd(
                config,
                "tools/ki2stage2.py",
                "verify-network-userspace",
                "--repo-root",
                str(config.repo_root),
                "--arch",
                config.arch,
                "--strict-production",
            ),
        ),
        Step(
            "Verify Stage 2 runtime and Kubernetes binary smoke",
            python_cmd(
                config,
                "tools/ki2stage2.py",
                "verify-binary-smoke",
                "--repo-root",
                str(config.repo_root),
                "--arch",
                config.arch,
            ),
        ),
        Step(
            "Write Go TUI Stage 2 containerd install plan",
            [
                "go",
                "run",
                "./cmd/kiki-installer-tui",
                "--profile",
                "kiki-kube-compute-containerd",
                "--write",
                "--plan",
                str(go_tui_plan),
            ],
        ),
        Step(
            "Verify Go TUI Stage 2 install plan contract",
            python_cmd(
                config,
                "tools/ki2stage2.py",
                "verify-install-plan",
                "--plan",
                str(go_tui_plan),
                "--runtime",
                "containerd",
                "--role",
                "compute",
            ),
        ),
        Step(
            "Assemble Stage 2 CRI-O Kubernetes rootfs",
            ki2build_cmd(
                config,
                "rootfs",
                "--profile",
                "distro/profiles/kiki-kube-compute.yaml",
                "--rootfs-dir",
                str(crio_rootfs),
                "--clean-rootfs",
            ),
        ),
        Step(
            "Verify installed Stage 2 CRI-O Kubernetes rootfs",
            python_cmd(
                config,
                "tools/ki2stage2.py",
                "verify-installed-rootfs",
                "--root",
                str(crio_rootfs),
                "--runtime",
                "cri-o",
            ),
        ),
        Step(
            "Assemble Stage 2 containerd Kubernetes rootfs",
            ki2build_cmd(
                config,
                "rootfs",
                "--profile",
                "distro/profiles/kiki-kube-compute-containerd.yaml",
                "--rootfs-dir",
                str(containerd_rootfs),
                "--clean-rootfs",
            ),
        ),
        Step(
            "Verify installed Stage 2 containerd Kubernetes rootfs",
            python_cmd(
                config,
                "tools/ki2stage2.py",
                "verify-installed-rootfs",
                "--root",
                str(containerd_rootfs),
                "--runtime",
                "containerd",
            ),
        ),
        Step(
            "Verify Stage 2 package manager repository flows",
            python_cmd(
                config,
                "tools/ki2stage2.py",
                "verify-package-manager",
                "--repo-root",
                str(config.repo_root),
            ),
        ),
        Step("Summarize Stage 2 repository", ki2repo_cmd(config, "summary")),
    ]


def pipeline_steps(config: CiConfig, name: str) -> list[Step]:
    pipelines: dict[str, Callable[[CiConfig], list[Step]]] = {
        "smoke": base_smoke_steps,
        "bootstrap": lambda cfg: [*base_smoke_steps(cfg), *bootstrap_steps(cfg)],
        "minimal-systemd": lambda cfg: [*base_smoke_steps(cfg), *minimal_systemd_steps(cfg)],
        "stage2": lambda cfg: [*base_smoke_steps(cfg), *stage2_steps(cfg)],
        "security": security_steps,
        "iso": lambda cfg: [*base_smoke_steps(cfg), *iso_steps(cfg)],
        "bootiso": lambda cfg: [*base_smoke_steps(cfg), *boot_iso_steps(cfg)],
        "installer-iso": lambda cfg: [*base_smoke_steps(cfg), *installer_iso_steps(cfg)],
        "publish": publish_steps,
        "release": lambda cfg: [
            *base_smoke_steps(cfg),
            *bootstrap_steps(cfg),
            *stage2_steps(cfg),
            *security_steps(cfg),
            *iso_steps(cfg),
            *boot_iso_steps(cfg),
            *installer_iso_steps(cfg),
            *publish_steps(cfg),
        ],
    }
    if name not in pipelines:
        raise CiError(f"unknown pipeline {name!r}")
    return pipelines[name](config)


def pipeline_names() -> list[str]:
    return [
        "smoke",
        "bootstrap",
        "minimal-systemd",
        "stage2",
        "security",
        "iso",
        "bootiso",
        "installer-iso",
        "publish",
        "release",
    ]


def job_trace(job):
    """Show the recorded request lifecycle, including older jobs with missing actor data."""
    timestamps = []
    kst = dt.timezone(dt.timedelta(hours=9))
    for label, field in (("등록", "created_at"), ("실행 시작", "started_at"),
                         ("종료", "finished_at"), ("취소 요청", "cancel_requested_at")):
        try:
            stamp = dt.datetime.fromisoformat(job[field])
            if stamp.tzinfo is not None:
                timestamps.append(f"{label} {stamp.astimezone(kst):%Y-%m-%d %H:%M:%S} KST")
        except (KeyError, TypeError, ValueError):
            continue
    timing = ""
    if job.get("queue_position") is not None:
        timing = f" · 대기 순서 {int(job['queue_position'])}"
    elif job.get("started_at") and job.get("created_at"):
        try:
            wait = dt.datetime.fromisoformat(job["started_at"]) - dt.datetime.fromisoformat(job["created_at"])
            timing = f" · 대기 {max(0, wait.total_seconds()):.1f}초"
        except (ValueError, TypeError):
            pass
    body = f"<p>요청자 <b>{html_escape(job.get('requested_by') or '기록 없음')}</b>{timing}</p>"
    if job.get("cancel_requested_at"):
        body += f"<p>취소 요청자 <b>{html_escape(job.get('cancel_requested_by') or '기록 없음')}</b></p>"
    if timestamps:
        body += "<p>" + html_escape(" · ".join(timestamps)) + "</p>"
    previous = job.get("retry_of")
    if isinstance(previous, str) and re.fullmatch(r"\d{8}-\d{6}-\d{4}", previous):
        body += f"<p>재시도 원본 <a href='/jobs/{previous}'>{previous}</a></p>"
    return f"<section class='job-trace' aria-label='작업 추적'><h3>작업 추적</h3>{body}</section>"


class JobStore:
    def __init__(self, root: Path):
        self.root = root
        self.jobs_dir = root / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def create(self, pipeline: str, *, package: str | None = None) -> dict[str, Any]:
        job_id = dt.datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + f"-{random.randrange(1000, 9999)}"
        job_dir = self.jobs_dir / job_id
        while True:
            try:
                job_dir.mkdir()
                break
            except FileExistsError:
                job_id = dt.datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + f"-{random.randrange(1000, 9999)}"
                job_dir = self.jobs_dir / job_id
        job = {
            "id": job_id,
            "pipeline": pipeline,
            "package": package,
            "status": "pending",
            "created_at": now(),
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "steps": [],
        }
        (job_dir / "log.txt").write_text("", encoding="utf-8")
        self.write(job)
        return job

    def path(self, job_id: str) -> Path:
        if not re.fullmatch(r"\d{8}-\d{6}-\d{4}", job_id):
            raise KeyError(job_id)
        return self.jobs_dir / job_id / "metadata.json"

    def log_path(self, job_id: str) -> Path:
        self.path(job_id)
        return self.jobs_dir / job_id / "log.txt"

    def read(self, job_id: str) -> dict[str, Any]:
        with self.lock:
            path = self.path(job_id)
            if not path.exists():
                raise KeyError(job_id)
            return json.loads(path.read_text(encoding="utf-8"))

    def write(self, job: dict[str, Any]) -> None:
        path = self.path(job["id"])
        with self.lock:
            # A worker may hold a snapshot from before a cancellation was requested.
            if path.exists() and not job.get("cancel_requested_at"):
                saved = self.read(job["id"])
                if saved.get("cancel_requested_at"):
                    for key in ("cancel_requested", "cancel_requested_at", "cancel_requested_by"):
                        if key in saved:
                            job[key] = saved[key]
            tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
            try:
                tmp.write_text(json.dumps(job, indent=2, sort_keys=True) + "\n", encoding="utf-8")
                # Windows readers in another CLI process can briefly hold the file.
                for attempt in range(6):
                    try:
                        tmp.replace(path)
                        break
                    except PermissionError:
                        if attempt == 5:
                            raise
                        time.sleep(0.01 * (attempt + 1))
            finally:
                tmp.unlink(missing_ok=True)

    def list(self) -> list[dict[str, Any]]:
        jobs = []
        for path in sorted(self.jobs_dir.glob("*/metadata.json"), reverse=True):
            try:
                with self.lock:
                    jobs.append(json.loads(path.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                continue
        return jobs


def append_log(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8", errors="replace") as handle:
        handle.write(text)


def log_chunk(path: Path, offset: int | None = None, limit: int = 65536) -> dict[str, Any]:
    with path.open("rb") as handle:
        size = path.stat().st_size
        start = max(0, size - limit) if offset is None else offset
        if start < 0 or start > size:
            raise CiError("log offset is out of range")
        handle.seek(start)
        data = handle.read(limit)
    if offset is None and start:
        while data and data[0] & 0xC0 == 0x80:
            start += 1
            data = data[1:]
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    text = decoder.decode(data, final=False)
    pending, _ = decoder.getstate()
    return {"text": text, "offset": start + len(data) - len(pending), "truncated": offset is None and start > 0}


def package_build_steps(config: CiConfig, package: str, job_id: str) -> list[Step]:
    # The package comes from the recipe catalog, never from a shell fragment.
    job_root = config.artifact_root / "jobs" / job_id
    profile = job_root / "package-profile.toml"
    profile.write_text(f'name = "web-{job_id}"\npackages = ["{package}"]\n', encoding="utf-8")
    return [Step(f"Build {package} and required dependencies", ki2build_cmd(
        config, "build", "--profile", str(profile),
        "--build-dir", str(job_root / "work"),
        "--packages-dir", str(job_root / "packages"),
        "--repo-dir", str(job_root / "repo"),
        "--source-cache", str(job_root / "sources"),
        "--rootfs-dir", str(job_root / "rootfs"),
    ))]


def run_step(config: CiConfig, step: Step, log_path: Path, cancel_event=None) -> int:
    if cancel_event is not None and cancel_event.is_set():
        raise ki2process.BuildCancelled('운영자가 빌드를 취소했습니다.')
    append_log(log_path, f"\n==> {step.name}\n")
    append_log(log_path, "+ " + shlex.join(step.command) + "\n")
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    pycache = config.artifact_root / "pycache"
    pycache.mkdir(parents=True, exist_ok=True)
    env["PYTHONPYCACHEPREFIX"] = str(pycache)
    proc = subprocess.Popen(
        step.command,
        cwd=config.repo_root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=(os.name == 'posix'),
    )
    watched = ki2process.watcher(proc, cancel_event) if cancel_event is not None else None
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            append_log(log_path, line)
        proc.wait()
    except BaseException:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        raise
    finally:
        proc.stdout.close()
        if watched:
            watched[0].set(); watched[1].join(timeout=5)
    if cancel_event is not None and cancel_event.is_set():
        raise ki2process.BuildCancelled('운영자가 빌드를 취소했습니다. 로그와 빌드 입력은 보존했습니다.')
    append_log(log_path, f"<== {step.name} exit={proc.returncode}\n")
    return proc.returncode


def run_job(config: CiConfig, store: JobStore, job_id: str, build_lock: threading.Lock | None = None,
            *, git_sources: GitSources | None = None, cancel_event=None) -> None:
    log_path = store.log_path(job_id)
    lock = build_lock or threading.Lock()
    with lock, ExitStack() as leases:
        with store.lock:
            job = store.read(job_id)
            if job["status"] != "pending":
                return
            job["status"] = "running"
            job["started_at"] = now()
            store.write(job)
        exit_code = 0
        interrupted = False
        step_meta = None
        try:
            if (config.artifact_root/'maintenance.json').exists():
                raise CiError('스토리지 유지보수 중입니다.')
            job['capacity']=leases.enter_context(ki2storage.capacity(
                ki2storage.build_request(config,job['pipeline'],job.get('package'))))
            store.write(job)
            if job.get("source", {}).get("kind") == "git-latest":
                if git_sources is None:
                    raise CiError("Git 최신 소스를 확인할 수 없습니다. 이전 소스로 대체하지 않습니다.")
                append_log(log_path, "HTTPS Git: fetching latest branch before build\n")
                record = git_sources.sync()
                root = store.jobs_dir / job_id / "source"
                job["source"] = git_sources.export(record["commit"], root)
                store.write(job)
                if job.get("package"):
                    validate_package(replace(config, repo_root=root), job["package"], engine_root=config.repo_root,
                                     catalog_state=json.loads((store.jobs_dir/job_id/'catalog.json').read_text(encoding='utf-8')) if job.get('catalog') else None)
            if job.get("source", {}).get("kind") == "git":
                config = replace(config, repo_root=store.jobs_dir / job_id / "source",
                                 publish_dir=store.jobs_dir / job_id / "publish")
                append_log(log_path, "Git source: " + job["source"]["commit"] + "\n")
            if job.get('catalog') and not job.get('update_plan'):
                import hashlib
                catalog_file = store.jobs_dir / job_id / 'catalog.json'
                if hashlib.sha256(catalog_file.read_bytes()).hexdigest() != job['catalog']['sha256']:
                    raise CiError('고정한 카탈로그의 해시가 변경되었습니다.')
                engine_file = store.jobs_dir / job_id / 'build-engine.py'
                if hashlib.sha256(engine_file.read_bytes()).hexdigest() != job['catalog']['engine_sha256']:
                    raise CiError('고정한 빌드 엔진의 해시가 변경되었습니다.')
                target = store.jobs_dir / job_id / 'source'
                Catalog(config.artifact_root / 'catalog', config.repo_root, load_ki2build_module(config.repo_root)).materialize(
                    config.repo_root, target, json.loads(catalog_file.read_text(encoding='utf-8')))
                (target / 'tools').mkdir(exist_ok=True)
                shutil.copy2(engine_file, target / 'tools/ki2build.py')
                config = replace(config, repo_root=target, publish_dir=store.jobs_dir / job_id / 'publish')
                append_log(log_path, 'Pinned web catalog r' + str(job['catalog']['revision']) + '\n')
            if not job.get('update_plan'):
                engine=load_ki2build_module(config.repo_root)
                recipes=engine.load_recipes(config.repo_root/'distro/recipes') if (config.repo_root/'distro/recipes').is_dir() else {}
                inputs=dict(schema='kiki-build-inputs-v1',build_version=ki2buildops.VERSION,job_id=job_id,
                            arch=config.arch,toolchain_id=config.toolchain_id,python=platform.python_version(),
                            runtime_image=os.environ.get('KIKI_BUILD_IMAGE_DIGEST','host environment'),
                            build_engine_sha256=ki2buildops.sha(Path(engine.__file__)),
                            source={k:v for k,v in job.get('source',{}).items() if k in ['kind','commit','archive_sha256','branch']},
                            web_catalog=job.get('catalog'),recipe_digests={n:r.digest for n,r in sorted(recipes.items())})
                for field in ("requested_by", "retry_of"):
                    if job.get(field):
                        inputs[field] = job[field]
                container=Path('/run/.containerenv')
                if container.is_file():
                    for line in container.read_text().splitlines():
                        if line.startswith('imageid='):inputs['runtime_image']=line.split('=',1)[1].strip('"')
                try:inputs['compiler']=subprocess.check_output([os.environ.get('CC','cc'),'--version'],text=True,timeout=5).splitlines()[0]
                except (OSError,subprocess.SubprocessError):inputs['compiler']='unavailable'
                from ki2catalog import atomic as save_inputs
                save_inputs(store.jobs_dir/job_id/'build-inputs.json',inputs)
                job['input_manifest_sha256']=ki2buildops.sha(store.jobs_dir/job_id/'build-inputs.json')
            if job.get('update_plan'):
                steps=[Step('Build pinned package update',python_cmd(config,str(Path(__file__).with_name('ki2updatebuild.py')),
                    '--plan','/update-inputs/'+job['update_plan']['id']+'.json','--expected',job['update_plan']['sha256'],
                    '--job-root',str(store.jobs_dir/job_id),'--repo-root','/update-backend','--jobs',str(config.jobs)))]
            else:
                steps = package_build_steps(config, job["package"], job_id) if job.get("package") else pipeline_steps(config, job["pipeline"])
            job["steps"] = [
                {"name": step.name, "command": step.command, "status": "pending", "started_at": None,
                 "finished_at": None, "exit_code": None, "allow_failure": step.allow_failure}
                for step in steps
            ]
            store.write(job)
            for step, step_meta in zip(steps, job["steps"]):
                step_meta.update(status="running", started_at=now())
                store.write(job)
                code = run_step(config, step, log_path, cancel_event) if cancel_event is not None else run_step(config, step, log_path)
                step_meta.update(finished_at=now(), exit_code=code, status="succeeded" if code == 0 else "failed")
                store.write(job)
                if code != 0 and not step.allow_failure:
                    exit_code = code
                    break
        except (Exception, KeyboardInterrupt) as exc:
            interrupted = isinstance(exc, KeyboardInterrupt)
            exit_code = 130 if interrupted else 1
            job["error"] = str(exc) or "Interrupted by operator"
            if step_meta is not None:
                step_meta.update(status="interrupted" if interrupted else "failed", finished_at=now(), exit_code=exit_code)
            append_log(log_path, f"\n[error] {job['error']}\n")
            if interrupted:
                raise
        finally:
            for remaining in job.get("steps", []):
                if remaining["status"] == "pending":
                    remaining["status"] = "skipped"
            with store.lock:
                job["exit_code"] = exit_code
                job["finished_at"] = now()
                cancelled = cancel_event is not None and cancel_event.is_set()
                if cancelled:
                    job.update(cancel_requested=True, exit_code=130)
                job["status"] = "cancelled" if cancelled else ("interrupted" if interrupted else ("succeeded" if exit_code == 0 else "failed"))
                if cancelled and step_meta is not None and step_meta['status'] in {'running','failed'}:
                    step_meta.update(status='cancelled', finished_at=now())
                store.write(job)


def load_ki2build_module(repo_root: Path):
    sys.path.insert(0, str(repo_root / "tools"))
    import ki2build  # type: ignore[import-not-found]

    return ki2build


def shell_script_paths(repo_root: Path) -> list[Path]:
    paths: list[Path] = []
    for root in ("distro", "tools", "deploy"):
        base = repo_root / root
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix == ".sh":
                paths.append(path)
                continue
            try:
                with path.open(encoding="utf-8", errors="ignore") as stream:
                    first = stream.readline(64)
            except OSError:
                continue
            if first.startswith(("#!/bin/sh", "#!/usr/bin/env sh", "#!/bin/bash", "#!/usr/bin/env bash")):
                paths.append(path)
    return sorted(set(paths))


@contextmanager
def scanner_cache(home):
    """Serialize managed scans and reclaim only disposable scanner DB files."""
    if not (home / ".ki2-managed-cache").is_file():
        yield
        return
    import fcntl

    with (home / ".scan.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            if shutil.disk_usage(home).free < 13 * 1024**3:
                for folder, names in (
                    ("grypedb/6", ("import.json", "last_update_check", "vulnerability.db")),
                    ("cache/db", ("metadata.json", "trivy.db")),
                ):
                    path = home / folder
                    if not path.exists() or path.resolve() != home.resolve() / folder:
                        continue
                    files = list(path.iterdir())
                    if any(p.name not in names or p.is_symlink() or not p.is_file()
                           or p.stat().st_nlink != 1 or p.is_mount() for p in files):
                        continue
                    for name in names:
                        (path / name).unlink(missing_ok=True)
                    print(f"[cache] reclaimed {folder} under 13 GiB free", flush=True)



def audit_release_inventory(home, grype, env, tmp):
    """Scan verified, pre-staged KI2 inventories without mounting any installer."""
    directory = home / "inventory"
    manifest = json.loads((directory / "verified.json").read_text())
    # Reuse hash-verified immutable media. Recheck the mutable stable index below.
    print("[inventory] snapshot verified at", dt.datetime.fromtimestamp(
        manifest["checked"], dt.timezone.utc).isoformat(), flush=True)
    import hashlib
    from collections import Counter
    results = {}
    failed = False
    for name in ("stable", "minimal", "gnome", "update"):
        item = manifest[name]
        bom = directory / (name + ".cdx.json")
        raw = bom.read_bytes()
        components = json.loads(raw)["components"]
        if (hashlib.sha256(raw).hexdigest() != item["sha256"] or
                not components or len(components) != item["verified"]):
            raise ValueError("inventory integrity error: " + name)
        if name == "stable":
            import urllib.request
            with urllib.request.urlopen("https://repo.kikios.kr/ki2/v1.3/stable/repo/index.x86_64.json",
                                        timeout=30) as response:
                if hashlib.sha256(response.read(8 << 20)).hexdigest() != item["source"]:
                    raise ValueError("stable index changed, refresh inventory")
        if item["sha256"] not in results:
            output = Path(tmp) / (name + ".json")
            with output.open("wb") as out:
                subprocess.run([grype, "sbom:" + str(bom), "-q", "-o", "json"],
                               env=env, stdout=out, check=True, timeout=900)
            matches = json.loads(output.read_text())["matches"]
            results[item["sha256"]] = Counter(m["vulnerability"]["severity"] for m in matches)
            for pkg, count in Counter(m["artifact"]["name"] for m in matches).most_common(8):
                print(f"[inventory] {name} {pkg} potential matches={count}", flush=True)
        counts = results[item["sha256"]]
        print(f"[inventory] {name} verified={len(components)} source={item['source']} "
              f"CPE candidates (review backports): {dict(counts)}", flush=True)
        failed |= bool(counts["High"] or counts["Critical"])
    return failed


def security_audit(repo_root: Path, *, strict_pins: bool = False) -> int:
    errors: list[str] = []
    warnings: list[str] = []

    print("KIKI security audit")
    print("===================")

    try:
        ki2build = load_ki2build_module(repo_root)
        recipes = ki2build.load_recipes(repo_root / "distro" / "recipes")
        unpinned = []
        for recipe in recipes.values():
            if recipe.source.get("type") == "url" and str(recipe.source.get("sha256", "")) in ki2build.PIN_PLACEHOLDERS:
                unpinned.append(recipe.name)
        if unpinned:
            message = f"unpinned source hashes: {', '.join(sorted(unpinned))}"
            if strict_pins:
                errors.append(message)
            else:
                warnings.append(message)
        print(f"recipes: {len(recipes)}")
    except Exception as exc:  # noqa: BLE001 - audit should report every failure.
        errors.append(f"recipe audit failed: {exc}")

    bash = shutil.which("bash")
    scripts = shell_script_paths(repo_root)
    print(f"shell scripts: {len(scripts)}")
    if bash:
        for script in scripts:
            proc = subprocess.run([bash, "-n", str(script)], cwd=repo_root, text=True, capture_output=True)
            if proc.returncode != 0:
                errors.append(f"shell syntax failed: {script.relative_to(repo_root)}\n{proc.stderr}")
    elif scripts:
        warnings.append("bash is not installed; shell syntax audit skipped")

    # Run each scanner independently so a failure never hides the other results.
    home = Path(os.environ.get("KI2_SECURITY_TOOLS", "/work/build/ki2ci/security-tools"))
    env = dict(os.environ, GOMAXPROCS="2", SYFT_CHECK_FOR_APP_UPDATE="false",
               GRYPE_CHECK_FOR_APP_UPDATE="false", PYTHONDONTWRITEBYTECODE="1")
    if home.is_dir():
        if (home / "go/bin/go").is_file():
            env["PATH"] = str(home / "go/bin") + os.pathsep + env["PATH"]
            env["GOTOOLCHAIN"] = "local"
            subprocess.run(["go", "version"], env=env, check=True)
        elif (home / ".ki2-managed-cache").is_file():
            errors.append("managed Go toolchain missing")
        env.update(TRIVY_CACHE_DIR=str(home / "cache"), GRYPE_DB_CACHE_DIR=str(home / "grypedb"))
    with scanner_cache(home), tempfile.TemporaryDirectory(prefix="ki2-audit-") as tmp:
        sbom = str(Path(tmp) / "source.json")
        commands = [
            ("shellcheck", ["-S", "error", "-f", "gcc",
                            *(str(p) for p in scripts if p.read_bytes().startswith(b"#!"))]),
            ("shellcheck", ["-S", "error", "-f", "gcc", "-s", "sh",
                            *(str(p) for p in scripts if not p.read_bytes().startswith(b"#!"))]),
            ("gosec", ["-quiet", "-severity", "high", "-fmt", "text", "./cmd/...", "./internal/..."]),
            ("govulncheck", ["./cmd/...", "./internal/..."]),
            ("bandit", ["-q", "-lll", "-f", "custom", "--msg-template",
                        "{relpath}:{line} {test_id} {severity}", "-r", "tools"]),
            ("pip-audit", ["--disable-pip", "--no-deps", "-r", "tools/requirements-oidc.txt"]),
            ("syft", ["dir:.", "-q", "-o", "syft-json=" + sbom]),
            ("grype", ["sbom:" + sbom, "-q", "--fail-on", "high"]),
            ("trivy", ["fs", "--quiet", "--scanners", "vuln", "--severity", "HIGH,CRITICAL",
                       "--exit-code", "1", "--skip-dirs", "build", "."]),
        ]
        for name, args in commands:
            if name == "shellcheck" and args[-1] in ("gcc", "sh"):
                continue
            path = next((str(p) for p in (home / "bin" / name, home / "scan/bin" / name)
                         if p.is_file()), shutil.which(name))
            if not path:
                errors.append("required scanner missing: " + name)
                continue
            if (home / ".ki2-managed-cache").is_file() and name in ("grype", "trivy"):
                db = home / ("grypedb/6/vulnerability.db" if name == "grype" else "cache/db/trivy.db")
                # Never start a second full DB download under disk pressure.
                minimum = 7 if name == "grype" else 4
                if db.exists() and shutil.disk_usage(home).free < minimum * 1024**3:
                    if time.time() - db.stat().st_mtime > 5 * 86400:
                        errors.append(f"{name}: cached DB stale under disk pressure")
                        continue
                    if name == "grype":
                        env["GRYPE_DB_AUTO_UPDATE"] = "false"
                    else:
                        args.insert(1, "--skip-db-update")
                    minimum = 2
                if shutil.disk_usage(home).free < minimum * 1024**3:
                    errors.append(f"{name}: insufficient DB space ({minimum} GiB required)")
                    continue
            print("[scan]", name, flush=True)
            try:
                result = subprocess.run([path, *args], cwd=repo_root, env=env, timeout=600)
                print(f"[scan] {name} exit={result.returncode}", flush=True)
                if result.returncode:
                    errors.append(f"{name}: findings or scan failure ({result.returncode})")
                if name == "grype" and (home / ".ki2-managed-cache").is_file():
                    try:
                        if audit_release_inventory(home, path, env, tmp):
                            errors.append("KI2/ISO high or critical CPE candidates require review")
                    except (KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError) as exc:
                        errors.append(f"release scan incomplete: {exc}")
                if name == "syft" and not json.loads(Path(sbom).read_text()).get("artifacts"):
                    errors.append("empty source SBOM")
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                errors.append(f"{name}: {exc}")

    package_root = repo_root / "dist" / "ki2" / "packages"
    if package_root.exists():
        manifests = list(package_root.rglob("*.ki2"))
        print(f"package artifacts: {len(manifests)}")
    else:
        warnings.append("no package artifact directory yet")

    for warning in warnings:
        print("warning:", warning)
    for error in errors:
        print("error:", error)
    return 1 if errors else 0


def relative_path(repo_root: Path, path: Path) -> str:
    try:
        return path.relative_to(repo_root).as_posix()
    except ValueError:
        return str(path)


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{size} B"


def read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def scanner_inventory() -> dict[str, list[str]]:
    tools = [
        "shellcheck",
        "gosec",
        "govulncheck",
        "trivy",
        "grype",
        "syft",
        "bandit",
        "pip-audit",
        "xorriso",
        "grub-mkrescue",
        "grub2-mkrescue",
        "gcc",
    ]
    return {
        "present": [tool for tool in tools if shutil.which(tool)],
        "missing": [tool for tool in tools if not shutil.which(tool)],
    }


def package_artifacts(config: CiConfig) -> dict[str, dict[str, Any]]:
    artifacts: dict[str, dict[str, Any]] = {}
    package_root = config.repo_root / "dist" / "ki2" / "packages" / config.arch
    if not package_root.exists():
        return artifacts

    ki2build = load_ki2build_module(config.repo_root)
    for path in sorted(package_root.glob("*.ki2")):
        try:
            # Display only. KI2 writes the manifest first. Avoid decompressing each
            # entire rootfs on every page view. Other layouts use the normal reader.
            with tarfile.open(path, "r:gz") as archive:
                first = archive.next()
                if first and first.name == "manifest.json" and first.isfile():
                    with archive.extractfile(first) as stream:
                        manifest = json.load(stream)
                else:
                    manifest = ki2build.read_package_manifest(path)
            if not isinstance(manifest, dict):
                continue
        except Exception:  # noqa: BLE001 - bad package artifacts should not break dashboard.
            continue
        name = manifest.get("name")
        if not name:
            continue
        artifacts[str(name)] = {
            "path": relative_path(config.repo_root, path),
            "size": path.stat().st_size,
            "size_display": format_size(path.stat().st_size),
            "build_key": manifest.get("build_key", ""),
            "built_at": manifest.get("built_at", ""),
            "file_count": manifest.get("payload", {}).get("file_count", len(manifest.get("files", []))),
        }
    return artifacts


def collect_packages(config: CiConfig) -> list[dict[str, Any]]:
    ki2build = load_ki2build_module(config.repo_root)
    recipes = Catalog(config.artifact_root/'catalog',config.repo_root,ki2build).recipes()
    artifacts = package_artifacts(config)
    packages = []
    for recipe in sorted(recipes.values(), key=lambda item: (item.tier, item.name)):
        source_type = recipe.source.get("type", "")
        sha = str(recipe.source.get("sha256", ""))
        pinned = source_type != "url" or sha not in ki2build.PIN_PLACEHOLDERS
        artifact = artifacts.get(recipe.name)
        packages.append(
            {
                "name": recipe.name,
                "version": recipe.version,
                "release": recipe.release,
                "tier": recipe.tier,
                "summary": recipe.summary,
                "license": recipe.license,
                "source_type": source_type,
                "pinned": pinned,
                "runtime_dependencies": recipe.dependencies.get("runtime", []),
                "build_dependencies": recipe.dependencies.get("build", []),
                "artifact": artifact,
                "built": artifact is not None,
            }
        )
    return packages


def collect_profiles(config: CiConfig) -> list[dict[str, Any]]:
    ki2build = load_ki2build_module(config.repo_root)
    recipes = ki2build.load_recipes(config.repo_root / "distro" / "recipes")
    profiles = []
    profile_root = config.repo_root / "distro" / "profiles"
    profile_paths = sorted([*profile_root.glob("*.toml"), *profile_root.glob("*.yaml"), *profile_root.glob("*.yml")])
    for path in profile_paths:
        profile = ki2build.load_profile(path)
        roots = list(profile.get("packages", []))
        if profile.get("prebuilt"):
            # These roots are supplied by signed package manifests, not the source recipe catalog.
            # Repository validation belongs to assembly/import; browsing a fresh Git tree must work without binaries.
            profiles.append({"name": profile["name"], "description": profile.get("description", ""),
                             "path": relative_path(config.repo_root, path), "roots": roots,
                             "runtime_count": None, "build_count": None, "runtime_plan": [], "build_plan": [],
                             "plan_status": "prebuilt_required"})
            continue
        runtime_plan = ki2build.dependency_closure(recipes, roots, config.arch, include_build_deps=False)
        build_plan = ki2build.dependency_closure(recipes, roots, config.arch, include_build_deps=True)
        profiles.append(
            {
                "name": profile["name"],
                "description": profile.get("description", ""),
                "path": relative_path(config.repo_root, path),
                "roots": roots,
                "runtime_count": len(runtime_plan),
                "build_count": len(build_plan),
                "runtime_plan": runtime_plan,
                "build_plan": build_plan,
            }
        )
    return profiles


def collect_artifacts(config: CiConfig) -> dict[str, Any]:
    package_root = config.repo_root / "dist" / "ki2" / "packages" / config.arch
    rootfs_root = config.repo_root / "dist" / "rootfs"
    iso_root = config.repo_root / "dist" / "iso"
    repo_index = config.repo_root / "dist" / "ki2" / "repo" / f"index.{config.arch}.json"
    publish_manifest = config.publish_dir / "manifest.json"

    packages = []
    if package_root.exists():
        for path in sorted(package_root.glob("*.ki2")):
            packages.append(
                {
                    "name": path.name,
                    "path": relative_path(config.repo_root, path),
                    "size": path.stat().st_size,
                    "size_display": format_size(path.stat().st_size),
                    "modified": dt.datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
                }
            )

    rootfs = []
    if rootfs_root.exists():
        for path in sorted(rootfs_root.iterdir()):
            if path.is_dir():
                rootfs.append({"name": path.name, "path": relative_path(config.repo_root, path)})

    isos = []
    disk_images = []
    if iso_root.exists():
        for path in sorted(iso_root.glob("*.iso")):
            isos.append(
                {
                    "name": path.name,
                    "path": relative_path(config.repo_root, path),
                    "size": path.stat().st_size,
                    "size_display": format_size(path.stat().st_size),
                    "modified": dt.datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
                }
            )
        for pattern in ("*.img", "*.vhdx"):
            for path in sorted(iso_root.glob(pattern)):
                disk_images.append(
                    {
                        "name": path.name,
                        "path": relative_path(config.repo_root, path),
                        "size": path.stat().st_size,
                        "size_display": format_size(path.stat().st_size),
                        "modified": dt.datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
                    }
                )

    index = read_json(repo_index)
    return {
        "packages": packages,
        "package_count": len(packages),
        "rootfs": rootfs,
        "isos": isos,
        "disk_images": disk_images,
        "repo_index": relative_path(config.repo_root, repo_index) if repo_index.exists() else None,
        "repo_package_count": len(index.get("packages", [])) if index else 0,
        "publish_dir": str(config.publish_dir),
        "publish_manifest": str(publish_manifest) if publish_manifest.exists() else None,
    }


def collect_security(config: CiConfig, *, packages=None) -> dict[str, Any]:
    if packages is None:
        packages = collect_packages(config)
    unpinned = [pkg["name"] for pkg in packages if not pkg["pinned"]]
    inventory = scanner_inventory()
    return {
        "unpinned_sources": unpinned,
        "unpinned_count": len(unpinned),
        "scanners_present": inventory["present"],
        "scanners_missing": inventory["missing"],
        "shell_scripts": [relative_path(config.repo_root, path) for path in shell_script_paths(config.repo_root)],
    }


def collect_overview(config: CiConfig, store: JobStore, *, jobs=None) -> dict[str, Any]:
    if jobs is None:
        jobs = store.list()
    status_counts = {status: 0 for status in JOB_STATUSES}
    for job in jobs:
        status_counts[job.get("status", "pending")] = status_counts.get(job.get("status", "pending"), 0) + 1
    packages = collect_packages(config)
    profiles = collect_profiles(config)
    artifacts = collect_artifacts(config)
    security = collect_security(config, packages=packages)
    return {
        "jobs": jobs[:8],
        "job_counts": status_counts,
        "package_count": len(packages),
        "built_package_count": sum(1 for pkg in packages if pkg["built"]),
        "profile_count": len(profiles),
        "artifact_package_count": artifacts["package_count"],
        "iso_count": len(artifacts["isos"]),
        "security": security,
        "config": {
            "arch": config.arch,
            "jobs": config.jobs,
            "toolchain_id": config.toolchain_id,
            "repo_root": str(config.repo_root),
            "artifact_root": str(config.artifact_root),
            "publish_dir": str(config.publish_dir),
        },
    }


def html_escape(value: Any) -> str:
    return html.escape(str(value))


def nav(active: str) -> str:
    items = [
        ("/", "Dashboard"),
        ("/jobs", "Jobs"),
        ("/packages", "Packages"),
        ('/package-groups', '패키지 그룹 관리'),
        ("/package-build", "Build KI2"),
        ("/kernel-build", "커널 빌드"),
        ("/profiles", "Profiles"),
        ("/artifacts", "Artifacts"),
        ("/security", "Security"),
        ('/assistant','Local LLM 보조'),
        ('/operations','운영·복구'),
        ("/deploy", "Deploy"),
        ("/git", "Git 소스 동기화"),
    ]
    return "<nav>" + "".join(
        f"<a class='{('active' if key == active else '')}' href='{href}'>{label}</a>" for href, label in items for key in [href]
    ) + "</nav>"


def metric(label: str, value: Any, tone: str = "", release: str = "", href: str = "") -> str:
    tag = "a" if href else "div"
    target = f" href='{html_escape(href)}'" if href else ""
    return f"<{tag}{target} class='metric {tone}' data-release='{html_escape(release)}'><div class='metric-value'>{html_escape(value)}</div><div class='metric-label'>{html_escape(label)}</div></{tag}>"


def build_history(jobs, today=None):
    """Group completed builds by Korean calendar day. Ignore unfinished work."""
    kst = dt.timezone(dt.timedelta(hours=9))
    today = today or dt.datetime.now(kst).date()
    days = {today - dt.timedelta(days=i): [0, 0] for i in reversed(range(14))}
    for job in jobs:
        if job.get("status") not in {"succeeded", "failed"}:
            continue
        try:
            end = dt.datetime.fromisoformat(job.get("finished_at"))
        except (ValueError, TypeError):
            continue
        if end.tzinfo and (day := end.astimezone(kst).date()) in days:
            days[day][int(job["status"] == "failed")] += 1
    peak = max(map(sum, days.values()))
    if not peak:
        return "<p class='muted'>최근 14일 동안 성공 또는 실패로 끝난 빌드가 없습니다.</p>"
    bars = []
    for day, (ok, failed) in days.items():
        label = f"{day} 성공 {ok}건, 실패 {failed}건"
        bars.append(f"<li title='{label}' aria-label='{label}'><b>{ok+failed}</b>"
                    f"<i style='height:{80*failed/peak:.2f}%'></i><i style='height:{80*ok/peak:.2f}%'></i>"
                    f"<time datetime='{day}'>{day.month}/{day.day}</time></li>")
    success, failure = map(sum, zip(*days.values()))
    return ("<ol class='tl-trend'>" + "".join(bars) + "</ol>"
            f"<div class='tl-legend'><b>성공 {success}건</b><b>실패 {failure}건</b></div>")


def render_page(title: str, body: str, *, active: str = "/", head: str = "") -> bytes:
    css = """
body{font-family:Segoe UI,Arial,sans-serif;margin:0;background:#f4f6f8;color:#1f252e}
header{background:#20242c;color:white;padding:18px 28px}
header h1{margin:0;font-size:22px;letter-spacing:0}
nav{display:flex;gap:4px;flex-wrap:wrap;background:#2a303a;padding:0 24px}
nav a{color:#dce3ee;text-decoration:none;padding:12px 13px;border-bottom:3px solid transparent}
nav a.active{color:white;border-bottom-color:#65a30d}
main{padding:24px;max-width:1280px;margin:auto;min-width:0}
h2{font-size:18px;margin:0 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}
.bar{display:flex;gap:10px;flex-wrap:wrap;margin:12px 0}
button,.button{border:0;background:#1f5fbf;color:white;padding:9px 12px;border-radius:6px;cursor:pointer;text-decoration:none;display:inline-block}
select{padding:9px 12px;border:1px solid #c5cbd5;border-radius:6px;background:white;min-width:280px;max-width:100%}
button.secondary,.button.secondary{background:#475467}
.panel{background:white;border:1px solid #d9dee7;border-radius:8px;padding:16px;margin:14px 0;overflow-x:auto}
.metric{background:white;border:1px solid #d9dee7;border-radius:8px;padding:14px;min-height:72px}
.metric-value{font-size:26px;font-weight:700;line-height:1.1}.metric-label{color:#667085;margin-top:5px;font-size:13px}
table{width:100%;border-collapse:collapse;background:white}
th,td{border-bottom:1px solid #e5e8ef;text-align:left;padding:10px;vertical-align:top}
th{font-size:12px;text-transform:uppercase;color:#667085;background:#fafbfc}
.status{font-weight:700}.succeeded{color:#16703a}.failed{color:#b42318}.running{color:#985a00}.pending{color:#4d5968}
.pill{display:inline-block;border:1px solid #d0d5dd;border-radius:999px;padding:2px 8px;margin:1px 3px 1px 0;background:#f9fafb;font-size:12px}
.bad{color:#b42318}.good{color:#16703a}.muted{color:#667085}
pre{white-space:pre-wrap;background:#10141b;color:#e8edf4;padding:14px;border-radius:8px;overflow:auto;max-height:70vh}
small{color:#667085}
label{align-self:center;font-weight:600}summary{cursor:pointer;font-weight:600;padding:8px 0}
details li{padding:6px 0}details code{display:block;overflow-wrap:anywhere;color:#667085;font-size:12px}
progress{width:100%;height:12px;accent-color:#1f5fbf}.cancelled,.interrupted,.skipped{color:#667085}
#live-log{min-height:160px}#job-error{overflow-wrap:anywhere}button:disabled{opacity:.55;cursor:wait}
@media(max-width:600px){main{padding:12px}header{padding:16px}nav{padding:0 8px}nav a{padding:10px 8px}select{min-width:0;width:100%}.bar{align-items:center}.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.metric-value{font-size:22px}}
"""
    return f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title><style>{css}</style>{head}<script src='/build-console.js' defer></script></head><body><header><h1>{html.escape(title)}</h1></header>{nav(active)}<main>{body}</main></body></html>".encode("utf-8")


class BuildServer:
    def __init__(self, config: CiConfig):
        self.config = config
        self.git = GitSources(config.artifact_root / "git", config.git_url, config.git_branch) if config.git_url else None
        self.lease = BuilderLease(config.artifact_root)
        self.store = JobStore(config.artifact_root)
        self.catalog = Catalog(config.artifact_root / 'catalog', config.repo_root, load_ki2build_module(config.repo_root))
        self.assistant = ki2assistant.Assistant(config.artifact_root/'assistant')
        self.queue: queue.Queue[str | None] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.closed = False
        self.cancel_events = {}
        # Pending jobs survive a restart; an interrupted build needs explicit retry.
        for job in sorted(self.store.list(), key=lambda item: (item["created_at"], item["id"])):
            if job["status"] == "running":
                job.update(status="interrupted", finished_at=now(), exit_code=1,
                           error="Build console stopped during execution; retry after checking the log.")
                for step in job.get("steps", []):
                    if step["status"] == "running":
                        step.update(status="interrupted", finished_at=now())
                    elif step["status"] == "pending":
                        step["status"] = "skipped"
                self.store.write(job)
            elif job["status"] == "pending":
                self.queue.put(job["id"])
        self.retention=ki2storage.Retention(self.store)
        self.retention.start()
        if not self.queue.empty():
            self._start_worker()

    def _start_worker(self) -> None:
        if self.worker is None:
            self.worker = threading.Thread(target=self._work, name="kiki-build-worker", daemon=True)
            self.worker.start()

    def _work(self) -> None:
        try:
            while True:
                job_id = self.queue.get()
                try:
                    if job_id is None or self.closed:
                        return
                    with self.store.lock:
                        event = self.cancel_events.setdefault(job_id, threading.Event())
                    try:
                        run_job(self.config, self.store, job_id, git_sources=self.git, cancel_event=event)
                    finally:
                        with self.store.lock:self.cancel_events.pop(job_id, None)
                finally:
                    self.queue.task_done()
        finally:
            self.lease.close()

    def close(self) -> None:
        with self.store.lock:
            self.closed = True
            self.retention.stop.set()
            if self.worker is not None:
                self.queue.put(None)
            else:
                self.lease.close()

    def _submit(self, pipeline: str, *, package: str | None = None, retry_of: str | None = None,
                source: str = "preserved", commit: str = "", catalog_state=None, catalog_engine=None,
                actor=None, catalog_revision=None) -> dict[str, Any]:
        with self.store.lock:
            if (self.config.artifact_root/'maintenance.json').exists():raise CiError('스토리지 유지보수 중입니다. 완료 후 다시 요청하세요.')
            if package and pipeline != "candidate" and catalog_state is None:
                catalog_state = self.catalog.current()
            if catalog_revision is not None and (
                    catalog_state is None or str(catalog_state["revision"]) != catalog_revision):
                raise CiError("웹 카탈로그가 변경되었습니다. 빌드 화면을 새로고침해 버전을 확인하세요.")
            try:
                preflight=ki2storage.preflight(ki2storage.build_request(self.config,pipeline,package))
            except (OSError,ValueError) as exc:
                raise CiError(str(exc)) from exc
            if self.closed:
                raise CiError("build console is shutting down")
            if source not in {"preserved", "git", "git-latest"}:
                raise CiError("지원하지 않는 빌드 소스입니다.")
            if source in {"git", "git-latest"}:
                if self.git is None:
                    raise CiError("Git 연동이 설정되지 않았습니다.")
                if pipeline not in {"smoke", "security", "package", "candidate"}:
                    raise CiError("Git 소스는 기본 검사·보안 검사·개별 패키지 빌드부터 사용할 수 있습니다.")
                try:
                    if source == "git-latest" and not commit:
                        commit = self.git.status().get("current", {}).get("commit", "")
                    self.git.record(commit)
                except GitError as exc:
                    raise CiError(str(exc)) from exc
            job = self.store.create(pipeline, package=package)
            if actor:
                job["requested_by"] = actor
            job["preflight"]=preflight
            if package and pipeline != "candidate":
                frozen = self.catalog.freeze(self.store.jobs_dir / job['id'], catalog_state, catalog_engine)
                if frozen:
                    job['catalog'] = frozen
            if source == "git-latest":
                job["source"] = {"kind": "git-latest", "branch": self.git.branch, "viewed_commit": commit}
                job["source_request"] = {"mode": "latest", "viewed_commit": commit}
            if source == "git":
                try:
                    job["source"] = self.git.export(commit, self.store.jobs_dir / job["id"] / "source")
                    if pipeline == "candidate":
                        root = self.store.jobs_dir / job["id"] / "source"
                        recipe = load_ki2build_module(self.config.repo_root).load_recipes(root/'distro/recipes').get(package)
                        if not recipe or not recipe.supports_arch(self.config.arch) or recipe.build.get("system") == "recorded-native":
                            raise CiError("고정 커밋에서 직접 빌드할 수 있는 레시피가 필요합니다.")
                        if (recipe.build.get("system") == "kernel") != (package in {"linux", "linux-kubernetes"}):
                            raise CiError("커널 전용 레시피를 확인하세요.")
                        if package == "linux" and any(re.search("kube|k8s", str(x), re.I) for x in recipe.build.get("config_fragments", [])):
                            raise CiError("Kubernetes 커널은 linux-kubernetes 별도 후보로만 빌드하세요.")
                    elif package:
                        validate_package(replace(self.config, repo_root=self.store.jobs_dir / job["id"] / "source"), package,
                                         engine_root=self.config.repo_root,catalog_state=catalog_state)
                except Exception as exc:
                    job.update(status="failed", finished_at=now(), exit_code=1, error=str(exc))
                    self.store.write(job)
                    raise CiError(str(exc)) from exc
            elif source == "preserved":
                job["source"] = {"kind": "preserved"}
            if retry_of:
                job["retry_of"] = retry_of
            self.store.write(job)
            self.queue.put(job["id"])
            self._start_worker()
            return job

    def job(self, job_id: str) -> dict[str, Any]:
        job = self.store.read(job_id)
        pending = sorted((item for item in self.store.list() if item["status"] == "pending"),
                         key=lambda item: (item["created_at"], item["id"]))
        ids = [item["id"] for item in pending]
        job["queue_position"] = ids.index(job_id) + 1 if job_id in ids else None
        return job

    def cancel(self, job_id: str, *, actor=None) -> dict[str, Any]:
        with self.store.lock:
            job = self.store.read(job_id)
            if job["status"] not in {"pending", "running"}:
                raise CiError("대기·실행 중인 빌드만 취소할 수 있습니다.")
            if job.get("cancel_requested_at"):
                return job
            job.update(cancel_requested=True, cancel_requested_at=now())
            if actor:
                job["cancel_requested_by"] = actor
            running = job["status"] == "running"
            if not running:
                job.update(status="cancelled", finished_at=now(), exit_code=None)
            self.store.write(job)
            if running:
                self.cancel_events.setdefault(job_id, threading.Event()).set()
            return job

    def retry(self, job_id: str, *, actor=None) -> dict[str, Any]:
        with self.store.lock:
            job = self.store.read(job_id)
            if job["status"] not in TERMINAL_STATUSES:
                raise CiError("wait until the job finishes before retrying")
            if job.get("update_plan"):
                return self.submit_update(job["update_plan"]["id"], job["update_plan"]["sha256"],
                                          actor=actor, retry_of=job_id)
            if job.get('catalog'):
                import hashlib
                for filename, key in [('catalog.json', 'sha256'), ('build-engine.py', 'engine_sha256')]:
                    if hashlib.sha256((self.store.jobs_dir / job_id / filename).read_bytes()).hexdigest() != job['catalog'][key]:
                        raise CiError('기존 고정 입력이 변경되어 재시도할 수 없습니다.')
            if job.get("package"):
                if job.get("source", {}).get("kind") not in {"git", "git-latest"}:
                    validate_package(self.config, job["package"])
            elif job["pipeline"] not in pipeline_names():
                raise CiError("pipeline is no longer available")
            return self._submit(job["pipeline"], package=job.get("package"), retry_of=job_id, actor=actor,
                                source=job.get("source", {}).get("kind", "preserved"),
                                commit=job.get("source", {}).get("commit", ""),
                                catalog_state=json.loads((self.store.jobs_dir / job_id / 'catalog.json').read_text(encoding='utf-8')) if job.get('catalog') else None,
                                catalog_engine=self.store.jobs_dir / job_id / 'build-engine.py' if job.get('catalog') else None)

    def submit(self, pipeline: str, *, source="preserved", commit="", actor=None) -> dict[str, Any]:
        if pipeline not in pipeline_names():
            raise CiError(f"unknown pipeline {pipeline!r}")
        return self._submit(pipeline, source=source, commit=commit, actor=actor)

    def submit_update(self, plan_id, expected, *, actor=None, retry_of=None):
        if (self.config.artifact_root/'maintenance.json').exists():raise CiError('스토리지 유지보수 중입니다. 완료 후 다시 요청하세요.')
        from ki2updatebuild import read_plan
        if not re.fullmatch('[a-f0-9]{32}',plan_id) or not re.fullmatch('[a-f0-9]{64}',expected):raise CiError('invalid update plan')
        try:plan=read_plan(Path('/update-inputs')/(plan_id+'.json'),expected)
        except (OSError,ValueError,KeyError) as error:raise CiError(str(error)) from error
        with self.store.lock:
            if self.closed:raise CiError('build console is shutting down')
            for existing in self.store.list():
                if existing.get('update_plan',{}).get('id')==plan_id and existing['status'] in {'pending','running'}:return existing
            preflight=ki2storage.preflight(ki2storage.build_request(self.config,'update'))
            job=self.store.create('update')
            if actor:
                job["requested_by"] = actor
            if retry_of:
                job["retry_of"] = retry_of
            job['preflight']=preflight
            job.update(update_plan={'id':plan['id'],'sha256':expected},source={'kind':'pinned-update','base':plan['base']})
            self.store.write(job);self.queue.put(job['id']);self._start_worker();return job

    def submit_package(self, name: str, *, source=None, commit="", actor=None, catalog_revision=None) -> dict[str, Any]:
        source = source or ("git-latest" if self.git else "preserved")
        if source == "git-latest":
            if not self.git:
                raise CiError("Git 연동이 설정되지 않았습니다.")
            # Validate against the displayed catalog now, then against the actual fetched commit in the worker.
            commit = commit or self.git.status().get("current", {}).get("commit", "")
            validate_package(self.git_catalog(commit), name, engine_root=self.config.repo_root)
        elif source != "git":
            validate_package(self.config, name)
        return self._submit("package", package=name, source=source, commit=commit,
                            actor=actor, catalog_revision=catalog_revision)

    def git_catalog(self, commit):
        if not self.git:
            raise CiError("Git 연동이 설정되지 않았습니다.")
        try:
            self.git.record(commit)
            # Serialize catalogue extraction with job submissions, without a network fetch.
            with self.store.lock:
                root = self.config.artifact_root / "git" / "catalogs" / commit
                if not root.exists():
                    temp = root.with_name("pending-" + uuid.uuid4().hex)
                    self.git.export(commit, temp)
                    temp.rename(root)
                return replace(self.config, repo_root=root)
        except (GitError, OSError) as exc:
            raise CiError(str(exc)) from exc


def validate_package(config: CiConfig, name: str, *, engine_root=None, catalog_state=None) -> None:
    try:
        engine=load_ki2build_module(engine_root or config.repo_root)
        recipes = Catalog(config.artifact_root/'catalog',config.repo_root,engine).recipes(state=catalog_state)
    except (ValueError, OSError, RuntimeError) as exc:
        raise CiError("패키지 명세를 읽지 못했습니다. 소스와 명세 형식을 확인하세요.") from exc
    recipe = recipes.get(name)
    if recipe is None or not recipe.supports_arch(config.arch):
        raise CiError("select a supported package from the recipe catalog")
    if recipe.build.get('system')=='recorded-native':
        raise CiError('이 패키지는 별도 native SDK 파이프라인을 사용합니다. 전체 소스 명세와 native 빌드 안내를 확인하세요.')


def pipeline_plan(config: CiConfig, name: str) -> list[dict[str, Any]]:
    return [{"name": step.name, "command": step.command, "allow_failure": step.allow_failure}
            for step in pipeline_steps(config, name)]


def make_handler(server: BuildServer):
    class Handler(BaseHTTPRequestHandler):
        def send_error(self, code, message=None, explain=None):
            if message and not message.isascii():
                body = render_page("요청을 처리할 수 없습니다", "<div class='panel'><p>" + html_escape(message) + "</p></div>")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
                return
            super().send_error(code, message, explain)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/git":
                self.send_json(server.git.status() if server.git else {"enabled": False})
                return
            if parsed.path == "/git":
                state = server.git.status() if server.git else {"enabled": False}
                self.send_html(render_page("Git 소스 동기화", git_page(state), active="/git",
                                           head="<meta http-equiv='refresh' content='3'>" if state.get("busy") else ""))
                return
            if parsed.path == "/favicon.ico":
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
                return
            if parsed.path == "/build-console.js":
                body = Path(__file__).with_name("ki2ci_ui.js").read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == '/catalog-ui.js':
                body=Path(__file__).with_name('ki2catalog_ui.js').read_bytes()
                self.send_response(200);self.send_header('Content-Type','text/javascript; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
            if parsed.path == '/catalog-ui.css':
                body=Path(__file__).with_name('ki2catalog_ui.css').read_bytes()
                self.send_response(200);self.send_header('Content-Type','text/css; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
            if parsed.path == "/api/plan":
                name = urllib.parse.parse_qs(parsed.query).get("pipeline", [""])[0]
                try:
                    self.send_json(pipeline_plan(server.config, name))
                except CiError as exc:
                    self.send_error(HTTPStatus.BAD_REQUEST, str(exc))
                return
            log_match = re.fullmatch(r"/api/jobs/(\d{8}-\d{6}-\d{4})/log", parsed.path)
            if log_match:
                try:
                    server.store.read(log_match[1])
                    value = urllib.parse.parse_qs(parsed.query).get("offset", [None])[0]
                    self.send_json(log_chunk(server.store.log_path(log_match[1]), int(value) if value is not None else None))
                except KeyError:
                    self.send_error(HTTPStatus.NOT_FOUND, "job not found")
                except (ValueError, CiError) as exc:
                    self.send_error(HTTPStatus.BAD_REQUEST, str(exc))
                return
            artifact_match = re.fullmatch(r"/jobs/(\d{8}-\d{6}-\d{4})/artifacts/([A-Za-z0-9_.-]+\.ki2)", parsed.path)
            inputs_match=re.fullmatch(r'/jobs/(\d{8}-\d{6}-\d{4})/inputs',parsed.path)
            if inputs_match:
                try:
                    job=server.store.read(inputs_match[1]);file=server.store.jobs_dir/job['id']/'build-inputs.json'
                    if not job.get('input_manifest_sha256') or ki2buildops.sha(file)!=job['input_manifest_sha256']:raise ValueError('빌드 입력 명세를 확인할 수 없습니다.')
                    self.send_json(json.loads(file.read_text(encoding='utf-8')))
                except (KeyError,ValueError,OSError) as exc:self.send_error(404,str(exc))
                return
            if artifact_match:
                job_id, filename = artifact_match.groups()
                try:
                    job = server.store.read(job_id)
                except KeyError:
                    job = {}
                if not job.get("package"):
                    self.send_error(HTTPStatus.NOT_FOUND, "artifact not found")
                    return
                artifact = server.store.jobs_dir / job_id / "packages" / server.config.arch / filename
                if not artifact.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "artifact not found")
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
                self.send_header("Content-Length", str(artifact.stat().st_size))
                self.end_headers()
                with artifact.open("rb") as source:
                    shutil.copyfileobj(source, self.wfile)
                return
            if parsed.path == "/":
                self.send_html(self.dashboard_page())
                return
            if parsed.path in ("/api/clock", "/api/clock-watch.js", "/api/audit-status", "/api/audit-watch.js"):
                if self.headers.get("X-KIKI-Role") != "admin":
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                if parsed.path == "/api/audit-status":
                    self.send_json(ki2audit_view.status(server.config.artifact_root))
                elif parsed.path == "/api/clock":
                    self.send_json(ki2clock_view.status())
                else:
                    body = (ki2audit_view.SCRIPT if parsed.path == "/api/audit-watch.js" else ki2clock_view.SCRIPT).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/javascript; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                return
            if parsed.path == "/jobs":
                self.send_html(self.jobs_page())
                return
            if parsed.path == "/packages":
                self.send_html(self.packages_page(urllib.parse.parse_qs(parsed.query).get('q', [''])[0]))
                return
            if parsed.path=='/kernel-livepatch':
                self.send_html(render_page('커널 라이브 패치 시험 준비',ki2planning.kernel_page(server.config.repo_root/'tools/gnome_native/installed-kernel.config'),active='/assistant'));return
            if parsed.path=='/assistant':
                self.send_html(render_page('Local LLM 보조',ki2assistant.page(server.assistant,server.store.list(),selected=urllib.parse.parse_qs(parsed.query).get('job',[''])[0],selected_package=urllib.parse.parse_qs(parsed.query).get('package',[''])[0]),active='/assistant'));return
            if parsed.path.startswith('/assistant/reports/'):
                try:result=server.assistant.report(parsed.path.removeprefix('/assistant/reports/'))
                except (OSError,ValueError):self.send_error(404,'report not found');return
                self.send_html(render_page('Local LLM 답변',ki2assistant.page(server.assistant,server.store.list(),result),active='/assistant'));return
            if parsed.path in ['/api/build-contract','/api/build-health']:
                self.send_json(ki2buildops.CONTRACT if parsed.path.endswith('contract') else ki2buildops.health(server.config.artifact_root));return
            if parsed.path in {'/source-manifest','/api/source-manifest'}:
                path=server.config.repo_root/ki2sources.DEFAULT
                if not path.is_file():self.send_error(404,'Source manifest unavailable');return
                manifest=json.loads(path.read_text(encoding='utf-8'))
                if parsed.path.startswith('/api/'):
                    self.send_json(manifest);return
                query=urllib.parse.parse_qs(parsed.query).get('q',[''])[0][:200]
                self.send_html(render_page('전체 소스 명세',ki2sources.page(manifest,query),active='/operations'));return
            if parsed.path in ('/operations/storage','/api/storage','/api/storage/preview'):
                try:
                    if parsed.path=='/api/storage':
                        self.send_json(ki2storage.dashboard(server.config))
                    elif parsed.path=='/api/storage/preview':
                        self.send_json(server.retention.preview())
                    else:
                        admin=self.headers.get('X-KIKI-Role')=='admin'
                        self.send_html(render_page('보존·정리 및 복구',ki2storage.preview_html(server.retention,admin),active='/operations'))
                except (OSError,ValueError,KeyError):
                    self.send_error(409,'저장 상태 확인 실패 · 정리를 수행하지 않습니다.')
                return
            if parsed.path=='/operations':
                health=ki2buildops.health(server.config.artifact_root)
                body="<div class='panel'><h2>KIKI Build "+ki2buildops.VERSION+"</h2><p><a href='/api/build-contract'>지원 범위·호환성 명세 JSON</a> · <a href='/source-manifest'>전체 소스 명세</a> · <a href='/operations/storage'>보존·정리 미리보기 및 복구</a></p></div>"
                try:body+=ki2storage.dashboard_html(server.config)
                except (OSError,ValueError):body+="<p>볼륨 또는 저장 공간 정책을 확인하세요.</p>"
                body+="<div class='panel'><h2>백업·새 서버 복원</h2><p>작업이 없는 유지보수 시간에 상태와 서명 키를 접근 제한된 저장장치에 백업하세요. 복원 대상은 새 빈 경로여야 합니다. 계정은 유지하고 복원된 로그인 세션은 종료합니다.</p><pre>python3 tools/ki2buildops.py doctor --root STATE_ROOT\npython3 tools/ki2buildops.py backup --component catalog=CATALOG_DIR --component jobs=JOBS_DIR --component release=RELEASE_STORE --component auth=AUTH_STATE --output BACKUP_VOLUME/kiki-state.tar.gz\npython3 tools/ki2buildops.py restore --archive BACKUP_VOLUME/kiki-state.tar.gz --destination NEW_STATE_ROOT</pre><p>백업에는 비공개 키와 계정 정보가 포함될 수 있습니다. 외부 공개 저장소에 게시하지 마세요. 임시 빌드 작업 디렉터리는 제외하며 소스·런타임은 고정 버전으로 다시 준비합니다.</p></div>"
                body += (f"<section class='panel' id='tl-capacity' data-free='{health['free_bytes']}' hidden>"
                         "<h2>빌드 공간 계산</h2><label>예상 최대 임시 공간 (GiB) "
                         "<input type='number' min='0.1' step='0.1' required></label> "
                         "<output></output><p>현재 빌드 볼륨 기준이며 작업을 예약하거나 파일을 정리하지 않습니다.</p></section>")
                body+=ki2autobackup.page(server.config.artifact_root/'backup-status.json')
                body+="<p><a href='/releases/validation'>릴리즈 검증 결과 통합</a></p>"
                self.send_html(render_page('운영·복구',body,active='/operations'));return
            if parsed.path in {'/package-groups', '/package-groups/edit', '/package-groups/history', '/packages/edit', '/packages/new', '/package-groups/export', '/api/package-groups'}:
                query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                try:
                    if parsed.path in {'/package-groups/export', '/api/package-groups'}:
                        state = server.catalog.current()
                        if query.get('revision'):
                            revision = query['revision']
                            if not re.fullmatch(r'0|[1-9][0-9]{0,8}', revision):
                                raise ValueError('리비전 형식을 확인하세요.')
                            state = json.loads((server.catalog.root / 'revisions' / (revision + '.json')).read_text(encoding='utf-8'))
                        self.send_json(state['catalog'] if query.get('kind') == 'groups' else state)
                    else:
                        body = (ki2catalog_views.package_new(server.catalog) if parsed.path=='/packages/new' else ki2catalog_views.group_edit(server.catalog, query.get('id', '')) if parsed.path.endswith('/edit') and parsed.path.startswith('/package-groups')
                                else ki2catalog_views.metadata_edit(server.catalog, query.get('name', '')) if parsed.path == '/packages/edit'
                                else ki2catalog_views.history_page(server.catalog) if parsed.path.endswith('/history')
                                else ki2catalog_views.groups_page(server.catalog, query))
                        self.send_html(render_page('새 패키지 등록' if parsed.path=='/packages/new' else '패키지 상세' if parsed.path=='/packages/edit' else 'KIKI 패키지 그룹·메타정보 관리', body, active='/packages' if parsed.path.startswith('/packages') else '/package-groups'))
                except (ValueError, OSError) as exc:
                    self.send_html(render_page('카탈로그 오류', '<p>' + html_escape(exc) + "</p><a href='/package-groups'>그룹 목록으로</a>", active='/package-groups'))
                return
            if parsed.path in {"/package-build", "/kernel-build"}:
                query = urllib.parse.parse_qs(parsed.query)
                try:
                    self.send_html(self.package_build_page(query.get("source", [None])[0], query.get("commit", [""])[0],
                                                          kernel=parsed.path == "/kernel-build",selected=query.get('package',[''])[0]))
                except CiError as exc:
                    self.send_error(HTTPStatus.BAD_REQUEST, str(exc))
                return
            if parsed.path == "/profiles":
                self.send_html(self.profiles_page())
                return
            if parsed.path == "/artifacts":
                self.send_html(self.artifacts_page())
                return
            if parsed.path == "/security":
                self.send_html(self.security_page())
                return
            if parsed.path == "/deploy":
                self.send_html(self.deploy_page())
                return
            if parsed.path == "/api/jobs":
                self.send_json(server.store.list())
                return
            if parsed.path == "/api/overview":
                self.send_json(collect_overview(server.config, server.store))
                return
            if parsed.path == "/api/packages":
                self.send_json(collect_packages(server.config))
                return
            if parsed.path == "/api/profiles":
                self.send_json(collect_profiles(server.config))
                return
            if parsed.path == "/api/artifacts":
                self.send_json(collect_artifacts(server.config))
                return
            if parsed.path == "/api/security":
                self.send_json(collect_security(server.config))
                return
            if parsed.path.startswith("/jobs/"):
                job_id = parsed.path.removeprefix("/jobs/")
                try:
                    self.send_html(self.job_page(job_id))
                except KeyError:
                    self.send_error(HTTPStatus.NOT_FOUND, "job not found")
                return
            if parsed.path.startswith("/api/jobs/"):
                job_id = parsed.path.removeprefix("/api/jobs/")
                try:
                    self.send_json(server.job(job_id))
                except KeyError:
                    self.send_error(HTTPStatus.NOT_FOUND, "job not found")
                return
            self.send_error(HTTPStatus.NOT_FOUND, "not found")

        def do_POST(self) -> None:  # noqa: N802
            action = re.fullmatch(r"/jobs/(\d{8}-\d{6}-\d{4})/(retry|cancel)", self.path)
            if self.path not in {"/operations/storage", "/jobs", "/package-build", "/kernel-build", "/git/sync", "/candidate-build", "/package-update-build", '/package-groups/save', '/package-groups/restore', '/packages/metadata', '/packages/register','/assistant/settings','/assistant/analyze','/assistant/draft','/assistant/metadata','/assistant/plan'} and not action:
                self.send_error(HTTPStatus.NOT_FOUND, "not found")
                return
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
                self.send_error(HTTPStatus.FORBIDDEN, "cross-origin submission denied")
                return
            if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
                self.send_error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "form data required")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if not 0 < length <= (65536 if self.path in {'/package-groups/save', '/packages/metadata','/packages/register','/assistant/draft'} else 4096):
                self.send_error(HTTPStatus.BAD_REQUEST, "invalid form size")
                return
            body = self.rfile.read(length).decode("utf-8")
            data = urllib.parse.parse_qs(body)
            pipeline = data.get("pipeline", [""])[0]
            actor = self.headers.get("X-KIKI-Actor", "")
            if (self.headers.get("X-KIKI-Role") not in {"admin", "operator"}
                    or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", actor)):
                actor = None
            try:
                if self.path=='/operations/storage':
                    if self.headers.get('X-KIKI-Role')!='admin' or not self.headers.get('X-KIKI-Actor') or not origin:
                        self.send_error(403,'관리자 인증이 필요합니다.')
                        return
                    fields={k:v[0] for k,v in data.items()}
                    actor=self.headers['X-KIKI-Actor']
                    try:
                        if fields.get('confirm')!='yes':raise ValueError('실행 확인이 필요합니다.')
                        if fields.get('action')=='backup':
                            ki2storage.web_backup(server.retention,fields.get('token'),actor)
                        elif fields.get('action')=='drill':
                            server.retention.drill(fields.get('token'),actor)
                        else:
                            server.retention.change(fields.get('action'),fields,actor)
                    except (OSError,KeyError) as exc:
                        raise ValueError('저장 상태가 변경되었거나 접근할 수 없습니다.') from exc
                    self.send_response(303)
                    self.send_header('Location','/operations/storage')
                    self.end_headers()
                    return
                if self.path.startswith('/assistant/'):
                    form={k:v[0] for k,v in data.items()};result=None;error=''
                    try:
                        if self.path=='/assistant/settings':server.assistant.configure(form)
                        elif self.path=='/assistant/analyze':
                            job=server.store.read(form.get('job',''));file=server.store.log_path(job['id'])
                            with file.open('rb') as stream:stream.seek(max(0,file.stat().st_size-131072));context=stream.read().decode('utf-8',errors='replace')
                            result=server.assistant.complete('analyze',context,job['id'])
                        elif self.path in {'/assistant/metadata','/assistant/plan'}:
                            task=self.path.rsplit('/',1)[1]
                            with server.catalog.lock:planning=ki2planning.context(server.catalog,form.get('package',''),form.get('target',''))
                            prompt=dict(planning);prompt['affected']=prompt['affected'][:40]
                            prompt['affected_total']=len(planning['affected'])
                            result=server.assistant.complete(task,json.dumps(prompt,ensure_ascii=False))
                            result['planning']=planning
                            ki2catalog.atomic(server.assistant.root/'reports'/(result['id']+'.json'),result)
                        else:
                            if not 1<=len(form.get('description',''))<=6000:raise ValueError('레시피 초안 요청을 1~6000자로 입력하세요.')
                            result=server.assistant.complete('draft',form['description'])
                    except (ValueError,KeyError) as exc:error=str(exc)
                    self.send_html(render_page('Local LLM 보조',ki2assistant.page(server.assistant,server.store.list(),result,error),active='/assistant'));return
                if self.path in {'/package-groups/save', '/package-groups/restore', '/packages/metadata', '/packages/register'}:
                    values = {k: v[0] for k, v in data.items()}
                    values['_actor'] = self.headers.get('X-KIKI-Actor', 'local')
                    if self.path == '/package-groups/save':
                        draft=server.catalog.group(values)
                    elif self.path == '/packages/register':
                        draft=server.catalog.register(values)
                    elif self.path == '/package-groups/restore':
                        server.catalog.restore(values)
                    else:
                        server.catalog.metadata(values)
                    if values.get('action')=='preview' and self.path in {'/package-groups/save','/packages/register'}:
                        self.send_html(render_page('저장 전 검토',ki2catalog_views.preview_page(values,draft,self.path),active='/package-groups' if self.path.startswith('/package-groups') else '/packages'));return
                    self.send_response(HTTPStatus.SEE_OTHER)
                    self.send_header('Location', '/packages/edit?name=' + urllib.parse.quote(values['name']) if self.path in {'/packages/metadata','/packages/register'} else '/package-groups')
                    self.end_headers()
                    return
                elif self.path == "/git/sync":
                    if not server.git:
                        raise CiError("Git 연동이 설정되지 않았습니다.")
                    server.git.start_sync()
                    self.send_response(HTTPStatus.SEE_OTHER)
                    self.send_header("Location", "/git")
                    self.end_headers()
                    return
                elif self.path == '/candidate-build':
                    package = data.get('package', [''])[0]
                    commit = data.get('commit', [''])[0]
                    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._+-]{0,95}', package) or not re.fullmatch('[a-f0-9]{40}', commit):
                        raise CiError('패키지 이름과 고정 Git 커밋이 필요합니다.')
                    job = server._submit('candidate', package=package, source='git', commit=commit, actor=actor)
                elif self.path=='/package-update-build':
                    job=server.submit_update(data.get('plan',[''])[0],data.get('sha256',[''])[0],actor=actor)
                elif action:
                    job = (server.retry(action[1], actor=actor) if action[2] == "retry"
                           else server.cancel(action[1], actor=actor))
                else:
                    package_request = self.path in {"/package-build", "/kernel-build"}
                    source = data.get("source", ["git-latest" if package_request and server.git else "preserved"])[0]
                    commit = data.get("commit", [""])[0]
                    if self.path == "/kernel-build" and source not in {"git", "git-latest"}:
                        raise CiError("커널 빌드는 Git 소스를 사용해야 합니다.")
                    package = "linux" if self.path == "/kernel-build" else data.get("package", [""])[0]
                    job = (server.submit_package(package, source=source, commit=commit, actor=actor,
                                                 catalog_revision=data.get("catalog_revision", [None])[0])
                           if package_request else server.submit(pipeline, source=source, commit=commit, actor=actor))
            except KeyError:
                self.send_error(HTTPStatus.NOT_FOUND, "job not found")
                return
            except (CiError, GitError) as exc:
                self.send_error(HTTPStatus.BAD_REQUEST, str(exc))
                return
            except ValueError as exc:
                if self.path in {'/package-groups/save','/packages/register'} and not isinstance(exc,Conflict):
                    form={k:v[0] for k,v in data.items()}
                    body=ki2catalog_views.package_new(server.catalog,form,str(exc)) if self.path=='/packages/register' else ki2catalog_views.group_edit(server.catalog,form.get('id','') if form.get('create')!='yes' else '',form,str(exc))
                    self.send_html(render_page('입력 내용을 확인하세요',body,active='/packages' if self.path=='/packages/register' else '/package-groups'));return
                payload = render_page('저장하지 못했습니다', '<div class="panel"><h2>저장하지 못했습니다</h2><p>' + html_escape(exc) + "</p><p>브라우저의 뒤로 가기로 입력값을 확인하세요. 동시 변경이 있었다면 새로고침이 필요합니다.</p><a href='/package-groups'>그룹 목록</a> · <a href='/packages'>패키지 목록</a></div>")
                self.send_response(HTTPStatus.CONFLICT if isinstance(exc, Conflict) else HTTPStatus.BAD_REQUEST)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers(); self.wfile.write(payload)
                return
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", f"/jobs/{job['id']}")
            self.end_headers()

        def send_json(self, data: Any) -> None:
            body = json.dumps(data, indent=2, sort_keys=True).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_html(self, body: bytes) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def pipeline_forms(self) -> str:
            options = "".join(f"<option value='{name}'>{name}</option>" for name in pipeline_names())
            return (
                "<p class='muted'>One build runs at a time, in submission order. Compiler parallelism: "
                f"{server.config.jobs}. Select a pipeline to preview its steps.</p>"
                "<form method='post' action='/jobs' data-build-plan><div class='bar'>"
                f"<label for='pipeline'>Pipeline</label><select id='pipeline' name='pipeline'>{options}</select>"
                "<button type='submit'>Queue build</button></div>"
                "<details open><summary>Execution plan</summary><ol data-plan-steps><li>Loading plan…</li></ol></details>"
                "<p data-plan-error role='status' class='bad'></p></form>"
            )

        def jobs_table(self, limit: int | None = None, *, jobs=None) -> str:
            rows = []
            if jobs is None:
                jobs = server.store.list()
            if limit is not None:
                jobs = jobs[:limit]
            for job in jobs:
                status = html.escape(job["status"])
                rows.append(
                    f"<tr data-job-state='{status}'>"
                    f"<td><a href='/jobs/{html.escape(job['id'])}'>{html.escape(job['id'])}</a></td>"
                    f"<td>{html.escape(job.get('package') or job['pipeline'])}</td>"
                    f"<td class='status {status}'>{status}</td>"
                    f"<td><small>{html.escape(str(job.get('created_at')))}</small></td>"
                    "</tr>"
                )
            if not rows:
                rows.append("<tr><td colspan='4' class='muted'>No jobs yet</td></tr>")
            return "<table><tr><th>Job</th><th>Pipeline</th><th>Status</th><th>Created</th></tr>" + "".join(rows) + "</table>"

        def dashboard_page(self) -> bytes:
            jobs = server.store.list()
            overview = collect_overview(server.config, server.store, jobs=jobs)
            security = overview["security"]
            disk = ki2buildops.health(server.config.artifact_root)
            free = disk["free_bytes"] / 1024**3
            total = disk["total_bytes"] / 1024**3
            counts = overview["job_counts"]
            body = (
                "<div class='panel tl-summary'>"
                + metric("Running builds", counts["running"], href="/jobs?status=running")
                + metric("Queued builds", counts["pending"], href="/jobs?status=pending")
                + metric("보관 이력 중 실패", counts["failed"], "bad" if counts["failed"] else "", href="/jobs?status=failed")
                + metric("빌드 볼륨 여유", f"{free:,.1f} GiB", href="/operations")
                + metric("소스 레시피", overview["package_count"], href="/packages")
                + metric("보관 패키지", '—', release='packages', href="/versions")
                + metric("Profiles", overview["profile_count"], href="/profiles")
                + metric("완료 ISO", '—', release='isos', href="/iso-build")
                + "</div>"
                + (ki2clock_view.panel() + ki2audit_view.panel(server.config.artifact_root) if getattr(self, "headers", {}).get("X-KIKI-Role") == "admin" else "")
                + "<div class='tl-dashboard'><div><div class='panel'><h2>최근 14일 빌드 결과 · 한국시간</h2>"
                + build_history(jobs) + "</div>"
                + "<div class='panel'><h2>Recent Jobs</h2>"
                + self.jobs_table(limit=8, jobs=jobs)
                + "<a href='/jobs?status=failed'>실패한 작업 보기</a></div></div>"
                + "<div><!--release-overview--><div class='panel'><h2>빌드 서버</h2>"
                + f"<p>전체 {total:,.1f} GiB 중 {free:,.1f} GiB 여유</p>"
                + f"<progress aria-label='빌드 볼륨 사용량' max='{disk['total_bytes']}' value='{disk['total_bytes']-disk['free_bytes']}'></progress>"
                + (f"<p class='bad'>{html_escape(disk['warning'])}</p>" if disk["warning"] else "")
                + "<p><a href='/operations'>저장 공간 및 복구</a></p>"
                + metric("Unpinned", security["unpinned_count"], "bad" if security["unpinned_count"] else "good")
                + "<p><a href='/security'>검증 현황</a></p></div>"
                + "<div class='panel'><h2>Pipelines</h2>" + self.pipeline_forms() + "</div></div></div>"
                + "<div class='panel'><h2>Builder</h2>"
                + "<table>"
                + f"<tr><th>Arch</th><td>{html_escape(overview['config']['arch'])}</td></tr>"
                + f"<tr><th>Jobs</th><td>{html_escape(overview['config']['jobs'])}</td></tr>"
                + f"<tr><th>Toolchain</th><td>{html_escape(overview['config']['toolchain_id'])}</td></tr>"
                + f"<tr><th>Repo Root</th><td>{html_escape(overview['config']['repo_root'])}</td></tr>"
                + f"<tr><th>Publish Dir</th><td>{html_escape(overview['config']['publish_dir'])}</td></tr>"
                + "</table></div>"
            )
            return render_page("KIKI Operations Dashboard", body, active="/")

        def jobs_page(self) -> bytes:
            filters = ("<div class='tl-job-filter' hidden><label>작업 상태 <select><option value=''>전체</option>"
                       + "".join(f"<option value='{status}'>{status}</option>" for status in sorted(JOB_STATUSES))
                       + "</select></label><input type='search' aria-label='작업 검색' placeholder='작업 ID 또는 패키지'>"
                       + "<output></output></div>")
            body = ("<div class='panel'><h2>Jobs</h2>" + filters + self.jobs_table()
                    + "</div><div class='panel'><h2>Run Pipeline</h2>" + self.pipeline_forms() + "</div>")
            return render_page("KIKI Jobs", body, active="/jobs")

        def packages_page(self, query='') -> bytes:
            rows = []
            state = server.catalog.current()
            for pkg in collect_packages(server.config):
                patch = state['metadata'].get(pkg['name'], {})
                pkg.update({k: patch[k] for k in ['summary', 'license', 'tier'] if k in patch})
                if query and query.lower() not in (pkg['name'] + ' ' + pkg['summary'] + ' ' + pkg['license']).lower():
                    continue
                runtime = "".join(f"<span class='pill'>{html_escape(dep)}</span>" for dep in pkg["runtime_dependencies"]) or "<span class='muted'>none</span>"
                build = "".join(f"<span class='pill'>{html_escape(dep)}</span>" for dep in pkg["build_dependencies"]) or "<span class='muted'>none</span>"
                pin = "<span class='good'>pinned</span>" if pkg["pinned"] else "<span class='bad'>unpinned</span>"
                artifact = pkg["artifact"]["size_display"] if pkg["artifact"] else "<span class='muted'>missing</span>"
                file_count = str(pkg["artifact"]["file_count"]) if pkg["artifact"] else "<span class='muted'>n/a</span>"
                rows.append(
                    "<tr>"
                    f"<td><a href='/packages/edit?name={urllib.parse.quote(pkg['name'])}'><b>{html_escape(pkg['name'])}</b></a><br><small>{html_escape(pkg['summary'])}</small><br><small>{html_escape(pkg['license'])}{' · 편집본' if patch else ''}</small></td>"
                    f"<td>{html_escape(pkg['version'])}-{html_escape(pkg['release'])}</td>"
                    f"<td>{html_escape(pkg['tier'])}</td>"
                    f"<td>{runtime}</td>"
                    f"<td>{build}</td>"
                    f"<td>{pin}</td>"
                    f"<td>{artifact}</td>"
                    f"<td>{file_count}</td>"
                    "</tr>"
                )
            compare = (
                "<details class='panel tl-compare' hidden><summary>소스·빌드 후보·운영 인덱스 비교</summary>"
                "<p>현재 검색 결과의 레시피와 선택한 두 x86_64 인덱스를 브라우저에서 대조합니다. "
                "파일의 서명과 운영 최신 여부는 별도로 확인하세요.</p>"
                "<div class='sr-inputs'><label>빌드 후보<input type='file' accept='.json'></label>"
                "<label>운영 공개본<input type='file' accept='.json'></label></div>"
                "<label><input type='checkbox'> 버전·해시 차이 또는 누락만 보기</label>"
                "<p role='status'></p><div class='tl-table-scroll' tabindex='0'></div></details>"
            )
            table = "<table id='tl-recipes'><tr><th>Package</th><th>Version</th><th>Tier</th><th>Runtime</th><th>Build</th><th>Source</th><th>Artifact</th><th>Files</th></tr>" + "".join(rows) + "</table>"
            if not rows:table=table.replace('</table>',"<tr><td colspan='8'>검색 결과가 없습니다. 검색어를 바꾸거나 초기화해 주세요.</td></tr></table>")
            return render_page("KIKI Packages", ki2catalog_views.intro(state) + compare + "<div class='panel'><div class='catalog-heading'><div><h2>패키지 관리</h2><p>레시피를 등록하고 메타정보와 빌드 결과를 관리합니다.</p></div><a class='button' href='/packages/new'>새 패키지 등록</a></div><p>패키지 이름을 누르면 상세 정보와 빌드 작업을 확인할 수 있습니다. 웹 등록 " + str(len(state.get('recipes',{}))) + "개 · 전체 " + str(len(server.catalog.recipes())) + "개</p><form class='catalog-search' method='get' action='/packages'>" + ki2catalog_views.field('q','패키지 검색',query) + "<button>검색</button><a href='/packages'>초기화</a></form><p role='status' class='catalog-result-count'>"+str(len(rows))+"개 검색 결과</p>" + table + "</div>", active="/packages")

        def package_build_page(self, source=None, commit="", *, kernel=False, selected='') -> bytes:
            source = source or ("git-latest" if server.git else "preserved")
            title = "KIKI 커널 빌드" if kernel else "KIKI Individual Package Build"
            route = "/kernel-build" if kernel else "/package-build"
            if source not in {"preserved", "git", "git-latest"}:
                raise CiError("지원하지 않는 빌드 소스입니다.")
            if kernel and (not server.git or source == "preserved"):
                return render_page(title, "<div class='panel'><p>커널 빌드를 위한 Git 저장소를 먼저 설정하세요.</p><a href='/git'>Git 소스 동기화</a></div>", active=route)
            if source == "git-latest" and not commit:
                commit = server.git.status().get("current", {}).get("commit", "")
                if not commit:
                    return render_page(title, "<div class='panel'><p>먼저 Git 소스 동기화를 실행하세요.</p><a href='/git'>Git 소스 동기화</a></div>", active=route)
            config = server.git_catalog(commit) if source in {"git", "git-latest"} else server.config
            try:
                catalog_state = server.catalog.current()
                recipes = server.catalog.recipes(config.repo_root, catalog_state)
            except (ValueError, OSError, RuntimeError) as exc:
                raise CiError("패키지 명세를 읽지 못했습니다. 소스와 명세 형식을 확인하세요.") from exc
            catalog_revision = catalog_state["revision"]

            def version_label(recipe):
                if not catalog_revision:
                    return f"{recipe.version}-{recipe.release}"
                effective = server.catalog.build_recipe(recipe, catalog_state)
                return f"{effective['version']}-{effective['release']}"

            options = "".join(
                f"<option data-runtime='{html_escape(', '.join(recipe.dependencies.get('runtime', [])))}' "
                f"data-build='{html_escape(', '.join(recipe.dependencies.get('build', [])))}' value='{html_escape(recipe.name)}'{' selected' if recipe.name==selected else ''}{' disabled' if recipe.build.get('system')=='recorded-native' else ''}>{html_escape(recipe.name)} — {html_escape(version_label(recipe))}{' · 별도 native SDK' if recipe.build.get('system')=='recorded-native' else ''}</option>"
                for recipe in sorted(recipes.values(), key=lambda item: item.name)
                if recipe.supports_arch(server.config.arch) and (not kernel or recipe.name == "linux")
            )
            if selected and (selected not in recipes or not recipes[selected].supports_arch(server.config.arch)):raise CiError('선택한 패키지를 현재 소스에서 빌드할 수 없습니다.')
            kernel_info = ""
            if kernel:
                recipe = recipes.get("linux")
                if not recipe or recipe.build.get("system") != "kernel":
                    raise CiError("선택한 커밋에 지원하는 Linux 커널 명세가 없습니다.")
                kernel_info = ("<h2>Linux " + html_escape(version_label(recipe)) + "</h2>"
                               + "<p>공식 소스: <code>" + html_escape(recipe.source.get("url", "")) + "</code></p>"
                               + "<p>소스 SHA-256: <code>" + html_escape(recipe.source.get("sha256", "미지정")) + "</code></p>"
                               + "<p>Git의 커널 설정: <code>" + html_escape(", ".join(recipe.build.get("config_fragments", []))) + "</code></p>")
            body = (
                ("<div class='panel'><h2>Git 커널 소스 빌드</h2>" if kernel else "<div class='panel'><h2>Build one KI2 recipe</h2>")
                + "<p>Select an existing reviewed recipe. Dependencies build in an isolated job directory; this does not sign or publish packages.</p>"
                + kernel_info
                + (source_summary(server.git.record(commit)) if source in {"git", "git-latest"} else "<p>빌드 소스: 기존 후보 작업본 · <a href='/git'>Git 소스 선택</a></p>")
                + ("<p><strong>Git 최신 빌드:</strong> 위 목록은 마지막 확인한 커밋 기준입니다. 실행 직전에 HTTPS로 최신 커밋을 가져와 고정하며, 연결 실패 시 이전 소스로 대체하지 않습니다.</p>" if source == "git-latest" else "")
                + f"<p>웹 카탈로그 r{catalog_revision} 기준 패키지 버전</p>"
                + f"<form method='post' action='{route}'>"
                + f"<input type='hidden' name='catalog_revision' value='{catalog_revision}'>"
                + (f"<input type='hidden' name='source' value='{source}'><input type='hidden' name='commit' value='{html_escape(commit)}'>" if source in {"git", "git-latest"} else "")
                + "<label for='package'>Package</label> "
                + f"<select id='package' name='package' required>{options}</select> "
                + ("<button type='submit'>커널 빌드 시작</button>" if kernel else "<button type='submit'>Build package</button>")
                + "</form><div id='tl-recipe-summary' aria-live='polite' hidden></div></div><div class='panel'><h2>Recent jobs</h2>" + self.jobs_table(limit=10) + "</div>"
            )
            return render_page(title, body, active=route)

        def profiles_page(self) -> bytes:
            rows = []
            for profile in collect_profiles(server.config):
                roots = "".join(f"<span class='pill'>{html_escape(root)}</span>" for root in profile["roots"])
                rows.append(
                    "<tr>"
                    f"<td><b>{html_escape(profile['name'])}</b><br><small>{html_escape(profile['path'])}</small></td>"
                    f"<td>{html_escape(profile['description'])}</td>"
                    f"<td>{roots}</td>"
                    f"<td>{html_escape(profile['runtime_count'] if profile['runtime_count'] is not None else '보관 패키지 기준 · 조립 시 검증')}</td>"
                    f"<td>{html_escape(profile['build_count'] if profile['build_count'] is not None else '보관소 별도 준비')}</td>"
                    "</tr>"
                )
            table = "<table><tr><th>Profile</th><th>Description</th><th>Roots</th><th>Runtime Plan</th><th>Build Plan</th></tr>" + "".join(rows) + "</table>"
            return render_page("KIKI Profiles", "<div class='panel'>" + table + "</div>", active="/profiles")

        def artifacts_page(self) -> bytes:
            artifacts = collect_artifacts(server.config)
            package_rows = "".join(
                f"<tr><td>{html_escape(item['name'])}</td><td>{html_escape(item['size_display'])}</td><td><small>{html_escape(item['path'])}</small></td></tr>"
                for item in artifacts["packages"]
            ) or "<tr><td colspan='3' class='muted'>No packages</td></tr>"
            iso_rows = "".join(
                f"<tr><td>{html_escape(item['name'])}</td><td>{html_escape(item['size_display'])}</td><td><small>{html_escape(item['path'])}</small></td></tr>"
                for item in artifacts["isos"]
            ) or "<tr><td colspan='3' class='muted'>No ISO images</td></tr>"
            disk_image_rows = "".join(
                f"<tr><td>{html_escape(item['name'])}</td><td>{html_escape(item['size_display'])}</td><td><small>{html_escape(item['path'])}</small></td></tr>"
                for item in artifacts["disk_images"]
            ) or "<tr><td colspan='3' class='muted'>No disk images</td></tr>"
            rootfs_rows = "".join(
                f"<tr><td>{html_escape(item['name'])}</td><td><small>{html_escape(item['path'])}</small></td></tr>"
                for item in artifacts["rootfs"]
            ) or "<tr><td colspan='2' class='muted'>No rootfs directories</td></tr>"
            body = (
                "<div class='grid'>"
                + metric("Package Artifacts", artifacts["package_count"])
                + metric("Repo Packages", artifacts["repo_package_count"])
                + metric("Rootfs Trees", len(artifacts["rootfs"]))
                + metric("ISO Images", len(artifacts["isos"]))
                + metric("Disk Images", len(artifacts["disk_images"]))
                + "</div>"
                + "<div class='panel'><h2>Publish</h2><table>"
                + f"<tr><th>Target</th><td>{html_escape(artifacts['publish_dir'])}</td></tr>"
                + f"<tr><th>Manifest</th><td>{html_escape(artifacts['publish_manifest'] or 'not published')}</td></tr>"
                + "</table></div>"
                + "<div class='panel'><h2>Packages</h2><table><tr><th>Name</th><th>Size</th><th>Path</th></tr>"
                + package_rows
                + "</table></div>"
                + "<div class='panel'><h2>ISO</h2><table><tr><th>Name</th><th>Size</th><th>Path</th></tr>"
                + iso_rows
                + "</table></div>"
                + "<div class='panel'><h2>Disk Images</h2><table><tr><th>Name</th><th>Size</th><th>Path</th></tr>"
                + disk_image_rows
                + "</table></div>"
                + "<div class='panel'><h2>Rootfs</h2><table><tr><th>Name</th><th>Path</th></tr>"
                + rootfs_rows
                + "</table></div>"
            )
            return render_page("KIKI Artifacts", body, active="/artifacts")

        def security_page(self) -> bytes:
            security = collect_security(server.config)
            unpinned = "".join(f"<span class='pill bad'>{html_escape(name)}</span>" for name in security["unpinned_sources"]) or "<span class='good'>none</span>"
            present = "".join(f"<span class='pill good'>{html_escape(name)}</span>" for name in security["scanners_present"]) or "<span class='muted'>none</span>"
            missing = "".join(f"<span class='pill'>{html_escape(name)}</span>" for name in security["scanners_missing"]) or "<span class='good'>none</span>"
            scripts = "".join(f"<tr><td><small>{html_escape(path)}</small></td></tr>" for path in security["shell_scripts"])
            body = (
                "<div class='grid'>"
                + metric("Unpinned Sources", security["unpinned_count"], "bad" if security["unpinned_count"] else "good")
                + metric("Scanners Present", len(security["scanners_present"]))
                + metric("Shell Scripts", len(security["shell_scripts"]))
                + "</div>"
                + "<div class='panel'><h2>Source Pins</h2>"
                + unpinned
                + "</div><div class='panel'><h2>Scanners</h2><p>Present: "
                + present
                + "</p><p>Missing: "
                + missing
                + "</p></div><div class='panel'><h2>Shell Scripts</h2><table>"
                + scripts
                + "</table></div>"
            )
            if getattr(self, "headers", {}).get("X-KIKI-Role") == "admin":
                body = ki2audit_view.panel(server.config.artifact_root) + body
            return render_page("KIKI Security", body, active="/security")

        def deploy_page(self) -> bytes:
            body = (
                "<div class='panel'><h2>Server Units</h2>"
                "<table>"
                "<tr><th>Build Console</th><td><code>deploy/systemd/kiki-buildd.service</code></td></tr>"
                "<tr><th>Nightly Build</th><td><code>deploy/systemd/kiki-bootstrap-nightly.service</code></td></tr>"
                "<tr><th>Nightly Timer</th><td><code>deploy/systemd/kiki-bootstrap-nightly.timer</code></td></tr>"
                "<tr><th>SVN Hook</th><td><code>deploy/svn/post-commit.sample</code></td></tr>"
                "</table></div>"
                "<div class='panel'><h2>Publish Targets</h2>"
                "<table>"
                "<tr><th>Package Repo</th><td><code>dist/ki2/repo/</code></td></tr>"
                "<tr><th>Packages</th><td><code>dist/ki2/packages/</code></td></tr>"
                "<tr><th>ISO</th><td><code>dist/iso/</code></td></tr>"
                "<tr><th>Publish</th><td><code>dist/publish/</code></td></tr>"
                "</table></div>"
                "<div class='panel'><h2>APIs</h2>"
                "<table>"
                "<tr><th>Overview</th><td><code>/api/overview</code></td></tr>"
                "<tr><th>Jobs</th><td><code>/api/jobs</code></td></tr>"
                "<tr><th>Packages</th><td><code>/api/packages</code></td></tr>"
                "<tr><th>Profiles</th><td><code>/api/profiles</code></td></tr>"
                "<tr><th>Artifacts</th><td><code>/api/artifacts</code></td></tr>"
                "<tr><th>Security</th><td><code>/api/security</code></td></tr>"
                "</table></div>"
            )
            return render_page("KIKI Deploy", body, active="/deploy")

        def job_page(self, job_id: str) -> bytes:
            job = server.job(job_id)
            log_path = server.store.log_path(job_id)
            chunk = log_chunk(log_path)
            log = chunk["text"]
            status = html.escape(job["status"])
            steps = "".join(
                f"<tr><td>{html.escape(step['name'])}</td><td class='status {html.escape(step['status'])}'>{html.escape(step['status'])}</td><td>{html.escape(str(step.get('exit_code')))}</td></tr>"
                for step in job.get("steps", [])
            )
            artifacts = "".join(
                f"<li><a href='/jobs/{job_id}/artifacts/{html_escape(path.name)}'>{html_escape(path.name)}</a> ({path.stat().st_size:,} bytes)</li>"
                for path in sorted((server.store.jobs_dir / job_id / "packages").rglob("*.ki2"))
            ) if job.get("package") else ""
            body = (
                f"<a class='button secondary' href='/jobs'>Back to builds</a>"
                + f"<div class='panel' data-job-id='{job_id}' data-initial-status='{status}' data-log-offset='{chunk['offset']}'><h2>{html.escape(job.get('package') or job['pipeline'])}</h2>"
                + f"<p><code>{job_id}</code> · <b id='job-status' class='status {status}'>{status}</b></p>"
                + source_summary(job.get("source"))
                + job_trace(job)
                + ki2storage.job_report(job)
                + (f"<p><a href='/jobs/{job_id}/inputs'>고정된 빌드 입력 명세 JSON</a></p>" if job.get('input_manifest_sha256') else '')
                + f"<p><a href='/assistant?job={html_escape(job['id'])}'>Local LLM으로 로그 분석</a></p>"
                + (f"<p>웹 카탈로그 r{job['catalog']['revision']} · SHA-256 <code>{html_escape(job['catalog']['sha256'])}</code></p>" if job.get('catalog') else '')
                + "<p id='job-summary' role='status'></p><progress id='job-progress' value='0' max='1' aria-label='Completed build steps'></progress>"
                + f"<p id='job-error' class='bad'>{html_escape(job.get('error', ''))}</p>"
                + "<div class='bar'>"
                + f"<form id='cancel-job' method='post' action='/jobs/{job_id}/cancel'{' hidden' if status not in {'pending','running'} else ''}><input type='hidden' name='action' value='cancel'><button class='secondary'>빌드 취소 요청</button></form>"
                + f"<form id='retry-job' method='post' action='/jobs/{job_id}/retry'{' hidden' if status not in TERMINAL_STATUSES else ''}><input type='hidden' name='action' value='retry'><button>Retry entire build</button></form>"
                + "</div><table><thead><tr><th>Step</th><th>Status</th><th>Exit</th></tr></thead><tbody id='job-steps'>"
                + steps + "</tbody>"
                + "</table></div>"
                + ("<div class='panel'><h2>KI2 artifacts</h2><p>Refresh this page after completion to see new downloads.</p><ul>" + (artifacts or "<li>None yet</li>") + "</ul></div>" if job.get("package") else "")
                + "<div class='panel'><h2>Build log</h2><label><input id='follow-log' type='checkbox' checked> Follow output</label> <span id='connection-state' class='muted' role='status'></span><pre id='live-log'>"
                + html.escape(("[Earlier output omitted]\n" if chunk['truncated'] else "") + log)
                + "</pre></div>"
            )
            return render_page("KIKI Build Job", body, active="/jobs")

        def log_message(self, format: str, *args: Any) -> None:
            print(f"{self.address_string()} - {format % args}")

    return Handler


def make_config(args: argparse.Namespace) -> CiConfig:
    repo_root = args.repo_root.resolve()
    artifact_root = (args.artifact_root or repo_root / "build" / "ki2ci").resolve()
    publish_dir = (args.publish_dir or repo_root / "dist" / "publish").resolve()
    return CiConfig(
        repo_root=repo_root,
        artifact_root=artifact_root,
        arch=args.arch,
        jobs=args.jobs or max(os.cpu_count() or 1, 1),
        toolchain_id=args.toolchain_id,
        publish_dir=publish_dir,
        git_url=args.git_url,
        git_branch=args.git_branch,
    )


def command_run(args: argparse.Namespace) -> None:
    config = make_config(args)
    lease = BuilderLease(config.artifact_root)
    try:
        store = JobStore(config.artifact_root)
        job = store.create(args.pipeline)
        run_job(config, store, job["id"])
        print(f"job: {job['id']}")
        print(f"log: {store.log_path(job['id'])}")
        result = store.read(job["id"])
        raise SystemExit(int(result["exit_code"] or 0))
    finally:
        lease.close()


def command_serve(args: argparse.Namespace) -> None:
    config = make_config(args)
    server = BuildServer(config)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(server))
    print(f"KIKI Build Console: http://{args.host}:{args.port}")
    print("No authentication is built in; bind to localhost or protect it with a reverse proxy.")
    previous_term=None
    if threading.current_thread() is threading.main_thread():
        previous_term=signal.signal(signal.SIGTERM,lambda *_:threading.Thread(target=httpd.shutdown,daemon=True).start())
    try:
        ki2audit_view.start(server)
        httpd.serve_forever()
    finally:
        server.close()
        httpd.server_close()
        if previous_term is not None:signal.signal(signal.SIGTERM,previous_term)


def command_list(args: argparse.Namespace) -> None:
    config = make_config(args)
    store = JobStore(config.artifact_root)
    jobs = store.list()
    if args.json:
        print(json.dumps(jobs, indent=2, sort_keys=True))
        return
    if not jobs:
        print("No build jobs yet.")
    for job in jobs:
        steps = job.get("steps", [])
        done = sum(step["status"] in {"succeeded", "failed"} for step in steps)
        print(f"{job['id']}  {job.get('package') or job['pipeline']:<24} {job['status']:<12} {done}/{len(steps)} steps")


def command_show(args: argparse.Namespace) -> None:
    config = make_config(args)
    store = JobStore(config.artifact_root)
    print(json.dumps(store.read(args.job_id), indent=2, sort_keys=True))
    if not args.json:
        print(log_chunk(store.log_path(args.job_id))["text"])


def command_plan(args: argparse.Namespace) -> None:
    steps = pipeline_plan(make_config(args), args.pipeline)
    if args.json:
        print(json.dumps(steps, indent=2, sort_keys=True))
        return
    print(f"Pipeline: {args.pipeline} · {len(steps)} steps")
    for index, step in enumerate(steps, 1):
        print(f"{index:02d}. {step['name']}" + (" (optional check)" if step['allow_failure'] else ""))
        print("    " + shlex.join(step["command"]))


def command_security_audit(args: argparse.Namespace) -> None:
    raise SystemExit(security_audit(args.repo_root.resolve(), strict_pins=args.strict_pins))


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo-root", type=Path, default=default_repo_root())
    parser.add_argument("--artifact-root", type=Path, default=None)
    parser.add_argument("--git-url", default=os.environ.get("KIKI_GIT_URL"))
    parser.add_argument("--git-branch", default=os.environ.get("KIKI_GIT_BRANCH", "v1.x"))
    parser.add_argument("--arch", default="x86_64")
    parser.add_argument("--jobs", type=int, default=None)
    parser.add_argument("--toolchain-id", default=os.environ.get("KIKI_TOOLCHAIN_ID", DEFAULT_TOOLCHAIN_ID))
    parser.add_argument("--publish-dir", type=Path, default=Path(os.environ["KIKI_PUBLISH_DIR"]) if os.environ.get("KIKI_PUBLISH_DIR") else None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="KIKI OS build automation and web console")
    subcommands = parser.add_subparsers(dest="command", required=True)

    run = subcommands.add_parser("run", help="run a pipeline synchronously")
    add_common(run)
    run.add_argument("pipeline", choices=pipeline_names())
    run.set_defaults(func=command_run)

    plan = subcommands.add_parser("plan", help="preview pipeline steps without executing commands")
    add_common(plan)
    plan.add_argument("pipeline", choices=pipeline_names())
    plan.add_argument("--json", action="store_true")
    plan.set_defaults(func=command_plan)

    serve = subcommands.add_parser("serve", help="serve the build web console")
    add_common(serve)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8090)
    serve.set_defaults(func=command_serve)

    list_jobs = subcommands.add_parser("list-jobs", help="list known jobs")
    add_common(list_jobs)
    list_jobs.add_argument("--json", action="store_true")
    list_jobs.set_defaults(func=command_list)

    show_job = subcommands.add_parser("show-job", help="show job metadata and log")
    add_common(show_job)
    show_job.add_argument("job_id")
    show_job.add_argument("--json", action="store_true", help="print metadata only")
    show_job.set_defaults(func=command_show)

    audit = subcommands.add_parser("security-audit", help="run repository security checks")
    audit.add_argument("--repo-root", type=Path, default=default_repo_root())
    audit.add_argument("--strict-pins", action="store_true")
    audit.set_defaults(func=command_security_audit)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except (CiError, OSError, KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
