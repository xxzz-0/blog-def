from rest_framework import viewsets, permissions, status, serializers
from rest_framework.views import APIView
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import Throttled, PermissionDenied, NotAuthenticated
from rest_framework_simplejwt.tokens import RefreshToken, AccessToken
from rest_framework_simplejwt.exceptions import TokenError, InvalidToken
from rest_framework_simplejwt.views import TokenRefreshView as BaseTokenRefreshView
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.core.files.base import ContentFile
from django.conf import settings
from django.utils import timezone
import logging
import os
import re
import uuid
import requests
import random
from datetime import datetime

from .models import User, UserLoginRecord
from utils.analytics import get_client_ip
from .serializers import (
    UserSimpleSerializer,
    UserDetailSerializer,
    UserRegisterSerializer,
    CustomTokenObtainPairSerializer,
    UserUpdateProfileSerializer
)
from common.throttling import (
    RegisterRateThrottle,
    LoginRateThrottle,
    SensitiveOperationThrottle,
    RelaxedRateThrottle
)
from common.permissions import UserPermission
from .tasks import send_sms_code
from utils.cache_config import CACHE_CONFIG

# 配置日志
logger = logging.getLogger('apps.user')

"""
获取access_token，判断是否为空值，若为空，返回状态码200，字段里加is_login=false,返回给前端
若不为空，尝试从token中解析用户id,查询用户状态，封装数据后返回给前端，
如果失败，进入后面的异常状态处理过程。
"""
class CheckLoginStatusView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = []

    def get(self, request):
        access_token = request.COOKIES.get('access_token')
        if not access_token:
            return Response({
                "code": 200,
                "msg": "success",
                "is_login": False,  # 扁平化字段，方便前端解析
                "user": None
            }, status=status.HTTP_200_OK)

        try:
            token = AccessToken(access_token)
            user_id = token.get('user_id')
            user = User.objects.get(id=user_id, is_active=True)

            user_data = {
                "id": user.id,
                "phone": user.phone,
                "nickname": getattr(user, 'nickname', ''),
                "is_active": user.is_active,
                "is_staff": user.is_staff
            }

            logger.debug(f"登录状态检查 | 用户ID: {user_id} | 状态: 已登录")
            return Response({
                "code": 200,
                "msg": "success",
                "is_login": True,  # 扁平化字段
                "user": user_data
            }, status=status.HTTP_200_OK)

        except (TokenError, InvalidToken, User.DoesNotExist):
            return Response({
                "code": 200,
                "msg": "success",
                "is_login": False,
                "user": None
            }, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f"登录状态检查异常 | 错误: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "服务器内部错误",
                "is_login": False,
                "user": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class SmsCodeView(APIView):
    """短信验证码视图"""
    permission_classes = [permissions.AllowAny]
    throttle_classes = [RegisterRateThrottle]

    def post(self, request, action):
        """发送短信验证码
        
        Args:
            action: register、reset 或 login
        """
        phone = request.data.get('phone', '').strip()
        
        if not phone:
            return Response({
                "code": 400,
                "msg": "请输入手机号",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not re.match(r'^1[3-9]\d{9}$', phone):
            return Response({
                "code": 400,
                "msg": "请输入正确的手机号",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 检查用户是否已存在（注册时）
        if action == 'register':
            if User.objects.filter(phone=phone).exists():
                return Response({
                    "code": 400,
                    "msg": "该手机号已注册",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
        # 检查用户是否存在（重置密码时）
        elif action == 'reset':
            if not User.objects.filter(phone=phone).exists():
                return Response({
                    "code": 400,
                    "msg": "该手机号未注册",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
        # 检查用户是否存在（登录时）
        elif action == 'login':
            if not User.objects.filter(phone=phone).exists():
                return Response({
                    "code": 400,
                    "msg": "该手机号未注册",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
        else:
            return Response({
                "code": 400,
                "msg": "无效的操作",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 生成验证码
        code = ''.join(random.choices('0123456789', k=settings.SMS_CODE_LENGTH))
        
        # 缓存验证码
        cache_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}{action}_code:{phone}"
        cache.set(cache_key, code, settings.SMS_CODE_EXPIRE)
        
        # 调用Celery任务发送短信验证码
        send_sms_code.delay(phone, code)
        
        logger.info(f"{action}验证码已发送 | 手机号: {phone} | 验证码: {code}")
        
        return Response({
            "code": 200,
            "msg": "验证码已发送",
            "data": None
        }, status=status.HTTP_200_OK)


class UserViewSet(viewsets.ModelViewSet):
    """
    用户视图集
    核心功能：注册、个人信息查询、修改密码、登出、注销账号、用户管理
    """
    queryset = User.objects.all()
    permission_classes = [UserPermission]
    throttle_classes = []

    """
    按map获取序列化类
    """
    def get_serializer_class(self):
        """按动作返回对应序列化器"""
        serializer_map = {
            "register": UserRegisterSerializer,
            "retrieve": UserDetailSerializer,
            "me": UserDetailSerializer,
            "update": UserDetailSerializer,
            "partial_update": UserDetailSerializer,
            "list": UserSimpleSerializer,
            "default": UserSimpleSerializer
        }
        return serializer_map.get(self.action, serializer_map["default"])

    """
    按map获取限流类
    """
    def get_throttles(self):
        """统一管理限流规则"""
        throttle_map = {
            "register": [RegisterRateThrottle()],
            "me": [RelaxedRateThrottle()],
            "change_password": [SensitiveOperationThrottle()],
            "deactivate_account": [SensitiveOperationThrottle()],
            "logout": [],
            "default": []
        }
        return throttle_map.get(self.action, throttle_map["default"])

    """
    捕获视图中异常处理未捕获的错误，与前端获得友好交互
    """
    def handle_exception(self, exc):
        """统一异常处理（标准化返回格式）"""
        # 未认证错误
        if isinstance(exc, NotAuthenticated):
            logger.warning(
                f"用户未登录 | 动作: {self.action} | IP: {self.request.META.get('REMOTE_ADDR')}"
            )
            return Response({
                "code": 401,
                "msg": "请先登录",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)

        # 参数验证错误
        if isinstance(exc, serializers.ValidationError):
            logger.warning(
                f"用户操作参数错误 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {exc.detail}"
            )
            return Response({
                "code": 400,
                "msg": "参数验证失败",
                "errors": exc.detail
            }, status=status.HTTP_400_BAD_REQUEST)

        # 权限不足
        elif isinstance(exc, PermissionDenied):
            logger.warning(
                f"用户权限不足 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')}"
            )
            return Response({
                "code": 403,
                "msg": "权限不足，无法执行该操作",
                "data": None
            }, status=status.HTTP_403_FORBIDDEN)

        # 限流错误
        elif isinstance(exc, Throttled):
            logger.warning(
                f"用户请求限流 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 等待时间: {exc.wait}秒"
            )
            return Response({
                "code": 429,
                "msg": f"请求过于频繁，请{exc.wait}秒后再试",
                "data": None
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)

        # 服务器内部错误
        else:
            logger.error(
                f"用户操作异常 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {str(exc)}",
                exc_info=exc
            )
            return Response({
                "code": 500,
                "msg": "服务器内部错误",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    """
    切换用户删除状态：如果已删除则恢复，否则删除
    """
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        # 切换删除状态
        instance.is_deleted = not instance.is_deleted
        
        # 如果是删除用户，清理头像图片
        if instance.is_deleted:
            if instance.avatar and not instance.avatar.startswith('http'):
                # 从Image模型中删除头像图片记录
                from apps.file.models import Image
                avatar_path = instance.avatar.replace('/media/', '')
                Image.objects.filter(image=avatar_path).delete()
        
        instance.save()
        return Response({
            "code": 200,
            "msg": "操作成功",
            "data": None
        }, status=status.HTTP_200_OK)

    """
    先序列化前端传过来的数据并验证，验证通过后保存到数据库，在缓存用户信息，之后使用UserDetailSerializer对数据校验后返回
    """
    def get_setting(self, key, default=None):
        """获取系统设置"""
        try:
            from apps.system.models import Setting
            setting = Setting.objects.get(key=key)
            return setting.value
        except Exception:
            return default
    
    def is_email_verification_required(self):
        """检查是否需要邮箱验证"""
        try:
            url = f"{settings.SITE_URL}/api/notification/is_email_verification_required/"
            response = requests.get(url)
            if response.status_code == 200:
                data = response.json()
                return data.get('data', {}).get('required', False)
            return False
        except Exception:
            return False

    @action(["POST"], detail=False, permission_classes=[permissions.AllowAny])
    def register(self, request):
        """用户注册接口"""
        # 检查是否允许注册
        allow_registration = self.get_setting('allow_registration', 'true')
        if allow_registration.lower() != 'true':
            return Response({
                "code": 403,
                "msg": "系统暂不允许注册",
                "data": None
            }, status=status.HTTP_403_FORBIDDEN)

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # 检查是否需要邮箱验证
        email_verification_required = self.is_email_verification_required()
        
        # 保存用户并缓存
        user = serializer.save()
        
        # 如果需要邮箱验证，设置用户为未激活状态
        if email_verification_required and user.email:
            user.is_active = False
            user.save()
            # 发送邮箱验证邮件
            from .tasks import send_email_verification_task
            import secrets
            verification_token = secrets.token_urlsafe(32)
            # 保存验证令牌到用户表
            user.email_verification_token = verification_token
            user.save()
            # 异步发送验证邮件
            send_email_verification_task.delay(user.id, verification_token)
            
        user_data = UserDetailSerializer(user).data
        cache_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{user.id}"
        cache.set(cache_key, user_data, CACHE_CONFIG["USER_DETAIL_TTL"])

        logger.info(f"用户注册成功 | 手机号: {user.phone} | 用户ID: {user.id}")
        
        # 根据是否需要邮箱验证返回不同的消息
        if email_verification_required and user.email:
            return Response({
                "code": 201,
                "msg": "注册成功，请查收邮箱验证邮件",
                "data": user_data
            }, status=status.HTTP_201_CREATED)
        else:
            return Response({
                "code": 201,
                "msg": "注册成功",
                "data": user_data
            }, status=status.HTTP_201_CREATED)

    """
    从token里解析获得用户id，先读取缓存查看是否有用户信息，若无，则先从数据库中查询再缓存，返回给用户。
    """
    @action(["GET","PATCH"], detail=False, permission_classes=[permissions.IsAuthenticated])
    def me(self, request):
        """获取当前登录用户信息（带缓存）"""
        user_id = request.user.id
        cache_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{user_id}"

        # 优先读取缓存
        cached_data = cache.get(cache_key)
        if cached_data:
            logger.debug(f"用户信息缓存命中 | 用户ID: {user_id}")
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })

        # 缓存未命中，查询数据库并缓存
        data = UserDetailSerializer(request.user).data
        cache.set(cache_key, data, CACHE_CONFIG["USER_DETAIL_TTL"])

        logger.debug(f"用户信息缓存更新 | 用户ID: {user_id}")
        return Response({
            "code": 200,
            "msg": "success",
            "data": data
        })
    """
    获得当前用户，旧密码和新密码，先对密码做各种校验，之后更新密码清理缓存，拉黑旧token,在删除浏览器cookie的token，返回响应。
    """
    @action(["PATCH"], detail=False, permission_classes=[permissions.IsAuthenticated])
    def change_password(self, request):
        """修改密码接口（增强密码复杂度校验）"""
        user = request.user
        old_pwd = request.data.get("old_password", "").strip()
        new_pwd = request.data.get("new_password", "").strip()
        confirm_pwd = request.data.get("confirm_password", "").strip()

        # 1. 空值校验
        if not all([old_pwd, new_pwd, confirm_pwd]):
            return Response({
                "code": 400,
                "msg": "请填写所有密码字段",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        # 2. 两次密码一致性校验
        if new_pwd != confirm_pwd:
            return Response({
                "code": 400,
                "msg": "两次密码不一致",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        # 3. 原密码正确性校验
        if not user.check_password(old_pwd):
            return Response({
                "code": 400,
                "msg": "原密码错误",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        # 4. 密码复杂度校验（新增）
        if len(new_pwd) < CACHE_CONFIG["PASSWORD_MIN_LENGTH"]:
            return Response({
                "code": 400,
                "msg": f"密码长度不能少于{CACHE_CONFIG['PASSWORD_MIN_LENGTH']}位",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        if not re.match(CACHE_CONFIG["PASSWORD_REGEX"], new_pwd):
            return Response({
                "code": 400,
                "msg": "密码必须包含字母和数字",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        # 5. 禁止与原密码相同（新增）
        if new_pwd == old_pwd:
            return Response({
                "code": 400,
                "msg": "新密码不能与原密码相同",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        # 修改密码核心逻辑
        user.set_password(new_pwd)
        user.save(update_fields=["password", "updated_at"])

        # 清理缓存和登录状态锁
        cache.delete(f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{user.id}")
        cache.delete(f"{CACHE_CONFIG['USER_CACHE_PREFIX']}login_status_lock:{user.phone}")

        # 拉黑旧的refresh_token（增强异常处理）
        refresh_token = request.COOKIES.get("refresh_token")
        if refresh_token:
            try:
                RefreshToken(refresh_token).blacklist()
                logger.info(f"用户修改密码，旧Token已拉黑 | 用户ID: {user.id}")
            except TokenError as e:
                logger.warning(f"拉黑Token失败 | 用户ID: {user.id} | 原因: {str(e)}")
            except AttributeError:
                logger.warning(f"SimpleJWT未配置黑名单 | 用户ID: {user.id}")

        # 构造响应（删除Cookie，要求重新登录）
        response = Response({
            "code": 200,
            "msg": "密码修改成功，请重新登录",
            "data": {"need_re_login": True}
        }, status=status.HTTP_200_OK)
        response.delete_cookie('access_token', path='/')
        response.delete_cookie('refresh_token', path='/')

        logger.info(f"用户密码修改成功 | 用户ID: {user.id}")
        return response
    """
    从token中解析用户id，查询用户信息，先拉黑token，再清理缓存，之后清理cookie里的token,返回响应
    """
    @action(["POST"], detail=False, permission_classes=[permissions.IsAuthenticated])
    def logout(self, request):
        """用户登出接口"""
        user = request.user
        phone = user.phone
        login_lock_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}login_status_lock:{phone}"
        refresh_token = request.COOKIES.get("refresh_token")

        # 拉黑refresh_token（完善异常处理）
        token_blacklisted = False
        if refresh_token:
            try:
                RefreshToken(refresh_token).blacklist()
                token_blacklisted = True
                logger.info(f"用户refresh_token已拉黑 | 用户ID: {user.id}")
            except TokenError as e:
                logger.warning(f"Token已失效/过期 | 用户ID: {user.id} | 原因: {str(e)}")
            except AttributeError:
                logger.warning(f"SimpleJWT未配置黑名单，跳过Token拉黑 | 用户ID: {user.id}")

        # 清理缓存
        cache.delete(f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{user.id}")
        cache.delete(login_lock_key)

        # 构造响应（删除Cookie）
        response = Response({
            "code": 200,
            "msg": "登出成功",
            "data": {"token_blacklisted": token_blacklisted}
        }, status=status.HTTP_200_OK)
        response.delete_cookie('access_token', path='/')
        response.delete_cookie('refresh_token', path='/')

        logger.info(f"用户登出成功 | 用户ID: {user.id} | 手机号: {phone}")
        return response

    @action(["POST"], detail=False, permission_classes=[permissions.IsAuthenticated])
    def deactivate_account(self, request):
        """注销账号（禁用账号）"""
        user = request.user
        phone = user.phone

        # 禁用账号（记录注销时间）
        user.is_active = False
        user.updated_at = timezone.now()
        user.save(update_fields=["is_active", "updated_at"])
        logger.info(f"用户账号已禁用 | 用户ID: {user.id} | 手机号: {phone}")

        # 拉黑refresh_token
        refresh_token = request.COOKIES.get("refresh_token")
        token_blacklisted = False
        if refresh_token:
            try:
                RefreshToken(refresh_token).blacklist()
                token_blacklisted = True
            except (TokenError, AttributeError) as e:
                logger.warning(f"拉黑Token失败 | 用户ID: {user.id} | 原因: {str(e)}")

        # 清理缓存
        cache.delete(f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{user.id}")
        cache.delete(f"{CACHE_CONFIG['USER_CACHE_PREFIX']}login_status_lock:{phone}")

        # 构造响应（删除Cookie）
        response = Response({
            "code": 200,
            "msg": "账号注销成功，账号已禁用",
            "data": {"token_blacklisted": token_blacklisted}
        }, status=status.HTTP_200_OK)
        response.delete_cookie('access_token', path='/')
        response.delete_cookie('refresh_token', path='/')

        logger.info(f"用户注销流程完成 | 用户ID: {user.id} | 手机号: {phone}")
        return response

    @action(["PATCH"], detail=False, permission_classes=[permissions.IsAuthenticated])
    def update_profile(self, request):
        """修改个人资料：昵称、头像、简介、性别"""
        user = request.user
        serializer = UserUpdateProfileSerializer(
            instance=user,
            data=request.data,
            partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        # 清理缓存
        cache.delete(f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{user.id}")

        logger.info(f"用户资料更新 | ID: {user.id} | 昵称: {user.nickname}")
        return Response({
            "code": 200,
            "msg": "资料更新成功",
            "data": UserDetailSerializer(user).data
        })

    @action(methods=['post'], detail=False, permission_classes=[permissions.IsAuthenticated])
    def upload_avatar(self, request):
        """上传用户头像"""
        file = request.FILES.get('file')
        if not file:
            return Response({
                "code": 400,
                "msg": "请选择文件",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 验证文件类型
        if not file.content_type.startswith('image/'):
            return Response({
                "code": 400,
                "msg": "只能上传图片文件",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 生成唯一文件名（避免中文和空格问题）
        # 提取文件扩展名
        ext = os.path.splitext(file.name)[1].lower()
        # 生成安全的文件名：UUID + 时间戳 + 扩展名
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        filename = f"{uuid.uuid4().hex}_{timestamp}{ext}"
        file_path = f"user_avatars/{filename}"
        
        # 保存文件
        try:
            default_storage.save(file_path, ContentFile(file.read()))
            # 返回本地地址URL
            file_url = f"/media/{file_path}"
            
            # 创建Image模型记录
            from apps.file.models import Image
            image = Image.objects.create(
                image=file_path,
                name=file.name,
                category="用户头像",
                size=file.size,
                width=0,  # 可以稍后通过图像处理库获取
                height=0,  # 可以稍后通过图像处理库获取
                file_type=file.content_type
            )
            
            # 更新用户头像
            user = request.user
            user.avatar = file_url
            user.save(update_fields=["avatar", "updated_at"])
            
            # 清理缓存
            cache.delete(f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{user.id}")
            
            return Response({
                "code": 200,
                "msg": "上传成功",
                "data": {"url": file_url, "image_id": image.id}
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"上传头像失败: {str(e)}")
            return Response({
                "code": 500,
                "msg": "上传失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    



class LoginView(APIView):
    """自定义登录接口（带限流+重复请求拦截）"""
    permission_classes = [permissions.AllowAny]
    serializer_class = CustomTokenObtainPairSerializer
    throttle_classes = [LoginRateThrottle]

    def handle_exception(self, exc):
        """登录接口统一异常处理"""
        if isinstance(exc, Throttled):
            return Response({
                "code": 429,
                "msg": f"登录请求过于频繁，请{exc.wait}秒后再试",
                "data": None
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)
        elif isinstance(exc, serializers.ValidationError):
            msg = exc.detail.get("detail", "手机号或密码错误")
            logger.warning(f"登录验证失败 | 原因: {msg} | IP: {self.request.META.get('REMOTE_ADDR')}")
            return Response({
                "code": 401,
                "msg": msg,
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        else:
            logger.error(
                f"登录异常 | IP: {self.request.META.get('REMOTE_ADDR')} | 错误: {str(exc)}",
                exc_info=True
            )
            return Response({
                "code": 500,
                "msg": "服务器内部错误",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def post(self, request):
        phone = request.data.get('phone', '').strip()

        # 手机号空值校验
        if not phone:
            return Response({
                "code": 400,
                "msg": "手机号不能为空",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        # 重复请求拦截
        req_lock_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}login_req_lock:{phone}"
        login_lock_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}login_status_lock:{phone}"

        # 短时间重复提交拦截
        if cache.get(req_lock_key):
            logger.warning(f"短时间重复登录拦截 | 手机号: {phone} | IP: {request.META.get('REMOTE_ADDR')}")
            return Response({
                "code": 400,
                "msg": "请勿重复提交登录请求，请5秒后再试",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        # 已登录状态拦截
        if cache.get(login_lock_key):
            logger.warning(f"重复登录拦截 | 手机号: {phone} | IP: {request.META.get('REMOTE_ADDR')}")
            return Response({
                "code": 400,
                "msg": "该账号已登录，无需重复登录",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)

        # 设置请求锁
        cache.set(req_lock_key, 1, CACHE_CONFIG["LOGIN_REQ_LOCK_TTL"])

        try:
            # 验证登录信息
            serializer = self.serializer_class(data=request.data)
            serializer.is_valid(raise_exception=True)

            # 获取Token和用户信息
            access_token = serializer.validated_data.get('access')
            refresh_token = serializer.validated_data.get('refresh')
            user_id = serializer.validated_data.get('user_id')

            if not access_token or not refresh_token:
                logger.warning(f"Token生成失败 | 用户ID: {user_id} | 手机号: {phone}")
                return Response({
                    "code": 500,
                    "msg": "登录失败，Token生成异常",
                    "data": None
                }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

            # 设置登录状态锁
            cache.set(login_lock_key, user_id, CACHE_CONFIG["LOGIN_STATUS_LOCK_TTL"])

            # 构造Cookie参数（完善配置）
            cookie_kwargs = {
                'httponly': True,
                'secure': not settings.DEBUG,
                'samesite': 'Lax' if settings.DEBUG else 'Strict',
                'path': '/',
                'domain': getattr(settings, 'SESSION_COOKIE_DOMAIN', None),
            }

            # 构造响应
            response = Response({
                "code": 200,
                "msg": "登录成功",
                "data": {
                    "user_id": user_id,
                    "nickname": serializer.validated_data.get('nickname', ''),
                    "phone": phone
                }
            }, status=status.HTTP_200_OK)

            # 设置Token Cookie
            response.set_cookie('access_token', access_token, max_age=3600, **cookie_kwargs)
            response.set_cookie('refresh_token', refresh_token, max_age=86400 * 7, **cookie_kwargs)

            # 记录登录日志（增强信息）
            try:
                login_ip = get_client_ip(request) or '未知IP'
            except Exception:
                login_ip = request.META.get('REMOTE_ADDR', '未知IP')
            user_agent = request.META.get('HTTP_USER_AGENT', '未知设备')
            logger.info(
                f"用户登录成功 | ID: {user_id} | 手机号: {phone} | IP: {login_ip} | 设备: {user_agent[:100]}"
            )

            # 创建登录记录
            try:
                user = User.objects.get(id=user_id)
                UserLoginRecord.objects.create(
                    user=user,
                    ip_address=login_ip,
                    user_agent=user_agent,
                    is_success=True
                )
            except User.DoesNotExist:
                logger.warning(f"创建登录记录失败：用户不存在 | 用户ID: {user_id}")

            return response

        finally:
            # 确保请求锁释放
            cache.delete(req_lock_key)


class RefreshTokenView(BaseTokenRefreshView):
    """自定义Token刷新接口"""
    throttle_classes = []

    def handle_exception(self, exc):
        """Token刷新统一异常处理"""
        if isinstance(exc, TokenError):
            logger.warning(f"Token刷新失败 | 原因: {str(exc)} | IP: {self.request.META.get('REMOTE_ADDR')}")
            return Response({
                "code": 401,
                "msg": "refresh_token已过期或无效，请重新登录",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        else:
            logger.error(
                f"Token刷新异常 | IP: {self.request.META.get('REMOTE_ADDR')} | 错误: {str(exc)}",
                exc_info=True
            )
            return Response({
                "code": 500,
                "msg": "Token刷新失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def post(self, request, *args, **kwargs):
        """刷新Token核心逻辑"""
        # 优先从Cookie读取refresh_token
        refresh_token = request.COOKIES.get('refresh_token')
        if refresh_token:
            request.data['refresh'] = refresh_token
        elif not request.data.get('refresh'):
            logger.warning(f"Token刷新失败 | 无refresh_token | IP: {request.META.get('REMOTE_ADDR')}")
            return Response({
                "code": 401,
                "msg": "未检测到refresh_token，请先登录",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)

        # 调用父类方法刷新Token
        response = super().post(request, *args, **kwargs)

        if response.status_code == status.HTTP_200_OK:
            # 提取新的access_token并设置Cookie
            access_token = response.data.pop('access', None)
            if access_token:
                cookie_kwargs = {
                    'httponly': True,
                    'secure': not settings.DEBUG,
                    'samesite': 'Lax' if settings.DEBUG else 'Strict',
                    'path': '/',
                    'domain': getattr(settings, 'SESSION_COOKIE_DOMAIN', None),
                }
                token_expiry = getattr(settings, 'SIMPLE_JWT', {}).get('ACCESS_TOKEN_LIFETIME', 3600)
                if hasattr(token_expiry, 'total_seconds'):
                    token_expiry = int(token_expiry.total_seconds())

                response.set_cookie(
                    key='access_token',
                    value=access_token,
                    max_age=token_expiry,
                    **cookie_kwargs
                )
                logger.info(f"Token刷新成功 | IP: {request.META.get('REMOTE_ADDR')}")

            # 标准化响应格式
            response.data = {
                "code": 200,
                "msg": "Token刷新成功",
                "data": response.data
            }

        return response