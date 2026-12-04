"""LOAD output line and trigger-gated steps (one beamline trigger per pulse cycle)."""

from dataclasses import replace

import numpy as np
import pytest

from keithley2460_ophyd.exceptions import ValidationError
from keithley2460_ophyd.models import CutoffAction as A
from keithley2460_ophyd.models import (
    RepeatBlock,
    SafetyLimits,
    Sampling,
    Sequence,
    Step,
    predecessors,
    sequence_from_dict,
    to_dict,
    trigger_waits,
    validate,
)
from keithley2460_ophyd.models import StepMode as M
from keithley2460_ophyd.sequencer import BlockKind as K
from keithley2460_ophyd.sequencer import Replayer, SequencerProfile, compile_program
from keithley2460_ophyd.steps import rest_step, two_phase_sampling

READY, BUSY, LOAD, MARKER = 1, 2, 4, 8  # line bits of the default profile


@pytest.fixture
def limits():
    return SafetyLimits(-2, 2.5, 0.005, 1e6, 999984, 0.001)


def beamtime_cycle(load_s=120.0, current_a=0.001, *, wait=True, repeats=40, fast_pre_rest=None):
    """The pulse_train layout with a relaxed-voltage check: pre-rest, then
    {pulse, relaxing rest, 5 s check} x repeats; each pulse waits for a trigger.
    As in the application's builder, a trigger-gated train samples its pre-rest
    in one phase (the 63-block budget)."""
    fast_pre_rest = not wait if fast_pre_rest is None else fast_pre_rest
    rest_s, check_s = 120.0, 5.0

    def sampling(duration):
        return two_phase_sampling(duration, 0.006, 0.5, 0.1)

    pulse = Step(
        M.CURRENT,
        current_a,
        load_s,
        sampling(load_s),
        v_min=0.005,
        v_max=1.0,
        on_cutoff=A.STOP,
        wait_trigger=wait,
    )
    check = Step(
        M.REST,
        0.0,
        check_s,
        Sampling(0.1),
        v_max=1.0 if current_a > 0 else None,
        v_min=0.005 if current_a < 0 else None,
        on_cutoff=A.STOP,
        label="relaxed check",
    )
    steps = (
        rest_step(10.0, sampling(10.0) if fast_pre_rest else Sampling(0.1)),
        pulse,
        rest_step(rest_s - check_s, sampling(rest_s - check_s)),
        check,
    )
    return Sequence(steps, RepeatBlock(1, 3, repeats))


def digio(program):
    return [(i, tuple(b.args[:2])) for i, b in enumerate(program.blocks, 1) if b.kind == K.DIGIO]


def step_marker(program, index):
    """The DIGIO block that raises the marker at the start of step ``index``."""
    start = program.steps[index].start_block
    for i in range(start, len(program.blocks) + 1):
        block = program.blocks[i - 1]
        if block.kind == K.DIGIO and int(block.args[0]) & MARKER:
            return tuple(int(a) for a in block.args[:2])
    raise AssertionError("no marker block")


# Model


def test_wait_trigger_is_a_bool_and_round_trips():
    with pytest.raises(ValidationError, match="wait_trigger must be bool"):
        Step(M.REST, 0.0, 1.0, Sampling(0.1), wait_trigger=1)  # type: ignore[arg-type]
    sequence = beamtime_cycle()
    assert sequence_from_dict(to_dict(sequence)) == sequence
    old = to_dict(sequence)
    for step in old["steps"]:
        del step["wait_trigger"]  # metadata written before the field existed
    assert not any(s.wait_trigger for s in sequence_from_dict(old).steps)


def test_predecessors_include_the_repeat_back_edge():
    sequence = beamtime_cycle()
    assert predecessors(sequence, 0) == ()
    assert predecessors(sequence, 1) == (0, 3)
    assert predecessors(sequence, 2) == (1,)
    once = replace(sequence, repeat=RepeatBlock(1, 3, 1))
    assert predecessors(once, 1) == (0,)


def test_a_wait_must_follow_a_rest(limits):
    validate(beamtime_cycle(), limits)
    pulse = beamtime_cycle().steps[1]
    first = Sequence((pulse, rest_step(1.0, Sampling(0.1))))
    validate(first, limits)  # output still OFF while the first step waits
    after_load = Sequence((replace(pulse, wait_trigger=False), pulse))
    with pytest.raises(ValidationError, match="step 1: wait_trigger needs a REST before it"):
        validate(after_load, limits)
    loop = Sequence((pulse, replace(pulse, wait_trigger=False)), RepeatBlock(0, 1, 3))
    with pytest.raises(ValidationError, match=r"step 0: .*\(step 1 is not\)"):
        validate(loop, limits)


def test_trigger_waits_counts_executions():
    assert trigger_waits(beamtime_cycle(repeats=40)) == 40
    assert trigger_waits(beamtime_cycle(wait=False)) == 0


# Compiler: LOAD line


def test_load_follows_the_step_kind_and_ends_low(limits):
    p = compile_program(beamtime_cycle(wait=False), limits)
    assert step_marker(p, 0) == (MARKER, MARKER | LOAD)  # rest: LOAD low
    assert step_marker(p, 1) == (MARKER | LOAD, MARKER | LOAD)  # pulse: LOAD high
    assert step_marker(p, 2) == (MARKER, MARKER | LOAD)
    assert step_marker(p, 3) == (MARKER, MARKER | LOAD)
    everything = READY | BUSY | MARKER | LOAD
    ends = [args for _, args in digio(p) if args[1] == everything]
    assert ends == [(0, everything), (0, everything)]  # completed and stopped paths
    # Only the marker is cleared after the first sample; LOAD keeps its level.
    assert sum(1 for _, args in digio(p) if args == (0, MARKER)) == 4


def test_cv_hold_counts_as_load(limits):
    hold = Step(M.VOLTAGE, 0.005, 10.0, Sampling(0.1), i_abs_min=1e-5)
    p = compile_program(Sequence((rest_step(1.0, Sampling(0.1)), hold)), limits)
    assert step_marker(p, 1) == (MARKER | LOAD, MARKER | LOAD)


def test_without_a_load_line_the_blocks_are_unchanged(limits):
    sequence = beamtime_cycle(wait=False)
    with_load = compile_program(sequence, limits)
    without = compile_program(sequence, limits, SequencerProfile(load_line=0))
    assert len(with_load.blocks) == len(without.blocks)
    assert [b.kind for b in with_load.blocks] == [b.kind for b in without.blocks]
    assert step_marker(without, 1) == (MARKER, MARKER)
    assert all(not int(args[1]) & LOAD for _, args in digio(without))


@pytest.mark.parametrize("load_line", [1, 2, 4, 6, 7, -1])
def test_load_line_must_be_free(load_line):
    with pytest.raises(ValidationError):
        SequencerProfile(load_line=load_line)


def test_load_line_is_recorded_and_defaults_to_none_for_old_runs(limits):
    settings = compile_program(beamtime_cycle(), limits).settings()
    assert settings["load_line"] == 3 and settings["sequencer_abi"] == "oe-k2460-seq-v2"
    assert SequencerProfile.from_settings(settings).load_line == 3
    del settings["load_line"]
    assert SequencerProfile.from_settings(settings).load_line == 0


# Compiler: trigger waits


def test_each_waited_step_raises_ready_then_waits(limits):
    p = compile_program(beamtime_cycle(), limits)
    plan = p.steps[1]
    first = plan.start_block
    assert p.blocks[first - 1].kind == K.DIGIO and p.blocks[first - 1].args == (READY, READY)
    assert plan.wait_block == first + 1 and p.blocks[plan.wait_block - 1].kind == K.WAIT_START
    # The marker block of the waited step takes READY low again.
    assert step_marker(p, 1) == (MARKER | LOAD, MARKER | LOAD | READY)
    assert [s.wait_block for s in p.steps if s.wait_block] == [plan.wait_block]
    # Every repetition runs through the wait: the repeat counter jumps back to it.
    counter = next(
        b
        for b in p.blocks
        if b.kind == K.COUNTER and int(b.args[1]) == first and int(b.args[0]) == 40
    )
    assert counter is not None
    # Entry from outside the repeat resets the counter, then waits too.
    reset = p.blocks[first - 2]
    assert reset.kind == K.RESET_COUNTER


def test_wait_costs_two_blocks_and_the_beamtime_cycle_fits(limits):
    for load_s, current in ((120.0, 0.001), (30.0, -0.004), (7.5, 0.005)):
        plain = compile_program(beamtime_cycle(load_s, current, wait=False), limits)
        assert len(plain.blocks) == 63  # the B5 pulse rows use the whole budget
        same = beamtime_cycle(load_s, current, fast_pre_rest=True)
        waited = compile_program(same, limits, SequencerProfile(max_blocks=255))
        assert len(waited.blocks) == len(plain.blocks) + 2
        for external in (False, True):
            gated = compile_program(
                beamtime_cycle(load_s, current), limits, external_start=external
            )
            assert len(gated.blocks) == 59 + 2 * external


def test_external_start_and_cycle_waits_use_different_blocks(limits):
    p = compile_program(beamtime_cycle(), limits, external_start=True)
    assert p.blocks[1].kind == K.WAIT_START  # block 2: the run's START
    assert p.steps[1].wait_block > 2


# Replay


def test_step_start_after_a_wait_is_one_interval_before_its_first_sample(limits):
    sequence = Sequence(
        (
            rest_step(0.3, Sampling(0.1)),
            Step(M.CURRENT, 0.001, 0.2, Sampling(0.1), wait_trigger=True),
            rest_step(0.2, Sampling(0.1)),
        )
    )
    replay = Replayer(compile_program(sequence, limits))
    # Rest samples at 0.1..0.3 s, then a 10 s wait, then the pulse and rest.
    times = np.array([0.1, 0.2, 0.3, 10.4, 10.5, 10.6, 10.7])
    n = len(times)
    _, events = replay.feed(
        times, np.zeros(n), np.r_[0, 0, 0, 0.001, 0.001, 0, 0], np.zeros(n), np.zeros(n)
    )
    starts = [(e[0], e[1]) for e in events if e[3] == "step_start"]
    assert starts[0] == (0.0, 0)
    assert starts[1][1] == 1 and starts[1][0] == pytest.approx(10.3)
    assert starts[2] == (10.5, 2)  # no wait: the previous sample, as before
