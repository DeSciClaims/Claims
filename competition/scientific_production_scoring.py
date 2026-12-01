"""Official, round-bound scientific scoring with explicit incomplete-check rules.

Owner-approved production policy: every output receives its conservative Q;
unfinished evaluator checks stay unknown and receive zero demonstrated credit.
This authorizes a normal competition round, not a claim of judge calibration.
"""
from validator.scientific_result_v1.source_tasks.store import canonical

KIND = 'claims_scientific_production_scoring_v1'


def production_policy(round_id):
    if not isinstance(round_id, str) or not round_id:
        raise ValueError('Production scoring needs an explicit round ID')
    return {'kind': KIND, 'round_id': round_id, 'coverage_target': '4/5',
            'coverage_threshold_behavior': 'report_only', 'unresolved_credit': 'zero',
            'retain_unresolved_denominators': True, 'ranking_score': 'conservative_lower_bound'}


def validate_policy(value, round_id):
    if not isinstance(value, dict) or canonical(value) != canonical(production_policy(round_id)):
        raise ValueError('Invalid or differently scoped production scoring policy')
    return value


def configured_policy(configuration, round_id):
    spec = configuration.get('scientific_scoring', {})
    value = spec.get('production_scoring')
    if value is None:
        return None
    if spec.get('first_round_scoring') is not None or spec.get('experimental_launch') is not None:
        raise ValueError('Official production scoring cannot also enable advisory launch policy')
    return validate_policy(value, round_id)
