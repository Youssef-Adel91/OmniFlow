"""Optional LIVE check of the consultation pack with the real model (costs money, needs the LLM key; never part of CI).

    python scripts/eval_consultation.py --live

Runs the four recurring questions of the client document through the flow and prints what a customer would receive. No database is touched.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.ai_engine import prompt_layers  # noqa: E402
from src.ai_workers.llm_invoker.client import gemini_client  # noqa: E402
from src.shared.core.enums import RoutingTier  # noqa: E402
from src.shared.services.consultation import flow, service  # noqa: E402
from src.shared.services.personas import seed_data  # noqa: E402

QUESTIONS = ("أبغى أعرف عن التأمين ضد العجز المهني", "ما أقدر أسدد الأقساط", "عندي مرض، هل ينعفي مني القرض العقاري؟", "كيف أقدم مطالبة بأضرار في بيتي؟")


async def main() -> None:
    gemini_client.configure()
    ex = service.EXAMPLE_REPLY
    replies = [flow.Reply("example", ex["stage"], ex["topic"], ex["title"], ex["text_ar"])]
    persona = prompt_layers.persona_layer(seed_data.DISPLAY_NAME, seed_data.STYLE_GUIDE) + "\n\n" + flow.PACK_RULES
    prompt = prompt_layers.compose_layers(prompt_layers.system_rules(), persona, "(تقييم: لا بيانات مكتب)") + "\n\n" + flow.analysis_block(replies)

    async def analyze(payload: dict) -> dict:
        resp = await gemini_client.generate_response(messages=[{"role": "user", "parts": [json.dumps(payload, ensure_ascii=False)]}],
                                                     tier=RoutingTier.L2_RAG, system_prompt=prompt, tenant_context={}, rag_context=None)
        return flow.parse_analysis(resp.text)

    for q in QUESTIONS:
        out = await flow.step({}, text=q, photo=None, replies=replies, analyze=analyze)
        print(f"Q: {q}\n-> {out.text or out.package}\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", required=True, help="confirm that real model calls are intended")
    ap.parse_args()
    asyncio.run(main())
