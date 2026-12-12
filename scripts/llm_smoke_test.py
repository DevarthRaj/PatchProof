import os
import sys
from pathlib import Path

from adaption import Adaption
from dotenv import load_dotenv


def main():
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    if os.getenv("REPLAY") == "1":
        print("LLM smoke skipped in replay mode.")
        return 0
    if not os.getenv("ADAPTION_API_KEY") or not os.getenv("ADAPTION_MODEL"):
        print("LLM unavailable, rules only. Set ADAPTION_API_KEY and ADAPTION_MODEL for a live smoke call.")
        return 0

    try:
        with Adaption(timeout=10.0, max_retries=1) as client:
            models = client.models.list()
            print("Available models", [model.id for model in models.data])
            response = client.responses.create(
                model=os.environ["ADAPTION_MODEL"],
                instructions='Return JSON only with a "status" field.',
                input="Return an OK status for this connectivity check.",
            )
            print(response.output_text)
    except Exception as exc:
        print(f"Adaption smoke failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
