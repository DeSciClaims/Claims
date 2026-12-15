"""Hash-checked remote evidence transport with local durable operation journal."""

import json
import re
from urllib.request import Request, urlopen
from urllib.parse import quote
from urllib.error import HTTPError
from .store import Store, Conflict, sha
from .local_journal import LocalJournal
from .evidence_transport import evidence_request,retry_evidence

CHUNK_BYTES = 1_000_000
MAX_BLOB_BYTES = 210_000_000


class EvidenceTransportError(RuntimeError):
    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__('Scientific evidence transport HTTP ' + str(status_code))


class RemoteStore(Store):
    def __init__(self, root, backend):
        self.backend = backend
        self._confirmed_uploads=set()
        self._local = LocalJournal(root)
        self.root = self._local.root

    @property
    def local(self):
        return self._local

    def _binary(self, method, path, body=None):
        req = Request(
            self.backend.base_url + path,
            data=body,
            method=method,
            headers={
                "Authorization": "Bearer " + self.backend.controller_token,
                "Content-Type": "application/octet-stream",
            },
        )
        try:
            def fetch():
                with urlopen(req,timeout=120) as response:return response.read()
            return retry_evidence(fetch)
        except HTTPError as exc:
            if exc.code == 409:
                raise Conflict("Remote scientific predecessor changed") from exc
            raise EvidenceTransportError(exc.code) from exc

    def put_existing_source(self, round_id, paper_id, data):
        """Cache an already frozen paper locally; never relay PDF bytes via the API."""
        from .contracts import FileRef
        meta = self.backend.get_scientific_source(round_id, paper_id)
        digest = sha(data)
        if meta['source_sha256'] != digest:
            raise ValueError('PDF differs from the frozen source')
        self.local.put_blob(digest, data)
        return FileRef(relative_path='sources/' + digest + '.pdf', sha256=digest,
                       byte_length=len(data), media_type='application/pdf')

    def _fetch_original(self, meta, expected):
        import os
        from competition.pdf_fetch import TrustedPdfFetcher
        if meta['source_sha256'] != expected:
            raise ValueError('Original source reference hash mismatch')
        # Renew the same round/paper-scoped capability used by preparation.
        # This recovery path must not depend on the retired hash resolver or
        # require private storage credentials on the controller.
        delivered = self.backend.get_scientific_source(meta['round_id'], meta['paper_id'])
        if (delivered.get('source_sha256') != expected
                or delivered.get('paper_id') != meta['paper_id']):
            raise ValueError('Original source delivery scope/hash mismatch')
        if not delivered.get('download_url'):
            raise ValueError('Original source signed download URL is missing')
        fetcher = TrustedPdfFetcher(
            allowed_https_hosts=tuple(x for x in os.environ.get('CLAIMS_COMPETITION_PDF_HTTPS_HOSTS', '').split(',') if x))
        return fetcher.fetch_download(delivered['download_url'], expected)

    def put_blob(self, expected, data):
        # Local hash validation before sending bytes; remote also verifies independently.
        if len(data)>MAX_BLOB_BYTES:raise ValueError('Evidence byte limit')
        ref = self.local.put_blob(expected, data)
        if expected in self._confirmed_uploads:return ref
        if len(data)>CHUNK_BYTES:
            result=self._put_chunked(expected,data)
        else:
            result = json.loads(self._binary(
                "PUT", "/internal/competition/scientific/blobs/" + expected, data))
        if result != {"sha256": expected, "byte_length": len(data)}:
            raise ValueError("Remote changed evidence receipt")
        self._confirmed_uploads.add(expected)
        return ref

    def _put_chunked(self, expected, data):
        chunks=[{'sha256':sha(data[i:i+CHUNK_BYTES]),'byte_length':len(data[i:i+CHUNK_BYTES])}
                for i in range(0,len(data),CHUNK_BYTES)]
        payload={'byte_length':len(data),'chunks':chunks,'finalize':False}
        path='/internal/competition/scientific/blobs/'+expected+'/transfer'
        def status(finalize):
            answer=evidence_request(self.backend,'POST',path,{**payload,'finalize':finalize})
            if (not isinstance(answer,dict) or set(answer)!={'sha256','byte_length','status','missing'}
                or answer['sha256']!=expected or type(answer['byte_length'])is not int
                or answer['byte_length']!=len(data) or answer['status']not in {'pending','complete'}
                or not isinstance(answer['missing'],list)
                or any(type(i)is not int or not 0<=i<len(chunks) for i in answer['missing'])
                or len(set(answer['missing']))!=len(answer['missing'])
                or answer['status']=='complete' and answer['missing']):
                raise ValueError('Invalid evidence transfer acknowledgement')
            return answer
        answer=status(False)
        if answer['status']!='complete':
            uploaded=set()
            for index in answer['missing']:
                chunk=chunks[index]
                if chunk['sha256']in uploaded:continue
                raw=data[index*CHUNK_BYTES:(index+1)*CHUNK_BYTES]
                result=json.loads(self._binary('PUT','/internal/competition/scientific/blobs/'+chunk['sha256'],raw))
                if result!=chunk:raise ValueError('Remote changed evidence chunk receipt')
                uploaded.add(chunk['sha256'])
            answer=status(True)
            if answer['status']!='complete':raise ValueError('Evidence transfer is incomplete')
        return {'sha256':expected,'byte_length':len(data)}

    def _get_chunked(self, expected):
        path='/internal/competition/scientific/blobs/'+expected
        manifest=evidence_request(self.backend,'GET',path+'/manifest')
        if (not isinstance(manifest,dict) or set(manifest)!={'sha256','byte_length','chunk_bytes','chunks'}
            or manifest['sha256']!=expected or type(manifest['byte_length'])is not int
            or not 0<=manifest['byte_length']<=MAX_BLOB_BYTES
            or type(manifest['chunk_bytes'])is not int or manifest['chunk_bytes']!=CHUNK_BYTES
            or not isinstance(manifest['chunks'],list)
            or len(manifest['chunks'])!=(manifest['byte_length']+CHUNK_BYTES-1)//CHUNK_BYTES):
            raise ValueError('Invalid evidence download manifest')
        for index,chunk in enumerate(manifest['chunks']):
            if (not isinstance(chunk,dict) or set(chunk)!={'sha256','byte_length'}
                or not isinstance(chunk['sha256'],str) or not re.fullmatch('[0-9a-f]{64}',chunk['sha256'])
                or type(chunk['byte_length'])is not int
                or chunk['byte_length']!=min(CHUNK_BYTES,manifest['byte_length']-index*CHUNK_BYTES)):
                raise ValueError('Invalid evidence download chunk')
        data=bytearray()
        for index,chunk in enumerate(manifest['chunks']):
            # Successful pieces survive interrupted downloads in the same spool.
            try:raw=self.local.get_blob(chunk['sha256'])
            except KeyError:
                raw=self._binary('GET',path+'/chunks/'+str(index))
                if len(raw)!=chunk['byte_length'] or sha(raw)!=chunk['sha256']:
                    raise ValueError('Corrupt evidence download chunk')
                self.local.put_blob(chunk['sha256'],raw)
            if len(raw)!=chunk['byte_length']:raise ValueError('Evidence chunk length mismatch')
            data.extend(raw)
        if len(data)!=manifest['byte_length'] or sha(data)!=expected:
            raise ValueError('Corrupt reconstructed evidence blob')
        raw=bytes(data);self.local.put_blob(expected,raw)
        return raw

    def read(self,ref):
        if ref.byte_length>CHUNK_BYTES:
            try:data=self.local.get_blob(ref.sha256)
            except KeyError:
                try:data=self._get_chunked(ref.sha256)
                except RuntimeError as exc:
                    if str(exc)!='competition backend returned HTTP 404':raise
                    data=self.get_blob(ref.sha256)  # Original PDFs retain their storage-reference path.
            if len(data)!=ref.byte_length:raise ValueError('Blob length mismatch')
            return data
        return super().read(ref)

    def get_blob(self, expected):
        try:
            return self.local.get_blob(expected)
        except KeyError:
            try:
                data = self._binary("GET", "/internal/competition/scientific/blobs/" + expected)
            except EvidenceTransportError as exc:
                if exc.status_code not in {404, 413, 500, 502}:
                    raise
                data=None
                if exc.status_code!=404:
                    try:data=self._get_chunked(expected)
                    except RuntimeError as missing:
                        if str(missing)!='competition backend returned HTTP 404':raise
                if data is None:
                    meta = evidence_request(self.backend,'GET', '/internal/competition/scientific/source-references/' + expected)
                    data = self._fetch_original(meta, expected)
            self.local.put_blob(expected, data)
            return data

    put_receipt = put_blob
    get_receipt = get_blob

    def advance_paper_revision(
        self, round_id, stage, paper_id, expected_parent_hash, new_hash
    ):
        path = (
            "/internal/competition/scientific/papers/"
            + "/".join(quote(x, safe="") for x in (round_id, stage, paper_id))
            + "/revision"
        )
        try:
            result = evidence_request(self.backend,
                "POST", path,
                {"expected_parent_hash": expected_parent_hash, "new_hash": new_hash},
            )
        except RuntimeError as exc:
            if 'HTTP 409' in str(exc):
                raise Conflict('Remote scientific predecessor changed') from exc
            raise
        if result != {"sha256": new_hash}:
            raise ValueError("Remote changed scientific head")
        return new_hash

    def head(self,key):
        if key.startswith('paper:'):
            round_id, stage, paper_id = json.loads(key[len('paper:'):])
            path = '/internal/competition/scientific/papers/' + '/'.join(
                quote(x, safe='') for x in (round_id, stage, paper_id)) + '/revision'
            return evidence_request(self.backend,'GET', path)['sha256']
        response=evidence_request(self.backend,'GET','/internal/competition/scientific/heads/'+quote(key,safe=''))
        return response['sha256']

    def heads(self, keys):
        """Read one authoritative snapshot per bounded batch; never cache CAS heads."""
        keys=list(dict.fromkeys(keys));result={}
        for start in range(0,len(keys),256):
            chunk=keys[start:start+256]
            response=evidence_request(self.backend,'POST',
                '/internal/competition/scientific/head-batches',{'keys':chunk})
            if (not isinstance(response,dict) or set(response)!=set(chunk)
                or any(v is not None and (not isinstance(v,str) or len(v)!=64
                    or any(c not in '0123456789abcdef' for c in v)) for v in response.values())):
                raise ValueError('Incomplete or invalid scientific head batch')
            result.update(response)
        return result

    def advance(self,key,parent,child):
        self.get_blob(child)
        try:
            response=evidence_request(self.backend,'POST','/internal/competition/scientific/heads/'+quote(key,safe=''),
                {'expected_parent_hash':parent,'new_hash':child})
        except RuntimeError as exc:
            if 'HTTP 409' in str(exc):raise Conflict('Remote evidence predecessor changed') from exc
            raise
        if response!={'sha256':child}:raise ValueError('Remote changed logical evidence head')
        return child

    def generation(self,key,binding,*,activated_at=None,timeout=1800):
        import time
        head=self.head('generation-clock:'+key)
        if head is not None:
            value=json.loads(self.get_blob(head))
            if value['binding']!=binding:raise Conflict('Generation binding changed')
            return value['started'],value['deadline']
        start=time.time() if activated_at is None else activated_at
        value={'binding':binding,'started':start,'deadline':start+timeout}
        ref=self.put(value)
        try:self.advance('generation-clock:'+key,None,ref.sha256)
        except Conflict:
            return self.generation(key,binding,activated_at=activated_at,timeout=timeout)
        return start,start+timeout

    def reserve(self,operation,request,*,now=None,timeout=120,allow_new=True,max_attempts=2):
        import time
        from .store import Pending,Exhausted
        if type(max_attempts) is not int or max_attempts not in {1,2}:
            raise ValueError('Invalid provider attempt limit')
        now=time.time() if now is None else now
        key='model-operation:'+operation;head=self.head(key)
        state=json.loads(self.get_blob(head)) if head else {'attempts':[]}
        attempts=state['attempts']
        for item in attempts:
            if item['response'] is not None and item['error'] is None:
                if request not in {item['request'],attempts[0]['request']}:raise Conflict('Successful operation request changed')
                return None,item['response']
        if attempts and max_attempts==1:
            raise Exhausted('Previous attempt unresolved or failed; owner disabled retries')
        if not allow_new:
            raise Exhausted('Unchanged scientific generation deadline elapsed')
        if attempts and attempts[-1]['response'] is None and attempts[-1]['error'] is None:
            if attempts[-1]['expires']>now:raise Pending('Provider attempt is still live')
            attempts[-1]['error']='Dispatch outcome and billing unknown after retained timeout'
        if len(attempts)>=2:raise Exhausted('One technical retry exhausted')
        attempts.append({'ordinal':len(attempts)+1,'request':request,'expires':now+timeout,'response':None,'error':None})
        child=self.put(state)
        try:self.advance(key,head,child.sha256)
        except Conflict as exc:raise Pending('Another controller owns model dispatch') from exc
        return len(attempts),None

    def finish(self,operation,ordinal,*,response=None,error=None):
        key='model-operation:'+operation;head=self.head(key)
        if head is None:raise Conflict('Unknown model operation')
        state=json.loads(self.get_blob(head));item=state['attempts'][ordinal-1]
        if item['response'] is not None or item['error'] is not None:
            if (item['response'],item['error'])==(response,error):return
            raise Conflict('A terminal attempt cannot be overwritten by a late response')
        item.update(response=response,error=error)
        ref=self.put(state);self.advance(key,head,ref.sha256)

    def last_error(self,operation):
        head=self.head('model-operation:'+operation)
        if head is None:return None
        attempts=json.loads(self.get_blob(head))['attempts']
        return attempts[-1]['error'] if attempts else None
