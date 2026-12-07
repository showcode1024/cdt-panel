# CDT Panel

面向阿里云 CDT 抢占式 ECS 的多轮换组、多账号智能调度与无感切换 Web 管理面板。

---

## 部署方式

### 1. Linux 一键安装（推荐，systemd 服务）

```bash
curl -fsSL https://raw.githubusercontent.com/showcode1024/cdt-panel/main/scripts/install.sh | sudo bash
```

安装完成后访问 `http://<服务器IP>:8787`，首次打开网页设置管理员账号密码即可使用。

```bash
# 服务管理
systemctl status cdt-panel
systemctl restart cdt-panel

# 命令行更新 / 卸载（卸载保留 data 目录）
curl -fsSL https://raw.githubusercontent.com/showcode1024/cdt-panel/main/scripts/install.sh | sudo bash -s -- update
curl -fsSL https://raw.githubusercontent.com/showcode1024/cdt-panel/main/scripts/install.sh | sudo bash -s -- uninstall
```

### 2. Docker Compose

```bash
git clone https://github.com/showcode1024/cdt-panel.git
cd cdt-panel
docker compose up -d --build
```

访问 `http://<服务器IP>:8787`，数据与日志持久化在 `./data`。

### 3. 本地 Python 运行

```bash
git clone https://github.com/showcode1024/cdt-panel.git
cd cdt-panel
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

---

## 简介

- **多轮换组 & 多账号排班**：支持创建多个独立轮换组，每组可添加任意数量账号，支持自定义时段（含跨午夜、星期、单双日）、一键 24 小时均分、按天循环轮换及手动临时锁定。
- **三阶段无感切换**：先拉起新实例并校验状态（可选 TCP 端口检测）→ 更新 Cloudflare DDNS → 等待 DNS 缓冲期复查稳定 → 对旧实例执行 `StopCharging`（节省停机）。
- **流量保护与保活**：自动监控各账号当月 CDT 流量，单号超限按优先级故障转移、全组超限自动熔断停机，抢占式实例被回收时自动拉起恢复。
- **Telegram 通知与模板编辑**：内置卡片式 HTML 通知，支持在面板「设置 → 消息模板」中在线编辑、插入变量与实时预览。
- **可控日志与运维**：内置滚动日志（默认 `10 MB × 5` 封顶），面板支持事件记录、日志检索/下载/清空、旧版 `.env` 一键导入及按需一键更新。
- **安全存储**：AK/SK、Cloudflare Token 与 Telegram Bot Token 均使用本地密钥加密存入 SQLite。

---

## 可选环境变量

详见 [`.env.example`](.env.example)：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `CDT_PORT` | `8787` | Web 面板端口 |
| `CDT_DATA_DIR` | `./data` | 数据库、密钥与日志存储目录 |
| `CDT_ADMIN_USERNAME` | *(空)* | 可选预设管理员用户名 |
| `CDT_ADMIN_PASSWORD` | *(空)* | 可选预设管理员密码（留空则网页首次初始化） |
| `CDT_LOG_MAX_BYTES` | `10485760` | 单日志文件上限（10 MB） |
| `CDT_LOG_BACKUP_COUNT` | `5` | 历史滚动日志保留份数 |

## License

[MIT](LICENSE)
