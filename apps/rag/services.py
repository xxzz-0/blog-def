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
import re
import json
import time
import logging
from html import unescape as _html_unescape
from typing import List, Dict, Optional, Any

import requests

logger = logging.getLogger('apps.rag')

# ==================== 配置（启动时读取 env）====================
RAG_COLLECTION_NAME = os.getenv('RAG_COLLECTION_NAME', 'exp_hybrid')
# 混合检索召回的候选数（送 Rerank 前的数量）
RAG_RETRIEVAL_TOP_K = int(os.getenv('RAG_RETRIEVAL_TOP_K', '10'))
# Rerank 重排后送入 LLM 的最终片段数
RAG_FINAL_TOP_K = int(os.getenv('RAG_FINAL_TOP_K', '3'))
# Rerank 分数阈值：低于该分数的片段丢弃（0 = 不过滤，默认线上一致）
RAG_RERANK_THRESHOLD = float(os.getenv('RAG_RERANK_THRESHOLD', '0'))
RAG_DENSE_LIMIT = int(os.getenv('RAG_DENSE_LIMIT', '20'))
RAG_SPARSE_LIMIT = int(os.getenv('RAG_SPARSE_LIMIT', '20'))
# 是否启用 Rerank（宿主机 BGE-Reranker 服务不可用时关闭，降级为直接用混合检索结果）
RERANK_ENABLED = os.getenv('RERANK_ENABLED', 'true').lower() == 'true'

# 会话历史裁剪（阶段3：滑动窗口，先简单版；摘要版预留 RAG_SUMMARY_ENABLED）
RAG_HISTORY_MAX_ROUNDS = int(os.getenv('RAG_HISTORY_MAX_ROUNDS', '6'))
RAG_HISTORY_MAX_TOKENS = int(os.getenv('RAG_HISTORY_MAX_TOKENS', '2000'))
RAG_SUMMARY_ENABLED = os.getenv('RAG_SUMMARY_ENABLED', 'false').lower() == 'true'

# 建议模式：编辑器内容送入 prompt 的最大字符数（超出截断，防止稀释注意力/拖慢 prefill）
RAG_EDITOR_MAX_CHARS = int(os.getenv('RAG_EDITOR_MAX_CHARS', '6000'))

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

# FLARE 自适应迭代检索
FLARE_CONFIDENCE_THRESHOLD = float(os.getenv('FLARE_CONFIDENCE_THRESHOLD', '-1.0'))
FLARE_MAX_RETRIEVALS = int(os.getenv('FLARE_MAX_RETRIEVALS', '2'))

# 系统提示词：约束 LLM 基于检索资料回答
SYSTEM_PROMPT = """你是一名专业的技术问答助手。请严格基于【检索资料】回答用户问题。

要求：
1. 回答必须简洁、准确，与用户问题直接相关；
2. 对话历史仅供理解上下文（如代词指代、追问衔接），事实性回答必须以【检索资料】为准，不要把历史对话当成知识来源；
3. 如检索资料中没有相关内容，请明确说明"根据现有资料无法回答此问题"，再用通用知识简要补充；
4. 在引用资料的位置使用形如 [1] [2] 的角标，标注引用编号；
5. 如资料中有代码示例，按需引用并保留原始格式（使用 ```代码块```）；
6. 不要编造资料中不存在的事实。"""

# ==================== EGRC 证据门控拒答校准 ====================
# Evidence-Gated Refusal Calibration：DPO 把答/拒边界写入权重后，
# 部分"证据其实充分"的题仍输出对冲开头（离线实验 Y5：11/100 题）。
# EGRC 把该边界外置为显式门控：①规则检测对冲开头 → ②LLM 验证器仅基于检索片段
# 判断证据充分性（answerable/insufficient 二分类）→ ③answerable 才用校准提示词
# 单次重生成（不挑选），insufficient 保持原答案。验证器与评测裁判分离。
# 离线评估（n=100）：干预面 6 题 answer_relevancy 0.15→0.92（5胜0负1平），
# 全组四指标无退化。详见 analysis/experiments_all_results.md §5.10。
EGRC_ENABLED = os.getenv('EGRC_ENABLED', 'true').lower() == 'true'
# 首句边界标记（与离线 egrc_smoke.py Step① 同口径）
EGRC_BOUNDARY_MARKERS = ("无法回答", "资料不足", "无法确认", "资料中没有",
                         "资料未", "未明确", "无法确定")

# 校准系统提示词：以 SYSTEM_PROMPT 为底，仅把第 3 条"对冲许可"换成"直答指令"
EGRC_SYSTEM_PROMPT = """你是一名专业的技术问答助手。请严格基于【检索资料】回答用户问题。

要求：
1. 回答必须简洁、准确，与用户问题直接相关；
2. 对话历史仅供理解上下文（如代词指代、追问衔接），事实性回答必须以【检索资料】为准，不要把历史对话当成知识来源；
3. 【检索资料】已经过证据检查，确认包含回答该问题所需的充分证据。请直接回答问题，禁止以"根据现有资料无法回答此问题"、"资料不足"等对冲表述开头；
4. 在引用资料的位置使用形如 [1] [2] 的角标，标注引用编号；
5. 如资料中有代码示例，按需引用并保留原始格式（使用 ```代码块```）；
6. 不要编造资料中不存在的事实。"""

EGRC_VERIFY_SYSTEM = (
    "你是严格的证据充分性验证器。你只能依据给定的检索片段判断问题能否被直接回答，"
    "不得使用任何外部知识。回答必须是 JSON。"
)
EGRC_VERIFY_PROMPT = """问题：{q}

检索片段：
{ctx}

背景：某问答系统对上述问题给出的答案开头使用了"资料不足以直接回答"的对冲表述。
请仅基于以上检索片段判断：该问题是否【无需对冲、可以直接充分回答】？
- answerable：片段中已包含回答问题所需的核心证据（可综合多处片段）
- insufficient：片段确实缺少回答该问题的关键证据，对冲是合理的

输出 JSON（不要输出其他内容）：
{{"verdict": "answerable" 或 "insufficient", "reason": "一句话理由"}}"""


def egrc_is_hedged(answer: str) -> bool:
    """Step① 对冲开头检测：首句命中边界标记且后文有实质内容（≥15 字）。"""
    ans = (answer or "").strip()
    j = ans.find("。")
    s1 = ans[:j + 1] if j >= 0 else ""
    if not s1 or not any(m in s1 for m in EGRC_BOUNDARY_MARKERS):
        return False
    return len(ans[j + 1:].lstrip()) >= 15


def egrc_verify(question: str, contexts: List[Dict[str, Any]]) -> Optional[str]:
    """Step② 证据充分性验证：LLM 仅基于检索片段二分类（temp=0，Ollama 本地）。"""
    ctx = "\n\n".join(f"[{i + 1}] {c.get('text', '').strip()}"
                      for i, c in enumerate(contexts))
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [
            {"role": "system", "content": EGRC_VERIFY_SYSTEM},
            {"role": "user", "content": EGRC_VERIFY_PROMPT.format(q=question, ctx=ctx)},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 256},
    }
    resp = requests.post(f"{OLLAMA_HOST}/api/chat", json=payload,
                         timeout=OLLAMA_TIMEOUT)
    resp.raise_for_status()
    txt = resp.json().get("message", {}).get("content", "")
    m = re.search(r'"(answerable|insufficient)"', txt)
    return m.group(1) if m else None


def egrc_gate(
    question: str,
    contexts: List[Dict[str, Any]],
    answer: str,
    history: Optional[List[Dict]] = None,
) -> tuple:
    """EGRC 门控主流程。返回 (最终答案, 门控信息 dict)。

    仅在答案对冲开头时触发；验证 answerable → 校准提示词单次重生成；
    其余情况（未对冲 / insufficient / 验证或重生成失败 / 重生成仍对冲）原样返回。
    """
    info = {"triggered": False, "verdict": None, "calibrated": False}
    if not EGRC_ENABLED or not egrc_is_hedged(answer):
        return answer, info
    info["triggered"] = True
    logger.info("[EGRC] 检测到对冲开头，进入证据验证")
    try:
        verdict = egrc_verify(question, contexts)
    except Exception as e:
        logger.warning(f"[EGRC] 证据验证失败: {e}，保持原答案")
        return answer, info
    info["verdict"] = verdict
    if verdict != "answerable":
        logger.info(f"[EGRC] 验证结论={verdict}，保持原答案")
        return answer, info
    # Step③ 门控通过 → 校准直答（单次生成，不挑选）
    prompt = build_prompt(question, contexts)
    try:
        new_answer = call_ollama(prompt, history=history,
                                 system_prompt=EGRC_SYSTEM_PROMPT)
    except Exception as e:
        logger.warning(f"[EGRC] 校准重生成失败: {e}，保持原答案")
        return answer, info
    if not new_answer or egrc_is_hedged(new_answer):
        logger.info("[EGRC] 重生成仍对冲或为空，保守回退原答案")
        return answer, info
    info["calibrated"] = True
    logger.info("[EGRC] 门控通过，已校准为直答")
    return new_answer, info


# 建议模式系统提示词：结合编辑器内容给出写作建议，不直接改写全文
SUGGEST_SYSTEM_PROMPT = """你是一名专业的技术文章写作助手。用户正在编写文章，请结合【当前文章内容】和【检索资料】，针对用户的问题给出修改建议。

要求：
1. 以"建议"的形式输出：指出当前内容在结构、表述、准确性、完整性上的问题，并给出改进方向，不要直接改写或输出整篇文章；
2. 建议必须具体、可执行，按条列出，重要问题排在前面；
3. 事实性内容以【检索资料】为准，可在建议中引用资料角标 [1] [2]；
4. 【当前文章内容】仅供分析，不要把它当成检索资料来源；对话历史仅供理解上下文，都不是知识来源；
5. 如资料中有代码示例，按需引用并保留原始格式（使用 ```代码块```）；
6. 如文章内容已很好地覆盖了用户关心的问题，可以直接说明并给出少量增强建议。"""


def strip_html(raw: str, max_chars: Optional[int] = None) -> str:
    """编辑器富文本 HTML → 纯文本（去 script/style、去标签、解实体、压空白）

    编辑器（contenteditable）内容是 HTML，直接送 prompt 会浪费大量 token，
    去标签后再按 max_chars 截断（默认 RAG_EDITOR_MAX_CHARS）。
    """
    if not raw:
        return ""
    text = re.sub(r'<script[\s\S]*?</script>|<style[\s\S]*?</style>', ' ', raw)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = _html_unescape(text)
    text = re.sub(r'\s+', ' ', text).strip()
    max_chars = max_chars or RAG_EDITOR_MAX_CHARS
    if len(text) > max_chars:
        text = text[:max_chars] + "……（内容过长已截断）"
    return text


def estimate_tokens(text: str) -> int:
    """粗估 qwen2 tokenizer 的 token 数（零依赖，Django 容器不装 ML 库）

    估算规则：中日韩字符 ≈ 1 token/字，其他字符 ≈ 1 token/4 字符。
    对 qwen2 的中文场景误差约 ±15%，用于历史裁剪预算足够。
    """
    if not text:
        return 0
    cjk = sum(
        1
        for ch in text
        if '\u4e00' <= ch <= '\u9fff'      # CJK 统一表意文字
        or '\u3000' <= ch <= '\u303f'      # CJK 标点
        or '\uff00' <= ch <= '\uffef'      # 全角符号
    )
    other = len(text) - cjk
    return cjk + (other + 3) // 4


def trim_history(
    history: Optional[List[Dict]],
    max_rounds: Optional[int] = None,
    max_tokens: Optional[int] = None,
) -> List[Dict]:
    """滑动窗口裁剪历史对话（从最新往回保留整条消息）

    规则：
    1. 最多保留最近 max_rounds 轮（1 轮 = 1条 user + 1条 assistant）
    2. 历史总 token 超过 max_tokens 时，丢弃最早的整条消息（不截半条，保持语义完整）
    3. 至少保留 1 条，避免单条超长消息导致空历史
    阶段3.5 摘要版预留：溢出部分可调 Ollama 做摘要替换（RAG_SUMMARY_ENABLED）。
    """
    max_rounds = max_rounds or RAG_HISTORY_MAX_ROUNDS
    max_tokens = max_tokens or RAG_HISTORY_MAX_TOKENS

    valid = [
        m for m in (history or [])
        if m.get('role') in ('user', 'assistant') and m.get('content')
    ]
    # 轮数上限（按消息条数 = 轮数 × 2）
    valid = valid[-(max_rounds * 2):]

    kept: List[Dict] = []
    total = 0
    for msg in reversed(valid):
        cost = estimate_tokens(msg['content'])
        if kept and total + cost > max_tokens:
            break
        kept.append(msg)
        total += cost
    kept.reverse()

    if len(kept) < len(history or []):
        logger.info(f"[RAG] 历史裁剪: {len(history)} -> {len(kept)} 条（约 {total} tokens）")
    return kept


def build_messages(
    user_prompt: str,
    history: Optional[List[Dict]] = None,
    system_prompt: Optional[str] = None,
) -> List[Dict]:
    """组装 Ollama chat 消息序列：system → 裁剪后的历史对话 → 当前 user prompt

    结构上天然区分"历史对话"（messages 中间段）与"当前检索知识"
    （user_prompt 内的【检索资料】区），配合 system prompt 的约束防混淆。
    建议模式传 system_prompt=SUGGEST_SYSTEM_PROMPT。
    """
    messages = [{'role': 'system', 'content': system_prompt or SYSTEM_PROMPT}]
    for msg in trim_history(history):
        messages.append({'role': msg['role'], 'content': msg['content']})
    messages.append({'role': 'user', 'content': user_prompt})
    return messages


def generate_hypothetical_answer(question: str) -> str:
    """HyDE：调用 Ollama 生成假想答案，用于替代原始问题做 dense 检索

    假想答案的文本形态（陈述句）比问题（疑问句）更接近语料库中的文档风格，
    dense 向量相似度更高，从而提升语义召回率。
    """
    prompt = f"请用简短的几句话回答以下技术问题，不需要非常精确：\n\n{question}"
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "options": {
            "temperature": 0.3,
            "num_predict": 256,
        },
    }
    url = f"{OLLAMA_HOST}/api/chat"
    logger.info(f"[RAG] HyDE 生成假想答案: {question[:80]}")
    resp = requests.post(url, json=payload, timeout=OLLAMA_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    hyp = data.get("message", {}).get("content", "").strip()
    logger.info(f"[RAG] HyDE 假想答案生成完成: {hyp[:100]}")
    return hyp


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
    collection_name: Optional[str] = None,
    retrieval_mode: str = 'hybrid',
    hyde_enabled: bool = False,
) -> List[Dict[str, Any]]:
    """Qdrant 检索，走 REST API

    - 默认混合检索：dense + sparse 双路召回，RRF 融合
    - retrieval_mode='dense'：仅稠密单路检索（评估 A 组用，也兼容无 sparse 向量的集合）
    - collection_name：评估时可指定集合（fullstack_corpus / exp_hybrid），
      不传则用 .env 的 RAG_COLLECTION_NAME，线上行为不变

    与 exp_load.py 入库时的 payload 字段对齐：
    category_id / category_name / source_folder / file_path / text / token_len
    """
    top_k = top_k or RAG_RETRIEVAL_TOP_K
    coll = collection_name or RAG_COLLECTION_NAME

    # HyDE：生成假想答案，用假想答案的 dense 向量 + 原始问题的 sparse 向量
    if hyde_enabled:
        hyp_answer = generate_hypothetical_answer(query)
        dense_vectors = embed_query(hyp_answer)   # 假想答案 → dense
        sparse_vectors = embed_query(query)        # 原始问题 → sparse
        vectors = {
            "dense": dense_vectors["dense"],
            "sparse": sparse_vectors["sparse"],
        }
    else:
        vectors = embed_query(query)

    # 分类过滤（pre-fusion，更高效）
    query_filter = None
    if category_id:
        query_filter = {
            "must": [
                {"key": "category_id", "match": {"value": category_id}}
            ]
        }

    if retrieval_mode == 'dense':
        # 纯稠密检索（评估 A 组）：单路 dense 向量，不走 RRF 融合
        # exp_hybrid_* 为命名向量集合（dense/sparse 双字段），
        # 必须用 using 指定向量字段，否则 Qdrant 无法判断用哪个向量 → 400
        body = {
            "query": vectors["dense"],
            "using": "dense",
            "limit": top_k,
            "with_payload": True,
        }
        if query_filter:
            body["filter"] = query_filter
    else:
        # 混合检索（线上默认 / 评估 B、C 组）：dense + sparse 双路召回，RRF 融合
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

    url = f"{QDRANT_URL}/collections/{coll}/points/query"
    logger.info(f"[RAG] 调用 Qdrant 检索: {url}, mode={retrieval_mode}, top_k={top_k}")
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


def rerank(
    query: str,
    contexts: List[Dict[str, Any]],
    top_k: int = RAG_FINAL_TOP_K,
    threshold: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """调用宿主机 BGE-Reranker 对混合检索结果重排，返回分数最高的 top_k 个

    服务端接口：POST {EMBEDDING_HOST}/rerank
    请求体：{"query": "问题", "documents": ["片段1", "片段2", ...]}
    响应体：{"code": 200, "data": [{"index": 0, "score": 0.92}, ...]}（按分数降序）

    threshold：rerank 分数阈值，低于该分数的片段丢弃
    （None 用 .env 的 RAG_RERANK_THRESHOLD，0 = 不过滤）。
    用于 Rerank 阈值调优实验：过滤"看似向量接近、实际不相关"的片段。
    """
    if not contexts:
        return contexts
    threshold = RAG_RERANK_THRESHOLD if threshold is None else threshold
    documents = [ctx.get("text", "") for ctx in contexts]
    payload = {"query": query, "documents": documents}
    url = f"{EMBEDDING_HOST}/rerank"
    logger.info(f"[RAG] 调用 Rerank 服务: {url}, 候选数={len(contexts)}, top_k={top_k}, threshold={threshold}")
    resp = requests.post(url, json=payload, timeout=EMBEDDING_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 200 or not data.get("data"):
        raise RuntimeError(f"Rerank 服务返回异常: {data.get('msg')}")

    ranked = data["data"]
    # 按分数降序取 top_k，低于阈值的丢弃；重建 context 列表（带上 rerank 分数）
    results = []
    for item in ranked:
        if len(results) >= top_k:
            break
        if threshold and float(item.get("score", 0)) < threshold:
            continue
        idx = item["index"]
        if 0 <= idx < len(contexts):
            ctx = dict(contexts[idx])
            ctx["rerank_score"] = float(item.get("score", 0))
            results.append(ctx)
    logger.info(f"[RAG] Rerank 完成: {len(contexts)} -> {len(results)} 条，最高分={results[0]['rerank_score']:.4f}" if results else "[RAG] Rerank 完成: 无结果")
    return results


def build_prompt(
    question: str,
    contexts: List[Dict[str, Any]],
    editor_content: Optional[str] = None,
    mode: str = 'answer',
) -> str:
    """构造 RAG prompt：将检索片段按 [n] 编号注入

    mode='suggest'（建议模式）：额外注入【当前文章内容】区（HTML 去标签后截断），
    配合 SUGGEST_SYSTEM_PROMPT 让 LLM 输出修改建议而非直接答案。
    """
    if not contexts:
        context_str = "（未检索到相关资料，请基于通用知识回答并说明无资料支撑）"
    else:
        context_blocks = []
        for i, ctx in enumerate(contexts, 1):
            cat = ctx.get("category_name", "")
            path = ctx.get("file_path", "")
            text = ctx.get("text", "")
            header = f"[{i}] 分类: {cat} | 来源: {path}" if (cat or path) else f"[{i}]"
            context_blocks.append(f"{header}\n{text}")
        context_str = "\n\n".join(context_blocks)

    parts = [f"【检索资料】\n{context_str}"]

    if mode == 'suggest':
        article = strip_html(editor_content) if editor_content else ""
        if article:
            parts.append(f"【当前文章内容】\n{article}")
        else:
            parts.append("【当前文章内容】\n（文章内容为空，请给出从零开始的写作建议）")

    parts.append(f"【用户问题】\n{question}")
    parts.append("【你的建议】" if mode == 'suggest' else "【你的回答】")
    return "\n\n".join(parts)


def call_ollama(
    user_prompt: str,
    history: Optional[List[Dict]] = None,
    system_prompt: Optional[str] = None,
) -> str:
    """HTTP 调用宿主机 Ollama 生成答案（非流式）"""
    messages = build_messages(user_prompt, history, system_prompt=system_prompt)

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


def call_ollama_with_logprobs(
    user_prompt: str,
    system_prompt: Optional[str] = None,
) -> tuple:
    """使用 /api/generate 调用 Ollama，带 logprobs，返回 (answer, avg_logprob)

    FLARE 专用：通过 /api/generate 的 stream + logprobs 获取每个 token 的对数概率，
    计算整体平均置信度，用于判断是否触发二次检索。
    """
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": user_prompt,
        "system": system_prompt or "",
        "stream": True,
        "logprobs": True,
        "options": {
            "temperature": OLLAMA_TEMPERATURE,
            "num_predict": OLLAMA_MAX_TOKENS,
        },
    }
    url = f"{OLLAMA_HOST}/api/generate"
    logger.info(f"[FLARE] 调用 Ollama /api/generate (logprobs=True): model={OLLAMA_MODEL}")

    answer_parts = []
    logprobs_list = []

    try:
        with requests.post(url, json=payload, stream=True, timeout=(OLLAMA_TIMEOUT, 600)) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines(decode_unicode=True):
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except ValueError:
                    continue
                if chunk.get("done"):
                    break
                token = chunk.get("response", "")
                if token:
                    answer_parts.append(token)
                lp_data = chunk.get("logprobs")
                if lp_data and isinstance(lp_data, list):
                    for lp in lp_data:
                        if isinstance(lp, dict) and "logprob" in lp:
                            logprobs_list.append(float(lp["logprob"]))
    except Exception as e:
        logger.warning(f"[FLARE] /api/generate 调用失败: {e}，降级为普通调用")
        answer = call_ollama(user_prompt, system_prompt=system_prompt)
        return answer, 0.0

    answer = "".join(answer_parts).strip()
    avg_logprob = sum(logprobs_list) / len(logprobs_list) if logprobs_list else 0.0
    logger.info(f"[FLARE] 生成完成: {len(answer)}字符, avg_logprob={avg_logprob:.4f}, "
                f"threshold={FLARE_CONFIDENCE_THRESHOLD}, 触发再检索={avg_logprob < FLARE_CONFIDENCE_THRESHOLD}")
    return answer, avg_logprob


def retrieve_and_rerank(
    question: str,
    category_id: Optional[int] = None,
    collection_name: Optional[str] = None,
    retrieval_mode: str = 'hybrid',
    rerank_enabled: Optional[bool] = None,
    top_k: Optional[int] = None,
    final_top_k: Optional[int] = None,
    rerank_threshold: Optional[float] = None,
    hyde_enabled: bool = False,
) -> List[Dict[str, Any]]:
    """检索 + 重排，返回最终送入 LLM 的 context 列表

    评估实验参数（不传则与线上一致）：
    - collection_name：指定 Qdrant 集合
    - retrieval_mode：'hybrid'（默认）/ 'dense'（纯稠密）
    - rerank_enabled：None 用 .env 的 RERANK_ENABLED；评估时显式传 True/False 覆盖
    - top_k：检索召回候选数，None 用 .env 的 RAG_RETRIEVAL_TOP_K（TopK 调优实验）
    - final_top_k：Rerank 后送入 LLM 的片段数，None 用 .env 的 RAG_FINAL_TOP_K
    - rerank_threshold：Rerank 分数阈值，低于丢弃；None 用 .env 的 RAG_RERANK_THRESHOLD（0=不过滤）
    """
    rerank_on = RERANK_ENABLED if rerank_enabled is None else bool(rerank_enabled)
    top_k = top_k or RAG_RETRIEVAL_TOP_K
    final_k = final_top_k or RAG_FINAL_TOP_K

    # 1. 检索召回候选
    candidates = hybrid_search(
        question,
        top_k=top_k,
        category_id=category_id,
        collection_name=collection_name,
        retrieval_mode=retrieval_mode,
        hyde_enabled=hyde_enabled,
    )
    if not candidates:
        return []

    # 2. Rerank 重排（可选，宿主机服务不可用时降级）
    if rerank_on:
        try:
            return rerank(question, candidates, top_k=final_k, threshold=rerank_threshold)
        except Exception as e:
            logger.warning(f"[RAG] Rerank 失败，降级使用检索结果: {e}")
            return candidates[:final_k]
    else:
        return candidates[:final_k]


def ask(
    question: str,
    history: Optional[List[Dict]] = None,
    category_id: Optional[int] = None,
    collection_name: Optional[str] = None,
    retrieval_mode: str = 'hybrid',
    rerank_enabled: Optional[bool] = None,
    editor_content: Optional[str] = None,
    mode: str = 'answer',
    top_k: Optional[int] = None,
    final_top_k: Optional[int] = None,
    rerank_threshold: Optional[float] = None,
    hyde_enabled: bool = False,
    flare_enabled: bool = False,
    flare_threshold: Optional[float] = None,
    custom_contexts: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """RAG 问答主入口（非流式）：Embedding → Qdrant 检索 → Rerank → Ollama 生成

    mode='suggest'（建议模式）：结合 editor_content（编辑器富文本 HTML）给写作建议。
    flare_enabled=True：启用 FLARE 自适应迭代检索，生成时监控 token 置信度，
                        低置信度时触发二次检索并重新生成。
    custom_contexts：实验用——传入自定义上下文文本列表，跳过检索直接生成。
                     用于 Faithfulness-Aware Ranking 的留一法等算法实验。
    """
    if not question or not question.strip():
        return {"answer": "请输入问题", "sources": [], "query_time_ms": 0}

    t0 = time.time()
    if custom_contexts:
        # 实验模式：跳过检索，直接用客户端传入的自定义上下文
        contexts = [{"text": text, "category_name": "", "file_path": ""}
                    for text in custom_contexts if text and text.strip()]
        logger.info(f"[RAG] custom_contexts 模式：使用 {len(contexts)} 块自定义上下文")
    else:
        try:
            contexts = retrieve_and_rerank(
                question,
                category_id=category_id,
                collection_name=collection_name,
                retrieval_mode=retrieval_mode,
                rerank_enabled=rerank_enabled,
                top_k=top_k,
                final_top_k=final_top_k,
                rerank_threshold=rerank_threshold,
                hyde_enabled=hyde_enabled,
            )
        except Exception as e:
            logger.error(f"[RAG] 检索失败: {e}", exc_info=True)
            return {
                "answer": f"检索失败：{str(e)}",
                "sources": [],
                "query_time_ms": int((time.time() - t0) * 1000),
            }

    sys_prompt = SUGGEST_SYSTEM_PROMPT if mode == 'suggest' else None

    if flare_enabled:
        # ===== FLARE: 自适应迭代检索 =====
        # 请求可显式传阈值（实验标定用），否则回退 .env 的 FLARE_CONFIDENCE_THRESHOLD
        threshold = FLARE_CONFIDENCE_THRESHOLD if flare_threshold is None else flare_threshold
        flare_triggered = False
        prompt = build_prompt(question, contexts, editor_content=editor_content, mode=mode)
        try:
            answer, avg_logprob = call_ollama_with_logprobs(prompt, system_prompt=sys_prompt)
        except Exception as e:
            logger.error(f"[FLARE] LLM 生成失败: {e}", exc_info=True)
            return {
                "answer": f"LLM 调用失败：{str(e)}",
                "sources": contexts,
                "query_time_ms": int((time.time() - t0) * 1000),
            }

        # 置信度低 → 二次检索 → 重新生成
        if avg_logprob < threshold:
            flare_triggered = True
            logger.info(f"[FLARE] 置信度 {avg_logprob:.4f} < {threshold}，触发二次检索")
            flare_query = f"{question} {answer[:200]}"
            try:
                new_contexts = retrieve_and_rerank(
                    flare_query,
                    category_id=category_id,
                    collection_name=collection_name,
                    retrieval_mode=retrieval_mode,
                    rerank_enabled=rerank_enabled,
                    top_k=top_k,
                    final_top_k=final_top_k,
                    rerank_threshold=rerank_threshold,
                    hyde_enabled=hyde_enabled,
                )
                # 合并去重
                seen = {c.get("text", "") for c in contexts}
                for c in new_contexts:
                    if c.get("text", "") not in seen:
                        contexts.append(c)
                        seen.add(c.get("text", ""))
                logger.info(f"[FLARE] 二次检索完成，合并后上下文数: {len(contexts)}")
            except Exception as e:
                logger.warning(f"[FLARE] 二次检索失败: {e}，使用原始上下文重新生成")

            # 用增强后的上下文重新生成
            prompt = build_prompt(question, contexts, editor_content=editor_content, mode=mode)
            try:
                answer, _ = call_ollama_with_logprobs(prompt, system_prompt=sys_prompt)
            except Exception as e:
                logger.error(f"[FLARE] 二次生成失败: {e}", exc_info=True)
        else:
            logger.info(f"[FLARE] 置信度 {avg_logprob:.4f} >= {threshold}，无需二次检索")
    else:
        # ===== 普通模式 =====
        avg_logprob = None
        flare_triggered = False
        threshold = None
        prompt = build_prompt(question, contexts, editor_content=editor_content, mode=mode)
        try:
            answer = call_ollama(
                prompt,
                history=history,
                system_prompt=sys_prompt,
            )
        except Exception as e:
            logger.error(f"[RAG] LLM 生成失败: {e}", exc_info=True)
            return {
                "answer": f"LLM 调用失败：{str(e)}",
                "sources": contexts,
                "query_time_ms": int((time.time() - t0) * 1000),
            }

    # ===== EGRC 证据门控拒答校准（仅问答模式；suggest 输出不是答案，不门控）=====
    egrc_info = None
    if mode != 'suggest':
        answer, egrc_info = egrc_gate(question, contexts, answer, history=history)

    return {
        "answer": answer,
        "sources": contexts,
        "query_time_ms": int((time.time() - t0) * 1000),
        # FLARE 诊断信息（eval 实验标定阈值用；普通模式为 None/False）
        "avg_logprob": avg_logprob,
        "flare_triggered": flare_triggered,
        "flare_threshold": threshold,
        # EGRC 门控信息：{"triggered", "verdict", "calibrated"}
        "egrc": egrc_info,
    }


def call_ollama_stream(
    user_prompt: str,
    history: Optional[List[Dict]] = None,
    system_prompt: Optional[str] = None,
):
    """流式调用 Ollama，逐个 yield token 字符串"""
    messages = build_messages(user_prompt, history, system_prompt=system_prompt)

    payload = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": True,
        "options": {
            "temperature": OLLAMA_TEMPERATURE,
            "num_predict": OLLAMA_MAX_TOKENS,
        },
    }
    url = f"{OLLAMA_HOST}/api/chat"
    logger.info(f"[RAG] 流式调用 Ollama: model={OLLAMA_MODEL}, messages={len(messages)}")
    # stream=True + 较大 read 超时，连接超时走 OLLAMA_TIMEOUT
    with requests.post(url, json=payload, stream=True, timeout=(OLLAMA_TIMEOUT, 600)) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines(decode_unicode=True):
            if not line:
                continue
            try:
                chunk = json.loads(line)
            except ValueError:
                continue
            if chunk.get("done"):
                break
            token = chunk.get("message", {}).get("content", "")
            if token:
                yield token


def ask_stream(
    question: str,
    history: Optional[List[Dict]] = None,
    category_id: Optional[int] = None,
    collection_name: Optional[str] = None,
    retrieval_mode: str = 'hybrid',
    rerank_enabled: Optional[bool] = None,
    editor_content: Optional[str] = None,
    mode: str = 'answer',
    top_k: Optional[int] = None,
    final_top_k: Optional[int] = None,
    rerank_threshold: Optional[float] = None,
):
    """RAG 问答流式生成器，yield 事件字典：
      - {"type": "sources", "data": [...]}   检索来源（检索+重排完成后发送一次）
      - {"type": "token", "data": "..."}     LLM 生成的每个 token
      - {"type": "error", "data": "消息"}     错误信息
      - {"type": "done", "data": "耗时ms"}    完成

    mode='suggest'（建议模式）：结合 editor_content（编辑器富文本 HTML）给写作建议。
    """
    if not question or not question.strip():
        yield {"type": "error", "data": "请输入问题"}
        yield {"type": "done", "data": 0}
        return

    t0 = time.time()
    # 检索 + 重排
    try:
        contexts = retrieve_and_rerank(
            question,
            category_id=category_id,
            collection_name=collection_name,
            retrieval_mode=retrieval_mode,
            rerank_enabled=rerank_enabled,
            top_k=top_k,
            final_top_k=final_top_k,
            rerank_threshold=rerank_threshold,
        )
    except Exception as e:
        logger.error(f"[RAG] 检索失败: {e}", exc_info=True)
        yield {"type": "error", "data": f"检索失败：{str(e)}"}
        yield {"type": "done", "data": int((time.time() - t0) * 1000)}
        return

    # 把检索来源先发给前端（让用户看到引用了哪些资料）
    yield {"type": "sources", "data": contexts}

    prompt = build_prompt(question, contexts, editor_content=editor_content, mode=mode)
    # 流式生成（同时累积全文，供 EGRC 事后门控检测）
    full_tokens: List[str] = []
    try:
        for token in call_ollama_stream(
            prompt,
            history=history,
            system_prompt=SUGGEST_SYSTEM_PROMPT if mode == 'suggest' else None,
        ):
            full_tokens.append(token)
            yield {"type": "token", "data": token}
    except Exception as e:
        logger.error(f"[RAG] LLM 流式生成失败: {e}", exc_info=True)
        yield {"type": "error", "data": f"LLM 调用失败：{str(e)}"}

    # ===== EGRC 事后门控（流式无法撤回已发 token：校准成功时发替换事件）=====
    if mode != 'suggest':
        new_answer, egrc_info = egrc_gate(
            question, contexts, "".join(full_tokens), history=history)
        if egrc_info["calibrated"]:
            # 前端收到该事件应以新答案整体替换已渲染内容；不处理则无影响
            yield {"type": "egrc_replace", "data": new_answer}
        yield {"type": "egrc", "data": egrc_info}

    yield {"type": "done", "data": int((time.time() - t0) * 1000)}
