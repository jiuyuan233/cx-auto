# -*- coding: utf-8 -*-
"""把 data/status.json 的课程状态快照渲染进 README 标记区块。

状态判定规则：
- total 为 None → 无章节内容
- total == 0    → 无任务点
- done == total → 已完成（✅）
- 其余          → 进行中（🔄，带百分比）
课件（PDF/PPT）与视频、测验一样计入本轮增量；缺失课件字段的旧快照按 0 处理。
"""
import json
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
MARK_START = "<!-- cx-auto:start -->"
MARK_END = "<!-- cx-auto:end -->"
STATUS_FILE = "data/status.json"
README = "README.md"


def render(data: dict) -> str:
    lines = [
        f"**⏱ 最近刷新**：{data['updated_at']}（北京时间）　"
        # finished 用 .get 容错：快照结构变更时须同步检查本脚本的字段依赖
        f"**本轮**：视频 +{data['videos']}、音频 +{data.get('audios', 0)}、测验 +{data['quizzes']}、"
        f"课件 +{data.get('materials', 0)}、"
        f"刷完 {data.get('finished', 0)} 门",
        "",
        "| 课程 | 任务点 | 状态 | 本轮增量 |",
        "|---|---|---|---|",
    ]
    for r in data["courses"]:
        name = r["course"]
        done, total = r.get("done_pt"), r.get("total_pt")
        if r.get("err") == "本轮预算未及" or r.get("left") is None and total is None:
            prog, state = "—", "⏸ 本轮未及"
        elif total is None:
            prog, state = "—", "➖ 无章节内容"
        elif total == 0:
            prog, state = "—", "➖ 无任务点"
        elif done is not None and done == total:
            prog, state = f"**{done}/{total}**", "✅ 已完成"
        else:
            pct = int((done or 0) / total * 100) if total else 0
            prog, state = f"{done or 0}/{total}", f"🔄 进行中 {pct}%"
        inc = []
        if r["videos"]:
            inc.append(f"视频 +{r['videos']}")
        if r.get('audios'):
            inc.append(f"音频 +{r['audios']}")
        if r["quizzes"]:
            inc.append(f"测验 +{r['quizzes']}")
        if r.get("materials", 0):
            inc.append(f"课件 +{r['materials']}")
        if r.get('err') and r['err'] != '本轮预算未及':
            state = '⚠️ 需复查'
        for issue, count in r.get('issues', {}).items():
            inc.append(f'{issue} {count}')
        lines.append(f"| {name} | {prog} | {state} | {'、'.join(inc) or '—'} |")
    return "\n".join(lines)


def main() -> None:
    with open(STATUS_FILE, encoding="utf-8") as f:
        data = json.load(f)
    data["updated_at"] = data.get("updated_at") or datetime.now(CST).strftime(
        "%Y-%m-%d %H:%M")
    block = MARK_START + "\n" + render(data) + "\n" + MARK_END
    readme = open(README, encoding="utf-8").read()
    if MARK_START in readme:
        s = readme.index(MARK_START)
        e = readme.index(MARK_END) + len(MARK_END)
        readme = readme[:s] + block + readme[e:]
    else:
        readme = readme.rstrip() + "\n\n## 📊 课程状态\n\n" + block + "\n"
    open(README, "w", encoding="utf-8").write(readme)
    print("README 已更新")


if __name__ == "__main__":
    main()
