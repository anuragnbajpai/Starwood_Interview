"""Run the Strands order assistant: python main.py --email alice.chen@example.com."""

import argparse
import os
from datetime import date

from app import SupportApplication
from model_config import (DEFAULT_LOCAL_MODEL, DEFAULT_OLLAMA_HOST, check_local_model,
                          create_model_factory)
from tools import JsonRepository


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the Strands order and returns assistant.")
    parser.add_argument("--email", required=True, help="Customer email for this demo session.")
    parser.add_argument("--data-dir", help="JSON directory; defaults to the project's data folder.")
    parser.add_argument("--provider", choices=("ollama", "bedrock"),
                        default=os.getenv("STRANDS_PROVIDER", "ollama"), help="Model provider; defaults to local Ollama.")
    parser.add_argument("--model-id", default=os.getenv("STRANDS_MODEL_ID"), help="Local model name or Bedrock model/inference profile ID.")
    parser.add_argument("--ollama-host", default=os.getenv("OLLAMA_HOST", DEFAULT_OLLAMA_HOST), help="Local Ollama server URL.")
    parser.add_argument("--region", default=os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-east-1")
    parser.add_argument("--as-of", type=date.fromisoformat, help="Optional YYYY-MM-DD demo date; otherwise today's New York date.")
    parser.add_argument("--trace", action="store_true", help="Print the rewritten query and selected agent.")
    args = parser.parse_args()

    try:
        if args.provider == "ollama":
            args.model_id = args.model_id or DEFAULT_LOCAL_MODEL
            check_local_model(args.ollama_host, args.model_id)
        model_factory = create_model_factory(args.provider, args.model_id, args.ollama_host, args.region)
        application = SupportApplication(args.email, JsonRepository(args.data_dir), model_factory,
                                         today=(lambda: args.as_of) if args.as_of else None)
    except Exception as exc:
        parser.exit(1, f"Could not initialize the assistant: {exc}\n")
    print(f"Order assistant for {application.user_email}. Type 'exit' to quit.")
    print(f"Model: {args.provider} / {args.model_id or 'SDK default'}")
    while True:
        try:
            message = input("You: ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if message.strip().casefold() in {"exit", "quit"}:
            break
        try:
            response = application.chat(message)
        except Exception as exc:
            print(f"Assistant: Could not complete this request: {exc}")
            continue
        if args.trace:
            print(f"[query={application.last_rewritten_query!r}; route={application.last_route}]")
        print(f"Assistant: {response}")


if __name__ == "__main__":
    main()
