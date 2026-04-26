# apps/comment/exceptions.py
"""评论模块自定义异常"""
from rest_framework.exceptions import APIException
from rest_framework import status

class CommentLevelExceeded(APIException):
    """评论层级超过限制"""
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "评论层级超过最大限制（最多3级）"
    default_code = "comment_level_exceeded"

class ArticleCommentClosed(APIException):
    """文章已关闭评论"""
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "该文章已关闭评论功能"
    default_code = "article_comment_closed"

class ParentCommentInvalid(APIException):
    """父评论无效"""
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "父评论已被删除/隐藏/未审核，无法回复"
    default_code = "parent_comment_invalid"

class DuplicateComment(APIException):
    """重复评论"""
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "单日对同一文章的相同评论仅可发布一次"
    default_code = "duplicate_comment"