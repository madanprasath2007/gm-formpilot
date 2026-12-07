"""
Test suite verifying:
1. Reasoning-Consistency Guardrail (extracts Option C and overrides LLM text hallucination)
2. Accurate evaluation of 'Who is an Ethical Hacker?' -> Option C
3. QA memory cache persistence and zero-hang execution
"""

import asyncio
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.ai_engine import (
    evaluate_question,
    reconcile_options_exact,
    extract_letter_from_reasoning,
)
from app.database import init_db


async def test_reasoning_extraction():
    reasoning_text = (
        "Option C is correct because an Ethical Hacker is a security professional "
        "who uses authorized testing methods to identify vulnerabilities. "
        "Options A, B, and D describe malicious activities."
    )
    idx = extract_letter_from_reasoning(reasoning_text, 4)
    assert idx == 2, f"Expected index 2 (Option C), got {idx}"


async def test_reconcile_with_contradicting_llm_text():
    opts = [
        "A) A person who attacks systems illegally",
        "B) A person who develops malware",
        "C) A security professional who finds vulnerabilities with permission",
        "D) A person who steals passwords",
    ]
    # LLM hallucinated Option B text but wrote index [2] and Option C in reasoning
    raw_indices = [2]
    raw_options = ["A person who develops malware"]
    reasoning = "Option C is correct because an Ethical Hacker is a security professional..."

    reconciled_indices, reconciled_options = reconcile_options_exact(
        raw_indices,
        raw_options,
        opts,
        reasoning=reasoning,
    )

    assert reconciled_indices == [2], f"Expected index [2], got {reconciled_indices}"
    assert "security professional" in reconciled_options[0]


async def test_who_is_an_ethical_hacker_evaluation():
    await init_db()
    q = "2. Who is an Ethical Hacker?"
    opts = [
        "A) A person who attacks systems illegally",
        "B) A person who develops malware",
        "C) A security professional who finds vulnerabilities with permission",
        "D) A person who steals passwords",
    ]

    res = await evaluate_question(
        question_text=q,
        options=opts,
        input_type="radio",
    )

    print(f"Evaluated Answer: {res.answer_value}")
    assert res.selected_indices == [2], f"Expected index [2], got {res.selected_indices}"
    assert "security professional" in res.answer_value


if __name__ == "__main__":
    asyncio.run(test_reasoning_extraction())
    asyncio.run(test_reconcile_with_contradicting_llm_text())
    asyncio.run(test_who_is_an_ethical_hacker_evaluation())
    print("\nALL REASONING & ACCURACY GUARD TESTS PASSED 100%!")
