from django.db import models
from django.db.models import Q, UniqueConstraint
from common.managers import SoftDeleteManager, AllObjectsManager
from apps.user.models import User
from apps.article.models import Article
import uuid


class Comment(models.Model):
    """评论模型 - MySQL终极无冲突版"""
    # 唯一标识
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, verbose_name="唯一标识")

    # 管理器
    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    # 核心字段
    article = models.ForeignKey(
        Article,
        on_delete=models.CASCADE,
        related_name="comments",
        verbose_name="所属文章",
        db_index=True
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="comments",
        verbose_name="评论用户"
    )
    content = models.CharField(max_length=500, verbose_name="评论内容")
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
        verbose_name="父评论",
        db_index=True
    )
    level = models.IntegerField(default=1, verbose_name="评论层级")

    # 统计字段
    like_count = models.IntegerField(default=0, verbose_name="点赞数")
    reply_count = models.IntegerField(default=0, verbose_name="回复数")

    # 状态字段
    is_show = models.BooleanField(default=True, verbose_name="是否显示")
    is_audit = models.BooleanField(default=True, verbose_name="是否审核")
    is_delete = models.BooleanField(default=False, verbose_name="是否删除")

    # 时间字段
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")
    created_date = models.DateField(auto_now_add=True, verbose_name="创建日期", db_index=True)

    # 其他字段
    allow_comment = models.BooleanField(default=True, verbose_name="是否允许评论")
    comment_count = models.IntegerField(default=0, verbose_name="评论数")
    comment_like_count = models.IntegerField(default=0, verbose_name="评论总点赞数")

    class Meta:
        verbose_name = "评论"
        verbose_name_plural = "评论"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["article", "is_show", "is_delete", "is_audit", "level"]),
            models.Index(fields=["article", "-like_count", "-reply_count", "-created_at"]),
            models.Index(fields=["user", "-created_at", "is_delete"]),
            models.Index(fields=["is_audit", "-created_at", "is_delete"]),
            models.Index(
                fields=["user", "article", "created_date"],
                condition=Q(is_delete=False),
                name="comment_unique_active_idx"
            )
        ]

        constraints = [
            UniqueConstraint(
                fields=["user", "article", "created_date"],
                condition=Q(is_delete=False),
                name="unique_user_article_comment_per_day",
                violation_error_message="单日对同一文章仅可发布一条评论"
            )
        ]

    def __str__(self):
        return f"{self.user.nickname or self.user.username} - 文章[{self.article.id}] - {self.content[:20]}"

    # ✅ 仅保留软删除（必须留）
    def soft_delete(self):
        self.is_delete = True
        self.is_show = False
        self.save(update_fields=["is_delete", "is_show", "updated_at"])


class CommentLike(models.Model):
    """评论点赞记录表"""
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, verbose_name="唯一标识")

    comment = models.ForeignKey(
        Comment,
        on_delete=models.CASCADE,
        related_name='likes',
        verbose_name='被点赞的评论',
        db_index=True
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='comment_likes',
        verbose_name='点赞用户'
    )

    is_delete = models.BooleanField(default=False, verbose_name="是否删除")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="点赞时间")
    created_date = models.DateField(auto_now_add=True, verbose_name="点赞日期", db_index=True)

    class Meta:
        verbose_name = "评论点赞记录"
        verbose_name_plural = "评论点赞记录"
        ordering = ["-created_at"]
        constraints = [
            UniqueConstraint(
                fields=["user", "comment"],
                condition=Q(is_delete=False),
                name="unique_user_comment_like",
                violation_error_message="你已为该评论点赞，无法重复点赞"
            )
        ]
        indexes = [
            models.Index(fields=["user", "comment", "is_delete"]),
            models.Index(fields=["comment", "-created_at"]),
            models.Index(fields=["user", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.user.username} 点赞评论[{self.comment.uuid}]"

    # ✅ 仅保留软删除（必须留）
    def soft_delete(self):
        self.is_delete = True
        self.save(update_fields=["is_delete"])