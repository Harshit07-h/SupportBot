"""Document loading, chunking, embedding and Chroma persistence."""

import hashlib
import re
import uuid
from pathlib import Path

from langchain_chroma import Chroma
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.document_loaders import PyPDFLoader, Docx2txtLoader
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_core.documents import Document

import db
from config import ALLOWED_EXTENSIONS, CHROMA_DIR, CHUNK_OVERLAP, CHUNK_SIZE, MAX_FILE_BYTES

_embeddings = None


def embeddings():
    global _embeddings
    if _embeddings is None:
        model_name = "sentence-transformers/all-MiniLM-L6-v2"
        model_kwargs = {"device": "cpu"}
        try:
            # Use the complete local snapshot without Hub checks when it is
            # already cached; first-time users can still download it normally.
            from huggingface_hub import snapshot_download
            model_name = snapshot_download(model_name, local_files_only=True)
            model_kwargs["local_files_only"] = True
        except Exception:
            pass
        _embeddings = HuggingFaceEmbeddings(model_name=model_name, model_kwargs=model_kwargs, encode_kwargs={"normalize_embeddings": True})
    return _embeddings


def _safe_filename(name: str) -> str:
    # Ignore client-supplied paths and remove characters unsafe for logs/metadata.
    base = Path(name.replace("\\", "/")).name
    safe = re.sub(r"[^A-Za-z0-9._() -]", "_", base).strip(" .")
    return safe[:180] or "uploaded_document"


def load_and_split(file_bytes: bytes, filename: str) -> tuple[list[Document], str]:
    safe_name = _safe_filename(filename)
    suffix = Path(safe_name).suffix.lower().lstrip(".")
    if suffix not in ALLOWED_EXTENSIONS:
        raise ValueError("Unsupported file type. Upload a PDF, TXT, MD, or DOCX file.")
    if not file_bytes:
        raise ValueError("This file is empty.")
    if len(file_bytes) > MAX_FILE_BYTES:
        raise ValueError("Files must be 10 MB or smaller.")
    digest = hashlib.sha256(file_bytes).hexdigest()
    try:
        if suffix == "pdf":
            import tempfile
            with tempfile.TemporaryDirectory() as temp_dir:
                temp_path = Path(temp_dir) / "uploaded.pdf"
                temp_path.write_bytes(file_bytes)
                # Close the writer before PyPDFLoader opens the file; Windows locks
                # an open NamedTemporaryFile and prevents the loader from reopening it.
                docs = PyPDFLoader(str(temp_path)).load()
            for doc in docs:
                doc.metadata["page"] = int(doc.metadata.get("page", 0)) + 1
        elif suffix == "docx":
            import tempfile
            with tempfile.TemporaryDirectory() as temp_dir:
                temp_path = Path(temp_dir) / "uploaded.docx"
                temp_path.write_bytes(file_bytes)
                docs = Docx2txtLoader(str(temp_path)).load()
        else:
            text = file_bytes.decode("utf-8-sig")
            docs = [Document(page_content=text, metadata={"page": 1})]
    except Exception as exc:
        raise ValueError("We couldn't read this file. Check that it is a valid, unencrypted document.") from exc
    for doc in docs:
        doc.metadata["page"] = int(doc.metadata.get("page", 1) or 1)
        doc.metadata["filename"] = safe_name
    docs = [d for d in docs if d.page_content and d.page_content.strip()]
    if not docs:
        raise ValueError("No readable text was found in this file.")
    chunks = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP).split_documents(docs)
    if not chunks:
        raise ValueError("No readable text was found in this file.")
    return chunks, digest


def collection_for_user(user_id: int) -> Chroma:
    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    return Chroma(collection_name=f"user_{user_id}", embedding_function=embeddings(), persist_directory=str(CHROMA_DIR), collection_metadata={"hnsw:space": "l2"})


def ingest_file(user_id: int, conversation_id: str, file_bytes: bytes, filename: str, knowledge_base: bool = False) -> tuple[str, int, bool]:
    chunks, digest = load_and_split(file_bytes, filename)
    scope_conversation = None if knowledge_base else conversation_id
    existing = db.find_document_by_hash(user_id, digest)
    if existing:
        if existing["conversation_id"] != scope_conversation:
            store = collection_for_user(user_id)
            stored = store._collection.get(where={"document_id": existing["id"]}, include=["metadatas"])
            ids = stored.get("ids", [])
            old_metadatas = stored.get("metadatas", [])
            if not ids:
                raise ValueError("This file is registered but its stored chunks are missing. Delete it and upload it again.")
            new_metadatas = [dict(metadata, conversation_id=scope_conversation or "global") for metadata in old_metadatas]
            store._collection.update(ids=ids, metadatas=new_metadatas)
            try:
                db.update_document_scope(existing["id"], user_id, scope_conversation)
            except Exception:
                store._collection.update(ids=ids, metadatas=old_metadatas)
                raise
            return existing["id"], existing["chunk_count"], True
        return existing["id"], existing["chunk_count"], False
    document_id = str(uuid.uuid4())
    for index, chunk in enumerate(chunks):
        chunk.metadata.update({"user_id": str(user_id), "conversation_id": scope_conversation or "global", "document_id": document_id, "chunk_index": index})
    store = collection_for_user(user_id)
    # Add vectors first; if persistence fails no document row is committed.
    store.add_documents(chunks, ids=[f"{document_id}:{i}" for i in range(len(chunks))])
    try:
        db.add_document(user_id, scope_conversation, _safe_filename(filename), digest, len(chunks), document_id)
    except Exception:
        store.delete(where={"document_id": document_id})
        raise
    return document_id, len(chunks), True


def delete_file(user_id: int, document_id: str) -> bool:
    doc = db.get_document(document_id, user_id)
    if not doc:
        return False
    collection_for_user(user_id).delete(where={"document_id": document_id})
    db.delete_document(document_id, user_id)
    return True

