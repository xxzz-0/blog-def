# init_redis.py
import redis
from dotenv import load_dotenv
import os

# 加载 .env 配置
load_dotenv()


def init_redis():
    """初始化 Redis：适配已设密码/未设密码两种场景"""
    # 提取配置
    redis_host = os.getenv('REDIS_HOST')
    redis_port = int(os.getenv('REDIS_PORT'))
    redis_pass = os.getenv('REDIS_PASS')
    cache_db = int(os.getenv('REDIS_DB_CACHE'))
    celery_db = int(os.getenv('REDIS_DB_CELERY'))

    # 定义 Redis 连接参数
    redis_params = {
        'host': redis_host,
        'port': redis_port,
        'db': 0,
        'decode_responses': True,
        'socket_timeout': 5  # 连接超时时间
    }

    r = None
    try:
        # 场景 1：先尝试带密码连接（Redis 已设密码）
        if redis_pass:
            redis_params['password'] = redis_pass
            try:
                r = redis.Redis(**redis_params)
                # 验证连接（执行 ping 命令）
                r.ping()
                print(f"✅ Redis 带密码连接成功")
            except redis.exceptions.AuthenticationError:
                # 场景 2：密码错误，尝试不带密码连接（Redis 未设密码）
                del redis_params['password']
                r = redis.Redis(**redis_params)
                r.ping()
                print(f"✅ Redis 不带密码连接成功，开始设置密码")
                # 设置新密码
                r.config_set('requirepass', redis_pass)
                # 重新带密码连接
                redis_params['password'] = redis_pass
                r = redis.Redis(**redis_params)
                r.ping()
                print(f"✅ Redis 密码设置成功")
        else:
            # 场景 3：未配置密码，直接连接
            r = redis.Redis(**redis_params)
            r.ping()
            print(f"✅ Redis 无密码连接成功（生产环境建议设置密码）")

        # 验证缓存库
        r.select(cache_db)
        r.set('init:cache', 'success', ex=3600)  # 设置过期时间1小时
        print(f"✅ Redis 缓存库（DB{cache_db}）初始化成功")

        # 验证 Celery 库
        r.select(celery_db)
        r.set('init:celery', 'success', ex=3600)
        print(f"✅ Redis Celery 库（DB{celery_db}）初始化成功")

        # 开启持久化（生产环境建议）
        if r:
            r.config_set('save', '900 1 300 10 60 10000')
            r.config_set('appendonly', 'yes')
            print(f"✅ Redis 持久化配置完成")

    except redis.exceptions.ConnectionError:
        print(f"❌ Redis 连接失败：请检查 {redis_host}:{redis_port} 是否可访问")
    except redis.exceptions.AuthenticationError:
        print(f"❌ Redis 认证失败：请检查 .env 里的 REDIS_PASS 是否正确")
    except Exception as e:
        print(f"❌ Redis 初始化失败：{str(e)}")
    finally:
        if r:
            r.close()


if __name__ == '__main__':
    init_redis()