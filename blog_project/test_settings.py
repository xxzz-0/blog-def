"""测试专用配置

继承生产 settings，只替换外部依赖，保证测试：
1. 不依赖 MySQL / Redis / RabbitMQ / 宿主机 AI 服务
2. 不污染生产数据与缓存
3. 不因 SECURE_SSL_REDIRECT 等生产安全项导致测试客户端被 301 重定向
"""
import os
import tempfile

from .settings import *

DEBUG = True

# 1) 测试库用 sqlite 内存库：不碰真实 MySQL，也不需要建 test_ 数据库的权限
#    SERIALIZE=False：跳过建库后的全库序列化（rag app 的 migrations 是空的，
#    全新库上没有 rag_session 表，序列化会报 no such table；测试用事务回滚，用不到序列化）
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
        "TEST": {"SERIALIZE": False},
    }
}

# 2) 缓存用本地内存：不连 Redis，不污染生产缓存
#    （视图里大量使用 django-redis 的 delete_pattern，LocMemCache 没有该方法，
#     所以用 utils.test_cache.PatternLocMemCache 补齐，行为与生产一致）
CACHES = {
    "default": {
        "BACKEND": "utils.test_cache.PatternLocMemCache",
        "LOCATION": "test-cache",
        "KEY_PREFIX": "blog:cache:",
    }
}

# 3) Whoosh 搜索索引写到系统临时目录，不污染项目目录
HAYSTACK_CONNECTIONS = {
    "default": {
        "ENGINE": "haystack.backends.whoosh_backend.WhooshEngine",
        "PATH": os.path.join(tempfile.gettempdir(), "blog_haystack_test_index"),
    }
}

# 4) Celery 任务同步执行，不连 RabbitMQ（本套测试本身不触发任务，双保险）
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

# 5) 生产安全项只在 DEBUG=False 分支写入，但 settings 模块级变量已经存在，
#    必须在这里显式还原，否则测试客户端请求会被 301 到 https
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
SIMPLE_JWT["AUTH_COOKIE_SECURE"] = False
