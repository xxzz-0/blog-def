# qdrant_client_helper.py
import os
import time
import logging
from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import ResponseException
from requests.exceptions import ConnectionError

logger = logging.getLogger(__name__)

def get_qdrant_client(max_retry=5):
    host = os.getenv("QDRANT_HOST", "qdrant")
    port = int(os.getenv("QDRANT_PORT", 6333))
    retry_count = 0
    while retry_count < max_retry:
        try:
            client = QdrantClient(host=host, port=port)
            client.get_collections()
            return client
        except (ResponseException, ConnectionError) as e:
            retry_count += 1
            logger.warning(f"Qdrant连接失败，重试 {retry_count}/{max_retry}: {e}")
            time.sleep(2)
    raise RuntimeError("Qdrant 多次连接失败，请检查服务状态")
