"""Which of this machine's adapters are on a private network, as Windows' Network List Manager says (#515).

The node listens only there ([[discovery-trust-access#node-port-firewall]]): its firewall rule is on the Private
profile. Read through COM by :mod:`ctypes`, which needs no elevation and takes milliseconds. Windows-only.
"""

import ctypes
import logging
from ctypes import wintypes
from typing import Any, Final
from uuid import UUID

LOG: Final = logging.getLogger(__name__)

NETWORK_LIST_MANAGER_CLASS: Final = "DCB00C01-570F-4A9B-8D69-199FDBA5723B"
NETWORK_LIST_MANAGER_INTERFACE: Final = "DCB00000-570F-4A9B-8D69-199FDBA5723B"

# methods' places in each interface's table, after IUnknown's three and IDispatch's four
RELEASE: Final = 2
GET_NETWORK_CONNECTIONS: Final = 9  # INetworkListManager
ENUMERATOR_NEXT: Final = 8  # IEnumNetworkConnections
GET_NETWORK: Final = 7  # INetworkConnection
GET_ADAPTER_ID: Final = 12  # INetworkConnection
GET_CATEGORY: Final = 18  # INetwork

PRIVATE_CATEGORY: Final = 1
"""``NLM_NETWORK_CATEGORY``: 0 public, 1 private, 2 domain authenticated."""

CLSCTX_ALL: Final = 23
COINIT_MULTITHREADED: Final = 0


def private_adapters() -> frozenset[str] | None:
    """The GUIDs, braced and upper-cased, of the adapters connected to a private network.

    :returns: the GUIDs; ``None`` when Windows could not be asked.
    """
    try:
        return read_private_adapters()
    except OSError:
        LOG.warning("could not ask Windows for the networks' categories", exc_info=True)
        return None


def read_private_adapters() -> frozenset[str]:  # win32-only
    """Ask the Network List Manager.

    :returns: the private adapters' GUIDs.
    :raises OSError: when a COM call fails.
    """
    ole32 = ctypes.OleDLL("ole32")
    # S_FALSE (already initialized) is a success and is balanced below like S_OK; a thread initialized another way
    # raises, and is left as it is
    initialized = True
    try:
        ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
    except OSError:
        initialized = False
    try:
        manager = ctypes.c_void_p()
        ole32.CoCreateInstance(
            guid(NETWORK_LIST_MANAGER_CLASS),
            None,
            CLSCTX_ALL,
            guid(NETWORK_LIST_MANAGER_INTERFACE),
            ctypes.byref(manager),
        )
        with Released(manager):
            return private_connections(manager)
    finally:
        if initialized:
            ole32.CoUninitialize()


def private_connections(manager: ctypes.c_void_p) -> frozenset[str]:  # win32-only
    """Walk the manager's connections and keep the private ones' adapters.

    :param manager: an ``INetworkListManager``.
    :returns: the GUIDs.
    :raises OSError: when a COM call fails.
    """
    found: set[str] = set()
    enumerator = ctypes.c_void_p()
    call(manager, GET_NETWORK_CONNECTIONS, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(enumerator))
    with Released(enumerator):
        while True:
            connection = ctypes.c_void_p()
            fetched = wintypes.ULONG()
            call(
                enumerator,
                ENUMERATOR_NEXT,
                (wintypes.ULONG, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.ULONG)),
                1,
                ctypes.byref(connection),
                ctypes.byref(fetched),
            )
            if not fetched.value:
                return frozenset(found)
            with Released(connection):
                adapter = (ctypes.c_ubyte * 16)()
                call(connection, GET_ADAPTER_ID, (ctypes.c_void_p,), ctypes.byref(adapter))
                network = ctypes.c_void_p()
                call(connection, GET_NETWORK, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(network))
                with Released(network):
                    category = ctypes.c_int()
                    call(network, GET_CATEGORY, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(category))
                    if category.value == PRIVATE_CATEGORY:
                        found.add(f"{{{UUID(bytes_le=bytes(adapter))}}}".upper())


def guid(text: str) -> Any:
    """A GUID as COM takes it.

    :param text: the GUID's text.
    :returns: a pointer to its sixteen bytes.
    """
    return ctypes.byref((ctypes.c_ubyte * 16)(*UUID(text).bytes_le))


def method(pointer: ctypes.c_void_p, index: int, result: Any, types: tuple[Any, ...]) -> Any:  # win32-only
    """A COM object's method, found in its table.

    :param pointer: the object.
    :param index: the method's place.
    :param result: what it returns.
    :param types: its arguments' types, the object itself left out.
    :returns: a callable taking the object first.
    """
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *types)(table[index])


def call(pointer: ctypes.c_void_p, index: int, types: tuple[Any, ...], *arguments: Any) -> None:  # win32-only
    """Call a method that answers an ``HRESULT``.

    :param pointer: the object.
    :param index: the method's place.
    :param types: its arguments' types.
    :param arguments: its arguments.
    :raises OSError: when it fails.
    """
    method(pointer, index, ctypes.HRESULT, types)(pointer, *arguments)


class Released:
    """Releases a COM object when the block is left.

    :param pointer: the object.
    """

    def __init__(self, pointer: ctypes.c_void_p) -> None:
        self.__pointer: Final = pointer

    def __enter__(self) -> None:
        """Nothing to do: the object is already held."""

    def __exit__(self, *_exception: object) -> None:
        """Give the object back."""
        method(self.__pointer, RELEASE, wintypes.ULONG, ())(self.__pointer)
