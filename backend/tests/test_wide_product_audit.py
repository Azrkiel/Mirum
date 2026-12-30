"""Product re-audit must use a cancellable native process, not the ASGI interpreter."""
import asyncio
import pytest
from engineering.program import wide_beam_product as product


def test_audit_cancellation_reaps_its_own_task(tmp_path, monkeypatch):
    grader = product.ProductGrader()
    aid = '1' * 32
    output = tmp_path / aid / 'lease' / 'score'
    output.mkdir(parents=True)
    observed = []
    async def blocked(ctx, stage, args, *, seconds):
        observed.append((stage, seconds))
        grader.cancel(aid)
        await asyncio.sleep(0)
        pytest.fail('cancel was not delivered')
    monkeypatch.setattr(product.native, '_stage', blocked)
    with pytest.raises(RuntimeError, match='cancelled'):
        grader.verify(output.parent/'candidate-input.step', output/'receipt.json', output)
    assert observed == [('verify', product.native.PROFILE.verify_seconds)]
    grader.release(aid)
    assert not grader._owned and not grader._cancelled
