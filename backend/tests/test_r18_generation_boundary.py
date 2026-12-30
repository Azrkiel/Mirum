"""Study dispatch cannot consume an ordinary preview, attachments or unreviewed answers."""
from dataclasses import replace


def test_study_binding_keeps_reference_and_attempt_identities_separate():
    from generation_plans import PlanBinding
    ordinary = PlanBinding(b'session', 'selected', 'beam', (('item', 'context'),))
    attempt = replace(ordinary, study_attempt='1' * 32)
    assert ordinary != attempt != replace(attempt, study_attempt='2' * 32)
    assert attempt != replace(attempt, references=())


def test_study_attempt_cannot_inherit_an_attachment_or_answer():
    import pytest
    from types import SimpleNamespace
    from fastapi import HTTPException
    from main import _study_attempt
    request = SimpleNamespace(headers={'X-Mirum-Study-Attempt': 'd' * 32})
    for field in ('references', 'answers', 'confirmed_dimensions'):
        data = dict(references=[], answers=[], confirmed_dimensions=[])
        data[field] = ['extra']
        with pytest.raises(HTTPException) as exc:
            _study_attempt(SimpleNamespace(**data), request)
        assert exc.value.status_code == 409
