from .models import Setting
import logging

logger = logging.getLogger('apps.system.services')


class EmailConfigService:
    """邮件配置服务"""
    
    @staticmethod
    def get_email_config():
        """获取邮件配置"""
        try:
            settings = Setting.objects.filter(key__startswith='email_').all()
            config = {}
            for setting in settings:
                config[setting.key] = setting.value
            
            # 返回配置，包含默认值
            return {
                'email_host': config.get('email_host', 'smtp.qq.com'),
                'email_port': int(config.get('email_port', '465')),
                'email_use_ssl': config.get('email_use_ssl', 'True').lower() == 'true',
                'email_host_user': config.get('email_host_user', '3382972457@qq.com'),
                'email_host_password': config.get('email_host_password', 'qaxzqfzgagkscibf'),
                'default_from_email': config.get('default_from_email', config.get('email_host_user', '3382972457@qq.com')),
                'email_verification_required': config.get('email_verification_required', 'False').lower() == 'true'
            }
        except Exception as e:
            logger.error(f"获取邮件配置失败: {str(e)}", exc_info=True)
            # 返回默认配置
            return {
                'email_host': 'smtp.qq.com',
                'email_port': 465,
                'email_use_ssl': True,
                'email_host_user': '3382972457@qq.com',
                'email_host_password': 'qaxzqfzgagkscibf',
                'default_from_email': '3382972457@qq.com',
                'email_verification_required': False
            }
    
    @staticmethod
    def is_email_verification_required():
        """检查是否需要邮箱验证"""
        try:
            setting = Setting.objects.get(key='email_verification_required')
            return setting.value.lower() == 'true'
        except Exception:
            return False
