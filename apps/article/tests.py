"""文章模块 API 测试：发布 / 列表 / 分类权限"""
import pytest
from rest_framework import status

from apps.article.models import Article, Category

pytestmark = pytest.mark.django_db

ARTICLES_URL = "/api/articles/"
CATEGORIES_URL = "/api/categories/"


class TestArticleCreate:
    """发布文章"""

    def test_create_article_success(self, auth_client, user):
        res = auth_client.post(
            ARTICLES_URL,
            {
                "title": "pytest 自动化测试文章",
                "content": "这是正文内容",
                "tags": "测试",
                "status": "published",
            },
            format="json",
        )
        assert res.status_code == status.HTTP_200_OK, res.data
        assert res.data["code"] == 200
        article = Article.objects.get(user=user, title="pytest 自动化测试文章")
        assert article.is_audit is True  # 无违规词自动过审

    def test_create_requires_login(self, api_client):
        res = api_client.post(
            ARTICLES_URL,
            {"title": "匿名用户发文章测试", "content": "正文"},
            format="json",
        )
        assert res.status_code == status.HTTP_401_UNAUTHORIZED

    def test_create_title_too_short_rejected(self, auth_client):
        res = auth_client.post(
            ARTICLES_URL,
            {"title": "短", "content": "正文", "status": "published"},
            format="json",
        )
        assert res.status_code == status.HTTP_400_BAD_REQUEST


class TestArticleList:
    """文章列表（匿名可看）"""

    def test_anonymous_can_list_published_articles(self, api_client, auth_client):
        auth_client.post(
            ARTICLES_URL,
            {
                "title": "会被列表检索到的文章",
                "content": "正文内容",
                "tags": "测试",
                "status": "published",
            },
            format="json",
        )
        res = api_client.get(ARTICLES_URL)
        assert res.status_code == status.HTTP_200_OK
        assert res.data["code"] == 200
        assert res.data["data"]["count"] >= 1

    def test_list_empty_when_no_articles(self, api_client):
        res = api_client.get(ARTICLES_URL)
        assert res.status_code == status.HTTP_200_OK
        assert res.data["data"]["count"] == 0


class TestCategory:
    """分类接口（写操作仅管理员）"""

    def test_staff_can_create_category(self, staff_client):
        res = staff_client.post(CATEGORIES_URL, {"name": "测试分类"}, format="json")
        assert res.status_code == status.HTTP_200_OK
        assert Category.objects.filter(name="测试分类").exists()

    def test_normal_user_cannot_create_category(self, auth_client):
        res = auth_client.post(CATEGORIES_URL, {"name": "普通用户分类"}, format="json")
        assert res.status_code == status.HTTP_403_FORBIDDEN
