"""分析工具模块"""
import re
from user_agents import parse


def get_client_ip(request):
    """
    获取真实客户端IP地址（支持Nginx等代理）
    
    Args:
        request: Django request对象
    
    Returns:
        str: 客户端IP地址
    """
    # 从X-Real-IP获取（Nginx常用）
    ip = request.META.get('HTTP_X_REAL_IP')
    if ip:
        return ip
    
    # 从X-Forwarded-For获取（多级代理）
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        # X-Forwarded-For可能包含多个IP，第一个是真实客户端IP
        ip = x_forwarded_for.split(',')[0].strip()
        return ip
    
    # 最后使用REMOTE_ADDR（直接连接时）
    return request.META.get('REMOTE_ADDR')


def get_device_type(user_agent_string):
    """
    根据 User-Agent 字符串获取设备类型
    
    Args:
        user_agent_string (str): 用户代理字符串
    
    Returns:
        str: 设备类型（桌面端、移动端、平板端）
    """
    if not user_agent_string:
        return "未知"
    
    user_agent = parse(user_agent_string)
    
    if user_agent.is_mobile:
        return "移动端"
    elif user_agent.is_tablet:
        return "平板端"
    elif user_agent.is_pc:
        return "桌面端"
    else:
        return "其他"


def get_region_from_ip(ip_address):
    """
    根据 IP 地址获取模拟地区信息
    
    Args:
        ip_address (str): IP 地址
    
    Returns:
        str: 地区信息
    """
    if not ip_address:
        return "未知"
    
    # 基于 IP 地址生成固定的地区信息
    # 使用哈希函数确保相同 IP 地址总是返回相同的地区
    import hashlib
    ip_hash = hashlib.md5(ip_address.encode()).hexdigest()
    hash_int = int(ip_hash[:8], 16)
    
    # 地区列表
    regions = [
        "北京", "上海", "广州", "深圳", "杭州",
        "成都", "武汉", "西安", "南京", "重庆",
        "天津", "苏州", "郑州", "长沙", "沈阳",
        "江西"
    ]
    
    # 根据哈希值选择地区
    region_index = hash_int % len(regions)
    return regions[region_index]


def parse_user_agent(user_agent_string):
    """
    解析 User-Agent 字符串，获取详细的设备信息
    
    Args:
        user_agent_string (str): 用户代理字符串
    
    Returns:
        dict: 包含设备信息的字典
    """
    if not user_agent_string:
        return {
            "device_type": "未知",
            "browser": "未知",
            "os": "未知"
        }
    
    user_agent = parse(user_agent_string)
    
    return {
        "device_type": get_device_type(user_agent_string),
        "browser": f"{user_agent.browser.family} {user_agent.browser.version_string}",
        "os": f"{user_agent.os.family} {user_agent.os.version_string}"
    }
