# apps/user/urls.py
from django.urls import path, include
from .views import (
    UserViewSet, 
    LoginView, 
    RefreshTokenView, 
    CheckLoginStatusView,
    SmsCodeView
)
from rest_framework.routers import DefaultRouter

# 注册 ViewSet 路由
router = DefaultRouter()
router.register(r'users', UserViewSet, basename='user')

urlpatterns = [
    # ViewSet 路由（/api/user/users/）
    path('user/', include(router.urls)),
    # 登录接口（/api/user/login/）
    path('login/', LoginView.as_view(), name='login'),
    # Token 刷新接口（/api/user/refresh-token/）
    path('refresh-token/', RefreshTokenView.as_view(), name='token_refresh'),
    # 检查登录状态接口（/api/user/check-login/）
    path('check-login/', CheckLoginStatusView.as_view(), name='check-login'),
    # 发送验证码接口（/api/user/sms-code/register/ 或 /api/user/sms-code/reset/）
    path('sms-code/<str:action>/', SmsCodeView.as_view(), name='sms-code'),
]