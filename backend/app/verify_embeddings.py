"""Check that the real FastEmbed model loads and behaves on this machine.

python -m app.verify_embeddings
"""

import math
import platform
import sys
import time

from app.config import KnowledgeSettings
from app.modules.knowledge.embeddings import EMBED_DIM, FastEmbedder


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def main() -> int:
    settings = KnowledgeSettings()
    print(f"Platform: {platform.system()} {platform.machine()}, Python {platform.python_version()}")
    started = time.perf_counter()
    embedder = FastEmbedder(settings.embedding_model, settings.fastembed_cache_dir)
    print(f"Loaded {embedder.name} in {time.perf_counter() - started:.1f}s")
    # Paraphrases share almost no words, so only a semantic model can rank them correctly.
    query = embedder.embed_query("How long do I have to send an item back?")
    related, unrelated = embedder.embed_passages(
        [
            "Returns are accepted within 30 days of delivery.",
            "Our office is closed on public holidays.",
        ]
    )
    close, far = cosine(query, related), cosine(query, unrelated)
    print(f"Dimensions: {len(query)} (expected {EMBED_DIM})")
    print(f"Similarity to paraphrase: {close:.3f} | to unrelated text: {far:.3f}")
    if len(query) != EMBED_DIM or close <= far:
        print("FAILED")
        return 1
    print("PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
