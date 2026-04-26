from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.cache import cache
from django.db.models import Sum
from apps.article.models import Article
from apps.user.models import User
from apps.comment.models import Comment
import logging
from utils.cache_config import CACHE_CONFIG

logger = logging.getLogger('common.dashboard')


class DashboardViewSet(viewsets.ViewSet):
    """仪表盘视图集"""
    permission_classes = [permissions.IsAdminUser]

    @action(detail=False, methods=['get'], url_path='dashboard_stats')
    def dashboard_stats(self, request):
        """仪表盘统计数据"""
        cache_key = f"{CACHE_CONFIG['DASHBOARD_CACHE_PREFIX']}stats:dashboard"
        cached_data = cache.get(cache_key)
        if cached_data:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        
        # 总用户数
        total_users = User.objects.filter(is_deleted=False).count()
        # 新增用户数（近7天）
        from django.utils import timezone
        seven_days_ago = timezone.now() - timezone.timedelta(days=7)
        new_users = User.objects.filter(is_deleted=False, created_at__gte=seven_days_ago).count()
        # 活跃用户数（近30天有登录记录的用户）
        from apps.user.models import UserLoginRecord
        thirty_days_ago = timezone.now() - timezone.timedelta(days=30)
        active_users = UserLoginRecord.objects.filter(
            login_time__gte=thirty_days_ago,
            is_success=True
        ).values('user').distinct().count()
        
        # 总文章数（只统计已发布的）
        total_articles = Article.objects.filter(is_delete=False, status='published').count()
        # 新增文章数（近7天，只统计已发布的）
        new_articles = Article.objects.filter(is_delete=False, status='published', created_at__gte=seven_days_ago).count()
        # 热门文章数（点赞数大于10，只统计已发布的）
        hot_articles = Article.objects.filter(is_delete=False, status='published', like_count__gt=10).count()
        
        # 总评论数（统计全部评论，只统计未删除文章的评论）
        total_comments = Comment.objects.filter(is_delete=False, is_audit=True, article__is_delete=False).count()
        # 新增评论数（近7天，统计全部评论，只统计未删除文章的评论）
        new_comments = Comment.objects.filter(is_delete=False, is_audit=True, article__is_delete=False, created_at__gte=seven_days_ago).count()
        # 待审核评论数（统计全部评论，只统计未删除文章的评论）
        pending_comments = Comment.objects.filter(is_delete=False, is_audit=False, article__is_delete=False).count()
        
        # 总访问量（只统计已发布的文章）
        total_views = Article.objects.filter(is_delete=False, status='published').aggregate(total=Sum('view_count'))['total'] or 0
        # 总点赞数（只统计已发布的文章）
        total_likes = Article.objects.filter(is_delete=False, status='published').aggregate(total=Sum('like_count'))['total'] or 0
        
        data = {
            "total_users": total_users,
            "new_users": new_users,
            "active_users": active_users,
            "total_articles": total_articles,
            "new_articles": new_articles,
            "hot_articles": hot_articles,
            "total_comments": total_comments,
            "new_comments": new_comments,
            "pending_comments": pending_comments,
            "total_views": total_views,
            "total_likes": total_likes
        }
        
        # 缓存数据，有效期10分钟
        cache.set(cache_key, data, 600)
        
        return Response({
            "code": 200,
            "msg": "success",
            "data": data
        })

    @action(detail=False, methods=['get'], url_path='access_stats')
    def access_stats(self, request):
        """访问统计"""
        period = request.query_params.get('period', 'day')
        cache_key = f"{CACHE_CONFIG['DASHBOARD_CACHE_PREFIX']}stats:access:{period}"
        cached_data = cache.get(cache_key)
        if cached_data:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        
        from django.utils import timezone
        from apps.article.models import ArticleViewRecord
        
        # 根据时间周期计算开始时间
        if period == 'day':
            # 最近24小时，按3小时分组
            current_time = timezone.now()
            values = []
            
            # 生成最近24小时的8个时间段，从3小时前开始计算
            for i in range(8):
                # 计算当前时间段的结束和开始时间
                segment_end = current_time - timezone.timedelta(hours=i*3)
                segment_start = segment_end - timezone.timedelta(hours=3)
                
                # 统计该时间段的访问量
                count = ArticleViewRecord.objects.filter(
                    created_at__gte=segment_start,
                    created_at__lt=segment_end,
                    article__is_delete=False,
                    article__status='published'
                ).count()
                values.append(count)
            
            # 反转列表，使最近的时间显示在最右边
            values.reverse()
            # 只返回值，标签由前端设置
            labels = []
        elif period == 'week':
            # 最近7天，按天分组
            values = []
            
            # 统计每天的访问量
            for i in range(7):
                # 计算日期
                target_date = timezone.now() - timezone.timedelta(days=i)
                day_start = target_date.replace(hour=0, minute=0, second=0, microsecond=0)
                day_end = day_start + timezone.timedelta(days=1)
                
                # 统计访问量
                count = ArticleViewRecord.objects.filter(
                    created_at__gte=day_start,
                    created_at__lt=day_end,
                    article__is_delete=False,
                    article__status='published'
                ).count()
                values.append(count)
            
            # 反转列表，使今天显示在最左边
            values.reverse()
            # 只返回值，标签由前端设置
            labels = []
        else:  # month
            # 最近30天，按5天分组
            values = []
            
            # 统计每5天的访问量
            for i in range(0, 30, 5):
                # 计算日期范围
                end_date = timezone.now() - timezone.timedelta(days=i)
                start_date = end_date - timezone.timedelta(days=5)
                
                # 确保开始日期不早于30天前
                thirty_days_ago = timezone.now() - timezone.timedelta(days=30)
                if start_date < thirty_days_ago:
                    start_date = thirty_days_ago
                
                # 统计访问量
                count = ArticleViewRecord.objects.filter(
                    created_at__gte=start_date,
                    created_at__lt=end_date,
                    article__is_delete=False,
                    article__status='published'
                ).count()
                values.append(count)
            
            # 反转列表，使最近的时间显示在最右边
            values.reverse()
            # 只返回值，标签由前端设置
            labels = []
        
        data = {
            "labels": labels,
            "values": values
        }
        
        # 缓存数据，有效期10分钟
        cache.set(cache_key, data, 600)
        
        return Response({
            "code": 200,
            "msg": "success",
            "data": data
        })

    @action(detail=False, methods=['get'], url_path='device_stats')
    def device_stats(self, request):
        """设备统计"""
        cache_key = f"{CACHE_CONFIG['DASHBOARD_CACHE_PREFIX']}stats:device"
        cached_data = cache.get(cache_key)
        if cached_data:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        
        from apps.article.models import ArticleViewRecord
        from django.db.models import Count
        
        # 统计设备类型分布（只统计已发布文章的访问）
        device_stats = ArticleViewRecord.objects.filter(
            article__is_delete=False,
            article__status='published'
        ).values('device_type').annotate(count=Count('device_type')).order_by('-count')
        
        labels = []
        values = []
        for item in device_stats:
            device_type = item['device_type'] or '未知'
            count = item['count']
            if count > 0:  # 只添加count大于0的设备类型
                labels.append(device_type)
                values.append(count)
        
        # 确保所有设备类型都有数据
        if not labels:
            labels = ['桌面端', '移动端', '平板端', '其他']
            values = [0, 0, 0, 0]
        
        data = {
            "labels": labels,
            "values": values
        }
        
        # 缓存数据，有效期10分钟
        cache.set(cache_key, data, 600)
        
        return Response({
            "code": 200,
            "msg": "success",
            "data": data
        })

    @action(detail=False, methods=['get'], url_path='region_stats')
    def region_stats(self, request):
        """地区统计"""
        cache_key = f"{CACHE_CONFIG['DASHBOARD_CACHE_PREFIX']}stats:region"
        cached_data = cache.get(cache_key)
        if cached_data:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        
        from apps.article.models import ArticleViewRecord
        from django.db.models import Count
        
        # 统计地区分布（只统计已发布文章的访问）
        region_stats = ArticleViewRecord.objects.filter(
            article__is_delete=False,
            article__status='published'
        ).values('region').annotate(count=Count('region')).order_by('-count')
        
        labels = []
        values = []
        for item in region_stats:
            region = item['region'] or '未知'
            count = item['count']
            if count > 0:  # 只添加count大于0的地区
                labels.append(region)
                values.append(count)
        
        # 限制显示前5个地区，其他归为"其他"
        if len(labels) > 5:
            top_labels = labels[:5]
            top_values = values[:5]
            other_count = sum(values[5:])
            top_labels.append('其他')
            top_values.append(other_count)
            labels = top_labels
            values = top_values
        
        # 确保有数据
        if not labels:
            labels = ['北京', '上海', '广州', '深圳', '其他']
            values = [0, 0, 0, 0, 0]
        
        data = {
            "labels": labels,
            "values": values
        }
        
        # 缓存数据，有效期10分钟
        cache.set(cache_key, data, 600)
        
        return Response({
            "code": 200,
            "msg": "success",
            "data": data
        })

    @action(detail=False, methods=['get'], url_path='ip_stats')
    def ip_stats(self, request):
        """IP统计"""
        cache_key = f"{CACHE_CONFIG['DASHBOARD_CACHE_PREFIX']}stats:ip"
        cached_data = cache.get(cache_key)
        if cached_data:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        
        from apps.article.models import ArticleViewRecord
        from django.db.models import Count
        
        # 统计IP访问量，取前10个（只统计已发布文章的访问）
        ip_stats = ArticleViewRecord.objects.filter(
            article__is_delete=False,
            article__status='published'
        ).values('ip_addr').annotate(count=Count('ip_addr')).order_by('-count')[:10]
        
        data = []
        for item in ip_stats:
            ip = item['ip_addr'] or '未知'
            data.append({"ip": ip, "count": item['count']})
        
        # 确保有数据
        if not data:
            data = [
                {"ip": "192.168.1.1", "count": 0},
                {"ip": "192.168.1.2", "count": 0},
                {"ip": "192.168.1.3", "count": 0},
                {"ip": "192.168.1.4", "count": 0},
                {"ip": "192.168.1.5", "count": 0}
            ]
        
        # 缓存数据，有效期10分钟
        cache.set(cache_key, data, 600)
        
        return Response({
            "code": 200,
            "msg": "success",
            "data": data
        })
