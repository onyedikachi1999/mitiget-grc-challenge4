from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import CorrectiveActionViewSet, FindingViewSet, TenantViewSet

router = DefaultRouter()
router.register(r'tenants', TenantViewSet, basename='tenant')
router.register(r'findings', FindingViewSet, basename='finding')
router.register(r'corrective-actions', CorrectiveActionViewSet, basename='corrective-action')

urlpatterns = [
    path('', include(router.urls)),
]
