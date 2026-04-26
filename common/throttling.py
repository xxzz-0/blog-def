from rest_framework.throttling import SimpleRateThrottle, AnonRateThrottle, UserRateThrottle

# ------------------------------
# 全局基础限流（可选，给所有接口兜底）
# ------------------------------
class BaseAnonThrottle(AnonRateThrottle):
    """匿名用户基础限流（所有接口默认）"""
    scope = "anon"

class BaseUserThrottle(UserRateThrottle):
    """认证用户基础限流（所有接口默认）"""
    scope = "user"

# ------------------------------
# 业务场景限流（用户模块）
# ------------------------------
# 1. 注册接口限流（严格）
class RegisterRateThrottle(SimpleRateThrottle):
    scope = 'register'  # 对应settings里的'register'速率配置
    def get_cache_key(self, request, view):
        """按IP限流（防同一IP批量注册）"""
        return self.cache_format % {
            'scope': self.scope,
            'ident': self.get_ident(request)  # 获取用户IP（含代理IP处理）
        }

# 2. 登录接口限流（中等严格）
class LoginRateThrottle(SimpleRateThrottle):
    scope = 'login'  # 对应settings里的'login'速率配置
    def get_cache_key(self, request, view):
        """按手机号+IP组合限流（防针对单个手机号暴力破解）"""
        phone = request.data.get('phone', '').strip()  # 去空格，避免空字符串干扰
        return self.cache_format % {
            'scope': self.scope,
            'ident': f"{phone}_{self.get_ident(request)}"
        }

# 3. 敏感操作限流（修改密码/注销账号）
class SensitiveOperationThrottle(SimpleRateThrottle):
    scope = 'sensitive_operation'  # 对应settings里的'sensitive_operation'配置
    def get_cache_key(self, request, view):
        """已登录用户按ID限流，未登录按IP限流（防敏感操作被刷）"""
        if request.user and request.user.is_authenticated:
            # 已登录：用户ID（唯一标识）
            ident = str(request.user.id)
        else:
            # 未登录：IP（兜底）
            ident = self.get_ident(request)
        return self.cache_format % {
            'scope': self.scope,
            'ident': ident
        }

# 4. 宽松限流（非敏感高频接口，如获取个人信息）
class RelaxedRateThrottle(SimpleRateThrottle):
    scope = 'relaxed'  # 对应settings里的'relaxed'配置
    def get_cache_key(self, request, view):
        """按IP/用户ID限流（宽松限制）"""
        if request.user and request.user.is_authenticated:
            ident = str(request.user.id)
        else:
            ident = self.get_ident(request)
        return self.cache_format % {
            'scope': self.scope,
            'ident': ident
        }

# ------------------------------
# 业务场景限流（文章模块）
# ------------------------------
class ArticleLikeCollectThrottle(SimpleRateThrottle):
    """文章点赞/收藏限流：单用户+单文章（防刷赞）"""
    scope = 'article_like_collect'
    def get_cache_key(self, request, view):
        # 从URL参数获取文章ID
        article_id = view.kwargs.get('pk') or request.data.get('article_id', '')
        if request.user and request.user.is_authenticated:
            # 已登录：用户ID + 文章ID（精准限流）
            ident = f"{request.user.id}_{article_id}"
        else:
            # 未登录：IP + 文章ID
            ident = f"{self.get_ident(request)}_{article_id}"
        return self.cache_format % {
            'scope': self.scope,
            'ident': ident
        }

class CategoryOperationThrottle(SimpleRateThrottle):
    """分类操作限流：仅管理员+按用户ID"""
    scope = 'category_operation'
    def get_cache_key(self, request, view):
        # 仅对管理员生效，按用户ID限流
        if request.user and request.user.is_authenticated and request.user.is_staff:
            ident = str(request.user.id)
        else:
            # 非管理员：直接返回空（不限流）
            return None
        return self.cache_format % {
            'scope': self.scope,
            'ident': ident
        }

# ------------------------------
# 业务场景限流（评论模块）
# ------------------------------
class CommentThrottle(SimpleRateThrottle):
    """评论基础限流：按IP/用户ID"""
    scope = 'comment'
    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            ident = str(request.user.id)
        else:
            ident = self.get_ident(request)
        return self.cache_format % {
            'scope': self.scope,
            'ident': ident
        }

class CommentCreateThrottle(SimpleRateThrottle):
    """评论创建限流：按用户ID+文章ID（防刷评论）"""
    scope = 'comment_create'
    def get_cache_key(self, request, view):
        article_id = request.data.get('article_id', '') or view.kwargs.get('article_id', '')
        if request.user and request.user.is_authenticated:
            ident = f"{request.user.id}_{article_id}"
        else:
            ident = f"{self.get_ident(request)}_{article_id}"
        return self.cache_format % {
            'scope': self.scope,
            'ident': ident
        }

class CommentLikeThrottle(SimpleRateThrottle):
    """评论点赞限流：按用户ID+评论ID"""
    scope = 'comment_like'
    def get_cache_key(self, request, view):
        comment_id = view.kwargs.get('uuid') or request.data.get('comment_id', '')
        if request.user and request.user.is_authenticated:
            ident = f"{request.user.id}_{comment_id}"
        else:
            ident = f"{self.get_ident(request)}_{comment_id}"
        return self.cache_format % {
            'scope': self.scope,
            'ident': ident
        }