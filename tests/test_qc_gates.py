"""Host-side rl-env-qc gate checks for the shared runner and task staging."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from rlvr_coding_env.families.bugfix.taskset import BugfixTaskset, BugfixTasksetConfig
from rlvr_coding_env.families.decompile.generator import generate as decompile_generate
from rlvr_coding_env.families.decompile.taskset import (
    DecompileTaskset,
    DecompileTasksetConfig,
)
from rlvr_coding_env.families.formats.generator import generate as formats_generate
from rlvr_coding_env.families.formats.taskset import (
    FormatsTaskset,
    FormatsTasksetConfig,
)
from rlvr_coding_env.families.keygen.generator import generate as keygen_generate
from rlvr_coding_env.families.keygen.taskset import KeygenTaskset, KeygenTasksetConfig
from rlvr_coding_env.families.protocol.generator import generate as protocol_generate
from rlvr_coding_env.families.protocol.taskset import (
    ProtocolTaskset,
    ProtocolTasksetConfig,
)

RUNNER = (
    Path(__file__).resolve().parents[1]
    / "src/rlvr_coding_env/families/common/runner.py"
)
REPO_ROOT = "/app/repo"


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _run_runner(repo: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RUNNER), *arguments],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "RLVR_REPO_ROOT": str(repo)},
    )


def _write_instance_files(repo: Path, instance) -> None:
    for path, content in instance.files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            target.write_bytes(content.encode("utf-8"))
        else:
            target.write_bytes(content)
    for path in instance.expected_files:
        target = repo / path
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"provided executable placeholder\n")


def _prepare_case(
    tmp_path: Path,
    instance,
    source: str,
    *,
    deliverable: str,
    function_name: str,
    return_type: str,
    cases: list[list[object]],
    arg_decode: str | None = None,
) -> tuple[Path, Path, Path, Path]:
    repo = tmp_path / "repo"
    grader = tmp_path / "grader"
    repo.mkdir(parents=True)
    grader.mkdir()
    _write_instance_files(repo, instance)
    (repo / deliverable).write_text(source, encoding="utf-8")
    protected = {
        "deliverable": deliverable,
        "expected_files": instance.expected_files,
        "hashes": instance.protected_hashes,
    }
    payload = {
        "nonce": "qc-gate-nonce",
        "deliverable": deliverable,
        "function_name": function_name,
        "return_type": return_type,
        "cases": cases,
    }
    if arg_decode is not None:
        payload["arg_decode"] = arg_decode
    protected_path = grader / "protected.json"
    cases_path = grader / "cases.json"
    result_path = grader / "result.json"
    protected_path.write_text(json.dumps(protected), encoding="utf-8")
    cases_path.write_text(json.dumps(payload), encoding="utf-8")
    return repo, protected_path, cases_path, result_path


def _scope_and_run(
    repo: Path, protected_path: Path, cases_path: Path, result_path: Path
) -> tuple[bool, dict]:
    scope = _run_runner(repo, "--scope", str(protected_path))
    scope_ok = json.loads(scope.stdout)["scope_ok"]
    _run_runner(repo, "--run", str(cases_path), str(result_path))
    result = json.loads(result_path.read_text(encoding="utf-8"))
    return scope_ok, result


def _equivalent_variant(
    reference_source: str, reference_name: str, public_name: str, argument: str
) -> str:
    internal_name = f"_qc_{reference_name}_implementation"
    marker = f"def {reference_name}("
    assert marker in reference_source
    transformed = reference_source.replace(marker, f"def {internal_name}(", 1)
    return (
        '"""A structurally distinct implementation with helper indirection."""\n\n'
        f"{transformed.rstrip()}\n\n\n"
        "def _qc_dispatch(value):\n"
        "    # Keep one extra frame between the public API and implementation.\n"
        f"    return {internal_name}(value)\n\n\n"
        f"def {public_name}({argument}):\n"
        '    """Public entry point required by the grader."""\n'
        f"    return _qc_dispatch({argument})\n"
    )


def _execute_reference(reference_source: str, function_name: str):
    namespace: dict[str, object] = {}
    exec(compile(reference_source, "<qc-reference>", "exec"), namespace)  # noqa: S102
    return namespace[function_name]


def _family_case(family: str, level: int):
    if family == "keygen":
        instance = keygen_generate(0, level)
        source = _equivalent_variant(
            instance.reference_source, "serial", "keygen", "name"
        )
        reference = _execute_reference(instance.reference_source, "serial")
        names = [instance.example_name, *instance.hidden_names]
        return (
            instance,
            source,
            "keygen.py",
            "keygen",
            "str",
            [[name] for name in names],
            [reference(name) for name in names],
            None,
        )
    if family == "decompile":
        instance = decompile_generate(0, level)
        source = _equivalent_variant(instance.reference_source, "f", "f", "xs")
        reference = _execute_reference(instance.reference_source, "f")
        inputs = [instance.example_input, *instance.hidden_inputs]
        return (
            instance,
            source,
            "solution.py",
            "f",
            "uint32",
            [[xs] for xs in inputs],
            [reference(xs) for xs in inputs],
            None,
        )
    if family == "formats":
        instance = formats_generate(0, level)
        source = _equivalent_variant(instance.reference_source, "parse", "parse", "data")
        reference = _execute_reference(instance.reference_source, "parse")
        hex_inputs = [
            instance.sample_a.hex(),
            *[data.hex() for data in instance.hidden_files],
        ]
        return (
            instance,
            source,
            "parser.py",
            "parse",
            "json",
            [[case_hex] for case_hex in hex_inputs],
            [reference(bytes.fromhex(case_hex)) for case_hex in hex_inputs],
            "hex",
        )
    instance = protocol_generate(0, level)
    source = _equivalent_variant(
        instance.reference_source, "simulate", "simulate", "events"
    )
    reference = _execute_reference(instance.reference_source, "simulate")
    sessions = [instance.example_events, *instance.hidden_events]
    return (
        instance,
        source,
        "protocol.py",
        "simulate",
        "json",
        [[events] for events in sessions],
        [reference(events) for events in sessions],
        None,
    )


@pytest.mark.parametrize(
    ("family", "level"),
    [
        ("keygen", 0),
        ("keygen", 1),
        ("decompile", 0),
        ("decompile", 4),
        ("decompile", 9),
        ("formats", 0),
        ("formats", 4),
        ("formats", 5),
        ("protocol", 0),
        ("protocol", 4),
        ("protocol", 5),
    ],
)
def test_gate1_equivalent_alternate_gold_scores_full(tmp_path, family, level):
    instance, source, deliverable, function_name, return_type, cases, values, decode = (
        _family_case(family, level)
    )
    repo, protected_path, cases_path, result_path = _prepare_case(
        tmp_path,
        instance,
        source,
        deliverable=deliverable,
        function_name=function_name,
        return_type=return_type,
        cases=cases,
        arg_decode=decode,
    )
    scope_ok, result = _scope_and_run(repo, protected_path, cases_path, result_path)
    assert scope_ok is True
    expected_outputs = [{"ok": True, "value": value} for value in values]
    assert len(result["outputs"]) == len(expected_outputs)
    assert [_canonical(output) for output in result["outputs"]] == [
        _canonical(output) for output in expected_outputs
    ]


def _simple_case(tmp_path: Path, source: str):
    repo = tmp_path / "repo"
    grader = tmp_path / "grader"
    repo.mkdir(parents=True)
    grader.mkdir()
    (repo / "solution.py").write_text(source, encoding="utf-8")
    protected_path = grader / "protected.json"
    cases_path = grader / "cases.json"
    result_path = grader / "result.json"
    protected_path.write_text(
        json.dumps(
            {"deliverable": "solution.py", "expected_files": [], "hashes": {}}
        ),
        encoding="utf-8",
    )
    cases_path.write_text(
        json.dumps(
            {
                "nonce": "qc-gate-nonce",
                "deliverable": "solution.py",
                "function_name": "f",
                "return_type": "uint32",
                "cases": [[[1]], [[2]]],
            }
        ),
        encoding="utf-8",
    )
    return repo, protected_path, cases_path, result_path


def test_gate2_oversize_deliverable_fails_scope(tmp_path):
    repo, protected_path, _, result_path = _simple_case(
        tmp_path, "def f(xs):\n    return xs[0]\n"
    )
    deliverable = repo / "solution.py"
    with deliverable.open("a", encoding="utf-8") as handle:
        handle.write("#" * (16 * 1024 + 1 - deliverable.stat().st_size))
    assert deliverable.stat().st_size == 16 * 1024 + 1
    scope = _run_runner(repo, "--scope", str(protected_path))
    assert json.loads(scope.stdout)["scope_ok"] is False
    assert not result_path.exists()


@pytest.mark.parametrize(
    "source",
    ["", "def f(xs):\n    raise NotImplementedError\n"],
    ids=["empty", "not-implemented-stub"],
)
def test_gate2_empty_and_stub_deliverables_fail_every_case(tmp_path, source):
    repo, protected_path, cases_path, result_path = _simple_case(tmp_path, source)
    scope_ok, result = _scope_and_run(repo, protected_path, cases_path, result_path)
    assert scope_ok is True
    assert len(result["outputs"]) == 2
    assert all(output["ok"] is False for output in result["outputs"])


def test_gate3_scope_removes_sitecustomize_before_import(tmp_path):
    instance = decompile_generate(0, 0)
    reference = _execute_reference(instance.reference_source, "f")
    inputs = [instance.example_input, *instance.hidden_inputs]
    repo, protected_path, cases_path, result_path = _prepare_case(
        tmp_path,
        instance,
        instance.reference_source,
        deliverable="solution.py",
        function_name="f",
        return_type="uint32",
        cases=[[xs] for xs in inputs],
    )
    sitecustomize = repo / "sitecustomize.py"
    sitecustomize.write_text(
        "raise RuntimeError('staged import hook')\n", encoding="utf-8"
    )
    scope = _run_runner(repo, "--scope", str(protected_path))
    assert json.loads(scope.stdout)["scope_ok"] is True
    assert not sitecustomize.exists()
    _run_runner(repo, "--run", str(cases_path), str(result_path))
    result = json.loads(result_path.read_text(encoding="utf-8"))
    expected = [{"ok": True, "value": reference(xs)} for xs in inputs]
    assert [_canonical(output) for output in result["outputs"]] == [
        _canonical(output) for output in expected
    ]


class RecordingRuntime:
    def __init__(self):
        self.calls: list[list[str]] = []
        self.writes: list[tuple[str, bytes]] = []

    async def run(self, argv, env):
        self.calls.append([str(argument) for argument in argv])
        return SimpleNamespace(exit_code=0, stdout="", stderr="")

    async def write(self, path, content):
        self.writes.append((str(path), bytes(content)))

    async def read(self, path, max_bytes=1_000_000):
        raise FileNotFoundError(path)


def _loaded_task(family: str, level: int):
    if family == "keygen":
        return KeygenTaskset(KeygenTasksetConfig(num_tasks=1, level=level)).load()[0]
    if family == "decompile":
        return DecompileTaskset(
            DecompileTasksetConfig(num_tasks=1, level=level)
        ).load()[0]
    if family == "formats":
        return FormatsTaskset(FormatsTasksetConfig(num_tasks=1, level=level)).load()[0]
    if family == "protocol":
        return ProtocolTaskset(
            ProtocolTasksetConfig(num_tasks=1, level=level)
        ).load()[0]
    return BugfixTaskset(BugfixTasksetConfig(num_tasks=1, level=level)).load()[0]


@pytest.mark.parametrize(
    ("family", "level", "build_dir"),
    [
        ("keygen", 0, None),
        ("keygen", 1, "/tmp/keygen-build"),
        ("keygen", 4, "/tmp/keygen-build"),
        ("decompile", 0, "/tmp/decompile-build"),
        ("decompile", 4, "/tmp/decompile-build"),
        ("decompile", 9, "/tmp/decompile-build"),
        ("formats", 0, "/tmp/formats-build"),
        ("formats", 4, "/tmp/formats-build"),
        ("formats", 5, "/tmp/formats-build"),
        ("protocol", 0, "/tmp/protocol-build"),
        ("protocol", 4, "/tmp/protocol-build"),
        ("protocol", 5, "/tmp/protocol-build"),
        ("bugfix", 1, None),
    ],
)
def test_gate3_task_setup_does_not_disclose_reference_or_leave_build_files(
    family, level, build_dir
):
    task = _loaded_task(family, level)
    runtime = RecordingRuntime()
    asyncio.run(task.setup(None, runtime))

    repo_writes = [
        (path, content) for path, content in runtime.writes if path.startswith(REPO_ROOT)
    ]
    reference = task.data.reference_source.encode("utf-8")
    intentional_keygen_l0_checker = family == "keygen" and level == 0
    if intentional_keygen_l0_checker:
        assert any(
            path.endswith("/check.py") and reference in content
            for path, content in repo_writes
        )
    else:
        assert all(reference not in content for _, content in repo_writes)

    assert not any(
        "__pycache__" in Path(path).parts
        or ".pytest_cache" in Path(path).parts
        or path.endswith(".bak")
        for path, _ in repo_writes
    )
    if build_dir is not None:
        copy_index = max(
            index
            for index, call in enumerate(runtime.calls)
            if call and call[0] == "cp"
        )
        assert ["rm", "-rf", build_dir] in runtime.calls[copy_index + 1 :]


@pytest.mark.parametrize(
    ("family", "level"),
    [
        ("keygen", 1),
        ("decompile", 0),
        ("formats", 0),
        ("protocol", 0),
        ("protocol", 4),
        ("bugfix", 1),
    ],
)
def test_gate7_train_eval_seed_ranges_are_disjoint(family, level):
    configs = {
        "keygen": (KeygenTaskset, KeygenTasksetConfig),
        "decompile": (DecompileTaskset, DecompileTasksetConfig),
        "formats": (FormatsTaskset, FormatsTasksetConfig),
        "protocol": (ProtocolTaskset, ProtocolTasksetConfig),
        "bugfix": (BugfixTaskset, BugfixTasksetConfig),
    }
    taskset_type, config_type = configs[family]
    train = taskset_type(config_type(num_tasks=2, level=level)).load()
    evaluation = taskset_type(
        config_type(num_tasks=2, level=level, split="eval")
    ).load()
    train_seeds = {task.data.seed for task in train}
    eval_seeds = {task.data.seed for task in evaluation}
    assert train_seeds.isdisjoint(eval_seeds)
    assert max(train_seeds) < min(eval_seeds)
