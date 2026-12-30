"""Atomic exact-byte publication, validated downloads, retention and leases."""
import asyncio
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import zipfile
from typing import Literal
from pydantic import Field, model_validator

from .capabilities import CAPABILITY, GENERATOR_BASE_PAYLOADS, GENERATOR_DIAGNOSTIC_BASE, GENERATOR_PREFIX
from .contracts import (ArtifactIdentity, AttemptRecord, BundleIdentity, EngineeringBrief, GeneratorBriefContent,
                        Outcome, PrivateBuildBundleIdentity, ContractModel, Sha256, WideBeamBriefContent,
                        WIDE_BEAM_BUILD_PAYLOADS)
from .policy import assess
from .store import ArtifactExpired

FORMATS = {
    'zip': ('package.zip','application/zip'),
    'brief': ('brief.json','application/json'),
    'spec': ('selected_spec.json','application/json'),
    'source': ('model.py','text/plain'),
    'step': ('model.step','application/step'),
    'glb': ('preview.glb','model/gltf-binary'),
    'attempts': ('attempts.json','application/json'),
    'report': ('report.json','application/json'),
    'markdown': ('report.md','text/markdown'),
    'manifest': ('manifest.json','application/json'),
}
MIME = dict(FORMATS.values())
PAYLOADS = set(MIME)-{'package.zip','manifest.json'}   # the beam's eight; generators add their own below
# Registry generators publish their own bytes under flat ``generator-*`` names.
GENERATOR_FORMATS = {
    'generator-spec': ('generator-spec.json','application/json'),
    'generator-report': ('generator-report.json','application/json'),
    'generator-body-step': ('generator-body.step','application/step'),
    'generator-preview-glb': ('generator-preview.glb','model/gltf-binary'),
    'generator-cleaned-stl': ('generator-cleaned.stl','model/stl'),
    'generator-spec-canonical': ('generator-spec.canonical.json','application/json'),
    'generator-bundle-zip': ('generator-bundle.zip','application/zip'),
    'generator-result': ('generator-result.json','application/json'),
    'generator-bom': ('generator-bom.json','application/json'),
}
ALL_FORMATS = {**FORMATS, **GENERATOR_FORMATS}
MIME.update(dict(GENERATOR_FORMATS.values()))
METADATA_RESERVE = 1024**2


class ManifestPayload(ArtifactIdentity):
    mime_type: Literal['application/json','text/plain','application/step','model/gltf-binary','text/markdown',
                       'model/stl','application/zip']


class BundleManifest(ContractModel):
    schema_version: Literal['engineering_manifest_v1']
    job_id: str = Field(pattern='^[0-9a-f]{32}$',max_length=32)
    brief_sha256: Sha256
    selected_candidate_sha256: Sha256 | None
    kind: Literal['accepted','diagnostic','private_build']
    payloads: tuple[ManifestPayload,...] = Field(min_length=4,max_length=16)

    @model_validator(mode='after')
    def complete(self):
        paths={p.path for p in self.payloads}
        if self.kind == 'private_build':
            if (paths != WIDE_BEAM_BUILD_PAYLOADS or len(paths) != len(self.payloads)
                    or any(p.mime_type != MIME[p.path] for p in self.payloads)
                    or self.selected_candidate_sha256 is None):
                raise ValueError('Incomplete or incorrectly typed private build manifest')
            return self
        expected=PAYLOADS if self.kind=='accepted' else {'brief.json','attempts.json','report.json','report.md'}
        base=set(GENERATOR_BASE_PAYLOADS) if self.kind=='accepted' else set(GENERATOR_DIAGNOSTIC_BASE)
        generated=(base<=paths and len(paths)>len(base) and all(p.startswith(GENERATOR_PREFIX) for p in paths-base))
        if (len(self.payloads)!=len(paths) or not (paths==expected or generated)
                or any(p.mime_type!=MIME[p.path] for p in self.payloads)
                or (self.selected_candidate_sha256 is not None)!=(self.kind=='accepted')):
            raise ValueError('Incomplete or incorrectly typed manifest')
        return self


def run_budget(brief):
    """The run_bytes budget of the capability that owns ``brief`` (generators carry their own policy)."""
    content=brief.content
    return (content.descriptor if isinstance(content,GeneratorBriefContent) else CAPABILITY).resources.run_bytes


def budget_text(budget):
    return f'{budget/1024**2:g} MiB'


def md_cell(value):
    """One Markdown table cell: no pipe or line break can end or split the row."""
    return ' '.join(str(value).replace('|','\\|').split())


def encode(value):
    return (json.dumps(value,sort_keys=True,indent=2,allow_nan=False)+'\n').encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def _stream_digest(f,chunk=1024**2):
    """SHA-256 and length of a binary stream, read in bounded chunks."""
    h=hashlib.sha256(); size=0
    while block:=f.read(chunk):
        h.update(block); size+=len(block)
    return h.hexdigest(),size


@dataclass
class Download:
    file: object
    filename: str
    mime_type: str
    size: int
    sha256: str
    _release: object = None
    _closed: bool = False
    _guard: object = field(default_factory=threading.Lock, repr=False)

    def close(self):
        """Release the lease exactly once, even if called again or after a disconnect."""
        with self._guard:
            if self._closed: return
            self._closed=True
        try: self.file.close()
        finally:
            if self._release: self._release()


# E01 A1: native identities and the resource policy a generator evaluation recorded (regen today).
# Hashes and policy only: server paths and anything else in the evaluation's provenance stay out.
PACKAGE_PROVENANCE_KEYS=('runtime_so_sha256','builder_sha256','image_id','run_bytes','resource_policy_version')


def _generator_evaluation(e):
    entry=dict(candidate_sha256=e['candidate'].candidate_sha256,report_sha256=e['report_sha256'],generator_report=e['report'])
    provenance=e.get('provenance')
    if isinstance(provenance,dict):
        entry['native_provenance']={k:provenance.get(k) for k in PACKAGE_PROVENANCE_KEYS}
    return entry


class BundlePublisher:
    def __init__(self, store):
        self.store = store
        self.root, self.staging = store.root/'bundles', store.root/'staging'
        if any(p.is_symlink() or p.resolve().parent!=store.root for p in (self.root,self.staging)):
            raise ValueError('Engineering namespace must remain inside its owned volume')
        # Legacy sweeps may be configured, but may never own this namespace.
        from artifacts import _RUNS_DIR
        legacy = _RUNS_DIR.resolve()
        if legacy == store.root or legacy in store.root.parents or store.root in legacy.parents:
            raise ValueError('Engineering and legacy artifact roots must be separate')
        self.root.mkdir(exist_ok=True)
        self.staging.mkdir(exist_ok=True)
        self.leases = {}
        # Guards lease counts only. Lock order is store lock, then this one; release takes
        # only this one, so closing a download never waits on the store lock.
        self._lease_lock = threading.Lock()
        with store.transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS publications(job TEXT PRIMARY KEY, record TEXT NOT NULL, expires REAL NOT NULL)')
            # Backfill pre-B10 rows from their recorded times, never reset TTL on restart.
            for table,kind,field in [('drafts','draft','draft'),('briefs','brief','review')]:
                for row in db.execute(f'SELECT id,record FROM {table}').fetchall():
                    record=json.loads(row['record'])
                    if record.get('expired'): continue
                    from datetime import datetime
                    stamp=(record['draft']['provenance']['created_at'] if field=='draft' else record['review']['reviewed_at'])
                    db.execute('INSERT OR IGNORE INTO retention VALUES (?,?,?)',(kind,row['id'],datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp()))

    def directory(self, job_id):
        if type(job_id) is not str or re.fullmatch('[0-9a-f]{32}',job_id) is None:
            raise KeyError('Unknown engineering job')
        path = self.root/job_id
        if path.is_symlink() or path.resolve().parent != self.root.resolve():
            raise ValueError('Invalid engineering artifact directory')
        return path

    @staticmethod
    def _write(path, value):
        with path.open('xb') as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())

    @staticmethod
    def _sync_directory(path):
        fd=os.open(path,os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)

    def _publication(self, job_id):
        row=self.store.db.execute('SELECT record,expires FROM publications WHERE job=?',(job_id,)).fetchone()
        if row is None: raise KeyError(job_id)
        return json.loads(row['record']),row['expires']

    async def publish(self, job_id, brief, result):
        brief=EngineeringBrief.model_validate(brief.model_dump())
        selected=result.selected
        if result.state != 'selected' or not selected or not result.attempts:
            raise ValueError('Publication requires selected evidence')
        candidate=selected['candidate']
        if (candidate.brief_sha256 != brief.brief_sha256 or candidate.content != brief.content
                or result.attempts[-1].candidate != candidate
                or result.attempts[-1].checks != selected['checks']):
            raise ValueError('Selected evidence belongs to another reviewed revision')
        decision=assess(candidate,selected)
        if not decision.available or decision.outcome != Outcome.ACCEPTED:
            raise ValueError('Publication evidence is unavailable or rejected')
        # Reassess every retained attempt, preserving measured rejections.
        if len(result.evaluations) != len(result.attempts):
            raise ValueError('Attempt evidence is incomplete')
        for attempt,evaluation in zip(result.attempts,result.evaluations):
            check=assess(attempt.candidate,evaluation)
            if not check.available or check.outcome != attempt.outcome or check.checks != attempt.checks:
                raise ValueError('Attempt evidence changed')
        payload=self._reports(job_id,brief,result,'accepted')
        payload.update(selected['artifacts'])
        payload['selected_spec.json']=encode(candidate.content.specification if isinstance(candidate.content,GeneratorBriefContent)
                                             else candidate.specification.model_dump(mode='json'))
        publication=await self._publish(job_id,brief,result,payload,'accepted')
        return BundleIdentity.model_validate_json(json.dumps(publication['bundle']))

    async def publish_private_build(self, job_id, brief, build) -> PrivateBuildBundleIdentity:
        brief = EngineeringBrief.model_validate(brief.model_dump())
        attempt = AttemptRecord.model_validate(build.attempt)
        candidate = attempt.candidate
        if (not isinstance(brief.content, WideBeamBriefContent) or attempt.outcome != Outcome.GEOMETRY_BUILT
                or candidate.content != brief.content or candidate.brief_sha256 != brief.brief_sha256):
            raise ValueError('Private build belongs to another reviewed brief')
        step, = attempt.checks[0].artifacts
        if type(build.step) is not bytes or (step.sha256, step.bytes) != (digest(build.step), len(build.step)):
            raise ValueError('Private build STEP differs from the inspected STEP')
        report = dict(schema_version='wide_beam_private_build_report_v1', job_id=job_id, brief_id=brief.brief_id,
                      brief_sha256=brief.brief_sha256, fixed_requirements_sha256=brief.fixed_requirements_sha256,
                      candidate_sha256=candidate.candidate_sha256, capability=brief.content.capability.model_dump(mode='json'),
                      claim='private_build_only', outcome=attempt.outcome.value, scientific_outcome='not_evaluated',
                      geometry=attempt.checks[0].model_dump(mode='json'))
        payload = {'brief.json': encode(brief.model_dump(mode='json')),
                   'selected_spec.json': encode(candidate.content.specification.model_dump(mode='json')),
                   'model.step': build.step,
                   'attempts.json': encode([attempt.model_dump(mode='json')]),
                   'report.json': encode(report),
                   'report.md': b'# Private wide-beam geometry build\n\nOCCT geometry inspection passed.\n'
                                b'Engineering evaluation pending.\n'}
        publication = await self._publish(job_id, brief, build, payload, 'private_build')
        return PrivateBuildBundleIdentity.model_validate_json(json.dumps(publication['bundle']))

    def _generator_reports(self,job_id,brief,result,outcome):
        descriptor=brief.content.descriptor
        report=dict(schema_version='engineering_report_v1',job_id=job_id,brief_id=brief.brief_id,
            brief_sha256=brief.brief_sha256,fixed_requirements_sha256=brief.fixed_requirements_sha256,
            capability=brief.content.capability.model_dump(mode='json'),outcome=outcome,
            scope=descriptor.id,standards='not_evaluated',engineering_certified=False,
            reasons=list(result.reasons),
            evaluations=[_generator_evaluation(e) for e in result.evaluations])
        # Heading and outcome line come from the capability claim, not the job outcome alone.
        screening=descriptor.claim=='screening_only'
        checked=descriptor.claim=='checked_design'
        thermal=descriptor.claim=='thermal_benchmark'
        label="Screened" if screening else "Checked Design" if checked else "Thermal Benchmark" if thermal else "Geometry Checked"
        heading=f'# {label} {descriptor.label} result'
        outcome_line=outcome
        if outcome=='accepted':
            outcome_line=('screened; not accepted for manufacture; not engineering certified' if screening
                          else 'checked design: all checks passed; not engineering certified' if checked
                          else 'thermal benchmark checks passed' if thermal
                          else 'geometry checks passed')
        rows=[heading,'',f'Job: {job_id}',f'Brief: {brief.brief_sha256}',
            f'Outcome: {outcome_line}','',
            'Digital evidence from the capability verifier, not physical testing, manufacturing release or standards certification.',
            f'Selection: {descriptor.selection_rule}.','',
            '| Check | State | Reason |','|---|---|---|']
        for a in result.attempts:
            rows += [f'| {md_cell(c.check_id)} | {c.state.value} | {md_cell(c.reason or "Passed")} |' for c in a.checks]
        rows += ['',*(md_cell(r) for r in result.reasons)]
        return {'brief.json':encode(brief.model_dump(mode='json')),
            'attempts.json':encode([a.model_dump(mode='json') for a in result.attempts]),
            'report.json':encode(report),'report.md':('\n'.join(rows)+'\n').encode()}

    def _reports(self,job_id,brief,result,outcome):
        if isinstance(brief.content,GeneratorBriefContent):
            return self._generator_reports(job_id,brief,result,outcome)
        report=dict(schema_version='engineering_report_v1',job_id=job_id,brief_id=brief.brief_id,
            brief_sha256=brief.brief_sha256,fixed_requirements_sha256=brief.fixed_requirements_sha256,
            capability=brief.content.capability.model_dump(mode='json'),outcome=outcome,
            scope=CAPABILITY.geometry_scope,standards='not_evaluated',engineering_certified=False,
            reasons=list(result.reasons),
            evaluations=[dict(candidate_sha256=e['candidate'].candidate_sha256,
                              report_sha256=e['report_sha256'],native_report=e['report']) for e in result.evaluations])
        rows=['# Checked cantilever result', '',f'Job: {job_id}',f'Brief: {brief.brief_sha256}',
            f'Outcome: {outcome}', '',
            'Digital beam-model evidence, not physical testing, manufacturing release or standards certification.',
            'Ideal clamp at X=0; static +Z end force at X=L; homogeneous linear elasticity.',
            'Material source: '+brief.content.requirements.material.reference,
            'Selection: smallest passing thickness in the reviewed set.', '',
            '| Thickness (mm) | Outcome | Reasons |','|---|---|---|']
        rows += [f'| {a.candidate.specification.height_mm:g} | {a.outcome.value} | {"; ".join(a.failures) or "All mandatory digital checks passed"} |' for a in result.attempts]
        rows += ['',*result.reasons]
        return {'brief.json':encode(brief.model_dump(mode='json')),
            'attempts.json':encode([a.model_dump(mode='json') for a in result.attempts]),
            'report.json':encode(report),'report.md':('\n'.join(rows)+'\n').encode()}

    async def publish_diagnostics(self,job_id,brief,result):
        payload=self._reports(job_id,brief,result,'rejected' if result.state=='rejected' else 'not_evaluated')
        if isinstance(brief.content,GeneratorBriefContent) and result.evaluations:
            payload.update(result.evaluations[-1].get('diagnostics',{}))
        return await self._publish(job_id,brief,result,payload,'diagnostic')

    async def _publish(self,job_id,brief,result,payload,kind):
        directory=self.directory(job_id)
        if directory.exists(): raise ValueError('Immutable package already exists')
        required=PAYLOADS if kind=='accepted' else {'brief.json','attempts.json','report.json','report.md'}
        candidate_sha256 = result.selected['candidate'].candidate_sha256 if kind == 'accepted' else None
        if isinstance(brief.content, WideBeamBriefContent):
            if kind != 'private_build':
                raise ValueError('Wide-beam geometry requires private publication')
            required = WIDE_BEAM_BUILD_PAYLOADS
            candidate_sha256 = result.attempt.candidate.candidate_sha256
        elif kind == 'private_build':
            raise ValueError('Private build publication requires a wide-beam brief')
        if isinstance(brief.content,GeneratorBriefContent):
            descriptor=brief.content.descriptor
            if kind=='accepted': required=set(GENERATOR_BASE_PAYLOADS)|set(descriptor.payloads)
            else:
                extra={n for n in payload if n.startswith(GENERATOR_PREFIX)}
                if not extra<=set(descriptor.diagnostic_payloads): raise ValueError('Incomplete publication')
                required=set(GENERATOR_DIAGNOSTIC_BASE)|extra
        if set(payload) != required: raise ValueError('Incomplete publication')
        identities=[ArtifactIdentity(path=name,bytes=len(value),sha256=digest(value)) for name,value in sorted(payload.items())]
        manifest=dict(schema_version='engineering_manifest_v1',job_id=job_id,brief_sha256=brief.brief_sha256,
            selected_candidate_sha256=candidate_sha256,
            kind=kind,payloads=[dict(i.model_dump(),mime_type=MIME[i.path]) for i in identities])
        manifest_data=encode(BundleManifest.model_validate_json(json.dumps(manifest)).model_dump(mode='json'))
        files=dict(payload,**{'manifest.json':manifest_data})
        # Limit uncompressed bytes before creating the ZIP or writing anything.
        budget=run_budget(brief)
        if sum(map(len,files.values()))+METADATA_RESERVE > budget:
            raise ValueError(f'Engineering run exceeds {budget_text(budget)} budget')
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as z:
            for name,value in files.items(): z.writestr(name,value)
        files['package.zip']=archive.getvalue()
        stored=sum(map(len,files.values()))+METADATA_RESERVE
        if stored>budget: raise ValueError(f'Complete stored run exceeds {budget_text(budget)} budget')
        if shutil.disk_usage(self.store.root).free < budget:
            raise OSError('Engineering storage has insufficient free capacity')
        with self.store._lock:
            job=self.store.db.execute('SELECT record FROM jobs WHERE id=?',(job_id,)).fetchone()
            if job and len(job[0].encode())+len(payload['brief.json'])+16384+65536>METADATA_RESERVE:
                raise ValueError('Retained run metadata exceeds its reserved budget')
        publication=dict(kind=kind,payloads=[i.model_dump() for i in identities],manifest_sha256=digest(manifest_data),
            manifest_bytes=len(manifest_data),zip_sha256=digest(files['package.zip']),zip_bytes=len(files['package.zip']),stored_bytes=stored)
        if kind in ('accepted', 'private_build'):
            envelope_fields = {k: publication[k] for k in
                               ('manifest_sha256', 'manifest_bytes', 'zip_sha256', 'zip_bytes', 'stored_bytes')}
            envelope = (PrivateBuildBundleIdentity(kind=kind, payloads=tuple(identities), **envelope_fields)
                        if kind == 'private_build' else BundleIdentity(payloads=tuple(identities), **envelope_fields))
            publication['bundle'] = envelope.model_dump(mode='json')
        stage=self.staging/job_id
        stage.mkdir()
        try:
            for name,value in files.items():
                self._write(stage/name,value)
                await asyncio.sleep(0)
            self._sync_directory(stage)
            os.replace(stage,directory)
            self._sync_directory(self.root)
            with self.store.transaction() as db:
                db.execute('INSERT INTO publications VALUES (?,?,?)',
                    (job_id,json.dumps(publication),time.time()+CAPABILITY.resources.bundle_retention_seconds))
            # Drop the large in-memory copies before the full re-validation reads the files back.
            files=archive=manifest_data=None
            await asyncio.to_thread(self.validate,job_id,publication.get('bundle'))
            return publication
        except BaseException:
            if stage.exists(): shutil.rmtree(stage)
            if directory.exists(): shutil.rmtree(directory)
            with self.store.transaction() as db:
                db.execute('DELETE FROM publications WHERE job=?',(job_id,))
            raise

    def quick_check(self,job_id,envelope=None):
        """Cheap integrity gate for status/terminal paths: recorded publication row,
        envelope identity, exact file set, paths and recorded byte counts. Reads no
        file content; ``validate`` (publish time) and ``open_lease`` (download time)
        do the digest work."""
        with self.store._lock:
            publication,_=self._publication(job_id)
        if envelope is not None:
            expected=envelope.model_dump(mode='json') if isinstance(envelope,BundleIdentity) else envelope
            if publication.get('bundle') != expected: raise ValueError('Publication envelope changed')
        directory=self.directory(job_id)
        identities={p['path']:p for p in publication['payloads']}
        names=set(identities)|{'manifest.json','package.zip'}
        if set(p.name for p in directory.iterdir()) != names: raise ValueError('Incomplete package')
        for name in names:
            path=directory/name
            if name not in MIME or path.is_symlink() or path.resolve().parent != directory.resolve():
                raise ValueError('Invalid package path')
            expected=identities.get(name) or dict(bytes=publication['manifest_bytes' if name=='manifest.json' else 'zip_bytes'])
            if path.stat().st_size != expected['bytes']: raise ValueError('Package byte count changed')
        return publication

    def validate(self,job_id,envelope=None):
        """Full validation: every digest, the manifest and the archive. Run once at
        publish time and not under the store lock, so it never blocks other requests."""
        publication=self.quick_check(job_id,envelope)
        directory=self.directory(job_id)
        identities={p['path']:p for p in publication['payloads']}
        names=set(identities)|{'manifest.json','package.zip'}
        digests={}
        manifest_bytes=b''
        for name in names:
            expected=identities.get(name) or dict(sha256=publication['manifest_sha256' if name=='manifest.json' else 'zip_sha256'])
            if name=='manifest.json':
                manifest_bytes=(directory/name).read_bytes()      # small; parsed below
                actual=digest(manifest_bytes)
            else:
                with (directory/name).open('rb') as f: actual,_=_stream_digest(f)
            if actual != expected['sha256']: raise ValueError('Package fingerprint changed')
            digests[name]=actual
        manifest=BundleManifest.model_validate_json(manifest_bytes).model_dump(mode='json')
        if manifest['job_id']!=job_id or manifest['kind']!=publication['kind']:
            raise ValueError('Manifest revision changed')
        if ({p['path']:dict(path=p['path'],sha256=p['sha256'],bytes=p['bytes']) for p in manifest['payloads']} != identities
                or any(p['mime_type']!=MIME[p['path']] for p in manifest['payloads'])):
            raise ValueError('Manifest content mismatch')
        # Compare every archive member to its staged file by streamed SHA-256 (1 MiB chunks); the
        # ZIP reader checks each member's CRC at end of stream. No whole-file buffers are held.
        with zipfile.ZipFile(directory/'package.zip') as z:
            if set(z.namelist()) != names-{'package.zip'} or len(z.namelist()) != len(names)-1:
                raise ValueError('Archive layout mismatch')
            for info in z.infolist():
                with z.open(info) as member: actual,size=_stream_digest(member)
                staged_bytes=len(manifest_bytes) if info.filename=='manifest.json' else identities[info.filename]['bytes']
                if actual != digests[info.filename] or size != staged_bytes or info.file_size != staged_bytes:
                    raise ValueError('Archive content mismatch')

    def open_lease(self,job_id,format,*,envelope=None):
        """Open one served file under a lease. The store lock is held only for the cheap
        checks; the single integrity check (streamed digest of the exact file that will
        be served against its recorded digest) runs outside it. Blocking: call off the
        event loop. The caller must ``close()`` the returned Download (idempotent)."""
        if format not in ALL_FORMATS: raise KeyError(format)
        with self.store._lock:
            publication,expires=self._publication(job_id)
            if time.time()>=expires: raise ArtifactExpired('Engineering artifacts expired')
            if publication['kind'] == 'private_build':
                row = self.store.db.execute('SELECT record FROM jobs WHERE id=?', (job_id,)).fetchone()
                record = json.loads(row[0]) if row else {}
                if (not isinstance(envelope, PrivateBuildBundleIdentity) or record.get('lifecycle') != 'completed'
                        or record.get('outcome') != Outcome.GEOMETRY_BUILT or record.get('bundle') != publication['bundle']):
                    raise KeyError('Private build publication requires its committed envelope')
            elif envelope is None:
                row=self.store.db.execute('SELECT record FROM jobs WHERE id=?',(job_id,)).fetchone()
                if not row or json.loads(row[0])['lifecycle'] not in ('completed','unavailable','cancelled'):
                    raise KeyError('Publication is not committed')
            self.quick_check(job_id,envelope)
            name,mime=ALL_FORMATS[format]
            path=self.directory(job_id)/name
            if not path.is_file(): raise KeyError(format)
            file=path.open('rb')
            with self._lease_lock: self.leases[job_id]=self.leases.get(job_id,0)+1
        def release():
            with self._lease_lock: self.leases[job_id]=max(0,self.leases.get(job_id,0)-1)
        download=Download(file,name,mime,0,'',_release=release)
        try:
            identities={p['path']:p for p in publication['payloads']}
            recorded=(identities.get(name) or dict(sha256=publication['manifest_sha256' if name=='manifest.json' else 'zip_sha256']))['sha256']
            hasher=hashlib.sha256(); size=0
            for block in iter(lambda:file.read(1<<20),b''):
                hasher.update(block); size+=len(block)
            if hasher.hexdigest()!=recorded: raise ValueError('Package fingerprint changed')
            file.seek(0)
            download.size,download.sha256=size,recorded
            return download
        except BaseException:
            download.close()
            raise

    @contextmanager
    def lease(self,job_id,format,*,envelope=None):
        download=self.open_lease(job_id,format,envelope=envelope)
        try: yield download
        finally: download.close()

    def stored_bytes(self,job_id):
        with self.store._lock:
            try: return self._publication(job_id)[0]['stored_bytes']
            except KeyError: return 0

    def expires_at(self,job_id):
        with self.store._lock:
            return self._publication(job_id)[1]

    def discard(self,job_id):
        with self.store._lock:
            if self.leases.get(job_id): return
            for path in (self.directory(job_id),self.staging/job_id):
                if path.exists(): shutil.rmtree(path)
            with self.store.transaction() as db:
                db.execute('DELETE FROM publications WHERE job=?',(job_id,))
                row=db.execute('SELECT record FROM jobs WHERE id=?',(job_id,)).fetchone()
                if row and json.loads(row[0])['lifecycle'] in ('cancelled','unavailable'):
                    db.execute('UPDATE jobs SET reserved=0 WHERE id=?',(job_id,))

    def recover(self):
        with self.store._lock:
            for path in list(self.staging.iterdir()):
                if path.is_dir() and not path.is_symlink(): shutil.rmtree(path)
            for path in list(self.root.iterdir()):
                row=self.store.db.execute('SELECT record FROM jobs WHERE id=?',(path.name,)).fetchone()
                if not row or json.loads(row[0])['lifecycle'] not in ('completed','unavailable','cancelled'):
                    self.discard(path.name)
                elif json.loads(row[0]).get('outcome') not in (Outcome.ACCEPTED, Outcome.GEOMETRY_BUILT):
                    # Diagnostics may survive an uncommitted build or selection.
                    try: kind=self._publication(path.name)[0]['kind']
                    except KeyError: kind='accepted'
                    if kind in ('accepted', 'private_build'): self.discard(path.name)
        self.cleanup()

    def cleanup(self):
        from .jobs import compact_run
        now=time.time()
        with self.store.transaction() as db:
            rows=db.execute('SELECT p.* FROM publications p LEFT JOIN jobs j ON j.id=p.job WHERE p.expires<=? OR j.expires<=?',(now,now)).fetchall()
            for row in rows:
                job_id=row['job']
                if self.leases.get(job_id): continue
                path=self.directory(job_id)
                if path.exists(): shutil.rmtree(path)
                db.execute('UPDATE publications SET expires=MIN(expires,?) WHERE job=?',(now,job_id))
                db.execute('UPDATE jobs SET reserved=0 WHERE id=?',(job_id,))
            expired_jobs=db.execute('SELECT id,record,brief FROM jobs WHERE expires<=?',(now,)).fetchall()
            for job in expired_jobs:
                job_id=job['id']
                if self.leases.get(job_id): continue
                if not json.loads(job['record']).get('expired'):
                    db.execute('UPDATE jobs SET record=?,reserved=0 WHERE id=?',(json.dumps(compact_run(json.loads(job['record']))),job_id))
                    # Keep a known-ID tombstone; do not retain private brief input.
                    live=db.execute('SELECT 1 FROM jobs WHERE brief=? AND (expires>? OR reserved>0)',(job['brief'],now)).fetchone()
                    if not live:
                        briefrow=db.execute('SELECT draft,revision FROM briefs WHERE id=?',(job['brief'],)).fetchone()
                        db.execute('UPDATE briefs SET record=? WHERE id=?',('{"expired":true}',job['brief']))
                        if briefrow:
                            newer=db.execute('SELECT 1 FROM briefs b JOIN jobs j ON b.id=j.brief WHERE b.draft=? AND (j.expires>? OR j.reserved>0)',(briefrow[0],now)).fetchone()
                            current=db.execute('SELECT record FROM drafts WHERE id=?',(briefrow[0],)).fetchone()
                            latest=json.loads(current[0]) if current else {}
                            same_revision=latest.get('draft',{}).get('revision')==briefrow['revision']
                            if not newer and same_revision:
                                db.execute('UPDATE drafts SET record=? WHERE id=?',('{"expired":true}',briefrow[0]))
            # Seven days after admission, expire compact job/idempotency state.
            old=db.execute('SELECT id,record FROM jobs WHERE deadline<? AND reserved=0',
                           (now-CAPABILITY.resources.state_retention_seconds,)).fetchall()
            for row in old:
                if self.leases.get(row['id']): continue
                db.execute('DELETE FROM publications WHERE job=?',(row['id'],))
                db.execute('DELETE FROM jobs WHERE id=?',(row['id'],))
            for row in db.execute('SELECT * FROM retention WHERE created<=?',(now-CAPABILITY.resources.bundle_retention_seconds,)).fetchall():
                kind,key=row['kind'],row['id']
                if kind=='audit':
                    if row['created']<=now-CAPABILITY.resources.state_retention_seconds:
                        draft,revision=key.rsplit(':',1)
                        db.execute('DELETE FROM audits WHERE draft=? AND revision=?',(draft,int(revision)))
                        db.execute('DELETE FROM retention WHERE kind=? AND id=?',(kind,key))
                    continue
                if kind=='brief':
                    if db.execute('SELECT 1 FROM jobs WHERE brief=?',(key,)).fetchone(): continue
                    table='briefs'
                else:
                    if db.execute('SELECT 1 FROM proposals WHERE draft=?',(key,)).fetchone(): continue
                    if db.execute('SELECT 1 FROM briefs b JOIN jobs j ON b.id=j.brief WHERE b.draft=? AND (j.expires>? OR j.reserved>0)',(key,now)).fetchone(): continue
                    table='drafts'
                if row['created']<=now-CAPABILITY.resources.state_retention_seconds:
                    db.execute(f'DELETE FROM {table} WHERE id=?',(key,))
                    db.execute('DELETE FROM retention WHERE kind=? AND id=?',(kind,key))
                else:
                    db.execute(f'UPDATE {table} SET record=? WHERE id=? AND record!=?',('{"expired":true}',key,'{"expired":true}'))
