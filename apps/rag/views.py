"""
apps/rag/views.py

RAG 问答 API：
- POST /api/rag/ask/                          —— 提交问题，返回 LLM 答案 + 检索来源（非流式）
- POST /api/rag/ask/stream/                   —— 流式问答（NDJSON 事件流）
- GET  /api/rag/sessions/                     —— 会话列表（侧边栏）
- POST /api/rag/sessions/                     —— 新建会话
- GET  /api/rag/sessions/{id}/messages/       —— 会话历史消息
- DELETE /api/rag/sessions/{id}/              —— 删除会话（级联删消息）

阶段3：动态会话管理
- 历史消息持久化在 MySQL（RagSession / RagMessage），仅存 user / assistant 两种角色
- ask/stream 按 session_id 从库里取历史并裁剪（滑动窗口），前端不再传 history
- 流式结束后把 assistant 完整答案落库
"""
import json
import logging

from django.shortcuts import get_object_or_404
from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from django.http import StreamingHttpResponse

from . import services
from .models import RagSession, RagMessage

logger = logging.getLogger('apps.rag')


class RagSessionViewSet(viewsets.ViewSet):
    """RAG 会话管理（按用户隔离，仅能操作自己的会话）"""

    permission_classes = [permissions.IsAuthenticated]

    def list(self, request):
        """会话列表（侧边栏），按更新时间倒序"""
        sessions = RagSession.objects.filter(user=request.user)[:50]
        return Response({
            "code": 200,
            "msg": "success",
            "data": [
                {
                    "id": s.id,
                    "title": s.title or "新对话",
                    "updated_at": s.updated_at.strftime("%m-%d %H:%M"),
                }
                for s in sessions
            ],
        })

    def create(self, request):
        """新建空会话（可先建会话再提问，也可直接提问自动建会话）"""
        session = RagSession.objects.create(user=request.user, title="")
        return Response({
            "code": 200,
            "msg": "success",
            "data": {"id": session.id, "title": "新对话"},
        })

    def destroy(self, request, pk=None):
        """删除会话（messages 级联删除）"""
        session = get_object_or_404(RagSession, pk=pk, user=request.user)
        session.delete()
        return Response({"code": 200, "msg": "success", "data": None})

    @action(detail=True, methods=['get'], url_path='messages')
    def messages(self, request, pk=None):
        """会话历史消息（进入会话时回显）"""
        session = get_object_or_404(RagSession, pk=pk, user=request.user)
        msgs = session.messages.all()
        return Response({
            "code": 200,
            "msg": "success",
            "data": [
                {
                    "id": m.id,
                    "role": m.role,
                    "content": m.content,
                }
                for m in msgs
            ],
        })


class RagViewSet(viewsets.ViewSet):
    """RAG 问答接口

    请求体示例（ask/stream 均支持）：
        {
            "question": "Promise.all 和 Promise.race 的区别？",
            "category_id": 1,         // 可选，按分类过滤检索范围
            "session_id": 12          // 可选，不传则自动创建新会话
        }
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'rag_ask'

    # ---------- 内部工具 ----------
    def _parse_category(self, request):
        category_id = request.data.get('category_id')
        if category_id in ('', None):
            return None
        try:
            return int(category_id)
        except (TypeError, ValueError):
            return None

    def _resolve_session(self, request, question):
        """取/建会话，并保存本轮 user 消息；返回 (session, history)

        history 在保存新消息之前读取（不含本轮提问，提问由 user_prompt 承担）。
        """
        session_id = request.data.get('session_id')
        session = None
        if session_id:
            try:
                session = RagSession.objects.get(id=session_id, user=request.user)
            except (RagSession.DoesNotExist, ValueError, TypeError):
                return None, None, Response(
                    {"code": 404, "msg": "会话不存在", "data": None},
                    status=status.HTTP_404_NOT_FOUND,
                )
        # 未传 session_id 时自动创建新会话
        if session is None:
            session = RagSession.objects.create(user=request.user, title="")

        # 先读历史（不含本轮提问）
        history = [
            {"role": m.role, "content": m.content}
            for m in session.messages.all()
        ]
        # 保存本轮 user 消息
        RagMessage.objects.create(session=session, role='user', content=question)
        # 首次提问设置会话标题
        if not session.title:
            session.title = question[:50]
            session.save(update_fields=['title'])

        return session, history, None

    # ---------- 非流式 ----------
    @action(detail=False, methods=['post'], url_path='ask')
    def ask(self, request):
        question = (request.data.get('question') or '').strip()
        if not question:
            return Response(
                {"code": 400, "msg": "问题不能为空", "data": None},
                status=status.HTTP_400_BAD_REQUEST,
            )

        category_id = self._parse_category(request)

        session, history, err = self._resolve_session(request, question)
        if err is not None:
            return err

        try:
            result = services.ask(
                question=question,
                history=history,
                category_id=category_id,
            )
            # 答案落库
            if result.get("answer"):
                RagMessage.objects.create(
                    session=session, role='assistant', content=result["answer"]
                )
                session.save(update_fields=['updated_at'])
            result["session_id"] = session.id
            return Response({"code": 200, "msg": "success", "data": result})
        except Exception as e:
            logger.error(f"[RAG] 问答失败: {e}", exc_info=True)
            return Response(
                {"code": 500, "msg": f"问答失败: {str(e)}", "data": None},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # ---------- 流式 ----------
    @action(detail=False, methods=['post'], url_path='ask/stream')
    def ask_stream(self, request):
        """流式问答接口（NDJSON：每行一个 JSON 事件）

        事件类型：
          - {"type":"meta","data":{"session_id":1,"title":"..."}}  会话信息（首事件）
          - {"type":"sources","data":[...]}  检索+重排后的来源片段
          - {"type":"token","data":"..."}    LLM 生成的每个 token
          - {"type":"error","data":"..."}    错误
          - {"type":"done","data":1234}      完成（耗时毫秒）
        """
        question = (request.data.get('question') or '').strip()
        if not question:
            return Response(
                {"code": 400, "msg": "问题不能为空", "data": None},
                status=status.HTTP_400_BAD_REQUEST,
            )

        category_id = self._parse_category(request)

        session, history, err = self._resolve_session(request, question)
        if err is not None:
            return err

        def event_stream():
            answer_parts = []
            try:
                # 首事件告知前端会话归属（新建会话时前端据此更新侧边栏）
                yield self._ndjson({
                    "type": "meta",
                    "data": {"session_id": session.id, "title": session.title or "新对话"},
                })
                for event in services.ask_stream(
                    question=question,
                    history=history,
                    category_id=category_id,
                ):
                    if event.get("type") == "token":
                        answer_parts.append(event.get("data") or "")
                    yield self._ndjson(event)
            finally:
                # 流结束（含异常）后把 assistant 答案落库
                content = "".join(answer_parts).strip()
                if content:
                    RagMessage.objects.create(
                        session=session, role='assistant', content=content
                    )
                    session.save(update_fields=['updated_at'])
                    logger.info(f"[RAG] 答案已落库: session={session.id}, 长度={len(content)}")

        response = StreamingHttpResponse(
            event_stream(),
            content_type="application/x-ndjson; charset=utf-8",
        )
        # 禁用代理/服务器缓冲，保证 token 实时到达前端
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response

    @staticmethod
    def _ndjson(event: dict) -> bytes:
        return (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
