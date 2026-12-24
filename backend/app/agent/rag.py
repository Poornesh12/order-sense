"""Knowledge base: Markdown chunking, ingestion (with hash skip) and retrieval with a similarity floor."""

import hashlib
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import telemetry
from app.agent.providers import EmbeddingClient, resolve_embeddings
from app.models import KnowledgeChunk, KnowledgeDocument

TARGET_CHARS = 1500
OVERLAP_CHARS = 200
_HEADING = re.compile(r"^(#{1,3})\s+(.*\S)\s*$")


@dataclass
class Chunk:
    heading_path: str
    content: str


def _paragraphs(lines: list[str]) -> list[str]:
    """Group lines into paragraphs; a fenced code block is always one paragraph."""
    paras, cur, fenced = [], [], False
    for line in lines:
        if line.strip().startswith("```"):
            fenced = not fenced
            cur.append(line)
            if not fenced:  # closing fence ends the block
                paras.append("\n".join(cur))
                cur = []
            continue
        if not fenced and not line.strip():
            if cur:
                paras.append("\n".join(cur))
                cur = []
            continue
        cur.append(line)
    if cur:
        paras.append("\n".join(cur))
    return paras


def _pack(paragraphs: list[str]) -> list[str]:
    chunks, cur = [], ""
    for p in paragraphs:
        if cur and len(cur) + len(p) + 2 > TARGET_CHARS:
            chunks.append(cur)
            tail = cur[-OVERLAP_CHARS:]
            # start the overlap at a word boundary, and never inside a code block
            tail = "" if "```" in tail else tail[tail.find(" ") + 1 :] if " " in tail else tail
            cur = (tail + "\n\n" + p) if tail else p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def chunk_markdown(text: str) -> list[Chunk]:
    """Split on #–### headings (keeping the heading path), then pack paragraphs to ~1,500 chars with
    ~200 chars of overlap. Never splits inside a fenced code block."""
    sections: list[tuple[list[str], list[str]]] = []
    path: list[str] = []
    body: list[str] = []
    fenced = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
        m = None if fenced else _HEADING.match(line)
        if m:
            if any(x.strip() for x in body):
                sections.append((list(path), body))
            level = len(m.group(1))
            path = [*path[: level - 1], m.group(2)]
            body = []
        else:
            body.append(line)
    if any(x.strip() for x in body):
        sections.append((list(path), body))
    out = []
    for heading, lines in sections:
        for piece in _pack(_paragraphs(lines)):
            out.append(Chunk(" › ".join(heading), piece.strip()))
    return out


def title_of(text: str, fallback: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


async def ingest_document(
    db: AsyncSession,
    embedder: EmbeddingClient,
    *,
    file_name: str,
    content: str,
    uploaded_by: int | None = None,
    force: bool = False,
) -> tuple[KnowledgeDocument, bool]:
    """Create or replace a document by file name. Returns (document, re-embedded?)."""
    digest = hashlib.sha256(content.encode()).hexdigest()
    doc = await db.scalar(select(KnowledgeDocument).where(KnowledgeDocument.file_name == file_name))
    if doc and doc.content_hash == digest and doc.embedding_model == embedder.model and not force:
        return doc, False
    title = title_of(content, file_name.rsplit(".", 1)[0].replace("-", " ").title())
    chunks = chunk_markdown(content)
    vectors = await embedder.embed_documents([(title, f"{c.heading_path}\n{c.content}") for c in chunks])
    if doc is None:
        # chunks=[] up front: touching an unloaded relationship would lazy-load, which async sessions forbid
        doc = KnowledgeDocument(
            file_name=file_name, title=title, content_hash=digest, content=content, chunks=[]
        )
        db.add(doc)
        await db.flush()
    else:
        await db.refresh(doc, ["chunks"])
        doc.chunks.clear()
        await db.flush()
    doc.title, doc.content, doc.content_hash = title, content, digest
    doc.embedding_model, doc.uploaded_by, doc.chunk_count = embedder.model, uploaded_by, len(chunks)
    for i, (c, v) in enumerate(zip(chunks, vectors, strict=True)):
        doc.chunks.append(
            KnowledgeChunk(chunk_index=i, heading_path=c.heading_path, content=c.content, embedding=v)
        )
    await db.flush()
    return doc, True


@dataclass
class KnowledgeHit:
    title: str
    heading: str
    content: str
    similarity: float


async def search_knowledge(
    db: AsyncSession, embedder: EmbeddingClient, query: str, limit: int = 5
) -> list[KnowledgeHit]:
    with telemetry.embedding_span(embedder.model, telemetry.query_cache_hit(embedder, query)):
        qvec = await embedder.embed_query(query)
    distance = KnowledgeChunk.embedding.cosine_distance(qvec)
    with telemetry.vector_search_span("knowledge_chunks", limit):
        rows = (
            await db.execute(
                select(KnowledgeChunk, KnowledgeDocument.title, (1 - distance).label("sim"))
                .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
                .order_by(distance)
                .limit(limit)
            )
        ).all()
    floor = resolve_embeddings().min_similarity
    return [
        KnowledgeHit(title, chunk.heading_path, chunk.content, round(float(sim), 3))
        for chunk, title, sim in rows
        if float(sim) >= floor
    ]
