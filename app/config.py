import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DEMO_BASE_URL = os.getenv("DEMO_BASE_URL") or f"http://127.0.0.1:{os.getenv('PORT', '8000')}"
DATA_DIR = Path(os.getenv("PATCHPROOF_DATA_DIR", ROOT / "data"))
CACHE_DIR = Path(os.getenv("PATCHPROOF_CACHE_DIR", ROOT / "cache"))
UW_DEMO = "https://projects.accesscomputing.uw.edu/au/before.html"
REPLAY = os.getenv("REPLAY") == "1"
USER_AGENT = "PatchProofBot/0.1 (hackathon accessibility research)"
PITCH = ("PatchProof turns a complaint about a government web page into a developer-ready, "
         "independently verified fix ticket, for people who do not have the source code, "
         "and re-checks the live page until it is fixed.")
