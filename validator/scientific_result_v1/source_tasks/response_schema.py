"""Request-specific constraints for strict provider generation, without repairing decisions."""
import copy
import hashlib
import json
from collections import Counter


def literal_property_pointers(pointer,literal):
    """Exact descendants of a fully rendered original JSON property.

    The scientific verifier already permits these references. Enumerate only
    real nodes from the shown literal, never inferred siblings or missing items.
    """
    from .literals import LiteralDocument
    return {pointer+suffix for suffix in LiteralDocument(literal.encode('utf-8')).spans}


def supplied_property_pointers(nodes):
    pointers=set()
    for node in nodes:
        for prop in node.get('properties',[]):
            if isinstance(prop,dict):
                if prop.get('present') and prop.get('original_ref'):
                    pointers.update(literal_property_pointers(prop['original_ref']['pointer'],prop['value_json']))
                continue
            # Shortlist descriptors transport exact original properties as
            # [name,present,value_json]; context headers use [name,value_json].
            # Restore only their existing source pointer, never inferred fields.
            if not isinstance(prop,list) or len(prop) not in {2,3} or not isinstance(prop[0],str):
                raise ValueError('Invalid compact original-property descriptor')
            if len(prop)==3:
                if not isinstance(prop[1],bool):raise ValueError('Invalid compact property presence')
                if not prop[1]:continue
            root=node.get('original_pointer')
            if not isinstance(root,str) or not isinstance(prop[-1],str):
                raise ValueError('Compact original property lacks its source pointer or JSON literal')
            pointer=root+'/'+prop[0].replace('~','~0').replace('/','~1')
            pointers.update(literal_property_pointers(pointer,prop[-1]))
    return pointers


def compact_schema(schema):
    """Factor repeated large enum schemas; retain every original allowed value.

    An anchor enum repeated once per query used to cost O(anchors * queries).
    $defs/$ref keeps exactly the same constraints with O(anchors + queries).
    const/default/enum values are data and must never be rewritten as schemas.
    """
    ignored = {'const', 'enum', 'default', 'examples'}
    nodes = {}; counts = Counter()
    def key(node):
        if isinstance(node, dict) and isinstance(node.get('enum'), list) and len(node['enum']) >= 16:
            return json.dumps(node, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    def collect(node):
        identity = key(node)
        if identity is not None:
            counts[identity] += 1; nodes[identity] = node
        if isinstance(node, dict):
            for name, value in node.items():
                if name not in ignored: collect(value)
        elif isinstance(node, list):
            for value in node: collect(value)
    collect(schema)
    shared = {identity: 'CapturedEnum_' + hashlib.sha256(identity.encode()).hexdigest()[:24]
              for identity, count in counts.items() if count > 1}
    def rewrite(node):
        identity = key(node)
        if identity in shared: return {'$ref': '#/$defs/' + shared[identity]}
        if isinstance(node, dict):
            return {name: copy.deepcopy(value) if name in ignored else rewrite(value)
                    for name, value in node.items()}
        if isinstance(node, list): return [rewrite(value) for value in node]
        return node
    result = rewrite(schema)
    if shared:
        definitions = result.setdefault('$defs', {})
        for identity, name in shared.items():
            if name in definitions: raise ValueError('Shared schema definition collision')
            definitions[name] = copy.deepcopy(nodes[identity])
    return result


def _nonnull(prop):
    variants=prop.get('anyOf')
    if variants:
        options=[v for v in variants if v.get('type')!='null']
        return options[0] if len(options)==1 else {'anyOf':options}
    return prop


def response_schema(response_type,data):
    schema=copy.deepcopy(response_type.model_json_schema())
    if response_type.__module__.endswith('.docling_frame') and response_type.__name__=='EligibilityResponse':
        child=copy.deepcopy(schema['$defs']['EligibilityItem'])
        child['properties'].pop('tile_id');child['required'].remove('tile_id')
        ids=[tile['tile_id'] for tile in data['tiles']]
        if len(ids)!=len(set(ids)):raise ValueError('Duplicate source-eligibility request tile')
        schema['properties']['items']={'type':'object','properties':{key:copy.deepcopy(child)for key in ids},
            'required':ids,'additionalProperties':False}
        schema['x-claims-eligibility-map']=True
        return schema
    if response_type.__module__.endswith('.budgeted_batches') and response_type.__name__ in {'MatchBatch','JudgeBatch'}:
        from .budgeted_batches import portable_response_schema
        return portable_response_schema(schema,data)
    props=schema.get('properties',{})
    nested=data.get('request',{})
    bindings={key:data.get(key,nested.get(key)) for key in ('request_id','proposal_kind','proposal_hash','tile_id','table_uid','chunk_id','output_alias')}
    task=data.get('task',{});packet=data.get('packet',{})
    if task:bindings['task_id']=task.get('task_id')
    if packet:
        bindings['packet_id']=packet.get('packet_id');bindings['output_alias']=packet.get('output_alias')
    for key,value in bindings.items():
        if value is not None and key in props:props[key]['const']=value
    defs=schema.get('$defs',{})
    if response_type.__name__ in {'SourceTaskBatch','SourceReviewResponse'} and 'SourceRequirement' in defs:
        requirement=defs['SourceRequirement']
        for key in ('analysis_scope','adjustment_scope'):
            requirement['properties'][key].pop('default',None)
            if key not in requirement['required']:requirement['required'].append(key)
        # Source-card citations have always been checked against this exact
        # supplied evidence scope. Expose it to generation, including corrected
        # proposals, instead of allowing arbitrary strings until post-validation.
        anchors=[a['anchor_id'] for a in data.get('authoritative_evidence',{}).get('anchors',[])]
        if anchors:
            for name in ('SourceRequirement','SourceTaskDraft','SourceReviewIssue'):
                definition=defs.get(name,{})
                citations=definition.get('properties',{}).get('evidence_anchor_ids')
                if citations is not None:citations['items']['enum']=list(dict.fromkeys(anchors))
    # Make the existing canonical outcome contract visible to strict generation,
    # including nested corrected CARD_BATCH proposals. Otherwise a provider can
    # emit authoritative cards under NEED_EVIDENCE and fail only after billing.
    if response_type.__name__ in {'SourceTaskBatch', 'SourceReviewResponse'}:
        batch = schema if response_type.__name__ == 'SourceTaskBatch' else defs['SourceTaskBatch']
        template = copy.deepcopy(batch)
        template.pop('$defs', None)
        branches = []
        for outcome in ('READY', 'NEED_EVIDENCE', 'SOURCE_UNRESOLVED', 'INVENTORY_DEFECT'):
            branch = copy.deepcopy(template); p = branch['properties']
            p['outcome'] = {'type': 'string', 'const': outcome}
            p['cards'].update(**({'minItems': 1} if outcome == 'READY' else {'maxItems': 0}))
            p['evidence_requests'].update(**({'minItems': 1} if outcome == 'NEED_EVIDENCE' else {'maxItems': 0}))
            p['unresolved_reason'] = (_nonnull(p['unresolved_reason'])
                if outcome in {'SOURCE_UNRESOLVED', 'INVENTORY_DEFECT'} else {'type': 'null', 'const': None})
            branches.append(branch)
        batch['anyOf'] = branches
    if response_type.__name__=='TableCountReview':
        props['source_frame_sha256']['const']=data['source_frame_sha256']
        props['inspected_anchor_ids']['const']=[a['anchor_id'] for a in data['authoritative_evidence']['anchors']]
        props['evidence_anchor_ids']['items']['enum']=props['inspected_anchor_ids']['const']
        return schema
    if response_type.__name__=='EvidenceBatchResponse':
        props['inspected_anchor_ids']['const']=data['inspected_anchor_ids']
        props['inspected_query_ids']['const']=data['inspected_query_ids']
        schema.setdefault('$defs',{})['LookupAnchorId']={'type':'string','enum':data['inspected_anchor_ids']}
        props['witnesses']={'type':'object','properties':{key:{'type':'array','maxItems':len(data['inspected_anchor_ids']),
            'items':{'$ref':'#/$defs/LookupAnchorId'}} for key in data['inspected_query_ids']},
            'required':data['inspected_query_ids'],'additionalProperties':False}
        return schema
    if response_type.__name__=='BindingResponse':
        node=defs['DocumentBinding']['properties']
        node['output_alias']['const']=data['output_alias']
        node['source_id']['enum']=[s['id'] for s in data['declared_sources']]
        node['document_uid']['enum']=[None,*[d['document_uid'] for d in data['source_manifest']['documents'] if d['file'] is not None]]
        node['evidence_anchor_ids']['items']['enum']=[a['anchor_id'] for a in data['authoritative_evidence']['anchors']]
        props['bindings'].update(minItems=len(data['declared_sources']),maxItems=len(data['declared_sources']))
        return schema
    if response_type.__name__=='SourceReviewResponse':
        base=copy.deepcopy(schema);base.pop('$defs',None);branches=[]
        for outcome in ('ACCEPT','REVISE','NEED_EVIDENCE','SOURCE_UNRESOLVED'):
            branch=copy.deepcopy(base);p=branch['properties'];p['outcome']={'type':'string','const':outcome}
            p['issues'].update(**({'minItems':1} if outcome=='REVISE' else {'maxItems':0}))
            p['corrected_proposal']=_nonnull(p['corrected_proposal']) if outcome=='REVISE' else {'type':'null','const':None}
            p['evidence_requests'].update(**({'minItems':1} if outcome=='NEED_EVIDENCE' else {'maxItems':0}))
            p['unresolved_reason']=_nonnull(p['unresolved_reason']) if outcome=='SOURCE_UNRESOLVED' else {'type':'null','const':None}
            if outcome in {'ACCEPT','REVISE'}:
                p['checked_anchor_ids']['const']=data['checked_anchor_ids']
                p['checked_item_ids']['const']=data['checked_item_ids']
            branches.append(branch)
        return {**base,'$defs':defs,'anyOf':branches}
    if response_type.__name__=='IdentityReviewResponse':
        props['inspected_owner_ids']['const']=data['inspection_owner_ids']
        anchors=[a['anchor_id'] for a in data['authoritative_evidence']['anchors']]
        template=defs['IdentityDecision'];branches={}
        for disposition in ('KEEP','DISTINCT_SOURCE_RESULT','CONTEXT_ONLY'):
            branch=copy.deepcopy(template);p=branch['properties']
            p['disposition']={'type':'string','const':disposition}
            p['evidence_anchor_ids']['items']['enum']=anchors
            p['distinction_dimension']=_nonnull(p['distinction_dimension']) if disposition=='DISTINCT_SOURCE_RESULT' else {'type':'null','const':None}
            p['separate_source_identity']=_nonnull(p['separate_source_identity']) if disposition!='KEEP' else {'type':'null','const':None}
            if disposition!='KEEP':p['evidence_anchor_ids']['minItems']=1;p['separate_source_identity']['minLength']=1
            branches[disposition]=branch
        defs['ScientificIdentityDecision']={'anyOf':[branches['KEEP'],branches['DISTINCT_SOURCE_RESULT']]}
        defs['AnyIdentityDecision']={'anyOf':list(branches.values())}
        scientific=set(data['scientific_owner_ids']);required=data['required_owner_ids_by_requirement']
        props['decisions']={'type':'object','properties':{key:{'type':'object','properties':{
            root:{'$ref':'#/$defs/'+('ScientificIdentityDecision' if root in scientific else 'AnyIdentityDecision')} for root in roots},
            'required':roots,'additionalProperties':False} for key,roots in required.items()},'required':list(required),'additionalProperties':False}
        return schema
    if response_type.__name__=='MatchResponse':
        ids=data.get('inspection_component_ids',list(data.get('components',{})))
        props['inspected_component_ids']['const']=ids
        required=data.get('required_requirement_ids',[r['requirement_id'] for r in task.get('requirements',[])])
        # A keyed object enforces exactly one provider answer per requirement,
        # without unsupported array-uniqueness grammar or duplicate-ID slots.
        props['matches']={'type':'object','properties':{key:{'type':'array','items':{'$ref':'#/$defs/JsonRef'}} for key in required},'required':required,'additionalProperties':False}
        defs['RequirementMatch']['properties']['requirement_id']['enum']=required
        defs['RequirementMatch']['properties']['output_refs']['items']={'$ref':'#/$defs/JsonRef'}
        if 'JsonRef' in defs and data.get('output_alias') is not None:defs['JsonRef']['properties']['output_alias']['const']=data['output_alias']
        if task.get('scope_kind')=='SOURCE_CONTEXT' and 'JsonRef' in defs:
            nodes=[*data.get('components',{}).values(),*data.get('context_headers',{}).values()]
            pointers=sorted(supplied_property_pointers(nodes))
            if pointers:defs['JsonRef']['properties']['pointer']['enum']=pointers
            else:
                for specification in props['matches']['properties'].values():specification['maxItems']=0
        elif 'JsonRef' in defs:
            nodes=[*data.get('components',{}).values(),*data.get('context_headers',{}).values()]
            pointers=set(data.get('components',{}))|supplied_property_pointers(nodes)
            if pointers:defs['JsonRef']['properties']['pointer']['enum']=sorted(pointers)
        if data.get('scan_scope')=='TABLE_IDENTITY_ONLY':
            defs['JsonRef']['properties']['pointer']['enum']=sorted(data['components'])
        return schema
    if response_type.__name__!='JudgeResponse':return schema
    from .transport import audit_packet
    case=audit_packet(packet)
    roots={o.original_ref.pointer for o in case.objects}|{e.original_ref.pointer for e in case.relations}
    # Match validate_judgment: a witness may cite a real descendant of an entire
    # shown property literal, as well as the property/root itself.
    nodes=[o.model_dump(mode='json') for o in [*case.objects,*case.relations,*case.context_headers]]
    pointers=roots|supplied_property_pointers(nodes)
    if pointers:defs['JsonRef']['properties']['pointer']['enum']=sorted(pointers)
    defs['JsonRef']['properties']['output_alias']['const']=case.output_alias
    csv=defs.get('CsvRef')
    if csv and case.csv_blocks:
        csv['properties']['output_alias']['const']=case.output_alias
        csv['properties']['filename']['enum']=sorted({b.filename for b in case.csv_blocks})
        csv['properties']['row']['enum']=sorted({0}|{row for b in case.csv_blocks for row in range(b.first_row,b.first_row+len(b.rows))})
        csv['properties']['column']['enum']=list(range(max(len(b.header) for b in case.csv_blocks)))
    else:defs['Counterexample']['properties']['output_refs']['items']={'$ref':'#/$defs/JsonRef'}
    required=list(data['required_dimensions'])
    for branch in defs['DimensionCheck'].get('anyOf',[defs['DimensionCheck']]):
        branch['properties']['dimension']['enum']=required
    anchors=[a['anchor_id'] for a in data['authoritative_evidence']['anchors']]
    for name in ('Counterexample','DimensionCheck'):
        for branch in defs[name].get('anyOf',[defs[name]]):
            branch['properties']['evidence_anchor_ids']['items']['enum']=anchors
    reqs=[r['requirement_id'] for r in task.get('requirements',[])]
    missing=defs['Counterexample']['properties']['missing_requirement_id']
    missing['enum']=[None,*reqs]
    # Expose the existing witness requirement to the provider, too.
    counter=defs['Counterexample'];counter_branches=[]
    for use_output in (True,False):
        branch=copy.deepcopy(counter)
        branch['properties']['output_refs']['minItems' if use_output else 'maxItems']=1 if use_output else 0
        if not use_output:branch['properties']['missing_requirement_id']={**_nonnull(missing),'enum':reqs}
        if use_output or reqs:counter_branches.append(branch)
    family_codes={'SOURCE_SEPARATE','MUST_TOGETHER'}
    for branch in counter_branches:
        codes=branch['properties']['code'].get('enum',[])
        branch['properties']['code']['enum']=[code for code in codes if code not in family_codes]
    result_roots=sorted(o.original_ref.pointer for o in case.objects if o.kind=='RESULT')
    if len(result_roots)>=2:
        for code in sorted(family_codes):
            branch=copy.deepcopy(counter)
            branch['properties']['code']={'type':'string','const':code}
            branch['properties']['rule_ids']={'type':'array','items':{'type':'string','const':'V10'},'minItems':1,'maxItems':1}
            witness=copy.deepcopy(defs['JsonRef'])
            witness['properties']['pointer']={'type':'string','enum':result_roots}
            branch['properties']['output_refs']={'type':'array','items':witness,'minItems':2}
            branch['properties']['missing_requirement_id']={'type':'null','const':None}
            counter_branches.append(branch)
    defs['Counterexample']={'anyOf':counter_branches}
    checks={}
    for dimension in required:
        name='Check_'+dimension;check=copy.deepcopy(defs['DimensionCheck'])
        for branch in check.get('anyOf',[check]):branch['properties']['dimension']['const']=dimension
        defs[name]=check;checks[dimension]={'$ref':'#/$defs/'+name}
    props['checks']={'type':'object','properties':checks,'additionalProperties':False}
    base=copy.deepcopy(schema);base.pop('$defs',None)
    branches=[]
    for outcome in ('ASSESSED','NEED_EVIDENCE','TARGET_DEFECT','SOURCE_UNRESOLVED','TECHNICAL_FAILURE'):
        if outcome=='TARGET_DEFECT' and task.get('task_kind')!='CONTENT':continue
        branch=copy.deepcopy(base);p=branch['properties'];p['outcome']={'type':'string','const':outcome}
        p['checks']=({'type':'object','properties':checks,'required':required,'additionalProperties':False} if outcome=='ASSESSED'
            else {'type':'object','properties':{},'additionalProperties':False})
        p['evidence_requests'].update(**({'minItems':1} if outcome=='NEED_EVIDENCE' else {'maxItems':0}))
        for key,active in [('target_issue','TARGET_DEFECT'),('unresolved_reason','SOURCE_UNRESOLVED'),('technical_error','TECHNICAL_FAILURE')]:
            p[key]=_nonnull(p[key]) if outcome==active else {'type':'null','const':None}
        branches.append(branch)
    return {**base,'$defs':defs,'anyOf':branches}
