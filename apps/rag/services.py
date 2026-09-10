"""
apps/rag/services.py

RAG 问答编排服务（Django 只做流程编排，不加载任何大模型、不依赖任何 ML 库）：

    用户问题 → HTTP 调宿主机 Embedding 服务（BGE-M3）拿到向量
             → HTTP 调宿主机 Qdrant REST API 混合检索（dense+sparse，RRF 融合）
             → 拼接 prompt
             → HTTP 调宿主机 Ollama 生成答案
             → 整理结果返回前端

设计要点：
- 全部 GPU 运算在 Windows 宿主机，Django 容器内不加载任何模型、不跑向量计算
- 三个宿主机服务均通过局域网 HTTP 调用：Embedding(8000) / Qdrant(6333) / Ollama(11434)
- Qdrant 使用 REST API（/collections/{name}/points/query），不依赖 qdrant-client 库
  （避免容器缺包导致整个 Django 崩溃）
- 混合检索与 exp_load.py 入库时的 dense / sparse 向量结构严格对齐
"""
import os
import time
import logging
from typing import List, Dict, Optional, Any

import requests

logger = logging.getLogger('apps.rag')

# ==================== 配置（启动时读取 env）====================
RAG_COLLECTION_NAME = os.getenv('RAG_COLLECTION_NAME', 'exp_hybrid')
RAG_TOP_K = int(os.getenv('RAG_TOP_K', '5'))
RAG_DENSE_LIMIT = int(os.getenv('RAG_DENSE_LIMIT', '20'))
RAG_SPARSE_LIMIT = int(os.getenv('RAG_SPARSE_LIMIT', '20'))

# 宿主机 Qdrant REST API
QDRANT_HOST = os.getenv('QDRANT_HOST', '127.0.0.1')
QDRANT_PORT = int(os.getenv('QDRANT_PORT', '6333'))
QDRANT_URL = f"http://{QDRANT_HOST}:{QDRANT_PORT}"
QDRANT_TIMEOUT = int(os.getenv('QDRANT_TIMEOUT', '30'))

# 宿主机 BGE-M3 Embedding HTTP 服务
EMBEDDING_HOST = os.getenv('EMBEDDING_HOST', 'http://127.0.0.1:8000').rstrip('/')
EMBEDDING_TIMEOUT = int(os.getenv('EMBEDDING_TIMEOUT', '30'))

# 宿主机 Ollama LLM 服务
OLLAMA_HOST = os.getenv('OLLAMA_HOST', 'http://127.0.0.1:11434').rstrip('/')
OLLAMA_MODEL = os.getenv('OLLAMA_MODEL', 'qwen2:7b-instruct-q4_K_M')
OLLAMA_TIMEOUT = int(os.getenv('OLLAMA_TIMEOUT', '120'))
OLLAMA_TEMPERATURE = float(os.getenv('OLLAMA_TEMPERATURE', '0.3'))
OLLAMA_MAX_TOKENS = int(os.getenv('OLLAMA_MAX_TOKENS', '2048'))

# 系统提示词：约束 LLM 基于检索资料回答
SYSTEM_PROMPT = """你是一名专业的技术问答助手。请严格基于【检索资料】回答用户问题。

要求：
1. 回答必须简洁、准确，与用户问题直接相关；
2. 如检索资料中没有相关内容，请明确说明"根据现有资料无法回答此问题"，再用通用知识简要补充；
3. 在引用资料的位置使用形如 [1] [2] 的角标，标注引用编号；
4. 如资料中有代码示例，按需引用并保留原始格式（使用 ```代码块```）；
5. 不要编造资料中不存在的事实。"""


def embed_query(query: str) -> Dict[str, Any]:
    """HTTP 调用宿主机 BGE-M3 Embedding 服务，返回 dense 与 sparse 向量

    服务端接口：POST {EMBEDDING_HOST}/embed
    请求体：{"text": "<问题文本>"}
    响应体：{"code": 200, "data": [{"dense": [...], "sparse_indices": [...], "sparse_values": [...]}]}
    """
    payload = {"text": query}
    url = f"{EMBEDDING_HOST}/embed"
    logger.info(f"[RAG] 调用 Embedding 服务: {url}")
    resp = requests.post(url, json=payload, timeout=EMBEDDING_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 200 or not data.get("data"):
        raise RuntimeError(f"Embedding 服务返回异常: {data.get('msg')}")
    item = data["data"][0]
    # 构造 Qdrant REST API 需要的向量结构
    sparse_vec = {
        "indices": [int(x) for x in item.get("sparse_indices", [])],
        "values": [float(x) for x in item.get("sparse_values", [])],
    }
    return {"dense": item["dense"], "sparse": sparse_vec}


def hybrid_search(
    query: str,
    top_k: Optional[int] = None,
    category_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Qdrant 混合检索（dense + sparse 用 RRF 融合），走 REST API

    与 exp_load.py 入库时的 payload 字段对齐：
    category_id / category_name / source_folder / file_path / text / token_len
    """
    top_k = top_k or RAG_TOP_K
    vectors = embed_query(query)

    # 分类过滤（pre-fusion，更高效）
    query_filter = None
    if category_id:
        query_filter = {
            "must": [
                {"key": "category_id", "match": {"value": category_id}}
            ]
        }

    prefetch = [
        {
            "query": vectors["dense"],
            "using": "dense",
            "limit": RAG_DENSE_LIMIT,
        },
        {
            "query": vectors["sparse"],
            "using": "sparse",
            "limit": RAG_SPARSE_LIMIT,
        },
    ]
    if query_filter:
        prefetch[0]["filter"] = query_filter
        prefetch[1]["filter"] = query_filter

    body = {
        "prefetch": prefetch,
        # 注意：Qdrant REST API 的 fusion 枚举值为小写 "rrf"
        # （qdrant-client 库内部用大写 Fusion.RRF，但 HTTP 接口序列化为小写）
        "query": {"fusion": "rrf"},
        "limit": top_k,
        "with_payload": True,
    }

    url = f"{QDRANT_URL}/collections/{RAG_COLLECTION_NAME}/points/query"
    logger.info(f"[RAG] 调用 Qdrant 混合检索: {url}, top_k={top_k}")
    resp = requests.post(url, json=body, timeout=QDRANT_TIMEOUT)
    if resp.status_code != 200:
        # 打印 Qdrant 返回的具体错误（如向量格式/fusion 枚举错误），便于定位
        logger.error(f"[RAG] Qdrant 检索失败: HTTP {resp.status_code}, 响应: {resp.text[:1000]}")
        resp.raise_for_status()
    data = resp.json()

    results = []
    # Qdrant Query API 返回结构为 {"result": {"points": [...]}}
    for point in (data.get("result") or {}).get("points", []):
        payload = point.get("payload") or {}
        text = payload.get("text", "")
        results.append({
            "id": str(point.get("id")),
            "score": float(point.get("score", 0)),
            "category_id": payload.get("category_id"),
            "category_name": payload.get("category_name", ""),
            "source_folder": payload.get("source_folder", ""),
            "file_path": payload.get("file_path", ""),
            "text": text,
            "text_preview": text[:200] + ("..." if len(text) > 200 else ""),
            "token_len": payload.get("token_len", 0),
        })
    return results


def build_prompt(question: str, contexts: List[Dict[str, Any]]) -> str:
    """构造 RAG prompt：将检索片段按 [n] 编号注入"""
    if not contexts:
        return (
            f"【用户问题】\n{question}\n\n"
            f"（未检索到相关资料，请基于通用知识回答并说明无资料支撑）"
        )

    context_blocks = []
    for i, ctx in enumerate(contexts, 1):
        cat = ctx.get("category_name", "")
        path = ctx.get("file_path", "")
        text = ctx.get("text", "")
        header = f"[{i}] 分类: {cat} | 来源: {path}" if (cat or path) else f"[{i}]"
        context_blocks.append(f"{header}\n{text}")
    context_str = "\n\n".join(context_blocks)

    return (
        f"【检索资料】\n{context_str}\n\n"
        f"【用户问题】\n{question}\n\n"
        f"【你的回答】"
    )


def call_ollama(user_prompt: str, history: Optional[List[Dict]] = None) -> str:
    """HTTP 调用宿主机 Ollama 生成答案（非流式）"""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        # 历史对话（限制最近 6 轮，避免上下文过长）
        for msg in history[-6:]:
            role = msg.get("role")
            content = msg.get("content")
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_prompt})

    payload = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": OLLAMA_TEMPERATURE,
            "num_predict": OLLAMA_MAX_TOKENS,
        },
    }
    url = f"{OLLAMA_HOST}/api/chat"
    logger.info(f"[RAG] 调用 Ollama: model={OLLAMA_MODEL}, messages={len(messages)}")
    resp = requests.post(url, json=payload, timeout=OLLAMA_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    return data.get("message", {}).get("content", "").strip()


def ask(
    question: str,
    history: Optional[List[Dict]] = None,
    category_id: Optional[int] = None,
    top_k: Optional[int] = None,
) -> Dict[str, Any]:
    """RAG 问答主入口：Embedding → Qdrant 检索 → 构造 prompt → Ollama 生成"""
    if not question or not question.strip():
        return {"answer": "请输入问题", "sources": [], "query_time_ms": 0}

    t0 = time.time()
    try:
        contexts = hybrid_search(question, top_k=top_k, category_id=category_id)
    except Exception as e:
        logger.error(f"[RAG] 检索失败: {e}", exc_info=True)
        return {
            "answer": f"检索失败：{str(e)}",
            "sources": [],
            "query_time_ms": int((time.time() - t0) * 1000),
        }

    prompt = build_prompt(question, contexts)
    try:
        answer = call_ollama(prompt, history=history)
    except Exception as e:
        logger.error(f"[RAG] LLM 生成失败: {e}", exc_info=True)
        return {
            "answer": f"LLM 调用失败：{str(e)}",
            "sources": contexts,
            "query_time_ms": int((time.time() - t0) * 1000),
        }

    return {
        "answer": answer,
        "sources": contexts,
        "query_time_ms": int((time.time() - t0) * 1000),
    }
