from rest_framework import viewsets, permissions, filters, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.exceptions import ValidationError, PermissionDenied, Throttled, NotFound
from django.core.cache import cache
from django.db import transaction, IntegrityError
from django.db.models import Prefetch, F, Count, Q, Max
from django.utils import timezone
from django.http import Http404
import logging
import uuid as uuid_module
from typing import Dict, Any, Optional

from .models import Comment, CommentLike
from .serializers import CommentSerializer, CommentCreateSerializer
from .task import (
    increase_comment_like_count_async,
    decrease_comment_like_count_async,
    increase_comment_reply_count_async,
    decrease_comment_reply_count_async,
    audit_comment_async,
    send_comment_reply_notification,
    preheat_article_comment_cache
)
from apps.notification.task import send_comment_notification, send_reply_notification, send_like_notification
from .throttling import CommentLikeThrottle, CommentCreateThrottle
from .exceptions import CommentLevelExceeded, ParentCommentInvalid, ArticleCommentClosed, DuplicateComment
from common.permissions import CommentPermission
from common.paginations import CommentPagination, CommentLimitOffsetPagination
from apps.article.models import Article
from django.contrib.contenttypes.models import ContentType

logger = logging.getLogger('apps.comment')

CACHE_CONFIG = {
    "COMMENT_DETAIL_TTL": 300,
    "COMMENT_LIST_TTL": 300,
    "COMMENT_STATS_TTL": 300,
    "REPORT_LOCK_TTL": 86400,
    "LIKE_LOCK_TTL": 10,
    "CACHE_PREFIX": "comment:",
    "ARTICLE_CACHE_PREFIX": "blog:article:"
}


class CommentViewSet(viewsets.ModelViewSet):
    """
    评论视图集 - 生产级优化版
    核心特性：
    1. 三级评论嵌套展示
    2. 完善权限、限流、缓存
    3. 点赞/取消点赞/回复/举报/删除/审核
    4. 软删除、异步审核、防重复
    5. **禁止评论修改（行业标准）**
    """
    filter_backends = [filters.OrderingFilter, filters.SearchFilter]
    ordering_fields = ["created_at", "like_count", "reply_count"]
    search_fields = ["content", "user__username", "user__nickname"]
    ordering = ["-created_at"]
    permission_classes = [permissions.IsAuthenticatedOrReadOnly, CommentPermission]
    lookup_field = "uuid"
    throttle_classes = [AnonRateThrottle]
    throttle_scope = "comment"
    pagination_class = CommentPagination

    def get_queryset(self):
        # 检查是否有is_audit参数
        is_audit_param = self.request.query_params.get('is_audit')
        # 检查用户是否为管理员
        is_admin = self.request.user.is_staff
        
        if is_audit_param is not None:
            # 处理is_audit参数，无论是否为管理员
            is_audit = is_audit_param.lower() == 'true'
            # 使用all_objects来确保能获取到所有状态的评论，显示全部评论（不限level），但只查询未删除文章的评论
            base_qs = Comment.all_objects.filter(
                is_delete=False,
                is_audit=is_audit,
                article__is_delete=False
            ).select_related("user", "article")
        else:
            # 检查用户是否为管理员
            if is_admin:
                # 管理员可以看到所有评论（无论is_show和is_audit状态），显示全部评论（不限level），但只查询未删除文章的评论
                base_qs = Comment.all_objects.filter(
                    is_delete=False,
                    article__is_delete=False
                ).select_related("user", "article")
            else:
                # 普通用户只能看到已显示且已审核的评论，显示全部评论（不限level），但只查询未删除文章的评论
                base_qs = Comment.objects.filter(
                    is_show=True,
                    is_delete=False,
                    is_audit=True,
                    article__is_delete=False
                ).select_related("user", "article")

        article_id = self.request.query_params.get("article_id")
        if article_id:
            try:
                Article.objects.get(id=article_id, is_delete=False, is_show=True)
                base_qs = base_qs.filter(article_id=article_id)
            except (Article.DoesNotExist, ValueError):
                cache_key = f"{CACHE_CONFIG['CACHE_PREFIX']}article_{article_id}:{self.request.GET.urlencode()}:empty"
                cache.set(cache_key, [], CACHE_CONFIG["COMMENT_LIST_TTL"])
                return Comment.objects.none()

        is_hot = self.request.query_params.get("is_hot")
        if is_hot and is_hot.lower() in ['true', '1']:
            base_qs = base_qs.annotate(
                total_interact=F("like_count") + F("reply_count")
            ).order_by("-total_interact", "-created_at")

        return base_qs

    def get_serializer_class(self) -> Any:
        serializer_map: Dict[str, Any] = {
            "create": CommentCreateSerializer,
            "reply": CommentCreateSerializer,
            "default": CommentSerializer
        }
        return serializer_map.get(self.action, serializer_map["default"])

    def get_throttles(self):
        throttle_map: Dict[str, list] = {
            "create": [CommentCreateThrottle()],
            "reply": [CommentCreateThrottle()],
            "like": [CommentLikeThrottle()],
            "unlike": [CommentLikeThrottle()],
            "restore": [],
            "default": [AnonRateThrottle()]
        }
        return throttle_map.get(self.action, throttle_map["default"])

    def get_permissions(self):
        permission_map: Dict[str, list] = {
            "audit": [permissions.IsAdminUser(), CommentPermission()],
            "report": [permissions.IsAuthenticated(), CommentPermission()],
            "reply": [permissions.IsAuthenticated(), CommentPermission()],
            "restore": [permissions.IsAdminUser(), CommentPermission()],
            "default": [permissions.IsAuthenticatedOrReadOnly(), CommentPermission()]
        }
        return permission_map.get(self.action, permission_map["default"])

    def get_pagination_class(self):
        if self.request.query_params.get('simple_paginate'):
            return CommentLimitOffsetPagination
        return CommentPagination

    def handle_exception(self, exc):
        if isinstance(exc, DuplicateComment):
            logger.warning(f"重复评论拦截 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {str(exc)}")
            return Response({"code": 400, "msg": str(exc), "data": None}, status=status.HTTP_400_BAD_REQUEST)
        elif isinstance(exc, (CommentLevelExceeded, ParentCommentInvalid, ArticleCommentClosed)):
            logger.warning(f"评论业务异常 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {str(exc)}")
            return Response({"code": 400, "msg": str(exc), "data": None}, status=status.HTTP_400_BAD_REQUEST)
        elif isinstance(exc, ValidationError):
            logger.warning(f"评论参数验证失败 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {exc.detail}")
            return Response({"code": 400, "msg": "参数验证失败，请检查输入内容是否正确", "errors": exc.detail, "data": None}, status=status.HTTP_400_BAD_REQUEST)
        elif isinstance(exc, PermissionDenied):
            logger.warning(f"评论权限不足 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')}")
            return Response({"code": 403, "msg": "权限不足，无法执行该操作", "data": None}, status=status.HTTP_403_FORBIDDEN)
        elif isinstance(exc, Throttled):
            logger.warning(f"评论请求限流 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 等待时间: {exc.wait}秒")
            return Response({"code": 429, "msg": f"请求过于频繁，请{exc.wait}秒后再试", "data": None}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        elif isinstance(exc, IntegrityError):
            if "unique_user_article_comment_per_day" in str(exc):
                logger.warning(f"重复评论拦截(数据库层) | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {str(exc)}")
                return Response({"code": 400, "msg": "单日对同一文章只能发布一条评论", "data": None}, status=status.HTTP_400_BAD_REQUEST)
            logger.error(f"评论数据库异常 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {str(exc)}", exc_info=True)
            return Response({"code": 400, "msg": "操作失败，数据已存在或约束冲突", "data": None}, status=status.HTTP_400_BAD_REQUEST)
        elif isinstance(exc, ValueError) and "UUID" in str(exc).upper():
            logger.warning(f"UUID格式错误 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {str(exc)}")
            return Response({"code": 400, "msg": "评论ID格式错误，请检查UUID是否正确（应为36位的合法UUID）", "data": None}, status=status.HTTP_400_BAD_REQUEST)
        elif isinstance(exc, (Comment.DoesNotExist, Http404, NotFound)):
            logger.warning(f"评论不存在 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {str(exc)}")
            return Response({"code": 404, "msg": "评论不存在或已被删除", "data": None}, status=status.HTTP_404_NOT_FOUND)
        else:
            logger.error(f"评论服务器异常 | 动作: {self.action} | 用户ID: {getattr(self.request.user, 'id', '匿名')} | 错误: {str(exc)}", exc_info=True)
            return Response({"code": 500, "msg": "服务器开小差了，请稍后再试~", "data": None}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def create(self, request, *args, **kwargs):
        try:
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            try:
                self.perform_create(serializer)
            except DuplicateComment as e:
                logger.warning(f"重复评论拦截 | 用户ID: {request.user.id} | 文章ID: {request.data.get('article_id')}")
                return Response({"code": 400, "msg": str(e), "data": None}, status=status.HTTP_400_BAD_REQUEST)
            except (ArticleCommentClosed, ParentCommentInvalid, CommentLevelExceeded) as e:
                logger.warning(f"评论创建失败 | 用户ID: {request.user.id} | 原因: {str(e)}")
                return Response({"code": 400, "msg": str(e), "data": None}, status=status.HTTP_400_BAD_REQUEST)

            response_serializer = CommentSerializer(serializer.instance, context=self.get_serializer_context())
            return Response({"code": 201, "msg": "评论创建成功", "data": response_serializer.data}, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            logger.warning(f"评论参数验证失败 | 用户ID: {request.user.id} | 错误: {e.detail}")
            return Response({"code": 400, "msg": "参数验证失败，请检查输入内容", "errors": e.detail, "data": None}, status=status.HTTP_400_BAD_REQUEST)
        except IntegrityError as e:
            logger.error(f"评论创建数据库异常 | 用户ID: {request.user.id} | 错误: {str(e)}", exc_info=True)
            return Response({"code": 400, "msg": "操作失败，数据约束冲突", "data": None}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"创建评论异常 | 用户ID: {request.user.id} | 错误: {str(e)}", exc_info=True)
            return Response({"code": 500, "msg": "评论创建失败，请稍后重试", "data": None}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def get_setting(self, key, default=None):
        """获取系统设置"""
        try:
            from apps.system.models import Setting
            setting = Setting.objects.get(key=key)
            return setting.value
        except Exception:
            return default

    def perform_create(self, serializer):
        user = self.request.user
        article = serializer.context.get('article') or serializer.validated_data.get('article')
        if not article:
            raise ValidationError({"article_id": ["文章不存在或已被删除/下架"]})

        parent = serializer.validated_data.get('parent')
        today = timezone.now().date()

        if parent and hasattr(self, 'kwargs') and self.kwargs.get('pk') == str(parent.uuid):
            raise ValidationError("评论不能引用自身作为父评论")

        if user.id != article.user.id:
            count = Comment.objects.filter(user=user, article=article, created_date=today, is_delete=False).count()
            if count >= 1:
                raise DuplicateComment("单日对同一文章仅可发布一条评论")

        # 检查系统设置是否允许评论
        allow_comments = self.get_setting('allow_comments', 'true')
        if allow_comments.lower() != 'true':
            raise ArticleCommentClosed("系统已关闭评论功能")

        if not article.allow_comment:
            raise ArticleCommentClosed("该文章已关闭评论功能")

        if parent:
            if not self.request.user.is_staff:
                if not parent or not (parent.is_show and not parent.is_delete and parent.is_audit):
                    raise ParentCommentInvalid("只能回复正常显示的评论")
            if parent.level >= 3:
                raise CommentLevelExceeded("评论层级不能超过3级")

        with transaction.atomic():
            comment = serializer.save(user=user)
            # 自动审核：检测是否包含违规词
            from apps.common.utils import check_sensitive_words
            has_sensitive, _ = check_sensitive_words(comment.content)
            # 管理员创建的评论默认通过审核，非管理员创建的评论如果包含违规词则需要审核
            if user.is_staff or not has_sensitive:
                comment.is_audit = True
                comment.is_show = True
            else:
                comment.is_audit = False
                comment.is_show = False
            comment.save(update_fields=["is_audit", "is_show"])
            if comment.parent:
                increase_comment_reply_count_async.delay(comment.parent.id)
                send_comment_reply_notification.delay(comment.id)
                # 发送回复通知
                replier_name = user.nickname or user.username
                send_reply_notification.delay(comment.parent.id, user.id, replier_name)
            else:
                # 发送评论通知
                commenter_name = user.nickname or user.username
                send_comment_notification.delay(article.id, user.id, commenter_name)
            if hasattr(article, "increase_comment_count"):
                article.increase_comment_count()
            if not comment.is_audit:
                audit_comment_async.delay(comment.id)

        self._clear_related_cache(comment)
        if parent:
            cache.delete(f"{CACHE_CONFIG['CACHE_PREFIX']}detail:{parent.uuid}")
        logger.info(f"评论创建成功 | 用户ID: {user.id} | 文章ID: {article.id} | 评论UUID: {comment.uuid}")

    # ====================== 【关键】禁用评论修改 ======================
    def update(self, request, *args, **kwargs):
        """禁止修改评论（行业标准规范）"""
        return Response({
            "code": 403,
            "msg": "评论发布后不可修改，如需调整请删除后重新发布",
            "data": None
        }, status=status.HTTP_403_FORBIDDEN)

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    def perform_update(self, serializer):
        pass  # 永远不会执行
    # =================================================================

    @action(["POST"], detail=True)
    def like(self, request, uuid=None):
        try:
            valid_uuid = uuid_module.UUID(str(uuid))
        except (ValueError, TypeError):
            return Response({"code": 400, "msg": "评论ID格式错误", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if request.user.is_staff:
                comment = Comment.all_objects.get(uuid=valid_uuid)
            else:
                comment = Comment.objects.get(uuid=valid_uuid, is_show=True, is_delete=False, is_audit=True)
        except Comment.DoesNotExist:
            return Response({"code": 404, "msg": "评论不存在或已被删除", "data": None}, status=status.HTTP_404_NOT_FOUND)

        user = request.user
        lock_key = f"{CACHE_CONFIG['CACHE_PREFIX']}like:lock:{comment.uuid}:{user.id}"
        if not cache.add(lock_key, 1, CACHE_CONFIG["LIKE_LOCK_TTL"]):
            return Response({"code": 400, "msg": "操作频繁，请稍后再试", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                like_record, created = CommentLike.objects.get_or_create(user=user, comment=comment, defaults={"is_delete": False})
                if not created and not like_record.is_delete:
                    return Response({"code": 400, "msg": "你已为该评论点赞，无法重复点赞", "data": None}, status=status.HTTP_400_BAD_REQUEST)
                if like_record.is_delete:
                    like_record.is_delete = False
                    like_record.save(update_fields=["is_delete"])
                increase_comment_like_count_async.delay(comment.id)
                # 发送点赞通知
                liker_name = user.nickname or user.username
                content_type = ContentType.objects.get_for_model(Comment)
                send_like_notification.delay(content_type.id, comment.id, user.id, liker_name)
            self._clear_related_cache(comment)
            logger.info(f"评论点赞成功 | 用户ID: {user.id} | 评论UUID: {comment.uuid}")
            return Response({"code": 200, "msg": "点赞成功", "data": {"uuid": comment.uuid, "like_count": comment.like_count}})
        finally:
            cache.delete(lock_key)

    @action(["POST"], detail=True)
    def unlike(self, request, uuid=None):
        try:
            valid_uuid = uuid_module.UUID(str(uuid))
        except (ValueError, TypeError):
            return Response({"code": 400, "msg": "评论ID格式错误", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if request.user.is_staff:
                comment = Comment.all_objects.get(uuid=valid_uuid)
            else:
                comment = Comment.objects.get(uuid=valid_uuid, is_show=True, is_delete=False, is_audit=True)
        except Comment.DoesNotExist:
            return Response({"code": 404, "msg": "评论不存在或已被删除", "data": None}, status=status.HTTP_404_NOT_FOUND)

        user = request.user
        like_record = CommentLike.objects.filter(user=user, comment=comment, is_delete=False).first()
        if not like_record:
            return Response({"code": 400, "msg": "你尚未为该评论点赞", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        like_record.is_delete = True
        like_record.save(update_fields=["is_delete"])
        if comment.like_count > 0:
            decrease_comment_like_count_async.delay(comment.id)
        self._clear_related_cache(comment)
        logger.info(f"取消点赞成功 | 用户ID: {user.id} | 评论UUID: {comment.uuid}")
        return Response({"code": 200, "msg": "取消点赞成功", "data": {"uuid": comment.uuid, "like_count": comment.like_count}})

    def destroy(self, request, *args, **kwargs):
        uuid_str = self.kwargs.get('uuid')
        try:
            valid_uuid = uuid_module.UUID(str(uuid_str))
        except (ValueError, TypeError):
            logger.warning(f"删除评论UUID格式错误 | UUID: {uuid_str} | 用户ID: {request.user.id}")
            return Response({"code": 400, "msg": "评论ID格式错误", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if request.user.is_staff:
                comment = Comment.all_objects.get(uuid=valid_uuid)
            else:
                comment = Comment.objects.get(uuid=valid_uuid, is_delete=False, user=request.user)
        except Comment.DoesNotExist:
            logger.warning(f"删除评论失败 | 用户ID: {request.user.id} | 评论UUID: {uuid_str} | 原因: 评论不存在或无删除权限")
            return Response({"code": 404, "msg": "评论不存在、已被删除或你无权限删除该评论", "data": None}, status=status.HTTP_404_NOT_FOUND)

        if not (request.user == comment.user or request.user == comment.article.user or request.user.is_staff):
            logger.warning(f"删除评论失败 | 用户ID: {request.user.id} | 评论UUID: {comment.uuid} | 原因: 无删除权限")
            return Response({"code": 403, "msg": "仅评论作者、文章作者或管理员可删除该评论", "data": None}, status=status.HTTP_403_FORBIDDEN)

        if comment.is_delete:
            logger.warning(f"删除评论失败 | 用户ID: {request.user.id} | 评论UUID: {comment.uuid} | 原因: 评论已被删除")
            return Response({"code": 400, "msg": "该评论已被删除，无需重复操作", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                comment.soft_delete()
                if hasattr(comment.article, "decrease_comment_count"):
                    comment.article.decrease_comment_count()
                if comment.parent:
                    decrease_comment_reply_count_async.delay(comment.parent.id)
            self._clear_related_cache(comment)
            logger.info(f"评论删除成功 | 用户ID: {request.user.id} | 文章ID: {comment.article.id} | 评论UUID: {comment.uuid}")
            return Response({"code": 200, "msg": "评论删除成功（软删除）", "data": {"uuid": comment.uuid, "article_id": comment.article.id, "is_delete": comment.is_delete}}, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"评论删除失败 | 用户ID: {request.user.id} | 评论UUID: {comment.uuid} | 错误: {str(e)}", exc_info=True)
            return Response({"code": 500, "msg": "评论删除失败，请稍后重试", "data": {"uuid": comment.uuid}}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(["POST"], detail=True)
    def restore(self, request, uuid=None):
        try:
            valid_uuid = uuid_module.UUID(str(uuid))
        except (ValueError, TypeError):
            logger.warning(f"恢复评论UUID格式错误 | UUID: {uuid}")
            return Response({"code": 400, "msg": "评论ID格式错误", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            comment = Comment.all_objects.get(uuid=valid_uuid)
        except Comment.DoesNotExist:
            logger.warning(f"评论恢复失败 | 管理员ID: {request.user.id} | 评论UUID: {uuid} | 原因: 评论不存在")
            return Response({"code": 404, "msg": "评论不存在", "data": None}, status=status.HTTP_404_NOT_FOUND)

        if not comment.is_delete:
            logger.warning(f"评论恢复失败 | 管理员ID: {request.user.id} | 评论UUID: {uuid} | 原因: 评论未被删除")
            return Response({"code": 400, "msg": "该评论未被删除，无需恢复", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                comment.is_delete = False
                comment.is_show = True
                comment.save(update_fields=["is_delete", "is_show", "updated_at"])
                if comment.parent:
                    increase_comment_reply_count_async.delay(comment.parent.id)
                if hasattr(comment.article, "increase_comment_count"):
                    comment.article.increase_comment_count()
            self._clear_related_cache(comment)
            logger.info(f"评论恢复成功 | 管理员ID: {request.user.id} | 评论UUID: {uuid} | 文章ID: {comment.article.id}")
            return Response({"code": 200, "msg": "评论恢复成功", "data": {"uuid": comment.uuid, "article_id": comment.article.id, "is_delete": comment.is_delete}}, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"评论恢复失败 | 管理员ID: {request.user.id} | 评论UUID: {uuid} | 错误: {str(e)}", exc_info=True)
            return Response({"code": 500, "msg": "评论恢复失败，请稍后重试", "data": {"uuid": uuid}}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(["POST"], detail=True)
    def audit(self, request, uuid=None):
        try:
            valid_uuid = uuid_module.UUID(str(uuid))
        except (ValueError, TypeError):
            logger.warning(f"审核评论UUID格式错误 | UUID: {uuid}")
            return Response({"code": 400, "msg": "评论ID格式错误", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            comment = Comment.all_objects.get(uuid=valid_uuid)
        except Comment.DoesNotExist:
            logger.warning(f"审核评论失败 | 管理员ID: {request.user.id} | 评论UUID: {uuid} | 原因: 评论不存在")
            return Response({"code": 404, "msg": "评论不存在", "data": None}, status=status.HTTP_404_NOT_FOUND)

        is_audit = request.data.get("is_audit", True)
        reason = request.data.get("reason")
        comment.is_audit = is_audit
        comment.is_show = is_audit
        comment.save(update_fields=["is_audit", "is_show", "updated_at"])
        
        # 发送审核通知
        from apps.notification.task import send_audit_notification
        from django.contrib.contenttypes.models import ContentType
        status_str = 'approved' if is_audit else 'rejected'
        send_audit_notification.delay(comment.id, comment.user.id, status_str, reason)
        
        self._clear_related_cache(comment)
        logger.info(f"评论审核完成 | 管理员ID: {request.user.id} | 评论UUID: {comment.uuid} | 状态: {'通过' if is_audit else '拒绝'}")
        return Response({"code": 200, "msg": f"评论审核{'通过' if is_audit else '拒绝'}", "data": {"uuid": comment.uuid, "is_audit": is_audit}})

    @action(["POST"], detail=True)
    def toggle_show(self, request, uuid=None):
        """切换评论显示状态"""
        try:
            valid_uuid = uuid_module.UUID(str(uuid))
        except (ValueError, TypeError):
            logger.warning(f"切换评论显示状态UUID格式错误 | UUID: {uuid}")
            return Response({"code": 400, "msg": "评论ID格式错误", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            comment = Comment.all_objects.get(uuid=valid_uuid)
        except Comment.DoesNotExist:
            logger.warning(f"切换评论显示状态失败 | 管理员ID: {request.user.id} | 评论UUID: {uuid} | 原因: 评论不存在")
            return Response({"code": 404, "msg": "评论不存在", "data": None}, status=status.HTTP_404_NOT_FOUND)

        # 切换显示状态
        is_show = request.data.get("is_show", not comment.is_show)
        comment.is_show = is_show
        comment.save(update_fields=["is_show", "updated_at"])
        
        self._clear_related_cache(comment)
        logger.info(f"评论显示状态切换完成 | 管理员ID: {request.user.id} | 评论UUID: {comment.uuid} | 状态: {'显示' if is_show else '隐藏'}")
        return Response({"code": 200, "msg": f"评论已{'显示' if is_show else '隐藏'}", "data": {"uuid": comment.uuid, "is_show": is_show}})

    @action(["GET"], detail=False, url_path="article/(?P<article_id>[^/.]+)/stats")
    def article_comment_stats(self, request, article_id=None):
        try:
            article_id = int(article_id)
        except (ValueError, TypeError):
            return Response({"code": 400, "msg": "文章ID格式错误", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        cache_key = f"{CACHE_CONFIG['CACHE_PREFIX']}article_{article_id}:stats"
        cached_stats = cache.get(cache_key)
        if cached_stats:
            return Response({"code": 200, "msg": "success", "data": cached_stats})

        if not Article.objects.filter(id=article_id, is_delete=False, is_show=True).exists():
            return Response({"code": 404, "msg": "文章不存在", "data": None}, status=status.HTTP_404_NOT_FOUND)

        stats_filter = {"article_id": article_id, "is_delete": False, "is_audit": True}
        if request.user.is_staff:
            stats_filter.pop("is_delete")
            stats_filter.pop("is_audit")

        stats = Comment.objects.filter(**stats_filter).aggregate(
            total_count=Count("id"),
            hot_comment_count=Count("id", filter=Q(like_count__gt=10)),
            latest_comment_time=Max("created_at")
        )
        cache.set(cache_key, stats, CACHE_CONFIG["COMMENT_STATS_TTL"])
        return Response({"code": 200, "msg": "success", "data": stats})

    def list(self, request, *args, **kwargs):
        article_id = request.query_params.get("article_id")
        ordering = request.query_params.get("ordering", "-created_at")

        if article_id:
            # 生成包含用户身份的缓存键
            user_ident = request.user.id if request.user.is_authenticated else 'anon'
            if ordering == "-like_count":
                cache_key = f"comment:article_{article_id}:is_hot=True&ordering=-created_at:{user_ident}"
            else:
                cache_key = f"comment:article_{article_id}:ordering=-created_at:{user_ident}"

            cached_data = cache.get(cache_key)
            if cached_data is not None:
                page = request.query_params.get("page", 1)
                page_size = request.query_params.get("page_size", 10)
                try:
                    page = int(page)
                    page_size = int(page_size)
                except:
                    page = 1
                    page_size = 10

                total = len(cached_data)
                start = (page - 1) * page_size
                end = start + page_size

                # ✅ 缓存命中也包裹成 code/msg/data
                return Response({
                    "code": 200,
                    "msg": "success",
                    "data": {
                        "count": total,
                        "next": None,
                        "previous": None,
                        "results": cached_data[start:end]
                    }
                })

            queryset = self.filter_queryset(self.get_queryset())
            serializer = self.get_serializer(queryset, many=True)
            full_data = serializer.data
            cache.set(cache_key, full_data, timeout=300)

        # 下面保持不变，确保永远返回 code/msg/data
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return Response({
                "code": 200,
                "msg": "success",
                "data": self.get_paginated_response(serializer.data).data
            })

        serializer = self.get_serializer(queryset, many=True)
        return Response({
            "code": 200,
            "msg": "success",
            "data": {
                "count": len(serializer.data),
                "next": None,
                "previous": None,
                "results": serializer.data
            }
        })

    @action(["POST"], detail=True)
    def report(self, request, uuid=None):
        try:
            valid_uuid = uuid_module.UUID(str(uuid))
        except (ValueError, TypeError):
            logger.warning(f"举报评论UUID格式错误 | UUID: {uuid}")
            return Response({"code": 400, "msg": "评论ID格式错误", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if request.user.is_staff:
                comment = Comment.all_objects.get(uuid=valid_uuid)
            else:
                comment = Comment.objects.get(uuid=valid_uuid, is_show=True, is_delete=False, is_audit=True)
        except Comment.DoesNotExist:
            logger.warning(
                f"评论不存在 | 动作: report | 用户ID: {request.user.id} | 错误: No Comment matches the given query.")
            return Response({"code": 404, "msg": "评论不存在或已被删除", "data": None},
                            status=status.HTTP_404_NOT_FOUND)

        report_reason = request.data.get("reason", "")
        report_type = request.data.get("type", "spam")
        if not report_reason or len(report_reason) < 10:
            return Response({"code": 400, "msg": "举报理由不能为空且至少10个字", "data": None},
                            status=status.HTTP_400_BAD_REQUEST)

        report_lock_key = f"{CACHE_CONFIG['CACHE_PREFIX']}report:lock:{comment.uuid}:{request.user.id}"
        if cache.get(report_lock_key):
            return Response({"code": 400, "msg": "24小时内请勿重复举报同一评论", "data": None},
                            status=status.HTTP_400_BAD_REQUEST)

        comment.is_audit = False
        comment.is_show = False
        comment.save(update_fields=["is_audit", "is_show", "updated_at"])

        cache.set(report_lock_key, 1, CACHE_CONFIG["REPORT_LOCK_TTL"])
        self._clear_related_cache(comment)

        logger.info(f"评论举报成功 | 用户ID: {request.user.id} | 评论UUID: {comment.uuid} | 已隐藏")
        return Response({"code": 201, "msg": "举报提交成功，评论已隐藏，等待管理员审核", "data": {"uuid": comment.uuid}},
                        status=status.HTTP_201_CREATED)

    @action(["POST"], detail=True)
    def reply(self, request, uuid=None):
        try:
            valid_uuid = uuid_module.UUID(str(uuid))
        except (ValueError, TypeError):
            return Response({"code": 400, "msg": "评论ID格式错误", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if request.user.is_staff:
                parent_comment = Comment.all_objects.get(uuid=valid_uuid)
            else:
                parent_comment = Comment.objects.get(uuid=valid_uuid, is_show=True, is_delete=False, is_audit=True)
        except Comment.DoesNotExist:
            return Response({"code": 404, "msg": "评论不存在或已被删除", "data": None}, status=status.HTTP_404_NOT_FOUND)

        content = request.data.get("content")
        if not content:
            return Response({"code": 400, "msg": "回复内容不能为空", "data": None}, status=status.HTTP_400_BAD_REQUEST)

        serializer = CommentCreateSerializer(
            data={"article_id": parent_comment.article.id, "content": content, "parent": parent_comment.uuid},
            context={"request": request, "article": parent_comment.article}
        )
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response({"code": 201, "msg": "回复成功", "data": CommentSerializer(serializer.instance).data}, status=status.HTTP_201_CREATED)

    def _clear_related_cache(self, comment: Comment) -> None:
        article_id = getattr(comment.article, 'id', None)
        if not article_id or not comment:
            return

        # 清理所有可能的评论列表缓存（包括不同用户的缓存）
        cache.delete_pattern(f"comment:article_{article_id}:*")

        # 清理评论详情缓存
        cache.delete(f"{CACHE_CONFIG['CACHE_PREFIX']}detail:{comment.uuid}")
        
        # 清理文章相关缓存
        cache.delete(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}detail:{article_id}")
        cache.delete(f"article:detail:{article_id}")
        
        # 清理其他相关缓存
        cache.delete_pattern(f"views.decorators.cache.cache_page.*.*/api/comments/.*article_id={article_id}.*")
        cache.delete_pattern(f"{CACHE_CONFIG['CACHE_PREFIX']}page:*:article_{article_id}*")
        cache.delete(f"{CACHE_CONFIG['CACHE_PREFIX']}article_{article_id}:hot")
        cache.delete(f"{CACHE_CONFIG['CACHE_PREFIX']}article_{article_id}:stats")
        cache.delete_pattern(f"{CACHE_CONFIG['CACHE_PREFIX']}article_all:*")
        
        logger.debug(f"缓存清理完成 | 文章ID: {article_id} | 评论UUID: {comment.uuid}")