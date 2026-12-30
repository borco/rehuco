"""Which detector finds the regions of an image to redact, as one settings value
([[reference-images#model-contracts]], #324)."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Self


class DetectorKind(StrEnum):
    """The kinds of detector there are to choose from. The values are the setting's: never renamed."""

    NONE = ""
    MODEL = "model"
    """One of the models that can be downloaded."""
    FILE = "file"
    """An ONNX file of the user's own."""
    SERVER = "server"
    """A server on this computer."""


@dataclass(frozen=True, slots=True)
class DetectorChoice:
    """The choice.

    :param kind: which kind.
    :param value: the model's key, the file's path or the server's address.
    :param sha256: the file's SHA-256 as it was chosen; only a file has one. Empty until it has been read.
    """

    kind: DetectorKind = DetectorKind.NONE
    value: str = ""
    sha256: str = ""

    @classmethod
    def parse(cls, text: str) -> Self:
        """Read the settings value.

        :param text: what :attr:`text` wrote.
        :returns: the choice; none for anything it did not write.
        """
        head, _, rest = text.partition(":")
        if not head or not rest or head not in DetectorKind:
            return cls()
        kind = DetectorKind(head)
        if kind is DetectorKind.FILE:
            sha256, _, path = rest.partition(":")
            return cls(kind, path, sha256) if path else cls()
        return cls(kind, rest)

    @property
    def text(self) -> str:
        """The settings value."""
        match self.kind:
            case DetectorKind.NONE:
                return ""
            case DetectorKind.FILE:
                return f"{self.kind}:{self.sha256}:{self.value}"
            case _:
                return f"{self.kind}:{self.value}"
