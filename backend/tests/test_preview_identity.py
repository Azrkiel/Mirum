"""A repeat with the same model and prompt must not inherit a preview."""
import ast
import hashlib
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from generation_plans import GenerationPlan, GenerationPlans, PlanBinding


class Refused(Exception):
    """Stands in for FastAPI's HTTPException."""
    def __init__(self, status_code, detail, headers=None):
        super().__init__(status_code, detail)


def test_repeat_has_its_own_preview():
    # Run the actual binding function without importing the provider stack.
    tree = ast.parse((Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf8'))
    found = [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name in ('_study_attempt', '_plan_binding')]
    assert len(found) == 2
    env = dict(re=re, hashlib=hashlib, PlanBinding=PlanBinding, HTTPException=Refused, GenerationSelection=object,
               FreeformRequest=object, BuildRequest=type('BuildRequest', (), {}), Request=object,
               SESSION_HEADER='X-Mirum-ChatGPT-Session')
    exec(compile(ast.Module(body=found, type_ignores=[]), 'main.py', 'exec'), env)
    def bind(attempt):
        headers = {} if attempt is None else {'X-Mirum-Study-Attempt': attempt}
        body = SimpleNamespace(references=[], answers=[], brief=lambda: 'same')
        selection = SimpleNamespace(session='S'*43, model='offline')
        return env['_plan_binding'](body, selection, env['_study_attempt'](body, SimpleNamespace(headers=headers)))
    plans = GenerationPlans()
    plan = GenerationPlan(None, SimpleNamespace(model_copy=lambda deep: 'fixture'))
    key = plans.store(bind('a'*32), plan, ttl=30)
    assert plans.lookup(key, bind('a'*32)).manifest == 'fixture'
    assert plans.lookup(key, bind('b'*32)) is None
    assert plans.lookup(key, bind(None)) is None
    with pytest.raises(Refused) as refused:
        bind('malformed')
    assert refused.value.args[0] == 400
    assert 'a'*32 not in repr(bind('a'*32))
