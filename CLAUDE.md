# CLAUDE.md — Clarivo

This file is read by Claude Code at the start of every session. Follow it strictly.
The product owner is Hiển, an AV/electronics engineer with 30+ years of experience. He reviews
every plan and every pull request. Docs for him are in Vietnamese; code, identifiers, comments,
commit messages and docstrings are in **English**.

## 1. What we are building

A professional desktop application that guides an AV engineer through **measuring and tuning a
voice-lift (speech reinforcement) system** in classrooms, meeting rooms and halls:

- N × Shure **MXA920** ceiling arrays (N = 1..10) in **Steerable Coverage** mode: up to 8 fixed
  lobes per array, each lobe = one input channel (ADR-0009). Automatic Coverage is NOT used for voice lift.
- **Biamp Tesira** DSP: mix-minus **Matrix Mixer with Delay** (level + delay per crosspoint), lobe → speaker zone
- M loudspeakers (M = 4..40) grouped into K **zones**; the matrix drives zones, so we measure per zone (ADR-0011)
- Measurement mic **Earthworks M23 into a Tesira analog input** (ADR-0002); PC uses **Dante Virtual Soundcard**
- A **talker simulator** (small calibrated loudspeaker) is a core measurement source, not an optional extra

The system is described by **four measured transfer matrices** (ADR-0010):
`D` talker→seat (direct, acoustic), `M` talker→lobe, `S` zone→seat, `H` zone→lobe (feedback path).
With DSP matrix `G` (lobe→zone: gain, delay, EQ) the closed-loop response at the seats is
`T = D + S·G·(I − H·G)⁻¹·M`. Everything Clarivo predicts (lift, feedback margin, coloration,
precedence, STI) is computed from this one model, then verified by measurement.

Design target is **Equivalent Acoustic Distance (EAD)**: every seat should hear every talker as if
at most EAD metres away (ADR-0012) — subtle, natural, never "PA-like".

Read before working: `docs/spec/00-overview.md`, `docs/adr/`, and the current phase file in
`docs/phases/`.

## 2. Architecture (Ports & Adapters) — non-negotiable

```
engine/src/clarivo/
  domain/       pure entities & value objects (Room, Seat, Speaker, SpeakerZone, MicArray, Lobe,
                TalkerPosition, Length, Point3D, ChannelMap, Measurement …). No I/O, no numpy-heavy code.
  dsp/          pure signal processing (sweeps, deconvolution, IR analysis, RT60, STI, filters)
  model/        pure acoustic models (four-matrix system model, closed loop, margins, solver, noise model)
  ports/        small Protocol interfaces: AudioIO, DspController, MicArrayController,
                ProjectRepository, Clock, ReportRenderer …
  application/  use cases (RunLineCheck, MeasureSpeakerToSeat, MeasureSpeakerToMic,
                ComputeVoiceLiftPlan, ApplyPlan, RingOutVerify …) + SafetyGuard + workflow state
  adapters/     real & simulated implementations of ports:
                audio_dvs/, tesira_ttp/, shure_mxa/, sqlite_repo/, sim/ (virtual_room, fake_tesira, fake_mxa920)
  api/          WebSocket JSON-RPC server exposing use cases to the UI
  bootstrap.py  composition root — the ONLY place where concrete adapters are wired to use cases
```

Dependency rule (enforced by `import-linter`, see `engine/pyproject.toml`):
`bootstrap → api / adapters → application → ports → model → dsp → domain`.
Lower layers never import higher layers. `api` and `adapters` never import each other.
`domain`, `dsp`, `model`, `application` never import `socket`, `sounddevice`, `sqlite3`, `asyncio` servers, etc.

SOLID in practice:
- **S**: one reason to change per module. A Tesira driver knows nothing about STI.
- **O / D**: use cases depend on `ports` Protocols only. Supporting Q-SYS later = a new adapter.
- **L**: every simulator must pass the same contract tests as the real adapter.
- **I**: keep ports small and specific; split rather than grow.
- Constructor injection only. No global state, no singletons, no service locators.

`spike/` (Phase 1 only) holds throw-away bench scripts. It is exempt from the layer rules but
must not be imported by `src/`; maths proven in a spike is re-implemented in `dsp/`/`model/` with tests.

## 3. Commands

All engine commands run from `engine/` with `uv`:

```bash
uv sync                      # install deps
uv run ruff format .         # format
uv run ruff check . --fix    # lint
uv run mypy src tests        # strict type check
uv run lint-imports          # architecture contracts
uv run pytest -m "not hardware"   # tests (CI set)
uv run pytest -m hardware         # bench tests — ONLY when Hiển says hardware is connected
```

From repo root: `make check` runs format-check, lint, mypy, lint-imports and tests.
**Run `make check` before declaring any task done.**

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
- Errors: domain-specific exception classes; never swallow exceptions; never `except Exception: pass`.
- Logging via `logging` (structured, no print). No secrets in logs.

## 5. Testing rules (TDD)

- Write the test first, see it fail, then implement.
- Test layout: `tests/unit`, `tests/property` (hypothesis), `tests/contract`, `tests/integration`,
  `tests/hardware` (marked `@pytest.mark.hardware`, never run in CI).
- DSP tests use **synthetic signals with known answers** (e.g. an IR with an exact known decay rate).
  Every numeric tolerance must be justified in a comment.
- Contract tests live in `tests/contract/` and are parametrised over fake and real adapters.
- Integration tests run the full workflow on the `VirtualRoom` simulator.
- Coverage target: ≥ 90 % for `domain`, `dsp`, `model`, `application`.

## 6. Safety rules (audio can damage speakers and ears)

- Every code path that emits sound must go through `application.SafetyGuard`:
  max output level, gain ramps (no steps > 3 dB without ramp), emergency stop, feedback detector.
- Never write code that bypasses SafetyGuard, even in tests against real hardware.
- On lost connection or unhandled error during a measurement, the system must mute stimulus and
  restore the last safe Tesira snapshot.

## 7. Device protocols — never invent commands

- Tesira Text Protocol (TTP) and Shure command strings are documented in
  `docs/spec/device-protocols.md`. Use only commands listed there.
- If you need a command that is not listed, **stop and ask Hiển**, or add it to the table marked
  `TO VERIFY` and keep it behind a clearly named function. Never guess attribute names silently.
- All protocol strings live in one table/module per adapter, not scattered in code.

## 8. How to work

1. Read the phase file and the relevant spec/ADR. Restate the task and list open questions.
2. Use **Plan mode** for anything bigger than a small fix; wait for Hiển to approve the plan.
3. Work in small steps: test → code → `make check` → commit. One logical change per commit.
4. Do not change an ADR's decision on your own. If you believe it is wrong, explain why and
   propose a new ADR that supersedes it.
5. If an acoustic assumption is uncertain, say so explicitly — Hiển is the acoustics authority.
6. At the end of a task: summarise what changed, how it was tested, and what remains.

## 9. Git rules

- Never commit directly to `main`. Branch names: `feat/p<phase>-<short-name>`,
  `fix/<short-name>`, `docs/<short-name>`, `chore/<short-name>`.
- Conventional Commits: `feat(dsp): add exponential sine sweep generator`.
- Open PRs with `gh pr create` using `.github/pull_request_template.md`. CI must be green.
- Never force-push to `main`. Never commit `.env`, credentials, or measurement data of customers.

## 10. Definition of Done

- [ ] Tests written first and passing; `make check` green locally and in CI
- [ ] No new import-linter violations; mypy strict clean
- [ ] Public API documented; units explicit; sources cited for algorithms
- [ ] `docs/` updated if behaviour or decisions changed
- [ ] PR opened with the template filled in

## 11. Glossary

- **Voice lift**: subtle speech reinforcement so every seat hears the talker clearly and naturally.
- **Mix-minus**: each speaker zone receives all mics *except* (or attenuated) those near it.
- **Lobe**: a fixed pickup beam of an MXA920 in Steerable Coverage mode, with its own output channel.
- **Zone**: a group of loudspeakers fed by one matrix output.
- **EAD**: equivalent acoustic distance — the distance at which the unaided talker would sound equally loud/clear.
- **NAG / PAG**: needed / potential acoustic gain.
- **Regeneration (coloration)**: closed-loop peaking |1/(1−λ)| that causes ringing before audible feedback.
- **Open-loop matrix**: L(f) = H(f)·G(f), acoustic zone→lobe paths × DSP lobe→zone matrix.
- **Feedback margin**: how far (dB) the largest eigenvalue magnitude of the open-loop matrix is below 1.
- **PBG**: potential acoustic gain before feedback.
- **STI / STIPA**: speech transmission index (IEC 60268-16).
- **Haas / precedence effect**: reinforced sound must arrive 5–30 ms after the direct sound to keep localisation on the talker.
- **Talker simulator**: small loudspeaker at a talker position, calibrated to 60 dBA at 1 m.
