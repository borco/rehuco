"""Tests for the reader of Windows' network categories (#515)."""

import ctypes
from typing import Any
from uuid import UUID

from pytest import mark
from pytest_mock import MockerFixture
from rehuco_node import network_category_windows
from rehuco_node.network_category_windows import private_adapters, private_connections, read_private_adapters


@mark.windows
def test_the_private_adapters_read_as_braced_guids() -> None:
    """The real Network List Manager answers, twice, with braced upper-case GUIDs.

    **Test steps:**

    * ask Windows twice
    * verify each answer's shape
    """
    for _ in range(2):
        adapters = private_adapters()

        assert adapters is not None
        assert all(guid.startswith("{") and guid.endswith("}") and guid == guid.upper() for guid in adapters)


def test_a_failed_call_answers_none(mocker: MockerFixture, caplog) -> None:
    """A COM failure is logged and answered as unknown.

    **Test steps:**

    * make the read raise ``OSError``
    """
    mocker.patch.object(network_category_windows, "read_private_adapters", side_effect=OSError("no COM"))

    assert private_adapters() is None
    assert "could not ask Windows" in caplog.text


@mark.parametrize("already", [False, True])
def test_com_is_left_as_it_was_found(mocker: MockerFixture, already: bool) -> None:
    """COM is closed again only when this read opened it.

    **Test steps:**

    * fake COM, initializing or refusing as a thread initialized another way does
    * read and verify whether it was closed
    """
    ole32 = mocker.Mock()
    if already:
        ole32.CoInitializeEx.side_effect = OSError("RPC_E_CHANGED_MODE")
    mocker.patch("ctypes.OleDLL", return_value=ole32, create=True)
    mocker.patch.object(network_category_windows, "Released")
    mocker.patch.object(network_category_windows, "private_connections", return_value=frozenset({"{A}"}))

    assert read_private_adapters() == frozenset({"{A}"})
    assert ole32.CoUninitialize.called != already


def test_only_private_networks_adapters_are_kept(mocker: MockerFixture) -> None:
    """A connection on a public network is left out.

    **Test steps:**

    * fake two connections, one private and one public
    * verify only the private one's adapter is answered
    """
    left = [1, 1, 0]
    adapters = [UUID(int=1), UUID(int=2)]
    categories = [network_category_windows.PRIVATE_CATEGORY, 0]

    def answer(_pointer: object, index: int, _types: object, *arguments: Any) -> None:
        if index == network_category_windows.ENUMERATOR_NEXT:
            arguments[2]._obj.value = left.pop(0)  # pylint: disable=protected-access
        elif index == network_category_windows.GET_ADAPTER_ID:
            arguments[0]._obj[:] = adapters.pop(0).bytes_le  # pylint: disable=protected-access
        elif index == network_category_windows.GET_CATEGORY:
            arguments[0]._obj.value = categories.pop(0)  # pylint: disable=protected-access

    mocker.patch.object(network_category_windows, "call", side_effect=answer)
    mocker.patch.object(network_category_windows, "Released")

    assert private_connections(ctypes.c_void_p()) == frozenset({"{00000000-0000-0000-0000-000000000001}"})
