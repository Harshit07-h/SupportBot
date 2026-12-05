import pytest

import auth
import db


def test_password_hash_and_verify():
    hashed = auth.hash_password("correct-horse-7")
    assert hashed != "correct-horse-7"
    assert auth.verify_password("correct-horse-7", hashed)
    assert not auth.verify_password("wrong-password", hashed)


def test_ingest_text_chunks_have_metadata(monkeypatch, tmp_path):
    pytest.importorskip("langchain_chroma")
    import ingest

    monkeypatch.setattr(ingest, "CHROMA_DIR", tmp_path / "chroma")
    monkeypatch.setattr(ingest, "embeddings", lambda: object())
    monkeypatch.setattr(ingest.db, "find_document_by_hash", lambda *_: None)
    inserted = {}

    class Store:
        def add_documents(self, docs, ids):
            inserted["docs"] = docs
            inserted["ids"] = ids

    monkeypatch.setattr(ingest, "collection_for_user", lambda _uid: Store())
    monkeypatch.setattr(ingest.db, "add_document", lambda *args: None)
    raw = ("Customer support policy and warranty instructions. " * 30).encode()
    doc_id, count, created = ingest.ingest_file(7, "conversation-a", raw, "guide.txt")
    assert created and count > 0
    assert len(inserted["docs"]) == count
    assert inserted["docs"][0].metadata["user_id"] == "7"
    assert inserted["docs"][0].metadata["conversation_id"] == "conversation-a"
    assert inserted["docs"][0].metadata["filename"] == "guide.txt"
    assert inserted["docs"][0].metadata["document_id"] == doc_id


def test_retrieval_is_user_and_conversation_scoped(monkeypatch):
    pytest.importorskip("langchain_groq")
    import rag
    from langchain_core.documents import Document

    captured = {}

    class Store:
        def similarity_search_with_score(self, query, k, filter):
            captured["filter"] = filter
            return [
                (Document(page_content="owned", metadata={"user_id": "11", "conversation_id": "conversation-11", "document_id": "doc-11"}), 1.0),
                (Document(page_content="other user", metadata={"user_id": "12", "conversation_id": "conversation-11", "document_id": "doc-12"}), 0.1),
                (Document(page_content="other chat", metadata={"user_id": "11", "conversation_id": "conversation-12", "document_id": "doc-13"}), 0.1),
            ]

    monkeypatch.setattr(rag, "collection_for_user", lambda _uid: Store())
    monkeypatch.setattr(rag.db, "list_documents", lambda _uid: [{"id": "doc-11", "filename": "notes.txt", "conversation_id": "conversation-11"}])
    result = rag.retrieve(11, "conversation-11", "question")
    assert [doc.page_content for doc, _score in result] == ["owned"]
    assert {"user_id": "11"} in captured["filter"]["$and"]
    assert {"document_id": "doc-11"} in captured["filter"]["$and"]


def test_retrieval_searches_preloaded_documents(monkeypatch):
    pytest.importorskip("langchain_groq")
    import rag
    from langchain_core.documents import Document

    class Store:
        def similarity_search_with_score(self, query, k, filter):
            assert query == "what is the pricing?"
            assert {"user_id": "system"} in filter["$and"]
            return [(
                Document(
                    page_content="The Plus plan costs $18 per month.",
                    metadata={
                        "user_id": "system",
                        "conversation_id": "global",
                        "document_id": "pricing-doc",
                        "filename": "Pricing_Information.md",
                        "page": 1,
                    },
                ),
                0.5,
            )]

    monkeypatch.setattr(rag.db, "list_documents", lambda _uid: [])
    monkeypatch.setattr(
        rag.preloaded_kb,
        "list_documents",
        lambda: [{"id": "pricing-doc", "filename": "Pricing_Information.md", "conversation_id": None, "preloaded": True}],
    )
    monkeypatch.setattr(rag.preloaded_kb, "collection", lambda: Store())

    result = rag.retrieve(3, "conversation-3", "what is the pricing?")
    assert len(result) == 1
    assert result[0][0].metadata["filename"] == "Pricing_Information.md"


def test_out_of_scope_question_uses_fallback_without_calling_llm(monkeypatch):
    pytest.importorskip("langchain_groq")
    import rag

    monkeypatch.setattr(rag, "retrieve", lambda *_: [])
    stream, sources = rag.answer_stream(1, "c-1", "unrelated question")
    assert "".join(stream) == "I couldn't find relevant information in the available knowledge base."
    assert sources == []


def test_duplicate_file_lookup_is_user_scoped(monkeypatch):
    class FakeConnection:
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def execute(self, query, params):
            assert "WHERE user_id=? AND file_hash=?" in query
            assert params == (17, "file-hash")
            return self
        def fetchone(self):
            return None

    monkeypatch.setattr(db, "connect", lambda: FakeConnection())
    assert db.find_document_by_hash(17, "file-hash") is None

