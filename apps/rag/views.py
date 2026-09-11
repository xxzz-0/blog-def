"""
apps/rag/views.py

RAG 问答 API：
- POST /api/rag/ask/  —— 提交问题，返回 LLM 答案 + 检索来源
"""
import json
import logging
from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from django.http import StreamingHttpResponse

from . import services

logger = logging.getLogger('apps.rag')


class RagViewSet(viewsets.ViewSet):
    """RAG 问答接口

    请求体示例：
        {
            "question": "Promise.all 和 Promise.race 的区别？",
            "category_id": 1,         // 可选，按分类过滤检索范围
            "history": [              // 可选，多轮对话历史
                {"role": "user", "content": "什么是 Promise？"},
                {"role": "assistant", "content": "..."}
            ]
        }
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'rag_ask'

    @action(detail=False, methods=['post'], url_path='ask')
    def ask(self, request):
        question = (request.data.get('question') or '').strip()
        if not question:
            return Response(
                {"code": 400, "msg": "问题不能为空", "data": None},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 分类 ID（可选）
        category_id = request.data.get('category_id')
        if category_id in ('', None):
            category_id = None
        else:
            try:
                category_id = int(category_id)
            except (TypeError, ValueError):
                category_id = None

        # 对话历史（可选）
        history = request.data.get('history') or []
        if not isinstance(history, list):
            history = []

        try:
            result = services.ask(
                question=question,
                history=history,
                category_id=category_id,
            )
            return Response({
                "code": 200,
                "msg": "success",
                "data": result,
            })
        except Exception as e:
            logger.error(f"[RAG] 问答失败: {e}", exc_info=True)
            return Response(
                {"code": 500, "msg": f"问答失败: {str(e)}", "data": None},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @action(detail=False, methods=['post'], url_path='ask/stream')
    def ask_stream(self, request):
        """流式问答接口（NDJSON：每行一个 JSON 事件）

        事件类型：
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

        category_id = request.data.get('category_id')
        if category_id in ('', None):
            category_id = None
        else:
            try:
                category_id = int(category_id)
            except (TypeError, ValueError):
                category_id = None

        history = request.data.get('history') or []
        if not isinstance(history, list):
            history = []

        def event_stream():
            for event in services.ask_stream(
                question=question,
                history=history,
                category_id=category_id,
            ):
                yield (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")

        response = StreamingHttpResponse(
            event_stream(),
            content_type="application/x-ndjson; charset=utf-8",
        )
        # 禁用代理/服务器缓冲，保证 token 实时到达前端
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response
