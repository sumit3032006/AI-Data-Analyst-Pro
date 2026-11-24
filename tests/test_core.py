import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ai_data_analyst_pro as app


def test_sanitize_filename_strips_unsafe_parts():
    assert app.sanitize_filename("../a/b\\c?.csv") == "c_.csv"
    assert app.sanitize_filename("   ") == "file"


def test_inline_json_escapes_script_and_separators():
    s = app._inline_json({"a": "</script>", "b": "x\u2028y\u2029"})
    assert "</script>" not in s
    assert "<\\/" in s
    assert "\\u2028" in s and "\\u2029" in s


def test_valid_saved_spec_rejects_bad_payload():
    assert app.valid_saved_spec(None) is None
    assert app.valid_saved_spec({"charts": []}) is None
    bad = {"title": "x", "domain": "sales", "charts": [{"id": "a", "type": "bar", "x": 5}]}
    assert app.valid_saved_spec(bad) is None
    good = {"title": "x", "domain": "sales", "charts": [{"id": "a", "type": "bar", "x": "col"}]}
    assert app.valid_saved_spec(good)["charts"][0]["id"] == "a"


def test_forecast_series_handles_short_and_na():
    s = pd.Series([1.0, None, 3.0], index=pd.date_range("2024-01-01", periods=3, freq="MS"))
    out = app.forecast_series(s, 2)
    assert out["ok"] is False
    s2 = pd.Series(range(1, 13), index=pd.date_range("2024-01-01", periods=12, freq="MS"), dtype=float)
    out2 = app.forecast_series(s2, 2)
    assert out2["ok"] in (True, False)


def test_app_version_and_optional_features():
    assert app.APP_VERSION == "1.1.0"
    assert isinstance(app.OPTIONAL_FEATURES, dict)
    assert "polars" not in app.OPTIONAL_FEATURES


def _free_port() -> int:
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_display_safe_df_mixed_qty_preserves_raw_and_is_arrow_safe():
    import pyarrow as pa
    df = pd.DataFrame({"Qty": [1, "One", 3.5, None, 2], "Name": ["a", "b", None, "d", "e"], "N": [1.0, 2.0, None, 4.0, 5.0]})
    before = df.copy(deep=True)
    out = app.display_safe_df(df)
    pd.testing.assert_frame_equal(df, before)  # raw uploaded data untouched
    pa.Table.from_pandas(out, preserve_index=False)  # must not raise pyarrow ArrowInvalid
    assert pa.Table.from_pandas(out, preserve_index=False).num_rows == len(df)


def test_display_safe_df_converts_convertible_columns_and_handles_edges():
    import pyarrow as pa
    df = pd.DataFrame({"Qty": pd.Series(["1", "2", None, "4"], dtype=object), "X": [5, 6, 7, 8]})
    out = app.display_safe_df(df)
    assert str(out["Qty"].dtype).startswith("Float64")
    pa.Table.from_pandas(out, preserve_index=False)
    # empty / all-null frames do not crash
    assert app.display_safe_df(pd.DataFrame({"a": pd.Series(dtype=object)})).shape == (0, 1)
    out_n = app.display_safe_df(pd.DataFrame({"a": [None, None]}))
    pa.Table.from_pandas(out_n, preserve_index=False)


def test_send_email_requires_confirmation():
    s = app.SMTPSettings(host="127.0.0.1", port=1, security="NONE", from_address="me@example.com")
    spec = app.EmailSpec(to=["a@example.com"], subject="t", body="b")
    with pytest.raises(PermissionError):
        app.send_email(s, spec, confirmed=False)


def test_send_email_connect_failure_is_readable():
    s = app.SMTPSettings(host="127.0.0.1", port=1, security="NONE", from_address="me@example.com", timeout=1)
    spec = app.EmailSpec(to=["a@example.com"], subject="t", body="b")
    with pytest.raises(app.EmailError) as ei:
        app.send_email(s, spec, confirmed=True)
    assert "Could not connect" in str(ei.value)


def test_send_email_delivers_via_local_smtp_server():
    from aiosmtpd.controller import Controller
    received = []

    class H:
        async def handle_DATA(self, server, session, envelope):
            received.append({"from": envelope.mail_from, "rcpt": list(envelope.rcpt_tos), "raw": envelope.content})
            return "250 OK"

    ctl = Controller(H(), hostname="127.0.0.1", port=_free_port())
    ctl.start()
    try:
        s = app.SMTPSettings(host="127.0.0.1", port=ctl.port, security="NONE", username="", from_address="me@example.com", timeout=5)
        spec = app.EmailSpec(to=["a@example.com"], cc=["c@example.com"], bcc=["secret@example.com"], subject="Report", body="Hello")
        info = app.send_email(s, spec, confirmed=True)
        assert info["sent_to"] == ["a@example.com", "c@example.com", "secret@example.com"]
        assert len(received) == 1
        assert "secret@example.com" in received[0]["rcpt"]
    finally:
        ctl.stop()


def test_send_email_with_large_attachment_via_aiosmtpd():
    """Happy path: a ~5.6MB Excel attachment is carried through MIME and transport."""
    from aiosmtpd.controller import Controller

    p = app.DIRS["temp"] / "big_attachment_probe.xlsx"
    p.write_bytes(b"PK\x03\x04" + b"X" * (5_600_000 - 4))
    received = []

    class H:
        async def handle_DATA(self, server, session, envelope):
            received.append({"from": envelope.mail_from, "raw": envelope.content})
            return "250 OK"

    ctl = Controller(H(), hostname="127.0.0.1", port=_free_port())
    ctl.start()
    try:
        s = app.SMTPSettings(host="127.0.0.1", port=ctl.port, security="NONE", username="", from_address="me@example.com", timeout=30)
        spec = app.EmailSpec(to=["a@example.com"], subject="Big attachment", body="See attached.", attachments=[p])
        info = app.send_email(s, spec, confirmed=True)
        assert info["attachments"] == ["big_attachment_probe.xlsx"]
        assert info["sent_to"] == ["a@example.com"]
        assert len(received) == 1
        raw = received[0]["raw"]
        assert b"big_attachment_probe.xlsx" in raw
        assert b"Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in raw
        assert len(raw) > 5_000_000  # the ~5.6MB attachment rides along (base64)
    finally:
        ctl.stop()
        p.unlink(missing_ok=True)


def _start_raw_smtp_server(handler):
    """Run a raw asyncio SMTP fake on 127.0.0.1 in a thread; returns the port."""
    import asyncio
    import threading
    import time

    loop = asyncio.new_event_loop()
    holder = {}

    def run():
        async def main():
            srv = await asyncio.start_server(handler, "127.0.0.1", 0)
            holder["port"] = srv.sockets[0].getsockname()[1]
            await asyncio.Event().wait()
        loop.run_until_complete(main())
        loop.run_forever()

    threading.Thread(target=run, daemon=True).start()
    for _ in range(500):
        if "port" in holder:
            return holder["port"]
        time.sleep(0.01)
    raise AssertionError("fake SMTP server did not start")


async def _fake_smtp_drop_during_data(reader, writer):
    """Speaks enough SMTP: greeting, 250 to EHLO/MAIL/RCPT, 354 to DATA, then closes mid-DATA."""
    writer.write(b"220 fake ESMTP\r\n")
    await writer.drain()
    while True:
        line = await reader.readline()
        if not line:
            return
        cmd = line[:4].strip().upper()
        if cmd == b"EHLO":
            writer.write(b"250-fake greets you\r\n250 8BITMIME\r\n")
        elif cmd == b"MAIL":
            writer.write(b"250 OK\r\n")
        elif cmd == b"RCPT":
            writer.write(b"250 OK\r\n")
        elif cmd == b"DATA":
            writer.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
            # Accept the upload, then drop the connection without a final reply.
            while True:
                d = await reader.readline()
                if not d or d.strip() == b".":
                    break
            writer.close()
            return
        else:
            writer.write(b"250 OK\r\n")
        await writer.drain()


async def _fake_smtp_454_on_data(reader, writer):
    """Speaks enough SMTP: greeting, 250 to everything except DATA, which is answered 554."""
    writer.write(b"220 fake ESMTP\r\n")
    await writer.drain()
    while True:
        line = await reader.readline()
        if not line:
            return
        cmd = line[:4].strip().upper()
        if cmd == b"EHLO":
            writer.write(b"250 fake\r\n")
        elif cmd == b"DATA":
            writer.write(b"554 Message rejected by fake server\r\n")
        else:
            writer.write(b"250 OK\r\n")
        await writer.drain()


def test_smtp_diagnose_send_reports_stages():
    from aiosmtpd.controller import Controller

    class H:
        async def handle_DATA(self, server, session, envelope):
            return "250 OK"

    ctl = Controller(H(), hostname="127.0.0.1", port=_free_port())
    ctl.start()
    try:
        s = app.SMTPSettings(host="127.0.0.1", port=ctl.port, security="NONE", username="", from_address="me@example.com", timeout=5)
        spec = app.EmailSpec(to=["a@example.com", "b@example.com"], subject="t", body="b")
        rep = app.smtp_diagnose_send(s, spec)
        assert rep["ok"] is True
        assert rep["stage"] is None
        stages = [st["stage"] for st in rep["stages"]]
        for want in ("connect", "ehlo", "mail_from", "rcpt", "data", "final_response"):
            assert want in stages
        assert stages.count("rcpt") == 2
    finally:
        ctl.stop()


def test_smtp_diagnose_send_reports_drop_during_data():
    port = _start_raw_smtp_server(_fake_smtp_drop_during_data)
    s = app.SMTPSettings(host="127.0.0.1", port=port, security="NONE", username="", from_address="me@example.com", timeout=5)
    spec = app.EmailSpec(to=["a@example.com"], subject="t", body="b")
    rep = app.smtp_diagnose_send(s, spec)
    assert rep["ok"] is False
    assert rep["stage"] == "data"
    # send_email surfaces the same failing stage as an EmailError
    with pytest.raises(app.EmailError) as ei:
        app.send_email(s, spec, confirmed=True)
    assert "SMTP connection dropped by the server during send" in str(ei.value)


def test_send_email_captures_smtp_code_on_data_error():
    port = _start_raw_smtp_server(_fake_smtp_454_on_data)
    s = app.SMTPSettings(host="127.0.0.1", port=port, security="NONE", from_address="me@example.com", timeout=5)
    spec = app.EmailSpec(to=["a@example.com"], subject="t", body="b")
    with pytest.raises(app.EmailError) as ei:
        app.send_email(s, spec, confirmed=True)
    assert "554" in str(ei.value)


def test_smtp_diagnose_send_with_login():
    from aiosmtpd.controller import Controller

    class H:
        async def handle_DATA(self, server, session, envelope):
            return "250 OK"

    def auth_cb(mech, login, pw):
        return login.decode() == "me@example.com" and pw.decode() == "app-secret-123"

    ctl = Controller(H(), hostname="127.0.0.1", port=_free_port(), auth_required=True, auth_require_tls=False, auth_callback=auth_cb)
    ctl.start()
    try:
        s = app.SMTPSettings(host="127.0.0.1", port=ctl.port, security="NONE", username="me@example.com", password="app-secret-123", from_address="me@example.com", timeout=5)
        spec = app.EmailSpec(to=["a@example.com"], subject="t", body="b")
        rep = app.smtp_diagnose_send(s, spec)
        assert rep["ok"] is True
        assert "login" in [st["stage"] for st in rep["stages"]]
    finally:
        ctl.stop()


def test_smtp_diagnose_send_bad_login_reports_login_stage():
    from aiosmtpd.controller import Controller

    class H:
        async def handle_DATA(self, server, session, envelope):
            return "250 OK"

    def auth_cb(mech, login, pw):
        return login.decode() == "me@example.com" and pw.decode() == "app-secret-123"

    ctl = Controller(H(), hostname="127.0.0.1", port=_free_port(), auth_required=True, auth_require_tls=False, auth_callback=auth_cb)
    ctl.start()
    try:
        s = app.SMTPSettings(host="127.0.0.1", port=ctl.port, security="NONE", username="me@example.com", password="wrong-password", from_address="me@example.com", timeout=5)
        spec = app.EmailSpec(to=["a@example.com"], subject="t", body="b")
        rep = app.smtp_diagnose_send(s, spec)
        assert rep["ok"] is False
        assert rep["stage"] == "login"
    finally:
        ctl.stop()


def test_diag_smtp_suppresses_sent_bytes():
    import logging
    records = []

    class H(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    h = H(level=logging.DEBUG)
    app.LOG.addHandler(h)
    try:
        app._DiagSMTP._print_debug(object(), "send:", b"MAIL FROM:secret@example.com")
        app._DiagSMTP._print_debug(object(), "reply:", b"250 OK")
    finally:
        app.LOG.removeHandler(h)
    text = " ".join(records)
    assert "secret" not in text
    assert any("250 OK" in m for m in records)
