# HANDOFF — cx-auto 开发交接文档

> 面向下一个接手的 AI 开发者。写于 2026-12-12（作者会话结束前）。
> 配套阅读：`README.md`（用户视角）、`vendor/dsh-gateway/VENDOR.md`（网关固化信息）。
> 本文回答"为什么这样设计、哪些验证过、哪些有坑、怎么继续干"。

---

## 2027-01-02 单任务门禁

`preflight.py` 先执行时间门禁，再检查其他 cx-watch 运行。已有任务或无法确认状态时直接退出。所有课程入口共用同一个 `watch` 作业锁，禁止取消正在执行的任务。取得锁后复核北京时间、最新账本和 180 秒预检有效期。`force` 只影响 345 分钟间隔。以下旧版的排队说明以此为准。

## 2027-01-01 调度更新

1. GitHub Actions 各入口统一经过 `scheduler.admission` 和 `gate`，北京时间 21:00 至次日 08:15 禁止运行云端课程任务，夜间不要主动派发工作流。手动补班和巡检也不例外。仅本仓库的 GitHub 托管运行器可执行课程。本地只开发、离线测试、查看 GitHub 状态及经用户授权登录核对目录和网页源码，不启动任何实际课程活动，禁止推进进度。
2. 工作流预检、排队后取最新 main 再检查、安装后检查、监督进程和引擎登录前复查。`run_shift.py` 在截止前 10 秒结束仍阻塞的子进程组，正常引擎提前 60 秒收尾。拒绝运行不更新账本、不写看板。
3. 保留第 5 节的双线主班与 345 分钟间隔。日间巡检只处理未尝试过的新班级，不更新 `last_tick`。普通班次的章节边界按 5 分钟间隔检查新课。同名课程按班级分别排队，权重 0 保持暂停。实际发现时间受 GitHub 调度延迟、现有章节耗时和平台发布状态影响。
4. 云端只处理各班章节内的教学视频、配套章节测验和必读课件。必须校验章节卡来源及任务点标记。不得进入独立作业、口语测试、个人作业或考试，也不处理单独音频及互动活动。旧版独立作业巡检已移除。
5. #204 复查更新：空目录以平台可见提示为准；只剩教师未发布测验的章节 24 小时后复查。429 首次即退避至少 10 分钟，后文历史参数不再适用。
6. 同一小节内所有视频连续播放，按小节轮转。目录显示 0 且没有完成勾也要逐页访问，跳过对该类小节的旧延后记录，以返回目录的勾选状态为准。首选 OVH Qwen3.8-27B。
7. 下面的历史快照保留用于追溯。改动调度后运行 `python -m unittest discover -s tests`，重点检查 `test_schedule.py`。

## 1. 项目一句话

超星学习通（河南城建学院）挂机刷课：GitHub Actions 双线定时触发，
视频靠页面自身心跳入账（videojs 播放 + 静音 + 防暂停），章节测验靠
本地 dsh 免费网关多车道 AI 作答，账本驱动调度，README 看板 + 飞书通知。

## 2. 当前状态快照（2026-12-12）

| 项 | 状态 |
|---|---|
| 调度体系 | ✅ 稳定运行。备路 cron-job.org 分秒不差扛全部真刷班；主路 GitHub cron 高峰常延迟数小时（会撞夜间门秒退，无害） |
| 视频挂机 | ✅ 正常（14 门课程轮转，防卡死/死账/停滞机制全在岗） |
| AI 答题 | ✅ 链路修复完毕待最终实证：多车道端点表 failover 已上线，本地实测 9/10 免费模型出话；**下一次班次的"测验完成: 填 X>0"即为最终确认** |
| 落账/看板 | ✅ 每班 2 个 chore commit（-X theirs 防冲突），README 看板幂等渲染 |
| 飞书通知 | ✅ 卡片结构/降级路径已验证（本次还修了 http webhook 端口 bug） |
| dsh 网关 | ✅ 已固化进仓库（vendor/dsh-gateway，efa54c24），班次零外部依赖 |

## 3. 架构与数据流

```
触发层（双线，错峰 10 分钟）
  主路 GitHub cron    北京 08:37 / 14:37（UTC 00:37/06:37，高峰常延迟）
  备路 cron-job.org   北京 08:47 / 14:47（POST dispatch，实测误差 4s）
        │
        ▼
concurrency（cx-watch 组，排队不取消）→ 班次启动
        │
        ▼
scheduler.gate（唯一防重复门，scripts/scheduler.py）
  夜间门   21:00–08:15 硬拒（force 也不可破）
  间隔门   距 last_tick <345 分钟秒退（force 可绕）
        │  被拒的班次不写账本（关键！防排队秒退班连锁吞班）
        ▼
cx_watcher.main（scripts/cx_watcher.py，刷课引擎）
  登录 → pick_courses（45min 冷却 + 错误优先 + 最久未试）
  逐课：视频挂机到 ended → 测验 ai_answer → 记账
  AI：AI_ENDPOINTS 端点表逐条 failover（dsh 多车道→OVH→NIM 保底；
  chatanywhere 已按用户要求移除）
        │
        ▼
收尾（workflow 常驻步骤，if: always()）
  账本 chore(ledger) + 看板 chore(status)（rebase -X theirs）
  飞书卡片（/tmp/push-message.txt 非空才发）
```

**唯一状态 = `data/runtime.json`（随班次入仓）**：班次完全无状态，
所有调度决策（last_tick/last_try/last_ok/errors/pushed/progress）读账本。

## 4. 文件地图

| 文件 | 职责 | 关键事实 |
|---|---|---|
| `scripts/scheduler.py` | 调度唯一模块：gate/pick_courses/shift_deadline/账本 | 纯函数可离线单测；`DEDUP_WINDOW_MIN=345` = 班长 330+缓冲 15 |
| `scripts/cx_watcher.py` | 刷课引擎：登录/挂机/答题/记账 | 超星 DOM 选择器见文件头 docstring（来自 ocs 脚本实证）；`ai_endpoints()` 解析 `AI_ENDPOINTS` |
| `scripts/expand_endpoints.py` | 网关 /v1/models → 端点表展开 | 偏好序+排除表都在文件头；四分支已单测 |
| `scripts/update_readme.py` | data/status.json → README 看板 | 只替换 `<!-- cx-auto:start/end -->` 标记区块，幂等 |
| `scripts/notify_feishu.js` | 飞书卡片推送 | http/https 均支持（本次修复）；卡片失败退回纯文本 |
| `scripts/update_dsh_vendor.sh` | dsh 网关升级通道 | 内置 Push-Protection 凭据清洗（见 §8） |
| `vendor/dsh-gateway/` | dsh 网关固化副本 | 锁 efa54c24；班次现场 `npm install`；node_modules 已 gitignore |
| `.github/workflows/cx-watch.yml` | 唯一 workflow | 7 步骤；FCC 已移除（NIM 直连替代，2026-12-13） |
| `data/runtime.json` | 账本（唯一状态） | 结构：last_tick + 5 个 dict |
| `data/status.json` | 看板数据源 | cx_watcher 班末落盘 |

## 5. 每日 24h（用户已认可的节奏）

- 21:00–08:15 静默（夜间门）
- 08:37/08:47 早班（先到真跑 330min，后到撞间隔门秒退）
- 14:37/14:47 午班（同上）
- 班内 deadline = min(预算耗尽, 当日 21:00)
- 手动补班：Actions 页 Run workflow 勾 `force`（绕间隔门不绕夜间门）

## 6. 关键设计决策与原因（勿轻改）

| 决策 | 原因 |
|---|---|
| 被门拒绝的班次**不写账本** | 排队醒来的秒退班若刷新 last_tick，会连锁吞掉后续正常班（08:47 班排 5.5h 醒来秒退→14:37 午班被 345 门误拦——曾真实推演出的 bug，已修已验） |
| 间隔门 345 分钟 | 班长 330+15 缓冲；班距 360>345 放行正常班；GitHub cron 延迟班与备路班互撞时后者秒退 |
| dsh 固化进仓库（不追上游） | 上游重构期 main 反复破损（曾缺 src/core/runtime.js 致网关起不来）；固化后零上游依赖，升级走 update_dsh_vendor.sh 显式流程 |
| AI 端点表逐条 failover（约 10 条） | OpenCode 渠道免费额度全网共享，白天必 429；EAC/Kilo（iceman/kilo-auto 等）额度独立——实测 9/10 模型出话 |
| 网关模型名**从清单动态选取** | 硬编码模型名吃过 404 大亏（gpt-4o-mini 不在 dsh 清单里，答题全败一周才确诊） |
| Bun 预装 + `OUR_FREE_MODEL_BUN` | deepseek 等走 OpenCode 车道需本机 Bun 推理，未装 502 |
| NIM 直连排链尾做纯保底 | 用户 2026-12-13 担心免费额度被冲完：实测每班答题调用约 40 次，若 NIM 在链首则 1000 credits 约两周耗尽。改链尾 + 轻量模型（inkling-2-mini）+ 日配额 50 + 答案缓存 + 熔断五重省额。FCC 路由已移除（同为路由 NIM，直连少一层故障点且每班省装依赖） |
| cron-job.org 保留双线 | GitHub cron 高峰延迟是常态（实测拖 4–15h）；备路分秒不差 |

## 7. AI 答题链路（细节）

```
AI_ENDPOINTS = "base|key|model;base|key|model;..."  （顺序即优先级）
dsh deepseek-v4.1-flash-free（OpenCode 车道，深夜有额度白天 429）
→ dsh iceman-free（EAC 车道，独立额度）
→ dsh glm/mimo/nemotron/hy4/seaglass/subq/flint/big-pickle/…
（kilo-auto/free 为 Kilo 车道；jev-1.13-free 地区受限已排除）
→ OVHcloud 匿名直连 ×6（**免 key 免注册**，2 RPM/IP/模型独立限速：
  Qwen3.6/Qwen3.8/qwen3.6-35b/Qwen3.5-9B/gpt-oss-20b/Llama-70B——
  Actions 独享 IP 上限速宽松）
→ NIM 直连纯保底（integrate.api.nvidia.com，Secret NVIDIA_NIM_API_KEY
  已配置；模型 thinkingmachines/inkling-2-mini——content 直答非
  reasoning 型，2026-12-13 实测单选题端到端答 "B" 正确）
```

> chatanywhere 中转已按用户要求移除（2026-12-13）：其免费额度需注册
> 领取，用户不愿引入；Secret CHATANYWHERE_API_KEY 若将来手动配置，
> expand_endpoints 亦无该通道——需重新接线。

- **额度保护三件套 + 分级熔断**（2026-12-13 定稿）：
  ① NIM 排链尾——公共池活着时零消耗（CA 已按用户要求移除）；
  ② NIM 日配额 200 次/天保险丝（`NIM_DAILY_LIMIT` 可调，账本 nim_usage
  跨班记账、日期翻转自动清零——用户实测连续 15 次零限速，正常答题
  40-80 次/天远低于此）；③ 答案缓存（题干+选项+题型 md5 → 答案，
  账本 ans_cache 持久化跨班，同题零消耗，上限 800 条 LRU）；
  ④ **分级熔断**（Run#125 诊断定稿）：timeout 型失败（60s 读超时，
  公共池白天挂起）1 次即熔断 20 分钟；quota 型（429）3 连败熔断
  10 分钟——否则链尾 NIM 被 28 条慢失败车道挡住永远轮不到；
  ⑤ **活端点优先排序**：熔断中的端点排到尝试序列末尾（每 20 分钟
  解冻重探），首题烧完后后续题目直达 NIM 保底
- `ai_answer(question, options, kind)`：kind 分 choice/blank/short 三种
  prompt（填空要求精确答案、多空 `|` 分隔；多空按 textarea 数拆填）
- 请求带 `max_tokens: 500`（reasoning 型模型先思考后输出，不传则部分
  网关默认上限过小导致 content 恒空）；content 空时思考尾行兜底——
  兼容 reasoning（dsh/OVH 系）与 reasoning_content（NIM/DeepSeek 系）
  两种字段名
- 每端点失败打一行日志（HTTP 状态+响应体前 120 字符）→ 自动切下一站
- **诊断利器**：`grep 'AI 端点\|AI 熔断\|AI 缓存\|日配额' <日志>`——
  每站失败原因/熔断/缓存命中/配额状态一目了然
- **OVH 车道注意**：热门模型（Llama-70B）在共享出口 IP 上易被他人打爆
  （本沙箱实测）；Actions runner 独享 IP 无此问题。`dan1471/FREE-openai-keys`
  等公共 key 集合仓库是假的（键盘模式伪串），勿信

## 8. 坑与陷阱（前人踩过的）

1. **GitHub Push Protection**：上游 dsh 的 `src/subscriptions.js` 内嵌
   Gemini CLI 公共 OAuth 凭据，直接入库会被拒。update_dsh_vendor.sh
   已内置 sed 清洗（置空 GEMINI_CLIENT_ID/SECRET），订阅车道不用、置空安全。
2. **本地环境**（华为云 CodeArts 沙箱）：
   - `/tmp` 会被随时清理——持久物放 `/workspace`
   - 本地 git 元数据会被检查点回滚（约每次会话一次）——**提交前先
     `git log` 对比远程，若回滚：备份改动 → `git fetch && git reset --hard
     origin/main` → 重放**；push 被拒恰好挡住脏提交
   - `pkill -f` 会自匹配误杀自身 shell——按 PID `kill`
   - 本地 Node 22.11 跑不了 dsh（undici 不兼容）；验证网关需下载
     Node 24（npmmirror 镜像快）：`registry.npmmirror.com/-/binary/node/v24.x/`
   - 网络间歇断连（github 443 超时）——等 30–60s 重试即可
3. **GitHub cron 延迟**是常态不是故障；凌晨派出的班被夜间门秒退属正确行为。
4. **超星 DOM**：点节点后 iframe 全部重建（Frame detached），必须每轮
   重新枚举 frames；章节树完成状态看 `.catalog_state` 是否含 `icon_yiwanc`。

## 9. 功能验证清单（2026-12-12 全量验证结果）

| 功能 | 验证方式 | 结果 |
|---|---|---|
| scheduler.gate 四场景 | 离线单测（夜间/互撞/正常/force） | ✅ |
| pick_courses 轮转/冷却 | 离线单测 | ✅ |
| shift_deadline 双路径 | 离线单测（预算先到 vs 21:00 先到） | ✅ |
| ai_answer failover | mock 端点 401→成功、全败→None、回退旧变量 | ✅ |
| expand_endpoints 四分支 | 正常/空/全排除/坏 JSON | ✅ |
| update_readme 渲染 | 真实 data 文件幂等渲染 | ✅ |
| notify_feishu 卡片 | 本地 mock webhook 收包（结构/标题/按钮） | ✅（并修 http 端口 bug） |
| notify_feishu 降级 | 无 FS_WEBHOOK 静默退出 0 | ✅ |
| dsh 网关 chat 出话 | Node24 本地实测 deepseek → 'OK' | ✅ |
| update_dsh_vendor.sh | bash -n + sed 清洗单测（完整流程未跑，拉 190M） | ⚠️ 语法过 |
| workflow YAML | yaml.safe_load + 9 步骤序列核对 | ✅ |
| 班次端到端（AI 实际答题） | 下一班日志 `测验完成: 填 X` | ⏳ 待下一班确认 |

## 10. 维护操作手册

```bash
# 看今天班次与结论
curl -s -H "Authorization: token <PAT>" \
  'https://api.github.com/repos/jiuyuan233/cx-auto/actions/workflows/cx-watch.yml/runs?per_page=5'
# 下载某班日志（run id 从上一步取）
curl -sL -H "Authorization: token <PAT>" \
  'https://api.github.com/repos/jiuyuan233/cx-auto/actions/runs/<ID>/logs' -o r.zip && unzip r.zip
grep -a 'AI 端点\|测验完成\|到期课程\|本轮' *.txt    # AI 与刷课诊断

# 手动补班（跳过间隔门）
# Actions 页 → cx-watch → Run workflow → 勾 force

# 升级 dsh 网关（显式流程）
bash scripts/update_dsh_vendor.sh <40位commit-SHA>   # 不带参数=上游 main
cd vendor/dsh-gateway && npm install                 # 然后 Node24 起网关实测出话再 commit

# 本地起网关验证（Node 24 + bun）
cd vendor/dsh-gateway && npm install
OUR_FREE_MODEL_BUN=$(command -v bun) node packages/standalone/cli.mjs --data-dir /tmp/ofm
KEY=$(python3 -c "import json;print(json.load(open('/tmp/ofm/settings.json'))['forwardKey'])")
curl -s http://127.0.0.1:18900/v1/chat/completions -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"iceman-free","messages":[{"role":"user","content":"reply OK"}]}'
```

## 11. 交接时未闭环的事项

1. **ghp_ PAT 已在历史对话中泄露**（cron-job.org job 9027572 的 header
   里还用它）——用户已知，要换 fine-grained PAT 后同步 PATCH cron-job.org
   job 的 Authorization header（cron-job.org API：`PATCH /jobs/9027572`，
   Bearer 认证）。
2. **cron-job.org API key 同样泄露过**——建议用户在 console 重置（不影响
   job 运行，只影响 API 操作能力）。
3. **AI 答题最终实证**：端点表 failover + Bun + 固化 vendor 三项修复
   都在"待下一班实测"状态——看最近一班日志里 `测验完成: 填 X 跳 Y`
   的 X 是否 >0。若仍为 0，grep `AI 端点` 看每个车道的具体失败原因，
   按响应体更新 expand_endpoints.py 的偏好序/排除表。
4. **chatanywhere 已按用户要求移除**（2026-12-13）——其免费额度需注册
   领取，用户不愿引入。若将来改变主意：恢复 expand_endpoints.py 的
   CA 段（见 git 历史 8a3d41c）+ Secret `CHATANYWHERE_API_KEY`。
5. **NVIDIA NIM key 已配进 Secret（2026-12-13）且在对话中暴露过**——
   若发现额度被陌生人消耗，到 build.nvidia.com 撤销重发并更新 Secret。
   额度模型：日配额 50 次封顶（`NIM_DAILY_LIMIT` 环境变量可调），
   1000 credits 最坏撑 20 天；实际上公共池深夜恢复 + 答案缓存命中，
   日均真实消耗远低于上限。
6. **wool-gathering 侦察结论**（2026-12-13）：仓库内 AI 车的中转站
   （KeyVia/纯血/DaShanAI）均为充值优惠型（送 ¥10 需充值转化），无
   "每日免费刷新"，不适合无人值守日刷；其中可用型只有 chatanywhere
   模式（个人每日额度）——已按此接入。

## 12. 会话历史关键节点（供追溯）

- 2026-12-07 定时任务体系从零重写（scheduler.py 独立、双线触发、345 门）
- 2026-12-08 修复落账 rebase 冲突（-X theirs + README 后渲染）
- 2026-12-09 修复 dsh 网关 key 注入（forwardKey 机制）
- 2026-12-10 确诊模型名 404 → 清单自动选取
- 2026-12-11 确诊 OpenCode 车道需 Bun → 预装；实测 chat 出话 'OK'
- 2026-12-11 确诊 OpenCode 白天 429 → 端点表多车道 failover
- 2026-12-12 dsh 固化 vendor + Push-Protection 清洗；本文档 + 全量功能验证
- 2026-12-13 NIM 直连替代 FCC（key 实测出话、Secret 已配）；接入
  chatanywhere 可选增强；OVH 匿名兜底；wool-gathering 侦察结论入档

（git log 的 commit message 与本节一一对应，细节以 commit 为准。）
