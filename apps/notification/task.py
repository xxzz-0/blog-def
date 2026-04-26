import logging
from celery import shared_task
from .models import Notification
from django.contrib.contenttypes.models import ContentType
from apps.article.models import Article
from apps.user.models import User
from apps.comment.models import Comment
from django.core.mail import send_mail
from django.conf import settings

logger = logging.getLogger('apps.notification.tasks')


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def send_comment_notification(self, article_id, user_id, commenter_name):
    try:
        article = Article.objects.get(id=article_id)
        author = article.user
        
        if author.id != user_id:
            content = f"{commenter_name} 评论了你的文章《{article.title}》"
            
            # 创建通知记录
            Notification.objects.create(
                user=author,
                type='comment',
                content=content,
                content_type=ContentType.objects.get_for_model(Article),
                object_id=article_id
            )
            
            # 发送邮件通知
            if author.email:
                try:
                    send_mail(
                        subject='有人评论了你的文章',
                        message=content,
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[author.email],
                        fail_silently=False,
                    )
                    logger.info(f"评论邮件通知发送成功：文章 {article_id}，作者 {author.id}")
                except Exception as e:
                    logger.error(f"发送评论邮件通知失败：{str(e)}")
            
            logger.info(f"评论通知发送成功：文章 {article_id}，作者 {author.id}")
    except Exception as e:
        logger.error(f"发送评论通知失败：{str(e)}", exc_info=True)
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def send_reply_notification(self, comment_id, user_id, replier_name):
    try:
        comment = Comment.objects.get(id=comment_id)
        commenter = comment.user
        
        if commenter.id != user_id:
            content = f"{replier_name} 回复了你的评论"
            
            # 创建通知记录
            Notification.objects.create(
                user=commenter,
                type='reply',
                content=content,
                content_type=ContentType.objects.get_for_model(Comment),
                object_id=comment_id
            )
            
            # 发送邮件通知
            if commenter.email:
                try:
                    send_mail(
                        subject='有人回复了你的评论',
                        message=content,
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[commenter.email],
                        fail_silently=False,
                    )
                    logger.info(f"回复邮件通知发送成功：评论 {comment_id}，评论者 {commenter.id}")
                except Exception as e:
                    logger.error(f"发送回复邮件通知失败：{str(e)}")
            
            logger.info(f"回复通知发送成功：评论 {comment_id}，评论者 {commenter.id}")
    except Exception as e:
        logger.error(f"发送回复通知失败：{str(e)}", exc_info=True)
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def send_like_notification(self, content_type_id, object_id, user_id, liker_name):
    try:
        content_type = ContentType.objects.get(id=content_type_id)
        target_object = content_type.get_object_for_this_type(id=object_id)
        
        if hasattr(target_object, 'user'):
            target_user = target_object.user
            if target_user.id != user_id:
                if content_type.model == 'article':
                    content = f"{liker_name} 点赞了你的文章《{target_object.title}》"
                else:
                    content = f"{liker_name} 点赞了你的评论"
                
                # 创建通知记录
                Notification.objects.create(
                    user=target_user,
                    type='like',
                    content=content,
                    content_type=content_type,
                    object_id=object_id
                )
                
                # 发送邮件通知
                if target_user.email:
                    try:
                        send_mail(
                            subject='有人点赞了你的内容',
                            message=content,
                            from_email=settings.DEFAULT_FROM_EMAIL,
                            recipient_list=[target_user.email],
                            fail_silently=False,
                        )
                        logger.info(f"点赞邮件通知发送成功：{content_type.model} {object_id}，用户 {target_user.id}")
                    except Exception as e:
                        logger.error(f"发送点赞邮件通知失败：{str(e)}")
                
                logger.info(f"点赞通知发送成功：{content_type.model} {object_id}，用户 {target_user.id}")
    except Exception as e:
        logger.error(f"发送点赞通知失败：{str(e)}", exc_info=True)
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def send_audit_notification(self, object_id, user_id, status, reason=None):
    try:
        # 尝试获取评论对象
        try:
            comment = Comment.objects.get(id=object_id)
            author = comment.user
            
            if author.id == user_id:
                if status == 'approved':
                    content = f"你的评论已通过审核"
                else:
                    content = f"你的评论未通过审核"
                    if reason:
                        content += f"，原因：{reason}"
                
                # 创建通知记录
                Notification.objects.create(
                    user=author,
                    type='audit',
                    content=content,
                    content_type=ContentType.objects.get_for_model(Comment),
                    object_id=object_id
                )
                
                # 发送邮件通知
                if author.email:
                    try:
                        send_mail(
                            subject='评论审核结果通知',
                            message=content,
                            from_email=settings.DEFAULT_FROM_EMAIL,
                            recipient_list=[author.email],
                            fail_silently=False,
                        )
                        logger.info(f"审核邮件通知发送成功：评论 {object_id}，状态 {status}")
                    except Exception as e:
                        logger.error(f"发送审核邮件通知失败：{str(e)}")
                
                logger.info(f"审核通知发送成功：评论 {object_id}，状态 {status}")
        except Comment.DoesNotExist:
            # 尝试获取文章对象
            try:
                article = Article.objects.get(id=object_id)
                author = article.user
                
                if author.id == user_id:
                    if status == 'approved':
                        content = f"你的文章《{article.title}》已通过审核"
                    else:
                        content = f"你的文章《{article.title}》未通过审核"
                        if reason:
                            content += f"，原因：{reason}"
                    
                    # 创建通知记录
                    Notification.objects.create(
                        user=author,
                        type='audit',
                        content=content,
                        content_type=ContentType.objects.get_for_model(Article),
                        object_id=object_id
                    )
                    
                    # 发送邮件通知
                    if author.email:
                        try:
                            send_mail(
                                subject='文章审核结果通知',
                                message=content,
                                from_email=settings.DEFAULT_FROM_EMAIL,
                                recipient_list=[author.email],
                                fail_silently=False,
                            )
                            logger.info(f"审核邮件通知发送成功：文章 {object_id}，状态 {status}")
                        except Exception as e:
                            logger.error(f"发送审核邮件通知失败：{str(e)}")
                    
                    logger.info(f"审核通知发送成功：文章 {object_id}，状态 {status}")
            except Article.DoesNotExist:
                logger.error(f"发送审核通知失败：对象 {object_id} 不存在")
    except Exception as e:
        logger.error(f"发送审核通知失败：{str(e)}", exc_info=True)
        self.retry(exc=e)


@shared_task(bind=True, max_retries=3, retry_backoff=2)
def send_mention_notification(self, content_type_id, object_id, user_id, mentioned_user_id):
    try:
        content_type = ContentType.objects.get(id=content_type_id)
        target_object = content_type.get_object_for_this_type(id=object_id)
        mentioned_user = User.objects.get(id=mentioned_user_id)
        mentioner = User.objects.get(id=user_id)
        
        if mentioned_user.id != user_id:
            if content_type.model == 'article':
                content = f"{mentioner.nickname or mentioner.phone} 在文章《{target_object.title}》中@了你"
            else:
                content = f"{mentioner.nickname or mentioner.phone} 在评论中@了你"
            
            # 创建通知记录
            Notification.objects.create(
                user=mentioned_user,
                type='mention',
                content=content,
                content_type=content_type,
                object_id=object_id
            )
            
            # 发送邮件通知（仅当邮箱已验证）
            if mentioned_user.email and mentioned_user.email_verified:
                try:
                    send_mail(
                        subject='有人在文章中@了你',
                        message=content,
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[mentioned_user.email],
                        fail_silently=False,
                    )
                    logger.info(f"@提及邮件通知发送成功：用户 {mentioned_user_id}")
                except Exception as e:
                    logger.error(f"发送@提及邮件通知失败：{str(e)}")
            
            logger.info(f"@提及通知发送成功：用户 {mentioned_user_id}")
    except Exception as e:
        logger.error(f"发送@提及通知失败：{str(e)}", exc_info=True)
        self.retry(exc=e)