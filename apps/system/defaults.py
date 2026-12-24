"""系统设置默认值。

用于数据库为空时向前端提供可用配置，也用于初始化迁移。
"""

DEFAULT_SETTINGS = {
    "site_name": "博客平台",
    "site_subtitle": "分享知识，连接世界",
    "site_description": "一个专注于技术分享与知识沉淀的博客平台",
    "copyright": "© 2026 博客平台",
    "contact_email": "contact@blog.com",
    "contact_phone": "13800138000",
    "allow_registration": "true",
    "email_verification_required": "false",
    "allow_comments": "true",
    "login_attempt_limit": "5",
    "login_captcha": "false",
    "session_timeout": "60",
    "max_image_size": "2",
    "allowed_image_types": "image/jpeg,image/png,image/gif,image/webp",
    "image_upload_path": "images/%Y/%m/%d/",
    "email_host": "smtp.qq.com",
    "email_port": "465",
    "email_use_ssl": "true",
    "email_host_user": "",
    "email_host_password": "",
    "default_from_email": "",
}

DEFAULT_DESCRIPTIONS = {
    "site_name": "网站名称",
    "site_subtitle": "网站副标题",
    "site_description": "网站描述",
    "copyright": "版权信息",
    "contact_email": "联系邮箱",
    "contact_phone": "联系电话",
    "allow_registration": "是否允许新用户注册",
    "email_verification_required": "是否强制邮箱验证",
    "allow_comments": "是否开启评论功能",
    "login_attempt_limit": "登录尝试限制",
    "login_captcha": "登录验证码",
    "session_timeout": "会话超时时间（分钟）",
    "max_image_size": "图片上传大小限制（MB）",
    "allowed_image_types": "允许的图片类型",
    "image_upload_path": "图片存储路径",
    "email_host": "SMTP 服务器地址",
    "email_port": "SMTP 端口",
    "email_use_ssl": "是否使用 SSL",
    "email_host_user": "发件人邮箱",
    "email_host_password": "邮箱密码/授权码",
    "default_from_email": "默认发件人邮箱",
}

PUBLIC_SETTING_KEYS = [
    "site_name",
    "site_subtitle",
    "site_description",
    "copyright",
    "contact_email",
    "contact_phone",
    "allow_registration",
    "email_verification_required",
    "allow_comments",
]
