# Changelog

All notable changes to `rehuco-vision` are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the package follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Changelogs are per package in this monorepo, matching the per-package release tags: this file covers
`rehuco-vision` only, and its releases are tagged `rehuco-vision-X.Y.Z`.

## [Unreleased]

### Added

- **The first version**: finds the regions of a picture that can be blurred, as boxes of three classes, each with
  its probability. A part that is covered is not one (#324).
- **`OnnxDetector`** runs an ONNX file of the YOLOv8 kind on the processor, loaded with the first picture and only if it
  is still the file that was chosen. One model is kept loaded, whichever detector asked for it (#324).
- **`ServerDetector`** asks a server on this computer that speaks NudeNet's format. No other address is accepted, no
  proxy is used and no redirect followed (#324).
- **`DOWNLOADABLE_MODELS`** and `download_model`: NudeNet 320n and 640m, both AGPL-3.0, fetched only when asked and
  checked against their SHA-256. No model comes with the package (#324).
