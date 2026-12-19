# AlwaysHealthy

基于 LangGraph 的健康评估与管理平台。用户在对话里给出身体数据，系统抽取画像、跑规则引擎做五维风险评估、生成可执行的改善计划，并在计划周期内跟进打卡。

## 附件识别与档案更新

个人中心的「体检资料」支持上传 PDF、Word（docx）、Excel（xlsx）、JPG、PNG、WEBP，单文件 ≤ 10MB：

- 文本类（PDF/Word/Excel）直读文字层；PDF 是扫描件、或直接传图片时，交多模态云模型转写文字。
- 再用 LLM 从文字里结构化抽出健康指标（血压、血糖、血脂等）和基础档案字段（身高、体重、腰围、性别、出生日期、职业）。抽取结果按 `METRIC_DEFS` / `PROFILE_FIELD_DEFS` 做范围与格式校验，模型只抽文中明确出现的值，不补造。
- 识别结果先在页面逐项列出，用户勾选确认后才写入：指标进指标记录 `health_metric_records`，档案字段更新基础档案 `health_profiles` 并递增 `profile_version`。不确认不写。

模型配置：文本抽取用 `LLM_*`（DeepSeek）；图片与扫描件另需 `VISION_BASE_URL` / `VISION_API_KEY` / `VISION_MODEL`（OpenAI 兼容的多模态端点，如通义 qwen-vl）。`VISION_*` 留空则图片类只保存不识别；`LLM_*` 留空则文本类回落到正则抽取且不调外部模型。

## 可穿戴设备

设备来源按 `docs/rules/wearable.md` 分四类：华为 Health Kit 云侧、小米运动健康云、标准蓝牙设备（Web Bluetooth）、文件导入。四类各走各的通道，`provider` 分别取 `huawei` / `xiaomi` / `bluetooth` / `file`，不得互相冒充；设备台账进 `wearable_devices`，OAuth 令牌只留 `wearable_bindings`。

设备接入全部收在指标趋势页，个人中心不再出现绑定入口。趋势页顶部可按来源切换：

| 来源 | 当前行为 |
|---|---|
| 华为 | 授权、同步步数、解绑三件事可走通，只读基础步数 |
| 小米 | 未填 `XIAOMI_*` 时显示「未配置」并说明缺哪个变量，不出现授权按钮 |
| 蓝牙 | 只在支持 Web Bluetooth 的浏览器出现配对入口，不支持就直说，不放假按钮 |
| 文件导入 | 走 `POST /wearables/bluetooth/ingest` 同一落库通道，按 `measured_at` 去重 |

端点清单见 `docs/rules/wearable.md` 的「端点」一节，共四组：华为 5 个、小米 2 个、蓝牙 1 个、设备台账与确认 4 个。

华为渠道走 Health Kit 云侧 OAuth2 授权码模式，只读取用户授权的**基础步数**（scope `https://www.huawei.com/healthkit/step.read`）。心率、睡眠属于高阶数据，个人开发者账号申请不到，当前不请求、不展示、不伪造；读取通道仍保留在 `WearableDataAdapter` 形状里。

1. 在华为开发者联盟创建应用，开通 Health Service Kit，申请「步数」读权限。回调地址填 `HUAWEI_REDIRECT_URI` 的值，必须与部署配置完全一致。
2. 在 `deployment/.env` 填 `HUAWEI_CLIENT_ID`、`HUAWEI_CLIENT_SECRET`，按需改 `HUAWEI_REDIRECT_URI` 与 `HUAWEI_FRONTEND_REDIRECT`，然后 `docker compose -f deployment/docker-compose.yml up -d --build`。
3. 用户端 `8087` 进入指标趋势页，点「绑定华为手表」，在华为页面同意授权，回跳后点「同步步数」。步数按天汇总写入指标表，状态是 `pending`，只进趋势图，不进入评估快照。
4. 解绑只删除绑定行与加密令牌，已同步的步数记录保留。access/refresh token 用 `JWT_SECRET` 派生的密钥加密存储，不写日志、不进审计、不回前端；没有凭据时页面显示「未配置」，不会出现可点的绑定按钮。

设备读数一律 `pending`，用户在趋势页逐日确认后才转 `user_confirmed` 并进入评估快照。不提供「全部确认」。

`HUAWEI_WAF_COOKIE` 只在部分网络环境下需要，通常留空。步数同步窗口默认 7 天，由 `HUAWEI_SYNC_DAYS` 控制。

华为开发者联盟通常要求回调地址是已登记且可访问的地址，本机 `127.0.0.1` 往往不能直接登记。真实联调时把 `HUAWEI_REDIRECT_URI` 与 `HUAWEI_FRONTEND_REDIRECT` 改成同一个可访问域名（或内网穿透地址），并保证从华为授权页能访问到后端 8089 的回调路径。

## 目录

```
backend/           FastAPI 服务、LangGraph 主图、规则引擎、迁移
frontend/          Vue3 前端，独立静态容器部署（Dockerfile + serve）
knowledge/         检索用健康知识语料
deployment/        docker compose 与备份脚本
docs/              模块规则与影响分析
```

## 本地启动

后端依赖 Python 3.13。

```bash
cd backend
python -m venv ../.venv
../.venv/Scripts/activate          # Windows
pip install -r requirements.txt
cp .env.example .env               # 填 LLM_API_KEY
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`.env.example` 指向 Postgres。只想先跑通流程的话，把 `DATABASE_URL` 改成 `sqlite+aiosqlite:///./alwayshealthy.db`，`CHECKPOINTER` 改成 `memory`，就不需要起数据库。

前端：

```bash
cd frontend
npm install
npm run dev                        # 开发态热更新，Vite 把 /api 与 /health 代理到 5177
```

生产构建由 `frontend/Dockerfile` 在镜像里完成（`npm ci && npm run build`，产物由 serve 托管），本地不必手动 `npm run build`。

前后端在 Docker 里是分离部署：前端容器一个镜像跑两个门户，用户端映射 8087、管理员端映射 8088；后端容器映射 8089（本地调试为用户端 5175、管理员端 5176、后端 5177）。构建前端时用构建参数 `VITE_API_ORIGIN` 指定后端源（默认 `http://127.0.0.1:8089`，不要带 `/api/v1`），后端 `CORS_ORIGINS` 同时放行 8087 与 8088 两个源。普通接口、SSE、鉴权头像、文件下载和报告导出共用这一配置。手动构建独立产物时，把 `frontend/.env.example` 复制成 `frontend/.env` 并填 `VITE_API_ORIGIN` 即可；要出管理员门户则额外用 `VITE_PORTAL=admin npx vite build --outDir dist-admin`。

## 环境变量

关键项见 `backend/.env.example`。

- `DATABASE_URL`：默认 sqlite，换 Postgres 时改成 `postgresql+asyncpg://...`
- `CHECKPOINTER`：`memory` 或 `postgres`，后者需要 `DATABASE_URL` 指向 Postgres
- `LLM_API_KEY`：DeepSeek 兼容接口密钥，留空时降级到规则回答
- `VISION_API_KEY` / `VISION_BASE_URL` / `VISION_MODEL`：多模态云模型，图片与扫描件识别用；DeepSeek 文本模型读不了图，这条通道独立配置，留空则图片类只保存不识别
- `HUAWEI_CLIENT_ID` / `HUAWEI_CLIENT_SECRET`：华为 Health Kit 云侧应用凭据，留空则个人中心显示「未配置」，不发起授权也不生成演示数据
- `HUAWEI_REDIRECT_URI` / `HUAWEI_FRONTEND_REDIRECT`：华为回跳后端与后端回跳用户端的地址，必须与华为开发者联盟登记的回调一致
- `HUAWEI_SCOPE`：授权范围，默认只申请基础步数 `https://www.huawei.com/healthkit/step.read`；心率、睡眠需企业资质，当前不申请
- `HUAWEI_WAF_COOKIE` / `HUAWEI_SYNC_DAYS`：部分网络需要的 WAF Cookie 与步数同步窗口，通常分别留空与 7
- `EMBEDDING_BACKEND`：`keyword` 走本地 TF-IDF，`bge` 走 BGE-M3 加 Chroma
- `CORS_ORIGINS`：前端两个门户的源，默认放行 `http://localhost:8087`、`http://127.0.0.1:8087`（用户端）与 `http://localhost:8088`、`http://127.0.0.1:8088`（管理员端）
- `VITE_API_ORIGIN`：前端容器构建时写进产物的后端源，默认 `http://127.0.0.1:8089`

切到 `bge` 之前先装可选依赖，首次启动会下载模型权重并建索引：

```bash
pip install -r requirements-vector.txt
```

## 测试

```bash
cd backend
pytest                             # 单元测试加接口流测试
python smoke_check.py              # 端到端冒烟，打印每一步的状态
```

```bash
cd frontend
npm test                           # vitest，跑 src 下的 *.spec.ts
npm run type-check                 # vue-tsc，spec 文件一并检查
npm run build                      # 独立产物，docker 构建时也会跑
```

后端测试用 SQLite，每次会话从空库起，不需要 Postgres。前端测试环境是 happy-dom，不依赖浏览器。

`backend/tests/contract/` 直接读 `frontend/src/api/types.ts`，比字段名：前端声明过的字段，后端模型必须有。改 `types.ts` 或 `app/schemas/` 时它会先红。

`.github/workflows/ci.yml` 在每次 push 与 PR 上跑同样这两组命令，后端用 Python 3.13（与镜像基础版本一致），前端用 Node 22（vitest 5 要求 ^22.12.0）。

## 部署

### 一键部署（Docker 已就绪）

前提只有两个：Docker 引擎在跑（`docker info` 能返回版本号），以及 `deployment/.env` 里的 `JWT_SECRET` 已填。前端构建、数据库迁移、知识库同步都在镜像里自动完成，不需要本地装 Python/Node，也不用先 `npm run build`。

```bash
# 仓库根目录；已有 .env 就跳过第一行，别把填好的密钥覆盖掉
test -f deployment/.env || cp deployment/.env.example deployment/.env
# 编辑 deployment/.env 填 JWT_SECRET（必填，compose 会校验）
docker compose -f deployment/docker-compose.yml up -d --build
```

PowerShell 里第一行换成 `if (-not (Test-Path deployment/.env)) { Copy-Item deployment/.env.example deployment/.env }`。生成密钥：

```bash
python -c "import secrets; print(secrets.token_urlsafe(36))"
```

compose 会自动读同目录的 `deployment/.env`，不用额外 `--env-file`。`--build` 触发两个镜像的构建：后端 `python:3.13-slim` 镜像（启动先 `alembic upgrade head` 再起 uvicorn，监听容器内 8080），前端 `node:22-alpine` 镜像（`npm ci` 后分别用 `VITE_PORTAL=user`、`VITE_PORTAL=admin` 构建出 `dist` 与 `dist-admin` 两份产物，各由一个 serve 进程托管在容器内 8085 与 8086）。后端容器映射宿主机 **8089**，前端容器映射宿主机 **8087（用户端）和 8088（管理员端）**。首次构建视网络而定，通常 5–10 分钟；慢网下光 Python 依赖（PyMuPDF 等）就可能拖到几十分钟，重建时已装好的层走缓存会快很多。

后端构建默认走清华 PyPI 镜像（`PIP_INDEX_URL`），避免 `pypi.org` 超时。能直连官方源时在 `deployment/.env` 把它改成 `https://pypi.org/simple` 即可，不影响运行期。

检查与访问：

```bash
docker compose -f deployment/docker-compose.yml ps   # postgres / redis / backend 都 healthy
curl http://127.0.0.1:8089/health/live              # 200
```

用户端在 `http://127.0.0.1:8087`，管理员端在 `http://127.0.0.1:8088`，接口在 `http://127.0.0.1:8089`，接口文档在 `http://127.0.0.1:8089/api/docs`。容器只绑 127.0.0.1，不对局域网开放。前端构建时把 `VITE_API_ORIGIN`（默认 `http://127.0.0.1:8089`）写进产物，后端 `CORS_ORIGINS` 默认放行 8087 与 8088，改端口要三处（compose 端口映射、VITE_API_ORIGIN、CORS_ORIGINS）同步改。

Windows 下也有现成的一键脚本，额外兜住「找 `docker.exe`、引擎没起就拉起 Docker Desktop、首次生成 `.env`」：

```powershell
.\deployment\scripts\start.ps1              # 起
.\deployment\scripts\start.ps1 -Vector      # 带 chroma，用 bge 检索时
.\deployment\scripts\start.ps1 -Down        # 停
```

| 目的 | 命令 |
| --- | --- |
| 看后端日志 | `docker compose -f deployment/docker-compose.yml logs -f backend` |
| 改了代码后重建 | `docker compose -f deployment/docker-compose.yml up -d --build` |
| 只改了 `.env` | `docker compose -f deployment/docker-compose.yml up -d`（重建容器，镜像不用重编） |
| 停止并保留数据 | `docker compose -f deployment/docker-compose.yml down` |
| 停止并删库（危险） | 上面加 `-v`，连命名卷一起删 |

`LLM_API_KEY` 留空时降级到规则回答、不调外部模型；要接 DeepSeek 就填进 `deployment/.env` 再 `up -d`。图片与扫描件识别另需 `VISION_API_KEY` / `VISION_BASE_URL` / `VISION_MODEL`，不填则这类文件只保存不识别。`EMBEDDING_BACKEND=bge` 时还要带 `--profile vector`（或 `start.ps1 -Vector`）把 chroma 拉起来。

### 管理员登录与注册

前端出两份互相独立的产物，跑在同一前端容器的两个端口：**用户端 `http://127.0.0.1:8087`**、**管理员端 `http://127.0.0.1:8088`**。管理员端由 `VITE_PORTAL=admin` 单独构建，只收录 `/admin` 与 `/login` 两条路由，用户端那些页面（健康首页、智能助手、评估等）在这份产物里根本不存在，用浏览器手输 URL 也进不去；反过来用户端产物里没有 `/admin` 路由，管理员入口也不会出现。这是物理隔离，不是把按钮藏起来。

管理员在 `8088` 的登录页只有管理员一个身份，没有「用户登录 / 管理员登录」选项卡；用户端 `8087` 也只有用户身份。只有本地单站开发（`VITE_PORTAL` 不设或 `auto`）才是一个页面带两个选项卡、登录后按身份分流到 `/` 或 `/admin`——这是开发便利，不是部署形态。

管理员账号从 `8088` 登录页点「管理员注册」创建，注册时要填**再次确认密码、算术图形验证码和管理员邀请码**。普通用户注册在 `8087`，同样需要确认密码并完成验证码；验证码由后端签发，5 分钟内有效且只能使用一次：

1. 在 `deployment/.env` 设置 `ADMIN_REGISTRATION_CODE`（`.env.example` 里有演示值，正式演示前请换成不易猜的值）；
2. `docker compose -f deployment/docker-compose.yml up -d` 让配置生效（只改 `.env` 不用重新 build）；
3. 在管理员注册表单里输入同一个值。

`ADMIN_REGISTRATION_CODE` 留空 = 不开放管理员自助注册，这是安全默认值。已有 `role=admin` 的账号可直接在 `8088` 登录；普通账号若经单站开发态的管理员通道登录会被后端拒绝（403「该账号不是管理员」），身份校验在后端 `expected_role`，不是前端说了算。本地开发时把同一个变量写进 `backend/.env` 即可。

对应接口：`POST /api/v1/auth/register` 的 `role` / `admin_code`，`POST /api/v1/auth/login` 的 `expected_role`；管理页读 `GET /health/services` 与 `GET /api/v1/security/incidents`，两者仍由后端 `admin_user` 依赖按库里的 role 把关，前端路由守卫只是少跑一趟，不是权限边界。

### 后台管理系统

项目必须交付后台管理系统，前端入口是 `/admin`，完整规则见 `docs/rules/admin-console.md`。它管账号与平台安全，不查健康数据：

| 模块 | 能力 |
| --- | --- |
| 服务状态 | 断点存储、检索通道、模型接口、工作流加载状态 |
| 账号与角色 | 分页列出账号元数据，可把 `user` 与 `admin` 互转；禁止改自己的角色、禁止把最后一个管理员降权 |
| 安全事件 | 查看登录连续失败事件，把 `open` 处置为 `resolved` |
| 审计 | 角色变更与事件处置都写一条 `security_audit_logs` |

新增管理接口统一挂 `/api/v1/admin/*` 并依赖 `admin_user`；已有的 `/health/services`（app 根路径）与 `/security/incidents` 是历史路径，保留但同样受 `admin_user` 保护。管理响应只含账号元数据与安全事件，不含健康档案、评估、计划、报告、打卡或上传文件。

具体接口：`GET /api/v1/admin/users`（分页）、`PATCH /api/v1/admin/users/{id}/role`、`POST /api/v1/admin/incidents/{id}/resolve`。角色变更禁止改自己的角色、禁止把最后一个管理员降权；事件处置只允许 `open -> resolved` 且重复点击不报错。两个写操作都留一条审计。

`AGENTS.md` 第 2 节和 `docs/rules/plan-and-checkin.md` 里的「没有后台调度」只说提醒不靠 APScheduler 之类的定时任务，与这套后台管理系统无关。

### 首次安装 Docker Desktop（Windows）

安装包放在 `E:\Docker\installer`，程序目录与镜像数据都放 E 盘：

```powershell
cd deployment\scripts
.\fetch-installer.ps1              # 下载安装包，中断后重跑会续传

# 管理员 PowerShell
.\install-docker.ps1
```

脚本调用安装器时带 `--installation-dir=E:\Docker\Docker` 和 `--wsl-default-data-root=E:\Docker\data`，所以镜像、数据卷、WSL 磁盘都不占 C 盘。没装 WSL2 时脚本会先装并发提示，重启后再跑一次。

安装结束不会立刻有 `ext4.vhdx`，那个文件要等 Docker Desktop 第一次启动、初始化 WSL 发行版时才建出来。安装完的**当前终端**认不到 `docker` 命令，PATH 要新开终端才刷新——这时用 `start.ps1` 兜底，它先按 PATH 找 `docker`，找不到再去 `-InstallDir`（默认 `E:\Docker\Docker`）下取 `resources\bin\docker.exe`；新开终端后直接敲上面的 `docker compose` 即可。

`start.ps1` 在引擎未就绪时会启动 Docker Desktop 并最多等五分钟，首次初始化 WSL 会慢一些。`auth.docker.io` 在部分网络下连不上、构建停在拉基础镜像时，先跑 `.\pull-base-images.ps1`，它从镜像站取回四个基础镜像再打回原始标签，构建就只走本地。

第一次运行会把 `.env.example` 复制成 `.env` 并中断，填好 `JWT_SECRET` 再跑。

### 数据与备份

compose 里 postgres、redis、backend 常开，chroma 在 `vector` profile 下按需拉起。日志按 10MB 三份轮转。

数据分两处：

| 内容 | 位置 | 说明 |
| --- | --- | --- |
| 数据库与向量索引 | 命名卷，随 WSL 数据盘 | 安装脚本已把 WSL 数据盘指到 `E:\Docker\data` |
| 上传件与导出报告 | `deployment/.env` 的 `STORAGE_DIR` | 默认 `../storage`，可直接改成 E 盘绝对路径 |

备份脚本 `scripts\backup.ps1` 默认写到仓库下 `backup_data`，换盘加参数：

```powershell
.\backup.ps1 -Target E:\Docker\backup
```

## 工程约束

改动前先看 `AGENTS.md`。权限校验、数据范围过滤、消息加密属于大动脉，动之前要写影响分析。验证记录在 `MEMORY.md`。
