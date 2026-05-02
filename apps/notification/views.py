from rest_framework import viewsets, permissions, status
from rest_framework.response import Response
from rest_framework.decorators import action
from django.db import transaction
from django.core.cache import cache
from common.cache_config import CACHE_CONFIG
import logging
import uuid
from django.utils import timezone

from .models import Notification
from .serializers import NotificationSerializer
from .services import EmailService
from apps.user.models import User
import re

logger = logging.getLogger('apps.notification')


class NotificationViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = NotificationSerializer
    ordering = ['-created_at']
    
    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user)
    
    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return Response({
                "code": 200,
                "msg": "success",
                "data": self.get_paginated_response(serializer.data).data
            })
        serializer = self.get_serializer(queryset, many=True)
        return Response({
            "code": 200,
            "msg": "success",
            "data": {
                "count": len(serializer.data),
                "results": serializer.data
            }
        })
    
    @action(['POST'], detail=True)
    def mark_read(self, request, pk=None):
        try:
            notification = self.get_object()
            with transaction.atomic():
                notification.is_read = True
                notification.save(update_fields=['is_read'])
            logger.info(f"通知标记为已读 | 用户ID: {request.user.id} | 通知ID: {notification.id}")
            return Response({
                "code": 200,
                "msg": "标记成功",
                "data": {"is_read": True}
            })
        except Notification.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "通知不存在",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
    
    @action(['POST'], detail=False)
    def mark_all_read(self, request):
        try:
            with transaction.atomic():
                Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
            logger.info(f"所有通知标记为已读 | 用户ID: {request.user.id}")
            return Response({
                "code": 200,
                "msg": "全部标记成功",
                "data": None
            })
        except Exception as e:
            logger.error(f"标记全部通知失败 | 用户ID: {request.user.id} | 错误: {str(e)}")
            return Response({
                "code": 500,
                "msg": "操作失败，请稍后重试",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(['GET'], detail=False)
    def unread_count(self, request):
        count = Notification.objects.filter(user=request.user, is_read=False).count()
        return Response({
            "code": 200,
            "msg": "success",
            "data": {"unread_count": count}
        })
    
    @action(['POST'], detail=False, permission_classes=[permissions.IsAuthenticated])
    def send_email_verification(self, request):
        """发送邮箱验证邮件"""
        user = request.user
        email = request.data.get('email', '').strip()
        
        if not email:
            return Response({
                "code": 400,
                "msg": "请输入邮箱地址",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        

        if not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', email):
            return Response({
                "code": 400,
                "msg": "请输入正确的邮箱格式",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 生成验证令牌
        verification_token = str(uuid.uuid4())
        
        # 更新用户信息
        user.email = email
        user.email_verification_token = verification_token
        user.email_verification_sent_at = timezone.now()
        user.save(update_fields=["email", "email_verification_token", "email_verification_sent_at"])
        
        # 发送验证邮件
        success = EmailService.send_verification_email(user.id, verification_token)
        if success:
            logger.info(f"用户{user.id}请求发送邮箱验证邮件，邮箱：{email}")
            return Response({
                "code": 200,
                "msg": "验证邮件已发送，请查收",
                "data": None
            })
        else:
            return Response({
                "code": 500,
                "msg": "邮件发送失败，请稍后重试",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(['GET'], detail=False, permission_classes=[permissions.IsAuthenticated])
    def verify_email(self, request):
        """验证邮箱（登录用户）"""
        user = request.user
        token = request.query_params.get('token', '')
        
        if not token:
            return Response({
                "code": 400,
                "msg": "验证令牌不能为空",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 验证令牌是否正确
        if user.email_verification_token != token:
            return Response({
                "code": 400,
                "msg": "验证令牌无效",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 验证令牌是否过期（24小时）
        if user.email_verification_sent_at:
            time_diff = timezone.now() - user.email_verification_sent_at
            if time_diff.total_seconds() > 24 * 3600:
                return Response({
                    "code": 400,
                    "msg": "验证令牌已过期",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
        else:
            return Response({
                "code": 400,
                "msg": "验证令牌无效",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 标记邮箱为已验证
        user.email_verified = True
        user.email_verification_token = None
        user.email_verification_sent_at = None
        user.save(update_fields=["email_verified", "email_verification_token", "email_verification_sent_at"])
        
        # 清除用户信息缓存
        cache_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{user.id}"
        cache.delete(cache_key)
        
        logger.info(f"用户{user.id}邮箱验证成功")
        return Response({
            "code": 200,
            "msg": "邮箱验证成功",
            "data": None
        })
    
    @action(['GET'], detail=False, permission_classes=[permissions.AllowAny])
    def public_verify_email(self, request):
        """公开邮箱验证接口（无需登录）"""
        token = request.query_params.get('token', '')
        user_id = request.query_params.get('user_id', '')
        
        if not token or not user_id:
            return Response({
                "code": 400,
                "msg": "验证令牌和用户ID不能为空",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            user = User.objects.get(id=user_id)
            
            # 验证令牌是否正确
            if user.email_verification_token != token:
                return Response({
                    "code": 400,
                    "msg": "验证令牌无效",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # 验证令牌是否过期（24小时）
            if user.email_verification_sent_at:
                time_diff = timezone.now() - user.email_verification_sent_at
                if time_diff.total_seconds() > 24 * 3600:
                    return Response({
                        "code": 400,
                        "msg": "验证令牌已过期",
                        "data": None
                    }, status=status.HTTP_400_BAD_REQUEST)
            else:
                return Response({
                    "code": 400,
                    "msg": "验证令牌无效",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # 标记邮箱为已验证
            user.email_verified = True
            user.email_verification_token = None
            user.email_verification_sent_at = None
            user.save(update_fields=["email_verified", "email_verification_token", "email_verification_sent_at"])
            
            # 清除用户信息缓存
            cache_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{user.id}"
            cache.delete(cache_key)
            
            logger.info(f"用户{user.id}邮箱验证成功（公开接口）")
            return Response({
                "code": 200,
                "msg": "邮箱验证成功",
                "data": None
            })
        except User.DoesNotExist:
            return Response({
                "code": 400,
                "msg": "用户不存在",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"公开邮箱验证失败：{str(e)}")
            return Response({
                "code": 500,
                "msg": "验证失败，请稍后重试",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(['GET'], detail=False, permission_classes=[permissions.AllowAny])
    def is_email_verification_required(self, request):
        """检查是否需要邮箱验证"""
        required = EmailService.is_email_verification_required()
        return Response({
            "code": 200,
            "msg": "success",
            "data": {"required": required}
        })
    
    @action(['GET'], detail=False, permission_classes=[permissions.IsAdminUser])
    def email_config(self, request):
        """获取邮件配置"""
        config = EmailService.get_email_config()
        return Response({
            "code": 200,
            "msg": "success",
            "data": config
        })
