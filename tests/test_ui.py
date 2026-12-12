"""Streamlit UI smoke tests (AppTest runs the real script in-process; offline mode, no network)."""
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AppTest = pytest.importorskip("streamlit.testing.v1").AppTest


@pytest.fixture
def app(tmp_path, monkeypatch, state_dir):
    monkeypatch.setenv("PARTPILOT_USERS", str(tmp_path / "users.json"))
    monkeypatch.setenv("PARTPILOT_DEMO_PASSWORD", "ui-test-password")
    monkeypatch.setenv("PARTPILOT_LLM_PROVIDER", "offline")
    from partpilot import auth  # the app caches its first-start setup per process, so create the accounts here
    auth.init_from_csv(os.path.join(ROOT, "config", "accounts.example.csv"), "ui-test-password")

    def start(user, password="ui-test-password"):
        at = AppTest.from_file(os.path.join(ROOT, "streamlit_app.py"), default_timeout=120)
        at.run()
        at.text_input[0].input(user)
        at.text_input[1].input(password)
        at.button[0].click().run()
        return at
    return start


def _texts(at):
    return " ".join([m.value for m in at.markdown] + [s.value for s in at.subheader] + [i.value for i in at.info])


def test_planner_login_and_offline_question(app):
    at = app("planner")
    assert "Ask PartPilot" in _texts(at)
    at.chat_input[0].set_value("How many BRD-UNO3 can North Ridge build on 2027-03-15?").run()
    text = _texts(at)
    assert "550" in text and "Verified tool facts" in text and "MC-1001" in text


def test_engineer_review_and_auditor_pages(app):
    at = app("eng_semis")
    at.sidebar.radio[0].set_value("Review").run()
    assert "Review queue · Semiconductors" in _texts(at) and "SUB-0017" in _texts(at)
    at = app("auditor")
    assert "Audit log (metadata only)" in _texts(at)
    at.sidebar.radio[0].set_value("Data quality").run()
    assert "data cleaning report" in _texts(at)


def test_wrong_password_is_rejected(app):
    at = app("planner", "wrong-password")
    assert [e.value for e in at.error] == ["Login failed."]
