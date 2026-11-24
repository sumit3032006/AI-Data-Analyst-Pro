"""Run the app's fine-grained SMTP diagnostic against the configured Gmail settings.

Read-only: connects, sends EHLO/STARTTLS/second EHLO, then MAIL FROM / RCPT TO /
DATA and reports the stage that fails. No credentials are read here and no mail
is sent. To enable smtplib protocol debugging, set SMTP_DIAG=1 (redacted: sent
bytes are suppressed) while running the app.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ai_data_analyst_pro as app  # noqa: E402


def main() -> None:
    cfg = app.CFG.get("smtp", default={})
    s = app.SMTPSettings(
        host=cfg.get("host", "smtp.gmail.com"),
        port=int(cfg.get("port", 587)),
        security=cfg.get("security", "STARTTLS"),
        username=cfg.get("username", ""),
        password="",  # intentionally not read: diagnostics must not log secrets
        timeout=30.0,
    )
    spec = app.EmailSpec(to=["your@example.com"], subject="SMTP diagnostic", body="SMTP diagnostic run (no attachments).")
    rep = app.smtp_diagnose_send(s, spec)
    print("ok:", rep["ok"])
    print("failing stage:", rep["stage"])
    for st in rep["stages"]:
        print("  -", st)
    if rep["error"]:
        print("error:", rep["error"])


if __name__ == "__main__":
    main()
