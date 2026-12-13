"""Explicit human acceptance for arithmetic/version regressions predating P7.

Approval boundary tests use the unwrapped tools. This helper drives the real
proposal, local-user decision, application and retry paths without bypassing them.
"""
from railway_engine.approvals import apply_accepted


def approved_call(service, name, arguments, context):
    result = service.call(name, arguments, context)
    if result.get('code') != 'APPROVAL_REQUIRED':
        return result
    versions = getattr(service, 'versions', service)
    row = versions.store._call('serve.approval_read', context, result['item_id'], False)
    versions.store._call('serve.approval_decide', context, row['id'], 'accepted', row['preview']['sha256'])
    applied = apply_accepted(versions.connection, context, row['id'], versions=versions)
    if not applied['ok']:
        return applied
    return service.call(name, arguments, context)
