"""
apps/rag/models.py

RAG 问答会话持久化（阶段3：动态会话管理）：
- RagSession：一个会话（对应侧边栏的一个对话条目）
- RagMessage：一条消息。仅持久化 user / assistant 两种角色，
  system 提示词由代码每次动态组装，不入库（避免模板变更造成历史污染）。
"""
from django.conf import settings
from django.db import models


class RagSession(models.Model):
    """RAG 问答会话"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='rag_sessions',
        verbose_name='所属用户',
    )
    # 会话标题：取第一句提问的前 50 字，侧边栏展示
    title = models.CharField('会话标题', max_length=100, blank=True, default='')
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        db_table = 'rag_session'
        verbose_name = 'RAG会话'
        verbose_name_plural = verbose_name
        ordering = ['-updated_at']

    def __str__(self):
        return f'[{self.id}] {self.title or "新对话"}'


class RagMessage(models.Model):
    """RAG 问答消息（仅 user / assistant）"""

    ROLE_CHOICES = [
        ('user', '用户'),
        ('assistant', '助手'),
    ]

    session = models.ForeignKey(
        RagSession,
        on_delete=models.CASCADE,
        related_name='messages',
        verbose_name='所属会话',
    )
    role = models.CharField('角色', max_length=16, choices=ROLE_CHOICES)
    content = models.TextField('消息内容')
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        db_table = 'rag_message'
        verbose_name = 'RAG消息'
        verbose_name_plural = verbose_name
        ordering = ['created_at']

    def __str__(self):
        return f'[{self.session_id}]{self.role}:{self.content[:20]}'
