"""R16 page regressions: wording tied to the reviewed case, and tested sizes listed in every draft state."""
from hashlib import sha256
import json
from pathlib import Path

import pytest
import beam_stock_draft as stock
from beam_preview import preview
from wide_beam_workspace import DEPTH_RANGE_MM, LENGTH_MM, WIDTH_MM
from test_beam_download import records
from test_beam_r15 import UI, _evidence, _program

CASE = json.loads((Path(__file__).parents[1] / 'backend/cad_evaluations/wide-beam-v1.json').read_text(encoding='utf-8'))


def _page():
    history, evidence, _ = records()
    selection = evidence['wide_beam']['selection']
    selection['permitted'] = dict(kind='range', low_mm=6., high_mm=8.)
    selection.pop('sha256')
    selection['sha256'] = sha256(json.dumps(selection, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return ' '.join(preview(history, history['head_revision_id'], evidence, selection['case_sha256']))


def test_page_wording_matches_the_reviewed_case():
    text, material, load = _page(), CASE['material'], CASE['load']
    assert material['model'] == 'synthetic_homogeneous_linear_elastic'
    assert 'Synthetic homogeneous linear elasticity' in text
    assert f"E = {material['youngs_modulus_mpa']:,} MPa" in text and f"= {material['poisson_ratio']:.2f}" in text
    assert load['resultant_n'][:2] == [0, 0] and f"+Z traction \u00b7 {load['resultant_n'][2]} N" in text
    assert load['distribution'] == 'full_face_uniform_traction' and 'over the full +X face' in text
    assert CASE['support']['constraints'] == ['ux', 'uy', 'uz'] and 'all translations fixed' in text
    assert (CASE['support']['region'], CASE['support']['normal'], CASE['support']['coverage']) == (
        'clamp', [-1, 0, 0], 'full_face') and 'Full -X clamp' in text
    assert (LENGTH_MM, WIDTH_MM, list(DEPTH_RANGE_MM)) == (
        CASE['geometry']['length_mm'], CASE['geometry']['width_mm'], CASE['geometry']['depth_range_mm'])
    assert CASE['geometry']['frame'] == 'right_handed_positive_xyz_lower_corner'
    assert 'right-handed XYZ, lower corner at the origin' in text
    assert f"limit {CASE['measurement']['limit_mm']:.3f} mm" in text
    assert CASE['measurement']['contact'] == 'inconclusive' and 'touches or crosses the limit is inconclusive' in text


def test_page_states_the_allowance_rule():
    text = _page().lower()
    # The page words this exact rule. A changed rule must fail here until the page is reworded.
    assert CASE['measurement']['allowance'] == (
        'maximum_of_floor_twice_each_last_mesh_change_and_finest_solver_difference')
    assert f"{CASE['measurement']['minimum_allowance_mm']:.3f} mm" in text
    assert ('the largest of 0.001 mm, twice each last mesh change, and the difference between the two finest '
            'solver results') in text


@pytest.mark.parametrize('typed', ['7.25, 8', '6.25, 6.5', '', 'abc'])
def test_every_draft_state_lists_the_sizes_already_tested(typed):
    current = _evidence('2', 6, 'fail')
    history, evidence = _program(_evidence('1', 8, 'pass', state='published'), current)
    beam, ui = current['wide_beam'], UI(typed)
    stock.show_draft(ui, beam['selection'], beam['attempts'][-1], 8, 'h' * 32,
                     stock.outcomes(history, evidence, beam['selection']))
    assert ui.said.count('Tested so far: 6 mm fail, 8 mm pass.') == 1


def test_a_verdict_replaces_an_earlier_result_without_one():
    attempt = _evidence('2', 6, 'fail')['wide_beam']['attempts'][-1]
    size = dict(value=6, unit='mm')
    assert stock.with_current(attempt, [(size, 'timeout')]) == [(size, 'fail')]
    assert stock.with_current(attempt, [(size, 'pass')]) == [(size, 'pass')]


def test_an_attempt_that_says_nothing_is_not_listed():
    attempt = dict(_evidence('2', 6, None, state='cancelled', audited=False)['wide_beam']['attempts'][-1])
    assert stock.with_current(attempt, []) == []


def test_current_result_is_listed_when_the_caller_passes_none():
    current = _evidence('2', 6, 'fail')
    beam, ui = current['wide_beam'], UI('')
    stock.show_draft(ui, beam['selection'], beam['attempts'][-1], 8, 'h' * 32)
    assert 'Tested so far: 6 mm fail.' in ui.said
