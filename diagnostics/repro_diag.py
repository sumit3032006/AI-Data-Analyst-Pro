"""Repro: run app.smtp_diagnose_send against a local aiosmtpd and print the report."""
import logging
import sys
import socket
from pathlib import Path

logging.basicConfig(level=logging.DEBUG, format="%(name)s %(levelname)s %(message)s")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ai_data_analyst_pro as app  # noqa: E402

app.SMTP_DIAG = True  # enable the redacted smtplib debug lines


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


from aiosmtpd.controller import Controller  # noqa: E402


class H:
    async def handle_DATA(self, server, session, envelope):
        return "250 OK"


ctl = Controller(H(), hostname="127.0.0.1", port=_free_port())
ctl.start()
try:
    s = app.SMTPSettings(host="127.0.0.1", port=ctl.port, security="NONE", username="", from_address="me@example.com", timeout=5)
    spec = app.EmailSpec(to=["a@example.com", "b@example.com"], subject="t", body="b")
    rep = app.smtp_diagnose_send(s, spec)
    print("REPORT:", {k: v for k, v in rep.items() if k != "stages"})
    for st in rep["stages"]:
        print("  -", st)
finally:
    ctl.stop()
