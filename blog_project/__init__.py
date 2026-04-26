# blog_project/__init__.py
import pymysql
from .celery import app as celery_app

# 把 pymysql 伪装成 MySQLdb，让 Django 识别
pymysql.install_as_MySQLdb()


__all__ = ('celery_app',)