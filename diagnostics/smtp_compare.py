"""Compare raw socket recv vs smtplib connect+getreply on smtp.gmail.com:587."""
import socket
import smtplib
import time

HOST, PORT = "smtp.gmail.com", 587

print("=== raw socket ===")
t0 = time.time()
s = socket.create_connection((HOST, PORT), timeout=5)
print(f"TCP ok in {time.time()-t0:.2f}s")
s.settimeout(15)
try:
    data = s.recv(1024)
    print(f"greeting after {time.time()-t0:.2f}s: {data[:80]!r}")
except Exception as e:
    print(f"recv failed: {type(e).__name__}: {e}")
s.close()

print("=== smtplib ===")
t0 = time.time()
try:
    m = smtplib.SMTP(HOST, PORT, timeout=15)
    print(f"smtplib connected in {time.time()-t0:.2f}s; ehlo={m.ehlo()[0]}")
    m.quit()
except Exception as e:
    print(f"smtplib failed after {time.time()-t0:.2f}s: {type(e).__name__}: {e}")

print("=== smtplib again (2nd attempt) ===")
t0 = time.time()
try:
    m = smtplib.SMTP(HOST, PORT, timeout=15)
    print(f"smtplib connected in {time.time()-t0:.2f}s; ehlo={m.ehlo()[0]}")
    m.quit()
except Exception as e:
    print(f"smtplib failed after {time.time()-t0:.2f}s: {type(e).__name__}: {e}")
