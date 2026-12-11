"""Генерация локального CA, серверных сертификатов и служебных ключей."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path
import secrets

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


DEFAULT_DIR = Path("deploy/certs")
CA_DAYS = 3650
CERT_DAYS = 825
SERVICES = ("filter", "registry", "postgres")
KEY_BYTES = 32


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    try:
        path.chmod(0o600)
    except OSError:  # Windows: права выставляет entrypoint контейнера
        pass


def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=3072)


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def create_ca() -> tuple[x509.Certificate, rsa.RSAPrivateKey]:
    key = _key()
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(_name("Vyvod-Reestr Local CA"))
        .issuer_name(_name("Vyvod-Reestr Local CA"))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=CA_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                     key_encipherment=False, data_encipherment=False,
                                     key_agreement=False, key_cert_sign=True, crl_sign=True,
                                     encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                       critical=False)
        .sign(key, hashes.SHA256())
    )
    return certificate, key


def create_certificate(service: str, ca: x509.Certificate,
                       ca_key: rsa.RSAPrivateKey) -> tuple[x509.Certificate, rsa.RSAPrivateKey]:
    key = _key()
    now = datetime.now(timezone.utc)
    sans = [x509.DNSName(service), x509.DNSName("localhost"),
            x509.IPAddress(ip_address("127.0.0.1"))]
    certificate = (
        x509.CertificateBuilder()
        .subject_name(_name(service))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=CERT_DAYS))
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH,
                                              ExtendedKeyUsageOID.CLIENT_AUTH]),
                       critical=False)
        .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                     key_encipherment=True, data_encipherment=False,
                                     key_agreement=False, key_cert_sign=False, crl_sign=False,
                                     encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                       critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    return certificate, key


def _pem_key(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(encoding=serialization.Encoding.PEM,
                             format=serialization.PrivateFormat.PKCS8,
                             encryption_algorithm=serialization.NoEncryption())


def _service_key() -> bytes:
    """Служебный ключ передаётся в HTTP-заголовке, поэтому он ASCII (32 байта энтропии)."""
    return secrets.token_urlsafe(KEY_BYTES).encode("ascii")


def generate(directory: Path, *, force: bool = False) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    ca_path = directory / "ca.pem"
    if ca_path.exists() and not force:
        raise SystemExit(f"{ca_path} уже существует; используйте --force для перевыпуска")
    ca, ca_key = create_ca()
    written = []
    _write(directory / "ca.key", _pem_key(ca_key))
    _write(ca_path, ca.public_bytes(serialization.Encoding.PEM))
    written += [directory / "ca.key", ca_path]
    for service in SERVICES:
        certificate, key = create_certificate(service, ca, ca_key)
        cert_path = directory / f"{service}.pem"
        key_path = directory / f"{service}.key"
        _write(cert_path, certificate.public_bytes(serialization.Encoding.PEM))
        _write(key_path, _pem_key(key))
        written += [cert_path, key_path]
    for name in ("service_read.key", "service_write.key"):
        path = directory / name
        _write(path, _service_key())
        written.append(path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Сертификаты и ключи для локального контура")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    for path in generate(args.dir, force=args.force):
        print(path)


if __name__ == "__main__":
    main()
