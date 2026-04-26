"""自定义异常处理 - 统一返回格式"""
from rest_framework.views import exception_handler
from rest_framework.response import Response
import logging

logger = logging.getLogger('common.exceptions')


def custom_exception_handler(exc, context):
    """
    统一异常返回格式：
    {
        "code": 状态码,
        "msg": 错误信息,
        "data": 附加数据（可选）
    }
    """
    # 调用DRF默认异常处理
    response = exception_handler(exc, context)

    # 服务器内部错误（未捕获的异常）
    if response is None:
        logger.error(f"服务器内部错误: {str(exc)}", exc_info=True)
        return Response(
            {"code": 500, "msg": "服务器内部错误，请稍后重试", "data": None},
            status=500
        )

    # 格式化DRF返回的异常
    result = {
        "code": response.status_code,
        "msg": response.data.get("detail") or "请求失败",
        "data": response.data if "detail" not in response.data else None
    }

    # 记录异常日志
    request = context.get('request')
    logger.warning(
        f"请求异常: {request.method if request else 'UNKNOWN'} {request.path if request else 'UNKNOWN'} "
        f"状态码: {response.status_code} 错误信息: {result['msg']}"
    )

    return Response(result, status=response.status_code)