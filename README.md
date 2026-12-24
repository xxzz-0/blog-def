# Blog Backend

基于 **Django 4.2 + Django REST Framework** 的博客后端，包含文章、评论、通知、用户、文件管理、系统设置，以及一套完整的 **RAG 知识问答**链路。

前端项目位于同级目录 `../vue3-project`，前后端通过 `/api` 交互。

## 功能概览

| 模块 | 能力 |
|---|---|
| 用户 | 手机号登录/注册、短信验证码、JWT HttpOnly Cookie、Token 刷新、改密、找回密码、注销、头像 |
| 文章 | 分类、增删改查、草稿、审核、置顶、私密密码、定时发布、点赞/收藏/阅读记录、搜索、归档 |
| 评论 | 树形评论、点赞、举报、审核、单日同文章唯一评论约束 |
| 通知 | 站内通知、未读数、全部已读、邮件验证 |
| 文件 | 图片上传、资源列表、批量删除 |
| 系统 | 站点基础信息、注册/评论/安全/上传/邮件配置、违规词、仪表盘统计 |
| RAG | 混合检索、重排、流式问答、会话持久化、写作建议、EGRC 证据门控 |
| 工程化 | Redis 缓存、接口限流、Celery 异步任务、Docker Compose、GitHub Actions、pytest 门禁 |

## 技术栈

- **Web**：Django 4.2、DRF 3.15、SimpleJWT、drf-spectacular
- **数据库**：MySQL 8.0
- **缓存 / 队列**：Redis 7、RabbitMQ、Celery 5.3、django-celery-beat
- **搜索**：Haystack + Whoosh
- **RAG 外部服务**：BGE-M3 Embedding、Qdrant、Ollama
- **部署**：Docker Compose、Gunicorn、Nginx
- **测试**：pytest、pytest-django

Django 容器只负责 RAG 流程编排，不加载模型，通过 HTTP 调用外部 AI 服务，避免在容器中安装 torch/transformers 等重依赖。

## 架构

```mermaid
flowchart LR
    B[Browser] --> N[Nginx]
    N --> V[Vue 3 前端]
    N --> D[Django / Gunicorn]
    D --> M[(MySQL)]
    D --> R[(Redis)]
    D --> MQ[(RabbitMQ)]
    MQ --> C[Celery Worker]
    C --> M
    D --> Q[(Qdrant)]
    D --> E[Embedding 服务]
    D --> O[Ollama]
```

### RAG 问答链路

```mermaid
sequenceDiagram
    participant U as 用户
    participant D as Django
    participant E as Embedding
    participant Q as Qdrant
    participant O as Ollama

    U->>D: POST /api/rag/ask/stream/
    D->>E: 问题编码
    E-->>D: dense + sparse 向量
    D->>Q: dense + sparse 混合检索
    Q-->>D: TopK 文档
    D->>D: 重排并截取 final_top_k
    D->>O: 上下文 + 历史 + 问题
    O-->>D: 流式 token
    D-->>U: NDJSON 事件流
```

## 目录结构

```text
blog/
├── apps/
│   ├── article/         # 文章、分类、点赞、收藏、搜索、归档
│   ├── comment/         # 评论、回复、点赞、举报
│   ├── common/          # 违规词、仪表盘统计
│   ├── file/            # 图片资源管理
│   ├── notification/    # 站内通知、邮件
│   ├── rag/             # RAG 编排、检索、重排、流式生成、会话
│   ├── system/          # 系统设置
│   └── user/            # 用户、登录、JWT、短信验证码
├── blog_project/        # Django 配置、根路由、WSGI
├── nginx/               # 内网 Nginx 配置
├── scripts/             # 运维/初始化脚本
├── utils/               # 通用工具
├── docker-compose.yml
├── Dockerfile
├── manage.py
├── pytest.ini
├── requirements.txt
└── .env.example
```

## 快速开始

### 方式一：Docker Compose（推荐）

```bash
cp .env.example .env
# 编辑 .env，至少修改 SECRET_KEY、DB_PASS、RABBITMQ_PASS、邮箱等
docker compose up -d --build
docker compose ps
```

后端启动时会自动执行数据库迁移和静态文件收集。健康检查：

```bash
curl -i http://127.0.0.1:8080/api/check-login/
```

创建管理员：

```bash
# Django 内置命令（按提示输入手机号和密码）
docker compose exec backend python manage.py createsuperuser
```

也可以直接向数据库写入超级管理员：

```bash
docker compose exec backend python scripts/create_superuser_sql.py \
  --phone 13800138000 \
  --password "Admin@123456" \
  --execute
```

> 该脚本会写入 `is_staff=1`、`is_superuser=1` 的账号；如果手机号已存在，会提升并重置密码。首次登录后请立即修改密码。

### 方式二：本机运行

```bash
python -m venv .venv

# Windows
.\.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
copy .env.example .env   # Linux 使用 cp
```

本机运行时，把 `.env` 中的服务地址改成 `127.0.0.1`：

```dotenv
DB_HOST=127.0.0.1
REDIS_HOST=127.0.0.1
RABBITMQ_HOST=127.0.0.1
QDRANT_HOST=127.0.0.1
EMBEDDING_HOST=http://127.0.0.1:8000
OLLAMA_HOST=http://127.0.0.1:11434
```

然后执行：

```bash
python manage.py migrate
python manage.py runserver
```

不启动 Embedding/Qdrant/Ollama 时，博客基础功能可正常使用，但 `/api/rag/` 问答不可用。

## 环境变量

完整示例见 [.env.example](.env.example)。

| 变量 | 说明 |
|---|---|
| `SECRET_KEY` | Django 密钥，生产环境必须更换 |
| `DEBUG` | 生产环境设为 `False` |
| `ALLOWED_HOSTS` | 允许的域名/IP，逗号分隔 |
| `FRONTEND_HOST` | 前端地址，用于邮件链接等 |
| `DB_HOST` / `DB_PORT` / `DB_USER` / `DB_PASS` / `DB_NAME` | MySQL 连接信息 |
| `REDIS_HOST` / `REDIS_PORT` / `REDIS_PASS` | Redis 连接信息 |
| `RABBITMQ_*` | Celery Broker 连接信息 |
| `JWT_ACCESS_HOURS` / `JWT_REFRESH_DAYS` | Token 有效期 |
| `EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | 邮件服务 |
| `ALIBABA_CLOUD_*` | 阿里云短信，未启用可留空 |
| `RAG_COLLECTION_NAME` | Qdrant 集合名 |
| `RAG_RETRIEVAL_TOP_K` | 混合检索召回数量 |
| `RAG_FINAL_TOP_K` | 重排后送入生成模型的块数 |
| `RERANK_ENABLED` | 是否启用 BGE Reranker |
| `QDRANT_HOST` / `QDRANT_PORT` | Qdrant 地址 |
| `EMBEDDING_HOST` | BGE-M3 Embedding 服务地址 |
| `OLLAMA_HOST` / `OLLAMA_MODEL` | Ollama 地址与生成模型 |
| `EGRC_ENABLED` | 证据门控拒答校准开关；对照实验时设为 `false` |
| `FLARE_CONFIDENCE_THRESHOLD` | FLARE 触发阈值，默认 `-1.0` 表示不触发 |

## 数据库与管理员

```bash
# 执行迁移
python manage.py migrate

# 查看迁移状态
python manage.py showmigrations

# 创建 Django 超级管理员
python manage.py createsuperuser
```

系统设置默认值在 [apps/system/defaults.py](apps/system/defaults.py) 中维护；迁移 `0002_seed_default_settings` 会在数据库为空时自动写入站点名称、副标题、描述、版权和联系方式。

如果 `/api/settings/` 返回空对象，通常是 `blog_setting` 表没有数据：

```bash
python manage.py migrate system
```

然后重启后端。

## API 文档

启动后访问：

- Swagger UI：`/api/docs/`
- OpenAPI Schema：`/api/schema/`
- Redoc：`/api/redoc/`

常用接口：

| 接口 | 说明 |
|---|---|
| `POST /api/user/login/` | 登录 |
| `POST /api/user/users/register/` | 注册 |
| `POST /api/user/sms-code/<action>/` | 发送验证码 |
| `GET /api/articles/` | 文章列表 |
| `GET /api/articles/<id>/` | 文章详情 |
| `GET /api/categories/` | 分类列表 |
| `GET /api/settings/` | 站点设置 |
| `POST /api/rag/ask/` | 非流式 RAG 问答 |
| `POST /api/rag/ask/stream/` | 流式 RAG 问答（NDJSON） |
| `GET /api/rag/sessions/` | RAG 会话列表 |

RAG 请求支持 `eval_mode` 参数，用于评估实验；HyDE、FLARE 目前只在非流式评估链路中透传，普通流式问答不接收这两个参数。

## 测试

测试使用 `blog_project.test_settings`，数据库和缓存全部内存化，不依赖 MySQL/Redis：

```bash
# 本机
pytest -v

# Docker
docker compose run --rm --no-deps -T backend python -m pytest -v
```

CI 中 pytest 是部署门禁：任何用例失败都不会继续重启容器。

## 部署

后端通过 GitHub Actions 部署到 132 的自托管 Runner：

1. push 到 `cc-dev`
2. Runner 拉取 `/opt/blog_vue` 最新代码
3. 构建后端镜像
4. 运行 pytest 门禁
5. `docker compose up -d --build`
6. 访问 `http://127.0.0.1:8080/api/check-login/` 做健康检查

工作流文件：[.github/workflows/deploy.yml](.github/workflows/deploy.yml)

拉代码使用 GitHub Actions 自带的 `GITHUB_TOKEN`，不依赖服务器上的 `~/.git-credentials`，因此不会出现凭据过期或 `credential store: Device or resource busy` 的问题。

部署目录 `/opt/blog_vue` 应只用于部署，不要直接修改其中的代码；工作流会执行 `git reset --hard FETCH_HEAD` 覆盖已跟踪文件。

## 常见问题

| 现象 | 排查方向 |
|---|---|
| `Invalid username or token` / `credential store busy` | 使用 `GITHUB_TOKEN` 或有效 PAT/SSH Deploy Key，不要使用 GitHub 密码；清理服务器上的旧凭据 |
| `/api/settings/` 返回 `{}` | `blog_setting` 表为空，执行 `migrate system` 并重启后端 |
| 数据库连接失败 | 检查 `DB_HOST` 是否应为 `mysql`（Docker）或 `127.0.0.1`（本机） |
| RAG 请求超时 | 检查 `EMBEDDING_HOST`、`QDRANT_HOST`、`OLLAMA_HOST` 是否可达，模型是否已加载 |
| 静态文件/图片 404 | 确认已执行 `collectstatic`，并检查 Nginx 的 `/static`、`/media` 配置 |
| 登录后没有管理权限 | 确认用户 `is_staff=1`、`is_superuser=1`、`is_active=1`、`is_deleted=0` |

## 安全建议

- `.env` 不提交到 Git；生产环境更换 `SECRET_KEY`、数据库密码、邮箱授权码
- 生产环境设置 `DEBUG=False`，并配置 `ALLOWED_HOSTS`、`CORS_ALLOWED_ORIGINS`
- 不要将 Qdrant、Ollama、Embedding 服务直接暴露到公网
- 管理员首次登录后立即修改密码
- 对照组实验时将 `EGRC_ENABLED=false`，避免门控逻辑影响结果
- 上线前检查 `SECURE_SSL_REDIRECT`、Cookie Secure、HSTS 等安全配置

## 相关项目

- 前端：`../vue3-project`（Vue 3 + Vite + Element Plus）
- 前端开发：`npm run dev`
- 前端构建：`npm run build`
- 前端部署：将 `dist/` 同步到前端 Nginx 目录
