# CLAUDE.md — Clarivo

This file is read by Claude Code at the start of every session. Follow it strictly.
The product owner is Hiển, an AV/electronics engineer with 30+ years of experience. He reviews
every plan and every pull request. Docs for him are in Vietnamese; code, identifiers, comments,
commit messages and docstrings are in **English** (details in §12).

## 1. What we are building

A professional desktop application that guides an AV engineer through **measuring and tuning a
voice-lift (speech reinforcement) system** in classrooms, meeting rooms and halls:

- N × Shure **MXA920** ceiling arrays (N = 1..10) in **Steerable Coverage** mode: up to 8 fixed
  lobes per array, each lobe = one input channel (ADR-0009). Automatic Coverage is NOT used for voice lift.
- **Biamp Tesira** DSP: mix-minus **Matrix Mixer with Delay** (level + delay per crosspoint), lobe → speaker zone
- M loudspeakers (M = 4..40) grouped into K **zones** (K = 2..16); the matrix drives zones, so we measure per zone (ADR-0011)
- Measurement mic **Earthworks M23 into a Tesira analog input** (ADR-0002); PC uses **Dante Virtual Soundcard**
- A **talker simulator** (small calibrated loudspeaker) is a core measurement source, not an optional extra

The system is described by **four measured transfer matrices** (ADR-0010):
`D` talker→seat (direct, acoustic), `M` talker→lobe, `S` zone→seat, `H` zone→lobe (feedback path).
With DSP matrix `G` (lobe→zone: gain, delay, EQ, plus Tesira latency) the closed-loop response at the seats is
`T = D + S·(I − G·H)⁻¹·G·M`. Everything Clarivo predicts (lift, feedback margin, coloration,
precedence, STI) is computed from this one model, then verified by measurement.

### Matrix conventions (ADR-0010) — use everywhere, in code and docs

- **Rows = destination, columns = source.** Each matrix is a function of frequency.
- Shapes: `D` (seats × talkers), `M` (lobes × talkers), `S` (seats × zones), `H` (lobes × zones),
  `G` (zones × lobes).
- Open loop, zone side: `L_z = G·H` (K × K). Lobe side: `L_l = H·G`. Their non-zero eigenvalues are
  equal, so the stability margin is the same; **compute it on `L_z`** (smaller).
- Stability margin(f) = `−20·log10 ρ(L_z(f))`, ρ = spectral radius.
- Regeneration(f) = `20·log10 σ_max((I − G·H)⁻¹)` (2-norm, zone side). Also report `−20·log10(1 − ρ)`.
- Closed loop `T = D + S·(I − G·H)⁻¹·G·M` (equal to `D + S·G·(I − H·G)⁻¹·M` by the push-through identity).
- `G` contains everything inside Tesira from the lobe input to `CL_ZoneSum`, including Dante receive and
  Tesira processing latency; `S` and `H` contain everything after `CL_ZoneSum`. `G` is computed from DSP
  parameters read back over TTP, not measured acoustically (ADR-0010, `docs/spec/tesira-template.md`).
- Limiters are modelled as unity gain (ADR-0010).

Design target is **Equivalent Acoustic Distance (EAD)**: every seat should hear every talker as if
at most EAD metres away (ADR-0012) — subtle, natural, never "PA-like".

Read before working: `docs/spec/00-overview.md`, `docs/adr/`, `docs/decisions/`, and the current
phase file in `docs/phases/`.

## 2. Architecture (Ports & Adapters) — non-negotiable

```
engine/src/clarivo/
  domain/       pure entities & value objects (Room, Seat, Speaker, SpeakerZone, MicArray, Lobe,
                TalkerPosition, Length, Point3D, ChannelMap, Measurement …). No I/O, no numpy at all.
  dsp/          pure signal processing (sweeps, deconvolution, IR analysis, RT60, STI, filters)
  model/        pure acoustic models (four-matrix system model, closed loop, margins, solver, noise model)
  ports/        small Protocol interfaces: AudioIO, DspController, MicArrayController,
                ProjectRepository, Clock, ReportRenderer …
  application/  use cases (RunLineCheck, MeasureSpeakerToSeat, MeasureSpeakerToMic,
                ComputeVoiceLiftPlan, ApplyPlan, RingOutVerify …) + SafetyGuard + workflow state
  adapters/     real & simulated implementations of ports:
                audio_dvs/, tesira_ttp/, shure_mxa/, sqlite_repo/, sim/ (virtual_room, fake_tesira, fake_mxa920)
  api/          WebSocket JSON-RPC server exposing use cases to the UI
  cli/          command-line developer tools (second entry point, outside the layers — see below)
  bootstrap.py  composition root — the ONLY place where concrete adapters are wired to use cases
ui/             React + TypeScript frontend (Vite)
app/            Tauri 2 desktop shell (`app/src-tauri`); runs the engine as a sidecar
```

Dependency rule (enforced by `import-linter`, see `engine/pyproject.toml`):
`bootstrap → api | adapters → application → ports → model → dsp → domain`.
Arrows point from the importer to what it may import. Lower layers never import higher layers.
`api` and `adapters` never import each other.
The pure core (`domain`, `dsp`, `model`, `ports`, `application`) never imports `socket`, `socketserver`,
`asyncio`, `sounddevice`, `sqlite3`, `websockets`, `telnetlib`, `subprocess`. `domain` never imports
`numpy`, `scipy` or `pyroomacoustics`.

**`cli/`** is a second entry point for command-line tools. It may import `domain`, `dsp`, `model`,
`application` and `bootstrap`. It never imports `adapters` or `api` directly; when it needs adapters it
calls an assembly function in `bootstrap`. Reading/writing WAV files for analysis tools is done in `cli`
itself. Enforced by an import-linter contract.

**`sounddevice`** is imported only inside `adapters/audio_dvs` and `spike/`, and lazily (inside the
function that needs it), so machines without PortAudio can still run every other test.

SOLID in practice:
- **S**: one reason to change per module. A Tesira driver knows nothing about STI.
- **O / D**: use cases depend on `ports` Protocols only. Supporting Q-SYS later = a new adapter.
- **L**: every simulator must pass the same contract tests as the real adapter.
- **I**: keep ports small and specific; split rather than grow.
- Constructor injection only. No global state, no singletons, no service locators.

### Concurrency model (ADR-0016)

- `domain`, `dsp`, `model`: pure and synchronous.
- `ports` and use cases: **synchronous, blocking, cancellable**. Long operations take a `CancelToken`
  and a progress callback. No `asyncio` below `api/`.
- `api/` uses asyncio; each use case runs in a worker thread; progress events are pushed back to the event loop.
- `AudioIO` has `play_and_record(...)` (blocking, cancellable) and `monitor(channels, on_block, cancel)`.
- E-STOP: `SafetyGuard.trip()` is thread-safe (`threading.Event`, allowed in `application`). Audio adapters
  check the flag on **every block** and output silence; a **dedicated safety TTP connection** (not the normal
  command queue) mutes `CL_Master` and `CL_MeasMaster` (ADR-0017, ADR-0019). Budget: stimulus silent ≤ 50 ms, Tesira mute command sent ≤ 100 ms after the press.

### `spike/` (Phase 1 only)

Throw-away bench scripts. Exempt from the layer rules, with these limits:
- `spike/` MAY import `clarivo.*`; `engine/src` NEVER imports `spike`.
- **No exception to §6**: every spike script that emits sound goes through `clarivo.application.SafetyGuard`
  (the minimal version from Phase 1 task 1.0), asks before playing, and honours E-STOP.
- Maths proven in a spike is re-implemented in `dsp/`/`model/` with tests.

## 3. Commands

One install command, from the repo root:

```bash
make setup        # = cd engine && uv sync --all-extras, and git config core.hooksPath .githooks
```

Engine commands run from `engine/` with `uv`:

```bash
uv run ruff format .         # format
uv run ruff check . --fix    # lint
uv run mypy src tests        # strict type check
uv run lint-imports          # architecture contracts
uv run pytest -m "not hardware"   # tests (CI set)
uv run pytest -m hardware         # bench tests — ONLY when Hiển says hardware is connected
```

From repo root: `make check` runs format-check, lint, mypy, lint-imports, tests and the per-package
coverage gate (§5). **Run `make check` before declaring any task done.**

## 4. Code standards

- Python 3.12, full type hints, `mypy --strict` must pass. Use `numpy.typing.NDArray[np.float64]`.
- Value objects: `@dataclass(frozen=True, slots=True)`. Validate in `__post_init__`.
- **Physical units are explicit.** Lengths use the `Length` value object (stored internally in
  metres). Other quantities use suffixes: `_s`, `_ms`, `_hz`, `_db`, `_dbfs`, `_dbspl`, `_deg`,
  `_samples`. Never pass a bare float whose unit is ambiguous.
- Sample rate is always passed explicitly (`fs_hz`); never assume 48 kHz silently.
- Functions in `dsp/` and `model/` are pure and deterministic; random generators take a `seed`.
- Docstrings (Google style) on every public function. For acoustics algorithms cite the source:
  standard + clause (e.g. "IEC 60268-16:2020 §A.2") or paper (e.g. "Farina 2000").
- No magic numbers: named constants with units and a comment on where they come from.
  Domain limits (N, M, K, lobes, talker positions, measurement points, seats) are named constants (phase-0 task 0.4).
- Errors: domain-specific exception classes; never swallow exceptions; never `except Exception: pass`.
- Logging via `logging` (structured, no print). No secrets in logs.

### Complex spectra and FFT conventions

- Transfer functions are `NDArray[np.complex128]`, always paired with their frequency axis `freqs_hz`
  (never an implicit bin index).
- Forward transform is `numpy.fft.rfft` (kernel `e^{−j2πft}`): a positive delay gives a phase that decreases
  with frequency. Shapes follow §1 (rows = destination, columns = source), frequency as the leading axis.
- IR window for transfer functions ≥ 2 × RT60. **No smoothing** when computing stability or regeneration;
  smoothing is for display only.

## 5. Testing rules (TDD)

- Write the test first, see it fail, then implement.
- Test layout: `tests/unit`, `tests/property` (hypothesis), `tests/contract`, `tests/integration`,
  `tests/hardware` (marked `@pytest.mark.hardware`, never run in CI).
- DSP tests use **synthetic signals with known answers** (e.g. an IR with an exact known decay rate).
  Every numeric tolerance must be justified in a comment.
- Contract tests live in `tests/contract/` and are parametrised over fake and real adapters.
- Integration tests run the full workflow on the `VirtualRoom` simulator.
- Coverage: ≥ 90 % **for each of** `domain`, `dsp`, `model`, `application` separately (not adapters, api, cli).
  Enforced by `make check` and CI.

### Reference test data (`engine/tests/data/reference/`)

- Synthetic data is generated by a committed script with a fixed `seed`; record a checksum next to the file.
- Real IRs (e.g. REW comparison sets) only from Hiển's bench or rooms he authorises — **never customer data**.
- Keep files small; anything of several MB or more needs Hiển's OK before committing.

## 6. Safety rules (audio can damage speakers and ears)

- Every code path that emits sound must go through `application.SafetyGuard`:
  max output level, gain ramps (no steps > 3 dB without ramp), emergency stop, feedback detector.
- Never write code that bypasses SafetyGuard, even in tests against real hardware, and even in `spike/`.
- On lost connection or unhandled error during a measurement, the system must mute stimulus and
  restore the last safe Tesira snapshot.
- E-STOP timing and threading follow ADR-0016 (§2).

### LAN / iPad mode

- The API binds to `127.0.0.1` by default. LAN mode is switched on explicitly and paired with a code.
- Never log the pairing code or session tokens.
- An iPad client may: press E-STOP, trigger a measurement, view results. It may **not** change levels,
  apply a design or run a ring-out.

## 7. Device protocols — never invent commands

- Tesira Text Protocol (TTP) and Shure command strings are documented in
  `docs/spec/device-protocols.md`. Use only commands listed there.
- If you need a command that is not listed, **stop and ask Hiển**, or add it to the table marked
  `TO VERIFY` and keep it behind a clearly named function. Never guess attribute names silently.
- All protocol strings live in one table/module per adapter, not scattered in code.
- Do not use `telnetlib` (removed in Python 3.13); the Tesira adapter handles Telnet IAC negotiation itself.

## 8. How to work

1. Read the phase file and the relevant spec/ADR. Restate the task and list open questions.
2. Use **Plan mode** for anything bigger than a small fix; wait for Hiển to approve the plan.
3. Work in small steps: test → code → `make check` → commit. One logical change per commit.
4. Do not change an ADR's decision on your own. If you believe it is wrong, explain why and
   propose a new ADR that supersedes it.
5. If an acoustic assumption is uncertain, say so explicitly — Hiển is the acoustics authority.
6. At the end of a task: summarise what changed, how it was tested, and what remains.
7. **Phase 1 is a go/no-go gate.** If its gate is not passed, stop all Phase 2+ work and write an ADR
   analysing the cause. Never tune numbers to make prediction and measurement agree.

## 9. Git rules

- Never commit directly to `main` (the `.githooks/pre-commit` hook blocks it; `make setup` enables it).
  Branch names: `feat/p<phase>-<short-name>`, `fix/<short-name>`, `docs/<short-name>`, `chore/<short-name>`.
- Conventional Commits: `feat(dsp): add exponential sine sweep generator`.
- Open PRs with `gh pr create` using `.github/pull_request_template.md`. CI must be green.
- Never force-push to `main`. Never commit `.env`, credentials, or measurement data of customers.

## 10. Definition of Done

- [ ] Tests written first and passing; `make check` green locally and in CI
- [ ] No new import-linter violations; mypy strict clean; per-package coverage ≥ 90 %
- [ ] Public API documented; units explicit; sources cited for algorithms
- [ ] `docs/` updated if behaviour or decisions changed
- [ ] PR opened with the template filled in

## 11. Glossary

Full Vietnamese–English glossary with code names: `docs/spec/glossary.md` (phase-0 task 0.5). This list is the short form.

- **Voice lift**: subtle speech reinforcement so every seat hears the talker clearly and naturally.
- **Mix-minus**: each speaker zone receives all mics *except* (or attenuated) those near it.
- **Lobe**: a fixed pickup beam of an MXA920 in Steerable Coverage mode, with its own output channel.
- **Zone**: a group of loudspeakers fed by one matrix output; physically one or more Tesira output channels.
- **EAD**: equivalent acoustic distance — the distance at which the unaided talker would sound equally loud/clear.
  Reference level at EAD = free-field extrapolation from the talker simulator's 1 m direct response: on matrices
  normalised by `talker_reference_1m` it is `−20·log10(EAD / 1 m)` dB (ADR-0012). No absolute calibration needed.
- **NAG / PAG (also called PBG, GBF)**: needed / potential acoustic gain. The UI shows four lift quantities:
  needed (`needed_lift_db`, NAG), maximum (`potential_lift_db`, PAG: upper bound for one talker–seat pair after the
  safety margin), designed (`designed_lift_db`) and measured (`measured_lift_db`). NAG/PAG appear only in tooltips
  and the report glossary. Whether the system is feasible is decided by the solver over all seats at once, not by
  PAG ≥ NAG per seat.
- **Regeneration (coloration)**: closed-loop peaking `20·log10 σ_max((I − G·H)⁻¹)` that causes ringing before audible feedback.
- **Open-loop matrix**: `L_z(f) = G(f)·H(f)` (zone side, K × K); `L_l = H·G` is the lobe-side form with the same non-zero eigenvalues.
- **Feedback margin**: how far (dB) the spectral radius of the open-loop matrix is below 1.
- **Talker reference** (`talker_reference_1m`): the talker simulator's direct response measured by the M23 at 1 m on
  axis (time-windowed). D and M are normalised by it; EAD and lift use the normalised matrices. All matrices are stored
  as dimensionless FS/FS ratios; calibration is stored separately and never multiplied into stored data.
- **STI / STIPA**: speech transmission index (IEC 60268-16).
- **Haas / precedence effect**: reinforced sound must arrive 5–30 ms after the direct sound to keep localisation on the talker.
- **Talker simulator**: small single-driver loudspeaker (≤ 100 mm) at a talker position. Calibration = its
  sensitivity (dBA Leq at 1 m on axis for the Clarivo sweep played at 0 dBFS peak) and frequency response. **60 dBA at 1 m is the reference voice level**
  (normal effort) used for EAD and STI, not the playback level; sweeps play louder (default 75 dBA at 1 m).

## 12. Documentation language

- **Vietnamese**: ADRs (`docs/adr/`), specs (`docs/spec/`), phase files (`docs/phases/`), decisions
  (`docs/decisions/`), gate reports (`docs/gates/`), bench and field reports (`docs/bench/`, `docs/field/`),
  user-facing guides.
- **English**: code, identifiers, comments, docstrings, commit messages, CLAUDE.md, config files.
- `docs/bench/` = bench data and reports (Phases 1–2); `docs/field/` = real-room trials (Phase 5).
