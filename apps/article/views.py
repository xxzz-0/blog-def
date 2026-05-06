from rest_framework import viewsets, permissions, filters, status
from django_filters.rest_framework import DjangoFilterBackend
from django.core.cache import cache
from django.core.files.storage import default_storage
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.exceptions import (
    ValidationError, PermissionDenied, NotAuthenticated, Throttled
)
from django.http import Http404
from django.db import IntegrityError, transaction
from django.db.models import Q
from haystack.query import SearchQuerySet
import logging
import os
import uuid
from datetime import datetime
from typing import Dict, Any
import re
import urllib.parse

from .models import Article, Category, ArticleLike, ArticleCollection, ArticleViewRecord
from apps.common.utils import check_sensitive_words
from apps.user.models import User
from apps.user.tasks import send_mention_notification
from utils.analytics import get_client_ip, get_device_type, get_region_from_ip
from apps.file.models import Image
from apps.file.serializers import ImageSerializer
from .serializers import (
    CategorySerializer, ArticleListSerializer, ArticleDetailSerializer, ArticleCreateUpdateSerializer
)
from .task import (
    increase_article_view_count_async,
    preheat_hot_articles,
    increase_article_like_count_async,
    decrease_article_like_count_async,
    increase_article_collect_count_async,
    decrease_article_collect_count_async,
)
from apps.notification.task import send_like_notification, send_audit_notification
from django.contrib.contenttypes.models import ContentType
from common.permissions import ArticlePermission, CategoryPermission
from common.paginations import ArticlePagination
from common.throttling import (
    SensitiveOperationThrottle,
    ArticleLikeCollectThrottle,
    CategoryOperationThrottle
)
from utils.cache_config import CACHE_CONFIG

logger = logging.getLogger('apps.article')


class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.filter(is_delete=False)
    serializer_class = CategorySerializer
    permission_classes = [CategoryPermission]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["sort", "created_at"]
    ordering = ["sort", "-created_at"]
    throttle_classes = [CategoryOperationThrottle]

    def get_throttles(self):
        if self.action in ["create", "update", "partial_update", "destroy"]:
            return [CategoryOperationThrottle()]
        return []

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                category = serializer.save()
            cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}list:*")
            logger.info(f"分类创建成功 | 管理员ID: {self.request.user.id} | 分类名称: {category.name} | 分类ID: {category.id}")
        except Exception as e:
            logger.error(f"分类创建失败 | 管理员ID: {self.request.user.id} | 错误: {str(e)}", exc_info=True)
            raise ValidationError({"msg": f"分类创建失败：{str(e)}"})

    def create(self, request, *args, **kwargs):
        # 检查是否有相同名称的软删除分类
        category_name = request.data.get('name')
        if category_name:
            # 使用 all_objects 管理器查找已删除的同名分类
            deleted_category = Category.all_objects.filter(name=category_name, is_delete=True).first()
            if deleted_category:
                # 恢复已删除的分类
                try:
                    with transaction.atomic():
                        deleted_category.is_delete = False
                        # 更新排序
                        if 'sort' in request.data:
                            deleted_category.sort = request.data['sort']
                        deleted_category.save()
                    
                    cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}list:*")
                    logger.info(f"分类恢复成功 | 管理员ID: {request.user.id} | 分类名称: {deleted_category.name} | 分类ID: {deleted_category.id}")
                    
                    # 序列化返回恢复后的分类
                    serializer = self.get_serializer(deleted_category)
                    return Response({
                        "code": 200,
                        "msg": "分类已恢复",
                        "data": serializer.data
                    }, status=status.HTTP_200_OK)
                except Exception as e:
                    logger.error(f"分类恢复失败 | 管理员ID: {request.user.id} | 错误: {str(e)}", exc_info=True)
                    return Response({
                        "code": 500,
                        "msg": "分类恢复失败",
                        "data": None
                    }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
        # 没有已删除的同名分类，创建新分类
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response({
            "code": 200,
            "msg": "分类创建成功",
            "data": serializer.data
        }, status=status.HTTP_200_OK)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}list:*")
        return Response({
            "code": 200,
            "msg": "分类修改成功",
            "data": serializer.data
        }, status=status.HTTP_200_OK)

    def destroy(self, request, *args, **kwargs):
        try:
            category = self.get_object()
            with transaction.atomic():
                category.is_delete = True
                category.save(update_fields=["is_delete", "updated_at"])
            cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}list:*")
            logger.info(f"分类软删除成功 | 管理员ID: {request.user.id} | 分类名称: {category.name} | 分类ID: {category.id}")
            return Response({
                "code": 200,
                "msg": "分类删除成功（软删除）",
                "data": {"category_id": category.id}
            }, status=status.HTTP_200_OK)
        except Http404:
            return Response({
                "code": 404,
                "msg": "分类不存在",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": "分类删除失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            paginated_response = self.get_paginated_response(serializer.data)
            return Response({
                "code": 200,
                "msg": "success",
                "data": {
                    "count": paginated_response.data.get('count'),
                    "next": paginated_response.data.get('next'),
                    "previous": paginated_response.data.get('previous'),
                    "results": paginated_response.data.get('results')
                }
            }, status=status.HTTP_200_OK)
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
        }, status=status.HTTP_200_OK)

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return Response({
            "code": 200,
            "msg": "success",
            "data": serializer.data
        }, status=status.HTTP_200_OK)

    @action(methods=['post'], detail=True)
    def restore(self, request, *args, **kwargs):
        """恢复已删除的分类"""
        try:
            # 使用 all_objects 管理器获取已删除的分类
            category = Category.all_objects.get(id=kwargs['pk'])
            if not category.is_delete:
                return Response({
                    "code": 400,
                    "msg": "分类未被删除，无需恢复",
                    "data": None
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # 恢复分类
            with transaction.atomic():
                category.is_delete = False
                # 如果前端传了排序值，更新排序
                if 'sort' in request.data:
                    category.sort = request.data['sort']
                category.save()
            
            cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}list:*")
            logger.info(f"分类恢复成功 | 管理员ID: {request.user.id} | 分类名称: {category.name} | 分类ID: {category.id}")
            
            # 序列化返回恢复后的分类
            serializer = self.get_serializer(category)
            return Response({
                "code": 200,
                "msg": "分类恢复成功",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
        except Category.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "分类不存在",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"分类恢复失败 | 管理员ID: {request.user.id} | 错误: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "分类恢复失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ArticleViewSet(viewsets.ModelViewSet):
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["category", "user", "tags", "is_show", "status"]
    search_fields = ["title", "content", "tags", "user__username", "user__nickname"]
    ordering_fields = ["created_at", "view_count", "like_count", "comment_count", "collect_count"]
    ordering = ["-created_at"]
    permission_classes = [permissions.IsAuthenticatedOrReadOnly, ArticlePermission]
    pagination_class = ArticlePagination
    throttle_classes = []

    def get_queryset(self):
        try:
            queryset = Article.objects.filter(is_delete=False).select_related("user", "category")
            
            # retrieve、update、partial_update、destroy动作单独处理权限，这里只返回基础查询集
            if self.action in ['retrieve', 'update', 'partial_update', 'destroy']:
                return queryset
            
            # 检查是否有title参数（只搜索标题）
            title_param = self.request.query_params.get('title')
            if title_param:
                queryset = queryset.filter(title__icontains=title_param)
            
            # 检查是否有author参数（搜索作者用户名或昵称）
            author_param = self.request.query_params.get('author')
            if author_param:
                queryset = queryset.filter(
                    Q(user__username__icontains=author_param) | 
                    Q(user__nickname__icontains=author_param)
                )
            
            # 检查是否有is_audit参数
            is_audit_param = self.request.query_params.get('is_audit')
            if is_audit_param is not None:
                # 处理is_audit参数，无论是否为管理员
                is_audit = is_audit_param.lower() == 'true'
                queryset = queryset.filter(is_audit=is_audit)
            
            # 检查是否有status参数
            status_param = self.request.query_params.get('status')
            if status_param:
                # 如果提供了status参数，使用它
                queryset = queryset.filter(status=status_param)
            elif not self.request.user.is_staff:
                # 非管理员默认只看已审核和已发布的
                queryset = queryset.filter(is_show=True, is_audit=True, status='published')
            else:
                # 管理员可以看到所有状态的文章，但默认只看已发布的
                queryset = queryset.filter(status='published')
            
            # 处理私密文章：只有作者和管理员可以查看
            user = self.request.user
            if user.is_authenticated:
                if not user.is_staff:
                    # 非管理员：只能看到自己的私密文章或公开文章
                    queryset = queryset.filter(
                        Q(is_private=False) | Q(user=user)
                    )
            else:
                # 未登录用户：只能看到公开文章
                queryset = queryset.filter(is_private=False)
            
            return queryset
        except Exception as e:
            logger.error(f"获取文章列表查询集失败: {str(e)}", exc_info=True)
            raise

    def get_serializer_class(self) -> Any:
        serializer_map: Dict[str, Any] = {
            "list": ArticleListSerializer,
            "hot": ArticleListSerializer,
            "collect_list": ArticleListSerializer,
            "create": ArticleCreateUpdateSerializer,
            "update": ArticleCreateUpdateSerializer,
            "partial_update": ArticleCreateUpdateSerializer,
            "retrieve": ArticleDetailSerializer,
            "like": ArticleDetailSerializer,
            "unlike": ArticleDetailSerializer,
            "collect": ArticleDetailSerializer,
            "uncollect": ArticleDetailSerializer,
            "check_collect": ArticleDetailSerializer,
            "restore": ArticleDetailSerializer
        }
        return serializer_map.get(self.action, ArticleDetailSerializer)

    def get_throttles(self):
        throttle_mapping = {
            "create": [SensitiveOperationThrottle()],
            "like": [ArticleLikeCollectThrottle()],
            "unlike": [ArticleLikeCollectThrottle()],
            "collect": [ArticleLikeCollectThrottle()],
            "uncollect": [ArticleLikeCollectThrottle()],
            "hot": [AnonRateThrottle()],
            "restore": [],
            "audit": [],
        }
        return throttle_mapping.get(self.action, [])

    def perform_create(self, serializer):
        user = self.request.user
        if not user.is_staff:
            article_count = Article.objects.filter(user=user, is_delete=False).count()
            if article_count >= CACHE_CONFIG["MAX_ARTICLE_PER_USER"]:
                raise ValidationError({
                    "code": 400,
                    "msg": f"每位用户最多只能发布{CACHE_CONFIG['MAX_ARTICLE_PER_USER']}篇文章",
                    "data": None
                })
        try:
            with transaction.atomic():
                article = serializer.save(user=user)
                # 自动审核：检测是否包含违规词

                has_sensitive, _ = check_sensitive_words(article.title + " " + article.content)
                # 管理员发布的文章默认通过审核，非管理员发布的文章如果包含违规词则需要审核
                if user.is_staff or not has_sensitive:
                    article.is_audit = True
                else:
                    article.is_audit = False
                # 如果设置了定时发布，暂时不显示文章
                if article.is_scheduled and article.scheduled_publish_time:
                    article.is_show = False
                
                article.save(update_fields=["is_audit", "is_show"])
                
                # 处理@提及通知
                mentioned_users = serializer.validated_data.get('mentioned_users', [])
                
                # 从文章内容中提取@nickname

                content = article.content
                # 匹配@用户昵称，格式为@nickname
                mentions = re.findall(r'@([\w\u4e00-\u9fa5]+)', content)
                
                # 去重
                unique_mentions = set(mentions)
                
                # 查找对应的用户

                for nickname in unique_mentions:
                    try:
                        mentioned_user = User.objects.filter(nickname=nickname, is_active=True, is_staff=False).first()
                        if mentioned_user and mentioned_user.id != user.id:  # 不通知自己

                            send_mention_notification.delay(article.id, user.id, mentioned_user.id)
                    except Exception as e:
                        logger.error(f"处理@提及通知失败 | 错误: {str(e)}", exc_info=True)
                
                # 处理传统的mentioned_users数组
                if mentioned_users:

                    for mentioned_user_id in mentioned_users:
                        if mentioned_user_id != user.id:  # 不通知自己
                            send_mention_notification.delay(article.id, user.id, mentioned_user_id)
            self._clear_article_caches(article.id)
            logger.info(f"文章创建成功 | 用户ID: {user.id} | 文章标题: {article.title} | 文章ID: {article.id} | 审核状态: {article.is_audit}")
        except Exception as e:
            raise ValidationError({
                "code": 500,
                "msg": f"创建文章失败：{str(e)}",
                "data": None
            })

    @action(detail=False, methods=['get'], permission_classes=[permissions.IsAdminUser])
    def audit(self, request, *args, **kwargs):
        """获取待审核文章列表"""
        try:
            queryset = Article.objects.filter(
                is_delete=False,
                is_audit=False,
                is_show=True,
                status='published'
            ).select_related('user', 'category')
            
            # 分页
            page = self.paginate_queryset(queryset)
            if page is not None:
                serializer = self.get_serializer(page, many=True)
                return self.get_paginated_response(serializer.data)
            
            serializer = self.get_serializer(queryset, many=True)
            return Response({
                "code": 200,
                "msg": "success",
                "data": serializer.data
            })
        except Exception as e:
            logger.error(f"获取待审核文章列表失败: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "获取待审核文章列表失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=True, methods=['post'], permission_classes=[permissions.IsAdminUser])
    def approve(self, request, *args, **kwargs):
        """审核通过文章"""
        article = self.get_object()
        try:
            with transaction.atomic():
                article.is_audit = True
                article.save(update_fields=["is_audit", "updated_at"])
            
            # 发送审核通知
            send_audit_notification.delay(article.id, article.user.id, 'approved', '')
            
            self._clear_article_caches(article.id)
            logger.info(f"文章审核通过 | 管理员ID: {request.user.id} | 文章ID: {article.id}")
            
            return Response({
                "code": 200,
                "msg": "文章已通过审核",
                "data": {
                    "article_id": article.id,
                    "is_audit": article.is_audit
                }
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"文章审核通过失败 | 管理员ID: {request.user.id} | 文章ID: {article.id} | 错误: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "审核失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=True, methods=['post'], permission_classes=[permissions.IsAdminUser])
    def reject(self, request, *args, **kwargs):
        """审核拒绝文章"""
        article = self.get_object()
        try:
            with transaction.atomic():
                article.is_audit = False
                article.save(update_fields=["is_audit", "updated_at"])
            
            # 发送审核通知
            send_audit_notification.delay(article.id, article.user.id, 'rejected', '')
            
            self._clear_article_caches(article.id)
            logger.info(f"文章审核拒绝 | 管理员ID: {request.user.id} | 文章ID: {article.id}")
            
            return Response({
                "code": 200,
                "msg": "文章已拒绝审核",
                "data": {
                    "article_id": article.id,
                    "is_audit": article.is_audit
                }
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"文章审核拒绝失败 | 管理员ID: {request.user.id} | 文章ID: {article.id} | 错误: {str(e)}", exc_info=True)
            return Response({
                "code": 500,
                "msg": "审核失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response({
            "code": 200,
            "msg": "文章发布成功",
            "data": serializer.data
        }, status=status.HTTP_200_OK)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        if not (request.user == instance.user or request.user.is_staff):
            raise PermissionDenied("仅文章作者或管理员可修改该文章")
        try:
            with transaction.atomic():
                serializer = self.get_serializer(instance, data=request.data, partial=partial)
                serializer.is_valid(raise_exception=True)
                self.perform_update(serializer)
            self._clear_article_caches(instance.id)
            return Response({
                "code": 200,
                "msg": "文章修改成功",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({
                "code": 400,
                "msg": "参数校验失败",
                "data": e.detail
            }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": "文章修改失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def partial_update(self, request, *args, **kwargs):
        kwargs['partial'] = True
        return self.update(request, *args, **kwargs)

    def perform_update(self, serializer):
        user = self.request.user
        try:
            with transaction.atomic():
                article = serializer.save(user=user)
                # 自动审核：检测是否包含违规词

                has_sensitive, _ = check_sensitive_words(article.title + " " + article.content)
                # 管理员发布的文章默认通过审核，非管理员发布的文章如果包含违规词则需要审核
                if user.is_staff or not has_sensitive:
                    article.is_audit = True
                else:
                    article.is_audit = False
                # 如果设置了定时发布，暂时不显示文章
                if article.is_scheduled and article.scheduled_publish_time:
                    article.is_show = False
                
                article.save(update_fields=["is_audit", "is_show"])
                
                # 处理@提及通知
                mentioned_users = serializer.validated_data.get('mentioned_users', [])
                
                # 从文章内容中提取@nickname

                content = article.content
                # 匹配@用户昵称，格式为@nickname
                mentions = re.findall(r'@([\w\u4e00-\u9fa5]+)', content)
                
                # 去重
                unique_mentions = set(mentions)
                
                # 查找对应的用户

                for nickname in unique_mentions:
                    try:
                        mentioned_user = User.objects.filter(nickname=nickname, is_active=True, is_staff=False).first()
                        if mentioned_user and mentioned_user.id != user.id:  # 不通知自己

                            send_mention_notification.delay(article.id, user.id, mentioned_user.id)
                    except Exception as e:
                        logger.error(f"处理@提及通知失败 | 错误: {str(e)}", exc_info=True)
                
                # 处理传统的mentioned_users数组
                if mentioned_users:

                    for mentioned_user_id in mentioned_users:
                        if mentioned_user_id != user.id:  # 不通知自己
                            send_mention_notification.delay(article.id, user.id, mentioned_user_id)
        except Exception as e:
            logger.error(f"文章更新失败 | 用户ID: {user.id} | 错误: {str(e)}", exc_info=True)
            raise

    def destroy(self, request, *args, **kwargs):
        article = self.get_object()
        if not (request.user == article.user or request.user.is_staff):
            raise PermissionDenied("仅文章作者或管理员可删除该文章")
        try:
            with transaction.atomic():
                # 清理文章相关图片（根据需求，不删除文章封面和内容图片）
                
                # 执行软删除
                article.is_delete = True
                article.save(update_fields=["is_delete", "updated_at"])
            self._clear_article_caches(article.id)
            return Response({
                "code": 200,
                "msg": "文章删除成功（软删除）",
                "data": {"article_id": article.id, "is_delete": True}
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({
                "code": 500,
                "msg": "文章删除失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def list(self, request, *args, **kwargs):
        user_ident = request.user.id if request.user.is_authenticated else 'anon'
        cache_key = f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}list:{request.GET.urlencode()}:{user_ident}"
        cached_data = cache.get(cache_key)
        if cached_data:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        try:
            queryset = self.get_queryset()
            # 先按置顶排序，然后让 DRF 的 OrderingFilter 处理其他排序
            queryset = queryset.order_by('-is_top', '-top_time')
            queryset = self.filter_queryset(queryset)
        except ValidationError:
            empty_data = {"count": 0, "next": None, "previous": None, "results": []}
            cache.set(cache_key, empty_data, CACHE_CONFIG["ARTICLE_LIST_TTL"])
            return Response({
                "code": 200,
                "msg": "无效过滤参数",
                "data": empty_data
            })
        except Exception as e:
            return Response({
                "code": 500,
                "msg": "获取文章列表失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            paginated_data = self.get_paginated_response(serializer.data).data
            cache.set(cache_key, paginated_data, CACHE_CONFIG["ARTICLE_LIST_TTL"])
            return Response({
                "code": 200,
                "msg": "success",
                "data": paginated_data
            })
        serializer = self.get_serializer(queryset, many=True)
        fallback_data = {"count": queryset.count(), "results": serializer.data}
        cache.set(cache_key, fallback_data, CACHE_CONFIG["ARTICLE_LIST_TTL"])
        return Response({
            "code": 200,
            "msg": "success",
            "data": fallback_data
        })

    def retrieve(self, request, *args, **kwargs):
        pk = kwargs.get("pk")
        user = request.user

        # 构建查询条件：只过滤未删除的文章，不强制 is_show=True
        query_kwargs = {
            'id': pk,
            'is_delete': False
        }

        # 非作者/管理员只能查看已审核和已发布的文章
        is_author_or_admin = user.is_authenticated and (
            user.is_staff or Article.objects.filter(id=pk, user=user, is_delete=False).exists()
        )
        if not is_author_or_admin:
            query_kwargs['is_audit'] = True
            query_kwargs['status'] = 'published'
            query_kwargs['is_show'] = True
        else:
            # 作者或管理员可以查看任何状态的文章
            pass

        try:
            # 直接从数据库查询，绕过 get_queryset 的过滤
            article = Article.objects.get(**query_kwargs)
        except Article.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "文章不存在或已下架",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)

        # 检查私密文章的访问权限
        password_verified = False
        if article.is_private:
            # 作者和管理员不需要密码
            if not is_author_or_admin:
                # 其他用户需要验证密码
                password = request.query_params.get('password') or request.data.get('password')
                if not password:
                    return Response({
                        "code": 403,
                        "msg": "该文章需要密码访问",
                        "data": {"need_password": True}
                    }, status=status.HTTP_403_FORBIDDEN)
                # 使用加密密码验证（兼容旧数据：明文密码）
                # 优先使用 check_password 验证加密密码，如果失败再比对明文密码
                password_valid = article.check_password(password)
                if not password_valid and article.password == password:
                    # 明文密码匹配，自动升级为加密密码
                    password_valid = True
                    article.set_password(password)
                    article.save(update_fields=['password'])
                
                if not password_valid:
                    return Response({
                        "code": 403,
                        "msg": "密码错误",
                        "data": {"need_password": True}
                    }, status=status.HTTP_403_FORBIDDEN)
                password_verified = True

        # 生成包含用户身份和密码验证状态的缓存键
        user_ident = user.id if user.is_authenticated else 'anon'
        cache_key = f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}detail:{pk}:{user_ident}:{password_verified}"
        # ===================== 【缓存读取】你要的 detail 缓存 =====================
        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        # ======================================================================

        user = request.user
        need_update = False
        
        # 获取用户代理和真实客户端IP地址（支持Nginx代理）
        user_agent = request.META.get("HTTP_USER_AGENT", "")

        ip = get_client_ip(request)
        
        # 解析设备类型和地区
        device_type = get_device_type(user_agent)
        region = get_region_from_ip(ip)

        if user.is_authenticated:
            if not ArticleViewRecord.objects.filter(user=user, article=article).exists():
                ArticleViewRecord.objects.create(
                    user=user, 
                    article=article,
                    user_agent=user_agent,
                    ip_addr=ip,
                    device_type=device_type,
                    region=region
                )
                need_update = True
        else:
            if ip and not ArticleViewRecord.objects.filter(ip_addr=ip, article=article).exists():
                ArticleViewRecord.objects.create(
                    ip_addr=ip, 
                    article=article,
                    user_agent=user_agent,
                    device_type=device_type,
                    region=region
                )
                need_update = True

        if need_update:
            increase_article_view_count_async.delay(article.id)

        serializer = self.get_serializer(article, context={"request": request})

        # ===================== 【缓存写入】 =====================
        cache.set(cache_key, serializer.data, CACHE_CONFIG["ARTICLE_DETAIL_TTL"])
        # =========================================================

        return Response({
            "code": 200,
            "msg": "success",
            "data": serializer.data
        })

    @action(["GET"], detail=False)
    def my_articles(self, request):
        if not request.user.is_authenticated:
            return Response({"code": 401, "msg": "请登录", "data": None})

        # ===================== 缓存逻辑 =====================
        user_id = request.user.id
        cache_key = f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}my_articles:{user_id}"

        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        # ====================================================

        queryset = Article.objects.filter(
            user=request.user,
            is_delete=False,
            status='published'
        ).select_related("user", "category")

        page = self.paginate_queryset(queryset)
        if page:
            serializer = self.get_serializer(page, many=True)
            response = self.get_paginated_response(serializer.data)

            # ✅ 修复这里：直接缓存整个结果
            cache.set(cache_key, response.data, CACHE_CONFIG["ARTICLE_LIST_TTL"])
            return response

        serializer = self.get_serializer(queryset, many=True)
        data = {
            "count": queryset.count(),
            "results": serializer.data
        }

        cache.set(cache_key, data, CACHE_CONFIG["ARTICLE_LIST_TTL"])

        return Response({
            "code": 200,
            "msg": "success",
            "data": data
        })

    @action(["GET"], detail=False)
    def my_drafts(self, request):
        if not request.user.is_authenticated:
            return Response({"code": 401, "msg": "请登录", "data": None})

        # ===================== 缓存逻辑 =====================
        user_id = request.user.id
        cache_key = f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}my_drafts:{user_id}"

        cached_data = cache.get(cache_key)
        if cached_data is not None:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        # ====================================================

        queryset = Article.objects.filter(
            user=request.user,
            is_delete=False,
            status='draft'
        ).select_related("user", "category")

        page = self.paginate_queryset(queryset)
        if page:
            serializer = self.get_serializer(page, many=True)
            response = self.get_paginated_response(serializer.data)

            # ✅ 修复这里：直接缓存整个结果
            cache.set(cache_key, response.data, CACHE_CONFIG["ARTICLE_LIST_TTL"])
            return response

        serializer = self.get_serializer(queryset, many=True)
        data = {
            "count": queryset.count(),
            "results": serializer.data
        }

        cache.set(cache_key, data, CACHE_CONFIG["ARTICLE_LIST_TTL"])

        return Response({
            "code": 200,
            "msg": "success",
            "data": data
        })

    @action(["POST"], detail=True)
    def like(self, request, pk=None):
        if not request.user.is_authenticated:
            return Response({
                "code": 401,
                "msg": "请先登录后再点赞",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        user = request.user
        try:
            article = self.get_object()
        except Http404:
            return Response({
                "code": 404,
                "msg": "文章不存在或已下架",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        if ArticleLike.objects.filter(user=user, article=article).exists():
            return Response({
                "code": 400,
                "msg": "你已经给这篇文章点过赞啦",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                ArticleLike.objects.create(user=user, article=article)
                increase_article_like_count_async.delay(article.id)
                # 发送点赞通知
                liker_name = user.nickname or user.username
                content_type = ContentType.objects.get_for_model(Article)
                send_like_notification.delay(content_type.id, article.id, user.id, liker_name)
            self._clear_article_caches(article.id)
            return Response({
                "code": 200,
                "msg": "点赞成功",
                "data": {"like_count": article.like_count}
            }, status=status.HTTP_200_OK)
        except IntegrityError:
            return Response({
                "code": 400,
                "msg": "你已经给这篇文章点过赞啦",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        except Exception:
            return Response({
                "code": 500,
                "msg": "点赞失败，请稍后重试",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(["POST"], detail=True)
    def unlike(self, request, pk=None):
        if not request.user.is_authenticated:
            return Response({
                "code": 401,
                "msg": "请先登录后再操作",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        user = request.user
        try:
            article = self.get_object()
        except Http404:
            return Response({
                "code": 404,
                "msg": "文章不存在或已下架",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        like_record = ArticleLike.objects.filter(user=user, article=article).first()
        if not like_record:
            return Response({
                "code": 400,
                "msg": "你还没给这篇文章点过赞",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            like_record.delete()
            decrease_article_like_count_async.delay(article.id)
        self._clear_article_caches(article.id)
        return Response({
            "code": 200,
            "msg": "取消点赞成功",
            "data": {"like_count": article.like_count}
        }, status=status.HTTP_200_OK)

    @action(["POST"], detail=True)
    def collect(self, request, pk=None):
        if not request.user.is_authenticated:
            return Response({
                "code": 401,
                "msg": "请先登录后再收藏",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        user = request.user
        try:
            article = self.get_object()
        except Http404:
            return Response({
                "code": 404,
                "msg": "文章不存在或已下架",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        if ArticleCollection.objects.filter(user=user, article=article).exists():
            return Response({
                "code": 400,
                "msg": "你已经收藏过这篇文章啦",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            ArticleCollection.objects.create(user=user, article=article)
            increase_article_collect_count_async.delay(article.id)
        self._clear_article_caches(article.id)
        return Response({
            "code": 200,
            "msg": "收藏成功",
            "data": {"collect_count": article.collect_count}
        }, status=status.HTTP_200_OK)

    @action(["POST"], detail=True)
    def uncollect(self, request, pk=None):
        if not request.user.is_authenticated:
            return Response({
                "code": 401,
                "msg": "请先登录后再操作",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        user = request.user
        try:
            article = self.get_object()
        except Http404:
            return Response({
                "code": 404,
                "msg": "文章不存在或已下架",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        collect_record = ArticleCollection.objects.filter(user=user, article=article).first()
        if not collect_record:
            return Response({
                "code": 400,
                "msg": "你还没收藏这篇文章",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            collect_record.delete()
            decrease_article_collect_count_async.delay(article.id)
        self._clear_article_caches(article.id)
        return Response({
            "code": 200,
            "msg": "取消收藏成功",
            "data": {"collect_count": article.collect_count}
        }, status=status.HTTP_200_OK)

    @action(["GET"], detail=False)
    def hot(self, request):
        cache_key = f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}hot"
        lock_key = f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}hot:preheat:lock"
        hot_articles = cache.get(cache_key)
        if hot_articles is not None:
            return Response({
                "code": 200,
                "msg": "success",
                "data": hot_articles
            })
        if cache.add(lock_key, 1, timeout=CACHE_CONFIG["HOT_ARTICLE_LOCK_TTL"]):
            try:
                preheat_hot_articles.delay()
            except Exception:
                cache.delete(lock_key)
        qs = Article.objects.filter(is_show=True, is_delete=False, is_private=False) \
                 .select_related("user", "category") \
                 .order_by("-view_count", "-like_count", "-collect_count")[:10]
        hot_articles = self.get_serializer(qs, many=True).data
        cache.set(cache_key, hot_articles, CACHE_CONFIG["HOT_ARTICLE_TTL"])
        return Response({
            "code": 200,
            "msg": "success",
            "data": hot_articles
        })

    @action(["POST"], detail=True)
    def restore(self, request, pk=None):
        if not request.user.is_staff:
            return Response({
                "code": 403,
                "msg": "仅管理员可恢复文章",
                "data": None
            }, status=status.HTTP_403_FORBIDDEN)
        try:
            article = Article.all_objects.get(pk=pk)
        except Article.DoesNotExist:
            return Response({
                "code": 404,
                "msg": "文章不存在",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        if not article.is_delete:
            return Response({
                "code": 400,
                "msg": "该文章未被删除，无需恢复",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            article.is_delete = False
            article.save(update_fields=["is_delete", "updated_at"])
        self._clear_article_caches(article.id)
        return Response({
            "code": 200,
            "msg": "文章恢复成功",
            "data": {"article_id": article.id}
        }, status=status.HTTP_200_OK)

    @action(["GET"], detail=False)
    def collect_list(self, request):
        if not request.user.is_authenticated:
            return Response({
                "code": 401,
                "msg": "请先登录后再查看",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        user = request.user
        cache_key = f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}collect_list:{user.id}:{request.GET.urlencode()}"
        cached_data = cache.get(cache_key)
        if cached_data:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        article_qs = Article.objects.filter(
            collectors__user=user, is_delete=False, is_show=True
        ).select_related("user", "category").order_by("-collectors__created_at")
        page = self.paginate_queryset(article_qs)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            paginated_data = self.get_paginated_response(serializer.data).data
            cache.set(cache_key, paginated_data, CACHE_CONFIG["ARTICLE_LIST_TTL"])
            return Response({
                "code": 200,
                "msg": "success",
                "data": paginated_data
            })
        serializer = self.get_serializer(article_qs, many=True)
        fallback_data = {"count": article_qs.count(), "results": serializer.data}
        cache.set(cache_key, fallback_data, CACHE_CONFIG["ARTICLE_LIST_TTL"])
        return Response({
            "code": 200,
            "msg": "success",
            "data": fallback_data
        })

    @action(["GET"], detail=True)
    def check_collect(self, request, pk=None):
        if not request.user.is_authenticated:
            return Response({
                "code": 401,
                "msg": "请先登录",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        try:
            article = self.get_object()
        except Http404:
            return Response({
                "code": 404,
                "msg": "文章不存在",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        is_collected = ArticleCollection.objects.filter(
            user=request.user, article=article
        ).exists()
        return Response({
            "code": 200,
            "msg": "success",
            "data": {"is_collected": is_collected}
        }, status=status.HTTP_200_OK)

    @action(["GET"], detail=True)
    def check_like(self, request, pk=None):
        if not request.user.is_authenticated:
            return Response({
                "code": 401,
                "msg": "请先登录",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        try:
            article = self.get_object()
        except Http404:
            return Response({
                "code": 404,
                "msg": "文章不存在",
                "data": None
            }, status=status.HTTP_404_NOT_FOUND)
        is_liked = ArticleLike.objects.filter(
            user=request.user, article=article
        ).exists()
        return Response({
            "code": 200,
            "msg": "success",
            "data": {"is_liked": is_liked}
        }, status=status.HTTP_200_OK)

    @action(["GET"], detail=False)
    def search(self, request):
        keyword = request.GET.get("q", "").strip()
        if not keyword:
            return Response({
                "code": 200,
                "msg": "请输入搜索关键词",
                "data": []
            })
        
        # 使用 Haystack 搜索
        sqs = SearchQuerySet().filter(content=keyword).models(Article)
        
        # 转换为 ORM 查询集
        article_ids = []
        for result in sqs:
            if result.object:
                article_ids.append(result.object.id)
        
        # 基础过滤
        articles = Article.objects.filter(id__in=article_ids, is_show=True, is_delete=False).select_related("user", "category").order_by("-created_at")
        
        # 普通用户：不能看到私密文章；管理员可以看到所有文章
        user = request.user
        if not user.is_authenticated or (user.is_authenticated and not user.is_staff):
            articles = articles.filter(is_private=False)
        
        page = self.paginate_queryset(articles)
        if page:
            serializer = ArticleListSerializer(page, many=True)
            return Response({
                "code": 200,
                "msg": "success",
                "data": self.get_paginated_response(serializer.data).data
            })
        serializer = ArticleListSerializer(articles, many=True)
        return Response({
            "code": 200,
            "msg": "success",
            "data": {
                "count": articles.count(),
                "results": serializer.data
            }
        })

    @action(["GET"], detail=False)
    def archive(self, request):
        """按时间归档文章"""
        # 缓存键（区分用户身份，避免缓存污染）
        user_ident = request.user.id if request.user.is_authenticated else 'anon'
        cache_key = f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}archive:{user_ident}"
        cached_data = cache.get(cache_key)
        if cached_data:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        
        # 🔴 核心修复：严格过滤权限，区分用户
        user = request.user
        # 基础过滤：未删除、已审核、已发布
        queryset = Article.objects.filter(
            is_delete=False,
            is_audit=True,
            is_show=True,
            status='published'
        )

        # 非管理员/非作者：只能看公开文章
        if not user.is_authenticated or not user.is_staff:
            queryset = queryset.filter(
                is_private=False
            )
        # 管理员：可以看所有已发布文章（包括私密）
        elif user.is_staff:
            pass
        # 普通登录用户（作者）：只能看自己的私密文章 + 公开文章
        else:
            queryset = queryset.filter(
                Q(is_private=False) | Q(user=user)
            )

        # 按创建时间倒序
        articles = queryset.order_by("-created_at")
        
        # 按年份和月份分组
        archive_data = {}
        for article in articles:
            year = article.created_at.year
            month = article.created_at.month
            
            if year not in archive_data:
                archive_data[year] = {}
            
            if month not in archive_data[year]:
                archive_data[year][month] = {
                    "count": 0,
                    "articles": []
                }
            
            archive_data[year][month]["count"] += 1
            archive_data[year][month]["articles"].append({
                "id": article.id,
                "title": article.title,
                "created_at": article.created_at.strftime("%Y-%m-%d"),
                "view_count": article.view_count,
                "like_count": article.like_count
            })
        
        # 转换为前端需要的格式
        result = []
        for year in sorted(archive_data.keys(), reverse=True):
            year_data = {
                "year": year,
                "months": []
            }
            for month in sorted(archive_data[year].keys(), reverse=True):
                month_data = {
                    "month": month,
                    "count": archive_data[year][month]["count"],
                    "articles": archive_data[year][month]["articles"]
                }
                year_data["months"].append(month_data)
            result.append(year_data)
        
        # 缓存结果（区分用户）
        cache.set(cache_key, result, CACHE_CONFIG["ARTICLE_LIST_TTL"])
        
        return Response({
            "code": 200,
            "msg": "success",
            "data": result
        })

    @action(["GET"], detail=False)
    def archive_by_date(self, request):
        """按指定年月获取文章列表"""
        year = request.GET.get("year")
        month = request.GET.get("month")
        
        if not year or not month:
            return Response({
                "code": 400,
                "msg": "请提供年份和月份",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            year = int(year)
            month = int(month)
        except ValueError:
            return Response({
                "code": 400,
                "msg": "年份和月份必须是数字",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 缓存键（区分用户身份）
        user_ident = request.user.id if request.user.is_authenticated else 'anon'
        cache_key = f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}archive:{year}:{month}:{user_ident}"
        cached_data = cache.get(cache_key)
        if cached_data:
            return Response({
                "code": 200,
                "msg": "success",
                "data": cached_data
            })
        
        # 🔴 核心修复：严格过滤权限，区分用户
        user = request.user
        # 基础过滤：未删除、已审核、已发布、指定年月
        queryset = Article.objects.filter(
            is_delete=False,
            is_audit=True,
            is_show=True,
            status='published',
            created_at__year=year,
            created_at__month=month
        )

        # 非管理员/非作者：只能看公开文章
        if not user.is_authenticated or not user.is_staff:
            queryset = queryset.filter(
                is_private=False
            )
        # 管理员：可以看所有已发布文章（包括私密）
        elif user.is_staff:
            pass
        # 普通登录用户（作者）：只能看自己的私密文章 + 公开文章
        else:
            queryset = queryset.filter(
                Q(is_show=True, is_private=False) | Q(user=user)
            )

        # 按创建时间倒序
        articles = queryset.order_by("-created_at").select_related("user", "category")
        
        page = self.paginate_queryset(articles)
        if page:
            serializer = ArticleListSerializer(page, many=True)
            paginated_data = self.get_paginated_response(serializer.data).data
            cache.set(cache_key, paginated_data, CACHE_CONFIG["ARTICLE_LIST_TTL"])
            return Response({
                "code": 200,
                "msg": "success",
                "data": paginated_data
            })
        
        serializer = ArticleListSerializer(articles, many=True)
        fallback_data = {"count": articles.count(), "results": serializer.data}
        cache.set(cache_key, fallback_data, CACHE_CONFIG["ARTICLE_LIST_TTL"])
        
        return Response({
            "code": 200,
            "msg": "success",
            "data": fallback_data
        })

    @action(methods=['post'], detail=False)
    def upload_cover(self, request):
        """上传文章封面图"""
        file = request.FILES.get('file')
        if not file:
            return Response({
                "code": 400,
                "msg": "请选择文件",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 验证文件类型
        if not file.content_type.startswith('image/'):
            return Response({
                "code": 400,
                "msg": "只能上传图片文件",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 生成唯一文件名（避免中文和空格问题）
        # 提取文件扩展名
        ext = os.path.splitext(file.name)[1].lower()
        # 生成安全的文件名：UUID + 时间戳 + 扩展名
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        filename = f"{uuid.uuid4().hex}_{timestamp}{ext}"
        
        # 保存文件
        try:
            # 创建Image模型记录

            
            # 构建序列化器数据
            serializer_data = {
                'image': file,
                'name': file.name,
                'category': 'cover'
            }
            
            # 创建序列化器实例
            serializer = ImageSerializer(data=serializer_data, context={'request': request})
            if serializer.is_valid():
                image = serializer.save()
                # 返回本地地址URL
                file_url = f"/media/{image.image.name}"
                
                return Response({
                    "code": 200,
                    "msg": "上传成功",
                    "data": {"url": file_url, "image_id": image.id}
                }, status=status.HTTP_200_OK)
            else:
                return Response({
                    "code": 400,
                    "msg": "图片上传失败",
                    "data": serializer.errors
                }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"上传封面图失败: {str(e)}")
            return Response({
                "code": 500,
                "msg": "上传失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(methods=['post'], detail=False)
    def upload_content_image(self, request):
        """上传文章内容图片"""
        file = request.FILES.get('file')
        if not file:
            return Response({
                "code": 400,
                "msg": "请选择文件",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 验证文件类型
        if not file.content_type.startswith('image/'):
            return Response({
                "code": 400,
                "msg": "只能上传图片文件",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 生成唯一文件名（避免中文和空格问题）
        # 提取文件扩展名
        ext = os.path.splitext(file.name)[1].lower()
        # 生成安全的文件名：UUID + 时间戳 + 扩展名
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        filename = f"{uuid.uuid4().hex}_{timestamp}{ext}"
        
        # 保存文件
        try:
            # 创建Image模型记录

            
            # 构建序列化器数据
            serializer_data = {
                'image': file,
                'name': file.name,
                'category': 'content'
            }
            
            # 创建序列化器实例
            serializer = ImageSerializer(data=serializer_data, context={'request': request})
            if serializer.is_valid():
                image = serializer.save()
                # 返回本地地址URL
                file_url = f"/media/{image.image.name}"
                
                return Response({
                    "code": 200,
                    "msg": "上传成功",
                    "data": {"url": file_url, "image_id": image.id}
                }, status=status.HTTP_200_OK)
            else:
                return Response({
                    "code": 400,
                    "msg": "图片上传失败",
                    "data": serializer.errors
                }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"上传内容图片失败: {str(e)}")
            return Response({
                "code": 500,
                "msg": "上传失败",
                "data": None
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(methods=['post'], detail=False, permission_classes=[permissions.IsAuthenticated])
    def delete_image(self, request):
        """删除未使用的图片"""
        image_urls = request.data.get('image_urls', [])
        if not image_urls or not isinstance(image_urls, list):
            return Response({
                "code": 400,
                "msg": "请提供要删除的图片URL列表",
                "data": None
            }, status=status.HTTP_400_BAD_REQUEST)
        
        deleted_count = 0
        errors = []
        
        for image_url in image_urls:
            try:
                # 从URL中提取文件路径
                if image_url.startswith('http'):
                    # 处理完整URL

                    parsed_url = urllib.parse.urlparse(image_url)
                    file_path = parsed_url.path.lstrip('/')
                else:
                    # 处理相对路径
                    file_path = image_url.lstrip('/')
                
                # 验证路径安全性，防止路径遍历攻击
                if '..' in file_path or not (file_path.startswith('media/images/') or file_path.startswith('media/article_covers/')):
                    errors.append(f"无效的图片路径: {image_url}")
                    continue
                
                # 检查文件是否存在
                if default_storage.exists(file_path):
                    # 删除文件
                    default_storage.delete(file_path)
                    deleted_count += 1
                    logger.info(f"删除图片文件成功: {file_path}")
                else:
                    errors.append(f"图片文件不存在: {image_url}")
                    logger.warning(f"尝试删除不存在的图片文件: {file_path}")
                
                # 删除对应的 Image 模型记录
                try:
                    # 从文件路径中提取图片名称
                    image_name = os.path.basename(file_path)
                    # 查找并删除对应的 Image 记录
                    image = Image.objects.filter(image__icontains=image_name).first()
                    if image:
                        image.delete()
                        logger.info(f"删除图片记录成功: {image.id}")
                except Exception as e:
                    logger.error(f"删除图片记录失败: {str(e)}")
                    
            except Exception as e:
                errors.append(f"删除图片失败 {image_url}: {str(e)}")
                logger.error(f"删除图片失败 {image_url}: {str(e)}")
        
        return Response({
            "code": 200,
            "msg": f"成功删除 {deleted_count} 张图片",
            "data": {
                "deleted_count": deleted_count,
                "errors": errors
            }
        }, status=status.HTTP_200_OK)

    def handle_exception(self, exc):
        if isinstance(exc, Throttled):
            return Response({
                "code": 429,
                "msg": f"请求过于频繁，请{exc.wait}秒后再试",
                "data": None
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)
        elif isinstance(exc, PermissionDenied):
            msg = exc.detail.get("msg", str(exc.detail)) if isinstance(exc.detail, dict) else str(exc.detail)
            return Response({
                "code": 403,
                "msg": msg,
                "data": None
            }, status=status.HTTP_403_FORBIDDEN)
        elif isinstance(exc, NotAuthenticated):
            return Response({
                "code": 401,
                "msg": "请先登录后再操作",
                "data": None
            }, status=status.HTTP_401_UNAUTHORIZED)
        elif isinstance(exc, ValidationError):
            return Response({
                "code": 400,
                "msg": "参数校验失败",
                "data": exc.detail
            }, status=status.HTTP_400_BAD_REQUEST)
        return super().handle_exception(exc)

    def _clear_article_caches(self, article_id: int) -> None:
        # 清理所有可能的文章详情缓存（包括不同用户的缓存）
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}detail:{article_id}:*")
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}list:*")
        cache.delete(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}hot")
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}collect_list:*")
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}my_articles:*")
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}my_drafts:*")
        cache.delete_pattern(f"{CACHE_CONFIG['ARTICLE_CACHE_PREFIX']}stats:*")
        logger.debug(f"文章缓存清理完成 article_id={article_id}")

