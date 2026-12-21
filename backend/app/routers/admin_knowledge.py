from fastapi import APIRouter, Depends, UploadFile
from sqlalchemy import select

from app.agent import rag
from app.agent.deps import get_embedding_client
from app.core.database import DBSessionDep, ReadDBSessionDep, transaction
from app.core.dependencies import RequirePermission
from app.core.errors_assistant import AssistantNotConfiguredError, FileTooLargeError, UnsupportedFileError
from app.core.exceptions import NotFoundError
from app.core.responses import ok
from app.models import KnowledgeDocument
from app.services import audit

router = APIRouter(prefix="/admin/knowledge", tags=["admin"])
Admin = RequirePermission("admin:knowledge")
MAX_BYTES = 1024 * 1024


def doc_out(d: KnowledgeDocument) -> dict:
    return {
        "id": d.id,
        "title": d.title,
        "file_name": d.file_name,
        "chunk_count": d.chunk_count,
        "embedding_model": d.embedding_model,
        "updated_at": d.updated_at,
        "size": len(d.content),
    }


def _need(embedder):
    if embedder is None:
        raise AssistantNotConfiguredError("Embeddings need GEMINI_API_KEY")
    return embedder


@router.get("")
async def list_documents(_: Admin, db: ReadDBSessionDep):
    docs = await db.scalars(select(KnowledgeDocument).order_by(KnowledgeDocument.title))
    return ok([doc_out(d) for d in docs])


@router.post("", status_code=201)
async def upload(file: UploadFile, actor: Admin, db: DBSessionDep, embedder=Depends(get_embedding_client)):
    name = (file.filename or "").rsplit("/", 1)[-1]
    if not name.lower().endswith((".md", ".txt")):
        raise UnsupportedFileError("Upload a .md or .txt file")
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise FileTooLargeError("Documents can be at most 1 MB")
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise UnsupportedFileError("The file must be UTF-8 text") from None
    async with transaction(db):
        doc, embedded = await rag.ingest_document(
            db, _need(embedder), file_name=name, content=content, uploaded_by=actor.id
        )
        await audit.record(
            db,
            actor,
            "knowledge.uploaded",
            "knowledge_document",
            doc.id,
            {"file_name": name, "re_embedded": embedded},
        )
    await db.refresh(doc)  # load server-generated timestamps before serialising
    return ok({**doc_out(doc), "re_embedded": embedded}, status_code=201, message="created")


@router.delete("/{doc_id}")
async def delete(doc_id: int, actor: Admin, db: DBSessionDep):
    async with transaction(db):
        doc = await db.get(KnowledgeDocument, doc_id)
        if doc is None:
            raise NotFoundError("Document not found")
        await audit.record(
            db, actor, "knowledge.deleted", "knowledge_document", doc.id, {"file_name": doc.file_name}
        )
        await db.delete(doc)
    return ok({"deleted": True})


@router.post("/reindex")
async def reindex(actor: Admin, db: DBSessionDep, embedder=Depends(get_embedding_client)):
    embedder = _need(embedder)
    count = 0
    async with transaction(db):
        for doc in list(await db.scalars(select(KnowledgeDocument))):
            await rag.ingest_document(
                db,
                embedder,
                file_name=doc.file_name,
                content=doc.content,
                uploaded_by=doc.uploaded_by,
                force=True,
            )
            count += 1
        await audit.record(db, actor, "knowledge.reindexed", "knowledge_document", "*", {"documents": count})
    return ok({"reindexed": count})
