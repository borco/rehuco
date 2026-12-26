"""The node's self-signed certificate, with its key, in one file in the node's folder
([[nodes#web-playback]], #515).

One file, so replacing it is one atomic write and a reader never pairs a certificate with another's key. It carries
``serverAuth`` in its extended key usage and names the node's addresses, without which Safari refuses the connection
with no way past. The node makes one when it has none, and makes it again only when it has to, since every new one
makes each device warn again. The agent reads it for the settings page, and writes it on *Recreate*.
"""

import logging
import socket
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address
from pathlib import Path
from typing import Final

from borco_core import atomic_write_bytes
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .listening import LOCALHOST_ADDRESS

LOG: Final = logging.getLogger(__name__)

CERTIFICATE_FILE_NAME: Final = "certificate.pem"
"""The certificate and its key, in the node's folder."""

LIFETIME_DAYS: Final = (90, 365, 730, 825)
"""The lifetimes *Recreate* offers. 825 days is the most Apple accepts of a TLS server certificate."""

DEFAULT_LIFETIME_DAYS: Final = 730
MAXIMUM_LIFETIME_DAYS: Final = LIFETIME_DAYS[-1]

RENEW_WITHIN: Final = timedelta(days=30)
"""How near its end the node replaces a certificate."""

CLOCK_SKEW: Final = timedelta(minutes=10)
"""How far before now a certificate starts, for a device whose clock is behind."""


@dataclass(frozen=True)
class CertificateInfo:
    """What a certificate says.

    :param subject: whom it is issued to, and by: it is self-signed.
    :param created: when it was made.
    :param expires: when it stops being valid.
    :param names: the host names it is good for.
    :param addresses: the addresses it is good for.
    :param fingerprint: its SHA-256, as colon-separated hex pairs.
    """

    subject: str
    created: datetime
    expires: datetime
    names: tuple[str, ...]
    addresses: tuple[str, ...]
    fingerprint: str

    @property
    def lifetime_days(self) -> int:
        """How many days it was made to last."""
        return round((self.expires - self.created + CLOCK_SKEW) / timedelta(days=1))


def host_names() -> tuple[str, ...]:
    """The names this machine is reached by: ``localhost``, its host name and its Bonjour name.

    :returns: the names; one a certificate cannot carry (not ASCII) is left out.
    """
    host = socket.gethostname()
    names = ("localhost", host, f"{host.split('.', 1)[0]}.local")
    return tuple(dict.fromkeys(name.lower() for name in names if name and name.isascii()))


def read_certificate(path: Path) -> CertificateInfo | None:
    """What the certificate in ``path`` says.

    :param path: the file.
    :returns: its facts; ``None`` when there is no file, or it cannot be read as a certificate.
    """
    try:
        certificate = x509.load_pem_x509_certificate(path.read_bytes())
        names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        common = certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    except FileNotFoundError:
        return None
    except OSError, ValueError, x509.ExtensionNotFound:
        LOG.warning("could not read the certificate in %s", path, exc_info=True)
        return None
    digest = certificate.fingerprint(hashes.SHA256())
    return CertificateInfo(
        subject=str(common[0].value) if common else "",
        created=certificate.not_valid_before_utc + CLOCK_SKEW,
        expires=certificate.not_valid_after_utc,
        names=tuple(names.get_values_for_type(x509.DNSName)),
        addresses=tuple(str(address) for address in names.get_values_for_type(x509.IPAddress)),
        fingerprint=":".join(f"{byte:02X}" for byte in digest),
    )


def create_certificate(
    path: Path, addresses: Iterable[str], lifetime_days: int = DEFAULT_LIFETIME_DAYS, now: datetime | None = None
) -> None:
    """Write a new certificate and key over ``path``.

    :param path: the file; its folder is created if missing.
    :param addresses: the addresses it is good for, beside localhost's.
    :param lifetime_days: how long it lasts, at most :data:`MAXIMUM_LIFETIME_DAYS`.
    :param now: when it is made; the current time when ``None``.
    :raises OSError: when the file cannot be written.
    """
    now = datetime.now(UTC) if now is None else now
    key = ec.generate_private_key(ec.SECP256R1())
    names = host_names()
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[1 if len(names) > 1 else 0][:64])])
    starts = now - CLOCK_SKEW
    alternatives: list[x509.GeneralName] = [x509.DNSName(name) for name in names]
    alternatives.extend(
        x509.IPAddress(IPv4Address(address)) for address in dict.fromkeys((LOCALHOST_ADDRESS, *addresses))
    )
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(starts)
        .not_valid_after(starts + timedelta(days=min(lifetime_days, MAXIMUM_LIFETIME_DAYS)))
        .add_extension(x509.SubjectAlternativeName(alternatives), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    text = certificate.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    # made owner-only before the key is in it: the atomic write keeps the destination's mode
    path.touch(mode=0o600, exist_ok=True)
    atomic_write_bytes(path, text)


def ensure_certificate(path: Path, addresses: Iterable[str], now: datetime | None = None) -> bool:
    """Make sure ``path`` holds a certificate good for ``addresses``, making one when it does not.

    One is made when there is none or it cannot be read, when it ends within :data:`RENEW_WITHIN`, or when it does not
    name one of the addresses. The new one also names the addresses the old one did, and lasts as long.

    :param path: the file.
    :param addresses: the addresses the node listens on.
    :param now: the moment to judge at; the current time when ``None``.
    :returns: whether a certificate was made.
    :raises OSError: when it cannot be written.
    """
    now = datetime.now(UTC) if now is None else now
    wanted = tuple(addresses)
    old = read_certificate(path)
    if old is None:
        create_certificate(path, wanted, now=now)
        return True
    if old.expires - now > RENEW_WITHIN and set(wanted) <= set(old.addresses):
        return False
    LOG.info("making the certificate again: it ends %s, for %s", old.expires, ", ".join(old.addresses))
    create_certificate(path, (*old.addresses, *wanted), old.lifetime_days, now=now)
    return True
