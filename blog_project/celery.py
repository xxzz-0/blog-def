import os
import logging
from celery import Celery, signals
from celery.schedules import crontab
from dotenv import load_dotenv

# ======================== 基础配置（只执行一次） ========================
# 日志初始化
logger = logging.getLogger('celery')

# 定位项目根目录，加载.env文件（只加载一次）
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, '.env'))

# 配置Django环境变量（核心，只配置一次）
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'blog_project.settings')

# 初始化Celery实例（只创建一次，和 -A blog_project 严格一致）
app = Celery('blog_project')

# 从Django settings加载基础配置（namespace='CELERY' 只读取CELERY_开头的参数）
app.config_from_object('django.conf:settings', namespace='CELERY')

# ======================== 自定义高级配置 ========================
app.conf.update(
    # 任务路由（按应用拆分队列，开发/生产都适用）
    task_routes={
        'apps.article.tasks.increase_article_view_count_async': {'queue': 'high_priority'},
        'apps.comment.tasks.increase_comment_like_count_async': {'queue': 'high_priority'},
        'apps.article.tasks.*': {'queue': 'article'},
        'apps.comment.tasks.*': {'queue': 'comment'},
        'apps.user.tasks.*': {'queue': 'user'},
        'common.tasks.*': {'queue': 'system'},
    },
    # 任务优先级
    task_queue_max_priority=10,
    task_default_priority=5,
    # 性能优化配置
    worker_max_memory_per_child=50000,  # 每个worker子进程最大内存限制（KB）
    task_time_limit=300,                # 任务硬超时（秒）
    task_soft_time_limit=280,           # 任务软超时（秒）
)

# 自动发现所有应用下的tasks.py（只调用一次）
app.autodiscover_tasks()

# ======================== 定时任务（Celery Beat） ========================
app.conf.beat_schedule = {
    # 文章缓存预热：每小时整点执行
    'preheat-hot-articles': {
        'task': 'apps.article.tasks.preheat_hot_articles',
        'schedule': crontab(minute=0),
        'options': {'priority': 3},
    },
    # 缓存清理：每天凌晨1点
    'clear-expired-cache': {
        'task': 'common.tasks.clear_expired_cache',
        'schedule': crontab(hour=1, minute=0),
        'options': {'priority': 1},
    },
    # 数据库备份：每天凌晨4点
    'backup-database': {
        'task': 'common.tasks.backup_database_async',
        'schedule': crontab(hour=4, minute=0),
        'options': {'priority': 1},
    },
    # 无效评论清理：每天凌晨3点
    'clear-invalid-comments': {
        'task': 'apps.comment.tasks.clear_invalid_comments',
        'schedule': crontab(hour=3, minute=0),
        'options': {'priority': 1},
    },
    # 非活跃用户清理：每周日凌晨5点
    'clean-inactive-users': {
        'task': 'apps.user.tasks.clean_inactive_users',
        'schedule': crontab(hour=5, minute=0, day_of_week=0),
        'options': {'priority': 1},
    },
    # 日志清理：每月1号凌晨6点
    'clean-log-files': {
        'task': 'common.tasks.clean_log_files',
        'schedule': crontab(hour=6, minute=0, day_of_month=1),
        'options': {'priority': 0},
    },
    # 定时发布文章：每分钟检查一次
    'publish-scheduled-articles': {
        'task': 'apps.article.tasks.publish_scheduled_articles',
        'schedule': crontab(),  # 每分钟执行一次
        'options': {'priority': 8},
    },
}

# ======================== 任务失败监控 ========================
@signals.task_failure.connect
def handle_task_failure(sender=None, exception=None, traceback=None, **kwargs):
    """任务执行失败时记录详细日志"""
    logger.error(
        f"任务执行失败 - 任务名: {sender.name} | 异常: {str(exception)}",
        exc_info=traceback,  # 记录完整堆栈信息
        extra={'task_id': kwargs.get('task_id')}
    )

import platform

# Windows 系统兼容配置
if platform.system() == 'Windows':
    # 禁用软超时（Windows 无 SIGUSR1 信号）
    app.conf.task_soft_time_limit = None
    # 禁用进程池的内存限制（Windows 不支持）
    app.conf.worker_max_memory_per_child = None
    # 默认使用 solo 池（也可以在启动命令中指定）
    app.conf.worker_pool = 'solo'