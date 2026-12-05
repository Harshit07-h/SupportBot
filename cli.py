"""Minimal pipeline smoke check: retrieve and stream a grounded answer."""

import argparse
import sys

import db
from config import FALLBACK_ANSWER
from rag import answer_stream


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask a question using a user's ingested support documents.")
    parser.add_argument("email", help="account email that owns the conversation")
    parser.add_argument("conversation_id", help="UUID of a conversation containing documents")
    parser.add_argument("question", nargs="+", help="question to answer from retrieved documents")
    args = parser.parse_args()

    db.init_db()
    user = db.get_user(args.email)
    if not user or not db.conversation_belongs_to(args.conversation_id, int(user["id"])):
        print("Account or conversation not found.", file=sys.stderr)
        return 2
    try:
        stream, _sources = answer_stream(int(user["id"]), args.conversation_id, " ".join(args.question), db.recent_turns(args.conversation_id, int(user["id"])))
        for token in stream:
            print(token, end="", flush=True)
        print()
        return 0
    except Exception:
        print(FALLBACK_ANSWER, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

