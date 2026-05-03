from django.db import models
from common.managers import SoftDeleteManager, AllObjectsManager
from apps.user.models import User
from django.db.models import F
from django.contrib.auth.hashers import make_password, check_password


class Category(models.Model):
    """文章分类"""
    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    name = models.CharField(max_length=100, unique=True, verbose_name="分类名称")
    sort = models.PositiveIntegerField(default=0, verbose_name="排序")
    is_delete = models.BooleanField(default=False, verbose_name="是否删除")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "分类"
        verbose_name_plural = "分类"
        ordering = ["sort", "-created_at"]
        indexes = [models.Index(fields=["sort", "is_delete"])]

    def __str__(self):
        return self.name


class Article(models.Model):
    """文章模型（已优化封面为URL + 补充收藏数字段/方法）"""
    objects = SoftDeleteManager()
    all_objects = AllObjectsManager()

    # 核心字段（封面改为URLField）
    title = models.CharField(max_length=200, verbose_name="文章标题")
    content = models.TextField(verbose_name="文章内容")
    # 🔥 核心修改：封面图改为URL字段
    cover = models.CharField(
        max_length=500,
        null=True,
        blank=True,
        verbose_name="封面图URL",
        help_text="支持本地/CDN/第三方存储的图片URL"
    )
    cover_file_id = models.IntegerField(
        null=True,
        blank=True,
        verbose_name="封面图文件ID",
        help_text="关联文件管理系统中的文件ID"
    )
    tags = models.CharField(max_length=200, null=True, blank=True, verbose_name="标签(逗号分隔)")

    # 关联字段
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="articles", verbose_name="作者")
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="articles",
                                 verbose_name="分类")

    # 统计字段（新增collect_count）
    view_count = models.IntegerField(default=0, verbose_name="浏览量")
    like_count = models.IntegerField(default=0, verbose_name="点赞数")
    comment_count = models.IntegerField(default=0, verbose_name="评论数")
    collect_count = models.IntegerField(default=0, verbose_name="收藏数")  # 新增收藏数

    # 状态字段
    STATUS_CHOICES = (
        ('draft', '草稿'),
        ('published', '已发布'),
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='published', verbose_name="文章状态")
    is_show = models.BooleanField(default=True, verbose_name="是否显示")
    is_delete = models.BooleanField(default=False, verbose_name="是否删除")
    allow_comment = models.BooleanField(default=True, verbose_name="是否允许评论")
    is_audit = models.BooleanField(default=False, verbose_name="是否审核通过")
    
    # 新增：置顶、加密、私密功能
    is_top = models.BooleanField(default=False, verbose_name="是否置顶")
    top_time = models.DateTimeField(null=True, blank=True, verbose_name="置顶时间")
    is_private = models.BooleanField(default=False, verbose_name="是否私密")
    password = models.CharField(max_length=128, null=True, blank=True, verbose_name="访问密码")
    
    # 新增：定时发布功能
    is_scheduled = models.BooleanField(default=False, verbose_name="是否定时发布")
    scheduled_publish_time = models.DateTimeField(null=True, blank=True, verbose_name="定时发布时间")

    # 时间字段
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "文章"
        verbose_name_plural = "文章"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["category", "is_show", "is_delete", "is_audit"]),
            models.Index(fields=["tags"]),  # 标签筛选
            models.Index(fields=["updated_at"]),  # 编辑时间排序
            models.Index(fields=["-view_count", "-like_count", "-collect_count"], name="idx_hot_article"),
            models.Index(fields=["collect_count"]),  # 新增：收藏数索引
            models.Index(fields=["is_audit", "-created_at"]),  # 审核状态索引
            models.Index(fields=["-is_top", "-top_time"]),  # 新增：置顶排序索引
            models.Index(fields=["is_scheduled", "scheduled_publish_time"]),  # 新增：定时发布索引
        ]

    def __str__(self):
        return self.title[:50]

    def set_password(self, raw_password):
        """设置密码（加密存储）"""
        self.password = make_password(raw_password)

    def check_password(self, raw_password):
        """验证密码"""
        return check_password(raw_password, self.password)

    # def increase_view_count(self):
    #     """原子操作增加浏览量"""
    #     self.view_count = F("view_count") + 1
    #     self.save(update_fields=["view_count"])
    #     self.refresh_from_db()
    #
    # def increase_like_count(self):
    #     """原子操作增加点赞数"""
    #     self.like_count = F("like_count") + 1
    #     self.save(update_fields=["like_count"])
    #     self.refresh_from_db()
    #
    # def decrease_like_count(self):
    #     """原子操作减少点赞数"""
    #     if self.like_count > 0:
    #         self.like_count = F("like_count") - 1
    #         self.save(update_fields=["like_count"])
    #         self.refresh_from_db()
    #
    # # ========== 新增：收藏数相关原子方法 ==========
    # def increase_collect_count(self):
    #     """原子增加收藏数（避免并发问题）"""
    #     self.collect_count = F('collect_count') + 1
    #     self.save(update_fields=['collect_count'])
    #     self.refresh_from_db(fields=['collect_count'])
    #
    # def decrease_collect_count(self):
    #     """原子减少收藏数（防止负数）"""
    #     if self.collect_count > 0:
    #         self.collect_count = F('collect_count') - 1
    #         self.save(update_fields=['collect_count'])
    #         self.refresh_from_db(fields=['collect_count'])


class ArticleLike(models.Model):
    """文章点赞记录"""
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="article_likes",
        verbose_name="点赞用户"
    )
    article = models.ForeignKey(
        Article,
        on_delete=models.CASCADE,
        related_name="likes",
        verbose_name="被点赞文章"
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="点赞时间")

    class Meta:
        verbose_name = "文章点赞记录"
        verbose_name_plural = "文章点赞记录"
        unique_together = ("user", "article")
        indexes = [
            models.Index(fields=["user", "article"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self):
        return f"{self.user.username} 点赞了《{self.article.title[:20]}》"


class ArticleCollection(models.Model):
    """文章收藏模型"""
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='collected_articles',
        verbose_name='收藏用户'
    )
    article = models.ForeignKey(
        Article,
        on_delete=models.CASCADE,
        related_name='collectors',
        verbose_name='收藏文章'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='收藏时间')

    class Meta:
        verbose_name = '文章收藏'
        verbose_name_plural = '文章收藏'
        unique_together = ('user', 'article')
        indexes = [models.Index(fields=["user", "article"])]  # 新增索引，提升查询效率

    def __str__(self):
        return f'{self.user.username} 收藏 {self.article.title[:20]}'


class ArticleViewRecord(models.Model):
    """文章阅读记录（一人一篇只记一次，真实项目必备）"""
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="用户"
    )
    article = models.ForeignKey(
        Article,
        on_delete=models.CASCADE,
        verbose_name="文章"
    )
    ip_addr = models.GenericIPAddressField(verbose_name="IP地址", null=True, blank=True)
    user_agent = models.CharField(max_length=500, verbose_name="用户代理", null=True, blank=True)
    region = models.CharField(max_length=100, verbose_name="地区", null=True, blank=True)
    device_type = models.CharField(max_length=50, verbose_name="设备类型", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="阅读时间")

    class Meta:
        unique_together = ("user", "article")  # 核心：一个用户一篇只一条记录
        verbose_name = "文章阅读记录"
        verbose_name_plural = "文章阅读记录"
        indexes = [
            models.Index(fields=["ip_addr"]),
            models.Index(fields=["region"]),
            models.Index(fields=["device_type"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self):
        return f"{self.user} 阅读了 {self.article}"