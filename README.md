# cx-auto

超星学习通（河南城建学院）GitHub Actions 挂机刷课：视频时长 + 章节测验。
心跳由超星页面自身前端 JS 上报，本工具只负责打开章节学习页、让 `<video>`
保持播放（videojs 驱动 + 静音 + 防暂停 + 1x 倍速），时长自然入账。

## 📊 课程状态

<!-- cx-auto:start -->
**⏱ 最近刷新**：2026-12-12 14:48（北京时间）　**本轮**：视频 +56、测验 +45、刷完 1 门

| 课程 | 任务点 | 状态 | 本轮增量 |
|---|---|---|---|
| 大学生职业生涯与发展规划 | — | ➖ 无章节内容 | — |
| 国家安全教育 | — | ➖ 无章节内容 | — |
| 2026级-校规校纪 | — | ➖ 无章节内容 | — |
| 计算思维与人工智能16044261,16044262,16044263,16044264(111) | — | ➖ 无章节内容 | — |
| 建筑环境与能源应用工程概论 | **17/17** | ✅ 已完成 | — |
| 2026-2027第一学期星期一下午七八体育课 | — | ➖ 无章节内容 | — |
| 军事理论（同济大学版） | **262/262** | ✅ 已完成 | — |
| 建筑环境与能源应用工程虚拟教研室 | 8/123 | 🔄 进行中 6% | 视频 +2 |
| 思想道德与法治（校级网络课程） | **46/46** | ✅ 已完成 | — |
| 大学生心理健康教育（智慧课程） | 40/257 | 🔄 进行中 15% | 视频 +51、测验 +36 |
| 新世纪大学英语综合教程(一) | 14/57 | 🔄 进行中 24% | 视频 +2、测验 +8 |
| 新世纪大学英语综合教程(一) | 13/57 | 🔄 进行中 22% | 视频 +1、测验 +1 |
| 高等数学A | 1/214 | 🔄 进行中 0% | — |
| 军事理论课教学 | — | ➖ 无任务点 | — |
<!-- cx-auto:end -->

> 状态看板由每轮 Actions 结束时自动刷新（data/status.json → scripts/update_readme.py）。
> ✅ 已完成 · 🔄 进行中 · ➖ 无章节内容/无任务点；本轮增量 = 该轮实际刷掉的任务点。

## 配置

仓库 Settings → Secrets and variables → Actions 添加：

| Secret | 说明 |
|---|---|
| `CX_PHONE` | 学习通登录手机号 |
| `CX_PASSWORD` | 学习通登录密码 |
| `FS_WEBHOOK` | 飞书群自定义机器人 webhook（可选） |
| `NVIDIA_NIM_API_KEY` | **NIM 纯保底（已配置）**：build.nvidia.com 免费申请的个人 key。**额度保护**：排在答题链最尾（公共池活着时不消耗）、轻量模型（inkling-2-mini）、每日上限 50 次（`NIM_DAILY_LIMIT` 可调）、同题答案缓存零重查 |
| `CHATANYWHERE_API_KEY` | chatanywhere 中转（可选增强）：chatanywhere.tech 注册绑定 GitHub 免费领 key，**每周 5 万点 + 每天 100 请求**（gpt-4o/gpt-5/deepseek），个人额度每日刷新；配好后自动排到 OVH 之后、NIM 之前 |

## 运行

- **双线触发（错峰 10 分钟，任一线漏发/延迟由另一线接住）**：
  主路 GitHub 自带 cron 每天 **北京 08:37 / 14:37**（零外部依赖，不会因 token
  过期全停）；备路 cron-job.org 每天 **北京 08:47 / 14:47** POST
  `workflow_dispatch`——错峰 10 分钟，主路正常时备路班秒退空转，
  主路被 GitHub 高峰延迟时由备路接住
- **运行前检查（唯一防重复门，scheduler.gate）**：班次启动先读账本
  `data/runtime.json`，距上一班启动 **<345 分钟**（班长 330 + 缓冲 15）
  直接空转秒退——双线互撞、cron 延迟、手动误触全部拦下；
  网页 Run workflow 勾 **force** 可绕过间隔门立即补班（夜间硬门不受影响）
- **账本驱动调度（data/runtime.json）**：每班 tick 落盘
  last_tick / last_try / last_ok / errors / pushed / progress，
  下一班的所有决策读账本，班次本身无状态：
  - 夜间门禁：北京 21:00-08:15 的班次直接跳过（深夜不刷）
  - 课程调度：单门课距上次尝试 <45 分钟跳过；到期的按「有错误优先、
    最久未试优先」排序，330 分钟预算内公平轮转，刷不完下一班继续
- **通知记账**：课程已知完成（left==0）且账本无记录 → 推飞书卡片并记账；
  当班发送失败时下一班补发扫描会再命中（消灭「永久错过」）；记账后永不重复
- 单班长跑 330 分钟（RUN_BUDGET_MIN），班内 21:00 硬停；班距 ≈360 分钟
  > 345 分钟检查窗口，不堆积；有效刷课 ≈11 小时/天（08:15-21:00 窗口，约 2 班）
- **通知规则**：完全刷完一整门课才推飞书卡片；没完成不发、已记账不重复发；
  程序异常才报 ⚠️
- **AI 答题四层防线**（逐条 failover，全败则跳题不丢进度）：
  dsh 网关多车道（deepseek/iceman/glm/mimo 等约 10 条，OpenCode 车道
  白天额度波动、EAC/Kilo 车道独立额度）→ **OVHcloud 匿名免费端点 ×6**
  （免 key 免注册直连，每模型独立限速 2 RPM/IP）→ chatanywhere 中转
  （可选，配 Secret 即自动启用）→ **NIM 直连纯保底**
  （公共池全挂时才消耗个人额度，配额/缓存/熔断三重保护）
- **AI 额度保护三件套**（个人 key 省着用）：答案缓存（同题跨班零消耗，
  随账本持久化）+ 个人端点日配额（NIM 50 次/天、CA 90 次/天，跨班记账
  次日自动清零）+ 熔断（死车道连续 3 败冷冻 10 分钟，failover 不空转）

## 触发路线（双线保底）

- **主路 · GitHub 自带 cron**（`.github/workflows/cx-watch.yml`，零维护）：
  每天 UTC 00:37 / 06:37 = 北京 08:37 / 14:37。
- **备路 · cron-job.org**（外部兜底，单个 job，时区 Asia/Shanghai，
  hours=8,14 / minutes=47，即每天 **08:47 / 14:47** 各 POST 一班）：

  | 字段 | 值 |
  |---|---|
  | URL | `https://api.github.com/repos/jiuyuan233/cx-auto/actions/workflows/cx-watch.yml/dispatches` |
  | 请求方法 | POST |
  | Headers | `Authorization: Bearer <fine-grained PAT，仅本仓库 + Actions 读写>`、`Accept: application/vnd.github+json`、`Content-Type: application/json` |
  | Body | `{"ref":"main"}` |

> 双线同开也安全：班次启动时账本运行前检查（345 分钟窗口）让后到的班
> 秒退空转，多发、漏发、重发都无害；主路漏发由兜底 cron 接住，
> 都漏了可网页 Run workflow 手动补班（可勾 force）。
> PAT 一旦泄露（贴进对话/日志/截图）请立即到 GitHub Settings →
> Developer settings → Personal access tokens 撤销重建。

## 结构

```
scripts/scheduler.py      # 定时任务体系：班次门禁/课程轮转/班内硬停/账本（调度唯一模块）
scripts/cx_watcher.py     # 刷课引擎：登录 → 视频挂机 + 测验作答 → 状态落盘
scripts/update_readme.py  # 渲染 data/status.json → README 课程状态表
scripts/notify_feishu.js  # 飞书卡片推送（cx 卡头 + 日志按钮）
scripts/expand_endpoints.py       # AI 端点表展开：dsh 网关免费模型（多车道 failover）
                                   # + OVHcloud 匿名免费端点（免 key 终极兜底）
scripts/update_dsh_vendor.sh      # dsh 固化副本升级通道（拉上游 commit → 替换 → 验证 → 提交）
vendor/dsh-gateway/       # dsh 网关固化副本（efa54c24，已验证出话；不追上游 main）
.github/workflows/cx-watch.yml  # 唯一 workflow：装依赖 → AI 网关 → 刷课 → 落账 → 通知
```

## 本地运行

```bash
pip install -r requirements.txt
playwright install chromium
export CX_PHONE=xxx CX_PASSWORD=xxx CX_COURSE=军事理论   # CX_COURSE 可选，过滤课程
# AI 答题（可选；不起网关则答题降级，视频挂机不受影响）。
# 网关用仓库固化副本（需 Node >= 24 与 bun：npm i -g bun）：
#   cd vendor/dsh-gateway && npm install
#   OUR_FREE_MODEL_BUN=$(command -v bun) node packages/standalone/cli.mjs --data-dir /tmp/ofm &
#   DSH_KEY=$(python3 -c "import json;print(json.load(open('/tmp/ofm/settings.json'))['forwardKey'])")
# 端点表（AI_ENDPOINTS = base|key|model，多端点用 ; 分隔，失败自动切下一站；
# 模型名取网关清单真实值，OpenCode 车道白天额度波动，多列几条更稳）：
#   export AI_ENDPOINTS="http://127.0.0.1:18900/v1|$DSH_KEY|deepseek-v4.1-flash-free;http://127.0.0.1:18900/v1|$DSH_KEY|iceman-free"
RUN_BUDGET_MIN=15 python scripts/cx_watcher.py
```