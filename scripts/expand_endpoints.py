"""dsh 网关端点表展开：把网关 /v1/models 清单里的免费模型逐条展开为
AI_ENDPOINTS 端点（base|key|model），ai_answer 逐条 failover。

设计依据（2026-12-11 本地实测 9/10 模型出话）：
- OpenCode 渠道模型（deepseek/glm/mimo/nemotron 等）共享匿名额度，
  白天易耗尽（HTTP429「Free usage limit reached」），深夜有额度——波动无常
- EAC/Kilo 渠道动态模型（iceman/jev/seaglass/subq/hy4/flint/kilo-auto 等）
  额度独立——OpenCode 全挂时这些站仍可用
- 排除实测有地区限制的 jev-1.13-free（本地华为云 IP 被拒）
- 偏好模型排前；FCC 主路段（AI_ENDPOINTS 已有内容）保持在前

用法：python3 scripts/expand_endpoints.py <models.json 路径>
env：DSH_KEY（网关 forwardKey）、AI_ENDPOINTS（已有端点表，可为空）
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
    eps = [f"{base}|{key}|{m}" for m in ordered]
    # 追加 OVH 匿名端点（key 空 = 无 Authorization 头，ai_endpoints 已支持）
    eps += [f"{OVH_BASE}||{m}" for m in OVH_MODELS]
    prev = os.environ.get("AI_ENDPOINTS", "")
    full = (prev + ";" if prev else "") + ";".join(eps)
    print(f"AI_ENDPOINTS={full}")
    print(f"# expand_endpoints: dsh 端点 {len(eps) - len(OVH_MODELS)} 条 + "
          f"OVH 匿名 {len(OVH_MODELS)} 条，总端点 {full.count(chr(59)) + 1} 条",
          file=sys.stderr)


if __name__ == "__main__":
    main()
