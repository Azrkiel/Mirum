import asyncio
import json
from unittest.mock import Mock

import pytest


def exercise(events):
    from cad_evaluations.study_stream import bind_stream
    async def stream():
        for event in events:
            yield 'data: ' + json.dumps(event) + '\n\n'
    async def run():
        return [v async for v in bind_stream(stream(), 'slot-token', ledger)]
    ledger = Mock()
    result = asyncio.run(run())
    return ledger, result


DONE = dict(step='complete', status='done', run_id='a'*32, downloads={'step': True}, geometry_certificate={'passed': True, 'artifacts': {'step_sha256': 'b'*64}})


def test_completion_is_observed_before_delivery():
    ledger, result = exercise([DONE])
    ledger.observe.assert_called_once_with('slot-token', 'a'*32, 'b'*64)
    ledger.fail.assert_not_called()
    assert json.loads(result[-1][6:]) == DONE


@pytest.mark.parametrize('events', [[], [DONE, DONE], [dict(DONE, downloads={})], [dict(step='complete', status='error')], [dict(step='planner',status='error'), DONE]])
def test_ambiguous_or_failed_stream_is_never_delivered(events):
    ledger, result = exercise(events)
    ledger.observe.assert_not_called()
    ledger.fail.assert_called_once()
    assert all(json.loads(v[6:]).get('run_id') is None for v in result)


class Tracked:
    def __init__(self, frames, delay=0):
        self.frames, self.delay, self.closed = list(frames), delay, False
    def __aiter__(self): return self
    async def __anext__(self):
        if self.delay: await asyncio.sleep(self.delay)
        if not self.frames: raise StopAsyncIteration
        return self.frames.pop(0)
    async def aclose(self): self.closed = True


def drive(stream, ledger, **kwargs):
    from cad_evaluations.study_stream import bind_stream
    async def run():
        return [v async for v in bind_stream(stream, 'slot-token', ledger, **kwargs)]
    return asyncio.run(run())


def test_budget_preserves_producer_task_and_context_across_frames():
    from contextvars import ContextVar
    identity = ContextVar('identity', default=None)

    async def pipeline():
        owner = asyncio.current_task()
        identity.set('study')
        yield 'data: {"step":"planner","status":"running"}\n\n'
        assert asyncio.current_task() is owner and identity.get() == 'study'
        yield 'data: ' + json.dumps(DONE) + '\n\n'

    ledger = Mock()
    drive(pipeline(), ledger, budget_s=5)
    ledger.observe.assert_called_once_with('slot-token', 'a'*32, 'b'*64)


def test_budget_overrun_is_recorded_as_budget_limit_and_stream_closed():
    ledger = Mock(); stream = Tracked(['data: ' + json.dumps(DONE) + '\n\n'], delay=0.5)
    result = drive(stream, ledger, budget_s=0.05)
    ledger.observe.assert_not_called()
    ledger.fail.assert_called_once_with('slot-token', 'budget_limit')
    assert json.loads(result[-1][6:])['status'] == 'error' and stream.closed


def test_raising_source_ends_with_error_frame_and_generation_failure():
    ledger = Mock()
    closed = []

    async def source():
        try:
            yield 'data: {"step":"planner","status":"running"}\n\n'
            raise RuntimeError('pipeline crashed')
        finally:
            closed.append(True)

    result = drive(source(), ledger, budget_s=60)
    ledger.fail.assert_called_once_with('slot-token', 'generation_failed')
    ledger.observe.assert_not_called()
    assert closed == [True]
    assert json.loads(result[-1][6:])['status'] == 'error'


@pytest.mark.parametrize('frame', [
    'data: []\n\n', 'data: "x"\n\n', 'data: {bad\n\n', 'data: null\n\n',
    'data: ' + json.dumps(dict(DONE, geometry_certificate='x')) + '\n\n',
    'data: ' + json.dumps(dict(DONE, downloads=[1])) + '\n\n',
    'data: ' + json.dumps(dict(DONE, geometry_certificate={'passed': True, 'artifacts': [1]})) + '\n\n',
])
def test_malformed_frame_ends_with_error_frame_not_truncation(frame):
    ledger = Mock(); stream = Tracked([frame])
    result = drive(stream, ledger, budget_s=60)
    ledger.observe.assert_not_called()
    ledger.fail.assert_called_once_with('slot-token', 'generation_failed')
    assert stream.closed
    assert json.loads(result[-1][6:])['status'] == 'error'


@pytest.mark.parametrize('frames, budget, reason', [
    (['data: {"step":"planner","status":"error"}\n\n'], 60, 'generation_failed'),
    ([], 60, 'generation_failed'),
])
def test_failure_receipt_is_committed_before_the_terminal_frame(frames, budget, reason):
    """A client that reacts to the error frame must find the server's reason already recorded."""
    from cad_evaluations.study_stream import bind_stream
    ledger = Mock()
    seen = []

    async def run():
        async for frame in bind_stream(Tracked(frames), 'slot-token', ledger, budget_s=budget):
            if json.loads(frame[6:])['status'] == 'error':
                seen.append(ledger.fail.call_args)
    asyncio.run(run())
    from unittest.mock import call
    assert seen and all(c == call('slot-token', reason) for c in seen)
    ledger.fail.assert_called_once()


def test_budget_receipt_is_committed_before_the_budget_frame():
    from cad_evaluations.study_stream import bind_stream
    ledger = Mock(); stream = Tracked(['data: ' + json.dumps(DONE) + '\n\n'], delay=0.5)
    seen = []

    async def run():
        async for frame in bind_stream(stream, 'slot-token', ledger, budget_s=0.05):
            seen.append((json.loads(frame[6:])['message'], ledger.fail.call_args, stream.closed))
    asyncio.run(run())
    from unittest.mock import call
    assert seen == [('Study generation budget exceeded.', call('slot-token', 'budget_limit'), True)]
    ledger.fail.assert_called_once()


def test_disconnect_drains_source_and_records_failure_under_repeated_cancellation():
    import anyio
    from cad_evaluations.study_stream import bind_stream
    ledger = Mock()
    closed = []

    async def source():
        try:
            yield 'data: {"step":"planner","status":"running"}\n\n'
            await asyncio.sleep(10)
        finally:
            await asyncio.sleep(0)
            closed.append(True)

    async def run():
        with anyio.CancelScope() as scope:
            async for _ in bind_stream(source(), 'slot-token', ledger, budget_s=60):
                scope.cancel()

    asyncio.run(run())
    assert closed == [True]
    # Once dispatched, the client controls disconnect timing, so a disconnect must not move the
    # slot out of the model-attributable outcomes: it is recorded as a generation failure.
    ledger.fail.assert_called_once_with('slot-token', 'generation_failed')
    ledger.observe.assert_not_called()


def test_closing_the_response_mid_stream_is_a_generation_failure():
    from cad_evaluations.study_stream import bind_stream
    ledger = Mock(); stream = Tracked(['data: {"step":"planner","status":"running"}\n\n',
                                       'data: ' + json.dumps(DONE) + '\n\n'])

    async def run():
        gen = bind_stream(stream, 'slot-token', ledger, budget_s=60)
        await gen.__anext__()
        await gen.aclose()
    asyncio.run(run())
    assert stream.closed
    ledger.fail.assert_called_once_with('slot-token', 'generation_failed')
    ledger.observe.assert_not_called()


def test_closing_the_response_after_the_budget_is_a_budget_limit():
    from cad_evaluations.study_stream import bind_stream
    ledger = Mock(); stream = Tracked(['data: {"step":"planner","status":"running"}\n\n',
                                       'data: ' + json.dumps(DONE) + '\n\n'])

    async def run():
        gen = bind_stream(stream, 'slot-token', ledger, budget_s=0.05)
        await gen.__anext__()
        await asyncio.sleep(0.1)
        await gen.aclose()
    asyncio.run(run())
    assert stream.closed
    ledger.fail.assert_called_once_with('slot-token', 'budget_limit')
    ledger.observe.assert_not_called()


@pytest.mark.parametrize('error', [RuntimeError('ledger bug'), KeyError('x')])
def test_unexpected_receipt_error_still_closes_and_ends_with_error_frame(error):
    ledger = Mock(); ledger.fail.side_effect = error
    stream = Tracked(['data: {"step":"planner","status":"error"}\n\n'])
    result = drive(stream, ledger, budget_s=60)
    ledger.fail.assert_called_once_with('slot-token', 'generation_failed')
    assert stream.closed
    assert json.loads(result[-1][6:])['status'] == 'error'


def test_native_cancellation_during_the_receipt_still_commits_it_once():
    """Settlement is not marked done before the receipt lands; a cancelled consumer cannot skip it."""
    import threading
    from cad_evaluations.study_stream import bind_stream
    gate, calls = threading.Event(), []

    def fail(*args):
        gate.wait(5)
        calls.append(args)
    ledger = Mock(); ledger.fail.side_effect = fail
    stream = Tracked(['data: {"step":"planner","status":"error"}\n\n'])

    async def run():
        async def consume():
            return [f async for f in bind_stream(stream, 'slot-token', ledger, budget_s=60)]
        task = asyncio.ensure_future(consume())
        while not ledger.fail.called:
            await asyncio.sleep(0.01)
        for _ in range(3):
            task.cancel()
            await asyncio.sleep(0.02)
        gate.set()
        try:
            await task
        except asyncio.CancelledError:
            pass
        for _ in range(200):
            if calls: break
            await asyncio.sleep(0.01)
    asyncio.run(run())
    assert calls == [('slot-token', 'generation_failed')]
    ledger.fail.assert_called_once()
    assert stream.closed


@pytest.mark.parametrize('frame', [
    'data: {"step":"planner","status":"running","status":"error"}\n\n',
    'data: {"step":"planner","status":"running","x":NaN}\n\n',
    'data: {"step":"planner","status":"running","x":Infinity}\n\n',
])
def test_frames_are_parsed_strictly(frame):
    ledger = Mock(); stream = Tracked([frame, 'data: ' + json.dumps(DONE) + '\n\n'])
    result = drive(stream, ledger, budget_s=60)
    ledger.observe.assert_not_called()
    ledger.fail.assert_called_once_with('slot-token', 'generation_failed')
    assert json.loads(result[-1][6:])['status'] == 'error'


def test_ledger_rejection_is_an_error_frame_and_close_still_runs():
    ledger = Mock(); ledger.observe.side_effect = ValueError('slot state mismatch')
    ledger.fail.side_effect = ValueError('slot state mismatch')
    stream = Tracked(['data: ' + json.dumps(DONE) + '\n\n'])
    result = drive(stream, ledger, budget_s=60)
    ledger.fail.assert_called_once_with('slot-token', 'generation_failed')
    assert stream.closed
    assert all(json.loads(v[6:]).get('run_id') is None for v in result)
    assert json.loads(result[-1][6:])['status'] == 'error'
