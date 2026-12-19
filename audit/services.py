from datetime import datetime
from zoneinfo import ZoneInfo
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from .models import CorrectiveAction, Finding, FindingHistory, Tenant


class TransitionError(Exception):
    """Base exception for finding state transition errors."""


class InvalidTransitionError(TransitionError):
    """Raised when a state transition is not permitted by the state machine."""


class PermissionDeniedError(TransitionError):
    """Raised when the actor lacks permission for the requested transition."""


class ConflictError(TransitionError):
    """Raised when a concurrent modification causes a version or state conflict."""


def transition_finding(
    *,
    finding_id: int,
    target_state: str,
    actor,
    reason: str = '',
    expected_version: int | None = None,
) -> tuple[Finding, FindingHistory]:
    """
    Atomically transition a Finding to `target_state`, enforcing:
    1. Row-level pessimistic lock (`select_for_update`) + optional optimistic `expected_version`.
    2. Transition-specific permission check.
    3. State machine validity.
    4. Append-only `FindingHistory` creation in the same database transaction.
    """
    with transaction.atomic():
        finding = Finding.objects.select_for_update().get(pk=finding_id)

        if expected_version is not None and finding.version != expected_version:
            raise ConflictError(
                f'Concurrent modification detected: expected version {expected_version}, '
                f'but current version is {finding.version} (state: {finding.state}).'
            )

        required_perm = Finding.TRANSITION_PERMISSIONS.get(target_state)
        if required_perm and not actor.has_perm(required_perm):
            raise PermissionDeniedError(
                f"User '{actor.username}' lacks required permission '{required_perm}' "
                f"to transition finding to '{target_state}'."
            )

        from_state = finding.state
        allowed_targets = Finding.VALID_TRANSITIONS.get(from_state, set())
        if target_state not in allowed_targets:
            # If the finding was already moved out of an expected state by another request
            raise InvalidTransitionError(
                f"Cannot transition finding from '{from_state}' to '{target_state}'."
            )

        finding.state = target_state
        finding.version += 1
        finding.save()

        history = FindingHistory.objects.create(
            finding=finding,
            actor=actor,
            from_state=from_state,
            to_state=target_state,
            reason=reason,
        )

        return finding, history


def get_overdue_corrective_actions(
    tenant: Tenant,
    now_utc: datetime | None = None,
) -> QuerySet[CorrectiveAction]:
    """
    Return all incomplete CorrectiveActions for `tenant` whose `due_date`
    has passed in the tenant's local timezone (e.g., Africa/Lagos), even when
    the server runs in UTC.
    """
    current_utc = now_utc or timezone.now()
    if timezone.is_naive(current_utc):
        current_utc = timezone.make_aware(current_utc, ZoneInfo('UTC'))

    tenant_tz = ZoneInfo(tenant.timezone)
    local_today = current_utc.astimezone(tenant_tz).date()

    return (
        CorrectiveAction.objects.filter(
            finding__tenant=tenant,
            due_date__lt=local_today,
        )
        .exclude(status=CorrectiveAction.Status.COMPLETED)
        .select_related('finding', 'owner')
    )


def suggest_corrective_actions(finding: Finding) -> list[dict[str, str]]:
    """
    Generate recommended corrective actions for a Finding.
    Uses a structured GRC heuristic (and can be extended with Gemini API).
    """
    return [
        {
            'title': f'Immediate containment for: {finding.title}',
            'description': (
                f'Review and enforce control checkpoints related to "{finding.title}" '
                f'(Severity: {finding.severity}).'
            ),
            'recommended_sla_days': '7' if finding.severity in ('high', 'critical') else '30',
        },
        {
            'title': f'Root cause analysis & policy update for: {finding.title}',
            'description': (
                'Document root cause, update standard operating procedures, and '
                'schedule follow-up evidence sampling.'
            ),
            'recommended_sla_days': '14' if finding.severity in ('high', 'critical') else '45',
        },
    ]
