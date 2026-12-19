import random
import shutil
import struct
import subprocess

import pytest

from rlvr_coding_env.families.decompile.generator import (
    CRYPTO_HELPERS_PY,
    generate,
)
from rlvr_coding_env.families.decompile.taskset import (
    DecompileTaskset,
    DecompileTasksetConfig,
)


def _reference(source: str):
    namespace = {}
    exec(compile(source, "<decompile-reference>", "exec"), namespace)  # noqa: S102
    return namespace["f"]


def _compile(instance, binary, optimize: str):
    if instance.c_units:
        build = binary.with_name(binary.name + "-units")
        build.mkdir()
        for name, content in instance.c_units.items():
            (build / name).write_text(content, encoding="utf-8")
        objects = []
        for name in sorted(name for name in instance.c_units if name.endswith(".c")):
            obj = build / f"{name[:-2]}.o"
            subprocess.run(
                [
                    "gcc",
                    "-O2",
                    "-fno-inline",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-c",
                    str(build / name),
                    "-o",
                    str(obj),
                ],
                check=True,
                capture_output=True,
            )
            objects.append(str(obj))
        subprocess.run(
            ["gcc", *objects, "-o", str(binary)],
            check=True,
            capture_output=True,
        )
    else:
        source = binary.with_suffix(".c")
        source.write_text(instance.c_source, encoding="utf-8")
        subprocess.run(
            ["gcc", optimize, str(source), "-o", str(binary)],
            check=True,
            capture_output=True,
        )
    if instance.level >= 2:
        subprocess.run(["strip", str(binary)], check=True, capture_output=True)


def _run(binary, xs: list[int]) -> int:
    result = subprocess.run(
        [str(binary), *(str(value) for value in xs)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    return int(result.stdout.strip())


@pytest.mark.parametrize("level", range(10))
def test_generation_is_deterministic_and_has_required_hidden_shapes(level: int):
    for seed in range(20):
        instance = generate(seed, level)
        assert instance == generate(seed, level)
        assert len(instance.hidden_inputs) == 50
        assert len({tuple(xs) for xs in instance.hidden_inputs}) == 50
        assert [] in instance.hidden_inputs
        assert any(len(xs) == 1 for xs in instance.hidden_inputs)
        assert [0, 0xFFFFFFFF] in instance.hidden_inputs
        assert any(len(xs) == 12 for xs in instance.hidden_inputs)
        assert all(
            len(xs) <= 12 and all(0 <= value <= 0xFFFFFFFF for value in xs)
            for xs in [instance.example_input, *instance.hidden_inputs]
        )
        reference = _reference(instance.reference_source)
        assert all(
            type(reference(xs)) is int and 0 <= reference(xs) <= 0xFFFFFFFF
            for xs in instance.hidden_inputs
        )
        assert len({reference(xs) for xs in instance.hidden_inputs}) > 1
        if level == 0:
            assert set(instance.files) == {"prog.c"}
            assert instance.expected_files == ["prog.c", "prog"]
        else:
            assert instance.files == {}
            assert instance.expected_files == ["prog"]


def test_level_zero_is_single_fold_stage_with_single_step_finalizer():
    fold_markers = (
        "acc = (acc + x) & MASK",
        "acc ^= x",
        "acc = (acc * 0x",
    )
    for seed in range(100):
        instance = generate(seed, 0)
        reference_source = instance.reference_source
        reference_lines = reference_source.splitlines()
        assert sum(marker in reference_source for marker in fold_markers) == 1
        assert sum(
            line.startswith("    acc ^= acc >> ") for line in reference_lines
        ) == 1
        assert not any(
            line.startswith("    acc = (acc * 0x") for line in reference_lines
        )
        assert "final_multiplier" not in instance.c_source
        assert "final_b" not in instance.c_source
        initial_line = next(
            line
            for line in reference_lines
            if line.startswith("    acc = 0x")
        )
        initial = int(initial_line.strip().split("0x")[1], 16)
        assert instance.raw_constants[0] == initial
        assert all(
            f"0x{value:08X}u" in instance.c_source
            for value in instance.raw_constants
        )
        reference = _reference(reference_source)
        assert len({reference(xs) for xs in instance.hidden_inputs}) > 1


@pytest.mark.skipif(shutil.which("gcc") is None, reason="host gcc is unavailable")
@pytest.mark.parametrize("level", range(10))
def test_reference_matches_compiled_program_on_200_inputs_per_seed(
    tmp_path, level: int
):
    for seed in range(20):
        instance = generate(seed, level)
        binary = tmp_path / f"prog-{level}-{seed}"
        optimize = "-O0" if level <= 1 else "-O2"
        _compile(instance, binary, optimize)
        reference = _reference(instance.reference_source)
        rng = random.Random(seed ^ (level * 0x9E3779B9) ^ 0x243F6A88)
        inputs = [instance.hidden_inputs[index] for index in range(4)]
        inputs.extend(
            [
                [rng.getrandbits(32) for _ in range(rng.randint(0, 12))]
                for _ in range(200)
            ]
        )
        for xs in inputs:
            assert _run(binary, xs) == reference(xs)


@pytest.mark.skipif(
    shutil.which("gcc") is None or shutil.which("objdump") is None,
    reason="host gcc or objdump is unavailable",
)
def test_level_three_flattening_increases_disassembly_size(tmp_path):
    counts = []
    for level in (2, 3):
        instance = generate(0, level)
        binary = tmp_path / f"prog-{level}"
        _compile(instance, binary, "-O2")
        disassembly = subprocess.run(
            ["objdump", "-d", str(binary)],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        counts.append(len(disassembly.splitlines()))
    assert counts[1] > counts[0]


@pytest.mark.skipif(shutil.which("gcc") is None, reason="host gcc is unavailable")
@pytest.mark.parametrize("level", [4, 5, 6, 7, 8, 9])
def test_encoded_level_binary_does_not_contain_raw_data_constants(tmp_path, level):
    instance = generate(0, level)
    binary = tmp_path / f"prog-{level}"
    _compile(instance, binary, "-O2")
    program = binary.read_bytes()
    assert all(
        struct.pack("<I", value) not in program
        and struct.pack(">I", value) not in program
        for value in instance.raw_constants
    )


def test_level_seven_reuses_the_level_five_real_program():
    for seed in range(10):
        five = generate(seed, 5)
        seven = generate(seed, 7)
        assert seven.reference_source == five.reference_source
        assert seven.example_input == five.example_input
        assert seven.example_output == five.example_output
        assert seven.hidden_inputs == five.hidden_inputs


def test_level_seven_adds_executed_decoy_stages_and_strings():
    five = generate(0, 5)
    seven = generate(0, 7)
    assert five.c_source.count("__attribute__((noinline))") == 8
    assert "void decoy_" not in five.c_source
    assert seven.c_source.count("__attribute__((noinline))") == 12
    assert seven.c_source.count("void decoy_") == 4
    assert "k < 12u" in seven.c_source
    assert "static volatile uint32_t sink;" in seven.c_source
    assert "static const char *volatile tag;" in seven.c_source


def test_crypto_helpers_known_answer_vectors():
    import zlib

    namespace = {}
    exec(  # noqa: S102
        compile(CRYPTO_HELPERS_PY, "<crypto-helpers>", "exec"), namespace
    )
    crc_table, crc_update = namespace["crc_table"], namespace["crc_update"]
    table = crc_table(0xEDB88320)
    for data in (b"", b"a", b"hello world", bytes(range(256)), b"\x00" * 33):
        assert crc_update(0xFFFFFFFF, data, table) == zlib.crc32(data) ^ 0xFFFFFFFF
    keystream = namespace["rc4_keystream"](b"Key", 9)
    plaintext = b"Plaintext"
    assert (
        bytes(a ^ b for a, b in zip(keystream, plaintext))
        == bytes.fromhex("BBF316E8D940AF0AD3")
    )


def test_level_eight_reference_uses_all_crypto_stages():
    for seed in range(20):
        instance = generate(seed, 8)
        source = instance.reference_source
        assert source.count("xtea32(") >= 2  # def + call site
        assert source.count("crc_update(") >= 2
        assert source.count("rc4_keystream(") >= 2
        kinds = [
            line.strip()
            for line in instance.c_source.splitlines()
            if "__attribute__((noinline))" in line
        ]
        assert len(kinds) == 6

def test_level_nine_multi_tu_units_are_deterministic_and_linked():
    first = generate(0, 9)
    assert first == generate(0, 9)
    assert sorted(first.c_units) == [
        "cipher.c",
        "common.h",
        "dispatch.c",
        "main.c",
        "state.c",
    ]
    assert first.c_source == (chr(10) * 2).join(
        f"/* === {name} === */" + chr(10) + first.c_units[name]
        for name in sorted(first.c_units)
    )
    assert "struct Ctx" in first.c_units["common.h"]
    assert "run_pipeline" in first.c_units["dispatch.c"]
    assert "static const stage_fn table[]" in first.c_units["dispatch.c"]
    assert "static const uint8_t schedule[]" in first.c_units["dispatch.c"]
    assert "volatile uint32_t ka" in first.c_units["main.c"]
    assert first.c_units["cipher.c"].count("void decoy_") == 2
    assert "stage_0" in first.c_units["cipher.c"]
    assert "stage_3" in first.c_units["state.c"]


def test_level_nine_reference_is_valid_nondegenerate_and_constants_populated():
    for seed in range(10):
        instance = generate(seed, 9)
        reference = _reference(instance.reference_source)
        outputs = [reference(xs) for xs in instance.hidden_inputs]
        assert all(type(value) is int and 0 <= value <= 0xFFFFFFFF for value in outputs)
        assert len(set(outputs)) > 1
        assert len(instance.raw_constants) >= 18
        assert instance.example_output == reference(instance.example_input)


def test_decompile_taskset_loads_level_nine():
    task = DecompileTaskset(DecompileTasksetConfig(num_tasks=1, level=9)).load()[0]
    assert task.data.level == 9
    assert sorted(task.data.c_units) == [
        "cipher.c",
        "common.h",
        "dispatch.c",
        "main.c",
        "state.c",
    ]


@pytest.mark.parametrize(
    ("level", "seed"),
    [(5, 78), (5, 200), (6, 50), (6, 172), (8, 1), (9, 284)],
)
def test_regression_seeds_are_diverse_and_value_dependent(level: int, seed: int):
    instance = generate(seed, level)
    reference = _reference(instance.reference_source)
    outputs = [reference(xs) for xs in instance.hidden_inputs]
    assert len(set(outputs)) >= 16
    assert any(
        reference(xs) != reference([x ^ 0x9E3779B9 for x in xs])
        for xs in instance.hidden_inputs
        if xs
    )

