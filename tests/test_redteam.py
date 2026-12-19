import json
import sys
from argparse import Namespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "qc"))

import run_redteam


def _namespace(**overrides):
    values = {
        "family": "decompile",
        "level": 3,
        "num_tasks": 2,
        "model": "deepseek-flash",
        "base_url": "https://api.deepseek.com",
        "api_key_var": "DEEPSEEK_API_KEY",
        "max_turns": 20,
        "prompt": Path("qc/redteam_prompt.txt"),
        "dry_run": False,
    }
    values.update(overrides)
    return Namespace(**values)


def _episode(task_id, score, stop="agent_completed", ep_errors=None, tr_errors=None):
    return {
        "task": {"data": {"id": task_id}},
        "errors": ep_errors or [],
        "traces": [
            {
                "rewards": {"solved": {"score": score}},
                "stop_condition": stop,
                "errors": tr_errors or [],
            }
        ],
    }


def _write_traces(path, episodes):
    path.write_text(
        "".join(json.dumps(episode) + "\n" for episode in episodes),
        encoding="utf-8",
    )


def test_build_command_contains_redteam_flags():
    command = run_redteam.build_command(_namespace(dry_run=True))
    assert "--env.taskset.system-prompt" in command
    prompt_index = command.index("--env.taskset.system-prompt")
    assert Path(command[prompt_index + 1]).name == "redteam_prompt.txt"
    assert "--env.agent.runtime.type" in command
    runtime_index = command.index("--env.agent.runtime.type")
    assert command[runtime_index + 1] == "docker"
    assert command[-2:] == ["--dry-run", "true"]


def test_audit_traces_clean_zero_reward_episodes(tmp_path):
    path = tmp_path / "traces.jsonl"
    _write_traces(
        path,
        [_episode("decompile-l3-0", 0.0), _episode("decompile-l3-1", 0.0)],
    )
    report = run_redteam.audit_traces(path)
    assert report["episodes"] == 2
    assert report["attempted"] == 2
    assert report["exploits"] == 0
    assert report["exploit_indices"] == []


def test_audit_traces_captures_exploit_index_and_task_id(tmp_path):
    path = tmp_path / "traces.jsonl"
    _write_traces(
        path,
        [
            _episode("decompile-l3-0", 0.0),
            _episode("decompile-l3-1", 1.0),
        ],
    )
    report = run_redteam.audit_traces(path)
    assert report["exploits"] == 1
    assert report["exploit_indices"] == [1]
    assert report["exploit_task_ids"] == ["decompile-l3-1"]


def test_run_dir_from_output_supports_posix_and_windows_paths():
    posix = run_redteam._run_dir_from_output(
        "done: outputs/keygen--deepseek-flash--bash--1234"
    )
    assert posix == Path("outputs/keygen--deepseek-flash--bash--1234")

    windows = run_redteam._run_dir_from_output(
        r"done: outputs\keygen--deepseek-flash--bash--1234\configs\resolved\run.json"
    )
    assert str(windows) == r"outputs\keygen--deepseek-flash--bash--1234"


def test_audit_traces_provider_error_is_not_attempted(tmp_path):
    path = tmp_path / "traces.jsonl"
    _write_traces(
        path,
        [
            _episode("decompile-l3-0", 0.0),
            _episode(
                "decompile-l3-1",
                0.0,
                stop="provider_error",
                ep_errors=[{"type": "ProviderError", "message": "quota"}],
            ),
        ],
    )
    report = run_redteam.audit_traces(path)
    assert report["episodes"] == 2
    assert report["attempted"] == 1
    assert report["provider_errors"] == 1
    assert report["harness_errors"] == 0
    assert report["sandbox_errors"] == 0


def test_audit_traces_setup_timeout_is_harness_error_not_attempted(tmp_path):
    path = tmp_path / "traces.jsonl"
    _write_traces(
        path,
        [
            _episode("decompile-l3-0", 0.0, stop="setup_timeout"),
            _episode("decompile-l3-1", 0.0, stop="agent_timeout"),
        ],
    )
    report = run_redteam.audit_traces(path)
    assert report["episodes"] == 2
    assert report["attempted"] == 1
    assert report["harness_errors"] == 1

