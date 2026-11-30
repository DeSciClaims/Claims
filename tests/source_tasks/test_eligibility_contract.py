import json
import jsonschema
import pytest

from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
from validator.scientific_result_v1.source_tasks.response_schema import response_schema
from validator.scientific_result_v1.source_tasks.runtime import source_adapter


@pytest.mark.parametrize('model',['qwen/qwen3.8-flash','deepseek/deepseek-v4-flash-0731','moonshotai/kimi-k2.5'])
def test_eligibility_requires_exact_complete_tile_map_without_invented_decisions(model):
    ids=['document-tile-'+str(i)for i in range(24)]
    schema=response_schema(EligibilityResponse,{'tiles':[{'tile_id':key}for key in ids]})
    answer={'items':{key:{'eligible':i%2==0,'reason':'Source decision '+str(i)}for i,key in enumerate(ids)}}
    adapter=source_adapter(schema,model);canonical=adapter.parse(None,json.dumps(answer))
    response=EligibilityResponse.model_validate(canonical,strict=True)
    assert [item.tile_id for item in response.items]==ids
    assert [item.eligible for item in response.items]==[i%2==0 for i in range(24)]
    for omitted in ids:
        invalid={'items':{key:value for key,value in answer['items'].items()if key!=omitted}}
        with pytest.raises(jsonschema.ValidationError):adapter.parse(None,json.dumps(invalid))
    extra={'items':{**answer['items'],'unknown':{'eligible':True,'reason':'wrong source'}}}
    with pytest.raises(jsonschema.ValidationError):adapter.parse(None,json.dumps(extra))
    invalid={'items':{**answer['items'],ids[0]:{'eligible':'true','reason':'not a boolean'}}}
    with pytest.raises(jsonschema.ValidationError):adapter.parse(None,json.dumps(invalid))
    with pytest.raises(ValueError):adapter.parse(None,'{"items":{"duplicate":{},"duplicate":{}}}')
