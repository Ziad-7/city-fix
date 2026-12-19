"""Embed the municipal knowledge collection. Run after editing app/agent/knowledge/municipal.json.

    python -m scripts.build_knowledge_index

Needs GEMINI_API_KEY and CITYBRAIN_AGENT_ENABLED=true. Without the index, search uses keywords only.
"""

import asyncio
import json
import sys

from app.agent.retrieval import EMBED_DIMS, EMBED_MODEL, FOLDER, collection, embed, passage_hash


def main() -> int:
    passages = collection()["passages"]
    texts = [f"{p['titleAr']}\n{p['textAr']}" for p in passages]
    vectors = asyncio.run(embed(texts, "RETRIEVAL_DOCUMENT", timeout_s=30.0))
    if vectors is None:
        print("embedding failed or not configured; index not written", file=sys.stderr)
        return 1
    data = {
        "model": EMBED_MODEL,
        "dims": EMBED_DIMS,
        "vectors": {passage_hash(p): [round(x, 5) for x in v] for p, v in zip(passages, vectors, strict=True)},
    }
    (FOLDER / "municipal.embeddings.json").write_text(json.dumps(data) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {len(passages)} vectors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
