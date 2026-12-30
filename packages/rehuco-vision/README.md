# rehuco-vision

[![PyPI](https://img.shields.io/pypi/v/rehuco-vision)](https://pypi.org/project/rehuco-vision/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/borco/rehuco/blob/master/LICENSE)
[![Python versions](https://img.shields.io/pypi/pyversions/rehuco-vision)](https://pypi.org/project/rehuco-vision/)

*The image models of [rehuco](https://borco.github.io/rehuco/): finds the regions of a picture that can be blurred, with
an ONNX file or a server on this computer.*

[View on PyPI](https://pypi.org/project/rehuco-vision/) · [View on GitHub](https://github.com/borco/rehuco)

## What it does today

It finds male genitals, female genitals and female nipples in a picture, each as a box with a probability and whether
it is exposed or covered. It has no GUI. [rehuco-agent](https://pypi.org/project/rehuco-agent/) uses it for its
**Scan Images** task.

```python
from pathlib import Path

from PIL import Image
from rehuco_vision import OnnxDetector, file_sha256

path = Path("detector.onnx")
detector = OnnxDetector(path, file_sha256(path), "my detector")
for box in detector.blur_regions(Image.open("figure.jpg")):
    print(box.blur_class, box.exposed, box.probability, box.left, box.top, box.right, box.bottom)
```

The edges are fractions of the picture's width and height, so a box found on a small copy fits the original.

- **`OnnxDetector`** runs an ONNX file on the processor with [ONNX Runtime](https://onnxruntime.ai). The file must be an
  export of the YOLOv8 kind, with its classes' names in its metadata, and know at least one of the three classes. It is
  loaded with the first picture, and only if its SHA-256 is the one given. One model is kept loaded: making another
  detector loads and unloads nothing.
- **`ServerDetector`** asks a server that speaks the format of
  [NudeNet](https://github.com/notAI-tech/NudeNet)'s own. Its address must be on this computer: no picture is sent
  anywhere else.

## The models

**No model comes with the package**, and none is fetched unless the user asks. `DOWNLOADABLE_MODELS` lists two that
`download_model` can fetch from Hugging Face, each checked against its SHA-256:

| Model | Size | License |
| --- | --- | --- |
| NudeNet 320n | 12 MB | AGPL-3.0 |
| NudeNet 640m | 104 MB | AGPL-3.0 |

Their license is their author's, not this package's, and applies to whoever downloads and uses them. NudeNet has no
class for covered male genitals, and marks the breast where the nipple is asked for.

## Installation

```sh
pip install rehuco-vision
```

Its first release is 0.5.4. From that version on, `pip install rehuco-agent[vision]` brings it along with the app, and
the app's installers include it. It needs Python 3.14 and what ONNX Runtime has wheels for: Windows, Linux, and macOS 14
or later on Apple silicon.

## License

[MIT](https://github.com/borco/rehuco/blob/master/LICENSE)
