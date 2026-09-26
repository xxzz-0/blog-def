"""
URL configuration for blog_project project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.views.static import serve

from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView, SpectacularRedocView

from apps.user.views import CheckLoginStatusView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/check-login/', CheckLoginStatusView.as_view(), name='check-login'),
    path('api/', include('apps.user.urls')),
    path('api/', include('apps.article.urls')),
    path('api/', include('apps.comment.urls')),
    path('api/', include('apps.notification.urls')),
    path('api/', include('apps.file.urls')),
    path('api/', include('apps.system.urls')),
    path('api/', include('apps.common.urls')),
    path('api/', include('apps.rag.urls')),

# ========== OpenAPI 文档核心路由 ==========
    # 1. 生成 OpenAPI JSON 文档（供Apifox 导入）
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    # 2. Swagger UI 可视化页面（浏览器访问，方便调试）
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    # 3. Redoc 风格文档（可选，备用可视化页面）
    path('api/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),
]

# 手动添加 media 路由，不依赖 DEBUG 模式
urlpatterns += [
    re_path(r'^media/(?P<path>.*)$', serve, {
        'document_root': settings.MEDIA_ROOT,
    }),
]

# 手动添加 static 路由（同 media，不依赖 DEBUG；gunicorn 下 /static/ 不由 Django 自动服务）
urlpatterns += [
    re_path(r'^static/(?P<path>.*)$', serve, {
        'document_root': settings.STATIC_ROOT,
    }),
]
