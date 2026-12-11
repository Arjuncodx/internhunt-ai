"""Local web app on http://127.0.0.1:8000 over a copy of your data, for testing the website (no hourly runs, no login).
Set HUNTER_HOME to the folder holding the copy (data/, out/, vault/)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["WEB_PASSWORD"] = ""
os.environ["HUNTER_NO_SCHEDULE"] = "1"
os.environ.setdefault("HUNTER_HOME", os.path.join(os.environ.get("TEMP", "."), "internsearch_test_home"))
from hunter import web  # noqa: E402

web.serve(port=8000)
