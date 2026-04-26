import logging
import json
import os
import csv
from django.core.cache import cache
from django.core.mail import send_mail
from celery import shared_task
from django.conf import settings
from django.utils import timezone

from .models import User
from apps.article.models import Article
from apps.comment.models import Comment

# 初始化日志
logger = logging.getLogger('apps.user.tasks')


@shared_task
def clean_inactive_users():
    """
    清理非活跃用户（定时任务，每周日凌晨4点执行）
    - 仅清理超过1年未登录的非管理员/超级管理员用户
    :return: 清理的用户数量
    """
    try:
        # 仅保留：1年未登录的用户
        one_year_ago = timezone.now() - timezone.timedelta(days=365)
        inactive_users = User.objects.filter(
            is_active=True,
            last_login__lt=one_year_ago,
            is_staff=False,  # 排除管理员
            is_superuser=False  # 排除超级管理员
        )
        count = inactive_users.update(is_active=False)

        # 清理用户缓存
        for user_id in list(inactive_users.values_list("id", flat=True)):
            cache.delete(f"user_detail:{user_id}")

        logger.info(f"非活跃用户清理完成：1年未登录{count}人")
        return count
    except Exception as e:
        logger.error(f"非活跃用户清理失败：{str(e)}", exc_info=True)
        raise


@shared_task
def send_user_notification_async(user_id, title, content, notification_type):
    """
    异步发送用户通知（支持邮件/短信/站内信）
    :param user_id: 用户ID
    :param title: 通知标题
    :param content: 通知内容
    :param notification_type: 通知类型（email/sms/message）
    :return: 发送状态
    """
    # 1. 获取用户
    try:
        user = User.objects.get(id=user_id, is_active=True)
    except User.DoesNotExist:
        logger.error(f"用户{user_id}不存在，通知发送失败")
        return "failed: user not found"

    # 2. 根据类型发送通知
    try:
        if notification_type == "email" and user.email and user.email_verified:
            # 发送邮件示例
            send_mail(
                subject=title,
                message=content,
                from_email="3382972457@qq.com",
                recipient_list=[user.email],
                fail_silently=False,
            )
            logger.info(f"给用户{user_id}发送邮件通知成功：{title}")
            return "success: email sent"
        elif notification_type == "email" and user.email and not user.email_verified:
            logger.warning(f"用户{user_id}邮箱未验证，跳过邮件通知")
            return "failed: email not verified"

        elif notification_type == "sms" and user.phone:
            # 发送短信示例（需对接短信服务商）
            # import your_sms_sdk
            # your_sms_sdk.send_sms(user.phone, content)
            logger.info(f"给用户{user_id}发送短信通知成功：{title}")
            return "success: sms sent"

        elif notification_type == "message":
            # 保存站内信（假设有Notification模型）
            # from apps.notification.models import Notification
            # Notification.objects.create(
            #     user=user, title=title, content=content, is_read=False
            # )
            logger.info(f"给用户{user_id}发送站内信通知成功：{title}")
            return "success: message saved"

        else:
            logger.warning(f"用户{user_id}无有效联系方式，通知类型：{notification_type}")
            return "failed: no contact info"

    except Exception as e:
        logger.error(f"给用户{user_id}发送{notification_type}通知失败：{str(e)}", exc_info=True)
        return f"failed: {str(e)}"


@shared_task
def export_user_data_async(user_id):
    """
    异步导出用户数据（用于用户注销前的数据导出）
    :param user_id: 用户ID
    :return: 导出文件路径
    """
    try:

        # 1. 获取用户数据
        user = User.objects.get(id=user_id, is_active=True)
        user_data = {
            "id": user.id,
            "username": user.username,
            "phone": user.phone,
            "email": user.email,
            "created_at": user.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            "last_login": user.last_login.strftime("%Y-%m-%d %H:%M:%S") if user.last_login else "",
        }

        # 2. 获取用户文章数据
        articles = Article.objects.filter(user=user, is_delete=False).values(
            "id", "title", "created_at", "view_count", "like_count"
        )

        # 3. 获取用户评论数据
        comments = Comment.objects.filter(user=user, is_delete=False).values(
            "id", "content", "created_at", "like_count"
        )

        # 4. 生成导出文件
        export_dir = os.path.join(settings.MEDIA_ROOT, "exports", f"user_{user_id}")
        os.makedirs(export_dir, exist_ok=True)
        file_path = os.path.join(export_dir, f"user_data_{user_id}.csv")

        with open(file_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            # 写入用户基本信息
            writer.writerow(["用户ID", "用户名", "手机号", "邮箱", "注册时间", "最后登录时间"])
            writer.writerow([
                user_data["id"], user_data["username"], user_data["phone"],
                user_data["email"], user_data["created_at"], user_data["last_login"]
            ])

            # 写入文章数据
            writer.writerow([])
            writer.writerow(["文章ID", "标题", "创建时间", "浏览量", "点赞数"])
            for article in articles:
                writer.writerow([
                    article["id"], article["title"],
                    article["created_at"].strftime("%Y-%m-%d %H:%M:%S"),
                    article["view_count"], article["like_count"]
                ])

            # 写入评论数据
            writer.writerow([])
            writer.writerow(["评论ID", "内容", "创建时间", "点赞数"])
            for comment in comments:
                writer.writerow([
                    comment["id"], comment["content"],
                    comment["created_at"].strftime("%Y-%m-%d %H:%M:%S"),
                    comment["like_count"]
                ])

        logger.info(f"用户{user_id}数据导出成功，文件路径：{file_path}")
        return file_path

    except Exception as e:
        logger.error(f"用户{user_id}数据导出失败：{str(e)}", exc_info=True)
        raise


@shared_task
def send_sms_code(phone, code):
    """
    异步发送短信验证码
    :param phone: 手机号
    :param code: 验证码
    :return: 发送状态
    """
    # 记录任务开始执行
    logger.info(f"任务开始执行 | 手机号: {phone} | 验证码: {code}")
    
    # 将验证码写入文件，方便查看
    try:
        # 写入到项目根目录的 sms_code.log 文件
        with open('/var/www/blog-backend/sms_code.log', 'a', encoding='utf-8') as f:
            f.write(f"{phone} | {code} | {timezone.now()}\n")
    except Exception as e:
        # 如果写入失败，尝试写入到当前目录
        try:
            with open('sms_code.log', 'a', encoding='utf-8') as f:
                f.write(f"{phone} | {code} | {timezone.now()}\n")
        except Exception as e2:
            logger.error(f"写入验证码文件失败: {str(e2)}")
    
    # 直接返回成功，不做任何其他操作
    logger.info(f"任务执行完成 | 手机号: {phone} | 验证码: {code}")
    
    return "success: 任务已执行"


@shared_task
def send_email_verification_task(user_id, verification_token):
    """
    异步发送邮箱验证邮件
    :param user_id: 用户ID
    :param verification_token: 验证令牌
    :return: 发送状态
    """
    try:
        user = User.objects.get(id=user_id, is_active=True)
        if not user.email:
            logger.warning(f"用户{user_id}无邮箱地址，邮件发送失败")
            return "failed: no email"
        
        # 构建验证链接
        verification_url = f"http://localhost:5173/profile?token={verification_token}&user_id={user_id}"
        
        # 发送邮件
        subject = "邮箱验证 - 博客平台"
        message = f"尊敬的用户 {user.nickname}：\n\n请点击以下链接验证您的邮箱：\n{verification_url}\n\n链接有效期为24小时，过期后需要重新发送验证邮件。\n\n如果您没有进行此操作，请忽略此邮件。\n\n祝好！\n博客平台团队"
        from_email = "3382972457@qq.com"  # 与授权用户相同
        recipient_list = [user.email]
        
        send_mail(
            subject=subject,
            message=message,
            from_email=from_email,
            recipient_list=recipient_list,
            fail_silently=False,
        )
        
        logger.info(f"给用户{user_id}发送邮箱验证邮件成功")
        return "success: email sent"
        
    except User.DoesNotExist:
        logger.error(f"用户{user_id}不存在，邮件发送失败")
        return "failed: user not found"
    except Exception as e:
        logger.error(f"发送邮箱验证邮件失败：{str(e)}", exc_info=True)
        return f"failed: {str(e)}"


@shared_task
def send_mention_notification(article_id, author_id, mentioned_user_id):
    """
    异步发送@提及通知
    :param article_id: 文章ID
    :param author_id: 作者ID
    :param mentioned_user_id: 被提及的用户ID
    :return: 发送状态
    """
    try:
        # 获取文章和用户信息
        article = Article.objects.get(id=article_id, is_delete=False, is_audit=True)
        author = User.objects.get(id=author_id, is_active=True)
        mentioned_user = User.objects.get(id=mentioned_user_id, is_active=True)
        
        # 检查被提及用户的邮箱验证状态
        if not mentioned_user.email or not mentioned_user.email_verified:
            logger.warning(f"用户{mentioned_user_id}邮箱未验证，跳过邮件通知")
            return "failed: email not verified"
        
        # 构建文章链接
        article_url = f"http://localhost:5173/article/{article.id}"
        
        # 发送邮件
        subject = f"您被@{author.nickname}在文章中提及 - 博客平台"
        message = f"尊敬的用户 {mentioned_user.nickname}：\n\n{author.nickname} 在文章《{article.title}》中提及了您。\n\n文章链接：{article_url}\n\n如果您没有进行此操作，请忽略此邮件。\n\n祝好！\n博客平台团队"
        from_email = "3382972457@qq.com"  # 与授权用户相同
        recipient_list = [mentioned_user.email]
        
        send_mail(
            subject=subject,
            message=message,
            from_email=from_email,
            recipient_list=recipient_list,
            fail_silently=False,
        )
        
        logger.info(f"给用户{mentioned_user_id}发送@提及通知邮件成功")
        return "success: email sent"
        
    except Article.DoesNotExist:
        logger.error(f"文章{article_id}不存在，邮件发送失败")
        return "failed: article not found"
    except User.DoesNotExist:
        logger.error(f"用户不存在，邮件发送失败")
        return "failed: user not found"
    except Exception as e:
        logger.error(f"发送@提及通知邮件失败：{str(e)}", exc_info=True)
        return f"failed: {str(e)}"