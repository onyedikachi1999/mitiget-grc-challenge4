from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import CorrectiveAction, Finding, Tenant
from .serializers import (
    CorrectiveActionSerializer,
    FindingHistorySerializer,
    FindingSerializer,
    FindingTransitionSerializer,
    TenantSerializer,
)
from .services import (
    ConflictError,
    InvalidTransitionError,
    PermissionDeniedError,
    get_overdue_corrective_actions,
    suggest_corrective_actions,
    transition_finding,
)


class TenantViewSet(viewsets.ModelViewSet):
    queryset = Tenant.objects.all()
    serializer_class = TenantSerializer


class FindingViewSet(viewsets.ModelViewSet):
    queryset = Finding.objects.select_related('tenant', 'created_by').prefetch_related(
        'corrective_actions__owner'
    )
    serializer_class = FindingSerializer

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=['post'], url_path='transition')
    def transition(self, request, pk=None):
        """
        Atomically transition a Finding's state with permission checks,
        concurrency control (409 Conflict on version mismatch), and
        append-only history logging.
        """
        serializer = FindingTransitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        finding = self.get_object()
        try:
            updated_finding, history = transition_finding(
                finding_id=finding.pk,
                target_state=serializer.validated_data['target_state'],
                actor=request.user,
                reason=serializer.validated_data.get('reason', ''),
                expected_version=serializer.validated_data.get('expected_version'),
            )
        except ConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except PermissionDeniedError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except InvalidTransitionError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'finding': FindingSerializer(updated_finding).data,
                'history_entry': FindingHistorySerializer(history).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['get'], url_path='history')
    def history(self, request, pk=None):
        """Return the append-only audit trail for a Finding."""
        finding = self.get_object()
        entries = finding.history.select_related('actor').all()
        return Response(FindingHistorySerializer(entries, many=True).data)

    @action(detail=True, methods=['get'], url_path='suggest-actions')
    def suggest_actions(self, request, pk=None):
        """Return AI/heuristic-assisted corrective action suggestions for a Finding."""
        finding = self.get_object()
        return Response({'suggestions': suggest_corrective_actions(finding)})


class CorrectiveActionViewSet(viewsets.ModelViewSet):
    queryset = CorrectiveAction.objects.select_related('finding', 'owner')
    serializer_class = CorrectiveActionSerializer

    @action(detail=False, methods=['get'], url_path='overdue')
    def overdue(self, request):
        """
        Return overdue corrective actions for a tenant, evaluated in the
        tenant's local timezone (e.g., Africa/Lagos) while the server runs in UTC.
        """
        tenant_id = request.query_params.get('tenant_id')
        if not tenant_id:
            return Response(
                {'detail': 'tenant_id query parameter is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        tenant = get_object_or_404(Tenant, pk=tenant_id)
        qs = get_overdue_corrective_actions(tenant=tenant)
        serializer = self.get_serializer(qs, many=True)
        return Response(
            {
                'tenant': tenant.name,
                'tenant_timezone': tenant.timezone,
                'count': qs.count(),
                'results': serializer.data,
            }
        )
