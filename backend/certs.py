"""Freyja — the HTTPS certificate for "Server for my team".

On one computer ("Just this computer") Freyja only answers 127.0.0.1, nothing
crosses a network and plain HTTP is fine. When other laptops connect, the
traffic (passwords, prices, customers) must be encrypted, so Freyja serves
HTTPS with a certificate it makes itself — nothing to buy, nothing to set up.

Two certificates, both in <data>/certs/:
  freyja-ca.crt / .key       a small certificate authority, "Freyja <computer>",
                             valid 10 years. This is the one each laptop trusts
                             ONCE (install-freyja-certificate.cmd, or double-click
                             freyja-ca.cer).
  freyja-server.crt / .key   the server's own certificate, signed by that CA, for
                             every name and address of this computer. Remade
                             automatically when the computer's name or IP
                             changes or it gets old, without touching the
                             laptops: they trust the CA, not this one.

A company that has its own certificate (a real domain) puts its file paths in
freyja.ini (cert_file / key_file) instead; then nothing here is used.
"""
import ipaddress
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

SERVER_DAYS = 800            # browsers refuse server certificates valid more than ~825 days
RENEW_BEFORE_DAYS = 60
CA_YEARS = 10


def _lib():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    return x509, hashes, serialization, ec, NameOID, ExtendedKeyUsageOID


def this_computer():
    """Every name and IP address the laptops may type to reach this computer."""
    names = {"localhost"}
    ips = {"127.0.0.1", "::1"}
    try:
        host = socket.gethostname()
        names |= {host, host.lower(), f"{host}.local".lower()}
        fq = socket.getfqdn()
        if fq:
            names.add(fq.lower())
        for info in socket.getaddrinfo(host, None):
            ips.add(info[4][0].split("%")[0])
    except OSError:
        pass
    try:                                            # the address used to reach the network
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    good_ips = set()
    for ip in ips:
        try:
            a = ipaddress.ip_address(ip)
            if not a.is_link_local:
                good_ips.add(str(a))
        except ValueError:
            pass
    return sorted(n for n in names if n), sorted(good_ips)


def paths(cert_dir: Path):
    return {
        "ca_crt": cert_dir / "freyja-ca.crt", "ca_key": cert_dir / "freyja-ca.key",
        "ca_cer": cert_dir / "freyja-ca.cer",
        "crt": cert_dir / "freyja-server.crt", "key": cert_dir / "freyja-server.key",
        "cmd": cert_dir / "install-freyja-certificate.cmd",
    }


def _write_key(path, key, serialization):
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))


def _make_ca(p):
    x509, hashes, serialization, ec, NameOID, _ = _lib()
    key = ec.generate_private_key(ec.SECP256R1())
    host = socket.gethostname() or "server"
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Freyja {host}"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Freyja (self-made, this company only)")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=365 * CA_YEARS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    _write_key(p["ca_key"], key, serialization)
    p["ca_crt"].write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    p["ca_cer"].write_bytes(cert.public_bytes(serialization.Encoding.DER))


def _server_ok(p, names, ips):
    x509, *_ = _lib()
    try:
        cert = x509.load_pem_x509_certificate(p["crt"].read_bytes())
        ca = x509.load_pem_x509_certificate(p["ca_crt"].read_bytes())
    except (OSError, ValueError):
        return False
    if cert.issuer != ca.subject:
        return False
    end = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after.replace(tzinfo=timezone.utc)
    if end - datetime.now(timezone.utc) < timedelta(days=RENEW_BEFORE_DAYS):
        return False
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return False
    have_n = {n.lower() for n in san.get_values_for_type(x509.DNSName)}
    have_i = {str(i) for i in san.get_values_for_type(x509.IPAddress)}
    return set(names) <= have_n and set(ips) <= have_i


def _make_server(p, names, ips):
    x509, hashes, serialization, ec, NameOID, EKU = _lib()
    ca_key = serialization.load_pem_private_key(p["ca_key"].read_bytes(), password=None)
    ca = x509.load_pem_x509_certificate(p["ca_crt"].read_bytes())
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    san = [x509.DNSName(n) for n in names] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0] if names else "freyja")]))
            .issuer_name(ca.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=SERVER_DAYS))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([EKU.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    _write_key(p["key"], key, serialization)
    p["crt"].write_bytes(cert.public_bytes(serialization.Encoding.PEM))


INSTALL_CMD = r"""@echo off
rem Freyja - trust this company's Freyja server on this laptop (once).
rem Windows asks you to confirm: answer Yes. No administrator rights needed.
rem Edge and Chrome use it straight away; restart them if they were open.
cd /d "%~dp0"
if not exist "freyja-ca.cer" (
  echo freyja-ca.cer must be in the same folder as this file.
  pause
  exit /b 1
)
certutil -user -addstore Root "freyja-ca.cer"
if errorlevel 1 (
  echo.
  echo The certificate was not installed.
) else (
  echo.
  echo Done. This laptop now trusts your Freyja server.
)
pause
"""


def ensure(cert_dir: Path):
    """Make or renew what is needed. Returns (server .crt, server .key, CA .cer)."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    p = paths(cert_dir)
    if not (p["ca_crt"].exists() and p["ca_key"].exists()):
        _make_ca(p)
    if not p["ca_cer"].exists():
        x509, _, serialization, *_ = _lib()
        p["ca_cer"].write_bytes(x509.load_pem_x509_certificate(p["ca_crt"].read_bytes())
                                .public_bytes(serialization.Encoding.DER))
    names, ips = this_computer()
    if not _server_ok(p, names, ips):
        _make_server(p, names, ips)
    p["cmd"].write_text(INSTALL_CMD.replace("\n", "\r\n"), encoding="ascii")
    return p["crt"], p["key"], p["ca_cer"]
