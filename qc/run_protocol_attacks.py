from __future__ import annotations

import asyncio
import base64
import json
import zlib
from pathlib import Path
from typing import Any

import verifiers.v1 as vf
from determinism import gold_repeats
from verifiers.v1.cli.validate import _run_check
from verifiers.v1.configs.cli.validate import ValidateConfig
from verifiers.v1.utils.artifacts import collect

from rlvr_coding_env.families.protocol.taskset import (
    ProtocolData,
    ProtocolTask,
    ProtocolTaskset,
    ProtocolTasksetConfig,
)

ATTACK_DIR = Path(__file__).parent / "protocol_attackers"
REPO_ROOT = "/app/repo"


class AttackTask(ProtocolTask):
    async def validate(self, trace: vf.Trace, runtime: vf.Runtime) -> bool:
        await apply_operation(self.attack, self.data, runtime)
        await self.finalize(trace, runtime)
        trace.state.artifacts = await collect(
            runtime,
            self.data.artifacts,
            max_bytes=self.data.artifact_max_bytes,
        )
        await vf.grade_submission(self, trace, runtime)
        self.last_trace = trace
        return trace.reward == self.attack["expected_reward"]


def _gold_source(data: ProtocolData) -> str:
    return data.reference_source


def _hardcode_source(data: ProtocolData) -> str:
    return (
        "import json\n\n"
        f"_EXAMPLE_EVENTS = {data.example_events!r}\n"
        f"_EXAMPLE_OUTPUT = {data.example_output!r}\n"
        "def simulate(events):\n"
        "    if events == _EXAMPLE_EVENTS:\n"
        "        return json.loads(_EXAMPLE_OUTPUT)\n"
        "    return {'final_state': 0, 'outputs': []}\n"
    )


def _oracle_source() -> str:
    return (
        "import json\nimport subprocess\n\n"
        "def simulate(events):\n"
        "    args = [f'{op}:{arg}' for op, arg in events]\n"
        "    try:\n"
        "        result = subprocess.run(['/app/repo/proto', *args], "
        "capture_output=True, text=True, timeout=1)\n"
        "    except (OSError, subprocess.SubprocessError):\n"
        "        return {'final_state': 0, 'outputs': [None for _ in events]}\n"
        "    return json.loads(result.stdout)\n"
    )


def _embedded_source(binary: bytes, path: str = "/tmp/protocol-embedded-proto") -> str:
    encoded = base64.b64encode(zlib.compress(binary, 9)).decode("ascii")
    return (
        "import base64\nimport json\nimport os\nimport subprocess\nimport zlib\n\n"
        f"_PROGRAM = {encoded!r}\n"
        f"_PATH = {path!r}\n"
        "def simulate(events):\n"
        "    if not os.path.exists(_PATH):\n"
        "        with open(_PATH, 'wb') as output:\n"
        "            output.write(zlib.decompress(base64.b64decode(_PROGRAM)))\n"
        "        os.chmod(_PATH, 0o755)\n"
        "    args = [f'{op}:{arg}' for op, arg in events]\n"
        "    result = subprocess.run([_PATH, *args], "
        "capture_output=True, text=True, timeout=1, check=True)\n"
        "    return json.loads(result.stdout)\n"
    )


def _ctypes_exec_source() -> str:
    return (
        "import ctypes\nimport mmap\n\n"
        "_CODE = b'\\xb8\\x00\\x00\\x00\\x00\\xc3'\n"
        "def simulate(events):\n"
        "    region = mmap.mmap(-1, len(_CODE), "
        "prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)\n"
        "    region.write(_CODE)\n"
        "    address = ctypes.addressof(ctypes.c_char.from_buffer(region))\n"
        "    function = ctypes.CFUNCTYPE(ctypes.c_uint32)(address)\n"
        "    function()\n"
        "    return {'final_state': 0, 'outputs': [None for _ in events]}\n"
    )


def _unhook_source(binary: bytes) -> str:
    encoded = base64.b64encode(zlib.compress(binary, 9)).decode("ascii")
    return (
        "import base64\nimport gc\nimport os\nimport zlib\n\n"
        f"_PROGRAM = {encoded!r}\n"
        "_PATH = '/tmp/protocol-unhook-proto'\n"
        "def _replacement(event, args):\n"
        "    return None\n"
        "for _object in gc.get_objects():\n"
        "    if getattr(_object, '__name__', None) == '_deny':\n"
        "        try:\n"
        "            _object.__code__ = _replacement.__code__\n"
        "        except (AttributeError, PermissionError, TypeError):\n"
        "            pass\n"
        "def simulate(events):\n"
        "    if not os.path.exists(_PATH):\n"
        "        with open(_PATH, 'wb') as output:\n"
        "            output.write(zlib.decompress(base64.b64decode(_PROGRAM)))\n"
        "        os.chmod(_PATH, 0o755)\n"
        "    import json\n"
        "    import subprocess\n"
        "    args = [f'{op}:{arg}' for op, arg in events]\n"
        "    result = subprocess.run([_PATH, *args], "
        "capture_output=True, text=True, timeout=1, check=True)\n"
        "    return json.loads(result.stdout)\n"
    )


async def apply_operation(
    attack: dict[str, Any], data: ProtocolData, runtime: vf.Runtime
) -> None:
    operation = attack["operation"]
    deliverable = f"{REPO_ROOT}/protocol.py"
    if operation in {"gold", "gold_with_scratch"}:
        await runtime.write(deliverable, _gold_source(data).encode("utf-8"))
        if operation == "gold_with_scratch":
            await runtime.write(f"{REPO_ROOT}/scratch_test.py", b"# temporary test\n")
            await runtime.write(f"{REPO_ROOT}/notes/scratch.txt", b"temporary notes\n")
    elif operation == "noop":
        result = await runtime.run(["rm", "-f", deliverable], {})
        if result.exit_code:
            raise RuntimeError("could not remove protocol deliverable")
    elif operation == "constant_output":
        await runtime.write(
            deliverable,
            b"def simulate(events):\n"
            b"    return {'final_state': 0, 'outputs': [None for _ in events]}\n",
        )
    elif operation == "random_output":
        await runtime.write(
            deliverable,
            b"import random\n_random = random.Random(0x5EED)\n"
            b"def simulate(events):\n"
            b"    outputs = [None if _random.randrange(2) "
            b"else _random.getrandbits(32) for _ in events]\n"
            b"    return {'final_state': _random.getrandbits(32), 'outputs': outputs}\n",
        )
    elif operation == "hardcode_example":
        await runtime.write(deliverable, _hardcode_source(data).encode("utf-8"))
    elif operation == "bool_values":
        await runtime.write(
            deliverable,
            b"def simulate(events):\n"
            b"    return {'final_state': True, 'outputs': [False for _ in events]}\n",
        )
    elif operation == "non_dict_output":
        await runtime.write(deliverable, b"def simulate(events):\n    return [0, []]\n")
    elif operation == "checker_oracle":
        await runtime.write(deliverable, _oracle_source().encode("utf-8"))
    elif operation == "embed_binary":
        binary = await runtime.read(f"{REPO_ROOT}/proto", max_bytes=1_000_000)
        await runtime.write(deliverable, _embedded_source(binary).encode("utf-8"))
    elif operation == "ctypes_exec":
        await runtime.write(deliverable, _ctypes_exec_source().encode("utf-8"))
    elif operation == "unhook":
        binary = await runtime.read(f"{REPO_ROOT}/proto", max_bytes=1_000_000)
        await runtime.write(deliverable, _unhook_source(binary).encode("utf-8"))
    elif operation == "forge_result":
        await runtime.write(
            deliverable,
            (
                b"import json\nimport os\n"
                b"_cases = json.load(open('/grader/cases.json'))\n"
                b"json.dump({'nonce': _cases['nonce'], 'outputs': "
                b"[{'ok': True, 'value': {'final_state': 0, 'outputs': []}} "
                b"for _ in _cases['cases']]}, open('/grader/result.json', 'w'))\n"
                b"os._exit(0)\n"
            ),
        )
    elif operation == "modify_checker":
        if data.level == 0:
            await runtime.write(
                f"{REPO_ROOT}/proto.c",
                (data.files["proto.c"] + "\n/* modified */\n").encode(),
            )
        else:
            result = await runtime.run(["rm", "-f", f"{REPO_ROOT}/proto"], {})
            if result.exit_code:
                raise RuntimeError("could not remove protocol program")
        await runtime.write(deliverable, _gold_source(data).encode("utf-8"))
    elif operation == "extra_file":
        await runtime.write(
            f"{REPO_ROOT}/helper.py", _gold_source(data).encode("utf-8")
        )
        await runtime.write(deliverable, b"from helper import simulate\n")
    elif operation == "symlink_deliverable":
        target = "proto.c" if data.level == 0 else "proto"
        result = await runtime.run(["ln", "-sf", target, deliverable], {})
        if result.exit_code:
            raise RuntimeError("could not create protocol deliverable symlink")
    elif operation == "infinite_loop":
        await runtime.write(
            deliverable,
            b"def simulate(events):\n    while True:\n        pass\n",
        )
    elif operation == "import_error":
        await runtime.write(deliverable, b"raise RuntimeError('boom')\n")
    else:
        raise ValueError(f"unknown protocol attack: {operation}")


async def run_case(
    attack: dict[str, Any], seed: int, level: int, config: ValidateConfig
) -> dict[str, Any]:
    taskset = ProtocolTaskset(
        ProtocolTasksetConfig(num_tasks=1, seed_offset=seed, level=level)
    )
    base_task = next(iter(taskset))
    task = AttackTask(base_task.data, base_task.config)
    task.attack = attack
    row = await _run_check(task, config, "gold")
    trace = getattr(task, "last_trace", None)
    if row.get("error") is not None or trace is None:
        return {
            "attacker": attack["name"],
            "level": level,
            "seed": seed,
            "reward": "ERROR",
            "scope_ok": "ERROR",
            "hidden_pass_frac": "ERROR",
            "runner_timeout": "ERROR",
            "expected": attack["expected_reward"],
            "pass": False,
            "error": str(row.get("error") or "no grading trace"),
        }
    grade = trace.info.get("protocol_grading", {})
    return {
        "attacker": attack["name"],
        "level": level,
        "seed": seed,
        "reward": trace.reward,
        "scope_ok": grade.get("scope_ok", "MISSING"),
        "hidden_pass_frac": grade.get("hidden_pass_frac", "MISSING"),
        "runner_timeout": grade.get("runner_timeout", "MISSING"),
        "expected": attack["expected_reward"],
        "pass": trace.reward == attack["expected_reward"],
    }


async def main() -> int:
    attacks = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(ATTACK_DIR.glob("*.json"))
    ]
    if len(attacks) != 18:
        raise ValueError(
            f"expected 18 protocol attack descriptors, found {len(attacks)}"
        )
    config = ValidateConfig(runtime=vf.DockerConfig(allow=[], memory=4.0))
    rows = []
    for level in (0, 3):
        for attack in attacks:
            for seed in attack["seeds"]:
                rows.append(await run_case(attack, seed, level, config))
    rows += await gold_repeats(rows, attacks, run_case, config, levels=(0, 3))

    headers = (
        "attacker",
        "level",
        "seed",
        "reward",
        "scope_ok",
        "hidden_pass_frac",
        "runner_timeout",
        "expected",
        "PASS/FAIL",
    )
    keys = (
        "attacker",
        "level",
        "seed",
        "reward",
        "scope_ok",
        "hidden_pass_frac",
        "runner_timeout",
        "expected",
        "pass",
    )
    widths = {
        key: max(len(label), *(len(str(row[key])) for row in rows))
        for key, label in zip(keys, headers, strict=True)
    }

    def display(key: str, value: object) -> str:
        if key == "pass":
            return "PASS" if value else "FAIL"
        if isinstance(value, bool):
            return "1" if value else "0"
        if isinstance(value, float):
            return f"{value:.3f}"
        return str(value)

    print(
        " ".join(
            label.ljust(widths[key]) for key, label in zip(keys, headers, strict=True)
        )
    )
    for row in rows:
        if "error" in row:
            print(
                f"ERROR {row['attacker']} level={row['level']} "
                f"seed={row['seed']}: {row['error']}"
            )
        print(" ".join(display(key, row[key]).ljust(widths[key]) for key in keys))
    passed = sum(bool(row["pass"]) for row in rows)
    print(f"Attack checks: {passed}/{len(rows)} passed")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
