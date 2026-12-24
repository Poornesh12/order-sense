"""Product search: hybrid (70% vector similarity, 30% trigram name similarity) with keyword fallback."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import telemetry
from app.agent.providers import EmbeddingClient
from app.models import DeliveryLocation, MenuItem, Product

VECTOR_WEIGHT, TRIGRAM_WEIGHT = 0.7, 0.3
CANDIDATES = 40


@dataclass
class ProductHit:
    product: Product
    unit_price: Decimal | None
    score: float


def product_embedding_text(p: Product) -> str:
    allergens = ", ".join(p.allergens) if p.allergens else "none listed"
    return f"{p.name}. Category: {p.category}. {p.description}. Allergens: {allergens}."


def _menu_join(stmt, location: DeliveryLocation | None):
    if location is None:
        return stmt.add_columns(literal(None).label("unit_price"))
    return stmt.join(
        MenuItem,
        and_(MenuItem.product_id == Product.id, MenuItem.menu_id == location.menu_id, MenuItem.is_available),
    ).add_columns(MenuItem.unit_price)


async def search_products(
    db: AsyncSession,
    query: str,
    *,
    location: DeliveryLocation | None = None,
    embedder: EmbeddingClient | None = None,
    limit: int = 10,
) -> tuple[list[ProductHit], str]:
    """Returns (hits, search_mode) where search_mode is "semantic" or "keyword"."""
    has_vectors = embedder is not None and bool(
        await db.scalar(select(func.count()).where(Product.embedding.is_not(None)))
    )
    if has_vectors:
        with telemetry.embedding_span(embedder.model, telemetry.query_cache_hit(embedder, query)):
            qvec = await embedder.embed_query(query)
        distance = Product.embedding.cosine_distance(qvec)
        trgm = func.similarity(Product.name, query)
        stmt = select(Product, (1 - distance).label("vec"), trgm.label("trgm")).where(
            Product.is_active, Product.embedding.is_not(None)
        )
        stmt = _menu_join(stmt, location).order_by(distance).limit(CANDIDATES)
        with telemetry.vector_search_span("products", CANDIDATES):
            rows = (await db.execute(stmt)).all()
        hits = [
            ProductHit(r.Product, r.unit_price, VECTOR_WEIGHT * float(r.vec) + TRIGRAM_WEIGHT * float(r.trgm))
            for r in rows
        ]
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit], "semantic"

    sim = func.greatest(func.word_similarity(query, Product.name), func.similarity(Product.name, query))
    stmt = select(Product, sim.label("sim")).where(
        Product.is_active,
        or_(
            Product.name.ilike(f"%{query}%"),
            Product.sku.ilike(f"{query}%"),
            Product.description.ilike(f"%{query}%"),
            sim > 0.3,
        ),
    )
    stmt = _menu_join(stmt, location).order_by(sim.desc(), Product.name).limit(limit)
    rows = (await db.execute(stmt)).all()
    return [ProductHit(r.Product, r.unit_price, float(r.sim)) for r in rows], "keyword"


async def embed_products(db: AsyncSession, embedder: EmbeddingClient, *, all_: bool = False) -> int:
    """Embed products that have no embedding or one from another model (or all of them)."""
    from app.core.time import now

    stmt = select(Product).order_by(Product.id)
    if not all_:
        stmt = stmt.where(or_(Product.embedding.is_(None), Product.embedding_model != embedder.model))
    products = list(await db.scalars(stmt))
    for i in range(0, len(products), 100):
        batch = products[i : i + 100]
        vectors = await embedder.embed_documents([(p.name, product_embedding_text(p)) for p in batch])
        for p, v in zip(batch, vectors, strict=True):
            p.embedding, p.embedding_model, p.embedding_updated_at = v, embedder.model, now()
    await db.flush()
    return len(products)
