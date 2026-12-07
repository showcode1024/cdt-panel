# CDT Panel

**CDT Panel** 是一款面向 **阿里云 CDT 抢占式 ECS** 的多轮换组、多账号智能调度与无感切换 Web 管理面板，由原单脚本 `aliyun_cdt_ha.py` 全面升级重构而来。

---

## 核心特性

### 1. 彻底修复日志无限膨胀问题
针对旧版脚本长期运行后日志暴涨至数 GB 的问题，CDT Panel 进行了根治：
- **去除巨型 JSON 刷屏**：不再于 `INFO` 级别每分钟写入数 KB 的阿里云 `DescribeInstances` 原始响应，仅输出精简的单行摘要日志。
- **强制滚动限额**：内置 `RotatingFileHandler`（默认单文件 `10 MB`，最多保留 `5` 个备份，磁盘占用严格封顶约 `60 MB`）。
- **消除双份冗余日志**：systemd 服务模式默认关闭控制台重复输出（`CDT_LOG_CONSOLE=0`），不再出现 `cron.log` 与程序日志双份暴涨。
- **面板可视化管理**：支持在 Web 面板查看实时日志、按级别/关键词搜索、查看磁盘占用、下载与一键清空日志，并提供独立的系统事件历史。

### 2. 多轮换组 & 组内多账号灵活排班
- **无限轮换组**：可同时管理多个独立业务线（例如香港线、新加坡线、日本线），每个轮换组拥有独立的 Cloudflare DDNS、流量阈值、时区、DNS 缓冲期、TCP 健康检查与通知策略，互不阻塞。
- **支持任意 N 个账号**：不再局限于 A/B 双账号，每个轮换组可添加 2、3、4 或任意数量阿里云账号。
- **双模式排班**：
  - **自定义时间规则（`time_rules`）**：每个账号可配置多条值班时段，支持 `HH:MM–HH:MM`（含 `24:00` 及跨午夜时段如 `22:00-06:00`）、按星期（周一至周日多选）、按每月日期（`*` / `odd` 单日 / `even` 双日 / `1-15` 等），并提供**一键 24 小时均分**按钮。
  - **按天循环轮换（`round_robin_days`）**：按优先级顺位每 `N` 天自动切换下一账号。
- **手动临时锁定**：可在面板一键切换并锁定至指定账号，随时恢复自动轮换。

### 3. 三阶段无感切换 & 高可用保活
- **阶段 1（新机就绪）**：先拉起目标活动实例并验证 `Running`（可选 TCP 端口连通性健康检查），此时绝不碰旧机。
- **阶段 2（Cloudflare DDNS）**：校验 A 记录名称与类型匹配后更新 IPv4，自动读取记录 TTL。
- **阶段 3（DNS 缓冲后再停旧机）**：保留旧机等待 `max(DNS_GRACE_SECONDS, Cloudflare TTL)`，缓冲期结束再次复核新机稳定且 IP 未变，才对旧机下发 `StopInstances(StoppedMode=StopCharging)` 节省停机。
- **流量故障转移与全组熔断**：当班账号 CDT 流量达阈值时按优先级自动故障转移至组内下一未超限账号；全组均超限时自动全员节省停机。
- **抢占式实例恢复**：检测到活动实例被回收离线时自动拉起并重新同步 DDNS。
- **Telegram HTML 通知 & 在线模板编辑**：支持全局默认通知与单组覆盖，内置卡片式 HTML 消息模板、面板可视化编辑与预览测试。
- **旧版 `.env` 一键导入**：面板内直接粘贴旧版 `aliyun_cdt_ha.py` 的 `.env` 内容，秒级迁移。

### 4. 安全存储与自动更新
- **密钥加密落盘**：Aliyun AccessKey Secret、Cloudflare API Token、Telegram Bot Token 使用本地 Fernet 密钥加密存于 SQLite，前端接口永不回显明文。
- **内置 GitHub 自动更新**：支持在面板内检查 GitHub Releases / `main` 分支更新、一键热更新并重启，或开启定时自动更新策略。

---

## 快速部署

### 方式一：Linux 一键安装（推荐，systemd 原生部署，支持面板内一键自动更新）

```bash
curl -fsSL https://raw.githubusercontent.com/showcode1024/cdt-panel/main/scripts/install.sh | sudo bash
```

安装完成后访问：`http://<你的服务器IP>:8787`，首次打开网页即可设置管理员账号密码。

常用运维命令：
```bash
# 查看状态
systemctl status cdt-panel

# 命令行手动更新
curl -fsSL https://raw.githubusercontent.com/showcode1024/cdt-panel/main/scripts/install.sh | sudo bash -s -- update

# 卸载服务（保留 data 数据目录）
curl -fsSL https://raw.githubusercontent.com/showcode1024/cdt-panel/main/scripts/install.sh | sudo bash -s -- uninstall
```

### 方式二：Docker Compose 部署

```bash
git clone https://github.com/showcode1024/cdt-panel.git
cd cdt-panel
docker compose up -d --build
```

访问：`http://<你的服务器IP>:8787`。数据与日志持久化在 `./data` 目录。

### 方式三：本地 Python 直接运行

```bash
git clone https://github.com/showcode1024/cdt-panel.git
cd cdt-panel
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

---

## 环境变量说明（可选）

详见 [`.env.example`](.env.example)：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `CDT_HOST` | `0.0.0.0` | Web 监听地址 |
| `CDT_PORT` | `8787` | Web 监听端口 |
| `CDT_DATA_DIR` | `./data` | SQLite 数据库、密钥与日志目录 |
| `CDT_ADMIN_USERNAME` | *(空)* | 可选预设管理员用户名 |
| `CDT_ADMIN_PASSWORD` | *(空)* | 可选预设管理员密码（不填则在网页首次引导创建） |
| `CDT_LOG_LEVEL` | `INFO` | 日志级别 |
| `CDT_LOG_MAX_BYTES` | `10485760` | 单个日志文件上限（10 MB） |
| `CDT_LOG_BACKUP_COUNT` | `5` | 最多保留的历史滚动日志份数 |
| `CDT_GITHUB_REPO` | `showcode1024/cdt-panel` | 自动更新检查的目标 GitHub 仓库 |

---

## 运行测试

```bash
pip install pytest httpx
pytest -v
```

## License

[MIT](LICENSE)
