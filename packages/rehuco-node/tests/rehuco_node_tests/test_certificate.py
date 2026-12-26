"""Tests for the node's self-signed certificate (#515)."""

import ssl
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID
from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_node.certificate import (
    DEFAULT_LIFETIME_DAYS,
    MAXIMUM_LIFETIME_DAYS,
    create_certificate,
    ensure_certificate,
    host_names,
    read_certificate,
)

NOW = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)


@fixture(autouse=True)
def host(mocker: MockerFixture) -> None:
    """A fixed host name."""
    mocker.patch("rehuco_node.certificate.socket.gethostname", return_value="Ryzen.lan")


def test_host_names_hold_localhost_the_host_and_its_bonjour_name() -> None:
    """The names are lower-cased, and the ``.local`` one is made from the first label.

    **Test steps:**

    * ask for the names
    """
    assert host_names() == ("localhost", "ryzen.lan", "ryzen.local")


def test_host_names_leave_out_one_a_certificate_cannot_carry(mocker: MockerFixture) -> None:
    """A host name that is not ASCII is left out.

    **Test steps:**

    * give the machine a non-ASCII name
    """
    mocker.patch("rehuco_node.certificate.socket.gethostname", return_value="мой")

    assert host_names() == ("localhost",)


def test_a_certificate_is_for_a_tls_server_and_names_its_addresses(tmp_path: Path) -> None:
    """It carries ``serverAuth``, names localhost and the addresses, is no authority, and loads with its key.

    **Test steps:**

    * make a certificate for one address
    * verify the extensions, what reading it back says, and that TLS loads the file as certificate and key
    """
    path = tmp_path / "node" / "certificate.pem"

    create_certificate(path, ["192.168.1.103"], now=NOW)

    certificate = x509.load_pem_x509_certificate(path.read_bytes())
    usage = certificate.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(usage) == [ExtendedKeyUsageOID.SERVER_AUTH]
    assert certificate.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False
    info = read_certificate(path)
    assert info is not None
    assert info.addresses == ("127.0.0.1", "192.168.1.103")
    assert info.names == ("localhost", "ryzen.lan", "ryzen.local")
    assert info.subject == "ryzen.lan"
    assert info.created == NOW
    assert info.lifetime_days == DEFAULT_LIFETIME_DAYS
    assert len(info.fingerprint.split(":")) == 32
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(path)


@mark.parametrize(("asked", "made"), [(90, 90), (825, 825), (4000, MAXIMUM_LIFETIME_DAYS)])
def test_a_certificate_lasts_as_asked_and_never_past_apples_limit(tmp_path: Path, asked: int, made: int) -> None:
    """The validity is the days asked for, capped at 825.

    **Test steps:**

    * make a certificate of the asked lifetime
    * verify the span between its bounds
    """
    path = tmp_path / "certificate.pem"

    create_certificate(path, [], asked, now=NOW)

    certificate = x509.load_pem_x509_certificate(path.read_bytes())
    assert certificate.not_valid_after_utc - certificate.not_valid_before_utc == timedelta(days=made)


@mark.skipif(sys.platform == "win32", reason="Windows has no POSIX file modes")
def test_the_key_is_readable_by_its_owner_alone(tmp_path: Path) -> None:
    """A new file holding the key has mode 0600.

    **Test steps:**

    * make a certificate and read the file's mode
    """
    path = tmp_path / "certificate.pem"

    create_certificate(path, [])

    assert path.stat().st_mode & 0o777 == 0o600


def test_reading_no_file_or_a_broken_one_says_nothing(tmp_path: Path) -> None:
    """A missing file and one that is no certificate read as ``None``.

    **Test steps:**

    * read a missing file, then garbage
    """
    path = tmp_path / "certificate.pem"

    assert read_certificate(path) is None
    path.write_text("garbage", encoding="utf-8")
    assert read_certificate(path) is None


def test_a_certificate_that_still_serves_is_kept(tmp_path: Path) -> None:
    """Asked again with addresses it names, the file is left alone.

    **Test steps:**

    * ensure a certificate, then ensure it again for the same address and for none
    * verify the first made one and the others did not
    """
    path = tmp_path / "certificate.pem"

    assert ensure_certificate(path, ["192.168.1.103"], NOW)
    text = path.read_bytes()

    assert not ensure_certificate(path, ["192.168.1.103"], NOW)
    assert not ensure_certificate(path, [], NOW)
    assert path.read_bytes() == text


def test_a_missing_address_makes_a_certificate_keeping_the_earlier_ones_and_the_lifetime(tmp_path: Path) -> None:
    """A new address is added beside the old ones, and the new certificate lasts as long as the old.

    **Test steps:**

    * make a 90-day certificate for one address
    * ensure it for another
    * verify both are named and the lifetime kept
    """
    path = tmp_path / "certificate.pem"
    create_certificate(path, ["192.168.1.103"], 90, now=NOW)

    assert ensure_certificate(path, ["10.0.0.12"], NOW)

    info = read_certificate(path)
    assert info is not None
    assert info.addresses == ("127.0.0.1", "192.168.1.103", "10.0.0.12")
    assert info.lifetime_days == 90


def test_a_certificate_near_its_end_is_made_again(tmp_path: Path) -> None:
    """Within 30 days of its end, a certificate is replaced.

    **Test steps:**

    * make a 90-day certificate
    * ensure it 59 days later, then 61 days later
    """
    path = tmp_path / "certificate.pem"
    create_certificate(path, [], 90, now=NOW)

    assert not ensure_certificate(path, [], NOW + timedelta(days=59))
    assert ensure_certificate(path, [], NOW + timedelta(days=61))
