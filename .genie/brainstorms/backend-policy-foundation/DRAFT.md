# Backend Policy Foundation — Brainstorm Draft

## Problem

The current single-module CLI interleaves argument/config parsing, path normalization, Claude state discovery, mount policy, bwrap command construction, subprocess execution, and cleanup, so adding KVM directly would duplicate security-sensitive decisions and make interface drift likely.

## Scope

Extract explicit invocation, isolation-policy, projection-planning, Claude/command preparation, concrete bwrap plan/session, application lifecycle, origin/layer, and minimal structured-error contracts while preserving current output/interface behavior and keeping the implementation dependency-free.

KVM/QEMU code, new backend flags, new trust enforcement, Codex support, new credential projection, and Git workspace behavior are excluded.

## Decisions

- Preserve the exact public CLI/config contract; this is an internal foundation only.
- Use immutable stdlib dataclasses for invocation, isolation policy, projection intent/plan, and pure bwrap plan values.
- Keep config document normalization separate; make one runtime projection planner the only owner of generic coverage/conflict/missing/hidden semantics and ordered layers.
- Carry layer plus structured origin only where current ordering and parity diagnostics consume them.
- Make supported direct-Claude discovery a pure projection producer; only command staging receives a preview/acquired lease. No fork/overlay concept enters the new architecture.
- Keep exact `BwrapPlan`/`BwrapSession` concrete and put cross-capability lease cleanup in an application run session.
- Convert domain helpers from print/exit behavior to the smallest structured failure mapped once by the CLI; child nonzero exit is a normal outcome.
- Explicitly fix dry-run resource acquisition.
- Immediately after capturing the baseline, excise the unused fork experiment completely from the CLI, runtime, help, user documentation, optional dependency guidance, and legacy behavior tests rather than carrying it through the refactor. Retain only a small removal-contract assertion for the old option spellings.
- Add contract/golden tests before moving behavior and require argument-level bwrap parity for representative cases.

## Risks

- A refactor can silently change argument ambiguity, mount ordering, config precedence, missing-path handling, staging, cleanup, or exit codes. Characterization tests lock these first.
- Premature abstractions could burden a small codebase. Only seams with an identified second backend consumer are introduced; no speculative VM/image/network interfaces land here.
- Existing `.bwrapwrap` widening behavior remains accepted temporarily for compatibility. Runtime origin remains available without adding trust enforcement here.

## Criteria

- All retained tests run against the checkout and pass; fixed retained-legacy parity, deletion of legacy fork behavior tests, and growth of the new total suite are reported separately.
- New characterization tests cover config/CLI precedence, projection order/origin, hidden `.bwrapwrap`, staging, supported Claude direct mode, dry-run, cleanup, and exit/error behavior.
- `cli.py` becomes orchestration and presentation rather than the owner of mount, agent, backend, and cleanup rules.
- No new runtime dependency or user-visible flag/config/output change is introduced; the deliberate changes are acquisition-free dry-run and removal of the two unused fork flags and their behavior.

## Wish Readiness

WRS: ██████████ 100/100

Problem ✅ | Scope ✅ | Decisions ✅ | Risks ✅ | Criteria ✅
