# dsh-gateway（固化版本）

本地 AI 网关 [dsh-our-free-model](https://github.com/Ebony-Vinyl/dsh-our-free-model)
的固化副本，供 Actions 班次离线启动——**不追上游 main**（上游重构期 main
曾多次破损，缺文件致网关起不来）。

## 固化信息

| 项 | 值 |
|---|---|
| 上游 | https://github.com/Ebony-Vinyl/dsh-our-free-model |
| 固化 commit | `efa54c24861544dd44fcc8455aa62b1655a1a5bf` |
| 固化日期 | 2026-12-12 |
| 验证状态 | 本地实测 chat 出话 ✓（9/10 免费模型可用，jev-1.13-free 地区受限已排除） |

## 裁剪说明

固化时裁掉与网关运行无关的目录（docs/scripts/client/e2e/tests/
vendor 等），保留运行必需集：`packages/`、`src/`、根入口
（package.json / index.js / client.js）。node_modules 不入库，
班次启动时在 vendor 目录现场 `npm install`。

## 升级通道

```bash
# 拉取上游指定 commit 并替换本地固化副本（默认拉最新 main）
bash scripts/update_dsh_vendor.sh <完整40位commit-SHA>
bash scripts/update_dsh_vendor.sh            # 不带参数 = 上游 main 最新

# 替换后本地验证（需 Node >= 24 与 bun）：
cd vendor/dsh-gateway && npm install
OUR_FREE_MODEL_BUN=$(command -v bun) node packages/standalone/cli.mjs --data-dir /tmp/verify
# 另开终端实测一条 chat 出话再提交
```

升级流程：跑脚本 → 本地验证出话 → git commit（脚本会提示）。回滚 =
`git revert` 对应提交即可，固化历史完整可追溯。
