"""A repeat with the same model and prompt must not inherit a preview."""
import ast
import hashlib
import re
from pathlib import Path
from types import SimpleNamespace

from generation_plans import GenerationPlan, GenerationPlans, PlanBinding


def test_repeat_has_its_own_preview():
    # Run the actual binding function without importing the provider stack.
    tree = ast.parse((Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf8'))
    fn, = [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == '_plan_binding']
    env = dict(re=re, hashlib=hashlib, PlanBinding=PlanBinding, _session_token=lambda value: value,
               FreeformRequest=object, Request=object, Response=object,
               _CHATGPT_SESSION_HEADER='X-Mirum-ChatGPT-Session')
    exec(compile(ast.Module(body=[fn], type_ignores=[]), 'main.py', 'exec'), env)
    def bind(attempt):
        headers = {'X-Mirum-ChatGPT-Session': 'S'*43}
        if attempt is not None:
            headers['X-Mirum-Study-Attempt'] = attempt
        body = SimpleNamespace(provider='chatgpt', model='offline', prompt='same')
        return env['_plan_binding'](body, SimpleNamespace(headers=headers))
    plans = GenerationPlans()
    plan = GenerationPlan(None, SimpleNamespace(model_copy=lambda deep: 'fixture'))
    key = plans.store(bind('a'*32), plan, ttl=30)
    assert plans.lookup(key, bind('a'*32)).manifest == 'fixture'
    assert plans.lookup(key, bind('b'*32)) is None
    assert plans.lookup(key, bind(None)) is None
    assert bind('malformed') is None
    assert 'a'*32 not in repr(bind('a'*32))
