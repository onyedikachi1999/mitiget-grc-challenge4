from zoneinfo import available_timezones
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


def validate_timezone(value: str) -> None:
    """Validate that the timezone string is a valid IANA timezone."""
    if value not in available_timezones():
        raise ValidationError(f"'{value}' is not a valid IANA timezone.")


class Tenant(models.Model):
    """Represents an organization/tenant with its own local timezone."""

    name = models.CharField(max_length=255, unique=True)
    timezone = models.CharField(
        max_length=64,
        default='Africa/Lagos',
        validators=[validate_timezone],
        help_text='IANA timezone name for the tenant (e.g., Africa/Lagos).',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f'{self.name} ({self.timezone})'


class FindingQuerySet(models.QuerySet):
    """Prevent bulk QuerySet.update() from bypassing the Finding state machine."""

    def update(self, **kwargs):
        if 'state' in kwargs:
            raise ValidationError(
                'Direct QuerySet.update() on state is forbidden; use transition_finding().'
            )
        return super().update(**kwargs)


class FindingManager(models.Manager):
    def get_queryset(self):
        return FindingQuerySet(self.model, using=self._db)


class Finding(models.Model):
    """
    Represents an internal audit finding that moves through a strict state machine.
    """

    class Severity(models.TextChoices):
        LOW = 'low', 'Low'
        MODERATE = 'moderate', 'Moderate'
        HIGH = 'high', 'High'
        CRITICAL = 'critical', 'Critical'

    class State(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        OPEN = 'open', 'Open'
        IN_PROGRESS = 'in_progress', 'In Progress'
        PENDING_VERIFICATION = 'pending_verification', 'Pending Verification'
        VERIFIED = 'verified', 'Verified'
        CLOSED = 'closed', 'Closed'

    # Allowed state transitions: current_state -> set of valid next states
    VALID_TRANSITIONS: dict[str, set[str]] = {
        State.DRAFT: {State.OPEN},
        State.OPEN: {State.IN_PROGRESS, State.CLOSED},
        State.IN_PROGRESS: {State.PENDING_VERIFICATION, State.OPEN},
        State.PENDING_VERIFICATION: {State.VERIFIED, State.OPEN},
        State.VERIFIED: {State.CLOSED, State.OPEN},
        State.CLOSED: {State.OPEN},
    }

    # Required permission codename for each target state
    TRANSITION_PERMISSIONS: dict[str, str] = {
        State.OPEN: 'audit.reopen_or_open_finding',
        State.IN_PROGRESS: 'audit.work_on_finding',
        State.PENDING_VERIFICATION: 'audit.submit_finding_for_verification',
        State.VERIFIED: 'audit.verify_finding',
        State.CLOSED: 'audit.close_finding',
    }

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name='findings',
    )
    title = models.CharField(max_length=255)
    description = models.TextField()
    severity = models.CharField(
        max_length=16,
        choices=Severity.choices,
        default=Severity.MODERATE,
    )
    state = models.CharField(
        max_length=32,
        choices=State.choices,
        default=State.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='created_findings',
    )
    version = models.PositiveIntegerField(
        default=1,
        help_text='Optimistic locking version incremented on every state change.',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = FindingManager()

    class Meta:
        ordering = ['-created_at']
        permissions = [
            ('reopen_or_open_finding', 'Can open or reopen an audit finding'),
            ('work_on_finding', 'Can move an audit finding to in_progress'),
            ('submit_finding_for_verification', 'Can submit finding for verification'),
            ('verify_finding', 'Can verify an audit finding'),
            ('close_finding', 'Can close an audit finding'),
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Track the persisted state so illegal transitions are caught even outside views
        self._original_state = self.state

    def clean(self) -> None:
        super().clean()
        if not self._state.adding and self.state != self._original_state:
            allowed = self.VALID_TRANSITIONS.get(self._original_state, set())
            if self.state not in allowed:
                raise ValidationError(
                    {
                        'state': (
                            f"Illegal state transition from '{self._original_state}' "
                            f"to '{self.state}'."
                        )
                    }
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
        self._original_state = self.state

    def __str__(self) -> str:
        return f'[{self.severity.upper()}] {self.title} ({self.state})'


class CorrectiveAction(models.Model):
    """
    A corrective action assigned to an owner with a due date to remediate a Finding.
    """

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        IN_PROGRESS = 'in_progress', 'In Progress'
        COMPLETED = 'completed', 'Completed'

    finding = models.ForeignKey(
        Finding,
        on_delete=models.CASCADE,
        related_name='corrective_actions',
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='corrective_actions',
    )
    due_date = models.DateField(
        help_text="Due date in the tenant's local timezone.",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['due_date', '-created_at']

    def __str__(self) -> str:
        return f'{self.title} (Due: {self.due_date}, {self.status})'


class AppendOnlyQuerySet(models.QuerySet):
    """QuerySet that prevents bulk updates and deletes on append-only audit logs."""

    def update(self, **kwargs):
        raise ValidationError('FindingHistory is append-only and cannot be updated.')

    def delete(self):
        raise ValidationError('FindingHistory is append-only and cannot be deleted.')


class AppendOnlyManager(models.Manager):
    def get_queryset(self):
        return AppendOnlyQuerySet(self.model, using=self._db)


class FindingHistory(models.Model):
    """
    Append-only audit trail recording every state transition of a Finding.
    """

    finding = models.ForeignKey(
        Finding,
        on_delete=models.PROTECT,
        related_name='history',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='finding_history_entries',
    )
    from_state = models.CharField(max_length=32, choices=Finding.State.choices)
    to_state = models.CharField(max_length=32, choices=Finding.State.choices)
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = AppendOnlyManager()

    class Meta:
        ordering = ['-created_at']
        verbose_name_plural = 'Finding histories'

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('FindingHistory is append-only and cannot be modified.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('FindingHistory is append-only and cannot be deleted.')

    def __str__(self) -> str:
        return f'{self.finding_id}: {self.from_state} -> {self.to_state} by {self.actor}'
