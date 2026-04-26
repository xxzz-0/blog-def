# test_rabbitmq_docker_final.py
import pika
from dotenv import load_dotenv
import os

# 加载 .env 配置（和 Docker 启动参数保持一致）
load_dotenv()

# 核心配置（Docker 启动时已通过 -e 参数创建好）
config = {
    'host': os.getenv('RABBITMQ_HOST', '192.168.142.132'),
    'port': int(os.getenv('RABBITMQ_PORT', 5672)),
    'user': os.getenv('RABBITMQ_USER', 'admin'),
    'password': os.getenv('RABBITMQ_PASS', '123456'),
    'vhost': os.getenv('RABBITMQ_VHOST', '/blog')
}


def test_rabbitmq_connection():
    """仅验证 AMQP 业务连接（跳过 15672 API）"""
    print(f"🔧 测试 Docker RabbitMQ 业务连接（{config['host']}:{config['port']}）...")
    try:
        # 创建凭证（Docker 已预创建 admin 用户）
        credentials = pika.PlainCredentials(config['user'], config['password'])

        # 建立 AMQP 连接（核心业务端口 5672）
        connection = pika.BlockingConnection(pika.ConnectionParameters(
            host=config['host'],
            port=config['port'],
            virtual_host=config['vhost'],
            credentials=credentials,
            heartbeat=60,
            blocked_connection_timeout=15  # 延长超时时间
        ))

        # 创建通道，测试权限（验证能正常操作队列）
        channel = connection.channel()
        channel.queue_declare(
            queue='blog_test_queue',
            durable=False,
            auto_delete=True
        )

        # 关闭连接
        connection.close()

        # 成功提示
        print("🎉 Docker RabbitMQ 业务连接成功！")
        print("✅ 核心信息：")
        print(f"  - 地址：{config['host']}:{config['port']}")
        print(f"  - 虚拟主机：{config['vhost']}")
        print(f"  - 用户：{config['user']}")
        print("\n💡 重要：Celery 仅需此连接即可运行异步/定时任务，15672 端口不影响核心功能！")

    except Exception as e:
        print(f"❌ 连接失败：{str(e)}")
        print("\n💡 最后排查步骤：")
        print("1. Windows 执行：Test-NetConnection 192.168.142.132 -Port 5672")
        print("2. CentOS 执行：docker exec rabbitmq rabbitmqctl list_users（确认 admin 用户存在）")
        print("3. 检查 .env 配置是否和 Docker 启动参数一致（用户/密码/虚拟主机）")


if __name__ == '__main__':
    test_rabbitmq_connection()