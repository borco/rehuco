"""rehuco-vision: the models that look at reference images ([[reference-images#inference-package]], #324).

One stage so far: the detector of the regions that can be blurred. It is an ONNX file run here (:class:`OnnxDetector`)
or a server on this computer (:class:`ServerDetector`), each an :class:`~rehuco_core.InferenceBackend`. No model comes
with the package: :data:`DOWNLOADABLE_MODELS` says what can be downloaded, and under which license.

Importing the package loads neither ONNX Runtime nor NumPy; the first image does.
"""

from .models import DOWNLOADABLE_MODELS, ModelDescriptor, ModelDownloadError, download_model, file_sha256
from .onnx_detector import OnnxDetector
from .region_classes import RegionClass, region_class_of
from .server_detector import ServerDetector, server_address

__version__ = "0.5.3"

__all__ = [
    "DOWNLOADABLE_MODELS",
    "ModelDescriptor",
    "ModelDownloadError",
    "OnnxDetector",
    "RegionClass",
    "ServerDetector",
    "__version__",
    "download_model",
    "file_sha256",
    "region_class_of",
    "server_address",
]
