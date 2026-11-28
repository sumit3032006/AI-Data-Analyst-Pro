"""Regression coverage for Email Center, SMTP settings, and profile persistence."""
import ai_data_analyst_pro as app


def test_email_center_has_safe_smtp_only_fallback_without_gmail_backend():
    assert app.GMAIL_MCP_AVAILABLE is False
    assert app.email_provider_options() == ["SMTP"]
    assert "not implemented" in app.GMAIL_MCP_UNAVAILABLE_REASON.lower()
    assert not hasattr(app, "HAS_GMAIL_MCP")


def test_email_summary_rows_are_defined_without_a_dataset():
    assert app.email_summary_rows(None) == []


def test_fresh_profile_never_uses_smtp_or_personal_defaults():
    assert app.profile_values({}) == app.empty_profile()
    smtp = {"username": "sender@example.com", "from_address": "sender@example.com"}
    assert app.profile_values(smtp) == app.empty_profile()


def test_saved_profile_loads_and_clear_preserves_smtp_settings():
    class FakeConfig:
        def __init__(self):
            self.data = {
                "profile": {"name": "Saved User", "email": "saved@example.com", "organization": "Org", "role": "Analyst"},
                "smtp": {"username": "sender@example.com", "host": "smtp.example.com"},
            }

        def update_section(self, section, values):
            self.data.setdefault(section, {}).update(values)

    cfg = FakeConfig()
    assert app.profile_values(cfg.data["profile"])["email"] == "saved@example.com"
    app.clear_saved_profile(cfg)
    assert app.profile_values(cfg.data["profile"]) == app.empty_profile()
    assert cfg.data["smtp"] == {"username": "sender@example.com", "host": "smtp.example.com"}


def test_blank_smtp_password_validation_does_not_imply_credential_removal():
    settings = app.SMTPSettings(host="smtp.example.com", port=587, security="STARTTLS",
                                username="sender@example.com", password="", from_address="sender@example.com")
    assert app.validate_smtp_settings(settings) == []
    assert "password" in " ".join(app.validate_smtp_settings(settings, require_credentials=True)).lower()


def test_smtp_connection_test_never_sends_message(monkeypatch):
    calls = []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            calls.append("connect")

        def ehlo(self):
            calls.append("ehlo")

        def quit(self):
            calls.append("quit")

        def send_message(self, *args, **kwargs):
            calls.append("send_message")

    monkeypatch.setattr(app.smtplib, "SMTP", FakeSMTP)
    settings = app.SMTPSettings(host="127.0.0.1", port=2525, security="NONE",
                                from_address="sender@example.com", timeout=5)
    result = app.test_smtp_connection(settings)
    assert result["ok"] is True
    assert calls == ["connect", "ehlo", "quit"]

