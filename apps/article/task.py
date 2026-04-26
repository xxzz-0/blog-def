import logging
import os
import re
import urllib.parse
from datetime import timedelta
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.conf import settings
from django.db.models import F
from django.utils import timezone
from celery import shared_task

from .models import Article, Category
from .serializers import ArticleListSerializer
from utils.cache_config import CACHE_CONFIG

logger = logging.getLogger('apps.article.tasks')


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def increase_article_view_count_async(self, article_id):
    lock_key = f"lock:article_view:{article_id}"
    if not cache.add(lock_key, 1, timeout=10):
        logger.warning(f"文章{article_id}浏览量更新任务已在执行，跳过")
        return

    try:
        Article.objects.filter(id=article_id, is_delete=False).update(
            view_count=F("view_count") + 1
        )
        logger.info(f"文章{article_id}浏览量 +1 成功")
    except Article.DoesNotExist:
        logger.error(f"文章{article_id}不存在，浏览量更新失败")
    except Exception as e:
        logger.error(f"文章{article_id}浏览量更新失败：{str(e)}", exc_info=True)
        self.retry(exc=e)
    finally:
        cache.delete(lock_key)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def increase_article_like_count_async(self, article_id):
    try:
        Article.objects.filter(id=article_id, is_delete=False).update(
            like_count=F("like_count") + 1
        )
        logger.info(f"文章{article_id}点赞数 +1")
    except Exception as e:
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def decrease_article_like_count_async(self, article_id):
    try:
        Article.objects.filter(id=article_id, is_delete=False, like_count__gt=0).update(
            like_count=F("like_count") - 1
        )
        logger.info(f"文章{article_id}点赞数 -1")
    except Exception as e:
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def increase_article_collect_count_async(self, article_id):
    try:
        Article.objects.filter(id=article_id, is_delete=False).update(
            collect_count=F("collect_count") + 1
        )
        logger.info(f"文章{article_id}收藏数 +1")
    except Exception as e:
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def decrease_article_collect_count_async(self, article_id):
    try:
        Article.objects.filter(id=article_id, is_delete=False, collect_count__gt=0).update(
            collect_count=F("collect_count") - 1
        )
        logger.info(f"文章{article_id}收藏数 -1")
    except Exception as e:
        self.retry(exc=e)


@shared_task(bind=True)
def preheat_hot_articles(self):
    try:
        qs = Article.objects.filter(
            is_show=True,
            is_delete=False
        ).select_related("user", "category").order_by(
            "-view_count", "-like_count"
        )[:10]

        serializer = ArticleListSerializer(qs, many=True)
        hot_articles_data = serializer.data

        cache.set(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}hot", hot_articles_data, 3600)
        logger.info(f"热点文章缓存预热完成")
        return len(hot_articles_data)

    except Exception as e:
        logger.error(f"热点文章缓存预热失败：{str(e)}", exc_info=True)
        self.retry(exc=e)


@shared_task(bind=True)
def clear_expired_cache(self):
    try:
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}detail:*")
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}list:*")
        cache.delete(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}hot")
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}collect_list:*")

        logger.info("文章缓存清理完成")
        return "success"
    except Exception as e:
        logger.error(f"文章缓存清理失败：{str(e)}", exc_info=True)
        self.retry(exc=e)


@shared_task(bind=True)
def stat_article_data(self):
    try:
        total_articles = Article.objects.filter(is_delete=False).count()
        today = timezone.now().date()
        today_articles = Article.objects.filter(
            is_delete=False, created_at__date=today
        ).count()

        category_stats = []
        for category in Category.objects.filter(is_delete=False):
            count = Article.objects.filter(
                is_delete=False, category=category
            ).count()
            category_stats.append({
                "category_id": category.id,
                "category_name": category.name,
                "article_count": count
            })

        stats = {
            "total_articles": total_articles,
            "today_articles": today_articles,
            "category_stats": category_stats,
            "update_time": timezone.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        cache.set("article_stats", stats, 86400)

        logger.info(f"文章数据统计完成")
        return stats
    except Exception as e:
        logger.error(f"文章数据统计失败：{str(e)}", exc_info=True)
        self.retry(exc=e)


@shared_task(bind=True)
def cleanup_unused_images(self):
    """定期清理未使用的图片"""
    try:
        # 图片存储目录
        image_dir = os.path.join(settings.MEDIA_ROOT, 'article_covers')
        
        # 如果目录不存在，直接返回
        if not os.path.exists(image_dir):
            logger.info(f"图片目录不存在：{image_dir}")
            return "success"
        
        # 获取所有已上传的图片文件
        all_images = []
        for root, dirs, files in os.walk(image_dir):
            for file in files:
                if file.endswith(('.jpg', '.jpeg', '.png', '.gif')):
                    # 生成相对路径
                    rel_path = os.path.relpath(os.path.join(root, file), settings.MEDIA_ROOT)
                    # 生成URL格式
                    image_url = f"/media/{rel_path}"
                    all_images.append(image_url)
        
        logger.info(f"发现 {len(all_images)} 张图片")
        
        # 获取所有文章中使用的图片
        used_images = set()
        
        # 从封面图中提取
        articles = Article.objects.filter(is_delete=False)
        for article in articles:
            if article.cover:
                used_images.add(article.cover)
            
            # 从内容中提取图片
            if article.content:
                img_pattern = re.compile(r'<img[^>]+src="([^"]+)"')
                for match in img_pattern.finditer(article.content):
                    img_url = match.group(1)
                    used_images.add(img_url)
        
        logger.info(f"发现 {len(used_images)} 张被使用的图片")
        
        # 找出未使用的图片
        unused_images = [img for img in all_images if img not in used_images]
        logger.info(f"发现 {len(unused_images)} 张未使用的图片")
        
        # 删除未使用的图片
        deleted_count = 0
        errors = []
        
        for img_url in unused_images:
            try:
                # 从URL中提取文件路径
                parsed_url = urllib.parse.urlparse(img_url)
                file_path = parsed_url.path.lstrip('/')
                
                # 验证路径安全性
                if '..' in file_path or not file_path.startswith('media/article_covers/'):
                    errors.append(f"无效的图片路径: {img_url}")
                    continue
                
                # 检查文件是否存在
                if default_storage.exists(file_path):
                    # 删除文件
                    default_storage.delete(file_path)
                    deleted_count += 1
                    logger.info(f"删除未使用的图片: {file_path}")
                else:
                    errors.append(f"图片不存在: {img_url}")
                    logger.warning(f"尝试删除不存在的图片: {file_path}")
                    
            except Exception as e:
                errors.append(f"删除图片失败 {img_url}: {str(e)}")
                logger.error(f"删除图片失败 {img_url}: {str(e)}")
        
        logger.info(f"清理完成，删除了 {deleted_count} 张未使用的图片")
        
        return {
            "deleted_count": deleted_count,
            "errors": errors
        }
        
    except Exception as e:
        logger.error(f"清理未使用图片失败：{str(e)}", exc_info=True)
        self.retry(exc=e)


@shared_task(bind=True)
def publish_scheduled_articles(self):
    """定时发布文章任务"""
    try:
        now = timezone.now()
        
        # 查询所有需要发布的定时文章
        scheduled_articles = Article.objects.filter(
            is_scheduled=True,
            scheduled_publish_time__lte=now,
            is_show=False,  # 未发布
            is_delete=False
        )
        
        published_count = 0
        for article in scheduled_articles:
            try:
                # 发布文章
                article.is_show = True
                article.is_scheduled = False
                article.scheduled_publish_time = None
                article.save(update_fields=['is_show', 'is_scheduled', 'scheduled_publish_time'])
                
                published_count += 1
                logger.info(f"定时发布文章成功：{article.id} - {article.title}")
                
            except Exception as e:
                logger.error(f"定时发布文章失败：{article.id} - {str(e)}", exc_info=True)
        
        logger.info(f"定时发布任务完成，共发布 {published_count} 篇文章")
        return {
            "published_count": published_count,
            "checked_count": scheduled_articles.count()
        }
        
    except Exception as e:
        logger.error(f"定时发布任务失败：{str(e)}", exc_info=True)
        self.retry(exc=e)