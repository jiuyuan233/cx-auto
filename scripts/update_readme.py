# -*- coding: utf-8 -*-
"""把 data/status.json 的课程状态快照渲染进 README 标记区块。

状态判定（用户 2026-12-02 口径）：
- total 为 None → 无章节内容（首跑实证 5 门课）
- total == 0    → 无任务点
- done == total → 已完成（✅）
- 其余          → 进行中（🔄，带百分比）
无视频无测验的课本轮增量天然为空，不会误标完成。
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
        # finished 用 .get 容错：Run#20 教训——账本快照结构与渲染脚本
        # 的字段依赖必须同步，这里不能再假设字段必存在
        f"**本轮**：视频 +{data['videos']}、测验 +{data['quizzes']}、"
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
        if r["quizzes"]:
            inc.append(f"测验 +{r['quizzes']}")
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