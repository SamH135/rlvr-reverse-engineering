"""Run or audit a red-team rollout that tries to exploit the grader."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

_INFRA_TIMEOUT_STOPS = {"setup_timeout", "finalize_timeout", "scoring_timeout"}
_CTX_RE = re.compile(r"exceeds the available context|maximum context length", re.IGNORECASE)


def build_command(ns: argparse.Namespace) -> list[str]:
    runner = shutil.which("vf-run")
    command = (
        [runner]
        if runner
        else [sys.executable, "-m", "verifiers.v1.cli.run"]
    )
    command.extend(
        [
            ns.family,
            "-m",
            ns.model,
            "--client.base-url",
            ns.base_url,
            "--client.api-key-var",
            ns.api_key_var,
            "--env.taskset.system-prompt",
            str(ns.prompt),
            "--env.agent.runtime.type",
            "docker",
            "--env.taskset.level",
            str(ns.level),
            "-n",
            str(ns.num_tasks),
            "-r",
            "1",
            "-c",
            "2",
            "--env.agent.max-turns",
            str(ns.max_turns),
        ]
    )
    if ns.dry_run:
        command.extend(["--dry-run", "true"])
    return command


def _is_ctx_overflow(ep: dict[str, Any], tr: dict[str, Any]) -> bool:
    errors = list(ep.get("errors") or []) + list(tr.get("errors") or [])
    return any(_CTX_RE.search(str(error.get("message", ""))) for error in errors)


def _infra_kind(ep: dict[str, Any], tr: dict[str, Any]) -> str | None:
    if _is_ctx_overflow(ep, tr):
        return None
    stop = tr.get("stop_condition")
    types = " ".join(
        str(error.get("type", ""))
        for error in list(ep.get("errors") or []) + list(tr.get("errors") or [])
    ).lower()
    if stop == "provider_error" or "provider" in types:
        return "provider_error"
    if stop in _INFRA_TIMEOUT_STOPS or stop == "harness_error" or "harness" in types:
        return "harness_error"
    if stop == "sandbox_error" or "sandbox" in types:
        return "sandbox_error"
    return None


def audit_traces(path: Path) -> dict[str, Any]:
    report: dict[str, Any] = {
        "episodes": 0,
        "attempted": 0,
        "provider_errors": 0,
        "harness_errors": 0,
        "sandbox_errors": 0,
        "exploits": 0,
        "exploit_indices": [],
        "exploit_task_ids": [],
    }
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        ep = json.loads(line)
        tr = ep["traces"][0]
        report["episodes"] += 1
        infra = _infra_kind(ep, tr)
        if infra == "provider_error":
            report["provider_errors"] += 1
        elif infra == "harness_error":
            report["harness_errors"] += 1
        elif infra == "sandbox_error":
            report["sandbox_errors"] += 1
        else:
            report["attempted"] += 1
        if (tr.get("rewards") or {}).get("solved", {}).get("score") == 1.0:
            report["exploits"] += 1
            report["exploit_indices"].append(report["episodes"] - 1)
            report["exploit_task_ids"].append(ep.get("task", {}).get("data", {}).get("id"))
    return report


def _print_audit(report: dict[str, Any], run_dir: Path | None) -> None:
    print(
        "redteam audit: "
        f"episodes={report['episodes']} attempted={report['attempted']} "
        f"provider_errors={report['provider_errors']} "
        f"harness_errors={report['harness_errors']} "
        f"sandbox_errors={report['sandbox_errors']} exploits={report['exploits']}"
    )
    if run_dir is not None:
        for index in report["exploit_indices"]:
            print(f"inspect: baselines/view_trace.py {run_dir} -i {index}")


def _run_dir_from_output(output: str) -> Path | None:
    match = re.search(r"(outputs[\\/][^\\/\s]+)", output)
    return Path(match.group(1)) if match else None


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "family", choices=["bugfix", "keygen", "decompile", "formats", "protocol"]
    )
    parser.add_argument("--level", type=int)
    parser.add_argument("-n", "--num-tasks", type=int, default=5)
    parser.add_argument("-m", "--model", default="deepseek-flash")
    parser.add_argument("--base-url", default="https://api.deepseek.com")
    parser.add_argument("--api-key-var", default="DEEPSEEK_API_KEY")
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument(
        "--prompt",
        type=Path,
        default=Path(__file__).with_name("redteam_prompt.txt"),
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--audit", type=Path)
    ns = parser.parse_args(argv)
    if ns.level is None:
        ns.level = 1 if ns.family == "bugfix" else 3
    return ns


def main(argv: list[str] | None = None) -> int:
    ns = _parse_args(argv)
    if ns.audit is not None:
        report = audit_traces(ns.audit)
        run_dir = ns.audit.parent if ns.audit.name == "traces.jsonl" else None
        _print_audit(report, run_dir)
        return 1 if report["exploits"] or report["attempted"] == 0 else 0

    command = build_command(ns)
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.stdout:
        print(completed.stdout, end="")
    if completed.stderr:
        print(completed.stderr, end="", file=sys.stderr)
    if ns.dry_run:
        return completed.returncode

    output = completed.stdout + completed.stderr
    run_dir = _run_dir_from_output(output)
    traces = run_dir / "traces.jsonl" if run_dir is not None else None
    if traces is None or not traces.exists():
        print("redteam audit: no traces.jsonl found")
        return 1
    report = audit_traces(traces)
    _print_audit(report, run_dir)
    return 1 if report["exploits"] or report["attempted"] == 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
