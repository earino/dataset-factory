"""Conservative worker admission charges; estimates, never provider invoices."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import math


def completed_hours(record):
    """Only confirmed, identified deletions can release unused reservations."""
    if record.get('status') != 'deleted' or not record.get('server_id'):
        return None
    try:
        start = datetime.fromisoformat(record['created_at'].replace('Z', '+00:00'))
        end = datetime.fromisoformat(record['deleted_at'].replace('Z', '+00:00'))
        if start.utcoffset() is None or end.utcoffset() is None or end < start:
            return None
        return max(1, math.ceil((end - start).total_seconds() / 3600))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


def completed_charge(record, rate_key='rate_ceiling_eur'):
    hours = completed_hours(record)
    try:
        # Records without the requested rate key (legacy or synthetic) settle at the
        # policy ceiling, which is never lower than the recorded provider rate.
        raw = record.get(rate_key) or record.get('rate_ceiling_eur')
        rate = Decimal(str(raw))
        if hours is None or not rate.is_finite() or rate <= 0:
            return None
        return rate * hours
    except (InvalidOperation, TypeError, ValueError):
        return None


def monthly_usage(records, period, rate_key='rate_ceiling_eur'):
    """Charge full lifetime to both affected months, preserving boundary conservatism.

    ``rate_key='provider_hourly_eur'`` settles at the rate the launcher recorded from the
    provider price API; the policy ceiling remains the conservative default and the basis
    for new reservations.
    """
    settled = reserved = Decimal('0')
    settled_jobs = reserved_jobs = 0
    for record in records:
        if period not in record['budget_months']:
            continue
        charge = completed_charge(record, rate_key)
        if charge is None:
            reserved += Decimal(record['reservation_eur'])
            reserved_jobs += 1
        else:
            settled += charge
            settled_jobs += 1
    return {'completed_estimate_eur': str(settled), 'retained_reservations_eur': str(reserved),
            'charged_eur': str(settled + reserved), 'completed_jobs': settled_jobs,
            'reserved_jobs': reserved_jobs}
