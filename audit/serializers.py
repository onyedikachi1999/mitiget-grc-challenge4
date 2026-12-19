from rest_framework import serializers
from .models import CorrectiveAction, Finding, FindingHistory, Tenant


class TenantSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tenant
        fields = ['id', 'name', 'timezone', 'created_at']
        read_only_fields = ['id', 'created_at']


class FindingHistorySerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(source='actor.username', read_only=True)

    class Meta:
        model = FindingHistory
        fields = [
            'id',
            'finding',
            'actor',
            'actor_username',
            'from_state',
            'to_state',
            'reason',
            'created_at',
        ]
        read_only_fields = fields


class CorrectiveActionSerializer(serializers.ModelSerializer):
    owner_username = serializers.CharField(source='owner.username', read_only=True)
    finding_title = serializers.CharField(source='finding.title', read_only=True)

    class Meta:
        model = CorrectiveAction
        fields = [
            'id',
            'finding',
            'finding_title',
            'title',
            'description',
            'owner',
            'owner_username',
            'due_date',
            'status',
            'completed_at',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class FindingSerializer(serializers.ModelSerializer):
    created_by_username = serializers.CharField(source='created_by.username', read_only=True)
    corrective_actions = CorrectiveActionSerializer(many=True, read_only=True)

    class Meta:
        model = Finding
        fields = [
            'id',
            'tenant',
            'title',
            'description',
            'severity',
            'state',
            'created_by',
            'created_by_username',
            'version',
            'corrective_actions',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'state', 'created_by', 'version', 'created_at', 'updated_at']


class FindingTransitionSerializer(serializers.Serializer):
    target_state = serializers.ChoiceField(choices=Finding.State.choices)
    reason = serializers.CharField(required=False, allow_blank=True, default='')
    expected_version = serializers.IntegerField(required=False, min_value=1, allow_null=True)
