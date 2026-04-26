# common/authentication.py
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.tokens import UntypedToken
from rest_framework_simplejwt.exceptions import InvalidToken, AuthenticationFailed
from django.conf import settings
from django.utils.translation import gettext_lazy as _


class CookieJWTAuthentication(JWTAuthentication):
    """
    从Cookie中提取JWT Token的认证类
    优先从Cookie取token，取不到再从Header取
    兼容Token过期/无效场景，不直接抛异常（返回None，让视图自己处理）
    """

    def authenticate(self, request):
        raw_token = None

        # 1. 从Cookie提取access_token
        access_token = request.COOKIES.get(settings.SIMPLE_JWT['AUTH_COOKIE'])

        # 2. 如果Cookie没有，从Header提取（兼容Bearer Token）
        if access_token:
            raw_token = access_token.encode('utf-8')
        else:
            header = self.get_header(request)
            if header is not None:
                raw_token = self.get_raw_token(header)

        # 3. 无Token直接返回None（匿名用户）
        if raw_token is None:
            return None

        # 4. 验证Token（兼容过期/无效场景，不抛异常）
        try:
            validated_token = self.get_validated_token(raw_token)
        except InvalidToken:
            # Token过期/无效，返回None（不抛异常，让视图层处理）
            return None
        except Exception as e:
            # 其他Token解析异常，也返回None，不抛异常
            return None

        # 5. 获取用户
        try:
            user = self.get_user(validated_token)
        except Exception as e:
            # 用户获取失败，返回None，不抛异常
            return None

        return (user, validated_token)