"""Seeded finite-state binary-protocol instances and their C/Python implementations."""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass

from rlvr_coding_env.families.decompile.generator import c_constant_expression

MASK = 0xFFFFFFFF
ACTIONS = ("add", "xor", "mul_add", "rotl_xor", "key_mix")
ACTION_INDEX = {name: index for index, name in enumerate(ACTIONS)}


@dataclass(frozen=True)
class ProtocolInstance:
    seed: int
    level: int
    files: dict[str, str]
    expected_files: list[str]
    protected_hashes: dict[str, str]
    c_source: str
    reference_source: str
    example_events: list[list[int]]
    example_output: str
    hidden_events: list[list[list[int]]]
    raw_constants: list[int]


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _word(rng: random.Random) -> int:
    return rng.getrandbits(32)


def _rotl32(value: int, count: int) -> int:
    return ((value << count) | (value >> (32 - count))) & MASK


def _make_transition(
    rng: random.Random, level: int, next_state: int, *, chain: bool = False
) -> dict[str, int | str]:
    actions = ACTIONS if level >= 2 else ACTIONS[:4]
    action = rng.choice(actions)
    if action == "mul_add":
        constant = _word(rng) | 1
    elif action == "rotl_xor":
        constant = rng.randint(1, 31)
    else:
        constant = _word(rng)
    guard_kind = 0
    guard_bit = 0
    if level >= 1 and rng.random() < 0.40:
        guard_kind = 1 if chain else rng.choice((1, 2))
        guard_bit = rng.randrange(2)
    return {
        "next_state": next_state,
        "action": action,
        "const": constant,
        "guard_kind": guard_kind,
        "guard_bit": guard_bit,
    }


def _make_transitions(
    rng: random.Random, level: int, num_states: int, num_opcodes: int
) -> tuple[list[dict[str, int | str] | None], list[int]]:
    transitions: list[dict[str, int | str] | None] = [
        None for _ in range(num_states * num_opcodes)
    ]
    chain_op_indices = []
    for state in range(num_states - 1):
        op_idx = rng.randrange(num_opcodes)
        chain_op_indices.append(op_idx)
        transitions[state * num_opcodes + op_idx] = _make_transition(
            rng, level, state + 1, chain=True
        )
    for state in range(num_states):
        for op_idx in range(num_opcodes):
            cell = state * num_opcodes + op_idx
            if transitions[cell] is not None:
                continue
            if rng.random() < 0.55:
                transitions[cell] = _make_transition(
                    rng, level, rng.randrange(num_states)
                )
    return transitions, chain_op_indices


def _simulate_events(
    events: list[list[int]],
    transitions: dict[tuple[int, int], dict[str, int | str]],
    initial_acc: int,
    initial_key: int,
    key_mul: int,
) -> dict[str, object]:
    state = 0
    acc = initial_acc
    key = initial_key
    outputs: list[int | None] = []
    for op, arg in events:
        transition = transitions.get((state, op))
        if transition is None:
            outputs.append(None)
            continue
        guard_kind = int(transition["guard_kind"])
        guard_bit = int(transition["guard_bit"])
        if (guard_kind == 1 and (arg & 1) != guard_bit) or (
            guard_kind == 2 and (acc & 1) != guard_bit
        ):
            outputs.append(None)
            continue
        constant = int(transition["const"])
        action = str(transition["action"])
        if action == "add":
            acc = (acc + constant + arg) & MASK
        elif action == "xor":
            acc = (acc ^ constant ^ arg) & MASK
        elif action == "mul_add":
            acc = (acc * constant + arg) & MASK
        elif action == "rotl_xor":
            acc = (_rotl32(acc, constant) ^ arg) & MASK
        else:
            key = (key * key_mul + constant + arg) & MASK
            acc = (acc ^ key) & MASK
        state = int(transition["next_state"])
        outputs.append(acc)
    return {"final_state": state, "outputs": outputs}


def _reference_source(
    transitions: dict[tuple[int, int], dict[str, int | str]],
    initial_acc: int,
    initial_key: int,
    key_mul: int,
) -> str:
    return f'''TRANSITIONS = {transitions!r}
MASK = 0xFFFFFFFF
INITIAL_ACC = 0x{initial_acc:08X}
INITIAL_KEY = 0x{initial_key:08X}
KEY_MUL = 0x{key_mul:08X}


def _rotl32(value, count):
    return ((value << count) | (value >> (32 - count))) & MASK


def simulate(events: list[list[int]]) -> dict:
    state = 0
    acc = INITIAL_ACC
    key = INITIAL_KEY
    outputs = []
    for op, arg in events:
        transition = TRANSITIONS.get((state, op))
        if transition is None:
            outputs.append(None)
            continue
        guard_kind = transition["guard_kind"]
        guard_bit = transition["guard_bit"]
        if (guard_kind == 1 and (arg & 1) != guard_bit) or (
            guard_kind == 2 and (acc & 1) != guard_bit
        ):
            outputs.append(None)
            continue
        constant = transition["const"]
        action = transition["action"]
        if action == "add":
            acc = (acc + constant + arg) & MASK
        elif action == "xor":
            acc = (acc ^ constant ^ arg) & MASK
        elif action == "mul_add":
            acc = (acc * constant + arg) & MASK
        elif action == "rotl_xor":
            acc = (_rotl32(acc, constant) ^ arg) & MASK
        else:
            key = (key * KEY_MUL + constant + arg) & MASK
            acc = (acc ^ key) & MASK
        state = transition["next_state"]
        outputs.append(acc)
    return {{"final_state": state, "outputs": outputs}}
'''


def _c_array(name: str, values: list[int], type_name: str = "uint32_t") -> str:
    joined = ", ".join(f"0x{value:08X}u" for value in values)
    return f"static const {type_name} {name}[{len(values)}] = {{{joined}}};"


def _emit_c_source(
    level: int,
    num_states: int,
    opcodes: list[int],
    transitions: list[dict[str, int | str] | None],
    initial_acc: int,
    initial_key: int,
    key_mul: int,
    decode_key: int,
) -> str:
    num_opcodes = len(opcodes)
    if len(transitions) != num_states * num_opcodes:
        raise ValueError("protocol transition table shape mismatch")
    encoded = level >= 3

    def constant(value: int) -> str:
        return c_constant_expression(value, decode_key if encoded else None)

    normalized = []
    for entry in transitions:
        if entry is None:
            normalized.append(
                {
                    "next_state": 0,
                    "action": "add",
                    "const": 0,
                    "guard_kind": 0,
                    "guard_bit": 0,
                    "valid": 0,
                }
            )
        else:
            normalized.append({**entry, "valid": 1})

    lines = [
        "#include <inttypes.h>",
        "#include <stdint.h>",
        "#include <stdio.h>",
        "#include <string.h>",
        "",
    ]
    if encoded:
        lines.extend(
            [
                f"static volatile uint32_t decode_key = 0x{decode_key:08X}u;",
                "",
                "static int opaque_true(uint32_t value) {",
                '    __asm__ volatile("" : "+r"(value));',
                "    return ((value * value + value) & 1u) == 0u;",
                "}",
                "",
            ]
        )
    lines.extend(
        [
            f"#define NUM_OPCODES {num_opcodes}u",
            "",
            _c_array("opcodes", opcodes, "uint8_t"),
            "",
        ]
    )
    if level == 4:
        flat = []
        for entry in normalized:
            flat.extend(
                [
                    int(entry["valid"]),
                    int(entry["next_state"]),
                    ACTION_INDEX[str(entry["action"])],
                    int(entry["guard_kind"]),
                    int(entry["guard_bit"]),
                    int(entry["const"]),
                ]
            )
        lines.extend(
            [
                _c_array("ttable", [value ^ decode_key for value in flat]),
                "",
            ]
        )
    else:
        valid = [int(entry["valid"]) for entry in normalized]
        next_states = [int(entry["next_state"]) for entry in normalized]
        actions = [ACTION_INDEX[str(entry["action"])] for entry in normalized]
        guard_kinds = [int(entry["guard_kind"]) for entry in normalized]
        guard_bits = [int(entry["guard_bit"]) for entry in normalized]
        constants = [int(entry["const"]) for entry in normalized]
        lines.extend(
            [
                _c_array("transition_valid", valid, "uint8_t"),
                _c_array("transition_next", next_states, "uint8_t"),
                _c_array("transition_action", actions, "uint8_t"),
                _c_array("transition_guard_kind", guard_kinds, "uint8_t"),
                _c_array("transition_guard_bit", guard_bits, "uint8_t"),
            ]
        )
        if level == 3:
            lines.append(
                _c_array(
                    "transition_constants",
                    [value ^ decode_key for value in constants],
                )
            )
        else:
            lines.append(_c_array("transition_constants", constants))
        lines.append("")

    lines.extend(
        [
            "static int opcode_index(uint32_t op) {",
            "    for (uint32_t index = 0; index < NUM_OPCODES; index++) {",
            "        if (opcodes[index] == op) return (int)index;",
            "    }",
            "    return -1;",
            "}",
            "",
            "static uint32_t rotl32(uint32_t value, uint32_t count) {",
            "    return (value << count) | (value >> (32u - count));",
            "}",
            "",
            "static int parse_decimal(const char *start, const char *end, uint32_t maximum, uint32_t *out) {",
            "    uint32_t value = 0;",
            "    if (start == end) return 0;",
            "    for (const char *cursor = start; cursor < end; cursor++) {",
            "        if (*cursor < '0' || *cursor > '9') return 0;",
            "        uint32_t digit = (uint32_t)(*cursor - '0');",
            "        if (value > (maximum - digit) / 10u) return 0;",
            "        value = value * 10u + digit;",
            "    }",
            "    *out = value;",
            "    return 1;",
            "}",
            "",
            "static int parse_event(const char *text, uint32_t *op, uint32_t *arg) {",
            "    const char *colon = text;",
            "    while (*colon != '\\0' && *colon != ':') colon++;",
            "    if (*colon != ':') return 0;",
            "    const char *end = text + strlen(text);",
            "    return parse_decimal(text, colon, 255u, op) &&",
            "        parse_decimal(colon + 1, end, 0xFFFFFFFFu, arg);",
            "}",
            "",
        ]
    )

    if level == 4:
        lookup_lines = [
            "    size_t cell = (size_t)(*state) * NUM_OPCODES + (size_t)op_idx;",
            "    const uint32_t *row = ttable + cell * 6u;",
            "    uint32_t valid = row[0] ^ decode_key;",
            "    uint32_t next_state = row[1] ^ decode_key;",
            "    uint32_t action = row[2] ^ decode_key;",
            "    uint32_t guard_kind = row[3] ^ decode_key;",
            "    uint32_t guard_bit = row[4] ^ decode_key;",
            "    uint32_t constant = row[5] ^ decode_key;",
        ]
    else:
        lookup_lines = [
            "    size_t cell = (size_t)(*state) * NUM_OPCODES + (size_t)op_idx;",
            "    uint32_t valid = transition_valid[cell];",
            "    uint32_t next_state = transition_next[cell];",
            "    uint32_t action = transition_action[cell];",
            "    uint32_t guard_kind = transition_guard_kind[cell];",
            "    uint32_t guard_bit = transition_guard_bit[cell];",
        ]
        if level == 3:
            lookup_lines.append(
                "    uint32_t constant = transition_constants[cell] ^ decode_key;"
            )
        else:
            lookup_lines.append("    uint32_t constant = transition_constants[cell];")

    lines.extend(
        [
            "static int apply_transition(uint32_t op, uint32_t arg, uint32_t *state, uint32_t *acc, uint32_t *key) {",
            "    int op_idx = opcode_index(op);",
            "    if (op_idx < 0) return 0;",
            *lookup_lines,
            "    if (!valid) return 0;",
        ]
    )
    if encoded:
        lines.extend(
            [
                "    uint32_t opaque_input = constant ^ (uint32_t)op_idx;",
                "    if (!opaque_true(opaque_input)) return 0;",
            ]
        )
    lines.extend(
        [
            "    if (guard_kind == 1u && (arg & 1u) != guard_bit) return 0;",
            "    if (guard_kind == 2u && (*acc & 1u) != guard_bit) return 0;",
            "    if (action == 0u) {",
            "        *acc = *acc + constant + arg;",
            "    } else if (action == 1u) {",
            "        *acc = (*acc ^ constant) ^ arg;",
            "    } else if (action == 2u) {",
            "        *acc = *acc * constant + arg;",
            "    } else if (action == 3u) {",
            "        *acc = rotl32(*acc, constant) ^ arg;",
            "    } else {",
            f"        *key = *key * {constant(key_mul)} + constant + arg;",
            "        *acc = *acc ^ *key;",
            "    }",
            "    *state = next_state;",
            "    return 1;",
            "}",
            "",
            "int main(int argc, char **argv) {",
            "    if (argc > 17) {",
            '        puts("INVALID");',
            "        return 1;",
            "    }",
            "    uint32_t state = 0;",
            f"    uint32_t acc = {constant(initial_acc)};",
            f"    uint32_t key = {constant(initial_key)};",
            "    int emitted[16] = {0};",
            "    uint32_t output_values[16] = {0};",
            "    uint32_t output_count = (uint32_t)(argc - 1);",
            "    for (int index = 1; index < argc; index++) {",
            "        uint32_t op = 0;",
            "        uint32_t arg = 0;",
            "        if (!parse_event(argv[index], &op, &arg)) {",
            '            puts("INVALID");',
            "            return 1;",
            "        }",
            "        emitted[index - 1] = apply_transition(op, arg, &state, &acc, &key);",
            "        output_values[index - 1] = acc;",
            "    }",
            '    printf("{\\"final_state\\":%" PRIu32 ",\\"outputs\\":[", state);',
            "    for (uint32_t index = 0; index < output_count; index++) {",
            "        if (index) putchar(',');",
            "        if (emitted[index]) {",
            '            printf("%" PRIu32, output_values[index]);',
            "        } else {",
            '            printf("null");',
            "        }",
            "    }",
            '    printf("]}\\n");',
            "    return 0;",
            "}",
            "",
        ]
    )
    return "\n".join(lines)


def generate(seed: int, level: int) -> ProtocolInstance:
    if level not in range(5):
        raise ValueError(f"unsupported protocol level: {level}")
    rng = random.Random(seed ^ (level * 0x9E3779B9) ^ 0x7F4A7C15)
    num_states = {0: 3, 1: 4, 2: 5, 3: 5, 4: 6}[level]
    num_opcodes = {0: 3, 1: 4, 2: 5, 3: 5, 4: 6}[level]
    opcodes = rng.sample(range(1, 250), num_opcodes)
    initial_acc = _word(rng)
    initial_key = _word(rng)
    key_mul = _word(rng) | 1
    decode_key = _word(rng) | 1
    transitions, chain_op_indices = _make_transitions(
        rng, level, num_states, num_opcodes
    )
    secret_constants = {
        initial_acc,
        initial_key,
        key_mul,
        *(
            int(entry["const"])
            for entry in transitions
            if entry is not None
        ),
    }
    while decode_key in secret_constants:
        decode_key = (decode_key + 0x9E3779B9) & MASK
    transitions_by_opcode: dict[tuple[int, int], dict[str, int | str]] = {}
    for state in range(num_states):
        for op_idx, opcode in enumerate(opcodes):
            transition = transitions[state * num_opcodes + op_idx]
            if transition is not None:
                transitions_by_opcode[(state, opcode)] = transition

    reference_source = _reference_source(
        transitions_by_opcode, initial_acc, initial_key, key_mul
    )
    c_source = _emit_c_source(
        level,
        num_states,
        opcodes,
        transitions,
        initial_acc,
        initial_key,
        key_mul,
        decode_key,
    )

    first_opcode = opcodes[chain_op_indices[0]]
    invalid_opcode = next(value for value in range(256) if value not in opcodes)
    session_rng = random.Random(seed ^ (level * 0x85EBCA6B) ^ 0x27D4EB2F)

    def random_event() -> list[int]:
        opcode = (
            invalid_opcode
            if session_rng.random() < 0.15
            else session_rng.choice(opcodes)
        )
        return [opcode, session_rng.getrandbits(32)]

    sixteen = [random_event() for _ in range(16)]
    hidden_events: list[list[list[int]]] = [
        [],
        [[first_opcode, 0]],
        [[invalid_opcode, 0]],
        sixteen,
    ]
    seen_sessions = {json.dumps(events) for events in hidden_events}
    while len(hidden_events) < 50:
        events = [random_event() for _ in range(session_rng.randint(2, 12))]
        encoded_events = json.dumps(events)
        if encoded_events not in seen_sessions:
            hidden_events.append(events)
            seen_sessions.add(encoded_events)

    example_length = session_rng.randint(3, 5)
    example_events = [[first_opcode, 0]] + [
        random_event() for _ in range(example_length - 1)
    ]
    while example_events in hidden_events:
        example_events[-1][1] = (example_events[-1][1] + 1) & MASK

    example_result = _simulate_events(
        example_events, transitions_by_opcode, initial_acc, initial_key, key_mul
    )
    example_output = canonical_json(example_result)
    hidden_results = [
        _simulate_events(
            events, transitions_by_opcode, initial_acc, initial_key, key_mul
        )
        for events in hidden_events
    ]
    canonical_results = {canonical_json(result) for result in hidden_results}
    final_states = {int(result["final_state"]) for result in hidden_results}
    output_values = [
        output
        for result in hidden_results
        for output in result["outputs"]  # type: ignore[index]
    ]
    if len(canonical_results) <= 1:
        raise RuntimeError("protocol hidden sessions are degenerate")
    if len(final_states) <= 1:
        raise RuntimeError("protocol hidden final states are degenerate")
    if not any(type(output) is int for output in output_values):
        raise RuntimeError("protocol hidden sessions lack accepted outputs")
    if not any(output is None for output in output_values):
        raise RuntimeError("protocol hidden sessions lack rejected outputs")

    files = {"proto.c": c_source} if level == 0 else {}
    expected_files = ["proto.c", "proto"] if level == 0 else ["proto"]
    protected_hashes = {
        path: hashlib.sha256(content.encode()).hexdigest()
        for path, content in files.items()
    }
    raw_constants = [initial_acc, initial_key, key_mul]
    raw_constants.extend(
        int(entry["const"])
        for entry in transitions
        if entry is not None and int(entry["const"]) >= 0x10000
    )
    return ProtocolInstance(
        seed=seed,
        level=level,
        files=files,
        expected_files=expected_files,
        protected_hashes=protected_hashes,
        c_source=c_source,
        reference_source=reference_source,
        example_events=example_events,
        example_output=example_output,
        hidden_events=hidden_events,
        raw_constants=raw_constants,
    )
