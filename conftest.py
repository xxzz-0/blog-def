"""pytest 全局夹具

注册/登录都走真实 HTTP 接口（不 mock），登录后把返回的 JWT 塞回 Cookie，
与前端真实调用链一致。
"""
import pytest
from rest_framework.test import APIClient

from apps.user.models import User
from utils.cache_config import CACHE_CONFIG

DEFAULT_PASSWORD = "Passw0rd123"


@pytest.fixture(autouse=True)
def _clean_cache():
    """每个测试结束后清空缓存：限流计数 / 登录锁 / 业务缓存不跨用例串扰"""
    yield
    from django.core.cache import cache

    cache.clear()


def make_user(phone="13800000001", nickname="测试用户", password=DEFAULT_PASSWORD, **extra):
    return User.objects.create_user(phone=phone, nickname=nickname, password=password, **extra)


def login(client, phone, password=DEFAULT_PASSWORD):
    """走真实登录接口：先种登录验证码（登录必须验证码），再把 access_token 塞回 Cookie"""
    from django.core.cache import cache

    code = "123456"
    cache.set(f"{CACHE_CONFIG['USER_CACHE_PREFIX']}login_code:{phone}", code, 300)
    res = client.post(
        "/api/login/",
        {"phone": phone, "password": password, "code": code},
        format="json",
    )
    assert res.status_code == 200, f"登录失败: {res.data}"
    client.cookies["access_token"] = res.cookies["access_token"].value
    return res


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def user(db):
    return make_user()


@pytest.fixture
def auth_client(user):
    client = APIClient()
    login(client, user.phone)
    return client


@pytest.fixture
def staff_user(db):
    return make_user(phone="13900000001", nickname="管理员", is_staff=True, is_superuser=True)


@pytest.fixture
def staff_client(staff_user):
    client = APIClient()
    login(client, staff_user.phone)
    return client
