"""Registered transport dispositions from guide Appendix B; scientific findings are separate."""
CODES={
 'PIPELINE':{'PACKAGE_SCHEMA','OBJECT_IDENTITY','REFERENCE_UNRESOLVED','FAMILY_INTEGRITY','PARENT_PATH','ENUM_OR_CONDITIONAL','CLOSURE_INCONSISTENT','OBJECT_UNACCOUNTED','TABLE_PACKAGE_OR_COVERAGE','CSV_FORMAT_OR_DIMENSIONS','TABLE_REFERENCE','PACKAGE_MISSING','PACKAGE_TIMEOUT','PACKAGE_RESOURCE_LIMIT','PACKAGE_BUILD_FAILED','PACKAGE_SECURITY'},
 'SOURCE':{'SOURCE_UNAVAILABLE','SOURCE_VERSION_UNRESOLVED','SOURCE_UNREADABLE','SOURCE_INVENTORY_UNRESOLVED','SOURCE_TASK_UNRESOLVED','SOURCE_NO_TASKS','TARGET_DEFECT'},
 'EVALUATOR':{'CONFIG_INVALID','TRANSFER_FAILED','PERSISTENCE_FAILED','HASH_MISMATCH','RECEIPT_INCONSISTENT','LOOKUP_UNRESOLVED','EVIDENCE_LIMIT','PACKET_LIMIT','DEADLINE_EXCEEDED','CORRECTION_LIMIT','STAGE_REPLACEMENT_LIMIT','BUDGET_EXHAUSTED','FALLBACK_REFERENCE_UNAVAILABLE'},
 'MODEL':{'PROVIDER_ERROR','PROVIDER_TIMEOUT','RESPONSE_INVALID','RESPONSE_TRUNCATED'}}
STAGES={'CONFIGURATION','SOURCE_PREPARATION','EXECUTION','PACKAGE_COLLECTION','MECHANICAL','INDEXING','SAMPLING','TASK_BUILD','MATCHING','RENDERING','VERIFICATION','SILVER','SCORING','EXCLUSION','FALLBACK','PUBLICATION','REPLAY'}
WORKER_CODES={'build_failed':'PACKAGE_BUILD_FAILED','package_failed':'PACKAGE_MISSING','invalid_output':'PACKAGE_SCHEMA','timeout':'PACKAGE_TIMEOUT','cap_exceeded':'PACKAGE_RESOURCE_LIMIT','security_violation':'PACKAGE_SECURITY'}
BUDGETED_HOLD_CODE = 'BUDGETED_DIAGNOSTIC_ONLY'
OFFICIAL_HOLD_CODE = 'OFFICIAL_CONSERVATIVE_SCORING'
CODES['EVALUATOR'].update({BUDGETED_HOLD_CODE, OFFICIAL_HOLD_CODE})


def validate_error(error):
    if (error.category not in CODES or error.code not in CODES[error.category] or error.stage not in STAGES
        or error.code in {BUDGETED_HOLD_CODE, OFFICIAL_HOLD_CODE} and error.stage != 'VERIFICATION'):
        raise ValueError('Unregistered transport error disposition: '+error.category+'/'+error.code+'/'+error.stage)


def hold_record(exc,stage):
    from .contracts import ErrorRecord
    if getattr(exc, 'code', None) is not None:code=exc.code
    elif exc.category=='SOURCE':code='SOURCE_TASK_UNRESOLVED'
    elif exc.category=='MODEL':code='RESPONSE_INVALID'
    else:
        text=str(exc).lower()
        code='DEADLINE_EXCEEDED' if 'deadline' in text else 'LOOKUP_UNRESOLVED'
    return ErrorRecord(category=exc.category,code=code,stage=stage,message=str(exc),retryable=getattr(exc,'retryable',False),output_refs=[])


def safe_message(error,secrets=()):
    value=str(error).replace('\x00','\\u0000')
    for secret in secrets:
        if secret:value=value.replace(secret,'[REDACTED]')
    return value


def operation_failure(error, *, operation, response_received, retryable, message):
    """Classify the actual failing layer, without guessing from message words.

    A paid completion followed by a JSON/contract error is not a provider
    transport failure. Keep detailed exception/HTTP metadata beside the receipt.
    """
    from .contracts import ErrorRecord
    from ..runtime import TruncatedStageError
    import sqlite3
    if operation.startswith('source_card'):
        stage = 'TASK_BUILD'
    elif operation.startswith(('source_inventory', 'source_eligibility', 'source_table_layout')):
        stage = 'SOURCE_PREPARATION'
    elif operation.startswith(('source_match', 'source_binding', 'table_binding')):
        stage = 'MATCHING'
    else:
        stage = 'VERIFICATION'
    category = 'MODEL'
    if isinstance(error, TruncatedStageError):
        code = 'RESPONSE_TRUNCATED'
    elif isinstance(error, sqlite3.Error) or isinstance(error, OSError) and response_received:
        category, code = 'EVALUATOR', 'PERSISTENCE_FAILED'
    elif isinstance(error, TimeoutError) or type(error).__name__ in {'Timeout', 'APITimeoutError'}:
        code = 'PROVIDER_TIMEOUT'
    elif getattr(error, 'category', None) in {'SOURCE', 'EVALUATOR'}:
        record = hold_record(error, stage)
        return record.model_copy(update={'message': message, 'retryable': retryable})
    elif response_received:
        code = 'RESPONSE_INVALID'
    else:
        code = 'PROVIDER_ERROR'
    return ErrorRecord(category=category, code=code, stage=stage, message=message,
                       retryable=retryable, output_refs=[])
