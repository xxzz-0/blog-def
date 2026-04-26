from rest_framework.routers import DefaultRouter
from .views import CategoryViewSet, ArticleViewSet

router = DefaultRouter()
router.register(r'categories', CategoryViewSet, basename='category')
router.register(r'articles', ArticleViewSet, basename='article')

urlpatterns = router.urls