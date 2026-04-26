from rest_framework import serializers
from common.serializers import BaseModelSerializer
from .models import Article, Category
from .models import ArticleCollection, ArticleLike

class CategorySerializer(BaseModelSerializer):
    """分类序列化器"""
    article_count = serializers.SerializerMethodField(read_only=True, label="文章数量")
    
    def get_article_count(self, obj):
        """获取分类下的文章数量"""
        return Article.objects.filter(category=obj, is_delete=False).count()
    
    class Meta:
        model = Category
        fields = ["id", "name", "sort", "article_count"]

class ArticleListSerializer(BaseModelSerializer):
    """文章列表序列化器 - 精简字段"""
    nickname = serializers.CharField(source="user.nickname", read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True, default="")
    # 新增：收藏数字段
    collect_count = serializers.IntegerField(read_only=True, label="收藏数")
    summary = serializers.SerializerMethodField(read_only=True, label="文章摘要")

    # 生成摘要的核心逻辑
    def get_summary(self, obj):
        """
        生成文章摘要：
        1. 如果有content字段，去除HTML标签，截取前100字，超过则加省略号
        2. 如果无content，返回默认提示语
        """
        # 确保content字段存在且非空
        if hasattr(obj, 'content') and obj.content and len(obj.content.strip()) > 0:
            content = obj.content.strip()
            # 去除HTML标签
            import re
            content = re.sub(r'<[^>]+>', '', content)
            # 截取前100字（可根据需求调整长度，如80/120）
            if len(content) > 100:
                return content[:100] + "..."
            return content
        # 无内容时的默认提示
        return "该文章暂无简介，点击查看详情了解更多..."

    class Meta:
        model = Article
        fields = [
            "id", "title", "cover", "category_name", "nickname",
            "view_count", "like_count", "collect_count", "created_at",
            "summary",  # 新增摘要字段到返回列表
            "is_top", "is_private"  # 新增：置顶、私密标识
        ]

class ArticleDetailSerializer(BaseModelSerializer):
    """文章详情序列化器 - 完整字段"""
    nickname = serializers.CharField(source="user.nickname", read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True, default="")
    # 新增1：收藏数字段
    collect_count = serializers.IntegerField(read_only=True, label="收藏数")
    # 新增2：是否已收藏（动态判断当前登录用户是否收藏该文章）
    is_collected = serializers.SerializerMethodField(read_only=True, label="是否已收藏")
    is_liked = serializers.SerializerMethodField(read_only=True, label="是否已点赞")

    # 新增：获取是否已收藏的逻辑
    def get_is_collected(self, obj):
        """
        核心逻辑：
        1. 获取当前请求对象
        2. 判断用户是否登录
        3. 查询收藏记录是否存在
        """
        # 从序列化器上下文获取request对象
        request = self.context.get("request")
        # 未登录/无请求对象 → 返回False
        if not request or not request.user.is_authenticated:
            return False
        # 已登录 → 查询收藏记录
        return ArticleCollection.objects.filter(user=request.user, article=obj).exists()

    def get_is_liked(self, obj):
        """
        核心逻辑：
        1. 获取当前请求对象
        2. 判断用户是否登录
        3. 查询收藏记录是否存在
        """
        # 从序列化器上下文获取request对象
        request = self.context.get("request")
        # 未登录/无请求对象 → 返回False
        if not request or not request.user.is_authenticated:
            return False
        # 已登录 → 查询收藏记录
        return ArticleLike.objects.filter(user=request.user, article=obj).exists()

    def to_representation(self, instance):
        """
        重写序列化方法，处理content中的图片路径
        """
        data = super().to_representation(instance)
        # 处理content中的图片路径
        if data.get('content'):
            import re
            # 获取当前请求的协议和主机
            request = self.context.get('request')
            if request:
                # 构建完整的基础URL
                base_url = f"{request.scheme}://{request.get_host()}"
                # 处理相对路径的情况 - 匹配 src="/media/..." 或 src='/media/...'
                pattern = r'src=["\'](\/media\/[^"\'\s]+)["\']'
                replacement = f'src="{base_url}\1"'
                data['content'] = re.sub(pattern, replacement, data['content'])
                # 处理已经是绝对路径但可能缺少协议的情况
                pattern2 = r'src="(localhost:\d+\/media\/[^"\s]+)"'
                replacement2 = f'src="{request.scheme}://\1"'
                data['content'] = re.sub(pattern2, replacement2, data['content'])
        return data


    class Meta:
        model = Article
        fields = ["id", "title", "content", "cover", "tags", "nickname",
                  "category_name", "view_count", "like_count", "collect_count",  # 补充collect_count
                  "comment_count", "created_at", "is_collected", "is_liked",
                  "is_top", "is_private", "password"]  # 新增：置顶、私密、加密字段
        extra_kwargs = {
            "password": {"read_only": True, "label": "访问密码"},
        }

class ArticleCreateUpdateSerializer(BaseModelSerializer):
    """文章创建/更新序列化器"""

    author_name = serializers.SerializerMethodField()
    mentioned_users = serializers.ListField(child=serializers.IntegerField(), required=False, default=[])
    
    class Meta:
        model = Article
        fields = ["title","author_name", "content", "cover", "cover_file_id", "tags", "category",
                  "is_top", "is_private", "password", "is_scheduled", "scheduled_publish_time",
                  "mentioned_users", "status"]

    def get_author_name(self, obj):
            return obj.user.nickname or obj.user.phone

    def validate_title(self, value):
        """标题校验"""
        # 检查文章状态，如果是草稿则不做长度限制
        status = self.initial_data.get('status', 'published')
        if status != 'draft' and len(value) < 5:
            raise serializers.ValidationError("标题长度不能少于5个字符")
        return value
    
    def validate_password(self, value):
        """密码校验"""
        # 如果is_private为True，则password必填
        is_private = self.initial_data.get('is_private', False)
        # 处理字符串格式的布尔值
        if isinstance(is_private, str):
            is_private = is_private.lower() == 'true'
        if is_private and not value:
            raise serializers.ValidationError("私密文章必须设置访问密码")
        return value
    
    def validate_scheduled_publish_time(self, value):
        """定时发布时间校验"""
        from django.utils import timezone
        # 如果is_scheduled为True，则scheduled_publish_time必填且必须大于当前时间
        is_scheduled = self.initial_data.get('is_scheduled', False)
        # 处理字符串格式的布尔值
        if isinstance(is_scheduled, str):
            is_scheduled = is_scheduled.lower() == 'true'
        if is_scheduled:
            if not value:
                raise serializers.ValidationError("定时发布文章必须设置发布时间")
            if value <= timezone.now():
                raise serializers.ValidationError("定时发布时间必须大于当前时间")
        return value

    def create(self, validated_data):
        """创建文章，对密码进行加密存储"""
        password = validated_data.pop('password', None)
        mentioned_users = validated_data.pop('mentioned_users', [])
        article = super().create(validated_data)
        if password:
            article.set_password(password)
            article.save()
        
        # 发送@提及通知（仅当状态为已发布时）
        if mentioned_users and article.status == 'published':
            from apps.user.tasks import send_mention_notification
            for user_id in mentioned_users:
                if user_id != article.user.id:  # 不通知自己
                    send_mention_notification.delay(article.id, article.user.id, user_id)
        
        return article

    def update(self, instance, validated_data):
        """更新文章，对密码进行加密存储"""
        password = validated_data.pop('password', None)
        mentioned_users = validated_data.pop('mentioned_users', [])
        article = super().update(instance, validated_data)
        if password is not None:
            article.set_password(password)
            article.save()
        
        # 发送@提及通知（仅当状态为已发布时）
        if mentioned_users and article.status == 'published':
            from apps.user.tasks import send_mention_notification
            for user_id in mentioned_users:
                if user_id != article.user.id:  # 不通知自己
                    send_mention_notification.delay(article.id, article.user.id, user_id)
        
        return article