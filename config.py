"""Application configuration. Secrets are loaded from the process environment."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("SUPPORT_BOT_DATA_DIR", BASE_DIR / "data"))
DB_PATH = Path(os.getenv("SUPPORT_BOT_DB_PATH", DATA_DIR / "support_bot.db"))
CHROMA_DIR = Path(os.getenv("CHROMA_DIR", DATA_DIR / "chroma_db"))

# Groq shut down llama-3.3-70b-versatile for developer tier on 2026-08-16.
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
TEMPERATURE = 0
CHUNK_SIZE = 800
CHUNK_OVERLAP = 120
TOP_K = 4
RELEVANCE_THRESHOLD = 0.20
HISTORY_TURNS = 6
AUTH_SESSION_DAYS = 30
MAX_FILE_BYTES = 10 * 1024 * 1024
ALLOWED_EXTENSIONS = {"pdf", "txt", "md", "docx"}
FALLBACK_ANSWER = "I couldn't find relevant information in the available knowledge base."

