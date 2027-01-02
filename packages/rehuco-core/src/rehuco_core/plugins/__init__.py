"""Plugin identity: what a plugin *is*, and how this build knows one exists ([[plugins#core-vs-plugin]]).

A plugin is identified by a **declared key list**, not by a name transformed at runtime
([[plugins#plugin-blocks]]). This is the non-GUI half of a plugin -- the layer agent and node alike load
-- and it holds *identity* only.

The package is split by dependency layer:

- :mod:`~rehuco_core.plugins.plugin_spec` -- the :class:`~rehuco_core.PluginSpec` identity-and-schema
  dataclass.
- :mod:`~rehuco_core.plugins.constants` -- the live per-user vocabulary (`USERS_KEY`, the current/unknown
  identity defaults, the reserved `PUBLIC_USERNAME` scope).
- :mod:`~rehuco_core.plugins.plugin_registry` -- the shipped plugin declarations (including the
  descriptive :data:`~rehuco_core.CORE_PLUGIN`), the field-name tiers they are composed from
  ([[field-schema#resource-types]]), and the :class:`~rehuco_core.PluginRegistry` index.

The ``.rehu`` file-format grammar (reserved keys, the core block key) lives in
:mod:`rehuco_core.rehu_format`, not here; and nothing here imports :mod:`rehuco_core.migrations` -- a
plugin knows nothing about how its block was laid out in an older build.
"""

from .constants import DEFAULT_CURRENT_USERNAME, DEFAULT_UNKNOWN_USERNAME, PUBLIC_USERNAME, USERS_KEY
from .plugin_registry import (
    ASSET_FIELD_NAMES,
    ASSET_KINDS,
    ASSET_LICENSES,
    ASSET_PLUGIN,
    BUILTIN_PLUGINS,
    CC_BY_LICENSE,
    COLLECTION_PLUGIN,
    CORE_FIELD_NAMES,
    CORE_PLUGIN,
    DEFAULT_PLUGIN_REGISTRY,
    FAB_STANDARD_LICENSE,
    FAB_UE_ONLY_LICENSE,
    FAB_UEFN_REFERENCE_ONLY_LICENSE,
    IMAGES_KEY,
    REFERENCE_IMAGES_FIELD_NAMES,
    REFERENCE_IMAGES_PLUGIN,
    RESOURCE_FIELD_NAMES,
    TUTORIAL_FIELD_NAMES,
    TUTORIAL_PLUGIN,
    VIDEOS_KEY,
    PluginRegistry,
)
from .plugin_spec import PluginSpec

__all__ = [
    "ASSET_FIELD_NAMES",
    "ASSET_KINDS",
    "ASSET_LICENSES",
    "ASSET_PLUGIN",
    "BUILTIN_PLUGINS",
    "CC_BY_LICENSE",
    "COLLECTION_PLUGIN",
    "CORE_FIELD_NAMES",
    "CORE_PLUGIN",
    "DEFAULT_CURRENT_USERNAME",
    "DEFAULT_PLUGIN_REGISTRY",
    "DEFAULT_UNKNOWN_USERNAME",
    "FAB_STANDARD_LICENSE",
    "FAB_UEFN_REFERENCE_ONLY_LICENSE",
    "FAB_UE_ONLY_LICENSE",
    "IMAGES_KEY",
    "PUBLIC_USERNAME",
    "REFERENCE_IMAGES_FIELD_NAMES",
    "REFERENCE_IMAGES_PLUGIN",
    "RESOURCE_FIELD_NAMES",
    "TUTORIAL_FIELD_NAMES",
    "TUTORIAL_PLUGIN",
    "USERS_KEY",
    "VIDEOS_KEY",
    "PluginRegistry",
    "PluginSpec",
]
