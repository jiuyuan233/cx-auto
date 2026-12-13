"""AI 答题端点表组装：个人 key 直连 + dsh 网关多车道 + OVH 匿名兜底。

端点表（AI_ENDPOINTS，base|key|model 分号分隔，顺序即优先级）：
  ① NVIDIA NIM 直连（env NVIDIA_NIM_API_KEY，个人 key 最可靠——
     公共池白天 429 轮不上时答题的真正保底，2026-12-13 实测出话）
  ② chatanywhere 中转（env CHATANYWHERE_API_KEY，GitHub 绑定领 key，
     每周 5 万点 + 100 请求/天，个人额度每日刷新）
  ③ dsh 网关免费车道（/v1/models 展开约 10 条，多渠道 failover）
  ④ OVHcloud 匿名免 key（2 RPM/IP/模型，终极兜底）

设计依据（实测）：
- OpenCode 渠道（dsh）共享匿名额度，白天 429 深夜恢复——波动无常
- EAC/Kilo 渠道（iceman/kilo-auto 等）额度独立
- 排除地区受限的 jev-1.13-free；热门 OVH 模型共享 IP 易被邻居打爆

用法：python3 scripts/expand_endpoints.py <models.json 路径>
env：DSH_KEY / NVIDIA_NIM_API_KEY / CHATANYWHERE_API_KEY /
     AI_ENDPOINTS（已有端点表，可为空）
输出：AI_ENDPOINTS=... （追加到 GITHUB_ENV 的行）
"""
import json
import os
import sys

FALLBACK_MODEL = "deepseek-v4.1-flash-free"
PREF = [
    "deepseek-v4.1-flash-free",   # OpenCode 渠道，深夜实测可用
    "iceman-free",                # EAC 渠道，独立额度
    "glm-5.3-flash-free",
    "kilo-auto/free",             # Kilo 渠道
    "mimo-v2.6-flash-free",
    "nemotron-3.5-lightning-free",
    "hy4-flash-free",
    "seaglass-alpha-free",
    "subq-savant-1.4-free",
    "flint-v1.1-free",
    "big-pickle",
    "muse-ember-1.1-free",
]
EXCLUDE = {"jev-1.13-free"}       # 地区限制（本地实测 403）

# 个人 key 直连段（纯保底，排链尾；未配对应 Secret 时自动跳过该段）
NIM_BASE = "https://integrate.api.nvidia.com/v1"
NIM_MODEL = "thinkingmachines/inkling-2-mini"   # 轻量直答款：
# 2026-12-13 实测 content 直出「北京」（非 reasoning 型，无需思考耗额）
# ——credit 消耗低于 ultra-550b，答题够用且额度更省
CA_BASE = "https://api.chatanywhere.tech"         # 国内中转，延时低
CA_MODEL = "gpt-4o-mini"          # 免费档计点最省，答题够用

# OVHcloud AI Endpoints 匿名免费端点：免 key 免注册直连（2026-12-12 实测
# 出话）。限速按模型独立（2 RPM/IP/模型），多模型轮换合计 ≈8-10 RPM——
# 作为 dsh 网关之后的终极兜底车道：网关起不来/全车道 429 时答题仍有出口。
# 模型选取依据实测：热门模型（Meta-Llama-70B）在共享出口 IP 上易被邻居
# 耗尽配额，故选冷门可用款；模型名取自其 /v1/models 清单
OVH_BASE = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1"
OVH_MODELS = [
    "Qwen3.6-27B",
    "Qwen3.8-27B",
    "qwen3.6-35b-a3b",
    "Qwen3.5-9B",
    "gpt-oss-20b",
    "Meta-Llama-3_3-70B-Instruct",   # 非 reasoning 直出；沙箱共享 IP 曾
                                     # 被邻居打爆，Actions 独享 IP 可用
]


def main() -> None:
    models_file = sys.argv[1] if len(sys.argv) > 1 else "/tmp/ai-gw-models.json"
    key = os.environ.get("DSH_KEY", "")
    try:
        with open(models_file, encoding="utf-8") as f:
            ids = [m["id"] for m in json.load(f).get("data", [])]
    except Exception as e:
        print(f"# expand_endpoints: 清单读取失败({e})，回退单模型", file=sys.stderr)
        ids = [FALLBACK_MODEL]
    rest = [m for m in ids if m not in EXCLUDE]
    ordered = [m for m in PREF if m in rest] + [m for m in rest if m not in PREF]
    if not ordered:
        ordered = [FALLBACK_MODEL]
    base = "http://127.0.0.1:18900/v1"
    # 个人 key 直连段（纯保底，排链尾）：公共池（dsh→OVH）活着时不消耗
    # 个人额度；ai_answer 的熔断机制让前序死车道快速跳过直达保底；
    # NIM/CA 受日配额保护（cx_watcher.AI_PERSONAL_QUOTA）
    personal = []
    ca_key = os.environ.get("CHATANYWHERE_API_KEY", "")
    if ca_key:
        personal.append(f"{CA_BASE}|{ca_key}|{CA_MODEL}")
    nim_key = os.environ.get("NVIDIA_NIM_API_KEY", "")
    if nim_key:
        personal.append(f"{NIM_BASE}|{nim_key}|{NIM_MODEL}")
    dsh_eps = [f"{base}|{key}|{m}" for m in ordered]
    # OVH 匿名端点（key 空 = 无 Authorization 头，ai_endpoints 已支持）
    ovh_eps = [f"{OVH_BASE}||{m}" for m in OVH_MODELS]
    eps = dsh_eps + ovh_eps + personal
    prev = os.environ.get("AI_ENDPOINTS", "")
    full = (prev + ";" if prev else "") + ";".join(eps)
    print(f"AI_ENDPOINTS={full}")
    print(f"# expand_endpoints: dsh 车道 {len(dsh_eps)} 条 + OVH 匿名 "
          f"{len(ovh_eps)} 条 + 个人保底 {len(personal)} 条（链尾），"
          f"总端点 {full.count(chr(59)) + 1} 条",
          file=sys.stderr)


if __name__ == "__main__":
    main()
