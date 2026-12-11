"""Parallel, checkpointed mechanical verification of immutable scientific papers."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor,as_completed
from collections import deque
from contextlib import contextmanager
import fcntl
import hashlib
import hmac
import json
import marshal
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

from validator.scientific_result_v1.source_tasks.store import canonical,sha


def workers():
    value=int(os.environ.get('CLAIMS_SCIENTIFIC_VERIFY_WORKERS','6'))
    if not 1<=value<=64:raise ValueError('Scientific verification workers must be between 1 and 64')
    return value


def parallel_map(function,items,*,limit=None,on_complete=None):
    values=list(items)
    if len(values)<2:
        result=[function(x)for x in values]
        for value in result:
            if on_complete:on_complete(value)
        return result
    with ThreadPoolExecutor(max_workers=min(limit or workers(),len(values)))as pool:
        pending={pool.submit(function,x):i for i,x in enumerate(values)};result=[None]*len(values);failure=None
        for future in as_completed(pending):
            try:value=future.result()
            except Exception as exc:
                if failure is None:failure=exc
                continue
            result[pending[future]]=value
            if on_complete:on_complete(value)
        if failure is not None:raise failure
        return result


def bounded_io(function,items):
    """Overlap API reads while retaining at most one window of large results."""
    limit=int(os.environ.get('CLAIMS_SCIENTIFIC_VERIFY_IO_WORKERS','12'))
    if not 1<=limit<=64:raise ValueError('Scientific verification I/O workers must be between 1 and 64')
    source=iter(items)
    with ThreadPoolExecutor(max_workers=limit)as pool:
        pending=deque()
        for _ in range(limit):
            try:pending.append(pool.submit(function,next(source)))
            except StopIteration:break
        while pending:
            value=pending.popleft().result()
            try:pending.append(pool.submit(function,next(source)))
            except StopIteration:pass
            yield value


def heads(store,keys):
    keys=list(dict.fromkeys(keys));logical=[k for k in keys if not k.startswith('paper:')]
    batch=getattr(store,'heads',None)
    out=batch(logical)if callable(batch)and logical else dict(zip(logical,parallel_map(store.head,logical)))
    papers=[k for k in keys if k.startswith('paper:')]
    out.update(zip(papers,parallel_map(store.head,papers)))
    return out


def code_identity(function):
    from validator.scientific_result_v1.source_tasks.identity import runtime_descriptor
    import importlib.metadata
    dependencies={}
    for package in ('pydantic','pydantic_core','jsonschema','jsonschema-specifications','referencing','rpds-py'):
        try:dependencies[package]=importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:dependencies[package]='not-installed'
    return sha(canonical({'runtime':runtime_descriptor(),'python':sys.version,'dependencies':dependencies,
        'callable':sha(marshal.dumps(function.__code__))}))


def _path(store,digest):
    local=getattr(store,'_local',store)
    directory=getattr(local,'directory',None)
    return Path(directory)/'blobs'/digest[:2]/digest if directory is not None else None


def _stat(path):
    if path is None:return None
    try:
        value=path.lstat()
    except FileNotFoundError:return None
    if not stat.S_ISREG(value.st_mode):return None
    return [value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns]


class TracedStore:
    """Read/hash once per replay, then check that every dependency stayed intact."""
    def __init__(self,store):
        self.store=store;self.dependencies={};self.mutable={};self.cache=OrderedDict();self.bytes=0
    def __getattr__(self,name):return getattr(self.store,name)
    def get_blob(self,digest):
        if digest in self.cache:
            self.cache.move_to_end(digest);return self.cache[digest]
        try:value=self.store.get_blob(digest)
        except Exception:
            self.dependencies[digest]=None;raise
        if sha(value)!=digest:
            self.dependencies[digest]=None;raise ValueError('Corrupt scientific verification dependency')
        self.dependencies[digest]=_stat(_path(self.store,digest))
        if len(value)<=8*1024*1024:
            self.cache[digest]=value;self.bytes+=len(value)
            while self.bytes>64*1024*1024:
                _,old=self.cache.popitem(last=False);self.bytes-=len(old)
        return value
    get_receipt=get_blob
    def heads(self,keys):return {key:self.head(key)for key in keys}
    def read(self,ref):
        value=self.get_blob(ref.sha256)
        if len(value)!=ref.byte_length:raise ValueError('Scientific verification dependency length changed')
        return value
    def load(self,ref,model):return model.model_validate_json(self.read(ref),strict=True)
    def head(self,key):
        value=self.store.head(key)
        if key in self.mutable and self.mutable[key]!=value:raise ValueError('Scientific head changed during verification')
        self.mutable[key]=value;return value
    def put(self,value):
        result=self.store.put(value);self.get_blob(result.sha256);return result
    def unchanged(self):
        return bool(self.dependencies) and all(value is not None and _stat(_path(self.store,k))==value for k,value in self.dependencies.items())
    def changed(self):
        return any(value is not None and _stat(_path(self.store,k))!=value for k,value in self.dependencies.items())


class VerificationCache:
    def __init__(self,store):
        self.store=store;self.directory=None
        root=getattr(store,'root',None)
        if root is None or _path(store,'0'*64)is None:return
        override=os.environ.get('CLAIMS_SCIENTIFIC_VERIFY_CACHE_ROOT')
        directory=(Path(override)/sha(str(Path(root).resolve()).encode()) if override else Path(root)/'verification-checkpoints-v1')
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        info=directory.lstat()
        if not stat.S_ISDIR(info.st_mode)or info.st_uid!=os.geteuid()or info.st_mode&0o077:
            raise ValueError('Scientific verification checkpoints must be private to the verifier')
        self.directory=directory
        key=directory/'authentication.key'
        if not key.exists():
            fd,name=tempfile.mkstemp(prefix='.key-',dir=directory)
            try:
                with os.fdopen(fd,'wb')as handle:handle.write(os.urandom(32));handle.flush();os.fsync(handle.fileno())
                try:os.link(name,key)
                except FileExistsError:pass
            finally:Path(name).unlink(missing_ok=True)
        info=key.lstat()
        if not stat.S_ISREG(info.st_mode)or info.st_uid!=os.geteuid()or info.st_mode&0o077:
            raise ValueError('Scientific verification checkpoint key permissions changed')
        self.secret=key.read_bytes()
        if len(self.secret)!=32:raise ValueError('Incomplete scientific checkpoint key')
    @contextmanager
    def locked(self,binding):
        digest=sha(canonical(binding))
        if self.directory is None:yield None;return
        with (self.directory/(digest+'.lock')).open('a+b')as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            try:yield self.directory/(digest+'.json')
            finally:fcntl.flock(lock,fcntl.LOCK_UN)
    def _read_exact(self,path,binding):
        if path is None:return None
        try:
            info=path.lstat()
            if not stat.S_ISREG(info.st_mode)or info.st_uid!=os.geteuid()or info.st_mode&0o077:return None
            value=json.loads(path.read_bytes());payload=value['payload']
            signature=hmac.new(self.secret,canonical(payload),hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature,value['signature'])or payload['binding']!=binding:return None
            if not all(fp is not None and _stat(_path(self.store,k))==fp for k,fp in payload['dependencies'].items()):return None
            if heads(self.store,payload['heads'])!=payload['heads']:return None
            return payload
        except (FileNotFoundError,ValueError,KeyError,TypeError):return None
    def read(self,path,binding):
        cached=self._read_exact(path,binding)
        if cached is not None or path is None:return cached
        manifest=os.environ.get('CLAIMS_SCIENTIFIC_VERIFY_PREDECESSOR_FILE')
        digest=os.environ.get('CLAIMS_SCIENTIFIC_VERIFY_PREDECESSOR_SHA256')
        if not manifest and not digest:return None
        if not manifest or not digest:raise ValueError('Verification predecessor requires a pinned file and hash')
        fd=os.open(manifest,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode)or info.st_uid not in {0,os.geteuid()}or info.st_mode&0o077 or info.st_size>1_000_000:
                raise ValueError('Unsafe verification predecessor manifest')
            with os.fdopen(os.dup(fd),'rb')as stream:raw=stream.read()
        finally:os.close(fd)
        if sha(raw)!=digest:raise ValueError('Verification predecessor manifest hash mismatch')
        approved=json.loads(raw)
        required={'kind','round_id','stage','configuration_sha256','rules_revision',
            'previous_verifier_sha256','current_verifier_sha256','approved_by','reason','entries'}
        if (set(approved)!=required or approved['kind']!='claims_verified_cache_predecessor_v1'
            or not approved['approved_by']or not approved['reason']or not isinstance(approved['entries'],dict)):
            raise ValueError('Invalid verification predecessor authorization')
        if any(binding.get(k)!=approved[k]for k in ('round_id','stage','configuration_sha256','rules_revision')):
            return None
        if binding.get('verifier_sha256')!=approved['current_verifier_sha256']:return None
        entry=approved['entries'].get(binding.get('paper_id'))
        if not isinstance(entry,dict)or set(entry)!={'previous_binding_sha256','cache_file_sha256'}:return None
        previous={**binding,'verifier_sha256':approved['previous_verifier_sha256']}
        previous_digest=sha(canonical(previous))
        if previous_digest!=entry['previous_binding_sha256']:return None
        previous_path=self.directory/(previous_digest+'.json')
        try:
            if sha(previous_path.read_bytes())!=entry['cache_file_sha256']:return None
        except FileNotFoundError:return None
        cached=self._read_exact(previous_path,previous)
        if cached is None:return None
        # Retain the original signed proof. This audit explicitly records reuse
        # under an owner-pinned compatibility authorization, not a fresh replay.
        directory=self.directory/'predecessor-reuse';directory.mkdir(mode=0o700,exist_ok=True)
        audit=canonical({'kind':'claims_verification_predecessor_reuse_v1',
            'authorization_sha256':digest,'current_binding_sha256':sha(canonical(binding)),
            'previous_binding_sha256':previous_digest,'cache_file_sha256':entry['cache_file_sha256']})
        target=directory/(sha(canonical(binding))+'.json')
        if target.exists():
            if target.read_bytes()!=audit:raise ValueError('Verification predecessor reuse audit changed')
        else:
            fd,name=tempfile.mkstemp(prefix='.pending-',dir=directory)
            try:
                with os.fdopen(fd,'wb')as stream:stream.write(audit);stream.flush();os.fsync(stream.fileno())
                os.replace(name,target)
            finally:Path(name).unlink(missing_ok=True)
        return cached
    def write(self,path,binding,traced,result):
        if path is None or not traced.unchanged():return
        if heads(self.store,traced.mutable)!=traced.mutable:raise ValueError('Scientific heads changed during replay')
        payload={'binding':binding,'dependencies':traced.dependencies,'heads':traced.mutable,'result':result}
        value={'payload':payload,'signature':hmac.new(self.secret,canonical(payload),hashlib.sha256).hexdigest()}
        fd,name=tempfile.mkstemp(prefix='.pending-',dir=self.directory)
        try:
            with os.fdopen(fd,'wb')as handle:handle.write(canonical(value));handle.flush();os.fsync(handle.fileno())
            os.replace(name,path)
        finally:Path(name).unlink(missing_ok=True)


def native_workers_supported(backend,replay):
    from .intake_lock import CompetitionBackend
    from neurons.competition_duplicate_appeals import NonBlockingAppealsBackend
    from validator.scientific_result_v1.source_tasks.replay import replay as native
    mode=os.environ.get('CLAIMS_SCIENTIFIC_VERIFY_MODE','processes')
    if mode not in {'processes','threads'}:raise ValueError('Unknown scientific verification mode')
    return (type(backend)in {CompetitionBackend,NonBlockingAppealsBackend} and set(vars(backend))=={'base_url','controller_token'}
        and replay is native and bool(os.environ.get('CLAIMS_SCIENTIFIC_EVIDENCE_ROOT'))
        and mode=='processes')


def native_worker(payload):
    """Fresh Python process: credentials travel only through the private stdin pipe."""
    result=subprocess.run([sys.executable,'-m','competition.scientific_verify_worker'],
        input=json.dumps(payload),text=True,capture_output=True)
    try:value=json.loads(result.stdout)
    except ValueError:raise ValueError('Scientific verification worker did not return a valid result')from None
    if result.returncode or set(value)!={'evidence','heads','cache_hit'}:
        raise ValueError('Scientific verification worker failed: '+str(value.get('error_type','invalid_response')))
    return value['evidence'],value['heads'],value['cache_hit']


class Progress:
    def __init__(self,store,round_id,stage,total):
        self.value={'round_id':round_id,'stage':stage,'phase':'verifying','total_papers':total,
            'verified_papers':0,'cache_hits':0,'full_replays':0,'workers':workers()}
        self.started=time.monotonic();self.path=None
        root=getattr(store,'root',None)
        if root is not None:
            directory=Path(root)/'verification-progress-v1';directory.mkdir(mode=0o700,exist_ok=True)
            self.path=directory/(sha(canonical([round_id,stage]))+'.json')
        self.save()
    def save(self):
        if self.path is None:return
        self.value['elapsed_seconds']=round(time.monotonic()-self.started,3)
        fd,name=tempfile.mkstemp(prefix='.pending-',dir=self.path.parent)
        try:
            with os.fdopen(fd,'wb')as out:out.write(canonical(self.value))
            os.replace(name,self.path)
        finally:Path(name).unlink(missing_ok=True)
    def completed(self,result):
        self.value['verified_papers']+=1
        self.value['cache_hits'if result[2]else'full_replays']+=1
        self.save()
    def fail(self,kind):self.value.update(phase='failed',error_type=kind);self.save()
    def finish(self):self.value['phase']='complete';self.save()
