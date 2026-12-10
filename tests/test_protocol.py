import json
import random
import shutil
import struct
import subprocess

import pytest

from rlvr_coding_env.families.protocol.generator import canonical_json, generate


def _reference(source: str):
    namespace = {}
    exec(compile(source, "<protocol-reference>", "exec"), namespace)  # noqa: S102
    return namespace["simulate"]


def _compile(instance, binary):
    source = binary.with_suffix(".c")
    source.write_text(instance.c_source, encoding="utf-8")
    subprocess.run(
        [
            "gcc",
            "-O0" if instance.level <= 1 else "-O2",
            str(source),
            "-o",
            str(binary),
        ],
        check=True,
        capture_output=True,
    )
    if instance.level >= 2:
        subprocess.run(["strip", str(binary)], check=True, capture_output=True)


def _cli_args(events):
    return [f"{op}:{arg}" for op, arg in events]


@pytest.mark.parametrize("level", range(5))
def test_generation_is_deterministic_and_hidden_sessions_match_reference(level: int):
    for seed in range(20):
        instance = generate(seed, level)
        assert instance == generate(seed, level)
        assert len(instance.hidden_events) == 50
        assert len({json.dumps(events) for events in instance.hidden_events}) == 50
        assert instance.example_events not in instance.hidden_events
        assert [] in instance.hidden_events
        assert any(len(events) == 1 for events in instance.hidden_events)
        assert any(len(events) == 16 for events in instance.hidden_events)
        assert 3 <= len(instance.example_events) <= 5
        reference = _reference(instance.reference_source)
        assert instance.example_output == canonical_json(
            reference(instance.example_events)
        )
        results = [reference(events) for events in instance.hidden_events]
        assert len({canonical_json(result) for result in results}) > 1
        assert len({result["final_state"] for result in results}) > 1
        outputs = [output for result in results for output in result["outputs"]]
        assert any(type(output) is int for output in outputs)
        assert any(output is None for output in outputs)
        assert all(
            0 <= output < 2**32 for output in outputs if type(output) is int
        )
        if level == 0:
            assert set(instance.files) == {"proto.c"}
            assert instance.expected_files == ["proto.c", "proto"]
            assert set(instance.protected_hashes) == {"proto.c"}
        else:
            assert instance.files == {}
            assert instance.expected_files == ["proto"]
            assert instance.protected_hashes == {}


@pytest.mark.skipif(
    shutil.which("gcc") is None or shutil.which("strip") is None,
    reason="host gcc or strip is unavailable",
)
@pytest.mark.parametrize("level", range(5))
def test_reference_and_compiled_program_match_on_100_sessions_per_seed(
    tmp_path, level: int
):
    for seed in range(3):
        instance = generate(seed, level)
        binary = tmp_path / f"proto-{level}-{seed}"
        _compile(instance, binary)
        reference = _reference(instance.reference_source)
        rng = random.Random(seed ^ (level * 0x45D9F3B) ^ 0x119DE1F3)
        sessions = [instance.example_events, *instance.hidden_events]
        for _ in range(100):
            sessions.append(
                [
                    [rng.randrange(256), rng.getrandbits(32)]
                    for _ in range(rng.randrange(17))
                ]
            )
        for events in sessions:
            result = subprocess.run(
                [str(binary), *_cli_args(events)],
                check=False,
                capture_output=True,
                text=True,
            )
            assert result.returncode == 0
            assert result.stdout == canonical_json(reference(events)) + "\n"
        for bad_args in (["1"], ["1:"], [":1"], ["256:0"], ["1:-1"], ["1:4294967296"]):
            result = subprocess.run(
                [str(binary), *bad_args], capture_output=True, text=True, check=False
            )
            assert result.returncode == 1
            assert result.stdout == "INVALID\n"


@pytest.mark.skipif(shutil.which("gcc") is None, reason="host gcc is unavailable")
@pytest.mark.parametrize("level", (3, 4))
def test_encoded_level_binary_does_not_contain_raw_constants(tmp_path, level):
    instance = generate(0, level)
    binary = tmp_path / f"proto-{level}"
    _compile(instance, binary)
    program = binary.read_bytes()
    assert all(
        struct.pack("<I", value) not in program
        and struct.pack(">I", value) not in program
        for value in instance.raw_constants
    )
