import json
from pathlib import Path

import pytest

from scripts import benchmark_package_cpu as bench
from scripts import summarize_package_cpu_benchmark as summary


def trial(seconds=100,valid=2):
    return {'worker':'worker2','level':'high','concurrency':40,'aggregate_cpu_millis':15000,
        'batch_seconds':seconds,'usable_for_concurrency_comparison':True,
        'jobs':[{'status':'completed','valid':i<valid,'worker_seconds':10+i,'cost_usd':.01}for i in range(2)]}


def test_throughput_uses_total_completed_over_total_time():
    result=summary.condition_summary([trial(100),trial(300)])
    assert result['valid_outputs_per_hour']==36
    assert result['repetitions']==2 and result['jobs']==4
    assert result['recorded_llm_cost_usd']==.04


def test_worker_local_receipt_reads_capacity_from_guard_metadata():
    local=trial();del local['aggregate_cpu_millis']
    local['worker_final']={'aggregate_cpu_millis':15000}
    result=summary.condition_summary([local])
    assert result['valid_outputs_per_hour']==72
    assert result['concurrency']==40


def test_report_excludes_broken_harness_baseline(tmp_path):
    directory=tmp_path/'trials';directory.mkdir()
    diagnostic=trial();diagnostic.update(level='low',usable_for_concurrency_comparison=False,valid=1)
    for name,value in [('diagnostic',diagnostic),('high',trial())]:
        p=directory/name;p.mkdir();(p/'summary.json').write_text(json.dumps(value))
    result=summary.summarize(tmp_path)
    assert result['workers']['worker2']['comparison_ready']is False
    assert set(result['workers']['worker2']['conditions'])=={'high'}
    assert result['excluded_diagnostic_trials'][0]['trial']=='diagnostic'


def test_profile_counts_nested_result_and_context_fields_without_content():
    document={'results':[{'fields':[{'value':'private value'},{'value':'another'}]}],
              'shared_context':[{'fields':[{'value':'context'}]}],
              'cross_group_summaries':[{'fields':[{}]}],
              'result_groups':[{}],'relationships':[{},{}],'tables':[{}]}
    artifact={'schema_version':'claims_scientific_package_v2',
              'extraction_json':json.dumps(document),'csv_files':{'t.csv':'a,b\n1,2\n'}}
    profile=bench.output_profile(artifact)
    assert profile['result_fields']==2 and profile['total_fields']==4
    assert profile['results']==1 and profile['result_groups']==1
    assert 'private value'not in json.dumps(profile)
    other=profile|{'result_fields':1,'total_fields':3}
    result=summary.profile_comparison({'low':[{'profiles':[{'paper_id':'P01',**profile}]}],
                                       'high':[{'profiles':[{'paper_id':'P01',**other}]}]})
    assert result['paired_papers']==1
    assert result['metrics']['result_fields']['high_fewer']==1
    assert result['metrics']['result_fields']['median_high_over_low']==.5
    assert result['counts_are_not_accuracy_scores']


def test_report_does_not_mix_local_queue_with_old_ssh_transport(tmp_path):
    directory=tmp_path/'trials';directory.mkdir()
    old=trial();new=trial();new.update(level='low',harness_mode='worker_local_queue_v1')
    for name,value in [('old_high',old),('local_low',new)]:
        p=directory/name;p.mkdir();(p/'summary.json').write_text(json.dumps(value))
    result=summary.summarize(tmp_path)
    assert result['workers']['worker2']['comparison_ready']is False
    assert set(result['workers']['worker2']['conditions'])=={'low'}
    assert 'different transport harness'in result['excluded_diagnostic_trials'][0]['reason']
