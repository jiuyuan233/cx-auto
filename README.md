# cx-auto

河南城建学院学习通章节任务助手。程序逐页检查课程目录，通过平台播放器按正常速度播放任务音频和视频，在内嵌文档中浏览 PDF/PPT，并处理已开放的章节测验。任务点以返回课程目录后读取的进度为准。

## 全课程轮转

- **GitHub Actions 在北京时间 21:00 至次日 08:15 禁止运行课程任务**。云端定时、备路、重跑、手动 `force` 和新课巡检共用门禁。`force` 只放宽 345 分钟的班次间隔。禁止时段云端不登录学校，不读课程列表，不写账本或看板。本地运行不限时，不更新云端班次时间。
- 正常班次开始时分页加载全部课程，按课程和班级编号识别新班级，自动追加默认权重 50。新班级优先于既有课程，权重 0 仍暂停。运行中每隔约 5 分钟在章节切换时复查清单，发现后下一轮优先处理，正在播放的内容不会被中途切断。
- 空闲时的日间巡检在北京时间 08:15 至 20:45 的每小时 15 分和 45 分计划触发，08:45 和 14:45 留给常规双线班次。GitHub 可能延迟或漏发。巡检只处理新班级，最多 12 分钟，不刷新 `last_tick`，没有新课时不启动浏览器。夜间加入的课程在日间首次成功获取清单时接入。
- 单门课程约 15 分钟后在当前章节结束时让出执行机会。程序按班级分别记住位置，本班已尝试的章节在下一班复查。同名课程按班级区分。首次进入各班级时另外核对作业列表。独立作业未交、待确认补交权限和口语类任务单独统计，章节任务点完成不代表作业全部交齐。
- 每个章节按页签查找未完成任务卡。识别视频、音频、PDF、PPT、文档、章节图文、阅读和章节测验。已批阅测验、考试页面和已完成媒体会跳过。未知任务模块、讨论、问卷、投票、签到和直播按类型列入待核对项。教师未创建的测验、播放停滞或未确认的提交会在看板标明。
- 视频和音频增量代表播放器结束，文档增量代表浏览到底，测验增量要求页面给出成功回执。以上记录不能代替平台认定的任务点。需要身份验证、讨论发言或考试时请本人处理。
- 离线测试使用 `python -m unittest discover -s tests`，需要事先安装依赖和 Playwright Chromium。

## 📊 课程状态

<!-- cx-auto:start -->
**⏱ 最近刷新**：2026-12-31 20:19（北京时间）　**本轮**：视频 +7、音频 +0、测验 +4、课件 +52、刷完 1 门

| 课程 | 任务点 | 状态 | 本轮增量 |
|---|---|---|---|
| 大学生职业生涯与发展规划 | — | ➖ 无章节内容 | — |
| 国家安全教育 | — | ➖ 无章节内容 | — |
| 2026级-校规校纪 | — | ➖ 无章节内容 | — |
| 计算思维与人工智能16044261,16044262,16044263,16044264(111) | — | ➖ 无章节内容 | — |
| 建筑环境与能源应用工程概论 | **17/17** | ✅ 已完成 | — |
| 2026-2027第一学期星期一下午七八体育课 | — | ➖ 无章节内容 | — |
| 建筑环境与能源应用工程虚拟教研室 | 98/123 | 🔄 进行中 79% | 视频 +2、课件 +48 |
| 思想道德与法治（校级网络课程） | **46/46** | ✅ 已完成 | — |
| 大学生心理健康教育（智慧课程） | 140/257 | 🔄 进行中 54% | 视频 +1 |
| 新世纪大学英语综合教程(一) | 35/57 | 🔄 进行中 61% | 视频 +4、测验 +4、课件 +4 |
| 新世纪大学英语综合教程(一) | 36/57 | 🔄 进行中 63% | — |
| 高等数学A | 36/87 | 🔄 进行中 41% | — |
| 军事理论课教学 | — | ➖ 无任务点 | — |
| 军事理论（同济大学版） | — | ➖ 无章节内容 | — |
<!-- cx-auto:end -->

> 状态看板由每轮 Actions 结束时自动刷新（data/status.json → scripts/update_readme.py）。
> ✅ 已完成 · 🔄 进行中 · ➖ 无章节内容/无任务点；本轮增量包括音频、视频、测验及已打开浏览的 PDF/PPT 课件。

## 配置

仓库 Settings → Secrets and variables → Actions 添加：

| Secret | 说明 |
|---|---|
| `CX_PHONE` | 学习通登录手机号 |
| `CX_PASSWORD` | 学习通登录密码 |
| `FS_WEBHOOK` | 飞书群自定义机器人 webhook（可选） |
| `NVIDIA_NIM_API_KEY` | **NIM 纯保底（已配置）**：build.nvidia.com 免费申请的个人 key。**额度保护**：排在答题链最尾（公共池活着时不消耗）、轻量模型（inkling-2-mini）、每日上限 200 次保险丝（`NIM_DAILY_LIMIT` 可调）、同班次内复用答案，不将新答案写入仓库。实测此量级一直免费 |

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
  - 所有入口的夜间门禁：北京 21:00-08:15 的班次直接跳过（深夜不刷）
  - 课程调度：单门课距上次尝试 <45 分钟跳过；到期的按「有错误优先、
    最久未试优先」排序，330 分钟预算内公平轮转，刷不完下一班继续
- **课程优先级**（`data/course_priority.txt`）：权重 0–100，0 表示暂停，
  100 最优先；新发现的课程会自动追加到清单并默认设为 50，现有手动权重不变
- **通知记账**：课程已知完成（left==0）且账本无记录 → 推飞书卡片并记账；
  当班发送失败时下一班补发扫描会再命中（消灭「永久错过」）；记账后永不重复
- 常规单班长跑 330 分钟（RUN_BUDGET_MIN），班内 21:00 硬停；班距 ≈360 分钟
  > 345 分钟检查窗口，不堆积；有效刷课 ≈11 小时/天（08:15-21:00 窗口，约 2 班）
- **通知规则**：完全刷完一整门课才推飞书卡片；没完成不发、已记账不重复发；
  程序异常才报 ⚠️
- **AI 答题四层防线**（逐条 failover，全败则跳题不丢进度）：
  dsh 网关多车道（deepseek/iceman/glm/mimo 等约 10 条，OpenCode 车道
  白天额度波动、EAC/Kilo 车道独立额度）→ **OVHcloud 匿名免费端点 ×6**
  （免 key 免注册直连，每模型独立限速 2 RPM/IP）→ **NIM 直连纯保底**
  （公共池全挂时才消耗个人额度，配额/缓存/熔断三重保护；
  NIM 实测连续 15 次调用零限速，此量级一直免费）
- **额度保护**使用班内缓存、个人端点间隔和每日配额。新答案不写入仓库。个人 NIM 端点请求至少间隔 6.1 秒，默认上限为每天 200 次。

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
scripts/run_shift.py      # 独立监督进程，在截止前终止仍未退出的课程进程组
scripts/check_courses.py  # 日间新课巡检
scripts/course_cards.py   # 章节分页和任务卡分类
scripts/cx_watcher.py     # 学习引擎：登录 → 视频 + 测验 + PDF/PPT 课件浏览 → 状态落盘
scripts/update_readme.py  # 渲染 data/status.json → README 课程状态表
scripts/notify_feishu.js  # 飞书卡片推送（cx 卡头 + 日志按钮）
scripts/expand_endpoints.py       # AI 端点表展开：dsh 网关免费模型（多车道 failover）
                                   # + OVHcloud 匿名免费端点（免 key 终极兜底）
scripts/update_dsh_vendor.sh      # dsh 固化副本升级通道（拉上游 commit → 替换 → 验证 → 提交）
vendor/dsh-gateway/       # dsh 网关固化副本（efa54c24，已验证出话；不追上游 main）
.github/workflows/cx-watch.yml  # 唯一 workflow：装依赖 → AI 网关 → 刷课 → 落账 → 通知
```

## 本地运行

本地可在任何时间检查学校平台和处理课程，不触发 GitHub Actions。请与云端分开保存运行数据，避免同时处理同一个班级。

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
RUN_BUDGET_MIN=15 python scripts/run_shift.py
```
