from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .models import CorrectiveAction, Finding, FindingHistory, Tenant
from .services import get_overdue_corrective_actions

User = get_user_model()


class FindingStateMachineAndHistoryTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Apex Holdings', timezone='Africa/Lagos')
        self.user = User.objects.create_user(username='auditor1', password='password123')
        self.finding = Finding.objects.create(
            tenant=self.tenant,
            title='Payment approvals bypassed 14 times in Q2',
            description='Controls around payment approval were bypassed.',
            severity=Finding.Severity.CRITICAL,
            created_by=self.user,
        )

    def test_illegal_transition_blocked_at_model_level(self):
        """Illegal transitions must be impossible even via direct model.save()."""
        self.finding.state = Finding.State.VERIFIED
        with self.assertRaises(ValidationError):
            self.finding.save()

    def test_finding_history_is_append_only(self):
        """FindingHistory cannot be updated or deleted via instance or queryset."""
        entry = FindingHistory.objects.create(
            finding=self.finding,
            actor=self.user,
            from_state=Finding.State.DRAFT,
            to_state=Finding.State.OPEN,
            reason='Initial opening',
        )
        entry.reason = 'Tampered reason'
        with self.assertRaises(ValidationError):
            entry.save()

        with self.assertRaises(ValidationError):
            entry.delete()

        with self.assertRaises(ValidationError):
            FindingHistory.objects.filter(pk=entry.pk).update(reason='Tampered')

        with self.assertRaises(ValidationError):
            FindingHistory.objects.filter(pk=entry.pk).delete()


class FindingTransitionAndConcurrencyAPITests(APITestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Apex Holdings', timezone='Africa/Lagos')
        self.auditor_a = User.objects.create_user(username='auditor_a', password='password123')
        self.auditor_b = User.objects.create_user(username='auditor_b', password='password123')

        verify_perm = Permission.objects.get(codename='verify_finding')
        reopen_perm = Permission.objects.get(codename='reopen_or_open_finding')
        self.auditor_a.user_permissions.add(verify_perm)
        self.auditor_b.user_permissions.add(reopen_perm)

        self.finding = Finding.objects.create(
            tenant=self.tenant,
            title='Unreconciled ledger entries',
            description='Monthly reconciliation missed.',
            severity=Finding.Severity.HIGH,
            state=Finding.State.PENDING_VERIFICATION,
            created_by=self.auditor_a,
        )
        self.url = reverse('finding-transition', kwargs={'pk': self.finding.pk})

    def test_permission_denied_for_unauthorized_transition(self):
        """Auditor B lacks verify_finding permission and must receive 403."""
        self.client.force_authenticate(user=self.auditor_b)
        response = self.client.post(
            self.url,
            {'target_state': Finding.State.VERIFIED, 'reason': 'Looks good'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_concurrent_verify_and_reopen_returns_conflict(self):
        """
        Simulate two auditors clicking 'verify' and 'reopen' at the same moment
        with the same expected_version. One succeeds (200), the other gets 409 Conflict.
        """
        initial_version = self.finding.version

        # Auditor A clicks verify
        self.client.force_authenticate(user=self.auditor_a)
        res_a = self.client.post(
            self.url,
            {
                'target_state': Finding.State.VERIFIED,
                'reason': 'Evidence verified',
                'expected_version': initial_version,
            },
            format='json',
        )
        self.assertEqual(res_a.status_code, status.HTTP_200_OK)
        self.assertEqual(res_a.data['finding']['state'], Finding.State.VERIFIED)
        self.assertEqual(res_a.data['finding']['version'], initial_version + 1)

        # Auditor B concurrently clicks reopen with the stale expected_version
        self.client.force_authenticate(user=self.auditor_b)
        res_b = self.client.post(
            self.url,
            {
                'target_state': Finding.State.OPEN,
                'reason': 'Evidence incomplete',
                'expected_version': initial_version,
            },
            format='json',
        )
        self.assertEqual(res_b.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(self.finding.history.count(), 1)


class OverdueTimezoneQueryTests(TestCase):
    def setUp(self):
        self.lagos_tenant = Tenant.objects.create(name='Lagos Bank', timezone='Africa/Lagos')
        self.owner = User.objects.create_user(username='owner1', password='password123')
        self.finding = Finding.objects.create(
            tenant=self.lagos_tenant,
            title='Access control gap',
            description='MFA not enforced.',
            created_by=self.owner,
        )

        self.due_dec_18 = CorrectiveAction.objects.create(
            finding=self.finding,
            title='Enforce MFA',
            owner=self.owner,
            due_date=date(2026, 12, 18),
            status=CorrectiveAction.Status.PENDING,
        )
        self.completed_dec_18 = CorrectiveAction.objects.create(
            finding=self.finding,
            title='Completed task',
            owner=self.owner,
            due_date=date(2026, 12, 18),
            status=CorrectiveAction.Status.COMPLETED,
        )
        self.due_dec_19 = CorrectiveAction.objects.create(
            finding=self.finding,
            title='Future task',
            owner=self.owner,
            due_date=date(2026, 12, 19),
            status=CorrectiveAction.Status.IN_PROGRESS,
        )

    def test_overdue_query_respects_lagos_timezone_over_utc(self):
        """
        At 2026-12-18 23:30:00 UTC, it is 2026-12-19 00:30:00 in Africa/Lagos (UTC+1).
        Therefore, items due on 2026-12-18 are already overdue in Lagos.
        """
        now_utc = datetime(2026, 12, 18, 23, 30, 0, tzinfo=ZoneInfo('UTC'))
        overdue = list(get_overdue_corrective_actions(self.lagos_tenant, now_utc=now_utc))
        self.assertEqual(overdue, [self.due_dec_18])
