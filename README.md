# cx-auto

超星学习通（河南城建学院）GitHub Actions 挂机刷课：视频时长 + 章节测验。
心跳由超星页面自身前端 JS 上报，本工具只负责打开章节学习页、让 `<video>`
保持播放（videojs 驱动 + 静音 + 防暂停 + 1x 倍速），时长自然入账。

## 📊 课程状态

<!-- cx-auto:start -->
**⏱ 最近刷新**：2026-12-06 19:27（北京时间）　**本轮**：视频 +11、测验 +5、刷完 1 门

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
| 大学生心理健康教育（智慧课程） | 37/257 | 🔄 进行中 14% | 视频 +7、测验 +3 |
| 新世纪大学英语综合教程(一) | 2/57 | 🔄 进行中 3% | 视频 +1、测验 +1 |
| 新世纪大学英语综合教程(一) | 1/57 | 🔄 进行中 1% | 视频 +1、测验 +1 |
| 高等数学A | 0/214 | 🔄 进行中 0% | — |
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

## 运行

- **长跑 tick（用户 2026-12-05 拍板：单班 5.5 小时 + 21:00 强制停刷）**：
  每小时北京 :07 一班（与 cron-job.org 主路 :37 错开 30 分钟）（避开整点高峰）+ 接力链派班，双路并存；
  单班刷 330 分钟（长视频一班吞掉不再跨班），班内 21:00 硬停
- **接力器 24h 转动、夜间不派活**：接力链白天派 tick + 下一棒；夜间
  （北京 21:00-08:15）只续链不派刷课班——链一刻不停，课一刻不刷
- **凌晨看门狗（cx-watchdog.yml，每天 04:37 一班）**：检查接力链是否
  存活（最近一棒 40 分钟没动静 = 链死）→ 死了自动拉起新链；
  白天链断另有每小时 :37 cron tick 班兜底自愈
- **账本驱动调度（data/runtime.json）**：每班 tick 落盘
  last_tick / last_try / last_ok / errors / pushed / progress，
  下一班的所有决策读账本，班次本身无状态：
  - 夜间门禁：北京 21:00-08:15 的班次直接跳过（深夜不刷）
  - 去重门禁：距上一班 <15 分钟空转退出（排队不堆积）
  - 课程调度：单门课距上次尝试 <45 分钟跳过；到期的按「有错误优先、
    最久未试优先」排序，330 分钟预算内公平轮转，刷不完下一班继续
- **通知记账**：课程已知完成（left==0）且账本无记录 → 推飞书卡片并记账；
  当班发送失败时下一班补发扫描会再命中（消灭「永久错过」）；记账后永不重复
- Actions 页面 Run workflow 可手动触发
- 单班长跑 330 分钟（RUN_BUDGET_MIN）；班距 ≈370 分钟 ≥ 单班消耗 340
  分钟，不堆积；有效刷课 ≈11 小时/天（08:15-21:00 窗口，一天约 2 班）
- **通知口径**：完全刷完一整门课才推飞书卡片；没完成不发、已记账不重复发；
  程序异常才报 ⚠️

## 外部定时器（可选强化，cron 兜底已能独立运转）

每小时 :37 兜底班 + dispatch 侧保护（最近 tick 在跑就秒退）已等价实现
「接力器 24h 转动」——**以下配置是可选强化，不做系统也能完整运转**：

- **cron-job.org 主路**（网页配置，每班一个 job，字段照抄）：

| 字段 | 值 |
|---|---|
| URL | `https://api.github.com/repos/jiuyuan233/cx-auto/actions/workflows/cx-watch.yml/dispatches` |
| 请求方法 | POST |
| Schedule | 时区 Asia/Shanghai，`08:37` / `14:37` 各建一个 job |
| Headers | `Authorization: token <你的GitHub token>`、`Accept: application/vnd.github+json`、`Content-Type: application/json` |
| Body | `{"ref":"main"}` |

- **Kwrt 路由器 crontab 备份**（与 cron-job.org 二选一或双保险）：

```bash
# 每天北京 08:37 / 14:37 各派一班（crontab -e 加入，两行）
37 8 * * * curl -s -X POST -H "Authorization: token <你的GitHub token>" \
  -H "Accept: application/vnd.github+json" -H "Content-Type: application/json" \
  -d '{"ref":"main"}' https://api.github.com/repos/jiuyuan233/cx-auto/actions/workflows/cx-watch.yml/dispatches
37 14 * * * curl -s -X POST -H "Authorization: token <你的GitHub token>" \
  -H "Accept: application/vnd.github+json" -H "Content-Type: application/json" \
  -d '{"ref":"main"}' https://api.github.com/repos/jiuyuan233/cx-auto/actions/workflows/cx-watch.yml/dispatches
```

> 注意：GitHub 侧有 dispatch 侧保护（最近 tick 在跑就秒退）——外部定时器
> 多发、漏发、重发都无害。token 建议用 fine-grained（仅本仓库 + 仅
> Actions:write），旧经典 PAT 泄露过多次请到 GitHub Settings 撤销。

## 结构

```
scripts/cx_watcher.py     # 主模块：登录→账本调度→视频挂机+测验作答→账本落盘
scripts/update_readme.py  # 渲染 data/status.json → README 课程状态表
scripts/notify_feishu.js  # 飞书卡片推送（cx 卡头 + 日志按钮）
.github/workflows/cx-watch.yml  # 唯一 workflow：tick 班次 + 兜底，决策全在账本层
```

## 本地运行

```bash
pip install -r requirements.txt
playwright install chromium
export CX_PHONE=xxx CX_PASSWORD=xxx CX_COURSE=军事理论   # CX_COURSE 可选，过滤课程
RUN_BUDGET_MIN=15 python scripts/cx_watcher.py
```