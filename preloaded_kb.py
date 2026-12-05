"""Index and query the shared, project-provided knowledge base."""

import hashlib
import threading
from pathlib import Path
from typing import Any

import chromadb
from langchain_chroma import Chroma

import ingest
from config import ALLOWED_EXTENSIONS, BASE_DIR, CHROMA_DIR

KNOWLEDGE_BASE_DIR = BASE_DIR / "knowledge_base"
COLLECTION_NAME = "support_bot_preloaded_kb"
_lock = threading.Lock()
_store: Chroma | None = None


def collection() -> Chroma:
    global _store
    if _store is None:
        CHROMA_DIR.mkdir(parents=True, exist_ok=True)
        _store = Chroma(
            collection_name=COLLECTION_NAME,
            embedding_function=ingest.embeddings(),
            persist_directory=str(CHROMA_DIR),
            collection_metadata={"hnsw:space": "l2"},
        )
    return _store


def _relative_key(path: Path) -> str:
    return path.relative_to(KNOWLEDGE_BASE_DIR).as_posix()


def _document_id(relative_key: str, digest: str) -> str:
    path_hash = hashlib.sha256(relative_key.casefold().encode("utf-8")).hexdigest()[:16]
    return f"builtin_{path_hash}_{digest[:16]}"


def _files() -> list[Path]:
    KNOWLEDGE_BASE_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(
        path for path in KNOWLEDGE_BASE_DIR.rglob("*")
        if path.is_file() and path.suffix.lower().lstrip(".") in ALLOWED_EXTENSIONS
    )


def initialize() -> tuple[list[dict[str, Any]], list[str]]:
    """Index changed files once and keep prior indexed copies if an update fails."""
    with _lock:
        store = collection()
        stored = store._collection.get(include=["metadatas"])
        existing_by_path: dict[str, list[dict[str, Any]]] = {}
        for metadata in stored.get("metadatas") or []:
            if metadata.get("relative_path") and metadata.get("document_id"):
                existing_by_path.setdefault(metadata["relative_path"], []).append(metadata)

        visible: list[dict[str, Any]] = []
        errors: list[str] = []
        current_keys: set[str] = set()
        for path in _files():
            relative_key = _relative_key(path)
            current_keys.add(relative_key)
            entry = {
                "filename": path.name,
                "file_type": path.suffix[1:].upper(),
                "status": "Available",
                "chunk_count": 0,
            }
            try:
                file_bytes = path.read_bytes()
                chunks, digest = ingest.load_and_split(file_bytes, path.name)
                matches = existing_by_path.get(relative_key, [])
                current = next((m for m in matches if m.get("file_hash") == digest), None)
                if current:
                    entry["chunk_count"] = sum(1 for m in matches if m.get("document_id") == current["document_id"])
                    visible.append(entry)
                    continue

                document_id = _document_id(relative_key, digest)
                for index, chunk in enumerate(chunks):
                    chunk.metadata.update({
                        "user_id": "system",
                        "conversation_id": "global",
                        "document_id": document_id,
                        "relative_path": relative_key,
                        "file_hash": digest,
                        "chunk_index": index,
                    })
                store.add_documents(chunks, ids=[f"{document_id}:{i}" for i in range(len(chunks))])
                old_ids = {m["document_id"] for m in matches if m.get("document_id") != document_id}
                for old_id in old_ids:
                    store.delete(where={"document_id": old_id})
                entry["chunk_count"] = len(chunks)
            except Exception as exc:
                entry["status"] = "Could not load"
                errors.append(f"{path.name}: {exc}")
                # Keep serving the last successful index for this file, if any.
                old = existing_by_path.get(relative_key, [])
                entry["chunk_count"] = len(old)
            visible.append(entry)

        for relative_key, metadata in existing_by_path.items():
            if relative_key not in current_keys:
                for document_id in {m["document_id"] for m in metadata if m.get("document_id")}:
                    try:
                        store.delete(where={"document_id": document_id})
                    except Exception as exc:
                        errors.append(f"Could not remove deleted knowledge-base file {relative_key}: {exc}")
        return visible, errors


def list_documents() -> list[dict[str, Any]]:
    """Return currently indexed documents in the shared collection."""
    if _store is not None:
        metadata_collection = _store._collection
    elif CHROMA_DIR.exists():
        try:
            client = chromadb.PersistentClient(path=str(CHROMA_DIR))
            metadata_collection = client.get_collection(COLLECTION_NAME)
        except Exception:
            return []
    else:
        return []
    result = metadata_collection.get(include=["metadatas"])
    docs: dict[str, dict[str, Any]] = {}
    counts: dict[str, int] = {}
    for metadata in result.get("metadatas") or []:
        document_id = metadata.get("document_id")
        if not document_id:
            continue
        counts[document_id] = counts.get(document_id, 0) + 1
        docs[document_id] = {
            "id": document_id,
            "filename": metadata.get("filename", metadata.get("relative_path", "Knowledge base document")),
            "conversation_id": None,
            "file_hash": metadata.get("file_hash"),
            "chunk_count": 0,
            "preloaded": True,
        }
    for document_id, doc in docs.items():
        doc["chunk_count"] = counts[document_id]
    return sorted(docs.values(), key=lambda item: item["filename"].casefold())
