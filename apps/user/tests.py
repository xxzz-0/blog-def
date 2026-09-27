"""用户模块 API 测试：注册 / 登录 / 登录状态 / 个人信息

运行方式（项目根目录）：python -m pytest apps/user/tests.py -v
"""
import pytest
from django.core.cache import cache
from rest_framework import status

from apps.user.models import User
from utils.cache_config import CACHE_CONFIG

pytestmark = pytest.mark.django_db

REGISTER_URL = "/api/user/users/register/"
LOGIN_URL = "/api/login/"
CHECK_LOGIN_URL = "/api/check-login/"
ME_URL = "/api/user/users/me/"


def register_data(phone="13800000001", **overrides):
    data = {
        "phone": phone,
        "password": "Passw0rd123",
        "password_confirm": "Passw0rd123",
        "nickname": "测试用户",
        "gender": 0,
    }
    data.update(overrides)
    return data


def seed_login_code(phone, code="123456"):
    """登录必须短信验证码，测试直接种进缓存（模拟 SmsCodeView 发码后的缓存状态）"""
    cache.set(f"{CACHE_CONFIG['USER_CACHE_PREFIX']}login_code:{phone}", code, 300)


class TestRegister:
    """注册接口"""

    def test_register_success(self, api_client):
        res = api_client.post(REGISTER_URL, register_data(), format="json")
        assert res.status_code == status.HTTP_201_CREATED
        assert res.data["code"] == 201
        assert User.objects.filter(phone="13800000001").exists()

    def test_register_duplicate_phone_rejected(self, api_client, user):
        res = api_client.post(REGISTER_URL, register_data(user.phone), format="json")
        assert res.status_code == status.HTTP_400_BAD_REQUEST

    def test_register_password_mismatch_rejected(self, api_client):
        res = api_client.post(
            REGISTER_URL,
            register_data("13700000001", password_confirm="Diff12345"),
            format="json",
        )
        assert res.status_code == status.HTTP_400_BAD_REQUEST


class TestLogin:
    """登录接口（手机号 + 密码 + 短信验证码）"""

    def test_login_success_sets_cookie(self, api_client, user):
        seed_login_code(user.phone)
        res = api_client.post(
            LOGIN_URL,
            {"phone": user.phone, "password": "Passw0rd123", "code": "123456"},
            format="json",
        )
        assert res.status_code == status.HTTP_200_OK
        assert "access_token" in res.cookies
        assert "refresh_token" in res.cookies

    def test_login_wrong_code_rejected(self, api_client, user):
        seed_login_code(user.phone)
        res = api_client.post(
            LOGIN_URL,
            {"phone": user.phone, "password": "Passw0rd123", "code": "999999"},
            format="json",
        )
        assert res.status_code == status.HTTP_401_UNAUTHORIZED

    def test_login_wrong_password_rejected(self, api_client, user):
        seed_login_code(user.phone)
        res = api_client.post(
            LOGIN_URL,
            {"phone": user.phone, "password": "WrongPass123", "code": "123456"},
            format="json",
        )
        assert res.status_code == status.HTTP_401_UNAUTHORIZED


class TestCheckLogin:
    """登录状态检查接口（CI 健康检查用的就是这个）"""

    def test_anonymous_not_login(self, api_client):
        res = api_client.get(CHECK_LOGIN_URL)
        assert res.status_code == status.HTTP_200_OK
        assert res.data["is_login"] is False

    def test_logged_in_user(self, auth_client, user):
        res = auth_client.get(CHECK_LOGIN_URL)
        assert res.status_code == status.HTTP_200_OK
        assert res.data["is_login"] is True
        assert res.data["user"]["id"] == user.id


class TestMe:
    """当前用户信息接口"""

    def test_me_requires_auth(self, api_client):
        res = api_client.get(ME_URL)
        assert res.status_code == status.HTTP_401_UNAUTHORIZED

    def test_me_returns_profile(self, auth_client, user):
        res = auth_client.get(ME_URL)
        assert res.status_code == status.HTTP_200_OK
        assert res.data["code"] == 200
        assert res.data["data"]["nickname"] == user.nickname
