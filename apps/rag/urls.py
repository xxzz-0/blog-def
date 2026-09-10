from rest_framework.routers import DefaultRouter
from .views import RagViewSet

router = DefaultRouter()
router.register(r'rag', RagViewSet, basename='rag')

urlpatterns = router.urls
