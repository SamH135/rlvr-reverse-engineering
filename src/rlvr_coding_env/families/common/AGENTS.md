# families/common: shared grader for keygen, decompile, formats, protocol

Bugfix uses `guards.py` but has its own runner/grading. Rationale: `docs/DESIGN.md` decisions 4, 6, 7, 8.

## Contract
- `runner.py` is copied verbatim into the sandbox at `/grader/runner.py` by each taskset's `stage_verifier`. Keep it stdlib-only and single-file.
- Modes: `--scope protected.json` prints `{"scope_ok": bool}`; `--run cases.json result.json` writes `{"nonce", "outputs"}`. Honours `RLVR_REPO_ROOT` (default `/app/repo`) so it runs on the host.
- `cases.json` keys: `nonce`, `deliverable`, `function_name`, `return_type` (`str`|`uint32`|`json`), `cases`, optional `arg_decode: "hex"`. `protected.json` keys: `deliverable`, `expected_files`, `hashes`. Renaming a key means editing every taskset's `stage_verifier`.
- `guards.py::DEFAULT_TASK_TIMEOUT` sets per-phase task timeouts (setup 60s, agent 300s, finalize 30s, scoring 60s), overridable per rollout with `--env.agent.timeout.rollout`.
- `guards.py::RolloutGuardMixin`: `@vf.intercept` tool-output cap + repeat nudge, and `@vf.stop` `repeated_tool_loop` (`skip_scoring=False`) for stuck repeated commands.
- `grading.py::grade_function`: scope -> runner -> canonical-JSON compare (`sort_keys`, compact separators, `allow_nan=False`) to host `expected_outputs`. Case 0 is the visible example; 1+ are hidden.
- Order is load-bearing: scope check -> cleanup (delete all but the deliverable) -> audit hook -> import candidate.

## Rules
- Exact return types: `str`; `type(v) is int` in uint32 range (no bool); JSON dict or `None` with str keys and int/str/None/list/dict values (no float/bool).
- Caps: deliverable 16 KiB; result 1,000,000 bytes (defined in both files, keep equal); runner 20s, exit 124/137 = timeout.
- Extra files pass scope and are deleted before import. Don't revert to an exact file set (DESIGN decision 7).
- Audit hook binds its helper primitives at definition time, normalizes audit paths with hook-local state, and denies process creation, `ctypes`/`mmap`/`cffi`/`_posixsubprocess`/`_imp`/`imp`, non-stdlib module/extension origins (`dlopen`), `/proc` opens, candidate-phase file writes, off-main-thread file mutations in any phase, `sys._getframe`/`gc.get_*`, and rewriting `__code__`/`__closure__`/`__defaults__`/`__kwdefaults__`/`__dict__`. Loosening it reopens binary-wrap. A pure-Python emulator of the binary is legitimate.
- Runner errors become `{"ok": False}` cases, never crashes.
- The result writer uses only pre-candidate captures (fresh `_json.Encoder` C instances, captured `os.*` C functions, pre-computed paths), masks blockable signals for the write window, and hard-exits with `os._exit(0)` right after the atomic rename so no atexit/finalizer/thread code can touch the result. Never reintroduce stock `json.dumps`, `pathlib` methods, or normal interpreter shutdown to the write path; note `os.open` audit events carry flags at `args[2]` (not `args[1]`) and `os.replace` fires `os.rename`.

## Writing and testing changes
- Edited `runner.py` or `grading.py`: `uv run pytest tests/test_common_runner.py tests/test_keygen.py -q`, then once at the end all four attack suites (Docker).
- Only added a type or hook rule: add a case to `tests/test_common_runner.py` (reuse `_run_submission`); then the same end-of-work attack run.
- Host unit tests for `grade_function` live in `tests/test_grading.py` (using `FakeRuntime` from `tests/conftest.py`).
