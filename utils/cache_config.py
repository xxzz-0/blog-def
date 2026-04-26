# 缓存配置
def get_cache_config():
    """获取统一的缓存配置"""
    return {
        # 文章相关缓存配置
        "ARTICLE_DETAIL_TTL": 1800,  # 文章详情缓存30分钟
        "ARTICLE_LIST_TTL": 300,  # 文章列表缓存5分钟
        "HOT_ARTICLE_TTL": 3600,  # 热门文章缓存1小时
        "HOT_ARTICLE_LOCK_TTL": 5,  # 热门文章预热锁5秒
        
        # 用户相关缓存配置
        "USER_DETAIL_TTL": 3600,  # 用户信息缓存1小时
        "LOGIN_REQ_LOCK_TTL": 5,  # 登录请求锁5秒
        "LOGIN_STATUS_LOCK_TTL": 1800,  # 登录状态锁30分钟
        
        # 评论相关缓存配置
        "COMMENT_DETAIL_TTL": 300,  # 评论详情缓存5分钟
        "COMMENT_LIST_TTL": 300,  # 评论列表缓存5分钟
        "COMMENT_STATS_TTL": 300,  # 评论统计缓存5分钟
        "REPORT_LOCK_TTL": 86400,  # 举报锁24小时
        "LIKE_LOCK_TTL": 10,  # 点赞锁10秒
        
        # 缓存键前缀
        "ARTICLE_CACHE_PREFIX": "blog:article:",  # 文章缓存前缀
        "USER_CACHE_PREFIX": "user:",  # 用户缓存前缀
        "COMMENT_CACHE_PREFIX": "comment:",  # 评论缓存前缀
        "DASHBOARD_CACHE_PREFIX": "dashboard:",  # 仪表盘缓存前缀
        
        # 业务配置
        "MAX_ARTICLE_PER_USER": 10,  # 每位用户最多只能发布10篇文章
        "PASSWORD_MIN_LENGTH": 8,  # 密码最小长度
        "PASSWORD_REGEX": r'^(?=.*[a-zA-Z])(?=.*\d).+$'  # 密码复杂度：字母+数字
    }

# 全局缓存配置对象
CACHE_CONFIG = get_cache_config()
