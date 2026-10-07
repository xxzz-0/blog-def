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
import re
import time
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


class RagAskThrottle(ScopedRateThrottle):
    """RAG 提问限流（rag_ask: 10/minute）

    eval_mode 请求（RAGAS 批量评估）豁免限流，避免批量评估触发 429。
    """
    def allow_request(self, request, view):
        try:
            if isinstance(request.data, dict) and request.data.get('eval_mode'):
                return True
        except Exception:
            pass
        return super().allow_request(request, view)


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
            "category_id": 1,          // 可选，按分类过滤检索范围
            "session_id": 12,          // 可选，不传则自动创建新会话

            // —— 以下为评估实验参数（RAGAS 批量评估用，前端不传则与线上一致）——
            "eval_mode": true,               // 评估模式：非流式、不建会话不落库、豁免限流
            "collection_name": "exp_hybrid", // 可选，指定 Qdrant 集合（A 组用 fullstack_corpus）
            "retrieval_mode": "hybrid",      // 可选，hybrid(默认) / dense（A 组纯稠密）
            "rerank_enabled": false,         // 可选，显式覆盖 .env 的 RERANK_ENABLED
            "top_k": 10,                     // 可选，检索召回候选数（覆盖 .env RAG_RETRIEVAL_TOP_K）
            "final_top_k": 3,                // 可选，送入 LLM 的最终片段数（覆盖 .env RAG_FINAL_TOP_K）
            "rerank_threshold": 0.3          // 可选，Rerank 分数阈值，低于丢弃（0=不过滤）
        }
    """
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [RagAskThrottle]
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

    def _parse_eval_params(self, request):
        """解析评估实验参数（前端不传则全部回退线上默认行为）

        返回 (collection_name, retrieval_mode, rerank_enabled,
              top_k, final_top_k, rerank_threshold, eval_mode)
        """
        data = request.data

        collection_name = str(data.get('collection_name') or '').strip() or None
        # 集合名会拼进 Qdrant URL path，白名单校验防注入
        if collection_name and not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', collection_name):
            collection_name = None

        retrieval_mode = data.get('retrieval_mode') or 'hybrid'
        if retrieval_mode not in ('hybrid', 'dense'):
            retrieval_mode = 'hybrid'

        rerank_raw = data.get('rerank_enabled', None)
        if rerank_raw is None:
            rerank_enabled = None          # 用 .env 的 RERANK_ENABLED 默认值
        elif isinstance(rerank_raw, bool):
            rerank_enabled = rerank_raw
        else:
            rerank_enabled = str(rerank_raw).strip().lower() == 'true'

        # TopK 调优：按请求覆盖 .env 的 RAG_RETRIEVAL_TOP_K / RAG_FINAL_TOP_K
        def _pos_int(v):
            try:
                n = int(v)
                return n if n > 0 else None
            except (TypeError, ValueError):
                return None
        top_k = _pos_int(data.get('top_k'))
        final_top_k = _pos_int(data.get('final_top_k'))

        # Rerank 阈值调优：低于该分数的片段丢弃（0 = 不过滤；非法值回退 .env 默认）
        try:
            rerank_threshold = float(data.get('rerank_threshold'))
        except (TypeError, ValueError):
            rerank_threshold = None

        eval_mode = bool(data.get('eval_mode'))
        hyde_enabled = bool(data.get('hyde_enabled'))
        flare_enabled = bool(data.get('flare_enabled'))
        # FLARE 置信度阈值（实验标定用；不传则后端用 .env 默认值）
        try:
            flare_threshold = float(data.get('flare_threshold'))
        except (TypeError, ValueError):
            flare_threshold = None
        return (collection_name, retrieval_mode, rerank_enabled,
                top_k, final_top_k, rerank_threshold, eval_mode, hyde_enabled,
                flare_enabled, flare_threshold)

    def _parse_mode_and_editor(self, request):
        """解析建议模式参数

        - mode: 'answer'（默认，普通问答）/ 'suggest'（建议模式，结合编辑器内容）
        - editor_content: 编辑器富文本 HTML 字符串（建议模式用，服务端去标签+截断）
        """
        data = request.data
        mode = data.get('mode') or 'answer'
        if mode not in ('answer', 'suggest'):
            mode = 'answer'
        editor_content = data.get('editor_content') or ''
        if not isinstance(editor_content, str):
            editor_content = ''
        return mode, editor_content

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
        (collection_name, retrieval_mode, rerank_enabled,
         top_k, final_top_k, rerank_threshold, _, _, _, _) = self._parse_eval_params(request)
        mode, editor_content = self._parse_mode_and_editor(request)

        session, history, err = self._resolve_session(request, question)
        if err is not None:
            return err

        try:
            result = services.ask(
                question=question,
                history=history,
                category_id=category_id,
                collection_name=collection_name,
                retrieval_mode=retrieval_mode,
                rerank_enabled=rerank_enabled,
                editor_content=editor_content,
                mode=mode,
                top_k=top_k,
                final_top_k=final_top_k,
                rerank_threshold=rerank_threshold,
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
        (collection_name, retrieval_mode, rerank_enabled,
         top_k, final_top_k, rerank_threshold, eval_mode, hyde_enabled,
         flare_enabled, flare_threshold) = self._parse_eval_params(request)
        mode, editor_content = self._parse_mode_and_editor(request)

        # ---------- 评估模式（RAGAS 批量评估）----------
        # 与线上完全同一套业务链路（retrieve_and_rerank → build_prompt → Ollama），
        # 但不建会话、不落库、不走流式，一次性返回检索上下文 + 答案
        if eval_mode:
            t0 = time.time()
            # 实验用：custom_contexts 允许客户端传入自定义上下文列表，跳过检索
            custom_contexts = request.data.get('custom_contexts')
            if custom_contexts is not None and not isinstance(custom_contexts, list):
                custom_contexts = None
            result = services.ask(
                question=question,
                history=None,
                category_id=category_id,
                collection_name=collection_name,
                retrieval_mode=retrieval_mode,
                rerank_enabled=rerank_enabled,
                top_k=top_k,
                final_top_k=final_top_k,
                rerank_threshold=rerank_threshold,
                hyde_enabled=hyde_enabled,
                flare_enabled=flare_enabled,
                flare_threshold=flare_threshold,
                custom_contexts=custom_contexts,
            )
            result["retrieved_contexts"] = result.get("sources", [])
            result["eval_config"] = {
                "collection_name": collection_name or services.RAG_COLLECTION_NAME,
                "retrieval_mode": retrieval_mode,
                "rerank_enabled": services.RERANK_ENABLED if rerank_enabled is None else rerank_enabled,
                "top_k": top_k or services.RAG_RETRIEVAL_TOP_K,
                "final_top_k": final_top_k or services.RAG_FINAL_TOP_K,
                "rerank_threshold": services.RAG_RERANK_THRESHOLD if rerank_threshold is None else rerank_threshold,
                "hyde_enabled": hyde_enabled,
                "flare_enabled": flare_enabled,
                "flare_threshold": services.FLARE_CONFIDENCE_THRESHOLD if flare_threshold is None else flare_threshold,
            }
            result["eval_time_ms"] = int((time.time() - t0) * 1000)
            return Response({"code": 200, "msg": "success", "data": result})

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
                    collection_name=collection_name,
                    retrieval_mode=retrieval_mode,
                    rerank_enabled=rerank_enabled,
                    editor_content=editor_content,
                    mode=mode,
                    top_k=top_k,
                    final_top_k=final_top_k,
                    rerank_threshold=rerank_threshold,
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
