import logging
import time
from typing import List, Tuple
import random

from django.core.cache import cache
from django.db import transaction
from django.db.models import F, Q, Count, Prefetch
from django.utils import timezone
from celery import shared_task
from celery.exceptions import MaxRetriesExceededError

from .models import Comment
from .serializers import CommentSerializer
from apps.user.models import User
from apps.article.models import Article
from utils.cache_config import CACHE_CONFIG

logger = logging.getLogger('apps.comment.tasks')

LOCK_EXPIRE_SECONDS = 10
TASK_RETRY_MAX = 3
TASK_RETRY_BACKOFF = 2
INACTIVE_USER_DAYS = 365

CACHE_KEYS = {
    "comment_like_lock": f"lock:comment_like:{{comment_id}}",
    "user_detail": f"{CACHE_CONFIG['USER_CACHE_PREFIX']}detail:{{user_id}}",
    "article_detail_pattern": f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}detail:*",
    "hot_articles": f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}hot"
}


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def increase_comment_like_count_async(self, comment_id: int):
    try:
        Comment.objects.filter(id=comment_id, is_delete=False).update(
            like_count=F("like_count") + 1,
            updated_at=timezone.now()
        )
        logger.info(f"评论 {comment_id} 点赞数 +1")
    except Exception as e:
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def decrease_comment_like_count_async(self, comment_id: int):
    try:
        Comment.objects.filter(id=comment_id, is_delete=False, like_count__gt=0).update(
            like_count=F("like_count") - 1,
            updated_at=timezone.now()
        )
        logger.info(f"评论 {comment_id} 点赞数 -1")
    except Exception as e:
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def increase_comment_reply_count_async(self, comment_id: int):
    try:
        Comment.objects.filter(id=comment_id, is_delete=False).update(
            reply_count=F("reply_count") + 1,
            updated_at=timezone.now()
        )
    except Exception as e:
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def decrease_comment_reply_count_async(self, comment_id: int):
    try:
        Comment.objects.filter(id=comment_id, is_delete=False, reply_count__gt=0).update(
            reply_count=F("reply_count") - 1,
            updated_at=timezone.now()
        )
    except Exception as e:
        self.retry(exc=e)


@shared_task
def clean_inactive_users() -> int:
    task_start = time.time()
    task_id = clean_inactive_users.request.id

    try:
        inactive_threshold = timezone.now() - timezone.timedelta(days=INACTIVE_USER_DAYS)
        inactive_users = User.objects.filter(
            is_active=True, is_staff=False, is_superuser=False
        ).filter(
            Q(last_login__lt=inactive_threshold) | Q(last_login__isnull=True)
        )

        user_ids: List[int] = list(inactive_users.values_list("id", flat=True))
        cleaned_count = inactive_users.update(is_active=False, updated_at=timezone.now())

        if user_ids:
            cache_keys = [CACHE_KEYS["user_detail"].format(user_id=uid) for uid in user_ids]
            cache.delete_many(cache_keys)

        logger.info(f"[任务{task_id}] 非活跃用户清理完成 | 清理数量：{cleaned_count}")
        return cleaned_count

    except Exception as e:
        logger.error(f"[任务{task_id}] 非活跃用户清理失败：{str(e)}", exc_info=True)
        raise


@shared_task
def sync_comment_count_to_article() -> int:
    task_start = time.time()
    task_id = sync_comment_count_to_article.request.id

    try:
        with transaction.atomic():
            comment_stats: List[Tuple[int, int]] = list(
                Comment.objects.filter(
                    is_delete=False, is_show=True, article_id__isnull=False
                ).values("article_id")
                .annotate(comment_count=Count("id"))
                .values_list("article_id", "comment_count")
            )

            if not comment_stats:
                logger.info(f"[任务{task_id}] 无有效评论数据")
                return 0

            update_objs = []
            article_ids = [stat[0] for stat in comment_stats]
            articles = Article.objects.filter(id__in=article_ids, is_delete=False).in_bulk()

            for article_id, new_count in comment_stats:
                article = articles.get(article_id)
                if article and article.comment_count != new_count:
                    article.comment_count = new_count
                    article.updated_at = timezone.now()
                    update_objs.append(article)

            updated_count = 0
            if update_objs:
                batch_size = 200
                for i in range(0, len(update_objs), batch_size):
                    batch = update_objs[i:i+batch_size]
                    Article.objects.bulk_update(batch, fields=["comment_count", "updated_at"])
                updated_count = len(update_objs)

            cache.delete_pattern(CACHE_KEYS["article_detail_pattern"], timeout=0)
            cache.delete(CACHE_KEYS["hot_articles"])

        logger.info(f"[任务{task_id}] 文章评论数同步完成 | 更新：{updated_count}")
        return updated_count

    except Exception as e:
        logger.error(f"[任务{task_id}] 同步失败：{str(e)}", exc_info=True)
        raise


@shared_task
def preheat_article_comment_cache(article_ids: List[int] = None):
    task_start = time.time()
    task_id = preheat_article_comment_cache.request.id

    try:
        if not article_ids:
            hot_articles = Article.objects.filter(
                is_delete=False, is_show=True
            ).order_by("-like_count")[:20]
            article_ids = [art.id for art in hot_articles]

        preheat_count = 0
        for article_id in article_ids:
            cache_keys = [
                f"comment:article_{article_id}:ordering=-created_at:anon",
                f"comment:article_{article_id}:is_hot=True&ordering=-created_at:anon"
            ]
            for cache_key in cache_keys:
                qs = Comment.objects.filter(
                    article_id=article_id, is_show=True, is_delete=False, is_audit=True, level=1
                ).select_related("user", "article").prefetch_related(
                    Prefetch(
                        "children",
                        queryset=Comment.objects.filter(
                            is_show=True, is_delete=False, is_audit=True, level=2
                        ).select_related("user").prefetch_related(
                            Prefetch(
                                "children",
                                queryset=Comment.objects.filter(
                                    is_show=True, is_delete=False, is_audit=True, level=3
                                ).select_related("user"),
                                to_attr="valid_children"
                            )
                        ),
                        to_attr="valid_children"
                    )
                )

                if "is_hot=True" in cache_key:
                    qs = qs.annotate(total_interact=F("like_count") + F("reply_count")).order_by("-total_interact", "-created_at")
                else:
                    qs = qs.order_by("-created_at")

                serializer = CommentSerializer(qs, many=True)
                cache_data = serializer.data
                cache.set(cache_key, cache_data, 300 + random.randint(0, 60))

            preheat_count += 1

        logger.info(f"[任务{task_id}] 评论缓存预热完成 | 预热文章数：{preheat_count}")
        return preheat_count

    except Exception as e:
        logger.error(f"[任务{task_id}] 预热失败：{str(e)}", exc_info=True)
        raise


@shared_task
def send_comment_reply_notification(comment_id: int):
    task_start = time.time()
    task_id = send_comment_reply_notification.request.id

    try:
        comment = Comment.objects.get(id=comment_id, is_delete=False)
        if not comment.parent:
            return

        parent_comment = comment.parent
        receiver = parent_comment.user
        sender = comment.user

        if receiver == sender:
            return

        logger.info(f"[任务{task_id}] 发送回复通知给用户 {receiver.id}")

    except Comment.DoesNotExist:
        logger.error(f"[任务{task_id}] 评论{comment_id}不存在")
    except Exception as e:
        logger.error(f"[任务{task_id}] 通知发送失败：{str(e)}", exc_info=True)
        raise


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def audit_comment_async(self, comment_id: int) -> None:
    lock_key = f"lock:comment_audit:{comment_id}"
    task_start = time.time()
    task_id = self.request.id

    if not cache.set(lock_key, task_id, nx=True, ex=10):
        return

    try:
        with transaction.atomic():
            comment = Comment.objects.select_for_update().get(id=comment_id, is_delete=False)
            sensitive_words = ["敏感词1", "敏感词2", "广告"]
            is_pass = True
            audit_note = "自动审核通过"

            if any(word in comment.content for word in sensitive_words):
                is_pass = False
                audit_note = "包含敏感词"
            elif len(comment.content.strip()) < 5:
                is_pass = False
                audit_note = "内容过短"

            comment.is_audit = is_pass
            comment.is_show = is_pass
            comment.updated_at = timezone.now()
            comment.save(update_fields=["is_audit", "is_show", "updated_at"])

            if not is_pass:
                logger.warning(f"[任务{task_id}] 评论{comment_id}审核不通过：{audit_note}")

    except Comment.DoesNotExist:
        logger.error(f"[任务{task_id}] 评论{comment_id}不存在")
    except Exception as e:
        logger.error(f"[任务{task_id}] 审核失败：{str(e)}", exc_info=True)
        if self.request.retries < 3:
            self.retry(exc=e)
    finally:
        if cache.get(lock_key) == task_id:
            cache.delete(lock_key)