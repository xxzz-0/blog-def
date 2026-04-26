from django.db import models
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.utils.translation import gettext_lazy as _
from django.contrib.auth.hashers import make_password


class UserManager(BaseUserManager):
    def create_user(self, phone, nickname, password=None, **extra_fields):
        if not phone:
            raise ValueError(_("必须输入手机号"))
        user = self.model(phone=phone, nickname=nickname, **extra_fields)
        user.password = make_password(password) if password else None
        user.save(using=self._db)
        return user

    def create_superuser(self, phone, nickname, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        return self.create_user(phone, nickname, password, **extra_fields)


class User(AbstractUser):
    objects = UserManager()

    phone = models.CharField(
        max_length=11,
        unique=True,
        verbose_name=_("手机号"),
        help_text=_("请输入11位有效手机号")
    )

    nickname = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        verbose_name=_("昵称"),
        default=""
    )

    avatar = models.URLField(
        null=True,
        blank=True,
        verbose_name=_("头像"),
        help_text=_("头像图片URL"),
        default="https://picsum.photos/200/200"
    )

    # ✅ 新增：个人简介（完善资料用）
    intro = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name=_("个人简介"),
        default=""
    )

    gender = models.SmallIntegerField(
        choices=[
            (0, _("男")),
            (1, _("女")),
            (2, _("未知")),
        ],
        default=2,
        verbose_name=_("性别")
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name=_("账号是否激活")
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("创建时间")
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name=_("更新时间")
    )

    username = models.CharField(
        max_length=150,
        null=True,
        blank=True,
        verbose_name=_('用户名')
    )

    email = models.EmailField(
        max_length=254,
        null=True,
        blank=True,
        verbose_name=_('邮箱'),
        help_text=_('请输入有效的邮箱地址')
    )

    # 邮箱验证相关字段
    email_verified = models.BooleanField(
        default=False,
        verbose_name=_('邮箱是否已验证')
    )

    # 软删除字段
    is_deleted = models.BooleanField(
        default=False,
        verbose_name=_('是否已删除')
    )

    email_verification_token = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name=_('邮箱验证令牌')
    )

    email_verification_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('邮箱验证邮件发送时间')
    )

    USERNAME_FIELD = 'phone'
    REQUIRED_FIELDS = ['nickname']

    class Meta:
        verbose_name = _("用户")
        verbose_name_plural = _("用户")
        db_table = "blog_user"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["phone"]),
            models.Index(fields=["is_active"]),
        ]

    def __str__(self):
        return self.nickname or self.phone or f"用户-{self.id}"

    def save(self, *args, **kwargs):
        if not self.username:
            self.username = self.phone
        super().save(*args, **kwargs)

    def get_full_name(self):
        return self.nickname or self.phone

    def get_short_name(self):
        if self.nickname:
            return self.nickname
        elif self.phone:
            return f"{self.phone[:3]}****{self.phone[-4:]}"
        return f"用户-{self.id}"


class UserLoginRecord(models.Model):
    """用户登录记录模型"""
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='login_records',
        verbose_name=_('用户')
    )
    login_time = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_('登录时间')
    )
    ip_address = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        verbose_name=_('登录IP地址')
    )
    user_agent = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        verbose_name=_('用户代理')
    )
    is_success = models.BooleanField(
        default=True,
        verbose_name=_('登录是否成功')
    )

    class Meta:
        verbose_name = _('用户登录记录')
        verbose_name_plural = _('用户登录记录')
        db_table = "blog_user_login_record"
        ordering = ["-login_time"]
        indexes = [
            models.Index(fields=["user"]),
            models.Index(fields=["login_time"]),
        ]

    def __str__(self):
        return f"{self.user} - {self.login_time}"