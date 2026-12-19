# Design decisions

The decisions that shaped this environment, why they were made, and what was rejected.
Each section ends with the trade-off it accepts.

## 1. Generated tasks instead of a fixed benchmark

Every task is produced by `generate(seed, level)`. A seed deterministically fixes the
algorithm, constants, binary, hidden inputs and prompt.

- **Why:** a fixed corpus leaks into pretraining data and can be memorized. Seeds give
  an effectively unbounded supply of fresh, reproducible tasks.
- **Rejected:** scraping CTF crackmes or real binaries (contamination, licensing).
- **Trade-off:** variety is bounded by the templates. Seed novelty is not the same as
  structural novelty, so level and family held-outs matter more than seed held-outs.

## 2. Hybrid ownership: Verifiers for plumbing, custom code for everything that decides reward

Prime Intellect's Verifiers v1 handles the task lifecycle, Docker runtime, harnesses,
artifact collection and isolated scoring. This repo owns generators, prompts, trusted
references, graders, attacks and QC.

- **Why:** the plumbing is commodity; reward design is where the hard problems are.
  Using the standard interface also means any Verifiers-compatible trainer can consume it.
- **Rejected:** a from-scratch Gym-style `reset()/step()` server (rebuilds solved problems);
  publishing to Prime Hub first (deferred, not needed for a public GitHub project).

## 3. Execution-based, binary reward

Reward is 1.0 only if scope is valid, the runner completes, and every hidden case matches
the trusted reference. Partial scores (`hidden_pass_frac`, `valid_pass_frac`, ...) are
logged as metrics, not reward.

- **Why:** a correct reimplementation is all-or-nothing; partial credit rewards "mostly
  right" code that is wrong in production, and is easier to game (e.g. return the most
  common output).
- **Rejected:** BLEU/embedding similarity to the original source, or LLM-as-judge. Both
  reward code that *looks* right; RL-trained decompilers are known to exploit them.
- **Trade-off:** sparse reward. Mitigated by the difficulty ladder (decision 5), not by
  reward shaping.

## 4. Trusted reference computed outside the sandbox

Expected outputs are computed host-side from a Python reference produced by the same
generator that wrote the binary. The candidate's runner only reports raw outputs.

- **Why:** anything inside the sandbox can be forged. With host-side truth, a forged
  result file can at best report the candidate's own (wrong) outputs.
- **Detail:** results are nonce-bound and size-limited; comparison is on canonical JSON
  (sorted keys, compact separators) so `True` vs `1` and `1.0` vs `1` don't pass.

## 5. Difficulty ladders and a calibration family

Each RE family climbs from source code to stripped `-O2` binaries to control-flow
flattening, opaque predicates and encoded constants. `bugfix` is a source-level warm-up.
Keygen and decompile add L5 (multi-`noinline`-function scale) and L6 (embedded
bytecode VM with per-seed opcodes), motivated by SRE-Bench's finding that difficulty
comes from program scale and protection layers rather than optimization level.
Decompile adds L7 on top of L5: 4 extra stages that execute but cannot affect the
output (plus decoy strings), mirroring SRE-Bench's decoy-subsystem design to break
the "every function is load-bearing" shortcut. L8 replaces the decoys with
per-seed semantic stages — one each of an XTEA-style keyed round function, a CRC
and an RC4 keystream — so difficulty comes from extracting keyed algorithms, not
just spotting dead code. Notably, decoys alone did not reduce deepseek-flash's
solve rate (10/10 at L7 vs 10/10 at L5, +2.6 mean bash turns;
`baselines/results_v0.3.2_l7.json`): agents proved the decoys inert from a
never-read global, so decoys only matter when disassembly is available.
`formats` extends to L5 (polymorphic TLV), `protocol` runs L0–L5
(multi-TU FSM at L5), and `decompile` extends to L9 (multi-TU linked binary).

- **Why:** GRPO only learns from task groups where the model sometimes succeeds
  (the learnable band). A ladder lets the same family supply signal to weak and strong
  models, and lets us measure where capability breaks.
- **Trade-off:** obfuscations are hand-written generators, not Tigress/OLLVM, so they are
  simpler than industrial obfuscation.

## 6. Isolated grading in a fresh sandbox

Grading runs in a new container with only the declared artifact (`/app/repo`) restored.

- **Why:** the agent's sandbox may contain anything: patched Python, background
  processes, modified tools. A fresh sandbox removes the whole class of
  "tamper with the grader's environment" attacks.

## 7. Scope check: required files, not an exact file set

The grader requires the deliverable and every provided file (hash-checked), rejects
symlinks and non-regular files, caps the deliverable at 16 KiB, then deletes everything
except the deliverable before importing it.

- **History:** the first version required an *exact* file set. A Gemini baseline wrote
  correct keygens (50/50 hidden names) but scored 0 for leaving a scratch test file.
  That is a **false negative**: it teaches "don't leave scratch files," not reverse
  engineering. Since cleanup already removes extras before import, extras now pass; a
  QC check confirms a solution that *imports* logic from an extra file still scores 0.
- **Lesson:** graders fail in two directions. Reward hacking gets the attention, but
  false negatives damage training just as much and only show up when real models run.

## 8. Audit hook against binary-wrap

Before importing the candidate, the runner installs a Python audit hook (PEP 578)
denying process creation, `ctypes`/`cffi`/`mmap` native execution, `/proc` access and
rewriting function code objects.

- **Why:** in decompile and formats, the provided program computes the answer. The
  attack suite found that embedding the binary in `solution.py` and running it scored 1.0
  without any reverse engineering.
- **Trade-off:** a pure-Python x86 emulator under 16 KiB is still possible. That is
  treated as legitimate RE work, not a hack.
- **Execute-only ablation:** a runnable-but-unreadable binary (`--taskset.access blackbox`,
  root-owned `0111` static binary with non-root `agent` user) was later added as an
  opt-in ablation for decompile, formats, and protocol (L2+) to separate oracle probing
  from disassembly.

## 9. Adversarial QC as committed, rerunnable code

Each family has a `qc/run_*_attacks.py` suite (gold, no-op, oracle, forge, symlink,
binary-wrap, timeout, type-confusion, ...) with expected rewards, plus HACKS.md
documenting each threat and defense.

- **Why:** "I tried to break it" is not evidence; a script that anyone can rerun is.
  It also serves as the regression test when the shared runner changes.
- **Example:** the binary-wrap hole (decision 8) was found by this suite, not by review.

## 10. Negative tests in formats

12 of 50 hidden files per formats task are malformed (bad magic, truncation, trailing
bytes, bad checksum, bad varints/flags).

- **Why:** a parser that accepts everything is half wrong. Without negative cases a
  model learns the happy path only.

## 11. Provider errors are not agent failures

Rate limits and 5xx errors are logged by the harness as reward 0. Baselines report
attempted, completed, solved and provider-error counts separately and exclude provider
errors from success rates.

- **Why:** counting them makes tasks look harder and, in training, would push the policy
  away from behavior that wasn't actually bad.

## 12. Cost: free tiers and local models

Baselines use Gemini Flash-Lite's free tier through a local LiteLLM proxy (fixes a
tool-call streaming incompatibility in Gemini's OpenAI-compatible endpoint) and small
Qwen models on CPU via Ollama. Training is planned on free Kaggle GPUs with LoRA.

## 13. Responsible-use boundary

Agents analyze programs this project generates and deliver Python reimplementations.
No task's deliverable is an exploit, shellcode, evasion technique or packer, and no
third-party closed-source software is in the reward loop.

- **Why:** the skill (understanding binaries) is dual-use; the line is the graded
  artifact. This mirrors malware-analysis and interoperability work.

## Known limitations

- Template variety is modest; structural generalization needs level/family held-outs.
- Obfuscation is generator-made, not industrial-strength.
- Network isolation is configured (`allow=[]`) and probed, not formally proven.
- Model baselines are small because of free-tier limits.

## Generator changelog

- `0.1` — initial generators (keygen/decompile/formats L0–L4, bugfix L1–L2).
- `0.2` — fixed degenerate tasks: decompile re-rolls until the reference output varies
  over hidden inputs (30–60% of seeds at L0–L4 had generated constant, input-independent
  functions); keygen forbids adjacent `table` ops (up to ~5% at L0/L1/L3/L4 produced
  name-independent serials). Affected seeds produce different instances, so seed-level
  results from `0.1` are not comparable. `0.2` also added L5/L6 to keygen and decompile.
- `0.3` — prompts/setup now pre-create a stub deliverable; weak-model runs failed on
  edit-tool 'file not found' (tool friction), not on RE; generated instances unchanged
  from 0.2 (golden hashes unchanged); 0.2 deepseek baselines used the pre-stub prompt.
- `0.3.1` — opt-in `access` modes: `blackbox` execute-only binary for decompile/formats
  (oracle vs disassembly attribution); `static` rejected (Docker Desktop emulation
  runs foreign-arch binaries). Default unchanged; generated instances unchanged.
- `0.3.2` — decompile L7 added (L5 real program + executed-but-inert decoy stages +
  misleading strings); existing instances unchanged.
- `0.3.3` — decompile L8 added (per-seed XTEA-style, CRC and RC4 stages); existing
  instances unchanged.
- `0.3.4` — RE prompts now state that grading runs in a fresh sandbox without the
  provided program and with subprocesses blocked (a blackbox episode otherwise
  submitted a subprocess wrapper that scored 0 with no way to know); generated
  instances unchanged; baselines before 0.3.4 used the old prompt.
- `0.3.5` — RE prompt grading sentence reworded: it now also says the provided program
  may be run freely while working (weak models read 0.3.4 as a ban and never ran it:
  base 4B ran it in 0/5 episodes vs 3/5); generated instances unchanged; baselines
  before 0.3.5 used the 0.3.4 wording. An optional workflow system prompt
  (`baselines/prompt_c.txt`) is a separate, flagged arm, not part of the task.
- `0.4` — recalibrated the L0/L1 difficulty cliff: keygen L1 uses 1 loop op,
  a 1-step finalizer and omits unused `table[16]`; decompile L0 uses 1 fold stage
  and a 1-step finalizer. All other levels are unchanged, so `keygen-l1` and
  `decompile-l0` seeds from `0.3` are not directly comparable.

- `0.4.1` — formats L5 added: tagged-union polymorphic TLV records with per-record
  length framing, strict record-end checks, and the L4 rolling-XOR/flattening/encoded-
  constant protections. Existing formats L0-L4 instances are unchanged.
- `0.5` — protocol family added: seeded finite-state binary-protocol sessions
  (L0-L4) with guarded transitions, rolling-key actions, encoded constants and an
  encoded flat transition table at L4. Existing family instances are unchanged.
- `0.6` — decompile L9 added: a stripped multi-translation-unit linked binary
  (`common.h` + `state.c`/`cipher.c`/`dispatch.c`/`main.c`) with cross-object state,
  salt/mix-coupled crypto and state stages, an encoded indirect schedule, and inert
  cross-TU decoys. Existing family instances are unchanged.
- `0.6.1` — protocol L5 added: a stripped multi-translation-unit linked stateful
  FSM (`common.h` + `actions.c`/`table.c`/`engine.c`/`main.c`) with MAC-coupled
  outputs, action dispatch through a permuted cross-TU table, XOR-encoded metadata
  and constants, and inert decoys. L5 transition tables are deterministically
  re-rolled (up to 64 attempts) when hidden sessions are degenerate. Existing
  family instances are unchanged.
- `0.7` — QC audit hardening: `keygen` mixes `level` into its parameter and name
  RNGs (`L0` unchanged; `L1–L6` no longer reuse serials/names across levels on the
  same seed); `decompile` bounds `less_than` filter thresholds to
  `[0x20000000, 0xE0000000]` and requires `>= 16` distinct hidden outputs plus
  fixed-length value sensitivity (blocking double-XOR-fold cancellation and
  near-constant filter wipeouts); `curriculum` advances `seed_offset` across
  repeated families in `mix`; `protocol` prompts include the CLI example invocation;
  `common/runner.py` binds `_deny` primitives at definition time, keeps audit-path
  normalization independent of candidate-mutable module globals, and blocks
  non-stdlib extension imports (`dlopen`), stack/GC introspection, and candidate
  filesystem writes. The result writer is rebuilt on pre-candidate captures only
  (fresh `_json.Encoder` C instances, captured `os.*` write primitives, atomic
  temp-then-rename), masks blockable signals for the write window and hard-exits
  with `os._exit(0)` so candidate-registered shutdown code, background threads and
  signal handlers cannot rewrite the result file; the hook also inspects `os.open`
  write flags correctly (`args[2]`) and denies file mutations off the main thread.
