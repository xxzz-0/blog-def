from pathlib import Path
import os
import pymysql
from datetime import timedelta
import sys

pymysql.version_info = (1, 4, 6, "final", 0)
pymysql.install_as_MySQLdb()

BASE_DIR = Path(__file__).resolve().parent.parent

import environ
env = environ.Env()
env.read_env(os.path.join(BASE_DIR, '.env'))

SECRET_KEY = env.str('SECRET_KEY')
DEBUG = env.bool('DEBUG', default=True)
ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=["*"])

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'django_celery_beat',
    'django_celery_results',
    'django_filters',
    'drf_spectacular',
    'haystack',

    'apps.article',
    'apps.comment',
    'apps.user',
    'apps.notification',
    'apps.common',
    'apps.file',
    'apps.system',
    'apps.rag',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'common.middleware.RequestTimingMiddleware',
]

ROOT_URLCONF = 'blog_project.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'blog_project.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'HOST': env.str('DB_HOST'),
        'PORT': env.int('DB_PORT', default=3306),
        'USER': env.str('DB_USER'),
        'PASSWORD': env.str('DB_PASS'),
        'NAME': env.str('DB_NAME'),
        'OPTIONS': {
            'init_command': 'SET sql_mode="STRICT_TRANS_TABLES"',
            'charset': 'utf8mb4',
            'connect_timeout': 10,
            'read_timeout': 30,
            'write_timeout': 30,
        },
        'CONN_MAX_AGE': 600,
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'zh-hans'
TIME_ZONE = 'Asia/Shanghai'
USE_I18N = False
USE_TZ = True

# 前端地址配置
FRONTEND_HOST = env.str('FRONTEND_HOST', default='https://192.168.142.133')

STATIC_URL = '/static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATICFILES_STORAGE = 'django.contrib.staticfiles.storage.ManifestStaticFilesStorage'

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ======================== Redis 缓存 ========================
redis_host = env.str('REDIS_HOST')
redis_port = env.int('REDIS_PORT', default=6379)
redis_pass = env.str('REDIS_PASS', '')
redis_db_cache = env.int('REDIS_DB_CACHE', default=0)
redis_db_celery = env.int('REDIS_DB_CELERY', default=3)

# ======================== RabbitMQ 配置 ========================
rabbitmq_host = env.str('RABBITMQ_HOST')
rabbitmq_port = env.int('RABBITMQ_PORT', default=5672)
rabbitmq_user = env.str('RABBITMQ_USER')
rabbitmq_pass = env.str('RABBITMQ_PASS')
rabbitmq_vhost = env.str('RABBITMQ_VHOST', default='/')

CACHES = {
    'default': {
        'BACKEND': 'django_redis.cache.RedisCache',
        'LOCATION': f'redis://:{redis_pass}@{redis_host}:{redis_port}/{redis_db_cache}' if redis_pass else f'redis://{redis_host}:{redis_port}/{redis_db_cache}',
        'OPTIONS': {
            'CLIENT_CLASS': 'django_redis.client.DefaultClient',
            'CONNECTION_POOL_KWARGS': {
                'max_connections': 100,
                'socket_timeout': 5,
                'socket_connect_timeout': 5,
                'retry_on_timeout': True,
            },
        },
        'KEY_PREFIX': 'blog:cache:',
    }
}

# ======================== Celery 最终配置（无冗余、无依赖） ========================
# 1. 使用环境变量配置 Broker URL（RabbitMQ）
CELERY_BROKER_URL = f'amqp://{rabbitmq_user}:{rabbitmq_pass}@{rabbitmq_host}:{rabbitmq_port}{rabbitmq_vhost}'

# 任务队列配置
CELERY_TASK_DEFAULT_QUEUE = 'celery'
CELERY_TASK_DEFAULT_EXCHANGE = 'celery'
CELERY_TASK_DEFAULT_ROUTING_KEY = 'celery'

# 2. 使用环境变量配置 Redis 结果存储（无密码时不拼接 AUTH）
CELERY_RESULT_BACKEND = f'redis://:{redis_pass}@{redis_host}:{redis_port}/{redis_db_celery}' if redis_pass else f'redis://{redis_host}:{redis_port}/{redis_db_celery}'

# 3. 连接优化配置（解决超时/重试）
CELERY_BROKER_CONNECTION_RETRY = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_HEARTBEAT = 60
CELERY_BROKER_CONNECTION_TIMEOUT = 30
CELERY_BROKER_POOL_LIMIT = 10

# 4. 基础配置
CELERY_TIMEZONE = TIME_ZONE  # 复用 Django 时区配置，避免重复
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_ACCEPT_CONTENT = ['json']
CELERY_ENABLE_UTC = False
CELERY_RESULT_EXPIRES = 86400
CELERY_WORKER_CONCURRENCY = env.int('CELERY_WORKER_CONCURRENCY', default=4)
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'
CELERY_TASK_TIME_LIMIT = env.int('CELERY_TASK_TIME_LIMIT', default=300)

# 5. 定时任务配置
CELERY_BEAT_SCHEDULE = {
    # 每天凌晨 2 点清理未使用的图片
    'cleanup-unused-images': {
        'task': 'apps.article.task.cleanup_unused_images',
        'schedule': timedelta(days=1),
        'args': (),
    },
    # 每天凌晨 1 点清理缓存
    'clear-expired-cache': {
        'task': 'apps.article.task.clear_expired_cache',
        'schedule': timedelta(days=1),
        'args': (),
    },
    # 每天凌晨 3 点统计文章数据
    'stat-article-data': {
        'task': 'apps.article.task.stat_article_data',
        'schedule': timedelta(days=1),
        'args': (),
    },
    # 每小时预热热点文章
    'preheat-hot-articles': {
        'task': 'apps.article.task.preheat_hot_articles',
        'schedule': timedelta(hours=1),
        'args': (),
    },
    # 每五分钟检查定时发布文章
    'publish-scheduled-articles': {
        'task': 'apps.article.task.publish_scheduled_articles',
        'schedule': timedelta(minutes=5),
        'args': (),
    },
}

# 队列优先级配置
CELERY_TASK_QUEUES = {
    'celery': {
        'exchange': 'celery',
        'exchange_type': 'direct',
        'routing_key': 'celery',
        'queue_arguments': {'x-max-priority': 10},
    },
    'user': {
        'exchange': 'user',
        'exchange_type': 'direct',
        'routing_key': 'user',
        'queue_arguments': {'x-max-priority': 10},
    },
    'article': {
        'exchange': 'article',
        'exchange_type': 'direct',
        'routing_key': 'article',
        'queue_arguments': {'x-max-priority': 10},
    },
    'comment': {
        'exchange': 'comment',
        'exchange_type': 'direct',
        'routing_key': 'comment',
        'queue_arguments': {'x-max-priority': 10},
    },
    'system': {
        'exchange': 'system',
        'exchange_type': 'direct',
        'routing_key': 'system',
        'queue_arguments': {'x-max-priority': 10},
    },
    'high_priority': {
        'exchange': 'high_priority',
        'exchange_type': 'direct',
        'routing_key': 'high_priority',
        'queue_arguments': {'x-max-priority': 10},
    },
}
CELERY_TASK_DEFAULT_QUEUE = 'celery'

# ======================== DRF ========================
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': ('common.authentication.CookieJWTAuthentication',),
    'DEFAULT_PERMISSION_CLASSES': ('rest_framework.permissions.IsAuthenticated',),
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 10,
    'DEFAULT_THROTTLE_CLASSES': [],  # 不启用全局默认，按需在视图指定
    'DEFAULT_THROTTLE_RATES': {
        # 基础限流（可选）
        'anon': '100/minute',
        'user': '1000/minute',

        # 用户模块
        'register': '10/minute',
        'login': '5/minute',
        'sensitive_operation': '5/hour',
        'relaxed': '100/minute',

        # 文章模块
        'article_like_collect': '20/minute',
        'category_operation': '10/hour',
        'article_create': '5/minute',

        # 评论模块
        'comment': '60/minute',
        'comment_report': '5/hour',
        'comment_create': '10/minute',
        'comment_like': '30/minute',

        # RAG 问答模块（LLM 调用较重，限制每分钟 10 次）
        'rag_ask': '10/minute',
    },
    'EXCEPTION_HANDLER': 'common.exceptions.custom_exception_handler',
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_FILTER_BACKENDS': ['django_filters.rest_framework.DjangoFilterBackend'],
}

# ======================== JWT ========================
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=env.int('JWT_ACCESS_HOURS', default=24)),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=env.int('JWT_REFRESH_DAYS', default=7)),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': SECRET_KEY,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
    'AUTH_COOKIE': 'access_token',
    'AUTH_COOKIE_REFRESH': 'refresh_token',
    'AUTH_COOKIE_PATH': '/',
    'AUTH_COOKIE_DOMAIN': None,
    'AUTH_COOKIE_HTTPONLY': True,
    'AUTH_COOKIE_SECURE': not DEBUG,
    'AUTH_COOKIE_SAMESITE': 'Lax',
}

ACCESS_TOKEN_EXPIRY = env.int('JWT_ACCESS_HOURS', default=24) * 60 * 60
REFRESH_TOKEN_EXPIRY = env.int('JWT_REFRESH_DAYS', default=7) * 24 * 60 * 60

AUTH_USER_MODEL = 'user.User'

# ======================== 跨域 ========================
CORS_ALLOW_ALL_ORIGINS = env.bool('CORS_ALLOW_ALL_ORIGINS', default=False)
CORS_ALLOW_CREDENTIALS = env.bool('CORS_ALLOW_CREDENTIALS', default=True)
CORS_ALLOWED_ORIGINS = env.list('CORS_ALLOWED_ORIGINS', default=[])

# ======================== 日志 ========================
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'simple': {
            'format': '%(levelname)s %(asctime)s %(name)s %(message)s',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
    },
    'handlers': {
        'console': {
            'level': env.str('LOG_LEVEL', default='INFO'),
            'class': 'logging.StreamHandler',
            'formatter': 'simple',
        },
    },
    'loggers': {
        '': {
            'handlers': ['console'],
            'level': env.str('LOG_LEVEL', default='INFO'),
            'propagate': False,
        },
        'apps': {
            'handlers': ['console'],
            'level': env.str('LOG_LEVEL', default='INFO'),
            'propagate': False,
        },
        'celery': {
            'handlers': ['console'],
            'level': env.str('LOG_LEVEL', default='INFO'),
            'propagate': False,
        },
        'django': {
            'handlers': ['console'],
            'level': env.str('LOG_LEVEL', default='INFO'),
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console'],
            'level': env.str('LOG_LEVEL', default='INFO'),
            'propagate': False,
        },
        'common': {
            'handlers': ['console'],
            'level': env.str('LOG_LEVEL', default='INFO'),
            'propagate': False,
        },
    },
}

# ======================== 生产安全 ========================
if not DEBUG:
    SECURE_SSL_REDIRECT = env.bool('SECURE_SSL_REDIRECT', default=True)
    SESSION_COOKIE_SECURE = env.bool('SESSION_COOKIE_SECURE', default=True)
    CSRF_COOKIE_SECURE = env.bool('CSRF_COOKIE_SECURE', default=True)
    SECURE_HSTS_SECONDS = env.int('SECURE_HSTS_SECONDS', default=31536000)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool('SECURE_HSTS_INCLUDE_SUBDOMAINS', default=True)
    SECURE_HSTS_PRELOAD = env.bool('SECURE_HSTS_PRELOAD', default=True)
    SECURE_BROWSER_XSS_FILTER = env.bool('SECURE_BROWSER_XSS_FILTER', default=True)
    SECURE_CONTENT_TYPE_NOSNIFF = env.bool('SECURE_CONTENT_TYPE_NOSNIFF', default=True)
    X_FRAME_OPTIONS = env.str('X_FRAME_OPTIONS', default='DENY')

# ======================== 接口文档 ========================
SPECTACULAR_SETTINGS = {
    'TITLE': env.str('API_TITLE', default='博客系统API'),
    'DESCRIPTION': env.str('API_DESCRIPTION', default='生产级博客系统RESTful API'),
    'VERSION': env.str('API_VERSION', default='1.0.0'),
    'SERVE_INCLUDE_SCHEMA': env.bool('API_SERVE_INCLUDE_SCHEMA', default=False),
}

# settings.py 末尾添加
SILENCED_SYSTEM_CHECKS = [
    "models.W036",  # 条件唯一约束
    "models.W037",  # 条件索引
]

# 信任的代理 IP 地址
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True

# QQ 邮箱 SMTP 配置（100% 可用）
EMAIL_BACKEND = env.str('EMAIL_BACKEND', default='django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = env.str('EMAIL_HOST', default='smtp.qq.com')
EMAIL_PORT = env.int('EMAIL_PORT', default=465)          # 用 465 最稳定
EMAIL_USE_SSL = env.bool('EMAIL_USE_SSL', default=True)      # 465 必须开 SSL
EMAIL_HOST_USER = env.str('EMAIL_HOST_USER')  # 你的QQ邮箱
EMAIL_HOST_PASSWORD = env.str('EMAIL_HOST_PASSWORD')  # 邮箱授权码（不是登录密码！）
DEFAULT_FROM_EMAIL = env.str('DEFAULT_FROM_EMAIL', default=EMAIL_HOST_USER)

# 媒体文件配置
MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')


# 阿里云短信配置
ALIBABA_CLOUD_ACCESS_KEY_ID = env.str('ALIBABA_CLOUD_ACCESS_KEY_ID', default='')
ALIBABA_CLOUD_ACCESS_KEY_SECRET = env.str('ALIBABA_CLOUD_ACCESS_KEY_SECRET', default='')
ALIBABA_CLOUD_SIGN_NAME = env.str('ALIBABA_CLOUD_SIGN_NAME', default='')
ALIBABA_CLOUD_TEMPLATE_CODE = env.str('ALIBABA_CLOUD_TEMPLATE_CODE', default='')

# 验证码过期时间
SMS_CODE_EXPIRE = env.int('SMS_CODE_EXPIRE', default=300)
SMS_CODE_LENGTH = env.int('SMS_CODE_LENGTH', default=6)

# Haystack 配置
HAYSTACK_CONNECTIONS = {
    'default': {
        'ENGINE': 'haystack.backends.whoosh_backend.WhooshEngine',
        'PATH': os.path.join(BASE_DIR, 'whoosh_index'),  # 索引文件存储路径
    },
}

# 自动更新索引（可选，生产环境建议使用定时任务）
HAYSTACK_SIGNAL_PROCESSOR = 'haystack.signals.RealtimeSignalProcessor'

# ======================== RAG 向量问答配置 ========================
# Django 只做流程编排，不加载任何大模型、不依赖任何 ML 库；
# BGE-M3 / Qdrant / Ollama 均部署在 Windows 宿主机，Django 通过局域网 HTTP 调用，
# 全部 GPU 运算在宿主机完成。Qdrant 走 REST API，无需 qdrant-client 库。
RAG_COLLECTION_NAME = env.str('RAG_COLLECTION_NAME', default='exp_hybrid')
RAG_TOP_K = env.int('RAG_TOP_K', default=5)

# 宿主机 Qdrant REST API（混合检索）
QDRANT_HOST = env.str('QDRANT_HOST', default='127.0.0.1')
QDRANT_PORT = env.int('QDRANT_PORT', default=6333)
QDRANT_TIMEOUT = env.int('QDRANT_TIMEOUT', default=30)

# 宿主机 BGE-M3 Embedding HTTP 服务（embedding_server.py 启动）
EMBEDDING_HOST = env.str('EMBEDDING_HOST', default='http://127.0.0.1:8000')
EMBEDDING_TIMEOUT = env.int('EMBEDDING_TIMEOUT', default=30)

# 宿主机 Ollama LLM 服务
OLLAMA_HOST = env.str('OLLAMA_HOST', default='http://127.0.0.1:11434')
OLLAMA_MODEL = env.str('OLLAMA_MODEL', default='qwen2:7b-instruct-q4_K_M')
OLLAMA_TIMEOUT = env.int('OLLAMA_TIMEOUT', default=120)
OLLAMA_TEMPERATURE = env.float('OLLAMA_TEMPERATURE', default=0.3)
OLLAMA_MAX_TOKENS = env.int('OLLAMA_MAX_TOKENS', default=2048)



