from django.core.mail import send_mail
from django.conf import settings
import logging
import uuid
from django.utils import timezone
from .models import Notification
from apps.system.models import Setting
from apps.user.models import User

logger = logging.getLogger('apps.notification.services')


class EmailService:
    """邮件服务类"""
    
    @staticmethod
    def get_email_config():
        """获取邮件配置"""
        try:
            settings_obj = Setting.objects.filter(key__startswith='email_').all()
            config = {}
            for setting in settings_obj:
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
    
    @staticmethod
    def send_verification_email(user_id, verification_token):
        """发送验证邮件"""
        try:
            user = User.objects.get(id=user_id)
            subject = '邮箱验证'
            frontend_host = getattr(settings, 'FRONTEND_HOST', 'https://192.168.142.133')
            verification_url = f"{frontend_host}/profile/verify-email?token={verification_token}&user_id={user_id}"
            message = f'请点击以下链接验证您的邮箱：{verification_url}'
            from_email = EmailService.get_email_config()['default_from_email']
            recipient_list = [user.email]

            send_mail(subject, message, from_email, recipient_list)
            logger.info(f"验证邮件发送成功 | 用户ID: {user_id} | 邮箱: {user.email}")

            # 创建系统通知
            Notification.objects.create(
                user=user,
                type='email',
                content='您收到了一封邮箱验证邮件，请查收并完成验证',
                is_read=False
            )

            return True
        except Exception as e:
            logger.error(f"验证邮件发送失败 | 错误: {str(e)}")
            return False
    
    @staticmethod
    def send_password_reset_email(email, reset_url):
        """发送密码重置邮件"""
        try:
            subject = '密码重置'
            message = f'请点击以下链接重置您的密码：{reset_url}'
            from_email = EmailService.get_email_config()['default_from_email']
            recipient_list = [email]
            
            send_mail(subject, message, from_email, recipient_list)
            logger.info(f"密码重置邮件发送成功 | 邮箱: {email}")
            return True
        except Exception as e:
            logger.error(f"密码重置邮件发送失败 | 邮箱: {email} | 错误: {str(e)}")
            return False
    
    @staticmethod
    def send_email_verification_task(user_id, verification_token):
        """发送邮箱验证邮件的异步任务"""
        return EmailService.send_verification_email(user_id, verification_token)
