# cx-auto

超星学习通（河南城建学院）GitHub Actions 挂机刷课：视频时长 + 章节测验。

## 原理

心跳由超星页面自身前端 JS 上报，本工具只负责用 Playwright 打开章节学习页、
让 `<video>` 保持播放（muted + 防暂停 + 1x 倍速），时长自然入账。
章节测验读 `.TiMu` 题目（选择器依据 OCS 脚本实证），调用
[dsh-our-free-model](https://github.com/Ebony-Vinyl/dsh-our-free-model)
本地 OpenAI 兼容网关作答，网关不可用时自动降级跳过，不影响视频挂机。

## 配置

仓库 Settings → Secrets and variables → Actions 添加：

| Secret | 说明 |
|---|---|
| `CX_PHONE` | 学习通登录手机号 |
| `CX_PASSWORD` | 学习通登录密码 |
| `FS_WEBHOOK` | 飞书群自定义机器人 webhook（可选，不配则不通知） |

## 运行

- 每天北京时间 01:00 / 12:40 / 20:00 自动运行（.github/workflows/cx-watch.yml）
- Actions 页面 Run workflow 可手动触发
- 单轮预算 170 分钟（RUN_BUDGET_MIN），刷不完的未完成任务点下一轮自动续刷

## 本地运行

```bash
pip install -r requirements.txt
playwright install chromium
export CX_PHONE=xxx CX_PASSWORD=xxx CX_COURSE=军事理论   # CX_COURSE 可选，过滤课程
python scripts/cx_watcher.py
```