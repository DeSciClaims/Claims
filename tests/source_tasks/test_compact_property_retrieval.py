"""Shortlist references preserve the original property coordinates losslessly."""
import pytest,json
from validator.scientific_result_v1.source_tasks.response_schema import supplied_property_pointers
from validator.scientific_result_v1.source_tasks.case_contracts import case_schema
from validator.scientific_result_v1.source_tasks.contracts import MatchResponse


def test_compact_rows_and_headers_match_full_property_references():
    full=[{'properties':[{'present':True,'original_ref':{'pointer':'/results/7/context'},'value_json':'{"levels":[3,4]}'},
                        {'present':False,'original_ref':None,'value_json':None}]}]
    compact=[{'original_pointer':'/results/7','properties':[['context',True,'{"levels":[3,4]}'],['absent',False,None]]}]
    header=[{'original_pointer':'/results/7','properties':[['context','{"levels":[3,4]}']]}]
    expected={'/results/7/context','/results/7/context/levels','/results/7/context/levels/0','/results/7/context/levels/1'}
    assert supplied_property_pointers(full)==supplied_property_pointers(compact)==supplied_property_pointers(header)==expected


def test_case_contract_cannot_generate_absent_shortlist_properties():
    data={'output_alias':'mine','inspection_component_ids':['/results/7'],
          'components':{'/results/7':{'original_pointer':'/results/7','properties':[['value',True,'3'],['missing',False,None]]}},
          'context_headers':{},'required_requirement_ids':['one'],'task':{}}
    schema=case_schema(MatchResponse,data)
    assert set(schema['$defs']['JsonRef']['properties']['pointer']['enum'])=={'/results/7','/results/7/value'}


def test_property_names_are_escaped_and_malformed_descriptors_are_rejected():
    node={'original_pointer':'/results/0','properties':[['a/b~c',True,'1']]}
    assert supplied_property_pointers([node])=={'/results/0/a~1b~0c'}
    for row in [['x','true','1'],['x'],['x',True,None]]:
        with pytest.raises(ValueError):supplied_property_pointers([{**node,'properties':[row]}])
