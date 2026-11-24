"""Read-only SMTP diagnostic: connect + EHLO + STARTTLS + second EHLO to smtp.gmail.com. No send, no credentials."""
import ssl
import smtplib
import time

HOST, PORT = "smtp.gmail.com", 587

def show(tag, code):
    print(f"[diag] {tag}: {code}")

print("[diag] TCP connect ...")
s = smtplib.SMTP(HOST, PORT, timeout=10)   # constructor reads the 220 greeting
t0 = time.time()
code, msg = s.ehlo()
show("EHLO (%.2fs)" % (time.time() - t0), code)
print("[diag] EHLO features:", {k: v for k, v in s.esmtp_features.items() if k in ("size", "starttls", "auth", "smtputf8", "8bitmime")})
if s.has_extn("starttls"):
    t0 = time.time()
    resp, reply = s.starttls(context=ssl.create_default_context())
    show("STARTTLS resp (%.2fs)" % (time.time() - t0), resp)
    t0 = time.time()
    code2, msg2 = s.ehlo()
    show("EHLO-2 after STARTTLS (%.2fs)" % (time.time() - t0), code2)
    print("[diag] post-TLS features:", {k: v for k, v in s.esmtp_features.items() if k in ("size", "auth", "smtputf8")})
else:
    print("[diag] STARTTLS extension NOT advertised")
s.quit()
s.close()
print("[diag] done")
