from rest_framework import serializers
import re
import html
from django.utils import timezone
from .models import Comment
from apps.article.models import Article
from .exceptions import ArticleCommentClosed, CommentLevelExceeded, ParentCommentInvalid


# ===================== 新增：BaseModelSerializer 基类 =====================
class BaseModelSerializer(serializers.ModelSerializer):
    """所有序列化器的基类，封装通用逻辑"""
    created_at = serializers.DateTimeField(format="%Y-%m-%d %H:%M:%S", read_only=True)
    updated_at = serializers.DateTimeField(format="%Y-%m-%d %H:%M:%S", read_only=True)
    uuid = serializers.UUIDField(read_only=True)

    class Meta:
        fields = ["id", "uuid", "created_at", "updated_at"]
        read_only_fields = ["id", "uuid", "created_at", "updated_at"]
        extra_kwargs = {
            "id": {"style": {"input_type": "hidden"}},
            "uuid": {"style": {"input_type": "hidden"}},
            "created_at": {"label": "创建时间"},
            "updated_at": {"label": "更新时间"}
        }


# ===================== XSS过滤工具函数 =====================
def xss_filter(content):
    """强化XSS过滤"""
    if not content:
        return ""
    content = re.sub(r'<script.*?>.*?</script>', '', content, flags=re.IGNORECASE | re.DOTALL)
    content = html.escape(content)
    safe_tags = {
        "&lt;br&gt;": "<br>",
        "&lt;p&gt;": "<p>",
        "&lt;/p&gt;": "</p>",
        "&lt;em&gt;": "<em>",
        "&lt;/em&gt;": "</em>"
    }
    for esc_tag, raw_tag in safe_tags.items():
        content = content.replace(esc_tag, raw_tag)
    return content.strip()


# ===================== 三级评论序列化器（最底层） =====================
class CommentGrandChildSerializer(BaseModelSerializer):
    nickname = serializers.CharField(source="user.nickname", read_only=True)
    user_avatar = serializers.CharField(source="user.avatar", read_only=True, default="")
    content = serializers.SerializerMethodField(read_only=True)
    is_liked = serializers.SerializerMethodField()

    class Meta(BaseModelSerializer.Meta):
        model = Comment
        fields = BaseModelSerializer.Meta.fields + [
            "nickname", "user_avatar", "content", "like_count", "is_liked"
        ]

    def get_content(self, obj):
        return xss_filter(obj.content)

    def get_is_liked(self, obj):
        # 🔥 安全获取 request，不会再 KeyError
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        return obj.likes.filter(user=request.user, is_delete=False).exists()




# ===================== 二级评论序列化器（嵌套三级） =====================
class CommentChildSerializer(BaseModelSerializer):
    nickname = serializers.CharField(source="user.nickname", read_only=True)
    user_avatar = serializers.CharField(source="user.avatar", read_only=True, default="")
    content = serializers.SerializerMethodField(read_only=True)
    children = serializers.SerializerMethodField(read_only=True)
    is_liked = serializers.SerializerMethodField()

    class Meta(BaseModelSerializer.Meta):
        model = Comment
        fields = BaseModelSerializer.Meta.fields + [
            "nickname", "user_avatar", "content", "like_count", "children", "is_liked"
        ]

    def get_content(self, obj):
        return xss_filter(obj.content)

    def get_children(self, obj):
        children_qs = getattr(obj, 'valid_children', obj.children.filter(
            is_delete=False, is_audit=True, is_show=True
        ))
        return CommentGrandChildSerializer(children_qs, many=True, context=self.context).data

    def get_is_liked(self, obj):
        # 🔥 安全获取 request，不会再 KeyError
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        return obj.likes.filter(user=request.user, is_delete=False).exists()


# ===================== 文章信息序列化器（用于评论嵌套）=====================
class CommentArticleSerializer(serializers.ModelSerializer):
    """评论中嵌套的文章信息"""
    class Meta:
        model = Article
        fields = ["id", "title"]


# ===================== 一级评论序列化器 =====================
class CommentSerializer(BaseModelSerializer):
    nickname = serializers.CharField(source="user.nickname", read_only=True)
    user_avatar = serializers.CharField(source="user.avatar", read_only=True, default="")
    content = serializers.SerializerMethodField(read_only=True)
    children = serializers.SerializerMethodField(read_only=True)
    is_liked = serializers.SerializerMethodField()
    is_show = serializers.SerializerMethodField(read_only=True)
    is_audit = serializers.SerializerMethodField(read_only=True)
    article = CommentArticleSerializer(read_only=True)

    class Meta(BaseModelSerializer.Meta):
        model = Comment
        fields = BaseModelSerializer.Meta.fields + [
            "uuid", "nickname", "user_avatar", "content",
            "like_count", "reply_count", "level", "parent", "children", "is_liked",
            "is_show", "is_audit", "article"
        ]
        read_only_fields = BaseModelSerializer.Meta.read_only_fields + ["uuid", "level", "like_count", "reply_count", "parent"]

    def get_content(self, obj):
        return xss_filter(obj.content)

    def get_children(self, obj):
        children_qs = getattr(obj, 'valid_children', obj.children.filter(
            is_delete=False, is_audit=True, is_show=True
        ))
        return CommentChildSerializer(children_qs, many=True, context=self.context).data

    def get_is_liked(self, obj):
        # 🔥 安全获取 request，不会再 KeyError
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        return obj.likes.filter(user=request.user, is_delete=False).exists()

    def get_is_show(self, obj):
        # 只有管理员可以看到评论的显示状态
        request = self.context.get("request")
        if request and request.user.is_staff:
            return obj.is_show
        return None

    def get_is_audit(self, obj):
        # 只有管理员可以看到评论的审核状态
        request = self.context.get("request")
        if request and request.user.is_staff:
            return obj.is_audit
        return None

# ===================== 评论创建序列化器（修复核心错误） =====================
class CommentCreateSerializer(BaseModelSerializer):
    """评论创建/更新序列化器 - 适配部分更新"""
    # article_id改为非必填（部分更新无需传）
    article_id = serializers.IntegerField(write_only=True, required=False)
    # 修复：只读字段移除queryset参数
    parent = serializers.SlugRelatedField(
        slug_field="uuid",
        queryset=Comment.objects.all(),
        required=False,
        write_only=True
    )

    class Meta:
        model = Comment
        fields = ["content", "article_id", "parent"]
        extra_kwargs = {
            "content": {"max_length": 500},
            "article_id": {"required": False}
        }

    def validate_article_id(self, value):
        """仅创建时校验article_id，部分更新跳过"""
        if self.partial:
            return value

        try:
            article = Article.objects.get(
                id=value,
                is_delete=False,
                is_show=True
            )
            if not article.allow_comment:
                raise ArticleCommentClosed("该文章已关闭评论功能")
            self.context["article"] = article
            return value
        except Article.DoesNotExist:
            raise serializers.ValidationError("文章不存在或已被删除/下架")

    def validate_content(self, value):
        """单独校验评论内容"""
        content = xss_filter(value.strip())
        if not content:
            raise serializers.ValidationError("评论内容不能为空（且不可包含恶意脚本）")
        if len(content) > 500:
            raise serializers.ValidationError("评论内容长度不可超过500字")
        return content

    def validate_parent(self, value):
        if not value:
            return None

        article = self.context.get("article")
        if value.article.id != article.id:
            raise ParentCommentInvalid("父评论不属于该文章")

        if value.level >= 3:
            raise CommentLevelExceeded("最多只能三级评论")

        return value

    def validate(self, attrs):
        """部分更新时跳过层级/文章关联校验"""
        if self.partial:
            return attrs

        parent = attrs.get("parent")
        attrs["level"] = parent.level + 1 if parent else 1
        attrs["article"] = self.context["article"]
        attrs.pop("article_id", None)
        return attrs

    def create(self, validated_data):
        """重写create方法：关联用户"""
        validated_data["user"] = self.context["request"].user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        """增强update：仅更新content，手动更新修改时间"""
        if 'content' in validated_data:
            instance.content = xss_filter(validated_data['content'].strip())
            instance.updated_at = timezone.now()

        update_fields = []
        if 'content' in validated_data:
            update_fields.extend(["content", "updated_at"])
        if update_fields:
            instance.save(update_fields=update_fields)

        instance.refresh_from_db()
        return instance