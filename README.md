# cx-auto

超星学习通（河南城建学院）GitHub Actions 挂机刷课：视频时长 + 章节测验。
心跳由超星页面自身前端 JS 上报，本工具只负责打开章节学习页、让 `<video>`
保持播放（videojs 驱动 + 静音 + 防暂停 + 1x 倍速），时长自然入账。

## 📊 课程状态

<!-- cx-auto:start -->
**⏱ 最近刷新**：2026-12-03 20:53（北京时间）　**本轮**：视频 +9、测验 +1、刷完 0 门

| 课程 | 任务点 | 状态 | 本轮增量 |
|---|---|---|---|
| 大学生职业生涯与发展规划 | — | ➖ 无章节内容 | — |
| 国家安全教育 | — | ➖ 无章节内容 | — |
| 2026级-校规校纪 | — | ➖ 无章节内容 | — |
| 计算思维与人工智能16044261,16044262,16044263,16044264(111) | — | ➖ 无章节内容 | — |
| 建筑环境与能源应用工程概论 | **17/17** | ✅ 已完成 | — |
| 2026-2027第一学期星期一下午七八体育课 | — | ➖ 无章节内容 | — |
| 军事理论（同济大学版） | **262/262** | ✅ 已完成 | — |
| 建筑环境与能源应用工程虚拟教研室 | 2/123 | 🔄 进行中 1% | — |
| 思想道德与法治（校级网络课程） | **46/46** | ✅ 已完成 | — |
| 大学生心理健康教育（智慧课程） | 34/257 | 🔄 进行中 13% | 视频 +9、测验 +1 |
| 新世纪大学英语综合教程(一) | 0/57 | 🔄 进行中 0% | — |
| 新世纪大学英语综合教程(一) | 0/57 | 🔄 进行中 0% | — |
| 高等数学A | 0/214 | 🔄 进行中 0% | — |
| 军事理论课教学 | — | ⏸ 本轮未及 | — |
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

- **tick 模式（照搬 personal-assistant）**：每小时北京 :37 错峰一班
  （避开整点高峰），全天候；接力器（cx-relay.yml）睡 45 分钟后触发下一班
  tick + 下一棒接力，双路并存、链断自动重建
- **账本驱动调度（data/runtime.json）**：每班 tick 落盘
  last_tick / last_try / last_ok / errors / pushed / progress，
  下一班的所有决策读账本，班次本身无状态：
  - 夜间门禁：北京 21:30-08:15 的班次直接跳过（深夜不刷）
  - 去重门禁：距上一班 <15 分钟空转退出（排队不堆积）
  - 课程调度：单门课距上次尝试 <45 分钟跳过；到期的按「有错误优先、
    最久未试优先」排序，单班 40 分钟预算内公平轮转，刷不完下一班继续
- **通知记账**：课程已知完成（left==0）且账本无记录 → 推飞书卡片并记账；
  当班发送失败时下一班补发扫描会再命中（消灭「永久错过」）；记账后永不重复
- Actions 页面 Run workflow 可手动触发
- 单班预算 40 分钟（RUN_BUDGET_MIN）
- **通知口径**：完全刷完一整门课才推飞书卡片；没完成不发、已记账不重复发；
  程序异常才报 ⚠️

## 结构

```
scripts/cx_watcher.py     # 主模块：登录→账本调度→视频挂机+测验作答→账本落盘
scripts/update_readme.py  # 渲染 data/status.json → README 课程状态表
scripts/notify_feishu.js  # 飞书卡片推送（cx 卡头 + 日志按钮）
.github/workflows/cx-watch.yml  # tick 班次（每小时 :37），决策全在账本层
.github/workflows/cx-relay.yml  # 接力器（睡 45 分钟→下一班+下一棒）
```

## 本地运行

```bash
pip install -r requirements.txt
playwright install chromium
export CX_PHONE=xxx CX_PASSWORD=xxx CX_COURSE=军事理论   # CX_COURSE 可选，过滤课程
RUN_BUDGET_MIN=15 python scripts/cx_watcher.py
```