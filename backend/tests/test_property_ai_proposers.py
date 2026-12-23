"""Property tests for the probabilistic generators: the AI proposers, driven by a fake provider.

The model is the random part, so these tests let Hypothesis play the model. Whatever the provider
returns (a well-formed reply with any values, a malformed one, or garbage), the proposer must:

- never raise, and always return one of the four documented states, conforming to the contract;
- only ever say ``proposed`` for a specification the capability itself accepts, with every
  AI-supplied value grounded in the user's prompt (no invented numbers);
- give the same answer for the same prompt and reply (it is a pure function of the two).

Offline, no network, no key; pure Python.
"""
from __future__ import annotations

import asyncio
import json

from hypothesis import given, settings, strategies as st
from tests.hypothesis_profiles import examples

from engineering import grounding, proposal_contract as pc
from engineering.capabilities import DRAGSTER, REGEN
from engineering.dragster_proposer import DIGIT_REASON, RulesProposer
from engineering.limits import AiCallBudget
from engineering.proposer import ProviderReply, ProviderSettings
from engineering.regen_proposer import FIELD_KINDS, AiProposer, RegenFields, _parse

EXAMPLES = examples(200)
PROPERTY = settings(max_examples=EXAMPLES)  # seed, deadline and database come from the profile
STATES = {'proposed', 'clarification_required', 'unsupported', 'unavailable'}


class FakeProvider:
    def __init__(self, replies):
        self.replies, self.calls, self.available = list(replies), 0, True

    def settings(self):
        return ProviderSettings(provider='fixture', sdk_version='fixture', model='fixture-model',
                                temperature=0, max_tokens=1024)

    async def generate(self, prompt, schema, settings):
        self.calls += 1
        return ProviderReply(text=self.replies.pop(0) if self.replies else '')


# --------------------------------------------------------------------------- strategies

INT_FIELDS = {'channel_count'}
FLOAT_FIELDS = [name for name in RegenFields.model_fields if name not in INT_FIELDS]
NICE = [0.4, 1.0, 1.2, 1.5, 2.0, 7.0, 8.0, 20.0, 25.0, 35.0, 36.0, 40.0, 45.0, 50.0, 80.0, 0.012]


def field_value(name):
    if name in INT_FIELDS:
        return st.one_of(st.integers(4, 64), st.integers(-5, 1000))
    return st.one_of(st.sampled_from(NICE),
                     st.floats(-10, 3000, allow_nan=False, allow_infinity=False).map(lambda v: round(v, 3)))


@st.composite
def regen_fields(draw):
    names = draw(st.sets(st.sampled_from(list(RegenFields.model_fields)), max_size=6))
    return {name: draw(field_value(name)) for name in names}


texts = st.text(st.characters(codec='utf-8', exclude_categories=('Cs',)), min_size=1, max_size=40)


@st.composite
def regen_replies(draw):
    body = dict(state=draw(st.sampled_from(['proposed', 'clarification_required', 'unsupported'])),
                out_of_family=draw(st.booleans()),
                preset=draw(st.sampled_from([None, 'small', 'reference'])),
                fields=draw(regen_fields()),
                questions=draw(st.lists(texts, max_size=2)),
                unsupported_features=draw(st.lists(texts, max_size=2)))
    # Most replies are clean "proposed" ones, so the grounding and validation paths get exercised.
    if draw(st.integers(0, 2)):
        body.update(state='proposed', out_of_family=False, questions=[], unsupported_features=[])
    return json.dumps(body)


garbage = st.one_of(
    st.text(max_size=60),                                                   # not JSON at all
    st.just('{"state": "proposed", "state": "proposed"}'),                  # duplicate keys
    st.just('{"state": "proposed", "out_of_family": false, "fields": {"chamber_radius_mm": NaN},'
            ' "questions": [], "unsupported_features": []}'),               # non-finite number
    st.dictionaries(st.text(max_size=8), st.integers(), max_size=3).map(json.dumps),  # wrong shape
)

STATED = ('Regeneratively cooled rocket thrust chamber with cooling channels:'
          ' chamber radius 36 mm, throat radius 20 mm, 30 channels.')


@st.composite
def prompt_for(draw, reply_text):
    """The base request plus, sometimes, some of the reply's values written out, so that some
    replies are grounded and some are not."""
    try:
        fields = json.loads(reply_text).get('fields') or {}
    except (ValueError, AttributeError):
        fields = {}
    stated = [f'{name.removesuffix("_mm").replace("_", " ")} {value:g}{" mm" if name.endswith("_mm") else ""}'
              for name, value in sorted(fields.items())
              if isinstance(value, (int, float)) and draw(st.booleans())]
    return (STATED + (' Also ' + ', '.join(stated) + '.' if stated else ''))[:2000]


def propose(prompt, replies):
    provider = FakeProvider(replies)
    budget = AiCallBudget(daily_calls=1000, concurrency=1)
    proposal = asyncio.run(AiProposer(budget, provider).propose(prompt))
    return proposal, provider


def essence(proposal):
    origins = tuple((o.field, o.origin, o.reference) for o in proposal.provenance.field_origins)
    return (proposal.state, json.dumps(proposal.payload, sort_keys=True), proposal.issues, proposal.reasons,
            proposal.reason_id, proposal.provenance.input_mode, origins)


# --------------------------------------------------------------------------- regen_chamber AI proposer

@PROPERTY
@given(data=st.data())
def test_regen_proposer_is_total_sound_and_grounded(data):
    reply = data.draw(regen_replies(), label='reply')
    prompt = data.draw(prompt_for(reply), label='prompt')
    proposal, provider = propose(prompt, [reply])
    pc.conform('regen_chamber', proposal)                    # never a non-conforming envelope
    assert proposal.state in STATES
    try:
        _parse(reply)
        parses = True
    except (ValueError, TypeError):                          # e.g. a blank feature name breaks the schema
        parses = False
    if parses:
        assert provider.calls <= 1                           # a parseable reply needs no repair call
    else:                                                    # the same bad reply twice: one repair, then give up
        assert provider.calls in (0, 2)
        assert provider.calls == 0 or proposal.reason_id == 'unavailable.nonconforming'
    if proposal.state != 'proposed':
        return
    spec = proposal.payload['specification']
    assert not proposal.issues and not proposal.reasons
    REGEN.parse_spec(spec)                                   # the capability accepts it ...
    assert not REGEN.refuse(spec)                            # ... and does not refuse it
    fields = {k: v for k, v in json.loads(reply)['fields'].items() if v is not None}
    ai_fields = [o.field.removeprefix('specification.') for o in proposal.provenance.field_origins
                 if o.origin == 'ai_proposed']
    assert set(ai_fields) <= set(fields)
    for name in ai_fields:                                   # every AI value is the reply's value ...
        assert spec[name] == fields[name]
    # ... and stated in the prompt: no value reaches a proposal unless the user wrote it.
    assert grounding.ungrounded_fields({k: fields[k] for k in ai_fields}, prompt, FIELD_KINDS) == ()


@PROPERTY
@given(first=garbage, second=garbage)
def test_regen_proposer_turns_two_malformed_replies_into_unavailable(first, second):
    proposal, provider = propose(STATED, [first, second])
    pc.conform('regen_chamber', proposal)
    assert proposal.state == 'unavailable' and proposal.reason_id == 'unavailable.nonconforming'
    assert provider.calls == 2                               # one call and exactly one repair
    assert 'specification' not in proposal.payload


@PROPERTY
@given(data=st.data())
def test_regen_proposer_recovers_on_the_repair_call(data):
    first = data.draw(garbage, label='first')
    reply = data.draw(regen_replies(), label='reply')
    prompt = data.draw(prompt_for(reply), label='prompt')
    repaired, provider = propose(prompt, [first, reply])
    assert provider.calls == 2
    direct, _ = propose(prompt, [reply])
    assert essence(repaired) == essence(direct)              # the repair call is a clean retry


@PROPERTY
@given(data=st.data())
def test_regen_proposer_is_a_function_of_prompt_and_reply(data):
    reply = data.draw(regen_replies(), label='reply')
    prompt = data.draw(prompt_for(reply), label='prompt')
    assert essence(propose(prompt, [reply])[0]) == essence(propose(prompt, [reply])[0])


# --------------------------------------------------------------------------- dragster rules proposer

prompts = st.text(st.characters(codec='utf-8', exclude_categories=('Cs',)), min_size=1, max_size=200) \
    .filter(lambda s: s.strip())
dragster_words = st.lists(st.sampled_from(['CO2', 'co2', 'dragster', 'car', 'wedge', 'teardrop', 'narrow waist',
                                           'smooth', 'low', 'with', 'a', '3', '45 mm', 'rocket', 'glider']),
                          min_size=1, max_size=8).map(' '.join)


@PROPERTY
@given(prompt=st.one_of(prompts, dragster_words))
def test_dragster_rules_proposer_is_total_deterministic_and_valid(prompt):
    payload, issues, provenance = RulesProposer().propose(prompt)
    again = RulesProposer().propose(prompt)
    assert (json.dumps(payload, sort_keys=True), issues) == (json.dumps(again[0], sort_keys=True), again[1])
    assert all(issue.state in ('unsupported', 'clarification_required') for issue in issues)
    if 'specification' in payload:
        DRAGSTER.parse_spec(payload['specification'])
        assert not DRAGSTER.refuse(payload['specification'])
        assert all(o.origin == 'policy' for o in provenance.field_origins)  # rules never claim AI values
        stated = any(c.isdigit() for c in prompt.lower().replace('co2', '').replace('co 2', ''))
        if stated:                                                       # a stated number always blocks
            assert any(issue.reason == DIGIT_REASON for issue in issues)


# --------------------------------------------------------------------------- the schema sent to the model

@PROPERTY
@given(st.recursive(
    st.fixed_dictionaries({'type_': st.sampled_from(['STRING', 'NUMBER'])}, optional={'nullable': st.just(True)}),
    lambda child: st.fixed_dictionaries({'type_': st.just('OBJECT'), 'properties': st.dictionaries(
        st.sampled_from(['type_', 'nullable', 'properties', 'enum', 'mode']), child, max_size=4)}), max_leaves=8))
def test_schema_translation_keeps_every_field_whatever_its_name(node):
    from engineering.proposer import plain_schema
    def same(old, new):
        kind = old['type_'].lower()
        assert new['type'] == ([kind, 'null'] if old.get('nullable') else kind)
        assert set(new) == set(old) - {'type_', 'nullable'} | {'type'}
        assert set(new.get('properties', {})) == set(old.get('properties', {}))
        for name, child in old.get('properties', {}).items(): same(child, new['properties'][name])
    same(node, plain_schema(node))
