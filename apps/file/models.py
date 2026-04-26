from django.db import models
from django.utils import timezone
from apps.user.models import User
from common.managers import SoftDeleteManager, AllObjectsManager

class Image(models.Model):
    """图片管理模型"""
    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    # 图片分类选项
    CATEGORY_CHOICES = [
        ('cover', '文章封面'),
        ('avatar', '用户头像'),
        ('content', '内容图片'),
        ('other', '其他'),
    ]

    image = models.ImageField(
        upload_to='images/%Y/%m/%d/',
        verbose_name="图片文件"
    )
    name = models.CharField(
        max_length=255,
        verbose_name="图片名称"
    )
    category = models.CharField(
        max_length=20,
        choices=CATEGORY_CHOICES,
        default='other',
        verbose_name="图片分类"
    )
    size = models.IntegerField(
        verbose_name="图片大小(字节)"
    )
    width = models.IntegerField(
        verbose_name="图片宽度"
    )
    height = models.IntegerField(
        verbose_name="图片高度"
    )
    file_type = models.CharField(
        max_length=50,
        verbose_name="文件类型"
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="创建时间"
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="更新时间"
    )
    is_delete = models.BooleanField(
        default=False,
        verbose_name="是否删除"
    )

    class Meta:
        verbose_name = "图片管理"
        verbose_name_plural = "图片管理"
        ordering = ["-created_at"]

    def __str__(self):
        return self.name