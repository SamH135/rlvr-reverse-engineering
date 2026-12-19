import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_dpo


def _solved_row(tmp_path, seed):
    row = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "TASK"},
                        {"role": "assistant", "content": "", "tool_calls": []}],
           "meta": {"family": "keygen", "level": 0, "seed": seed}}
    f = tmp_path / "sft.jsonl"
    f.write_text(json.dumps(row) + "\n")
    return f


def _ep(seed, prompt, solved, stop="agent_completed"):
    tr = {"task": {"data": {"seed": seed, "level": 0, "access": "default", "prompt": prompt}},
          "rewards": {"solved": {"score": 1.0 if solved else 0.0}},
          "stop_condition": stop, "errors": [],
          "nodes": [{"message": {"role": "assistant", "content": "x", "tool_calls": []}}],
          "tools": []}
    return {"env": {"id": "keygen"}, "traces": [tr]}


def test_failed_runs_filters(tmp_path, monkeypatch):
    eps = [_ep(1, "TASK", False), _ep(2, "TASK", False, "provider_error"),
           _ep(1, "DIFFERENT", False), _ep(3_000_000, "TASK", False), _ep(1, "TASK", True)]
    d = tmp_path / "outputs" / "keygen--m--bash--x"
    d.mkdir(parents=True)
    (d / "traces.jsonl").write_text("".join(json.dumps(e) + "\n" for e in eps))
    monkeypatch.chdir(tmp_path)
    got = [(f, l, s, p) for f, l, s, _run, p, _msgs, _stop in build_dpo.failed_runs()]
    assert got == [("keygen", 0, 1, "TASK"), ("keygen", 0, 1, "DIFFERENT")]


def test_build_dpo_supports_protocol_and_bugfix_and_skips_setup_timeout(tmp_path, monkeypatch):
    sft = tmp_path / "sft.jsonl"
    rows = [
        {
            "messages": [
                {"role": "system", "content": "s"},
                {"role": "user", "content": "PROTO_PROMPT " + build_dpo.NEW_SENT.format(n="program")},
                {"role": "assistant", "content": "done"},
            ],
            "meta": {"family": "protocol", "level": 0, "seed": 3},
        },
        {
            "messages": [
                {"role": "system", "content": "s"},
                {"role": "user", "content": "BUGFIX_PROMPT"},
                {"role": "assistant", "content": "done"},
            ],
            "meta": {"family": "bugfix", "level": 1, "seed": 4},
        },
    ]
    sft.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    def make_ep(fam, lvl, seed, prompt, stop="max_turns"):
        return {
            "env": {"id": fam},
            "traces": [
                {
                    "task": {"data": {"seed": seed, "level": lvl, "access": "default", "prompt": prompt}},
                    "rewards": {"solved": {"score": 0.0}},
                    "stop_condition": stop,
                    "errors": [],
                    "nodes": [{"message": {"role": "assistant", "content": "bad"}}],
                    "tools": [],
                }
            ],
        }

    out = tmp_path / "outputs" / "protocol--re-v5--bash--x"
    out.mkdir(parents=True)
    (out / "traces.jsonl").write_text(
        "".join(
            json.dumps(e) + "\n"
            for e in [
                make_ep("protocol", 0, 3, "PROTO_PROMPT " + build_dpo.OLD_SENT.format(n="program")),
                make_ep("protocol", 0, 3, "PROTO_PROMPT", stop="setup_timeout"),
                make_ep("bugfix", 1, 4, "BUGFIX_OTHER"),
                make_ep("bugfix", 1, 4, "BUGFIX_PROMPT"),
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    pairs, _stats = build_dpo.build(sft, max_chars=16000, rej_chars=8000)
    assert [(p["meta"]["family"], p["meta"]["prompt_diff"]) for p in pairs] == [
        ("protocol", "grading-sentence"),
        ("bugfix", "same"),
    ]


def test_build_sft_filters_stale_prompts_by_default(tmp_path):
    import build_sft

    from rlvr_coding_env.families.keygen.taskset import (
        KeygenTaskset,
        KeygenTasksetConfig,
    )

    live_prompt = KeygenTaskset(KeygenTasksetConfig(num_tasks=1, seed_offset=0, level=1)).load()[0].data.prompt

    def sft_ep(seed, user_prompt):
        return {
            "env": {"id": "keygen"},
            "traces": [
                {
                    "task": {"data": {"seed": seed, "level": 1, "access": "default"}},
                    "rewards": {"solved": {"score": 1.0}},
                    "stop_condition": "agent_completed",
                    "errors": [],
                    "nodes": [
                        {"message": {"role": "system", "content": "sys"}},
                        {"message": {"role": "user", "content": user_prompt}},
                        {"message": {"role": "assistant", "content": "done"}},
                    ],
                    "tools": [],
                }
            ],
        }

    run_dir = tmp_path / "keygen--deepseek-flash--bash--1"
    run_dir.mkdir()
    traces = run_dir / "traces.jsonl"
    traces.write_text(
        json.dumps(sft_ep(0, live_prompt)) + "\n" + json.dumps(sft_ep(1, "stale pre-0.7 prompt")) + "\n",
        encoding="utf-8",
    )
    kept, stats = build_sft.collect_rows(str(traces))
    assert [r["meta"]["seed"] for r in kept] == [0]
    assert stats["stale_prompt"] == 1

    kept_all, _ = build_sft.collect_rows(str(traces), allow_stale_prompts=True)
    assert [r["meta"]["seed"] for r in kept_all] == [0, 1]

