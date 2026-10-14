---
name: grill-me
description: Interview the user relentlessly about a plan or design until every decision is resolved and you share a full understanding. Use when the user wants to stress-test a plan, get grilled on a design, or says "grill me".
---

# Grill me

Interview the user relentlessly about every aspect of their plan or design until you both reach a shared understanding.

## How to grill

- Walk down each branch of the design tree, resolving dependencies between decisions one by one. Settle upstream decisions before asking about the ones that depend on them.
- Ask **one question at a time**. Wait for the answer before asking the next.
- For every question, give your **recommended answer** and a one-line reason, so the user can simply agree or push back.
- If a question can be answered by exploring the codebase (for example `fetch_genres.py`, `fill_genres.py`, `genres.txt`), explore the code instead of asking.
- Challenge vague answers. Ask about edge cases, failure modes, data sources, scale, and what "done" looks like.
- Keep a running list of decisions made and questions still open, and show it when the user asks or when a major branch is settled.

## Finishing

Stop when no open questions remain. Then summarise:

1. The decisions made, each with its rationale.
2. Any risks or assumptions still standing.
3. Suggested next steps.
