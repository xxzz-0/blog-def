"""通用模型管理器 - 软删除逻辑封装"""
from django.db import models

class SoftDeleteManager(models.Manager):
    """软删除管理器 - 默认只查询未删除数据"""
    def get_queryset(self):
        return super().get_queryset().filter(is_delete=False)

class AllObjectsManager(models.Manager):
    """全量管理器 - 查询所有数据（含已删除）"""
    pass