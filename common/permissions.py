"""通用权限类 - 所有模块复用
优化点：
1. 补充视图级权限（has_permission），避免未登录用户访问写接口
2. 完善匿名访问控制，兼容ViewSet的action
3. 增加防御性编程，避免request.user为None的异常
4. 补充注释和类型提示，提升可维护性
5. 统一action放行逻辑，避免权限漏洞
"""
from rest_framework import permissions


class CommentPermission(permissions.BasePermission):
    """
    评论权限控制
    - 视图级：
      - 只读请求（GET/HEAD/OPTIONS）：允许匿名访问
      - 点赞/举报/取消点赞/回复（like/report/unlike/reply）：仅登录用户
      - 其他写请求（POST/PUT/PATCH/DELETE）：需登录
    - 对象级：
      - 只读：所有用户（含匿名）
      - 点赞/举报/回复：所有登录用户均可操作
      - 其他写操作（删除/修改）：仅评论作者或管理员
    """
    message = "你无权限操作该评论"

    def has_permission(self, request, view) -> bool:
        """视图级权限"""
        # 1. 点赞/举报/取消点赞/回复：仅登录用户（新增reply动作）
        public_actions = ["like", "report", "unlike", "reply"]
        if view.action in public_actions:
            return request.user and request.user.is_authenticated

        # 2. 只读请求：允许匿名访问
        if request.method in permissions.SAFE_METHODS:
            return True

        # 3. 其他写请求（创建/修改/删除评论）：需登录
        return request.user and request.user.is_authenticated

    def has_object_permission(self, request, view, obj) -> bool:
        """对象级权限"""
        # 1. 只读请求：允许所有用户
        if request.method in permissions.SAFE_METHODS:
            return True

        # 2. 点赞/举报/取消点赞/回复：所有登录用户均可操作（新增reply动作）
        if view.action in ["like", "report", "unlike", "reply"]:
            return True

        # 3. 其他写操作（删除/修改）：仅作者或管理员
        return obj.user == request.user or request.user.is_staff


class ArticlePermission(permissions.BasePermission):
    """
    文章权限控制
    - 视图级：创建文章需登录，只读请求允许匿名
    - 对象级：
      - 只读（GET/HEAD/OPTIONS）：所有人（包括匿名）
      - 点赞/收藏/取消收藏/取消点赞/检查收藏（like/unlike/collect/uncollect/check_collect）：仅登录用户（无需是作者）
      - 写操作（PUT/DELETE/PATCH/create/update/partial_update/destroy）：仅文章作者或管理员
    """
    message = "你无权限操作该文章"

    def has_permission(self, request, view) -> bool:
        """视图级权限"""
        # 热门文章接口：允许匿名访问
        if view.action == "hot":
            return True

        # 点赞/收藏/取消收藏/取消点赞/检查收藏：仅需登录
        public_actions = ["like", "unlike", "collect", "uncollect", "check_collect"]
        if view.action in public_actions:
            return request.user and request.user.is_authenticated

        # 只读请求（列表/详情）：允许匿名访问
        if request.method in permissions.SAFE_METHODS:
            return True

        # 写请求（创建/修改/删除）：需登录
        return request.user and request.user.is_authenticated

    def has_object_permission(self, request, view, obj) -> bool:
        """对象级权限"""
        # 只读请求（详情/列表）：匿名用户也能访问
        if request.method in permissions.SAFE_METHODS:
            return True

        # 点赞/收藏/取消收藏/取消点赞/检查收藏：仅需登录（已在has_permission校验），无需作者权限
        public_actions = ["like", "unlike", "collect", "uncollect", "check_collect"]
        if view.action in public_actions:
            return True

        # 需登录
        if not (request.user and request.user.is_authenticated):
            return False

        # 编辑操作：仅作者允许，管理员不能编辑
        if view.action in ["update", "partial_update"]:
            return obj.user == request.user

        # 删除操作：作者或管理员允许
        if view.action == "destroy":
            return obj.user == request.user or request.user.is_staff

        # 其他操作：仅作者允许
        return obj.user == request.user


class UserPermission(permissions.BasePermission):
    """
    用户权限控制
    - 视图级：注册/登录/刷新Token允许匿名，其他需登录
    - 对象级：仅本人或管理员可查看/修改/删除
    """
    message = "你无权限操作该用户信息"

    def has_permission(self, request, view) -> bool:
        """视图级权限：控制是否能访问整个视图"""
        # 注册接口允许匿名访问
        if view.action == "register":
            return True
        
        # 检查登录状态接口允许匿名访问
        if view.action == "check_login_status":
            return True
        
        # 短信验证码接口允许匿名访问
        if view.action == "send_sms_code":
            return True
        
        # 重置密码接口允许匿名访问
        if view.action == "reset_password":
            return True
        
        # 管理员可以访问所有用户管理接口
        if request.user and request.user.is_staff:
            return True
        
        # 普通用户只能访问自己的信息相关接口
        if view.action in ["me", "change_password", "logout", "deactivate_account", "update_profile"]:
            return request.user and request.user.is_authenticated
        
        # 其他接口需要登录
        return request.user and request.user.is_authenticated

    def has_object_permission(self, request, view, obj) -> bool:
        """对象级权限：控制是否能操作具体用户"""
        # 防御性编程
        if not (request.user and request.user.is_authenticated):
            return False

        # 超级管理员可以对所有用户进行任何操作
        if request.user.is_superuser:
            return True

        # 管理员可以对普通用户进行操作，但不能操作其他管理员
        if request.user.is_staff:
            # 管理员不能操作其他管理员
            if obj.is_staff:
                return False
            return True

        # 普通用户只能对自己进行操作
        return obj.id == request.user.id


class CategoryPermission(permissions.BasePermission):
    """
    分类权限控制：
    - 只读操作（GET/HEAD/OPTIONS）：所有人允许
    - 写操作（POST/PUT/DELETE/PATCH）：仅管理员（is_staff=True）允许
    """
    message = "仅管理员可操作分类"

    def has_permission(self, request, view):
        # 1. 只读请求：所有人可访问
        if request.method in permissions.SAFE_METHODS:
            return True

        # 2. 写请求：必须是登录的管理员（防御性编程，避免user为None）
        if not (request.user and request.user.is_authenticated):
            return False
        return request.user.is_staff

    def has_object_permission(self, request, view, obj):
        """对象级权限：控制单个分类的操作权限"""
        # 1. 只读请求：所有人允许
        if request.method in permissions.SAFE_METHODS:
            return True

        # 2. 写请求：仅管理员允许
        return request.user and request.user.is_authenticated and request.user.is_staff