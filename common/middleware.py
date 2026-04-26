"""通用中间件 - 请求耗时、日志记录"""
import time
import logging

logger = logging.getLogger('common.middleware')


class RequestTimingMiddleware:
    """请求耗时监控中间件 - 记录慢请求"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # 记录请求开始时间
        start_time = time.time()

        # 执行视图逻辑
        response = self.get_response(request)

        # 计算耗时
        duration = time.time() - start_time

        # 处理中文路径编码问题
        try:
            path = request.path.encode('utf-8', errors='replace').decode('utf-8')
        except:
            path = request.path

        # 获取用户信息
        user_id = request.user.id if request.user.is_authenticated else 'anon'

        # 慢请求（>1秒）记录警告日志
        log_message = f"请求完成: {request.method} {path} 耗时: {duration:.2f}秒 用户: {user_id} 状态码: {response.status_code}"
        print(log_message)
        if duration > 1:
            logger.warning(log_message)
        else:
            logger.info(log_message)

        return response