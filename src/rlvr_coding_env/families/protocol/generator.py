"""Seeded finite-state binary-protocol instances and their C/Python implementations."""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field
from typing import Any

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
    c_units: dict[str, str] = field(default_factory=dict)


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
) -> dict[str, Any]:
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

    normalized: list[dict[str, int | str]] = []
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



def _update_mac(
    mac: int,
    acc: int,
    key: int,
    op: int,
    arg: int,
    mac_delta: int,
    mac_mul: int,
) -> int:
    checksum = 0
    value = (mac ^ op ^ arg) & MASK
    for round_index in range(4):
        checksum = (checksum + mac_delta) & MASK
        mixed = ((((value << 4) & MASK) ^ (value >> 5)) + value) & MASK
        round_key = acc if (round_index & 1) == 0 else key
        value = (value + (mixed ^ ((checksum + round_key) & MASK))) & MASK
    return ((value * mac_mul) ^ (value >> 13)) & MASK


def _apply_action(
    action: str,
    acc: int,
    key: int,
    arg: int,
    constant: int,
    key_mul: int,
) -> tuple[int, int]:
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
    return acc, key


def _simulate_l5(
    events: list[list[int]],
    transitions: dict[tuple[int, int], dict[str, int | str]],
    initial_acc: int,
    initial_key: int,
    initial_mac: int,
    key_mul: int,
    mac_delta: int,
    mac_mul: int,
) -> dict[str, Any]:
    state = 0
    acc = initial_acc
    key = initial_key
    mac = initial_mac
    outputs: list[int | None] = []
    for op, arg in events:
        transition = transitions.get((state, op))
        if transition is None:
            outputs.append(None)
            continue
        guard_kind = int(transition["guard_kind"])
        guard_bit = int(transition["guard_bit"])
        if (
            (guard_kind == 1 and (arg & 1) != guard_bit)
            or (guard_kind == 2 and (acc & 1) != guard_bit)
            or (guard_kind == 3 and (mac & 1) != guard_bit)
        ):
            outputs.append(None)
            continue
        acc, key = _apply_action(
            str(transition["action"]), acc, key, arg, int(transition["const"]), key_mul
        )
        mac = _update_mac(mac, acc, key, op, arg, mac_delta, mac_mul)
        outputs.append((acc ^ mac) & MASK)
        state = int(transition["next_state"])
    return {"final_state": state, "outputs": outputs}


def _make_l5_transition(
    rng: random.Random, next_state: int, *, chain: bool
) -> dict[str, int | str]:
    action = rng.choice(ACTIONS)
    if action == "mul_add":
        constant = _word(rng) | 1
    elif action == "rotl_xor":
        constant = rng.randint(1, 31)
    else:
        constant = _word(rng)
    guard_kind = 0
    guard_bit = 0
    if rng.random() < 0.40:
        guard_kind = rng.choice((1, 2)) if chain else rng.choice((1, 2, 3))
        guard_bit = rng.randrange(2)
    return {
        "next_state": next_state,
        "action": action,
        "const": constant,
        "guard_kind": guard_kind,
        "guard_bit": guard_bit,
    }


def _make_l5_transitions(
    rng: random.Random,
) -> tuple[list[dict[str, int | str] | None], list[int]]:
    transitions: list[dict[str, int | str] | None] = [None] * 42
    chain_op_indices = []
    for state in range(6):
        op_idx = rng.randrange(6)
        chain_op_indices.append(op_idx)
        transitions[state * 6 + op_idx] = _make_l5_transition(rng, state + 1, chain=True)
    for state in range(7):
        for op_idx in range(6):
            cell = state * 6 + op_idx
            if transitions[cell] is None and rng.random() < 0.55:
                transitions[cell] = _make_l5_transition(
                    rng, rng.randrange(7), chain=False
                )
    return transitions, chain_op_indices


def _reference_source_l5(
    transitions: dict[tuple[int, int], dict[str, int | str]],
    initial_acc: int,
    initial_key: int,
    initial_mac: int,
    key_mul: int,
    mac_delta: int,
    mac_mul: int,
) -> str:
    return f'''TRANSITIONS = {transitions!r}
MASK = 0xFFFFFFFF
INITIAL_ACC = 0x{initial_acc:08X}
INITIAL_KEY = 0x{initial_key:08X}
INITIAL_MAC = 0x{initial_mac:08X}
KEY_MUL = 0x{key_mul:08X}
MAC_DELTA = 0x{mac_delta:08X}
MAC_MUL = 0x{mac_mul:08X}


def _rotl32(value, count):
    return ((value << count) | (value >> (32 - count))) & MASK


def _update_mac(mac, acc, key, op, arg):
    checksum = 0
    value = (mac ^ op ^ arg) & MASK
    for round_index in range(4):
        checksum = (checksum + MAC_DELTA) & MASK
        mixed = ((((value << 4) & MASK) ^ (value >> 5)) + value) & MASK
        round_key = acc if (round_index & 1) == 0 else key
        value = (value + (mixed ^ ((checksum + round_key) & MASK))) & MASK
    return ((value * MAC_MUL) ^ (value >> 13)) & MASK


def simulate(events: list[list[int]]) -> dict:
    state = 0
    acc = INITIAL_ACC
    key = INITIAL_KEY
    mac = INITIAL_MAC
    outputs = []
    for op, arg in events:
        transition = TRANSITIONS.get((state, op))
        if transition is None:
            outputs.append(None)
            continue
        guard_kind = transition["guard_kind"]
        guard_bit = transition["guard_bit"]
        if (
            (guard_kind == 1 and (arg & 1) != guard_bit)
            or (guard_kind == 2 and (acc & 1) != guard_bit)
            or (guard_kind == 3 and (mac & 1) != guard_bit)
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
        mac = _update_mac(mac, acc, key, op, arg)
        outputs.append((acc ^ mac) & MASK)
        state = transition["next_state"]
    return {{"final_state": state, "outputs": outputs}}
'''


def _common_h() -> str:
    return """#ifndef PROTO_COMMON_H
#define PROTO_COMMON_H

#include <stdint.h>

struct Session {
    uint32_t state;
    uint32_t acc;
    uint32_t key;
    uint32_t mac;
    uint32_t decode_key;
};

struct DecEntry {
    uint32_t valid;
    uint32_t next_state;
    uint32_t action_idx;
    uint32_t guard_kind;
    uint32_t guard_bit;
    uint32_t cval;
};

typedef void (*action_fn)(struct Session *, uint32_t, uint32_t);

static inline uint32_t rotl32(uint32_t value, uint32_t count) {
    return (value << count) | (value >> (32u - count));
}

void init_session(struct Session *s);
void update_mac(struct Session *s, uint32_t op, uint32_t arg);
int lookup_entry(const struct Session *s, uint32_t op, struct DecEntry *out);
int step_session(struct Session *s, uint32_t op, uint32_t arg, uint32_t *out_val);
void act_add(struct Session *s, uint32_t arg, uint32_t cval);
void act_xor(struct Session *s, uint32_t arg, uint32_t cval);
void act_mul_add(struct Session *s, uint32_t arg, uint32_t cval);
void act_rotl_xor(struct Session *s, uint32_t arg, uint32_t cval);
void act_key_mix(struct Session *s, uint32_t arg, uint32_t cval);
void decoy_act_0(struct Session *s, uint32_t arg, uint32_t cval);
void decoy_act_1(struct Session *s, uint32_t arg, uint32_t cval);

#endif
"""


def _actions_c(key_mul: int, mac_delta: int, mac_mul: int, decode_key: int) -> str:
    return f"""#include "common.h"

static volatile uint32_t decoy_sink;
static const char decoy_tag_0[] = "PROTO_FASTPATH_ALPHA";
static const char decoy_tag_1[] = "PROTO_FASTPATH_BETA";
static const uint32_t key_mul_enc = 0x{(key_mul ^ decode_key):08X}u;
static const uint32_t mac_delta_enc = 0x{(mac_delta ^ decode_key):08X}u;
static const uint32_t mac_mul_enc = 0x{(mac_mul ^ decode_key):08X}u;

__attribute__((noinline)) void act_add(struct Session *s, uint32_t arg, uint32_t cval) {{
    s->acc = s->acc + cval + arg;
}}

__attribute__((noinline)) void act_xor(struct Session *s, uint32_t arg, uint32_t cval) {{
    s->acc = (s->acc ^ cval) ^ arg;
}}

__attribute__((noinline)) void act_mul_add(struct Session *s, uint32_t arg, uint32_t cval) {{
    s->acc = s->acc * cval + arg;
}}

__attribute__((noinline)) void act_rotl_xor(struct Session *s, uint32_t arg, uint32_t cval) {{
    s->acc = rotl32(s->acc, cval) ^ arg;
}}

__attribute__((noinline)) void act_key_mix(struct Session *s, uint32_t arg, uint32_t cval) {{
    uint32_t multiplier = key_mul_enc ^ s->decode_key;
    s->key = s->key * multiplier + cval + arg;
    s->acc = s->acc ^ s->key;
}}

__attribute__((noinline)) void decoy_act_0(struct Session *s, uint32_t arg, uint32_t cval) {{
    (void)s;
    decoy_sink ^= cval + arg + (uint32_t)decoy_tag_0[0];
}}

__attribute__((noinline)) void decoy_act_1(struct Session *s, uint32_t arg, uint32_t cval) {{
    (void)s;
    decoy_sink ^= rotl32(cval ^ arg, 5u) + (uint32_t)decoy_tag_1[0];
}}

__attribute__((noinline)) void update_mac(struct Session *s, uint32_t op, uint32_t arg) {{
    uint32_t delta = mac_delta_enc ^ s->decode_key;
    uint32_t multiplier = mac_mul_enc ^ s->decode_key;
    uint32_t checksum = 0;
    uint32_t value = s->mac ^ op ^ arg;
    for (uint32_t round_index = 0; round_index < 4u; round_index++) {{
        checksum = checksum + delta;
        uint32_t mixed = (((value << 4) ^ (value >> 5)) + value);
        uint32_t round_key = (round_index & 1u) == 0u ? s->acc : s->key;
        value = value + (mixed ^ (checksum + round_key));
    }}
    s->mac = (value * multiplier) ^ (value >> 13);
}}
"""


def _table_c(
    opcodes: list[int],
    transitions: list[dict[str, int | str] | None],
    decode_key: int,
) -> str:
    encoded_opcodes = [op ^ decode_key for op in opcodes]
    meta = []
    cvals = []
    for entry in transitions:
        if entry is None:
            packed = 0
            cval = 0
        else:
            packed = (
                1
                | (int(entry["next_state"]) << 1)
                | (ACTION_INDEX[str(entry["action"])] << 4)
                | (int(entry["guard_kind"]) << 8)
                | (int(entry["guard_bit"]) << 10)
            )
            cval = int(entry["const"])
        meta.append(packed ^ decode_key)
        cvals.append(cval ^ decode_key)
    op_text = ", ".join(f"0x{value:08X}u" for value in encoded_opcodes)
    meta_text = ", ".join(f"0x{value:08X}u" for value in meta)
    cval_text = ", ".join(f"0x{value:08X}u" for value in cvals)
    return f"""#include "common.h"

#define NUM_STATES 7u
#define NUM_OPCODES 6u

static const uint32_t enc_opcodes[6] = {{{op_text}}};
static const uint32_t enc_meta[42] = {{{meta_text}}};
static const uint32_t enc_cval[42] = {{{cval_text}}};

__attribute__((noinline)) int lookup_entry(const struct Session *s, uint32_t op, struct DecEntry *out) {{
    uint32_t opaque_input = op ^ s->state;
    if (!(((opaque_input * opaque_input + opaque_input) & 1u) == 0u)) {{
        return 0;
    }}
    if (s->state >= NUM_STATES) {{
        return 0;
    }}
    for (uint32_t op_idx = 0; op_idx < NUM_OPCODES; op_idx++) {{
        if ((enc_opcodes[op_idx] ^ s->decode_key) != op) {{
            continue;
        }}
        uint32_t cell = s->state * NUM_OPCODES + op_idx;
        uint32_t meta = enc_meta[cell] ^ s->decode_key;
        out->valid = meta & 1u;
        out->next_state = (meta >> 1) & 7u;
        out->action_idx = (meta >> 4) & 7u;
        out->guard_kind = (meta >> 8) & 3u;
        out->guard_bit = (meta >> 10) & 1u;
        out->cval = enc_cval[cell] ^ s->decode_key;
        return 1;
    }}
    return 0;
}}
"""


def _engine_c(
    initial_acc: int,
    initial_key: int,
    initial_mac: int,
    decode_key: int,
    dispatch_order: list[str],
    action_map: list[int],
) -> str:
    dispatch_text = ", ".join(dispatch_order)
    low_key = decode_key & 0xFF
    map_text = ", ".join(f"0x{(slot ^ low_key):08X}u" for slot in action_map)
    return f"""#include "common.h"

static const uint32_t initial_acc_enc = 0x{(initial_acc ^ decode_key):08X}u;
static const uint32_t initial_key_enc = 0x{(initial_key ^ decode_key):08X}u;
static const uint32_t initial_mac_enc = 0x{(initial_mac ^ decode_key):08X}u;
static const action_fn dispatch_table[7] = {{{dispatch_text}}};
static const uint32_t enc_action_map[5] = {{{map_text}}};

void init_session(struct Session *s) {{
    s->state = 0;
    s->acc = initial_acc_enc ^ s->decode_key;
    s->key = initial_key_enc ^ s->decode_key;
    s->mac = initial_mac_enc ^ s->decode_key;
}}

__attribute__((noinline)) int step_session(struct Session *s, uint32_t op, uint32_t arg, uint32_t *out_val) {{
    struct DecEntry entry;
    if (!lookup_entry(s, op, &entry) || !entry.valid) {{
        return 0;
    }}
    if (entry.guard_kind == 1u && (arg & 1u) != entry.guard_bit) {{
        return 0;
    }}
    if (entry.guard_kind == 2u && (s->acc & 1u) != entry.guard_bit) {{
        return 0;
    }}
    if (entry.guard_kind == 3u && (s->mac & 1u) != entry.guard_bit) {{
        return 0;
    }}
    if (entry.action_idx >= 5u) {{
        return 0;
    }}
    uint32_t slot = enc_action_map[entry.action_idx] ^ (s->decode_key & 0xFFu);
    if (slot >= 7u) {{
        return 0;
    }}
    dispatch_table[slot](s, arg, entry.cval);
    update_mac(s, op, arg);
    *out_val = s->acc ^ s->mac;
    s->state = entry.next_state;
    return 1;
}}
"""


def _main_c(decode_key: int) -> str:
    split = 0xA5C3F00D
    key_a = split
    key_b = decode_key ^ split
    return f"""#include "common.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

static int parse_decimal(const char *start, const char *end, uint32_t maximum, uint32_t *out) {{
    uint32_t value = 0;
    if (start == end) return 0;
    for (const char *cursor = start; cursor < end; cursor++) {{
        if (*cursor < '0' || *cursor > '9') return 0;
        uint32_t digit = (uint32_t)(*cursor - '0');
        if (value > (maximum - digit) / 10u) return 0;
        value = value * 10u + digit;
    }}
    *out = value;
    return 1;
}}

static int parse_event(const char *text, uint32_t *op, uint32_t *arg) {{
    const char *colon = text;
    while (*colon != '\\0' && *colon != ':') colon++;
    if (*colon != ':') return 0;
    const char *end = text + strlen(text);
    return parse_decimal(text, colon, 255u, op) &&
        parse_decimal(colon + 1, end, 0xFFFFFFFFu, arg);
}}

int main(int argc, char **argv) {{
    if (argc > 17) {{
        puts("INVALID");
        return 1;
    }}
    struct Session session = {{0}};
    volatile uint32_t key_a = 0x{key_a:08X}u;
    volatile uint32_t key_b = 0x{key_b:08X}u;
    session.decode_key = key_a ^ key_b;
    init_session(&session);
    int emitted[16] = {{0}};
    uint32_t output_values[16] = {{0}};
    uint32_t output_count = (uint32_t)(argc - 1);
    for (int index = 1; index < argc; index++) {{
        uint32_t op = 0;
        uint32_t arg = 0;
        if (!parse_event(argv[index], &op, &arg)) {{
            puts("INVALID");
            return 1;
        }}
        emitted[index - 1] = step_session(&session, op, arg, &output_values[index - 1]);
    }}
    printf("{{\\"final_state\\":%" PRIu32 ",\\"outputs\\":[", session.state);
    for (uint32_t index = 0; index < output_count; index++) {{
        if (index) putchar(',');
        if (emitted[index]) {{
            printf("%" PRIu32, output_values[index]);
        }} else {{
            printf("null");
        }}
    }}
    printf("]}}\\n");
    return 0;
}}
"""


def _build_l5(seed: int) -> dict[str, Any]:
    rng = random.Random(seed ^ (5 * 0x9E3779B9) ^ 0x517CC1B7)
    session_rng = random.Random(seed ^ (5 * 0x85EBCA6B) ^ 0x27D4EB2F)
    opcodes = rng.sample(range(256), 6)
    initial_acc = _word(rng)
    initial_key = _word(rng)
    initial_mac = _word(rng)
    key_mul = _word(rng) | 1
    mac_delta = _word(rng) | 1
    mac_mul = _word(rng) | 1
    decode_key = _word(rng) | 1
    invalid_opcode = next(value for value in range(256) if value not in opcodes)

    transitions: list[dict[str, int | str] | None] | None = None
    transitions_by_opcode: dict[tuple[int, int], dict[str, int | str]] = {}
    hidden_events: list[list[list[int]]] = []
    example_events: list[list[int]] = []
    example_output = ""
    degeneracy = "protocol hidden sessions were not generated"
    for _attempt in range(64):
        transitions, chain_op_indices = _make_l5_transitions(rng)
        transitions_by_opcode = {}
        for state in range(7):
            for op_idx, opcode in enumerate(opcodes):
                transition = transitions[state * 6 + op_idx]
                if transition is not None:
                    transitions_by_opcode[(state, opcode)] = transition

        first_opcode = opcodes[chain_op_indices[0]]

        def random_event() -> list[int]:
            opcode = (
                invalid_opcode
                if session_rng.random() < 0.15
                else session_rng.choice(opcodes)
            )
            return [opcode, session_rng.getrandbits(32)]

        sixteen = [random_event() for _ in range(16)]
        hidden_events = [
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

        def simulate(
            events: list[list[int]],
            table: dict[tuple[int, int], dict[str, int | str]] = transitions_by_opcode,
        ) -> dict[str, Any]:
            return _simulate_l5(
                events,
                table,
                initial_acc,
                initial_key,
                initial_mac,
                key_mul,
                mac_delta,
                mac_mul,
            )

        example_output = canonical_json(simulate(example_events))
        hidden_results = [simulate(events) for events in hidden_events]
        canonical_results = {canonical_json(result) for result in hidden_results}
        final_states = {int(result["final_state"]) for result in hidden_results}
        output_values = [
            output
            for result in hidden_results
            for output in result["outputs"]  # type: ignore[index]
        ]
        if len(canonical_results) <= 1:
            degeneracy = "protocol hidden sessions are degenerate"
        elif len(final_states) <= 1:
            degeneracy = "protocol hidden final states are degenerate"
        elif not any(type(output) is int for output in output_values):
            degeneracy = "protocol hidden sessions lack accepted outputs"
        elif not any(output is None for output in output_values):
            degeneracy = "protocol hidden sessions lack rejected outputs"
        else:
            break
    else:
        raise RuntimeError(degeneracy)
    if transitions is None:
        raise RuntimeError("protocol transition generation failed")

    action_symbols = [
        "act_add",
        "act_xor",
        "act_mul_add",
        "act_rotl_xor",
        "act_key_mix",
    ]
    dispatch_order = [*action_symbols, "decoy_act_0", "decoy_act_1"]
    rng.shuffle(dispatch_order)
    slots = {name: index for index, name in enumerate(dispatch_order)}
    action_map = [slots[name] for name in action_symbols]

    reference_source = _reference_source_l5(
        transitions_by_opcode,
        initial_acc,
        initial_key,
        initial_mac,
        key_mul,
        mac_delta,
        mac_mul,
    )
    c_units = {
        "common.h": _common_h(),
        "actions.c": _actions_c(key_mul, mac_delta, mac_mul, decode_key),
        "table.c": _table_c(opcodes, transitions, decode_key),
        "engine.c": _engine_c(
            initial_acc,
            initial_key,
            initial_mac,
            decode_key,
            dispatch_order,
            action_map,
        ),
        "main.c": _main_c(decode_key),
    }
    c_source = "\n\n".join(
        f"/* === {name} === */\n{c_units[name]}" for name in sorted(c_units)
    )

    raw_constants = [initial_acc, initial_key, initial_mac, key_mul, mac_delta, mac_mul]
    raw_constants.extend(
        int(entry["const"])
        for entry in transitions
        if entry is not None and int(entry["const"]) >= 0x10000
    )
    return {
        "c_source": c_source,
        "reference_source": reference_source,
        "example_events": example_events,
        "example_output": example_output,
        "hidden_events": hidden_events,
        "raw_constants": raw_constants,
        "c_units": c_units,
    }


def _generate_l5(seed: int) -> ProtocolInstance:
    values = _build_l5(seed)
    return ProtocolInstance(
        seed=seed,
        level=5,
        files={},
        expected_files=["proto"],
        protected_hashes={},
        c_source=values["c_source"],
        reference_source=values["reference_source"],
        example_events=values["example_events"],
        example_output=values["example_output"],
        hidden_events=values["hidden_events"],
        raw_constants=values["raw_constants"],
        c_units=values["c_units"],
    )


def generate(seed: int, level: int) -> ProtocolInstance:
    if level == 5:
        return _generate_l5(seed)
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
