from django.db import models
from common.managers import SoftDeleteManager, AllObjectsManager


class SensitiveWord(models.Model):
    """违规词模型"""
    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    word = models.CharField(max_length=100, unique=True, verbose_name="违规词")
    is_delete = models.BooleanField(default=False, verbose_name="是否删除")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "违规词"
        verbose_name_plural = "违规词"
        ordering = ["-created_at"]

    def __str__(self):
        return self.word