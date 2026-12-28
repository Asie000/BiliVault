# BiliVault

本地优先的 B 站字幕提取、归档与全文检索工具。

- 双通道字幕：优先抓取 B 站官方字幕 / AI 字幕；无字幕时可自动用本地 `faster-whisper` 转写（支持 NVIDIA CUDA 加速，失败自动回退 CPU int8）。
- 多来源导入：BV 号、视频链接（含分 P `?p=`）、`b23.tv` 短链（严格域名校验防 SSRF）、UP 主主页 / MID（后台分页展开最新投稿）、收藏夹、合集。
- 本地归档：Markdown（带时间戳跳转链接）+ SRT + ZIP 打包导出，SQLite FTS5（trigram 分词）全文搜索。
- 三种使用入口：Chrome MV3 浏览器扩展（侧边栏 + 网页悬浮按钮 + Cookie 一键同步）、Web 管理后台、FastAPI HTTP 接口。

## 目录结构

```text
backend/     FastAPI 后端（127.0.0.1:8765）、SQLite 数据库、Whisper 转写
extension/   Chrome MV3 扩展（TypeScript + esbuild，构建产物在 extension/dist）
web/         React + Vite + Tailwind Web 管理后台（127.0.0.1:5173）
data/        运行时数据（bilivault.db、cookies.json、api_token.txt、exports/、logs/）
```

## 快速开始

### 1. 后端（Python 3.10+）

```bash
cd backend
python -m venv .venv
# CPU 环境（纯 CPU 转写 / 仅用官方字幕）：
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# NVIDIA GPU（CUDA 12）环境，额外安装 CUDA 运行时库：
# .\.venv\Scripts\python.exe -m pip install -r requirements-gpu.txt
```

启动后端：双击根目录 `start_backend.bat`，或执行：

```bash
cd backend
.\.venv\Scripts\python.exe -m app.main
```

注意：`requirements.txt` 中的 `av` 必须 `<14`（PyAV >=14 移除了 faster-whisper 依赖的 `metadata_errors` 参数）。

### 2. 访问令牌（Token 鉴权）

后端启动时会自动生成随机 API Token 并打印在控制台，同时写入 `data/api_token.txt`（POSIX 下权限设为 `0600`）。除 `GET /api/health` 外所有 `/api/*` 接口都要求携带该 Token，防止本机恶意网页或其他浏览器扩展读取/篡改本地数据。

- **Web 后台**：首次打开或收到 `401` 时会弹出 Token 输入框，粘贴一次后保存在浏览器 `localStorage`。也可以用带参数的链接直接打开：`http://127.0.0.1:5173/?token=<你的Token>`（打开后自动从地址栏移除）。
- **浏览器扩展**：首次打开侧边栏或接口返回 401 时，点击「连接设置」，填入后端 API 地址和 Token 保存即可。

### 3. Web 管理后台

```bash
cd web
npm install
npm run dev      # 或双击根目录 start_web.bat，访问 http://127.0.0.1:5173
```

生产构建：`npm run build`（产物在 `web/dist/`）。

### 4. Chrome 扩展

```bash
cd extension
npm install
npm run build
```

在 Chrome 打开 `chrome://extensions`，开启「开发者模式」，选择「加载已解压的扩展程序」，目录选**本项目的** `extension/dist`（不要选旧路径）。如果修改了代码，执行 `npm run build` 后在扩展管理页点刷新按钮，并在 `chrome://extensions` 里刷新已打开网页上的脚本状态（旧版本遗留的悬浮脚本会自动检测扩展上下文失效并自行清理）。

常用操作：
- 先在 Chrome 登录 `bilibili.com`，然后点击扩展侧边栏「同步 Cookie」。**未登录 SESSDATA 时 B 站基本不返回字幕列表**，空间投稿接口也容易触发 412/-352 风控。
- 点击「获取当前链接并识别」会先展示确认卡片，确认后才入队。

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `BILIVAULT_HOST` / `BILIVAULT_PORT` | `127.0.0.1` / `8765` | 后端监听地址/端口（请保持仅本机监听） |
| `BILIVAULT_API_TOKEN` | 自动生成并落盘 `data/api_token.txt` | 自定义 API Token |
| `BILIVAULT_WHISPER_MODEL` | `small` | Whisper 模型大小（如 `tiny`/`base`/`small`/`medium`） |
| `BILIVAULT_WHISPER_DEVICE` | `auto` | `auto` / `cuda` / `cpu` |
| `BILIVAULT_WHISPER_LANGUAGE` | 空（自动检测） | 固定语言代码（如 `zh`、`en`） |
| `BILIVAULT_WORKER_CONCURRENCY` | `2` | 任务消费者并发数 |
| `BILIVAULT_FETCH_CONCURRENCY` | `2` | 网络拉取信号量并发数 |
| `BILIVAULT_REQ_INTERVAL_MIN` / `MAX` | `1.5` / `3.0` | 全局请求间隔随机节流区间（秒） |
| `BILIVAULT_MAX_AUDIO_DURATION_SEC` | `7200` | 转写音频最大时长（秒），超长拒绝下载 |
| `BILIVAULT_MAX_AUDIO_SIZE_MB` | `500` | 转写音频最大文件体积（MB） |
| `BILIVAULT_DATA_DIR` | `./data` | 数据目录 |
| `VITE_API_BASE` / `VITE_API_TOKEN` | 空 | Web 构建时指定的 API 前缀 / 初始 Token |

扩展内的 API 地址、Web 后台地址、Token 也可在侧边栏「连接设置」中修改，保存在 `chrome.storage.local`。

## 安全设计要点

- **Token 鉴权 + CORS 白名单**：CORS 仅允许真实格式 Chrome 扩展 ID（`chrome-extension://[a-p]{32}`）和 `localhost` / `127.0.0.1`，同时所有接口强制校验 `X-BiliVault-Token`（SSE 与浏览器直接下载支持 `?token=`）。
- **Cookie 隔离与最小泄露**：扩展只同步 `SESSDATA` / `bili_jct` / `buvid3` / `buvid4` / `b_nut` / `DedeUserID`；后端用 `.bilibili.com` 域绑定 `httpx.Cookies` 发送 Cookie；字幕 CDN 文件下载不携带 Cookie；短链解析使用无 Cookie 客户端、手动逐跳跟随重定向并严格校验每一跳域名必须是 `bilibili.com` / `b23.tv`。`data/cookies.json` 和 Netscape `cookies.txt` 仅本地明文保存（yt-dlp 需要 Netscape 格式文件），请勿分享 `data/` 目录。
- **任务控制**：支持任务取消（包括 yt-dlp 下载中回调中断、ASR 分片回调中断）、删除任务同步清理 `cancel_flags` / `force_tasks`、批量展开批次取消（`POST /api/batches/{id}/cancel`）；SSE 慢消费者队列溢出时主动断开流并触发客户端全量重同步，不会静默丢状态。

## 测试

```bash
cd backend
.\.venv\Scripts\python.exe -m pytest -q

cd ../web
npm run build

cd ../extension
npm run typecheck
npm run build
```
