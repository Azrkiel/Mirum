"""J1: the seeded intent corpus is frozen. Any edit to a case, the manifest or the digest fails here."""
import hashlib
import json
from pathlib import Path

CORPUS = Path(__file__).with_name('fixtures') / 'intent_corpus'
FROZEN_SHA256 = 'a5f647312a4f21fda0d22e768731776f0ec33af4cd3df36f92ec766c6f67cd69'
CLASSES = dict(wrong_length=15, missing_hole=15, open_shell=12, unit_slip_25_4=9, unit_slip_1000=9, control=20)


def test_corpus_digest_is_pinned():
    manifest = (CORPUS / 'MANIFEST.sha256').read_bytes()
    assert hashlib.sha256(manifest).hexdigest() == FROZEN_SHA256
    assert (CORPUS / 'CORPUS.sha256').read_text(encoding='utf-8').strip() == FROZEN_SHA256


def test_every_file_matches_the_manifest_and_nothing_is_added():
    listed = {}
    for line in (CORPUS / 'MANIFEST.sha256').read_text(encoding='utf-8').splitlines():
        digest, name = line.split('  ', 1)
        listed[name] = digest
    present = {p.relative_to(CORPUS).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in (CORPUS / 'cases').rglob('*') if p.is_file()}
    assert present == listed


def test_class_counts_and_records_are_reviewed():
    from verification.requirements_record import RequirementsRecord
    counts = {}
    for case in sorted((CORPUS / 'cases').iterdir()):
        meta = json.loads((case / 'case.json').read_text(encoding='utf-8'))
        counts[meta['cls']] = counts.get(meta['cls'], 0) + 1
        record = RequirementsRecord.model_validate_json((case / 'record.json').read_text(encoding='utf-8'))
        assert record.reviewed and record.dimensions and not record.unmeasurable, case.name
    assert counts == CLASSES and sum(v for k, v in counts.items() if k != 'control') >= 60
