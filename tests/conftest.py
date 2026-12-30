import os
import tempfile
from pathlib import Path

for sid in range(4):
    os.environ.pop(f"SMARTPICK_PARTNER_{sid}",None)
os.environ.pop("SMARTPICK_AI_POLICY", None)
os.environ.pop("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", None)
os.environ.pop("SMARTPICK_KEY", None)
os.environ.pop("DASHSCOPE_API_KEY", None)
tmp = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(tmp.name) / "test.db")
# TestClient shares one synthetic IP across all test cases. Quota tests
# instantiate a separate app with explicit low thresholds.
os.environ["SMARTPICK_LOGIN_RPM"] = "2000"
os.environ["SMARTPICK_VISITOR_RPM"] = "2000"
os.environ["SMARTPICK_MERCHANT_RPM"] = "10000"
os.environ["STAFF_PIN"] = "1234"
os.environ["SMARTPICK_DEMO_AUTH"] = "1"


def pytest_sessionfinish():
    from backend.core.repository import db

    db.dispose()
    tmp.cleanup()
