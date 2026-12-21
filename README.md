# Document Support Bot

Document Support Bot is a small Streamlit app for asking questions about your documents. It uses retrieval-augmented generation (RAG): the app looks for relevant passages first, then asks the language model to answer from those passages. Answers include source files and page numbers. If the documents do not contain an answer, the bot says so instead of guessing.

The app comes with a few sample help documents, and you can also upload your own. Sign up, start a chat, and try a question.

## What you need

- Python 3.11
- A Groq API key
- A LangSmith API key if you want tracing

The project is set up for Python 3.11. The first run also downloads the `all-MiniLM-L6-v2` embedding model, which runs locally and may take a little while.

The default chat model is set in `config.py` and can be overridden with `GROQ_MODEL` in your `.env` file.

## Run it locally

From the project folder, create and activate a virtual environment, then install the dependencies:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `.env` and add your `GROQ_API_KEY`. LangSmith tracing is configured with `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, and `LANGSMITH_PROJECT`; tracing needs a valid API key. The `LANGCHAIN_*` aliases are also included for compatibility. Keep your keys in `.env` and out of Git.

For Streamlit Community Cloud, add the key under your app's **Settings → Secrets** instead of relying on your local `.env`. For example:

```toml
GROQ_API_KEY = "your-groq-api-key"
GROQ_MODEL = "openai/gpt-oss-120b"
COOKIE_ENCRYPTION_KEY = "a-long-random-secret"
```

The app reads these values from Streamlit's secrets store. Save the settings, then retry the question. Never commit real keys to the repository.

## Password reset and Google sign-in

Password reset sends a single-use link that expires after 30 minutes. Configure an SMTP provider in `.env` locally or in the app's Streamlit Secrets. Use the public app URL in `APP_BASE_URL` when deployed. Port 465 uses TLS directly, and other ports use STARTTLS.

```toml
APP_BASE_URL = "https://supportbot-ai.streamlit.app"
SMTP_HOST = "your-smtp-host"
SMTP_PORT = "587"
SMTP_USERNAME = "your-smtp-username"
SMTP_PASSWORD = "your-smtp-password"
SMTP_FROM = "support@example.com"
```

For Google sign-in, create a Google OAuth client and register the app's callback URL, such as `https://supportbot-ai.streamlit.app/oauth2callback`. Add the following to Streamlit Secrets or to the local `.streamlit/secrets.toml` file. Keep any top-level settings above the `[auth]` section.

```toml
[auth]
redirect_uri = "https://supportbot-ai.streamlit.app/oauth2callback"
cookie_secret = "a-long-random-secret-for-streamlit-auth"

[auth.google]
client_id = "your-google-client-id"
client_secret = "your-google-client-secret"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
```

Use `http://localhost:8501/oauth2callback` for a local OAuth client. If an existing password account uses the same email, the user must enter its password once to link Google sign-in. The buttons become available when their settings are present. See the [Streamlit Google sign-in guide](https://docs.streamlit.io/develop/tutorials/authentication/google).

Start the app with:

```powershell
streamlit run app.py
```

Create an account in the browser, then sign in. The app keeps you signed in across refreshes with an encrypted browser cookie. It creates a local `COOKIE_ENCRYPTION_KEY` in `.env` if one is not already set. For a deployed app, set a stable random key in the deployment environment.

## Using the app

The sidebar contains your conversations, the upload control, and the knowledge base. Upload a PDF, TXT, Markdown, or DOCX file and choose whether it belongs to the current chat or your personal knowledge base. Uploads are limited to 10 MB per file. A file already uploaded to your account is detected by its content hash, so it is not indexed again.

The sample documents live in `knowledge_base/`: FAQ, Refund and Cancellation Policy, User Guide, Troubleshooting Guide, and Pricing Information. They are indexed automatically when the app starts. The app reuses the existing index for unchanged files, updates changed files, and reports files it cannot read.

For a question, the app searches the documents available to you and the current chat using semantic similarity. It keeps the strongest matching document context and gives that to the model. Chat-only uploads stay in their conversation; your knowledge-base files are available across your chats. The built-in documents are shared read-only. Every search is filtered so you cannot retrieve another user's files.

When there is no relevant passage, the bot replies: `I couldn't find relevant information in the available knowledge base.`

## Data on disk

By default, SQLite and Chroma data are stored under `data/`:

- `data/support_bot.db` stores accounts, conversations, messages, and document records.
- `data/chroma_db/` stores the document embeddings.

You can change these locations with `SUPPORT_BOT_DATA_DIR`, `SUPPORT_BOT_DB_PATH`, and `CHROMA_DIR` in `.env`.

## Checks

Run the core tests with:

```powershell
python -m pytest -q
```

You can also try the retrieval pipeline from a terminal after uploading a chat-scoped document. Replace the email, conversation ID, and question with your own:

```powershell
python cli.py you@example.com 00000000-0000-0000-0000-000000000000 "What are the support hours?"
```

For a quick manual check, ask one question answered by a document and another whose answer is missing. Then start a new chat to check that chat-only files stay in their original conversation. Logging into a second account is a useful check that uploaded documents remain private.

## Project files

```text
app.py                 Streamlit login and chat interface
knowledge_base/        Sample support documents
cli.py                 Command-line retrieval check
auth.py                Signup, login, and password hashing
db.py                  SQLite tables and database operations
ingest.py              File loading, chunking, and user document storage
preloaded_kb.py        Startup indexing for the shared sample documents
rag.py                 Retrieval and grounded answer generation
config.py              Model, paths, and retrieval settings
tests/test_core.py     Core tests
```
