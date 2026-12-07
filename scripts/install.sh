#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${CDT_REPO_URL:-https://github.com/showcode1024/cdt-panel.git}"
INSTALL_DIR="${CDT_INSTALL_DIR:-/opt/cdt-panel}"
SERVICE_NAME="cdt-panel"
PORT="${CDT_PORT:-8787}"

need_root() {
  if [[ "${EUID}" -ne 0 ]]; then
    echo "请使用 root 权限运行本脚本（sudo bash install.sh）"
    exit 1
  fi
}

install_deps() {
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq
    apt-get install -y -qq git python3 python3-venv python3-pip
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y git python3 python3-pip
  elif command -v yum >/dev/null 2>&1; then
    yum install -y git python3 python3-pip
  fi
}

setup_systemd() {
  cat > "/etc/systemd/system/${SERVICE_NAME}.service" <<EOF
[Unit]
Description=CDT Panel - Aliyun CDT Multi-Group Rotation Panel
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
Environment="CDT_HOST=0.0.0.0"
Environment="CDT_PORT=${PORT}"
Environment="CDT_DATA_DIR=${INSTALL_DIR}/data"
Environment="CDT_LOG_CONSOLE=0"
ExecStart=${INSTALL_DIR}/.venv/bin/python ${INSTALL_DIR}/run.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable "${SERVICE_NAME}"
  systemctl restart "${SERVICE_NAME}"
}

do_install() {
  need_root
  install_deps
  if [[ -d "${INSTALL_DIR}/.git" ]]; then
    echo "检测到已安装目录 ${INSTALL_DIR}，执行增量更新..."
    git -C "${INSTALL_DIR}" fetch --tags origin
    git -C "${INSTALL_DIR}" reset --hard origin/main
  else
    git clone "${REPO_URL}" "${INSTALL_DIR}"
  fi

  if [[ ! -d "${INSTALL_DIR}/.venv" ]]; then
    python3 -m venv "${INSTALL_DIR}/.venv"
  fi
  "${INSTALL_DIR}/.venv/bin/pip" install --upgrade pip -q
  "${INSTALL_DIR}/.venv/bin/pip" install -r "${INSTALL_DIR}/requirements.txt" -q

  setup_systemd
  echo "============================================"
  echo "✅ CDT Panel 安装完成并已启动！"
  echo "访问地址: http://<你的服务器IP>:${PORT}"
  echo "服务管理: systemctl status|restart|stop ${SERVICE_NAME}"
  echo "数据目录: ${INSTALL_DIR}/data"
  echo "============================================"
}

do_update() {
  need_root
  if [[ ! -d "${INSTALL_DIR}/.git" ]]; then
    echo "未找到 ${INSTALL_DIR}，将执行全新安装..."
    do_install
    return
  fi
  git -C "${INSTALL_DIR}" fetch --tags origin
  git -C "${INSTALL_DIR}" reset --hard origin/main
  "${INSTALL_DIR}/.venv/bin/pip" install -r "${INSTALL_DIR}/requirements.txt" -q
  systemctl restart "${SERVICE_NAME}"
  echo "✅ CDT Panel 已更新并重启！"
}

do_uninstall() {
  need_root
  systemctl stop "${SERVICE_NAME}" 2>/dev/null || true
  systemctl disable "${SERVICE_NAME}" 2>/dev/null || true
  rm -f "/etc/systemd/system/${SERVICE_NAME}.service"
  systemctl daemon-reload
  echo "已卸载 systemd 服务。数据目录 ${INSTALL_DIR}/data 已保留，如需彻底删除请手动执行 rm -rf ${INSTALL_DIR}"
}

case "${1:-install}" in
  install) do_install ;;
  update|upgrade) do_update ;;
  uninstall|remove) do_uninstall ;;
  *)
    echo "用法: bash install.sh [install|update|uninstall]"
    exit 1
    ;;
esac
