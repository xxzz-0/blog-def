from rest_framework import serializers
from django.contrib.auth.hashers import check_password  # 新增：手动密码校验
from common.serializers import BaseModelSerializer
from .models import User
from django.db import IntegrityError
from rest_framework_simplejwt.tokens import RefreshToken  # 新增：手动生成Token

# 数据脱敏工具函数
def mask_phone(phone):
    """对手机号进行脱敏处理，只显示前三位和后四位"""
    if phone and len(phone) == 11:
        return phone[:3] + '****' + phone[-4:]
    return phone

def mask_email(email):
    """对邮箱进行脱敏处理，只显示用户名部分"""
    if email and '@' in email:
        username, domain = email.split('@')
        if len(username) <= 3:
            return username + '***@' + domain
        return username[:3] + '***@' + domain
    return email


class UserSimpleSerializer(BaseModelSerializer):
    display_name = serializers.CharField(source="get_short_name", read_only=True)
    gender_text = serializers.CharField(source="get_gender_display", read_only=True)
    phone = serializers.SerializerMethodField(read_only=True)
    email = serializers.SerializerMethodField(read_only=True)

    def get_phone(self, obj):
        return mask_phone(obj.phone)

    def get_email(self, obj):
        return mask_email(obj.email)

    class Meta(BaseModelSerializer.Meta):
        model = User
        fields = BaseModelSerializer.Meta.fields + [
            "username", "phone", "nickname", "avatar", "display_name", "gender", "gender_text", 
            "email", "email_verified", "is_staff", "is_active", "is_deleted"
        ]
        extra_kwargs = {
            **BaseModelSerializer.Meta.extra_kwargs,
            "nickname": {"label": "昵称"},
            "avatar": {"read_only": True, "label": "头像"},
            "gender": {"label": "性别"},
            "gender_text": {"label": "性别说明"},
            "email_verified": {"read_only": True, "label": "邮箱是否已验证"},
            "is_staff": {"label": "是否管理员"},
            "is_active": {"label": "账号状态"},
            "is_deleted": {"read_only": True, "label": "是否已删除"}
        }


class UserDetailSerializer(BaseModelSerializer):
    gender_text = serializers.CharField(source="get_gender_display", read_only=True)
    full_name = serializers.CharField(source="get_full_name", read_only=True)
    article_count = serializers.IntegerField(source="articles.count", read_only=True)
    comment_count = serializers.IntegerField(source="comments.count", read_only=True)
    phone = serializers.SerializerMethodField(read_only=True)

    def get_phone(self, obj):
        return mask_phone(obj.phone)

    class Meta(BaseModelSerializer.Meta):
        model = User
        fields = BaseModelSerializer.Meta.fields + [
            "username", "phone", "nickname", "avatar", "gender", "gender_text",
            "full_name", "is_active", "is_staff", "is_deleted", "article_count", "comment_count", "intro", "email", "email_verified"
        ]
        extra_kwargs = {
            **BaseModelSerializer.Meta.extra_kwargs,
            "username": {"label": "用户名"},
            "is_active": {"label": "账号状态"},
            "is_staff": {"label": "是否管理员"},
            "is_deleted": {"read_only": True, "label": "是否已删除"},
            "article_count": {"label": "发布文章数"},
            "comment_count": {"label": "发布评论数"},
            "email_verified": {"read_only": True, "label": "邮箱是否已验证"}
        }


class UserRegisterSerializer(BaseModelSerializer):
    password = serializers.CharField(
        write_only=True,
        min_length=6,
        max_length=20,
        label="密码",
        error_messages={
            "min_length": "密码长度不能少于6位",
            "max_length": "密码长度不能超过20位"
        }
    )
    password_confirm = serializers.CharField(write_only=True, label="确认密码")
    gender = serializers.ChoiceField(
        choices=[(0, "男"), (1, "女"), (2, "未知")],
        required=True,
        label="性别",
        error_messages={
            "required": "性别为必填项",
            "invalid_choice": "性别值无效，请选择0（男）、1（女）、2（未知）"
        }
    )
    avatar = serializers.URLField(
        required=False,
        allow_null=True,
        label="头像",
        help_text="请输入有效的图片URL（支持jpg/png/gif）",
        error_messages={
            "invalid": "请输入有效的图片URL"
        }
    )

    class Meta(BaseModelSerializer.Meta):
        model = User
        fields = ["phone", "password", "password_confirm", "nickname", "gender", "avatar", "email"]
        extra_kwargs = {
            **BaseModelSerializer.Meta.extra_kwargs,
            "phone": {
                "required": True,
                "label": "手机号",
                "error_messages": {
                    "required": "手机号为必填项"
                }
            },
            "nickname": {"required": False, "label": "昵称"},
            "email": {"required": False, "label": "邮箱", "allow_blank": True, "allow_null": True}
        }

    def validate(self, attrs):
        password = attrs.get("password")
        password_confirm = attrs.pop("password_confirm")
        if password != password_confirm:
            raise serializers.ValidationError({"password_confirm": "两次输入的密码不一致"})

        phone = attrs.get("phone")
        if not (phone and len(phone) == 11 and phone.isdigit()):
            raise serializers.ValidationError({"phone": "请输入有效的11位手机号"})

        if User.objects.filter(phone=phone, is_active=True).exists():
            raise serializers.ValidationError({"phone": "该手机号已注册，请直接登录"})

        return attrs

    def create(self, validated_data):
        try:
            user = User.objects.create_user(
                username=validated_data.get("phone"),
                phone=validated_data.get("phone"),
                nickname=validated_data.get("nickname"),
                gender=validated_data.get("gender"),
                avatar=validated_data.get("avatar"),
                email=validated_data.get("email"),
                password=validated_data.get("password")
            )
            return user
        except IntegrityError:
            raise serializers.ValidationError({"phone": "该手机号已注册，请直接登录"})


# 🔥 彻底重写登录序列化器：手动校验密码+生成Token，不抛DRF原生异常
class CustomTokenObtainPairSerializer(serializers.Serializer):
    phone = serializers.CharField(required=True, label="手机号")
    password = serializers.CharField(required=True, label="密码")
    code = serializers.CharField(required=True, label="验证码")

    def validate(self, attrs):
        """
        手动校验逻辑：
        1. 校验手机号是否存在
        2. 校验账号是否激活
        3. 手动校验密码
        4. 校验验证码
        5. 手动生成Token
        """
        phone = attrs.get("phone")
        password = attrs.get("password")
        code = attrs.get("code")

        # 1. 基础校验
        if not phone:
            raise serializers.ValidationError({"phone": "手机号为必填项"})
        if not password:
            raise serializers.ValidationError({"password": "密码为必填项"})
        if not code:
            raise serializers.ValidationError({"code": "验证码为必填项"})

        # 2. 检查用户是否存在
        try:
            user = User.objects.get(phone=phone)
        except User.DoesNotExist:
            raise serializers.ValidationError({"detail": "该手机号未注册，请先注册"})

        # 3. 检查账号是否激活
        if not user.is_active:
            raise serializers.ValidationError({"detail": "该账号已被禁用/注销，请联系管理员"})

        # 4. 手动校验密码（核心：不触发DRF的AuthenticationFailed）
        if not check_password(password, user.password):
            raise serializers.ValidationError({"detail": "密码错误，请重新输入"})

        # 5. 校验验证码
        from django.core.cache import cache
        from utils.cache_config import CACHE_CONFIG
        cache_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}login_code:{phone}"
        cached_code = cache.get(cache_key)
        if not cached_code:
            raise serializers.ValidationError({"detail": "验证码已过期，请重新获取"})
        if code != cached_code:
            raise serializers.ValidationError({"detail": "验证码错误，请重新输入"})
        # 验证码验证成功后清除缓存
        cache.delete(cache_key)

        # 6. 手动生成Token（绕开SimpleJWT的默认校验）
        refresh = RefreshToken.for_user(user)
        data = {
            'refresh': str(refresh),
            'access': str(refresh.access_token),
            'user_id': user.id,
            'nickname': user.nickname,
            'phone': user.phone,
            'is_active': user.is_active
        }

        return data

class UserUpdateProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            "nickname",
            "avatar",
            "intro",
            "gender",
            "email"
        ]
        extra_kwargs = {
            "nickname": {"required": False, "allow_blank": True},
            "avatar": {"required": False, "allow_blank": True, "allow_null": True},
            "intro": {"required": False, "allow_blank": True, "allow_null": True},
            "gender": {"required": False},
            "email": {"required": False, "allow_blank": True, "allow_null": True},
        }


class UserResetPasswordSerializer(serializers.Serializer):
    """密码重置序列化器"""
    phone = serializers.CharField(
        required=True,
        label="手机号",
        error_messages={
            "required": "手机号为必填项"
        }
    )
    code = serializers.CharField(
        required=True,
        label="验证码",
        error_messages={
            "required": "验证码为必填项"
        }
    )
    new_password = serializers.CharField(
        required=True,
        min_length=8,
        label="新密码",
        error_messages={
            "required": "新密码为必填项",
            "min_length": "密码长度不能少于8位"
        }
    )
    confirm_password = serializers.CharField(
        required=True,
        label="确认密码",
        error_messages={
            "required": "确认密码为必填项"
        }
    )

    def validate(self, attrs):
        """验证数据"""
        phone = attrs.get("phone")
        code = attrs.get("code")
        new_password = attrs.get("new_password")
        confirm_password = attrs.get("confirm_password")

        # 1. 验证手机号格式
        if not (phone and len(phone) == 11 and phone.isdigit()):
            raise serializers.ValidationError({"phone": "请输入有效的11位手机号"})

        # 2. 验证两次密码是否一致
        if new_password != confirm_password:
            raise serializers.ValidationError({"confirm_password": "两次输入的密码不一致"})

        # 3. 验证密码复杂度
        import re
        if not re.match(r'^(?=.*[a-zA-Z])(?=.*\d).+$', new_password):
            raise serializers.ValidationError({"new_password": "密码必须包含字母和数字"})

        # 4. 验证用户是否存在
        try:
            user = User.objects.get(phone=phone, is_active=True)
        except User.DoesNotExist:
            raise serializers.ValidationError({"phone": "该手机号未注册"})

        # 5. 验证验证码
        from django.core.cache import cache
        from utils.cache_config import CACHE_CONFIG
        cache_key = f"{CACHE_CONFIG['USER_CACHE_PREFIX']}reset_code:{phone}"
        cached_code = cache.get(cache_key)
        if not cached_code:
            raise serializers.ValidationError({"code": "验证码已过期，请重新获取"})
        if code != cached_code:
            raise serializers.ValidationError({"code": "验证码错误，请重新输入"})

        return attrs