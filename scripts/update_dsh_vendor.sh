#!/usr/bin/env bash
# update_dsh_vendor.sh — dsh-gateway 固化副本的升级通道。
# 用法：bash scripts/update_dsh_vendor.sh [完整40位commit-SHA]
#   不带参数 = 上游 main 最新；带 SHA = 固化指定版本。
# 流程：拉上游 tarball → 裁剪运行必需集 → 替换 vendor/dsh-gateway →
#       提示本地验证（npm install + 起网关 + chat 实测）后自行 commit。
set -euo pipefail

UPSTREAM="https://github.com/Ebony-Vinyl/dsh-our-free-model"
VENDOR_DIR="$(cd "$(dirname "$0")/.." && pwd)/vendor/dsh-gateway"
KEEP="packages src package.json index.js client.js LICENSE"

REF="${1:-main}"
echo ">> 拉取上游 $REF ..."
TMP=$(mktemp -d)
curl -sL --fail -m 600 "$UPSTREAM/archive/$REF.tar.gz" -o "$TMP/src.tgz" || {
  echo "!! 拉取失败（检查网络或 SHA 是否存在）"; exit 1; }
mkdir -p "$TMP/unpack"
tar xf "$TMP/src.tgz" -C "$TMP/unpack" --strip-components=1

# 记录固化 commit（main 分支名时解析为实际 SHA）
if [[ "$REF" =~ ^[0-9a-f]{40}$ ]]; then
  SHA="$REF"
else
  SHA=$(curl -sL --fail -m 30 "https://api.github.com/repos/Ebony-Vinyl/dsh-our-free-model/commits/$REF" \
    | python3 -c "import json,sys; print(json.load(sys.stdin)['sha'])") || SHA="unknown"
fi
echo ">> 固化 commit: $SHA"

# 组装运行必需集（裁剪规则见 vendor/dsh-gateway/VENDOR.md）
NEW="$TMP/vendor-new"
mkdir -p "$NEW"
for item in $KEEP; do
  [ -e "$TMP/unpack/$item" ] && cp -r "$TMP/unpack/$item" "$NEW/"
done

echo ">> 替换 $VENDOR_DIR（旧 node_modules 一并清除）..."
rm -rf "$VENDOR_DIR"
mv "$NEW" "$VENDOR_DIR"

# Push-protection 清洗：上游公开发布的 Gemini CLI OAuth 凭据会被 GitHub
# 扫描拦截（订阅车道本仓库不用，置空安全）
sed -i \
  -e "s|^const GEMINI_CLIENT_ID = '[^']*'|const GEMINI_CLIENT_ID = ''|" \
  -e "s|^const GEMINI_CLIENT_SECRET = '[^']*'|const GEMINI_CLIENT_SECRET = ''|" \
  "$VENDOR_DIR/src/subscriptions.js" 2>/dev/null || true

cat > "$VENDOR_DIR/VENDOR.md" <<EOF
# dsh-gateway（固化版本）

本地 AI 网关 ${UPSTREAM} 的固化副本，供 Actions 班次离线启动——
**不追上游 main**（上游重构期 main 曾多次破损，缺文件致网关起不来）。

## 固化信息

| 项 | 值 |
|---|---|
| 上游 | ${UPSTREAM} |
| 固化 commit | \`${SHA}\` |
| 固化日期 | $(date +%F) |
| 验证状态 | 待验证（升级后请本地实测 chat 出话再提交） |

## 裁剪与升级

裁剪规则、升级步骤见仓库 scripts/update_dsh_vendor.sh 与
本文件上一版本（git 历史）。
EOF

echo ">> 完成。下一步："
echo "   1. cd vendor/dsh-gateway && npm install"
echo "   2. OUR_FREE_MODEL_BUN=\$(command -v bun) node packages/standalone/cli.mjs --data-dir /tmp/verify"
echo "   3. 另开终端实测 chat 出话（模型见 scripts/expand_endpoints.py 偏好序）"
echo "   4. 验证通过后 git add vendor/dsh-gateway && git commit"
rm -rf "$TMP"
