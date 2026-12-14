# Changelog

<!-- version list -->

## v0.4.0 (2026-12-14)

### Bug Fixes

- Review of instrument status (brief 24)
  ([`2a64cdf`](https://github.com/BAMresearch/keithley2460_ophyd/commit/2a64cdfecd16155d2d50ef212e36fda02b234b25))

- Unread_records counts what the host has not read
  ([`4791647`](https://github.com/BAMresearch/keithley2460_ophyd/commit/47916478b7e8eacd0b71b9a36c7f4cb16782b291))

### Features

- Instrument state as the flyer's ophyd reading (no runtime change)
  ([`950757a`](https://github.com/BAMresearch/keithley2460_ophyd/commit/950757a357f5672f160a66e043ecc13d0920ee4e))


## v0.3.0 (2026-12-04)

### Bug Fixes

- Clear LOAD on abnormal ends, allow for the WAITING detection delay
  ([`d24dbb1`](https://github.com/BAMresearch/keithley2460_ophyd/commit/d24dbb11c0bbf7df41271d0e77e5d6013ed626ad))

### Documentation

- LOAD line and trigger-gated steps bench-checked (B8 lite)
  ([`b280113`](https://github.com/BAMresearch/keithley2460_ophyd/commit/b28011379fedea14747da64c057d4a538ec3f380))

### Features

- LOAD output line and trigger-gated steps
  ([`bb51298`](https://github.com/BAMresearch/keithley2460_ophyd/commit/bb512980e3aa9d3ac76304e515ea1df200709d02))


## v0.2.0 (2026-11-23)

### Bug Fixes

- **sequencer**: One current measure range for all CV holds; refuse limits it would move
  ([`d3fe445`](https://github.com/BAMresearch/keithley2460_ophyd/commit/d3fe445129a2ec78caeed45df02c76f67bcdce94))

- **transport**: Try a VISA open that timed out again; name the cause
  ([`7f1caba`](https://github.com/BAMresearch/keithley2460_ophyd/commit/7f1caba597cf85570e749f451a7c79d0f4182aba))

### Continuous Integration

- Start CI on the release branch for the release PR
  ([`996f914`](https://github.com/BAMresearch/keithley2460_ophyd/commit/996f9147832aa1c3843f40c0c508569a7ec9c91c))

### Features

- **steps**: A CV hold can take its own current limit
  ([`4c7f4be`](https://github.com/BAMresearch/keithley2460_ophyd/commit/4c7f4be39344cb6fdc08836340e3beb8cdf7f57f))


## v0.1.0 (2026-11-16)

- Initial Release

Initial public release of the Keithley 2460 sequencer path, extracted from an
internal development repository:

- Finite sequence models (`Step`, `Sequence`, `Sampling`, `SafetyLimits`,
  validation) and generic step constructors.
- `SequenceRequest` / `SequencePoll` / `SequenceBackend` protocol and the
  classic-ophyd `SequenceFlyer`.
- `Keithley2460SequenceBackend`: pure compiler and replay, PyVISA transport,
  packaged TSP sequencer runtime (ABI `oe-k2460-seq-v1`, build `seq-v2`).
- `k2460-diagnose`: read-only connection check.
- `keithley2460_ophyd.testing`: the runtime in a Lua mock of the 2460.
