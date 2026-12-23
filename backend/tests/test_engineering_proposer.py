"""Offline provider/transport fixtures; these do not qualify live AI accuracy."""
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

from backend.tests.test_engineering_contracts import data, review_for


def response(**updates):
    result = dict(schema_version='engineering_proposal_v1', state='proposed', fields=data()['content'],
                  questions=[], unsupported_features=[], contradictions=[])
    result.update(updates)
    return json.dumps(result)


class FixtureProvider:
    available = True
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []
    def settings(self):
        from engineering.proposer import ProviderSettings
        return ProviderSettings(provider='fixture', sdk_version='offline-v1', model='fixture-model',
                                temperature=0.0, max_tokens=4096)
    async def generate(self, prompt, schema, settings):
        from engineering.proposer import ProviderReply
        self.calls.append((prompt, schema, settings))
        output = self.outputs.pop(0)
        if isinstance(output, BaseException): raise output
        return ProviderReply(text=output, prompt_tokens=10, output_tokens=20)


def setup(provider, **kwargs):
    from engineering.briefs import BriefService, MemoryBriefRepository
    from engineering.proposer import BriefProposer, MemoryProposalLedger
    service = BriefService(MemoryBriefRepository())
    initial = service.create({})
    ledger = MemoryProposalLedger()
    proposer = BriefProposer(service, provider=provider, ledger=ledger, **kwargs)
    return service, initial.draft, proposer, ledger


def propose(proposer, draft):
    return asyncio.run(proposer.propose(draft.draft_id, expected_revision=draft.revision,
                                       prompt='Reference fixture prompt; all output fields still require review'))


def test_valid_proposal_is_reviewable_data_and_needs_exact_acknowledgement():
    from engineering.contracts import REVIEW_FIELDS
    provider = FixtureProvider([response()])
    service, draft, proposer, ledger = setup(provider)
    result = propose(proposer, draft)
    assert result.state == 'proposed' and result.prepared.draft.revision == 2
    proposed = result.prepared.draft
    assert proposed.provenance.input_mode == 'ai'
    assert {o.field for o in proposed.provenance.field_origins} == set(REVIEW_FIELDS)
    assert all(o.origin == 'ai_proposed' for o in proposed.provenance.field_origins)
    brief = service.finalize(review_for(proposed))
    from engineering.cantilever import CantileverAdapter
    assert len(CantileverAdapter().candidates(brief)) == 3
    assert len(provider.calls) == 1
    audit = ledger.read(draft.draft_id, 1)
    assert audit.calls == 1 and audit.prompt_tokens == 10 and audit.output_tokens == 20
    assert audit.request_sha256 == hashlib.sha256(b'Reference fixture prompt; all output fields still require review').hexdigest()
    assert all(audit.request_sha256 in origin.reference for origin in proposed.provenance.field_origins)
    assert 'Reference fixture prompt' not in audit.model_dump_json()


@pytest.mark.parametrize('kind', ['ambiguous', 'contradictory', 'unsupported', 'partial'])
def test_incomplete_or_unsupported_proposals_cannot_finalize(kind):
    fields = data()['content']
    values = {}
    if kind == 'ambiguous': values = dict(state='clarification_required', questions=['Specify force in N; kg is mass'])
    if kind == 'contradictory': values = dict(contradictions=['Two different lengths were requested'])
    if kind == 'unsupported': values = dict(state='unsupported', unsupported_features=['holes'])
    if kind == 'partial': del fields['requirements']['material']['reference']
    provider = FixtureProvider([response(fields=fields, **values)])
    service, draft, proposer, _ = setup(provider)
    result = propose(proposer, draft)
    assert result.state != 'proposed'
    assert result.prepared.draft.clarifications
    assert service.export(draft.draft_id)['issues']
    if result.prepared.draft.content is not None:
        with pytest.raises(ValueError): service.finalize(review_for(result.prepared.draft))


@pytest.mark.parametrize('bad', ['not JSON', '{"script":"import os"}', '[]'])
def test_one_repair_only_for_malformed_response(bad):
    provider = FixtureProvider([bad, response()])
    _, draft, proposer, ledger = setup(provider)
    assert propose(proposer, draft).state == 'proposed'
    assert len(provider.calls) == 2 and ledger.read(draft.draft_id, 1).calls == 2
    assert bad not in provider.calls[1][0]  # never echo unbounded/raw model output
    from engineering.briefs import RevisionConflict
    with pytest.raises(RevisionConflict): propose(proposer, draft)
    assert len(provider.calls) == 2


def test_repeated_malformed_response_is_visible_and_form_still_works():
    provider = FixtureProvider(['bad', 'bad', response()])
    service, draft, proposer, ledger = setup(provider)
    result = propose(proposer, draft)
    assert result.state == 'unavailable' and len(provider.calls) == 2
    assert service.read(draft.draft_id).draft.revision == 1
    edited = service.edit(draft.draft_id, expected_revision=1, payload=data()['content'])
    assert service.finalize(review_for(edited.draft))


@pytest.mark.parametrize('kind', ['missing_credentials', 'provider_error', 'oversized'])
def test_provider_failure_and_response_budget_leave_form_available(kind):
    provider = FixtureProvider([RuntimeError('private provider exception') if kind == 'provider_error' else 'x'*16385])
    if kind == 'missing_credentials': provider.available = False
    service, draft, proposer, _ = setup(provider)
    result = propose(proposer, draft)
    assert result.state == 'unavailable'
    assert 'private provider exception' not in str(result)
    assert len(provider.calls) == (0 if kind == 'missing_credentials' else 1)
    prepared = service.edit(draft.draft_id, expected_revision=1, payload=data()['content'])
    assert service.finalize(review_for(prepared.draft))


def test_prompt_budget_checked_before_provider_and_no_clipping():
    provider = FixtureProvider([response()])
    _, draft, proposer, _ = setup(provider)
    with pytest.raises(ValueError):
        asyncio.run(proposer.propose(draft.draft_id, expected_revision=1, prompt='x'*8001))
    assert provider.calls == []


@pytest.mark.parametrize('mode', ['timeout', 'hook', 'task'])
def test_deadline_and_cancellation_await_provider_cleanup(mode):
    cleaned = []
    class Waiting(FixtureProvider):
        async def generate(self, *args):
            self.calls.append(args)
            try: await asyncio.sleep(30)
            finally: cleaned.append(True)
    provider = Waiting([])
    service, draft, proposer, ledger = setup(provider, call_seconds=0.1 if mode == 'timeout' else 45)
    async def run():
        event = asyncio.Event()
        task = asyncio.create_task(proposer.propose(draft.draft_id, expected_revision=1, prompt='fixture', cancelled=event.is_set))
        await asyncio.sleep(0.05)
        if mode == 'hook': event.set()
        if mode == 'task': task.cancel()
        if mode == 'task':
            with pytest.raises(asyncio.CancelledError): await task
        else:
            result = await task
            assert result.state == ('cancelled' if mode == 'hook' else 'unavailable')
    asyncio.run(run())
    assert cleaned == [True] and len(provider.calls) == 1
    assert service.read(draft.draft_id).draft.revision == 1
    assert ledger.read(draft.draft_id, 1).calls == 1


def test_finalized_revision_cannot_start_proposal_and_execution_has_no_provider(monkeypatch):
    provider = FixtureProvider([response()])
    service, draft, proposer, _ = setup(provider)
    prepared = service.edit(draft.draft_id, expected_revision=1, payload=data()['content'])
    brief = service.finalize(review_for(prepared.draft))
    from engineering.briefs import RevisionConflict
    with pytest.raises(RevisionConflict): propose(proposer, prepared.draft)
    assert provider.calls == []
    from engineering.search import search
    result = asyncio.run(search(brief, cancelled=lambda: True))
    assert result.state == 'cancelled' and provider.calls == []


SESSION = 'a' * 43
MODEL = 'fixture-model'


class FakeChatGPT:
    """Offline stand-in for the ChatGPT connection. Records whose account, which model and what was asked."""
    def __init__(self, monkeypatch, behaviour=None):
        from engineering import proposer as module
        self.requests, self.events = [], []
        self.behaviour = behaviour or self.reply
        fake = self
        monkeypatch.setenv('MIRUM_CHATGPT_URL', 'http://chatgpt.invalid:8765')
        monkeypatch.setenv('MIRUM_ACCESS_TOKEN', 'local')

        class Model:
            def __init__(self, selection, system_instruction):
                self.selection, self.system_instruction = selection, system_instruction
            async def generate_content_async(self, prompt, *, generation_config=None):
                fake.requests.append(dict(selection=self.selection, instructions=self.system_instruction,
                                          prompt=prompt, config=generation_config))
                fake.events.append('called')
                try: return await fake.behaviour()
                finally: fake.events.append('finished')
        monkeypatch.setattr(module, 'generation_model',
                            lambda selection, *, system_instruction: Model(selection, system_instruction))

    async def reply(self, text=None):
        from types import SimpleNamespace
        return SimpleNamespace(text=response() if text is None else text)


def signed_in(call, model=MODEL, session=SESSION):
    """Run ``call`` as the request of a person signed in with ChatGPT."""
    from generation_provider import ChatGPTSelection, use_selection
    with use_selection(ChatGPTSelection(model=model, session=session)):
        return call()


def generate(provider):
    from engineering.proposer import provider_schema
    return asyncio.run(provider.generate('fixture', provider_schema(), provider.settings()))


def test_request_carries_the_account_model_and_schema_and_nothing_else(monkeypatch):
    from engineering.proposer import ChatGPTProposalProvider, INSTRUCTIONS, plain_schema, provider_schema
    fake = FakeChatGPT(monkeypatch)
    assert signed_in(lambda: generate(ChatGPTProposalProvider())).text == response()
    (request,) = fake.requests
    assert (request['selection'].model, request['selection'].session) == (MODEL, SESSION)
    assert request['prompt'] == 'fixture' and request['instructions'] == INSTRUCTIONS
    assert request['config'] == {'response_schema': plain_schema(provider_schema())}


def test_schema_is_written_in_ordinary_json_schema_words():
    from engineering.proposer import plain_schema, provider_schema
    schema = plain_schema(provider_schema())
    assert schema['type'] == 'object' and schema['properties']['state']['type'] == 'string'
    mode = schema['properties']['fields']['properties']['mode']
    assert mode == {'type': ['string', 'null'], 'enum': ['fixed_design', 'bounded_thickness', None]}
    assert 'type_' not in json.dumps(schema) and 'nullable' not in json.dumps(schema)


def test_settings_record_the_person_s_model_and_no_unused_setting():
    from engineering.proposer import ChatGPTProposalProvider
    recorded = signed_in(lambda: ChatGPTProposalProvider().settings(), model='another-model')
    assert recorded.model_dump() == dict(provider='chatgpt', sdk_version='mirum-chatgpt-connection/1', model='another-model',
                                         temperature=None, max_tokens=None, thinking_level=None)


def test_audits_of_the_removed_provider_can_still_be_read():
    from engineering.proposer import ProviderSettings
    old = dict(provider='gemini', sdk_version='google-genai/2.8.0', model='gemini-4-hydrogen', temperature=0.4,
               max_tokens=4096, thinking_level='low')
    assert ProviderSettings.model_validate_json(json.dumps(old)).model_dump() == old


def test_without_a_sign_in_there_is_no_call_and_the_reason_is_shown(monkeypatch):
    from engineering.proposer import ChatGPTProposalProvider
    fake = FakeChatGPT(monkeypatch)
    _, draft, proposer, ledger = setup(ChatGPTProposalProvider())
    result = propose(proposer, draft)
    assert result.state == 'unavailable' and fake.requests == []
    with pytest.raises(KeyError): ledger.read(draft.draft_id, 1)


def test_available_means_the_connection_service_is_configured(monkeypatch):
    from engineering.proposer import ChatGPTProposalProvider
    monkeypatch.delenv('MIRUM_CHATGPT_URL', raising=False)
    monkeypatch.setenv('MIRUM_ACCESS_TOKEN', 'local')
    assert ChatGPTProposalProvider().available is False
    monkeypatch.setenv('MIRUM_CHATGPT_URL', 'http://chatgpt:8765')
    assert ChatGPTProposalProvider().available is True


def test_a_model_changed_during_the_request_is_refused(monkeypatch):
    from engineering.proposer import ChatGPTProposalProvider, provider_schema
    fake = FakeChatGPT(monkeypatch)
    provider = ChatGPTProposalProvider()
    first = signed_in(provider.settings)
    with pytest.raises(RuntimeError, match='model changed'):
        signed_in(lambda: asyncio.run(provider.generate('fixture', provider_schema(), first)), model='other')
    assert fake.requests == []


def test_two_people_at_once_each_use_their_own_account(monkeypatch):
    from engineering.proposer import ChatGPTProposalProvider, provider_schema
    from generation_provider import ChatGPTSelection, use_selection
    async def slow():
        await asyncio.sleep(0.01)
        return await fake.reply()
    fake = FakeChatGPT(monkeypatch, behaviour=slow)
    provider = ChatGPTProposalProvider()  # one provider object serves every request
    async def request(name):
        with use_selection(ChatGPTSelection(model='model-' + name, session=name * 43)):
            chosen = provider.settings()
            await asyncio.sleep(0)
            await provider.generate(name, provider_schema(), chosen)
    async def run(): await asyncio.gather(*(request(name) for name in 'abcd'))
    asyncio.run(run())
    assert sorted((r['prompt'], r['selection'].model, r['selection'].session) for r in fake.requests) == [
        (name, 'model-' + name, name * 43) for name in 'abcd']


def test_hung_call_is_cancelled_at_the_deadline(monkeypatch):
    from engineering import proposer as module
    async def hang(): await asyncio.sleep(3600)
    fake = FakeChatGPT(monkeypatch, behaviour=hang)
    monkeypatch.setattr(module, 'CALL_SECONDS', 0.05)
    started = time.monotonic()
    with pytest.raises(asyncio.TimeoutError):
        signed_in(lambda: generate(module.ChatGPTProposalProvider()))
    assert time.monotonic() - started < 5
    assert fake.events == ['called', 'finished']


def test_deadline_constant_is_45_seconds():
    from engineering import proposer as module
    assert module.CALL_SECONDS == 45


def test_outer_cancellation_reaches_the_call(monkeypatch):
    from engineering import proposer as module
    async def hang(): await asyncio.sleep(3600)
    fake = FakeChatGPT(monkeypatch, behaviour=hang)
    provider = module.ChatGPTProposalProvider()
    async def run():
        task = asyncio.ensure_future(provider.generate('fixture', module.provider_schema(), provider.settings()))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    signed_in(lambda: asyncio.run(run()))
    assert fake.events == ['called', 'finished']


def test_invalid_reply_triggers_exactly_one_repair_and_records_the_failure(monkeypatch):
    from engineering.proposer import ChatGPTProposalProvider, REPAIR_PROMPT
    replies = ['{"state": "bogus"}', response()]
    fake = FakeChatGPT(monkeypatch)
    async def behaviour(): return await fake.reply(text=replies.pop(0))
    fake.behaviour = behaviour
    _, draft, proposer, ledger = setup(ChatGPTProposalProvider())
    assert signed_in(lambda: propose(proposer, draft)).state == 'proposed'
    assert len(fake.requests) == 2
    assert REPAIR_PROMPT not in fake.requests[0]['prompt'] and fake.requests[1]['prompt'].endswith(REPAIR_PROMPT)
    audit = ledger.read(draft.draft_id, 1)
    assert audit.calls == 2 and len(audit.validation_failures) == 1 and audit.validation_failures[0].attempt == 1
    assert audit.settings.model == MODEL


def test_a_second_invalid_reply_makes_no_third_call(monkeypatch):
    from engineering.proposer import ChatGPTProposalProvider
    fake = FakeChatGPT(monkeypatch)
    async def behaviour(): return await fake.reply(text='not json')
    fake.behaviour = behaviour
    _, draft, proposer, ledger = setup(ChatGPTProposalProvider())
    assert signed_in(lambda: propose(proposer, draft)).state == 'unavailable'
    assert len(fake.requests) == 2 and len(ledger.read(draft.draft_id, 1).validation_failures) == 2


def test_the_session_is_in_no_result_audit_or_log(monkeypatch, caplog):
    from engineering.proposer import ChatGPTProposalProvider
    from generation_provider import ChatGPTSelection
    session = 'secret-session-' + 'x' * 28
    async def leak(): raise RuntimeError('request failed with session ' + session)
    FakeChatGPT(monkeypatch, behaviour=leak)
    _, draft, proposer, ledger = setup(ChatGPTProposalProvider())
    with caplog.at_level('DEBUG'):
        result = signed_in(lambda: propose(proposer, draft), session=session)
    assert result.state == 'unavailable'
    rendered = result.model_dump_json() + ledger.read(draft.draft_id, 1).model_dump_json() + caplog.text
    assert session not in rendered + repr(ChatGPTSelection(model=MODEL, session=session))


@pytest.mark.parametrize('code', ['usage_limit', 'session_expired', 'stream_incomplete', 'response_refused'])
def test_a_connection_failure_shows_its_fixed_sentence_without_a_repair(monkeypatch, code):
    from engineering.proposer import ChatGPTProposalProvider
    from generation_provider import ChatGPTGenerationError
    async def fail(): raise ChatGPTGenerationError(code)
    fake = FakeChatGPT(monkeypatch, behaviour=fail)
    _, draft, proposer, ledger = setup(ChatGPTProposalProvider())
    result = signed_in(lambda: propose(proposer, draft))
    assert result.state == 'unavailable' and result.reasons == (str(ChatGPTGenerationError(code)),)
    assert len(fake.requests) == 1 and ledger.read(draft.draft_id, 1).calls == 1


def test_versioned_corpus_has_ten_complete_ten_ambiguous_ten_unsupported():
    from engineering.contracts import BriefContent
    corpus = json.loads((Path(__file__).with_name('fixtures')/'engineering'/'ai-corpus-v1.json').read_text())
    assert corpus['version'] == 'engineering_ai_corpus_v1'
    cases = corpus['cases']
    assert len({c['id'] for c in cases}) == len(cases) == 30
    assert {k: sum(c['kind'] == k for c in cases) for k in ('complete', 'ambiguous', 'unsupported')} == {
        'complete': 10, 'ambiguous': 10, 'unsupported': 10}
    for case in cases:
        if case['kind'] == 'complete': BriefContent.model_validate_json(json.dumps(case['expected_content']))


CORPUS_PATH = Path(__file__).with_name('fixtures')/'engineering'/'ai-corpus-v1.json'


@pytest.mark.parametrize('case', json.loads(CORPUS_PATH.read_text())['cases'], ids=lambda c: c['id'])
def test_corpus_oracle_fixtures_use_common_validation_without_execution(case):
    provider = FixtureProvider([json.dumps(case['fixture_response'])])
    service, draft, proposer, _ = setup(provider)
    result = asyncio.run(proposer.propose(draft.draft_id, expected_revision=1, prompt=case['prompt']))
    assert result.state == case['expected_state']
    assert len(provider.calls) == 1
    if result.state == 'proposed':
        from engineering.contracts import BriefContent
        assert result.prepared.draft.content == BriefContent.model_validate_json(json.dumps(case['expected_content']))
    else:
        assert result.prepared.draft.clarifications


def test_provider_configuration_failure_has_safe_visible_outcome():
    class Broken(FixtureProvider):
        def settings(self): raise RuntimeError('private configuration exception')
    service, draft, proposer, _ = setup(Broken([]))
    result = propose(proposer, draft)
    assert result.state == 'unavailable' and 'private configuration exception' not in str(result)
    assert service.edit(draft.draft_id, expected_revision=1, payload=data()['content'])


def test_shared_ledger_prevents_concurrent_duplicate_calls():
    from engineering.proposer import BriefProposer
    from engineering.briefs import RevisionConflict
    entered = asyncio.Event()
    release = asyncio.Event()
    class Waiting(FixtureProvider):
        async def generate(self, *args):
            entered.set()
            await release.wait()
            return await super().generate(*args)
    provider = Waiting([response()])
    service, draft, first, ledger = setup(provider)
    second = BriefProposer(service, provider=provider, ledger=ledger)
    async def run():
        task = asyncio.create_task(first.propose(draft.draft_id, expected_revision=1, prompt='fixture'))
        await entered.wait()
        with pytest.raises(RevisionConflict):
            await second.propose(draft.draft_id, expected_revision=1, prompt='fixture')
        release.set()
        assert (await task).state == 'proposed'
    asyncio.run(run())
    assert len(provider.calls) == 1 and ledger.read(draft.draft_id, 1).calls == 1


def test_edit_during_provider_call_cannot_overwrite_the_new_revision():
    from engineering.briefs import RevisionConflict
    class Editing(FixtureProvider):
        async def generate(self, *args):
            service.edit(draft.draft_id, expected_revision=1, payload=data()['content'])
            return await super().generate(*args)
    provider = Editing([response()])
    service, draft, proposer, ledger = setup(provider)
    with pytest.raises(RevisionConflict): propose(proposer, draft)
    assert service.read(draft.draft_id).draft.revision == 2
    assert ledger.read(draft.draft_id, 1).status == 'conflict'


def test_finalized_ai_and_form_semantics_match_and_native_execution_never_calls_ai():
    from engineering.briefs import BriefService, MemoryBriefRepository
    from engineering.search import search
    provider = FixtureProvider([response()])
    service, draft, proposer, _ = setup(provider)
    proposed = propose(proposer, draft).prepared.draft
    ai_brief = service.finalize(review_for(proposed))
    typed = BriefService(MemoryBriefRepository())
    form_draft = typed.create(data()['content']).draft
    form_brief = typed.finalize(review_for(form_draft))
    assert ai_brief.brief_sha256 == form_brief.brief_sha256
    assert ai_brief.fixed_requirements_sha256 == form_brief.fixed_requirements_sha256
    result = asyncio.run(search(ai_brief))
    assert result.state == 'selected' and result.selected['candidate'].specification.height_mm == 15
    assert len(provider.calls) == 1


def test_finalization_during_settings_wins_before_any_provider_call():
    from engineering.briefs import RevisionConflict
    class Finalizing(FixtureProvider):
        def settings(self):
            service.finalize(review_for(prepared.draft))
            return super().settings()
    provider = Finalizing([response()])
    service, _, proposer, _ = setup(provider)
    prepared = service.create(data()['content'])
    with pytest.raises(RevisionConflict): propose(proposer, prepared.draft)
    assert provider.calls == []


def test_active_proposal_reservation_blocks_finalization_until_cleanup():
    from engineering.briefs import RevisionConflict
    class Finalizing(FixtureProvider):
        async def generate(self, *args):
            with pytest.raises(RevisionConflict): service.finalize(review_for(prepared.draft))
            return await super().generate(*args)
    provider = Finalizing(['bad', response()])
    service, _, proposer, _ = setup(provider)
    prepared = service.create(data()['content'])
    result = propose(proposer, prepared.draft)
    assert result.state == 'proposed' and len(provider.calls) == 2
    assert service.finalize(review_for(result.prepared.draft))


def test_newer_form_revision_finalization_prevents_repair_of_old_revision():
    from engineering.briefs import RevisionConflict
    class Editing(FixtureProvider):
        async def generate(self, *args):
            edited = service.edit(draft.draft_id, expected_revision=1, payload=data()['content'])
            service.finalize(review_for(edited.draft))
            return await super().generate(*args)
    provider = Editing(['bad', response()])
    service, draft, proposer, _ = setup(provider)
    with pytest.raises(RevisionConflict): propose(proposer, draft)
    assert len(provider.calls) == 1


def test_proposal_schema_and_typed_service_import_without_provider_or_native():
    code = '''
import sys
from engineering.proposer import ProposalResponse, provider_schema
ProposalResponse.model_json_schema()
provider_schema()
assert not any(n in sys.modules for n in ['agents', 'google.generativeai', 'google.ai.generativelanguage_v1beta', 'google.genai', 'grpc', 'cadquery', 'OCP', 'numpy'])
'''
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('seconds', [46, 0, -1, True, float('nan'), float('inf')])
def test_call_deadline_cannot_be_disabled_or_increased(seconds):
    with pytest.raises(ValueError): setup(FixtureProvider([]), call_seconds=seconds)


def test_failed_validation_is_kept_in_the_audit_ledger_only(caplog):
    raw_bad = '{"schema_version": "engineering_proposal_v1", "state": "bogus-secret-marker"}'
    provider = FixtureProvider([raw_bad, 'not json at all'])
    _, draft, proposer, ledger = setup(provider)
    with caplog.at_level('DEBUG'):
        result = propose(proposer, draft)
    assert result.state == 'unavailable'
    # never returned to the client-facing result, never logged
    assert 'bogus-secret-marker' not in result.model_dump_json()
    assert 'bogus-secret-marker' not in caplog.text and 'not json at all' not in caplog.text
    audit = ledger.read(draft.draft_id, draft.revision)
    first, second = audit.validation_failures
    assert (first.attempt, second.attempt) == (1, 2)
    assert first.raw_reply == raw_bad and not first.raw_truncated
    pairs = {(e.location, e.type) for e in first.errors}
    assert ('state', 'literal_error') in pairs
    assert ('fields', 'missing') in pairs
    assert all('bogus-secret-marker' not in e.location + e.type for e in first.errors)
    assert [(e.location, e.type) for e in second.errors] == [('line 1 column 1', 'json_invalid')]
    assert second.raw_reply == 'not json at all' and not second.raw_truncated


def test_audited_raw_reply_is_bounded():
    from engineering.proposer import validation_failure
    failure = validation_failure(1, ValueError('x'), 'y' * 30000)
    assert len(failure.raw_reply) == 16384 and failure.raw_truncated


def test_valid_reply_records_no_validation_failure():
    _, draft, proposer, ledger = setup(FixtureProvider([response()]))
    assert propose(proposer, draft).state == 'proposed'
    assert ledger.read(draft.draft_id, draft.revision).validation_failures == ()


def test_flag_off_builds_no_provider_and_reads_no_setting(monkeypatch):
    from engineering import proposer as module
    from engineering.briefs import BriefService, MemoryBriefRepository
    reads = []
    class Watching(dict):
        def get(self, key, *args): reads.append(key); return super().get(key, *args)
        def __getitem__(self, key): reads.append(key); return super().__getitem__(key)
        def __contains__(self, key): reads.append(key); return super().__contains__(key)
    import os
    monkeypatch.setattr(os, 'environ', Watching({'MIRUM_CHATGPT_URL': 'must-not-be-read'}))
    built = []
    monkeypatch.setattr(module.ChatGPTProposalProvider, '__init__', lambda self: built.append(1))
    service = BriefService(MemoryBriefRepository())
    assert module.make_proposer(service, ledger=module.MemoryProposalLedger(), enabled=False,
                                provider_factory=lambda: built.append(2)) is None
    assert built == [] and reads == []
    on = module.make_proposer(service, ledger=module.MemoryProposalLedger(), enabled=True)
    assert on is not None and built == [1]


@pytest.mark.parametrize('make,expected', [
    (lambda e: e('usage_limit'), dict(exception='ChatGPTGenerationError', code='usage_limit')),
    (lambda e: e('session_expired'), dict(exception='ChatGPTGenerationError', code='session_expired', credential_rejected=True)),
    (lambda e: e('access_denied'), dict(exception='ChatGPTGenerationError', code='access_denied', credential_rejected=True)),
    (lambda e: e('model_unavailable'), dict(exception='ChatGPTGenerationError', code='model_unavailable', model_unavailable=True)),
    (lambda e: RuntimeError('[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed'),
     dict(exception='RuntimeError', code=None, tls_certificate_failure=True)),
])
def test_observed_provider_classifies_failures_safely(monkeypatch, make, expected):
    from generation_provider import ChatGPTGenerationError
    from scripts.checked_engineering_live_eval import ObservedProvider
    async def failing(): raise make(ChatGPTGenerationError)
    FakeChatGPT(monkeypatch, behaviour=failing)
    monkeypatch.setenv('MIRUM_CHATGPT_SESSION', SESSION)
    monkeypatch.setenv('MIRUM_CHATGPT_MODEL', MODEL)
    provider = ObservedProvider()
    with pytest.raises(Exception): generate(provider)
    (entry,) = provider.failures
    flags = dict(tls_certificate_failure=False, credential_rejected=False, model_unavailable=False,
                 schema_rejected=False, incomplete_response=False, provider_error_masked=False)
    assert entry == {**flags, **expected}
    assert SESSION not in json.dumps(entry)


def test_the_evaluation_makes_no_call_without_the_runner_s_own_sign_in(monkeypatch):
    from scripts.checked_engineering_live_eval import ObservedProvider
    monkeypatch.setenv('MIRUM_CHATGPT_URL', 'http://chatgpt:8765')
    monkeypatch.setenv('MIRUM_ACCESS_TOKEN', 'local')
    monkeypatch.delenv('MIRUM_CHATGPT_SESSION', raising=False)
    monkeypatch.setenv('MIRUM_CHATGPT_MODEL', MODEL)
    assert ObservedProvider().available is False
    monkeypatch.setenv('MIRUM_CHATGPT_SESSION', SESSION)
    assert ObservedProvider().available is True and ObservedProvider().settings().model == MODEL


SERVER_CONSTANTS = ('schema_version', 'capability', 'required_checks')


def test_provider_schema_never_asks_the_model_for_server_constants():
    """B13 2026-11-17: the live model returned replies whose fields.capability failed
    the exact registry validator twice. Capability identity, brief schema version and
    required checks are server constants, so the model is never asked for them."""
    from engineering.proposer import provider_schema
    fields = provider_schema()['properties']['fields']
    for name in SERVER_CONSTANTS:
        assert name not in fields['properties']
        assert name not in fields.get('required', [])


@pytest.mark.parametrize('echo', ['omitted', 'guessed'])
def test_server_constants_are_filled_by_the_server_not_the_reply(echo):
    from engineering.proposer import _parse, ProposalFields
    reply = _valid_reply()
    if echo == 'omitted':
        for name in SERVER_CONSTANTS: reply['fields'].pop(name, None)
    else:
        reply['fields']['capability'] = {'id': 'cantilever_beam', 'version': '1', 'numerical_policy_version': 'v1',
                                         'resource_policy_version': 'v1'}
        reply['fields']['required_checks'] = ['looks_fine']
        reply['fields']['schema_version'] = 'engineering_brief_v9'
    parsed = _parse(json.dumps(reply))
    defaults = ProposalFields()
    assert parsed.fields.capability == defaults.capability
    assert parsed.fields.required_checks == defaults.required_checks
    assert parsed.fields.schema_version == defaults.schema_version


def test_user_requirements_stay_strict_after_constants_are_server_filled():
    from engineering.proposer import _parse
    reply = _valid_reply()
    reply['fields']['requirements']['length_mm'] = -1
    with pytest.raises(Exception):
        _parse(json.dumps(reply))
    reply = _valid_reply()
    reply['fields']['requirements']['surprise'] = 1
    with pytest.raises(Exception):
        _parse(json.dumps(reply))


def _valid_reply():
    from engineering.proposer import ProposalFields
    return {'schema_version': 'engineering_proposal_v1', 'state': 'clarification_required',
            'fields': json.loads(ProposalFields().model_dump_json()),
            'questions': ['What tip force?'], 'unsupported_features': [], 'contradictions': []}
