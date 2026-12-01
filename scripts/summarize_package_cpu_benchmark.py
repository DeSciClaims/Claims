"""Summarize completed CPU trials from metadata, without inferring scientific accuracy."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import statistics


def percentile(values,fraction):
    ordered=sorted(values)
    return ordered[max(0,math.ceil(len(ordered)*fraction)-1)] if ordered else None


def condition_summary(trials):
    elapsed=sum(t['batch_seconds']for t in trials)
    jobs=[j for t in trials for j in t['jobs']]
    valid=[j for j in jobs if j.get('valid')is True]
    durations=[j['worker_seconds']for j in jobs if j.get('worker_seconds')is not None]
    cpu=0;memory=[];throttled=0
    for trial in trials:
        final=trial.get('worker_final',{}).get('final_telemetry',{}).get('slice',{})
        cpu+=final.get('cpu',{}).get('usage_usec',0)/1e6
        throttled+=final.get('cpu',{}).get('throttled_usec',0)/1e6
        if final.get('memory.peak')is not None:memory.append(final['memory.peak']/1024**3)
    costs=[j['cost_usd']for j in jobs if j.get('cost_usd')is not None]
    capacity_millis=trials[0].get('aggregate_cpu_millis',
        trials[0].get('worker_final',{}).get('aggregate_cpu_millis'))
    if not isinstance(capacity_millis,(int,float))or capacity_millis<=0:
        raise ValueError('Trial receipt lacks measured aggregate CPU capacity')
    capacity=capacity_millis/1000
    return {'repetitions':len(trials),'concurrency':trials[0]['concurrency'],
        'jobs':len(jobs),'valid':len(valid),'failed_or_invalid':len(jobs)-len(valid),
        'total_batch_seconds':elapsed,'mean_batch_seconds':elapsed/len(trials),
        'valid_outputs_per_hour':len(valid)*3600/elapsed,
        'median_job_seconds':statistics.median(durations)if durations else None,
        'p95_job_seconds':percentile(durations,.95),
        'max_job_seconds':max(durations)if durations else None,
        'recorded_llm_cost_usd':sum(costs),'cost_measurements_missing':len(jobs)-len(costs),
        'package_cgroup_cpu_seconds':cpu,'mean_cpu_cores_used':cpu/elapsed,
        'cpu_utilization_of_reserved_capacity':cpu/(elapsed*capacity),
        'peak_package_cgroup_memory_gib':max(memory)if memory else None,
        'parent_slice_throttled_seconds':throttled,
        'timeouts':sum(j.get('status')=='timeout'for j in jobs)}


def profile_comparison(trials_by_level):
    levels={level:defaultdict(list)for level in ['low','high']}
    for level,trials in trials_by_level.items():
        for trial in trials:
            for profile in trial.get('profiles',[]):levels[level][profile['paper_id']].append(profile)
    shared=sorted(set(levels['low'])&set(levels['high']))
    output={'paired_papers':len(shared),'counts_are_not_accuracy_scores':True,'metrics':{}}
    for name in ['result_fields','total_fields','results','result_groups','relationships','tables','extraction_json_bytes','csv_bytes']:
        ratios=[];fewer=0;same=0;more=0
        for paper in shared:
            low=statistics.mean(p[name]for p in levels['low'][paper])
            high=statistics.mean(p[name]for p in levels['high'][paper])
            fewer+=high<low;same+=high==low;more+=high>low
            if low>0:ratios.append(high/low)
        output['metrics'][name]={'high_fewer':fewer,'same':same,'high_more':more,
            'median_high_over_low':statistics.median(ratios)if ratios else None}
    return output


def summarize(root):
    groups=defaultdict(lambda:defaultdict(list));excluded=[]
    local_workers=set()
    for path in (root/'trials').glob('*/summary.json'):
        trial=json.loads(path.read_text())
        if trial.get('harness_mode')=='worker_local_queue_v1'and trial.get('usable_for_concurrency_comparison')is True:
            local_workers.add(trial['worker'])
    for directory in sorted((root/'trials').iterdir()):
        path=directory/'summary.json'
        if not path.exists():continue
        trial=json.loads(path.read_text())
        if trial.get('smoke'):continue
        if trial.get('usable_for_concurrency_comparison')is not True:
            excluded.append({'trial':directory.name,'valid':trial.get('valid'),
                             'failures':trial.get('failure_counts')})
            continue
        if trial['worker']in local_workers and trial.get('harness_mode')!='worker_local_queue_v1':
            excluded.append({'trial':directory.name,'reason':'different transport harness; use the matched worker-local comparison'})
            continue
        profile_path=directory/'output-profiles.json'
        trial['profiles']=json.loads(profile_path.read_text()).get('profiles',[])if profile_path.exists()else[]
        groups[trial['worker']][trial['level']].append(trial)
    workers={}
    for worker,levels in groups.items():
        row={'conditions':{level:condition_summary(trials)for level,trials in levels.items()}}
        if {'low','high'}<=set(levels):
            low,high=row['conditions']['low'],row['conditions']['high']
            row['high_over_low_throughput_ratio']=high['valid_outputs_per_hour']/low['valid_outputs_per_hour']if low['valid_outputs_per_hour']else None
            row['high_over_low_median_latency_ratio']=high['median_job_seconds']/low['median_job_seconds']if low['median_job_seconds']else None
            row['higher_observed_throughput']='high'if high['valid_outputs_per_hour']>low['valid_outputs_per_hour']else'low'
            row['output_count_comparison']=profile_comparison(levels)
        row['comparison_ready']={'low','high'}<=set(levels)
        workers[worker]=row
    return {'kind':'claims_cpu_contention_comparison_v1','workers':workers,'excluded_diagnostic_trials':excluded,
            'limitations':['One miner package; results do not establish the best limit for every miner.',
                'Validity is the mechanical schema gate; no scientific accuracy judging was performed.',
                'Provider timing and stochastic outputs remain sources of variation.',
                'Output counts are diagnostics, not scientific accuracy scores.',
                'Package cgroup telemetry excludes trusted controller and host preparation processes.'],
            'live_policy_changed':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    args=parser.parse_args();report=summarize(args.root)
    (args.root/'comparison-summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
