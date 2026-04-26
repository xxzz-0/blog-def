from django.db import models
from django.utils import timezone


class Setting(models.Model):
    """系统设置模型"""
    # 键名
    key = models.CharField(max_length=100, unique=True, verbose_name="设置键名")
    # 值
    value = models.CharField(max_length=500, verbose_name="设置值")
    # 描述
    description = models.CharField(max_length=255, blank=True, verbose_name="设置描述")
    # 创建时间
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    # 更新时间
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "系统设置"
        verbose_name_plural = "系统设置"
        ordering = ["key"]

    def __str__(self):
        return f"{self.key}: {self.value}"
