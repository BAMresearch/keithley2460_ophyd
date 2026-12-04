# Sequencer runtime

How a `Sequence` becomes a trigger model on the 2460. The design rests on
measurements on a 2460 (firmware 1.7.16a); the runtime has run on a 100 Ω
resistor and on electrochemical cells. Open points are listed in §13.

## 1. Goal and constraints

Run any validated `Sequence` (steps, two-phase sampling, cutoffs, one repeat
block) instrument-locally on the 2460, with live reads, through the
`SequenceBackend` protocol (`backend.py`), so `SequenceFlyer` and everything
above it work unchanged.

Facts this design rests on (all measured on one 2460, firmware 1.7.16a):

- TSP is Lua 5.0.2 (no `#`, no `%` operator)
- Command lines of ~3 KB are rejected; ≤ 900 characters work
- Off mode is stored **per source function**; power-on default NORMAL
- A source-function change turns the output OFF, also via `BLOCK_CONFIG_RECALL` inside a model; `BLOCK_SOURCE_OUTPUT ON` after it restores it (+24 ms)
- Same-function recalls keep the output ON (+1.5 ms per recall)
- Set source function and limits before the measure function (else ranges clash and limits are clamped)
- Reading spacing, auto-zero OFF, 2 V range, 4-wire: 40.8 ms (1 NPLC), 4.83 ms (0.1), 1.24 ms (0.01); jitter ±20 µs; auto-zero ON doubles to triples it
- `BRANCH_LIMIT_CONSTANT` (`LIMIT_OUTSIDE`) after a 1-reading measure block cuts off on the first sample past the window
- `BRANCH_COUNTER N` = N passes in total
- An unreachable block fails model validation at initiate (event 2709)
- `BRANCH_ON_EVENT` latches events: unusable for per-sample deadlines
- The buffer can be read in chunks while the model writes it; 1M-record buffers allocate
- With HIGH-Z and 4-wire, nothing can be measured while the output is OFF
- `smu.source.output` reads ON (front panel OFF, OFF command ineffective) after an in-model function switch that left the output off; a function toggle clears it. With an ON block after every switch it does not occur
- A second `SOURCE_OUTPUT ON` while on is harmless (+0.2 ms)
- Counters restart on loop re-entry after completing; `BLOCK_RESET_BRANCH_COUNT` exists
- Loop overhead (marker + two limit blocks + counter) 0.14 ms; a 6 ms loop at 0.1 NPLC runs at 6.002 ms
- Reading timestamps mark the end of the measurement (first reading 40.9 ms after an in-model log event at 1 NPLC)
- `eventlog.post` is timestamped: clock offset to UTC within ~1 ms (round trip 1.7 ms)
- Live reads of 250 records (≤ 28 KB) take 17 ms; no gaps at 200 Hz

## 2. Overview

```
Sequence + SafetyLimits + profile
   │  host: compile_program()   (pure, tested)
   ▼
SequencerProgram: config entries, block table, sample plan
   │  host → runtime: short validated calls (oe_seq_*), each < 900 chars
   ▼
packaged sequencer.tsp: validates every entry/block, builds config lists,
buffer and trigger model; arms; runs instrument-locally (timing, cutoffs,
markers, output off at end/stop)
   │  host polls: oe_seq_read(offset, n) → bounded chunks
   ▼
host: replay() assigns step/repeat indices and events → SequencePoll
```

The host never paces samples. The model is finite by construction (sample
counts, repeat count), ends with the output OFF, and keeps running correctly if
the host disappears.

## 3. Instrument configuration at prepare

Set once per run, output OFF, before building lists:

- **Off mode HIGH-Z for both source functions**, read back for both; refuse to
  arm otherwise. Done at every prepare (power-off resets it).
- Terminals (front/rear) and sense (4-wire default) from the session config;
  sense is set inside every measure entry (it is per measure function).
- **Fixed ranges, autorange OFF**, chosen once per run so pulses never change
  range: current source range = smallest range ≥ max |I| of current steps;
  voltage measure range = smallest ≥ `vlimit` (a smaller measure range clamps
  the limit); for voltage steps: voltage source range = smallest ≥ max |V|
  of voltage steps, current measure range ≥ `i_max_abs`, or ≥ the largest
  `i_limit` of the voltage steps when they have one (one range for all of
  them). A 0–2.5 V window (vlimit 2.6 V) therefore
  measures on the 7 V range.
- Compliance: current steps `vlimit = max(|v_min_abs|, |v_max_abs|) + vlimit_margin_v`
  (default 0.1 V, so the instrument-local cutoff fires before compliance shapes
  the waveform); voltage steps `ilimit = i_max_abs`, or the step's `i_limit`
  (`cv_step(..., i_limit=)`, at most `i_max_abs`). A CV hold given the current
  of the CC step before it continues at that current when the CC step ended on
  its time limit away from the hold voltage, instead of jumping to it at
  `i_max_abs` (seen 20 Nov: 100 µA after a 24 µA CC step). With a fixed
  measure range the limit "must be 10.6% or higher of the measurement range"
  (Reference Manual Rev. C, `smu.source.xlimit.level`); otherwise the 2460
  changes it and logs event 5076 (5 Nov probe: 105 µA became 1.06 mA on the
  10 mA range). All voltage steps of a sequence therefore share one current
  measure range, so the limit that is active when a measure entry is stored or
  recalled always fits, and an `i_limit` below 11 % of that range, or below
  the 2460's 1 µA minimum, is refused. A taper above `i_limit` is allowed (it
  ends the hold at its first reading); `i_max_abs` bounds it. Older versions of
  this package cannot decode a sequence with `i_limit` (unknown field).
- Auto-zero OFF for all entries, `smu.measure.autozero.once()` at prepare.
- Readback ON (source value is measured, not the setpoint).
- Digital lines (session config, defaults from `Keithley2460Config`): marker
  output, busy output, START input. See §8.

## 4. Configuration lists

Two lists, rebuilt per run:

- `OE_SRC`: one entry per distinct source state `(mode, level)`. REST is current
  mode at 0 A. All current-mode entries share range and limit.
- `OE_MEAS`: one entry per distinct measure state `(function, nplc)`;
  function = voltage for current/rest steps, current for voltage steps.

A phase recalls `(OE_SRC[s], OE_MEAS[m])` with `BLOCK_CONFIG_RECALL`. Entries
are stored in the order "source settings, then measure settings".

## 5. Trigger-model layout

Per step (one or two sampling phases):

| Block | Phase 1 | Phase 2 (if any) |
|---|---|---|
| `BLOCK_RESET_BRANCH_COUNT` (this phase's counter) | ✓ | ✓ |
| `BLOCK_CONFIG_RECALL OE_SRC[s], OE_MEAS[m]` | ✓ | ✓ (same s, phase-2 m) |
| `BLOCK_SOURCE_OUTPUT ON` — only if the step can follow a step of the other source function, or is the first step | if needed | – |
| `BLOCK_DIGITAL_IO` marker line high; LOAD high (non-REST step) or low (REST); READY low after a trigger wait | ✓ | – |
| `BLOCK_DELAY_CONSTANT d` | ✓ | ✓ |
| `BLOCK_MEASURE_DIGITIZE buf, 1` | ✓ | ✓ |
| `BLOCK_DIGITAL_IO` marker line low, LOAD unchanged (idempotent after the first sample) | ✓ | – |
| `BLOCK_BRANCH_LIMIT_CONSTANT` cutoff(s), see §7 | 1–2 | 1–2 |
| `BLOCK_BRANCH_COUNTER n → DELAY` | ✓ | ✓ |

A step with `wait_trigger` starts with two more blocks, before the reset:
`BLOCK_DIGITAL_IO` READY high and `BLOCK_WAIT` on the START line with
`CLEAR_ENTER` (§8). About 16–18 blocks per two-phase step. Counters restart by themselves after
completing; the reset block is still needed because a cutoff can leave a
counter part-way, and it costs nothing measurable.

Around the steps:

- Prologue: external start only: READY high, `WAIT` on the START line; then
  `BLOCK_LOG_EVENT` "OE_T0" (time origin, §8), busy high (and READY low).
- Repeat block: `RESET` of the repeat counter before the block's first step;
  `BRANCH_COUNTER count → first step of the block` after its last step.
- Normal end: `SOURCE_OUTPUT OFF`, READY, BUSY, MARKER and LOAD low. **Stop path**
  (separate blocks): `SOURCE_OUTPUT OFF`, the same lines low. The final block number reported by
  `trigger.model.state()` tells completed from stopped.
- No unreachable blocks (validation fails at initiate): the compiler emits the
  stop path only if some branch targets it, and never places blocks after an
  unconditional branch unless something branches there.

Budget: the 2460 (firmware 1.7.16a) accepts block numbers 1–63 only (error event
1130 otherwise; a 63-block program runs). A single-phase step
costs about 7 blocks, a two-phase step about 14 (rest and pulse longer than the
fast window). The bipolar pulse sequence with 1 s pulses and 4 s rests at a
0.5 s fast window needs 83 blocks and is rejected; a 1 s fast window with 1 s
rests needs 59. The `pulse_train` with 60 s rests needs 49 (57 with
`rest_end_v`), CC-CV cycling 57. The limit is enforced three times:
`SequencerProfile.max_blocks` (63) in the compiler, a recheck in the backend
before upload, and `oe_seq_begin` in the runtime (`n_blocks` in 1..63).

**First step on the lowest range** (`SequencerProfile.start_on_lowest_range`,
default). Switching the output ON closes the relay onto the cell;
on a large current range the source then draws a brief current, seen as a dip
of up to −220 mV in the first sample on a cell. When the
sequence starts with a 0 A rest outside the repeat block, that rest gets its
own source entry on the 1 µA range; the range changes to the shared range at
the next step, with the output staying ON. This removed the dip (−0.1 to
−2.5 mV) at the cost of about 50 ms on the first sample, and costs no extra
block.

## 6. Timing

A phase of `n` samples at effective interval `Δ` (from `sample_schedule`)
takes `DELAY d → MEASURE → limit/counter blocks` per sample:
`d = Δ − t_meas(nplc) − t_blocks`.

- NPLC per phase: the largest commissioned NPLC with
  `t_meas + t_blocks + margin ≤ Δ`, from a per-instrument timing table (
  auto-zero OFF, 2 V range, 4-wire): 1 NPLC 40.8 ms, 0.5 NPLC 20.83 ms,
  0.2 NPLC 8.84 ms, 0.1 NPLC 4.83 ms, 0.05 NPLC 2.83 ms, 0.01 NPLC 1.24 ms;
  `t_blocks` 0.14 ms, margin 0.3 ms.
- **Default fast phase: 6 ms at 0.1 NPLC** (5 ms is infeasible at
  0.1 NPLC; a 6 ms loop measured 6.002 ms). The delay is calibrated from
  the measured loop period: `d = Δ − period(d = 0)`.
- Validation rejects a phase whose interval cannot be met at the smallest NPLC.
- Duration accuracy is whatever the timestamps show: a 0.1 ms per-sample error
  over 20,000 samples is 2 s. The host reports actual vs nominal step durations
  from timestamps; no timing claims beyond that.

## 7. Cutoffs

- Current and rest steps (reading = voltage):
  - `on_cutoff = STOP`: one block, `LIMIT_OUTSIDE [lo, hi] → stop path`, with
    `lo = v_min or v_min_abs`, `hi = v_max or v_max_abs`.
  - `on_cutoff = NEXT`: two blocks: `LIMIT_OUTSIDE [v_min_abs, v_max_abs] →
    stop path` first, then the step window `→ next step`. A reading outside the
    absolute window therefore always stops the run.
  - No step cutoffs: the absolute-window block only.
- Voltage steps (reading = current): `LIMIT_INSIDE [−i_abs_min, i_abs_min] →
  next/stop` (CV taper). The sourced voltage is within the absolute window by
  validation; compliance is the step's `i_limit`, else `i_max_abs`.
- "Next step" inside the repeat block is the next step of the block, or the
  repeat counter after its last step.
- Between samples the instrument does not watch the voltage; the compliance
  limit is the only protection there. This is stated in the user docs.

## 8. Start, markers, busy line, time base

- READY (external start): high from arming until the START edge, so the
  controlling instrument can see that the 2460 is waiting for its trigger.
- START: `immediate` arms and runs; `external` waits on the START input line
  (`digio.MODE_TRIGGER_IN`, `trigger.digin[line].edge`, `BLOCK_WAIT` with
  `CLEAR_ENTER`, so only an edge after arming starts the run). On the scope: START →
  busy 65 µs (v14 polling: 5.0 ms); t = 0 (`OE_T0`, logged just before busy) is
  within ~0.1 ms of the START edge; first marker 30.66 ms after START. The output stays OFF while waiting.
- Trigger-gated steps (`Step.wait_trigger`, for one beamline trigger per
  pulse cycle): before the step, READY goes high and a `BLOCK_WAIT` on the
  START line (`CLEAR_ENTER`) holds the previous step's 0 A rest, or the output
  OFF before the first step, until the next edge. The validator requires a REST
  before such a step (including the repeat back edge), so a wait never holds a
  load. The wait is not sampled, checks no cutoff and has no timeout; an edge
  that arrives while no wait is active is discarded, so a trigger that comes
  before the 2460 is waiting skips one cycle. The step's marker block takes
  READY low. The backend reports the wait as `WAITING_TRIGGER`; the Flyer does
  not count observed waiting time against its completion bound (planned
  duration + margin + two poll periods and 100 ms per wait; the model reports
  WAITING only after 100 ms at the block, Rev. C 14-270). The replay places the
  waited step's `step_start` one sample interval before its first sample.
  Edge-to-current latency at this block position is not yet measured on the
  bench (expected ~1–2 ms from the START numbers below).
- LOAD line (`SequencerProfile.load_line`, default 3; 0 = none): high from the
  start of every non-REST step (current and CV hold) until a REST step starts,
  low at the end, on the stop path and in `oe_seq_off` (abort; the backend
  also calls it when a run ends without its end or stop block, such as a
  firmware failure with the output already OFF). It is set in
  the same block as the marker, so it costs no block and changes about 1 ms
  after the source level (as the marker; not yet on the scope). A level, so a
  logger that samples at a detector frame rate cannot miss it.
- Marker line: high at every step start (each repeat too), low after the step's
  first sample; pulse width = first sample interval (scope: 6.24–6.29 ms at
  6.25 ms, 13/13 markers). The marker rises 1.07 ms **after** the source level
  change (recall then marker; scope, resistor); `step_start` events are placed
  at marker time − 1.07 ms. Busy line: high from START to output OFF (falls
  about 1 ms after the last reading). Both are TTL outputs for other instruments.
- Step-change overhead (reset + recall + marker) is 1.32 ms; the compiler takes
  it off the step's sample delays (`t_entry / n` per sample) so steps keep their
  nominal length. Switching the output on in HIGH-Z takes about 30 ms (first
  step), visible in the timestamps.
- Reading timestamps mark the end of each measurement, which matches
  "sample k at the end of its k-th interval".
- Time base: every reading has instrument `seconds + fractionalseconds`. t = 0
  is the `OE_T0` event-log entry written right after START by
  `BLOCK_LOG_EVENT, trigger.LOG_INFO1, "OE_T0"` (same clock as the readings), so `t_s = reading_time − t0` for both
  start modes.
- UTC mapping (`measurement.ClockMapping`): at prepare the host brackets
  `eventlog.post("OE_PING", …)` between two host UTC readings; the event's
  timestamp gives the offset with uncertainty ≈ half the round trip (~1 ms on
  a direct cable: spread 0.18 ms, round trip 1.7 ms). The instrument
  clock is not assumed correct (one instrument ran 4,168 s ahead of UTC).

## 9. Readout and live polling

- Buffer: one `STYLE_STANDARD` buffer of `expected_records + 16`, rebuilt per
  run, never cleared while it holds unacknowledged records.
- `oe_seq_read(first, count)` prints one line via `printbuffer` with, per
  record: seconds, fractional seconds, reading, source value, status, source
  status; the backend reads at most 250 records (~28 KB) per call. `format.asciiprecision` is set
  to 15 so the host sees the values the limit blocks compared.
- `poll(max_records)` loops `oe_seq_read` up to `max_records`, and also reads
  `trigger.model.state()` and new event-log entries (instrument errors become
  `error` events).
- **Replay** (`replay(program, records)`, pure): walks the sample plan with the
  same cutoff rules as §7 (and the simulator), assigning `step_index`,
  `repeat_index`, `step_start`/`cutoff`/`stop` events and the outcome. At the
  end it must agree with the record count and the final block (completed vs
  stop path); disagreement is outcome `error` with a detail, never silent.
  Checks: source readback within tolerance of the step level when not in limit
  (status bit 32); sample spacing within tolerance of `Δ`.
- Mapping to `READOUT_FIELDS`: current/rest steps `voltage_v = reading`,
  `current_a = source value`; voltage steps the other way round; statuses
  copied.

## 10. Safety and failure handling

- Output-OFF confirmation (`oe_seq_off()`): abort the model, `smu.source.output
  = OFF`, then require `smu.source.output == smu.OFF`; if it still reads ON,
  change the source function and back (forces off, event 5073) and read again;
  still ON → `ShutdownUnconfirmed`. Used after every run, abort and recovery.
  The stale-ON case is reproducible and arises only when a model leaves the
  output off through a function switch; the compiler always emits an ON block
  after a switch (T3b: no stale state), so the fallback is defence in depth.
- Abort: `oe_seq_abort(reason)` = the confirmation above; reports records
  written so far; the host drains them (`SequenceFlyer.abort` already does).
- Host death: the finite model completes and turns the output OFF itself.
- Retained data: `prepare` refuses while the previous buffer has records not yet
  read by the host, unless an explicit discard naming that run is given.
- Never auto-retry a mutation whose delivery is uncertain; a timed-out query
  invalidates the session and recovery starts with inspection (existing
  transport behaviour). Only opening the session, which sends nothing, is
  tried again after a timeout (`open_attempts`, default 2): an idle 2460 can
  miss the first connect.
- Every line the host sends is a call to a packaged runtime function with
  numeric/whitelisted arguments, < 900 characters. No user TSP.

## 11. Runtime API (`tsp/sequencer.tsp`, ABI `oe-k2460-seq-v2`, build `seq-v3`)

| Function | Does |
|---|---|
| `oe_seq_status()` | one line: runtime state, model state, final block, output, buffer n, acknowledged offset, error count |
| `oe_seq_configure(..., edge, load)` | §3 settings; HIGH-Z both functions with read-back; digital lines (READY, BUSY, MARKER and the optional LOAD as outputs, low; START as trigger input); limits stored for entry validation |
| `oe_seq_begin(n_src, n_meas, n_blocks, capacity, discard_id)` | refuses with unread records; deletes old lists/buffer; creates new |
| `oe_seq_source(i, mode, level)` / `oe_seq_measure(i, func, nplc)` | validated against configured limits; stores entry i |
| `oe_seq_block(i, kind, a, b, c, d)` | whitelist: recall, output, digio, delay, measure, limit_outside, limit_inside, counter, reset_counter, wait_start, log_event, branch_always; checks targets and indices |
| `oe_seq_arm()` | verifies model complete, HIGH-Z, output OFF, posts nothing to the output; initiates |
| `oe_seq_read(first, count)` | §9 |
| `oe_seq_ack(offset)` | host has archived records up to offset |
| `oe_seq_abort(reason)` / `oe_seq_off()` | §10 |
| `oe_seq_ping()` | `eventlog.post` for clock mapping |

Installed as a digest-named script, output OFF, ABI/build
check, allow-listed in `transport.load_runtime`.

## 12. Host modules and tests

- `sequencer.py` (pure): `SequencerProfile` (ranges, lines,
  margins, timing table), `compile_program(sequence, limits, profile)`,
  `replay(program, records)`. Tests: golden block tables for pulse, cycling,
  CC-CV; block budget; no unreachable blocks; every emitted call < 900 chars;
  replay detects inconsistent data. In `electrochemistry-bluesky`, replay is also
  checked against an independent cell simulator.
- `tsp/sequencer.tsp`: Lua 5.0 only; an offline lint rejects
  `#`, `%`, `goto`, integer division and lines over 900 characters.
- `sequence_backend.py`: `Keithley2460SequenceBackend`
  implementing `SequenceBackend`; tests run the packaged runtime in a Lua mock
  of the 2460 (`keithley2460_ophyd.testing`), including a stale-ON output
  reading and a timed-out query.

## 13. Hardware status

Verified on the 2460 (resistor and cells): reset block and counter
re-entry, timing table and loop overhead, `eventlog.post` clock mapping, live
polling, stale-ON handling, markers and BUSY on the scope, external START from
a generator, cutoffs NEXT and STOP, abort mid-run and host kill (model
completes, output OFF, records archived), the 63-block limit, `rest_end_v`, and
the lowest-range start. Open:

1. Each step runs about 1 % long (303.15 s for 300 s nominal); cause not
   yet analysed.
2. Whether the 2460 cuts off on a reading exactly equal to a limit; the
   software assumes not (strict limits in compiler, replay and simulator).
3. Not yet run on an RC dummy cell: cutoffs, CV taper and marker lag with a
   known capacitive load.
4. LOAD line and trigger-gated steps (build `seq-v3`): bench-checked 4 Dec
   2026 on 100 ohm with multimeters and a hand-made START edge (rising). LOAD
   high (4.6 V) during pulses and through CC + CV, low in rests, after a
   cutoff stop and after an abort while waiting; one pulse per trigger, rests
   timed by the 2460; a 4.6 min wait did not trip the host completion bound.
   Not yet measured: edge-to-current latency at a step's wait and LOAD vs the
   source step on a scope; the falling edge. Switching runtimes needs a power
   cycle.

## 14. Defaults

1. Fast sampling: 6 ms at 0.1 NPLC.
2. Digital lines (outputs and the input kept apart): READY output line 1
   (high while armed and waiting for an external START), BUSY output line 2,
   LOAD output line 3 (high during non-REST steps), step MARKER output line 4,
   START input line 6; line 5 unused. Set in `SequencerProfile`.
3. `vlimit_margin_v` = 0.1 V.
