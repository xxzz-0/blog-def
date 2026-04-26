import logging
import os
from celery import shared_task
from django.conf import settings
from django.db import connection

# 初始化日志
logger = logging.getLogger('common.tasks')


@shared_task
def optimize_db_index():
    """优化数据库索引（仅MySQL）"""
    try:
        # 仅对MySQL执行优化
        if settings.DATABASES['default']['ENGINE'] != 'django.db.backends.mysql':
            logger.warning("当前数据库非MySQL，跳过索引优化")
            return {"status": "skipped", "reason": "not mysql"}

        tables = [
            "apps_article", "apps_comment", "apps_user", "apps_category",
            "django_session", "django_celery_beat_periodictask"
        ]

        results = {}
        with connection.cursor() as cursor:
            for table in tables:
                try:
                    cursor.execute(f"OPTIMIZE TABLE {table}")
                    results[table] = "success"
                    logger.info(f"数据表{table}索引优化成功")
                except Exception as e:
                    results[table] = f"failed: {str(e)}"
                    logger.error(f"数据表{table}索引优化失败：{str(e)}")

        return results
    except Exception as e:
        logger.error(f"数据库索引优化失败：{str(e)}", exc_info=True)
        raise

@shared_task
def clean_log_files():
    """
    清理日志文件（定时任务，每月1号凌晨执行）
    - 保留最近30天的日志
    - 清理超过100MB的日志文件
    :return: 清理的文件数量
    """
    try:
        import glob
        import time
        from datetime import datetime, timedelta

        log_dir = os.path.join(settings.BASE_DIR, "logs")
        if not os.path.exists(log_dir):
            logger.warning("日志目录不存在，跳过清理")
            return 0

        # 1. 获取所有日志文件
        log_files = glob.glob(os.path.join(log_dir, "*.log"))
        log_files += glob.glob(os.path.join(log_dir, "*.log.*"))  # 轮转日志

        # 2. 定义清理规则
        thirty_days_ago = time.time() - 30 * 24 * 3600
        max_file_size = 100 * 1024 * 1024  # 100MB

        deleted_count = 0
        for file_path in log_files:
            # 跳过正在写入的主日志文件
            if "celery.log" in file_path and not "." in file_path:
                continue
            if "blog.log" in file_path and not "." in file_path:
                continue

            # 检查文件修改时间和大小
            file_stat = os.stat(file_path)
            if (file_stat.st_mtime < thirty_days_ago) or (file_stat.st_size > max_file_size):
                os.remove(file_path)
                deleted_count += 1
                logger.info(
                    f"清理日志文件：{file_path}（大小：{file_stat.st_size / 1024 / 1024:.2f}MB，修改时间：{datetime.fromtimestamp(file_stat.st_mtime)}）")

        logger.info(f"日志文件清理完成，共清理{deleted_count}个文件")
        return deleted_count
    except Exception as e:
        logger.error(f"日志文件清理失败：{str(e)}", exc_info=True)
        raise


@shared_task
def backup_database_async():
    """数据库备份（定时任务，每天凌晨4点执行）"""
    try:
        import subprocess
        from datetime import datetime

        # 1. 获取数据库配置
        db_config = settings.DATABASES["default"]
        backup_dir = os.path.join(settings.BASE_DIR, "backups", "db")
        os.makedirs(backup_dir, exist_ok=True)

        # 2. 生成备份文件名
        backup_filename = f"db_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.sql"
        backup_path = os.path.join(backup_dir, backup_filename)

        # 3. 执行mysqldump命令（修复密码传递方式）
        cmd = [
            "mysqldump",
            "-h", db_config["HOST"],
            "-P", str(db_config["PORT"]),
            "-u", db_config["USER"],
            db_config["NAME"],
            "--default-character-set=utf8mb4",
            "--single-transaction",
            "--quick",
            "--lock-tables=false"
        ]
        # 安全传递密码：通过环境变量或--password参数（避免拼接）
        env = os.environ.copy()
        env["MYSQL_PWD"] = db_config["PASSWORD"]  # 用环境变量传递密码

        with open(backup_path, "w", encoding="utf-8") as f:
            subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE, env=env, check=True)

        logger.info(f"数据库备份成功，文件路径：{backup_path}")
        return backup_path
    except subprocess.CalledProcessError as e:
        logger.error(f"数据库备份命令执行失败：{e.stderr.decode('utf-8')}")
        raise
    except Exception as e:
        logger.error(f"数据库备份失败：{str(e)}", exc_info=True)
        raise