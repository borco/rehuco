"""Tests for NodeSettings: whether the local node runs beside the agent (#506)."""

from typing import Any

from pytest import fixture, mark
from pytest_mock import MockerFixture
from rehuco_agent.settings import node_settings
from rehuco_agent.settings.node_settings import NodeSettings, shared_node_settings
from rehuco_node.listening import DEFAULT_PORT
from rehuco_node.logins import REAUTHENTICATE_DAYS_KEY


# region fixtures
# Mirrors test_tray_settings.py's FakeSettings exactly -- kept as a separate copy rather than a
# shared fixture module, matching this codebase's settings-test convention.
# pylint: disable=duplicate-code
class FakeSettings:  # pylint: disable=invalid-name,missing-function-docstring,redefined-builtin
    """A minimal in-memory stand-in for the ``QSettings`` group/value API."""

    def __init__(self) -> None:
        self.__data: dict[str, Any] = {}
        self.__group = ""

    def beginGroup(self, name: str) -> None:  # noqa: N802
        self.__group = f"{name}/"

    def endGroup(self) -> None:  # noqa: N802
        self.__group = ""

    def setValue(self, key: str, value: Any) -> None:  # noqa: N802
        self.__data[self.__group + key] = value

    def value(self, key: str, default: Any = None, type: Any = None) -> Any:  # noqa: A002, N802
        del type
        return self.__data.get(self.__group + key, default)


# pylint: enable=duplicate-code


@fixture
def settings() -> FakeSettings:
    """A fresh in-memory settings stand-in."""
    return FakeSettings()


# endregion


def test_defaults_on(settings: FakeSettings) -> None:
    """Loading from a store with nothing written keeps ``enabled`` ``True``: the node runs unless turned off.

    **Test steps:**

    * load a fresh ``NodeSettings`` from an empty store
    * verify ``enabled`` is ``True``
    """
    loaded = NodeSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.enabled is True


def test_save_then_load_round_trips(settings: FakeSettings) -> None:
    """Saving ``False`` and reloading reproduces the choice.

    **Test steps:**

    * save a ``NodeSettings`` with the node off, load a fresh one from the same store
    * verify ``enabled`` is ``False``
    """
    saved = NodeSettings()
    saved.enabled = False
    saved.save(settings)  # type: ignore[arg-type]

    loaded = NodeSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.enabled is False


def test_enabled_changed_fires_on_a_real_change_only() -> None:
    """The reactive field emits once per value change, never for an assignment of the same value.

    **Test steps:**

    * connect a counter, assign ``True`` (the default) then ``False`` then ``False``
    * verify one emission, carrying ``False``
    """
    node = NodeSettings()
    seen: list[bool] = []
    node.enabled_changed.connect(seen.append)  # type: ignore[attr-defined]

    node.enabled = True
    node.enabled = False
    node.enabled = False

    assert seen == [False]


def test_shared_instance_loads_once_from_persistent_storage(mocker: MockerFixture, settings: FakeSettings) -> None:
    """The shared accessor reads the store on first call and hands back the same object after.

    **Test steps:**

    * store the node off, patch ``persistent_settings`` to the store
    * call the accessor twice
    * verify both calls return one object, loaded as off
    """
    shared_node_settings.cache_clear()
    stored = NodeSettings()
    stored.enabled = False
    stored.save(settings)  # type: ignore[arg-type]
    mocker.patch.object(node_settings, "persistent_settings", return_value=settings)

    first = shared_node_settings()
    second = shared_node_settings()

    assert first is second
    assert first.enabled is False


def test_what_the_node_serves_round_trips(settings: FakeSettings) -> None:
    """The web switch, the port and *Listen on* are written and read back.

    **Test steps:**

    * save settings with every one changed, then load them
    * verify the values
    """
    saved = NodeSettings()
    saved.serve_web = False
    saved.port = 9000
    saved.listen_on = "network:192.168.1.0/24"
    saved.save(settings)  # type: ignore[arg-type]

    loaded = NodeSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert (loaded.serve_web, loaded.port, loaded.listen_on) == (False, 9000, "network:192.168.1.0/24")


@mark.parametrize("port", ["0", "70000", "http", ""])
def test_a_stored_port_that_is_none_reads_as_the_default(settings: FakeSettings, port: str) -> None:
    """A port edited by hand into something that is no port is not used.

    **Test steps:**

    * store the value, then load
    * verify the default port
    """
    settings.beginGroup(node_settings.GROUP)
    settings.setValue(node_settings.PORT_KEY, port)
    settings.endGroup()

    loaded = NodeSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.port == DEFAULT_PORT


def test_a_stored_listen_choice_that_is_none_reads_as_localhost(settings: FakeSettings) -> None:
    """A *Listen on* edited by hand into nonsense opens nothing.

    **Test steps:**

    * store the value, then load
    * verify localhost
    """
    settings.beginGroup(node_settings.GROUP)
    settings.setValue(node_settings.LISTEN_ON_KEY, "everywhere")
    settings.endGroup()

    loaded = NodeSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert loaded.listen_on == "localhost"


def test_the_devices_settings_round_trip_under_the_key_the_node_reads(settings: FakeSettings) -> None:
    """*QR expiration* and *Re-authenticate every* start at 2 minutes and 15 days, and are written and read back.

    **Test steps:**

    * load from an empty store and verify the defaults
    * save both changed, verify the days under the node's key, and load them
    """
    loaded = NodeSettings()
    loaded.load(settings)  # type: ignore[arg-type]
    assert (loaded.qr_expiration_minutes, loaded.reauthenticate_days) == (2, 15)

    loaded.qr_expiration_minutes = 0
    loaded.reauthenticate_days = 30
    loaded.save(settings)  # type: ignore[arg-type]

    assert settings.value(REAUTHENTICATE_DAYS_KEY) == 30
    reloaded = NodeSettings()
    reloaded.load(settings)  # type: ignore[arg-type]
    assert (reloaded.qr_expiration_minutes, reloaded.reauthenticate_days) == (0, 30)


@mark.parametrize(("stored", "expected"), [("99", (10, 30)), ("0", (0, 1)), ("soon", (2, 15)), ("-1", (2, 15))])
def test_a_devices_setting_out_of_range_is_brought_within_it(
    settings: FakeSettings, stored: str, expected: tuple[int, int]
) -> None:
    """A number edited by hand past a limit reads as the limit, and text that is no number as the default.

    **Test steps:**

    * store the parameter under both keys, then load
    """
    settings.beginGroup(node_settings.GROUP)
    settings.setValue(node_settings.QR_EXPIRATION_KEY, stored)
    settings.setValue(node_settings.REAUTHENTICATE_KEY, stored)
    settings.endGroup()

    loaded = NodeSettings()
    loaded.load(settings)  # type: ignore[arg-type]

    assert (loaded.qr_expiration_minutes, loaded.reauthenticate_days) == expected
