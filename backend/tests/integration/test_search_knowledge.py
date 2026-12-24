import math

from sqlalchemy import select

from app.agent import rag, search
from app.agent.providers import EMBEDDING_DIM
from app.agent.providers.fakes import FakeEmbeddingClient
from app.models import KnowledgeChunk
from tests.integration.agent_fixtures import agent_sessions, assistant_app, embedder, llm  # noqa: F401
from tests.integration.conftest import auth, login


def unit(*weights: float) -> list[float]:
    v = list(weights) + [0.0] * (EMBEDDING_DIM - len(weights))
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


async def test_keyword_fallback_without_embeddings(db, world):
    hits, mode = await search.search_products(db, "salda", embedder=FakeEmbeddingClient())
    assert mode == "keyword" and hits[0].product.sku == "SALAD"
    hits, mode = await search.search_products(db, "juice", embedder=None)
    assert mode == "keyword" and [h.product.sku for h in hits][:1] == ["JUICE"]


async def test_hybrid_ranking_with_fixed_vectors(db, world):
    p = world.products
    vectors = {"WRAP": unit(1, 0), "SALAD": unit(0.8, 0.6), "JUICE": unit(0, 1), "GONE": unit(1, 0.05)}
    for sku, v in vectors.items():
        p[sku].embedding, p[sku].embedding_model = v, "fake"
    await db.commit()
    fake = FakeEmbeddingClient(fixed={"something filling": unit(1, 0)})
    hits, mode = await search.search_products(db, "something filling", embedder=fake)
    assert mode == "semantic"
    assert [h.product.sku for h in hits][:3] == ["WRAP", "GONE", "SALAD"]
    # Restricting to the location's menu drops unavailable products and adds menu prices.
    hits, _ = await search.search_products(db, "something filling", embedder=fake, location=world.location)
    assert [h.product.sku for h in hits][:2] == ["WRAP", "SALAD"] and str(hits[0].unit_price) == "7.50"


async def test_embed_products_and_reembed_on_text_change(db, world):
    fake = FakeEmbeddingClient()
    assert await search.embed_products(db, fake) == 4
    await db.commit()
    assert await search.embed_products(db, fake) == 0  # up to date
    wrap = world.products["WRAP"]
    wrap.description = "Now with spicy chicken"
    await db.commit()
    await db.refresh(wrap)
    assert wrap.embedding is None  # cleared by the before_update hook
    assert await search.embed_products(db, fake) == 1


POLICY = """# Cancellation Policy

## When an order can be cancelled

A placed order can be cancelled until the cutoff for its delivery date.

## Drafts

Drafts are deleted rather than cancelled.
"""


async def test_ingest_hash_skip_replace_and_search(db, monkeypatch):
    fake = FakeEmbeddingClient()
    doc, embedded = await rag.ingest_document(db, fake, file_name="cancel.md", content=POLICY)
    assert embedded and doc.title == "Cancellation Policy" and doc.chunk_count == 2
    _, embedded = await rag.ingest_document(db, fake, file_name="cancel.md", content=POLICY)
    assert embedded is False  # same hash: no re-embedding
    doc, embedded = await rag.ingest_document(
        db, fake, file_name="cancel.md", content=POLICY + "\n## Extra\n\nMore."
    )
    assert embedded and doc.chunk_count == 3
    assert len(list(await db.scalars(select(KnowledgeChunk)))) == 3  # old chunks replaced

    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "knowledge_min_similarity", 0.3)
    hits = await rag.search_knowledge(db, fake, "can a placed order be cancelled before the cutoff")
    assert (
        hits
        and hits[0].title == "Cancellation Policy"
        and hits[0].heading.endswith("When an order can be cancelled")
    )
    monkeypatch.setattr(get_settings(), "knowledge_min_similarity", 0.99)
    assert await rag.search_knowledge(db, fake, "parking at the depot") == []  # below the floor


async def test_admin_knowledge_endpoints(assistant_app, world, db):
    admin = await login(assistant_app, world.admin.email)
    url = "/api/v1/admin/knowledge"
    res = await assistant_app.post(
        url, headers=auth(admin), files={"file": ("cancel.md", POLICY.encode(), "text/markdown")}
    )
    assert res.status_code == 201 and res.json()["result"]["chunk_count"] == 2
    bad = await assistant_app.post(
        url, headers=auth(admin), files={"file": ("x.pdf", b"%PDF", "application/pdf")}
    )
    assert bad.json()["error"]["code"] == "UNSUPPORTED_FILE"
    big = await assistant_app.post(
        url, headers=auth(admin), files={"file": ("big.md", b"a" * (1024 * 1024 + 1), "text/markdown")}
    )
    assert big.status_code == 413
    docs = (await assistant_app.get(url, headers=auth(admin))).json()["result"]
    assert [d["file_name"] for d in docs] == ["cancel.md"]
    assert (await assistant_app.post(f"{url}/reindex", headers=auth(admin))).json()["result"][
        "reindexed"
    ] == 1
    assert (await assistant_app.delete(f"{url}/{docs[0]['id']}", headers=auth(admin))).status_code == 200
    orderer = await login(assistant_app, world.orderer.email)
    assert (await assistant_app.get(url, headers=auth(orderer))).status_code == 403


async def test_knowledge_tool_cites_title_and_heading(assistant_app, world, db, llm, embedder, monkeypatch):
    from app.agent.providers.fakes import call, reply
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "knowledge_min_similarity", 0.3)
    await rag.ingest_document(db, embedder, file_name="cancel.md", content=POLICY)
    await db.commit()
    tok = await login(assistant_app, world.orderer.email)
    conv = (await assistant_app.post("/api/v1/assistant/conversations", headers=auth(tok))).json()["result"]
    llm.queue(
        call(("search_knowledge_base", {"query": "when can a placed order be cancelled"})),
        reply("Until cutoff."),
    )
    await assistant_app.post(
        f"/api/v1/assistant/conversations/{conv['id']}/messages",
        headers=auth(tok),
        json={"text": "When can I cancel?"},
    )
    result = llm.requests[1]["messages"][-1].tool_result
    assert result["ok"] and result["passages"][0]["title"] == "Cancellation Policy"
    assert result["note"] == "Cite as [Title › Heading]."
