from copy import deepcopy
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
import pytest
from neurons.consensus_source_delivery import prepare_source_delivery
from neurons.consensus_validator import ClaimsConsensusValidator

ORIGINAL='https://s3.hippius.com/claims-papers/mainnet/paper.pdf'
REGIONAL='https://eu-central-1.hippius.com'
DIGEST='a'*64


def assignment(url=ORIGINAL,digest=DIGEST):
 return {'hotkey':'reviewer','uid':7,'payload':{'cases':[{'item_id':'item1','case':{'source_document':{
  'paper_id':'paper','title':'Title','source_url':url,'source_sha256':digest},'candidate':'keep original content'}}]}}


def test_delivery_preserves_frozen_inputs_and_deduplicates_manifest():
 original=[assignment(),assignment()];before=deepcopy(original)
 delivered,mappings=prepare_source_delivery(original,REGIONAL)
 assert original==before
 assert len(mappings)==1
 for item in delivered:
  document=item['payload']['cases'][0]['case']['source_document']
  assert document['source_url']==REGIONAL+'/claims-papers/mainnet/paper.pdf'
  document['source_url']=ORIGINAL
 assert delivered==original


@pytest.mark.parametrize('url,digest',[
 ('https://s3.hippius.com/claims-papers/p.pdf?X-Amz-Signature=secret',DIGEST),
 ('https://s3.hippius.com/private-packages/package.pdf',DIGEST),
 ('https://s3.hippius.com.attacker.test/claims-papers/p.pdf',DIGEST),
 ('https://user:secret@s3.hippius.com/claims-papers/p.pdf',DIGEST),
 ('http://s3.hippius.com/claims-papers/p.pdf',DIGEST),
 (ORIGINAL,''),(ORIGINAL,'a'*63),
])
def test_unbound_or_nonpublic_sources_are_not_rewritten(url,digest):
 original=[assignment(url,digest)]
 assert prepare_source_delivery(original,REGIONAL)==(original,[])


@pytest.mark.parametrize('endpoint',['http://eu-central-1.hippius.com','https://127.0.0.1',
 'https://eu-central-1.hippius.com/private','https://eu-central-1.hippius.com?token=secret',
 'https://user:secret@eu-central-1.hippius.com'])
def test_delivery_configuration_rejects_unapproved_origins(endpoint):
 with pytest.raises(ValueError):prepare_source_delivery([assignment()],endpoint)


@pytest.mark.parametrize('hash_failure',[False,True])
def test_preflight_and_miner_receive_same_alias_and_hash(monkeypatch,hash_failure):
 monkeypatch.setenv('CLAIMS_CONSENSUS_HIPPIUS_PDF_ENDPOINT',REGIONAL)
 downloads=[];dispatched=[];completed=[];messages=[]
 def download(url,**kwargs):
  downloads.append((url,kwargs['expected_sha256']))
  if hash_failure:raise ValueError('PDF hash mismatch')
 monkeypatch.setattr('neurons.consensus_validator.download_pdf',download)
 v=ClaimsConsensusValidator.__new__(ClaimsConsensusValidator)
 v.metagraph=SimpleNamespace(neurons=[])
 v.config=SimpleNamespace(claims_consensus_query_workers=1,claims_consensus_query_timeout=10)
 v.worker_id='validator'
 v.bt_logging=SimpleNamespace(info=messages.append,warning=messages.append,error=messages.append)
 v.backend_client=SimpleNamespace(complete_miner_consensus_round=lambda **kw:completed.append(kw) or {'status':'completed','result':{}})
 v._query_assignment=lambda round_payload,a,*args:dispatched.append(a) or None
 original={'round_id':'new-round','deadline_at':(datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat(),'assignments':[assignment()]}
 before=deepcopy(original)
 v._process_round(original)
 assert original==before
 assert downloads==[(REGIONAL+'/claims-papers/mainnet/paper.pdf',DIGEST)]
 assert len(dispatched)==(0 if hash_failure else 1)
 assert completed[0]['validator_failed_hotkeys']==(['reviewer'] if hash_failure else [])
 assert any('manifest_sha256=' in m for m in messages)
 if dispatched:assert dispatched[0]['payload']['cases'][0]['case']['source_document']['source_url']==downloads[0][0]
