"""HTTPS certificates for the Tenant API on the private Docker network.

On first start the API creates its own small certificate authority (CA) and a server certificate
for TENANT_API_HOSTNAME, both unique to this installation. Consuming tools trust the CA's public
certificate, api-ca.crt, instead of switching certificate checking off.

To use a certificate from your own CA instead: put server.crt and server.key in the api-certs folder and
delete ca.key. The API then uses your files and never replaces them.
"""
import datetime as dt
import logging
import os
import re
import tempfile
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

log = logging.getLogger("api")
HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
SERVER_DAYS, RENEW_BEFORE_DAYS, CA_DAYS = 397, 30, 3650


def _write(path, data, mode):
    """Atomic write: a fresh, unpredictable temp file (never follows a planted link), synced, then renamed."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _key_pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def _load(path):
    return x509.load_pem_x509_certificate(path.read_bytes())


def expires_in_days(certfile):
    cert = _load(Path(certfile))
    return (cert.not_valid_after_utc - dt.datetime.now(dt.timezone.utc)).days


def renewal_due(certfile, cert_dir):
    """True when an auto-generated server certificate should be renewed (it's made at start-up)."""
    return (Path(cert_dir) / "ca.key").exists() and expires_in_days(certfile) < RENEW_BEFORE_DAYS


def ensure(cert_dir, hostname):
    """Make sure a valid server certificate exists. Returns (certfile, keyfile)."""
    if not HOST_RE.match(hostname):
        raise ValueError(f"TENANT_API_HOSTNAME is not a valid host name: {hostname!r}")
    d = Path(cert_dir)
    d.mkdir(parents=True, exist_ok=True)
    ca_crt, ca_key, srv_crt, srv_key, public = (d / "ca.crt", d / "ca.key", d / "server.crt",
                                                d / "server.key", d / "api-ca.crt")
    if srv_crt.exists() and srv_key.exists() and not ca_key.exists():
        log.info("using the server certificate provided in api-certs")
        return srv_crt, srv_key

    now = dt.datetime.now(dt.timezone.utc)
    if not (ca_crt.exists() and ca_key.exists()):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"MSP Partner Console API CA ({hostname})")])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=CA_DAYS))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                             data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                             crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                # This CA can only vouch for the API's own name, so trusting it can't expose other sites
                .add_extension(x509.NameConstraints(permitted_subtrees=[x509.DNSName(hostname),
                                                                        x509.DNSName("localhost")],
                                                    excluded_subtrees=None), critical=True)
                .sign(key, hashes.SHA256()))
        _write(ca_key, _key_pem(key), 0o600)
        _write(ca_crt, cert.public_bytes(serialization.Encoding.PEM), 0o644)
        for p in (srv_crt, srv_key):  # a new CA means a new server certificate
            p.unlink(missing_ok=True)
        log.info("created a new certificate authority for the Tenant API")

    ca_cert = _load(ca_crt)
    need = True
    if srv_crt.exists() and srv_key.exists():
        cur = _load(srv_crt)
        names = cur.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
        need = (cur.not_valid_after_utc - now).days < RENEW_BEFORE_DAYS or hostname not in names \
            or cur.issuer != ca_cert.subject
    if need:
        ca_private = serialization.load_pem_private_key(ca_key.read_bytes(), password=None)
        key = ec.generate_private_key(ec.SECP256R1())
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)]))
                .issuer_name(ca_cert.subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=SERVER_DAYS))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname), x509.DNSName("localhost")]),
                               critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_private.public_key()),
                               critical=False)
                .sign(ca_private, hashes.SHA256()))
        _write(srv_key, _key_pem(key), 0o600)
        _write(srv_crt, cert.public_bytes(serialization.Encoding.PEM), 0o644)
        log.info("issued the Tenant API server certificate for %s", hostname)
    # The file consuming tools trust (public; contains no secret)
    if not public.exists() or public.read_bytes() != ca_crt.read_bytes():
        _write(public, ca_crt.read_bytes(), 0o644)
    return srv_crt, srv_key
