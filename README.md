# cx-auto

超星学习通（河南城建学院）GitHub Actions 挂机刷课：视频时长 + 章节测验。
心跳由超星页面自身前端 JS 上报，本工具只负责打开章节学习页、让 `<video>`
保持播放（videojs 驱动 + 静音 + 防暂停 + 1x 倍速），时长自然入账。

## 📊 课程状态

<!-- cx-auto:start -->
**⏱ 最近刷新**：2026-12-02 17:38（北京时间）　**本轮**：视频 +3、测验 +0、刷完 0 门

| 课程 | 任务点 | 状态 | 本轮增量 |
|---|---|---|---|
| 大学生职业生涯与发展规划 | — | ➖ 无章节内容 | — |
| 国家安全教育 | — | ➖ 无章节内容 | — |
| 2026级-校规校纪 | — | ➖ 无章节内容 | — |
| 计算思维与人工智能16044261,16044262,16044263,16044264(111) | — | ➖ 无章节内容 | — |
| 建筑环境与能源应用工程概论 | 3/17 | 🔄 进行中 17% | 视频 +3 |
| 2026-2027第一学期星期一下午七八体育课 | — | ➖ 无章节内容 | — |
| 军事理论（同济大学版） | **262/262** | ✅ 已完成 | — |
| 建筑环境与能源应用工程虚拟教研室 | 1/123 | 🔄 进行中 0% | — |
| 思想道德与法治（校级网络课程） | **46/46** | ✅ 已完成 | — |
| 大学生心理健康教育（智慧课程） | 34/257 | 🔄 进行中 13% | — |
| 新世纪大学英语综合教程(一) | 0/57 | 🔄 进行中 0% | — |
| 新世纪大学英语综合教程(一) | 0/57 | 🔄 进行中 0% | — |
| 高等数学A | 0/214 | 🔄 进行中 0% | — |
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

- 每天北京时间 01:00 / 12:40 / 20:00 自动运行（.github/workflows/cx-watch.yml）
- Actions 页面 Run workflow 可手动触发
- 单轮预算 170 分钟（RUN_BUDGET_MIN），刷不完的未完成任务点下一轮自动续刷
- **通知口径**：每完成一整门课才发一条飞书卡片（带总进度 + 日志按钮）；
  没完成不发、已完成的课空跑不重复发；程序异常才报 ⚠️

## 结构

```
scripts/cx_watcher.py     # 主模块：登录→课程→章节树→视频挂机+测验作答→快照
scripts/update_readme.py  # 渲染 data/status.json → README 课程状态表
scripts/notify_feishu.js  # 飞书卡片推送（cx 卡头 + 日志按钮）
.github/workflows/cx-watch.yml
```

## 本地运行

```bash
pip install -r requirements.txt
playwright install chromium
export CX_PHONE=xxx CX_PASSWORD=xxx CX_COURSE=军事理论   # CX_COURSE 可选，过滤课程
RUN_BUDGET_MIN=15 python scripts/cx_watcher.py
```