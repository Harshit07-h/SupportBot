# Document Support Bot

A small Streamlit RAG app with email/password accounts, per-user persisted Chroma collections, a shared preloaded help-center knowledge base, chat-scoped and account-wide user documents, conversation history, and source snippets. It answers from retrieved documents only and shows filename/page citations.

## Requirements

- Python 3.11
- On Windows, use the specified Python 3.11 interpreter; the pinned Chroma native dependency has a CPython 3.11 wheel.
- A Groq API key
- Optional LangSmith API key for hosted traces
- On first run, sentence-transformers downloads `all-MiniLM-L6-v2` locally

The default Groq model is `openai/gpt-oss-120b`. Groq's model documentation lists `llama-3.3-70b-versatile` as shut down for developer-tier use on August 16, 2026; set `GROQ_MODEL` if you have access to another supported model. See [Groq's model list](https://console.groq.com/docs/models) and [deprecation notice](https://console.groq.com/docs/deprecations).

## Setup and run

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Put `GROQ_API_KEY` and, optionally, `LANGSMITH_API_KEY` in `.env`. Current LangSmith docs use `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`, and `LANGSMITH_PROJECT=capstone`; compatible `LANGCHAIN_*` aliases are included too. No credentials are committed. Then start the app:

```powershell
streamlit run app.py
```

Create an account and ask about the sample help-center content immediately. The sidebar lists the built-in documents in `knowledge_base/`: FAQ, Refund and Cancellation Policy, User Guide, Troubleshooting Guide, and Pricing Information. At startup, supported files in that folder are loaded, split, embedded with the existing local MiniLM model, and persisted in the shared `support_bot_preloaded_kb` Chroma collection. Unchanged files are not re-embedded; changed files are refreshed, and deleted files are removed from that collection. If a file cannot be read, the app reports it and continues with other available files.

Login sessions persist across browser refreshes using an encrypted browser cookie backed by a revocable, expiring SQLite session. On first run, the app generates `COOKIE_ENCRYPTION_KEY` in the ignored local `.env` if it is blank; deployments should provide a stable, random value through their environment configuration.

User uploads remain available from the sidebar. Choose **This chat only** or **My knowledge base** before uploading a PDF, TXT, MD, or DOCX file. Conversation-scoped documents are only available in that conversation; a user's documents remain isolated from other accounts. The built-in knowledge base is shared read-only across accounts. Duplicate user-file content is detected by SHA-256 per user, and the 10 MB upload limit is enforced before parsing.

Retrieval is automatic: the app targets a matching filename when the question mentions it; otherwise it compares this conversation's documents, the user's knowledge base, and the built-in knowledge base, then answers from the strongest matching source group. Answers are grounded in retrieved context and include filename/page citations. When no relevant content is found, the app replies: `I couldn't find relevant information in the available knowledge base.`

## Verify

Run the small core suite:

```powershell
python -m pytest -q
```

To verify the retrieval spine from a terminal after uploading a chat-scoped document, use that account email and conversation UUID:

```powershell
python cli.py you@example.com 00000000-0000-0000-0000-000000000000 "What are the support hours?"
```

The CLI streams an answer with citations or returns the grounded fallback when retrieval finds no relevant chunks.

Manual end-to-end check:

1. Sign up and upload a text or PDF file. Confirm the upload toast reports its chunk count.
2. Ask a question whose answer appears in the document; confirm the answer cites filename and page inline.
3. Ask for information absent from the document; confirm the grounded fallback appears.
4. Start a new chat. A chat-only document should not be retrieved there; a knowledge-base document should be.
5. Log out, create another account, and confirm it has no access to the first account's files.

Conversation history is persisted in SQLite and limited to the last 6 turns when sent to the model. Chroma stores embeddings locally under `data/chroma_db/`; SQLite stores users, conversations, messages, and document records under `data/support_bot.db` by default. Configure alternate paths with `SUPPORT_BOT_DATA_DIR`, `SUPPORT_BOT_DB_PATH`, and `CHROMA_DIR`.

## Project layout

```text
app.py                 Streamlit auth/chat UI
knowledge_base/        preloaded sample support documents
cli.py                 command-line retrieval smoke check
auth.py                bcrypt authentication helpers
db.py                  SQLite schema and scoped CRUD
ingest.py              document loading, chunking, Chroma persistence
preloaded_kb.py        shared built-in Chroma collection and startup indexing
rag.py                 filtered retrieval and grounded streamed answers
config.py              model, limits, paths, and retrieval settings
tests/test_core.py     focused core tests
```

