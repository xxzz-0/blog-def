from rest_framework.routers import DefaultRouter
from .views import RagViewSet, RagSessionViewSet

router = DefaultRouter()
router.register(r'rag', RagViewSet, basename='rag')
# 注意：本 app 挂载在 api/ 下，此处需带 rag/ 前缀 → /api/rag/sessions/
router.register(r'rag/sessions', RagSessionViewSet, basename='rag-sessions')

urlpatterns = router.urls
