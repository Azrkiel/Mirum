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
