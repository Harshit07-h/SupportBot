"""Streamlit entry point: auth and the single-page document chat."""

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import os
import re
import secrets
import logging
from pathlib import Path

ADMIN_EMAIL = "hasijaharshit4@gmail.com"

def show_admin():
    email = (st.session_state.get("email") or "").strip().lower()
    if email != ADMIN_EMAIL.lower():
        return

    with st.sidebar.expander("Admin"):
        pwd = st.text_input("Admin password", type="password", key="admin_pwd")
        if not pwd:
            return
        if pwd != st.secrets.get("ADMIN_PASSWORD"):
            st.error("Wrong password")
            return

        with open("data/support_bot.db", "rb") as f:
            st.download_button(
                "Download database",
                f,
                file_name="support_bot.db",
            )

import streamlit as st
# streamlit-cookies-manager 0.2.0 uses st.cache for its derived Fernet key;
# Streamlit 1.68 removed that alias, and cache_data is equivalent here.
if not hasattr(st, "cache"):
    st.cache = st.cache_data


def _load_cloud_secrets_into_environment() -> None:
    """Expose Streamlit Cloud secrets to integrations that read os.environ."""
    secret_names = (
        "GROQ_API_KEY",
        "GROQ_MODEL",
        "COOKIE_ENCRYPTION_KEY",
        "LANGSMITH_TRACING",
        "LANGSMITH_API_KEY",
        "LANGSMITH_PROJECT",
        "LANGCHAIN_TRACING_V2",
        "LANGCHAIN_API_KEY",
        "LANGCHAIN_PROJECT",
        "APP_BASE_URL",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USERNAME",
        "SMTP_PASSWORD",
        "SMTP_FROM",
    )
    try:
        cloud_secrets = st.secrets
        for name in secret_names:
            value = cloud_secrets.get(name)
            if value is not None and str(value).strip() and not os.getenv(name):
                os.environ[name] = str(value)
    except Exception:
        # Local runs without a secrets.toml file should continue to use .env.
        return


_load_cloud_secrets_into_environment()

from streamlit_cookies_manager import EncryptedCookieManager

import auth
import db
import ingest
import password_reset
import preloaded_kb
from config import ALLOWED_EXTENSIONS, FALLBACK_ANSWER, MAX_FILE_BYTES
from rag import answer_stream

st.set_page_config(page_title="Support Bot", page_icon="💬", layout="wide")


def _cookie_encryption_key() -> str:
    configured_key = os.getenv("COOKIE_ENCRYPTION_KEY", "").strip()
    if configured_key:
        return configured_key

    # Generate a local secret once for existing .env installations. It is
    # ignored by Git and keeps encrypted login cookies valid across restarts.
    env_path = Path(__file__).resolve().with_name(".env")
    secret = secrets.token_urlsafe(48)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    key_line = f"COOKIE_ENCRYPTION_KEY={secret}"
    replaced = False
    for index, line in enumerate(lines):
        if line.strip().startswith("COOKIE_ENCRYPTION_KEY="):
            lines[index] = key_line
            replaced = True
            break
    if not replaced:
        lines.append(key_line)
    env_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    os.environ["COOKIE_ENCRYPTION_KEY"] = secret
    return secret


COOKIE_NAME = "support_bot_session"
try:
    COOKIE_MANAGER = EncryptedCookieManager(
        prefix="document-support-bot/",
        password=_cookie_encryption_key(),
    )
except OSError:
    st.error("Could not save the cookie encryption key. Set COOKIE_ENCRYPTION_KEY in your .env file and restart.")
    st.stop()
if not COOKIE_MANAGER.ready():
    st.stop()

st.markdown(
    """
    <style>
    [data-testid="stSidebar"] {
        min-width: 500px;
        max-width: 700px;
    }
    [data-testid="stSidebar"] .st-key-profile_footer {
        position: sticky;
        bottom: 0;
        
        z-index: 100;
        padding: 0.65rem 0 0.35rem;
        margin-top: 1rem;
        background: var(--background-color);
        border-top: 1px solid rgba(128, 128, 128, 0.25);
    }
    [data-testid="stSidebar"] [class*="st-key-rename_chat_"] button,
    [data-testid="stSidebar"] [class*="st-key-delete_chat_"] button,
    [data-testid="stSidebar"] [class*="st-key-export_chat_"] button {
        width: 2.5rem !important;
        min-width: 2.5rem !important;
        max-width: 2.5rem !important;
        height: 2.5rem !important;
        padding: 0 !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)
db.init_db()


@st.cache_resource(show_spinner="Loading the built-in knowledge base…")
def _initialize_preloaded_kb():
    return preloaded_kb.initialize()


try:
    PRELOADED_DOCUMENTS, PRELOADED_ERRORS = _initialize_preloaded_kb()
except Exception as exc:
    PRELOADED_DOCUMENTS, PRELOADED_ERRORS = [], [f"The built-in knowledge base could not be initialized: {exc}"]

for key, default in {"user_id": None, "email": None, "name": None, "conversation_id": None}.items():
    st.session_state.setdefault(key, default)


def _display_name(email: str, name: str | None = None) -> str:
    cleaned_name = " ".join((name or "").split())
    if cleaned_name:
        return cleaned_name
    local_part = email.split("@", 1)[0]
    return local_part.replace("_", " ").replace(".", " ").replace("-", " ").title()


def _restore_login_from_cookie() -> None:
    token = COOKIE_MANAGER.get(COOKIE_NAME)
    if st.session_state.user_id is not None:
        user = db.get_auth_session_user(token)
        if user and int(user["id"]) == st.session_state.user_id:
            return
        for key in ("user_id", "email", "name", "conversation_id"):
            st.session_state[key] = None
    if not token:
        return
    user = db.get_auth_session_user(token)
    if user is None:
        db.delete_auth_session(token)
        try:
            del COOKIE_MANAGER[COOKIE_NAME]
            COOKIE_MANAGER.save()
        except KeyError:
            pass
        return
    st.session_state.user_id = int(user["id"])
    st.session_state.email = user["email"]
    st.session_state.name = _display_name(user["email"], user.get("name"))
    user_id = int(user["id"])
    conversation_id = user.get("conversation_id")
    if not conversation_id or not db.conversation_belongs_to(conversation_id, user_id):
        conversation_id = db.get_or_create_empty_conversation(user_id)
    st.session_state.conversation_id = conversation_id
    db.set_auth_session_conversation(token, conversation_id)


def _set_active_conversation(user_id: int, conversation_id: str) -> None:
    st.session_state.conversation_id = conversation_id
    db.set_auth_session_conversation(COOKIE_MANAGER.get(COOKIE_NAME), conversation_id)


def _finish_login(user_id: int, email: str) -> None:
    user = db.get_user_by_id(user_id)
    if not user:
        raise ValueError("Account not found.")
    email = user["email"]
    st.session_state.user_id = user_id
    st.session_state.email = email.strip().lower()
    st.session_state.name = _display_name(email, (user or {}).get("name"))
    conversation_id = db.get_or_create_empty_conversation(user_id)
    db.delete_auth_session(COOKIE_MANAGER.get(COOKIE_NAME))
    COOKIE_MANAGER[COOKIE_NAME] = db.create_auth_session(user_id, conversation_id)
    COOKIE_MANAGER.save()
    st.session_state.conversation_id = conversation_id
    st.rerun()


def _google_configured() -> bool:
    try:
        return bool(st.secrets.get("auth", {}).get("google"))
    except Exception:
        return False


def _google_login_flow() -> bool:
    """Handle the identity returned by Streamlit's Google OIDC provider."""
    if not st.user.get("is_logged_in", False):
        return False
    identity = st.user
    subject = str(identity.get("sub", ""))
    email = str(identity.get("email", "")).strip().lower()
    issuer = str(identity.get("iss", ""))
    verified = identity.get("email_verified") in (True, "true")
    if not subject or not email or not verified or issuer not in {"https://accounts.google.com", "accounts.google.com"}:
        st.error("Google did not provide a verified email address.")
        if st.button("Return to login"):
            st.logout()
        return True
    user_id = auth.google_login(subject, email, str(identity.get("name", "")))
    if user_id is not None:
        _finish_login(user_id, email)
    st.info("An account already uses this email. Enter its password to link Google sign-in.")
    with st.form("link_google_form"):
        password = st.text_input("Existing account password", type="password")
        submitted = st.form_submit_button("Link account", type="primary")
    if submitted:
        user_id = auth.link_google(subject, email, password)
        if user_id is None:
            st.error("Couldn't link the account. Check the password or use password reset.")
        else:
            _finish_login(user_id, email)
    if st.button("Cancel Google sign-in"):
        st.logout()
    return True


def _show_reset_password(token: str) -> None:
    st.title("Reset password")
    with st.form("reset_password_form"):
        password = st.text_input("New password", type="password")
        confirm = st.text_input("Confirm new password", type="password")
        submitted = st.form_submit_button("Reset password", type="primary")
    if submitted:
        if password != confirm:
            st.error("Passwords do not match.")
        else:
            try:
                password_hash = auth.hash_password(password)
                if db.reset_password(token, password_hash):
                    db.delete_auth_session(COOKIE_MANAGER.get(COOKIE_NAME))
                    try:
                        del COOKIE_MANAGER[COOKIE_NAME]
                        COOKIE_MANAGER.save()
                    except KeyError:
                        pass
                    for key in ("user_id", "email", "name", "conversation_id"):
                        st.session_state[key] = None
                    st.query_params.clear()
                    st.session_state.signup_notice = "Password reset. Please log in."
                    if st.user.get("is_logged_in", False):
                        st.logout()
                    st.rerun()
                else:
                    st.error("This reset link has expired or has already been used.")
            except ValueError as exc:
                st.error(str(exc))
    if st.button("Back to login"):
        st.query_params.clear()
        st.rerun()


def _chat_markdown(title: str, messages: list[dict]) -> str:
    lines = [f"# {title}", ""]
    for message in messages:
        speaker = "You" if message["role"] == "user" else "Assistant"
        lines.extend([f"## {speaker}", "", message["content"], ""])
        sources = message.get("sources") or []
        if sources:
            lines.append("**Sources**")
            for source in sources:
                lines.append(f"- {source.get('filename', 'document')}, p.{source.get('page', '?')}: {source.get('snippet', '')}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _export_filename(title: str) -> str:
    safe_title = re.sub(r"[^A-Za-z0-9_-]+", "_", title).strip("_-")[:60] or "conversation"
    return f"{safe_title}.md"


@st.dialog("Rename conversation")
def _rename_conversation_dialog(conversation_id: str, user_id: int, title: str) -> None:
    if not db.conversation_belongs_to(conversation_id, user_id):
        st.error("Conversation not found.")
        return
    key = f"rename_dialog_title_{conversation_id}"
    new_title = st.text_input(
        "Conversation name",
        value=title,
        placeholder="Enter a conversation name",
        label_visibility="collapsed",
        key=key,
    )
    cancel_col, save_col = st.columns(2)
    with cancel_col:
        if st.button("Cancel", key=f"cancel_rename_{conversation_id}", use_container_width=True):
            st.session_state.conversation_dialog = None
            st.rerun()
    with save_col:
        if st.button("Save name", key=f"confirm_rename_{conversation_id}", type="primary", use_container_width=True):
            try:
                db.rename_conversation(conversation_id, user_id, new_title)
                st.session_state.conversation_dialog = None
                st.session_state.conversation_menu_version += 1
                st.toast("Conversation renamed.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))


@st.dialog("Delete conversation")
def _delete_conversation_dialog(conversation_id: str, user_id: int, title: str) -> None:
    if not db.conversation_belongs_to(conversation_id, user_id):
        st.error("Conversation not found.")
        return
    st.write(f'Are you sure you want to delete **“{title}”**?')
    st.caption("This will also delete documents uploaded to this chat.")
    cancel_col, delete_col = st.columns(2)
    with cancel_col:
        if st.button("Cancel", key=f"cancel_delete_{conversation_id}", use_container_width=True):
            st.session_state.conversation_dialog = None
            st.rerun()
    with delete_col:
        if st.button("Delete", key=f"confirm_delete_{conversation_id}", type="primary", use_container_width=True):
            try:
                for doc in db.list_conversation_documents(conversation_id, user_id):
                    if not ingest.delete_file(user_id, doc["id"]):
                        raise RuntimeError("A chat document could not be removed.")
                if not db.delete_conversation(conversation_id, user_id):
                    raise ValueError("Conversation not found.")
                if st.session_state.conversation_id == conversation_id:
                    _set_active_conversation(user_id, db.get_or_create_empty_conversation(user_id))
                st.session_state.conversation_dialog = None
                st.session_state.conversation_menu_version += 1
                st.toast("Conversation deleted.")
                st.rerun()
            except Exception:
                st.error("Couldn't delete this conversation and its chat-only documents. Please retry.")


def show_auth() -> None:
    st.title("Document Support Bot")
    st.caption("Sign in to ask questions grounded in your documents.")
    signup_notice = st.session_state.pop("signup_notice", None)
    if signup_notice:
        st.success(signup_notice)
    if _google_login_flow():
        return
    login_tab, signup_tab = st.tabs(["Login", "Sign up"])
    with login_tab:
        with st.form("login_form"):
            email = st.text_input("Email", key="login_email")
            password = st.text_input("Password", type="password", key="login_password")
            submitted = st.form_submit_button("Log in", type="primary")
        if submitted:
            user_id = auth.login(email, password)
            if user_id is None:
                st.error("Email or password is incorrect.")
            else:
                st.session_state.pop("signup_notice", None)
                _finish_login(user_id, email)
        with st.expander("Forgot password?"):
            if not password_reset.configured():
                st.caption("Password reset is unavailable until email delivery is configured.")
            else:
                with st.form("forgot_password_form"):
                    reset_email = st.text_input("Account email")
                    request_link = st.form_submit_button("Send reset link")
                if request_link:
                    password_reset.request_reset(reset_email)
                    st.success("If an account exists for that email, a reset link will be sent.")
        google_ready = _google_configured()
        if st.button("Sign in with Google", disabled=not google_ready, use_container_width=True):
            st.login("google")
        if not google_ready:
            st.caption("Google sign-in is unavailable until OAuth is configured.")
    with signup_tab:
        with st.form("signup_form"):
            name = st.text_input("Name", key="signup_name")
            email = st.text_input("Email", key="signup_email")
            password = st.text_input("Password (at least 8 characters)", type="password", key="signup_password")
            confirm = st.text_input("Confirm password", type="password", key="signup_confirm")
            submitted = st.form_submit_button("Create account", type="primary")
        if submitted:
            if password != confirm:
                st.error("Passwords do not match.")
            else:
                try:
                    auth.signup(name, email, password)
                    st.session_state.signup_notice = "Account created. Please log in."
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))


def show_chat() -> None:
    user_id = st.session_state.user_id
    if not st.session_state.conversation_id or not db.conversation_belongs_to(st.session_state.conversation_id, user_id):
        _set_active_conversation(user_id, db.get_or_create_empty_conversation(user_id))
    conversation_id = st.session_state.conversation_id
    user = db.get_user(st.session_state.email)
    display_name = _display_name(st.session_state.email, (user or {}).get("name"))
    st.session_state.name = display_name

    with st.sidebar:
        menu_version = st.session_state.setdefault("conversation_menu_version", 0)
        if st.button("＋ New chat", use_container_width=True):
            _set_active_conversation(user_id, db.create_conversation(user_id))
            st.rerun()

        st.subheader("Conversations")
        for chat in db.list_conversations(user_id):
            label = chat["title"] if len(chat["title"]) <= 32 else chat["title"][:29] + "…"
            chat_col, rename_col, delete_col, export_col = st.columns([5, 0.65, 0.65, 0.65], gap="small")
            with chat_col:
                if st.button(label, key=f"chat_{chat['id']}", use_container_width=True, type="primary" if chat["id"] == conversation_id else "secondary"):
                    _set_active_conversation(user_id, chat["id"])
                    st.rerun()
            with rename_col:
                if st.button("✏️", key=f"rename_chat_{chat['id']}", help="Rename conversation", use_container_width=True):
                    st.session_state[f"rename_dialog_title_{chat['id']}"] = chat["title"]
                    st.session_state.conversation_dialog = {"action": "rename", "id": chat["id"], "title": chat["title"]}
                    st.rerun()
            with delete_col:
                if st.button("🗑️", key=f"delete_chat_{chat['id']}", help="Delete conversation", use_container_width=True):
                    st.session_state.conversation_dialog = {"action": "delete", "id": chat["id"], "title": chat["title"]}
                    st.rerun()
            with export_col:
                chat_messages = db.list_messages(chat["id"], user_id)
                if chat_messages:
                    st.download_button(
                        "⬇️",
                        data=_chat_markdown(chat["title"], chat_messages),
                        file_name=_export_filename(chat["title"]),
                        mime="text/markdown",
                        key=f"export_chat_{chat['id']}",
                        help="Export chat as Markdown",
                        use_container_width=True,
                    )

        st.divider()
        st.subheader("Upload documents")
        scope = st.radio("Add documents to", ["This chat only", "My knowledge base"], horizontal=True, key="upload_scope")
        uploader_generation = st.session_state.setdefault("uploader_generation", 0)
        uploads = st.file_uploader("Upload PDF, TXT, MD, or DOCX", type=sorted(ALLOWED_EXTENSIONS), accept_multiple_files=True, key=f"document_uploader_{uploader_generation}")
        handled_upload = False
        if uploads:
            for uploaded in uploads:
                upload_bytes = uploaded.getvalue()
                if uploaded.size > MAX_FILE_BYTES:
                    st.error(f"{uploaded.name}: files must be 10 MB or smaller.")
                    continue
                try:
                    with st.spinner(f"Reading {uploaded.name}…"):
                        _doc_id, count, created = ingest.ingest_file(user_id, conversation_id, upload_bytes, uploaded.name, knowledge_base=(scope == "My knowledge base"))
                    handled_upload = True
                    if created:
                        st.toast(f"Available in the selected scope: {uploaded.name} ({count} chunks).")
                    else:
                        st.info(f"{uploaded.name} is already available in the selected scope.")
                except ValueError as exc:
                    st.error(f"{uploaded.name}: {exc}")
                except Exception:
                    st.error(f"Couldn't process {uploaded.name}. Check the file and try again.")
            if handled_upload:
                # Clear the uploader after handling so a selected file isn't reprocessed
                # when the user switches conversations or asks a question.
                st.session_state.uploader_generation += 1
                st.rerun()

        st.subheader("Knowledge Base")
        st.markdown("**Preloaded**")
        if not PRELOADED_DOCUMENTS:
            st.caption("No preloaded documents are available.")
        for document in PRELOADED_DOCUMENTS:
            st.caption(f"📚 {document['filename']} · {document['file_type']}")
            if document["status"] != "Available":
                st.caption(f"Could not index {document['filename']}.")
        if PRELOADED_ERRORS:
            st.warning("Some preloaded documents could not be read or indexed. Other available documents can still be used.")
            with st.expander("Indexing details"):
                for error in PRELOADED_ERRORS:
                    st.caption(error)

        st.markdown("**User uploaded**")
        docs = db.list_documents(user_id)
        if not docs:
            st.caption("No documents yet.")
        for doc in docs:
            scope_label = "Knowledge base" if doc["conversation_id"] is None else "This chat" if doc["conversation_id"] == conversation_id else "Another chat"
            left, right = st.columns([4, 1])
            with left:
                st.caption(f"📄 {doc['filename']} · {scope_label} · {doc['chunk_count']} chunks")
            with right:
                if st.button("×", key=f"delete_{doc['id']}", help="Delete document"):
                    try:
                        with st.spinner("Deleting document…"):
                            ingest.delete_file(user_id, doc["id"])
                        st.session_state.uploader_generation += 1
                        st.toast(f"Deleted {doc['filename']}.")
                        st.rerun()
                    except Exception:
                        st.error("Couldn't delete that document. Please retry.")

        with st.container(key="profile_footer"):
            menu_open = st.session_state.setdefault("profile_menu_open", False)
            if st.button(
                f"👤  {display_name}  ",
                use_container_width=True,
                key="profile_menu_toggle",
            ):
                st.session_state.profile_menu_open = not menu_open
                st.rerun()
            if st.session_state.profile_menu_open:
                st.caption("  Email:  " + st.session_state.email)
                if st.button("Log out", use_container_width=True, key="profile_logout"):
                    db.delete_auth_session(COOKIE_MANAGER.get(COOKIE_NAME))
                    try:
                        del COOKIE_MANAGER[COOKIE_NAME]
                        COOKIE_MANAGER.save()
                    except KeyError:
                        pass
                    for key in ("user_id", "email", "name", "conversation_id"):
                        st.session_state[key] = None
                    st.session_state.profile_menu_open = False
                    if st.user.get("is_logged_in", False):
                        st.logout()
                    st.rerun()

    dialog = st.session_state.get("conversation_dialog")
    if dialog:
        if dialog["action"] == "rename":
            _rename_conversation_dialog(dialog["id"], user_id, dialog["title"])
        elif dialog["action"] == "delete":
            _delete_conversation_dialog(dialog["id"], user_id, dialog["title"])

    st.title("Document Support Bot")
    documents = db.list_documents(user_id)
    current_docs = [d for d in documents if d["conversation_id"] in (None, conversation_id)]
    current_docs.extend(PRELOADED_DOCUMENTS)
    messages = db.list_messages(conversation_id, user_id)
    if not messages:
        st.markdown("Ask a question about the available documents. Answers include source citations.")
        examples = ["What are the main points?", "How do I get started?", "What steps should I follow?"]
        cols = st.columns(3)
        for col, example in zip(cols, examples):
            with col:
                if st.button(example, use_container_width=True, disabled=not current_docs):
                    st.session_state.pending_question = example
                    st.rerun()

    for message in messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    placeholder = "Ask about your documents…" if current_docs else "No knowledge-base documents are available"
    question = st.chat_input(placeholder)
    if not question:
        question = st.session_state.pop("pending_question", None)
    if question:
        question = question.strip()
        if not question:
            return
        history = db.recent_turns(conversation_id, user_id, limit=6)
        db.add_message(conversation_id, user_id, "user", question)
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            try:
                with st.spinner("Searching your documents…"):
                    token_stream, sources = answer_stream(user_id, conversation_id, question, history)
                response = st.write_stream(token_stream)
                if not isinstance(response, str):
                    response = FALLBACK_ANSWER
                db.add_message(conversation_id, user_id, "assistant", response, sources)
            except Exception:
                logging.exception("Answer generation failed before streaming.")
                if not os.getenv("GROQ_API_KEY", "").strip():
                    error = "Groq API key is missing. Add GROQ_API_KEY in the Streamlit Cloud app's Settings > Secrets, then retry."
                else:
                    error = "I couldn't complete that request. Please retry; your chat is still available."
                st.error(error)
                db.add_message(conversation_id, user_id, "assistant", error)
        st.rerun()


reset_token = st.query_params.get("reset_token")
if reset_token:
    _show_reset_password(reset_token)
    st.stop()

_restore_login_from_cookie()

if st.session_state.user_id is None:
    show_auth()
else:
    show_chat()

show_admin()
