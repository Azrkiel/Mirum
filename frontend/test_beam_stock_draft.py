import pytest
from beam_stock_draft import draft


def test_thicker_proposal_labels_increase():
    import beam_stock_draft as stock
    assert hasattr(stock, 'volume_label')
    proposal = stock.rank_stock([dict(value=8, unit='mm')], requirements_sha256='a'*64,
                                accepted_thickness_mm=7.25).proposal
    assert 'increase' in stock.volume_label(proposal, 7.25)
    assert '10.345%' in stock.volume_label(proposal, 7.25)


def rank(text, **changes):
    selection = dict(fixed_requirements_sha256='a'*64, revision_id='r', selected_mm=6,
                     permitted=dict(kind='range', low_mm=6, high_mm=8))
    attempt = dict(audited=True, state='withheld', verdict='fail', revision_id='r', selected_mm=6)
    return draft(text, selection, {**attempt, **changes}, 8)


def test_review_source():
    import beam_stock_draft as stock
    from pathlib import Path
    original = (Path(__file__).resolve().parents[1] / 'backend/engineering/fixtures/wide_beam/beam.mir').read_text()
    source = stock.review_source(rank('8,7.250,7.25'))
    assert source == original.replace('  thickness = 8 mm;', '  thickness = 7.25 mm;\n  stock_mm = "7.25,8";\n  objective = "minimum_nominal_volume_among_audited_passes";')
    assert 'stock_mm = "8";' in stock.review_source(rank('8'))
    with pytest.raises(ValueError):
        stock.review_source(rank('6,6.25'))


def test_proposed_stock_change():
    first = rank('8, 7.25, 7.250, 6')
    assert len(first.options) == 3 and first.options[0].tested == 'fail'
    assert first.proposal.volume_saving_mm3 == 1500 and first.proposal.basis == 'estimate'
    revised = rank('8')
    assert revised.proposal.volume_saving_mm3 == 0
    assert revised.proposal.proposal_id != first.proposal.proposal_id
    assert rank('6, 6.25').proposal is None


@pytest.mark.parametrize('value', ['', 'nan', '-8', '8.000001', '7,', '7.1234567', '5.9', '7e0', '7, '*16+'8'])
def test_reject_entire_invalid_list(value):
    with pytest.raises(ValueError):
        rank(value)


@pytest.mark.parametrize('change', [dict(audited=1), dict(state='published'), dict(verdict='pass'),
                                    dict(selected_mm=7), dict(revision_id='other')])
def test_draft_requires_matching_failure(change):
    with pytest.raises(ValueError):
        rank('7.25, 8', **change)
