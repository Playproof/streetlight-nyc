"""Server-side PII scrubbing (YuNet ONNX bystander face blur + full EXIF/XMP/GPS strip) and 64-bit dHash."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Lock

import cv2
import numpy as np
from PIL import Image, ImageOps

MAX_RAW_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_SOURCE_DIMENSION_PX = 6000
MAX_SOURCE_PIXELS = 16_000_000
MAX_DIMENSION_PX = 1600
TARGET_WEBP_MAX_BYTES = 180 * 1024

Image.MAX_IMAGE_PIXELS = MAX_SOURCE_PIXELS

_YUNET_MODEL_PATH = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"
if not _YUNET_MODEL_PATH.exists() or not hasattr(cv2, "FaceDetectorYN"):
    raise RuntimeError(
        f"Mandatory YuNet face-anonymization model or OpenCV FaceDetectorYN missing at {_YUNET_MODEL_PATH}"
    )

_DETECTOR_LOCK = Lock()
_YUNET_DETECTOR = cv2.FaceDetectorYN.create(
    str(_YUNET_MODEL_PATH),
    "",
    (320, 320),
    0.55,
    0.3,
    5000,
)


@dataclass(frozen=True)
class ScrubbedImage:
    webp_bytes: bytes
    width: int
    height: int
    phash_64: int
    faces_blurred: int


def compute_dhash_signed_64(pil_img: Image.Image) -> int:
    """Compute a 64-bit horizontal gradient dHash stored as signed two's-complement BIGINT."""
    gray = pil_img.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    pixels = np.asarray(gray, dtype=np.int16)
    diff = pixels[:, :-1] > pixels[:, 1:]
    bits = diff.flatten()
    unsigned_val = 0
    for bit in bits:
        unsigned_val = (unsigned_val << 1) | int(bool(bit))
    if unsigned_val >= (1 << 63):
        return unsigned_val - (1 << 64)
    return unsigned_val


def hamming_distance_64(a: int, b: int) -> int:
    return ((a ^ b) & 0xFFFFFFFFFFFFFFFF).bit_count()


def _detect_face_boxes(rgb: np.ndarray) -> list[tuple[int, int, int, int]]:
    h, w = rgb.shape[:2]
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    with _DETECTOR_LOCK:
        _YUNET_DETECTOR.setInputSize((w, h))
        _, faces = _YUNET_DETECTOR.detect(bgr)
    if faces is None or len(faces) == 0:
        return []
    boxes: list[tuple[int, int, int, int]] = []
    for row in faces:
        fx, fy, fw, fh = int(round(row[0])), int(round(row[1])), int(round(row[2])), int(round(row[3]))
        if fw >= 16 and fh >= 16:
            boxes.append((max(0, fx), max(0, fy), fw, fh))
    return boxes


def _anonymize_faces(rgb: np.ndarray) -> tuple[np.ndarray, int]:
    boxes = _detect_face_boxes(rgb)
    if not boxes:
        return rgb, 0

    out = rgb.copy()
    h_img, w_img = out.shape[:2]
    for x, y, w, h in boxes:
        pad_x = int(w * 0.15)
        pad_y = int(h * 0.18)
        x0 = max(0, x - pad_x)
        y0 = max(0, y - pad_y)
        x1 = min(w_img, x + w + pad_x)
        y1 = min(h_img, y + h + pad_y)
        roi = out[y0:y1, x0:x1]
        rh, rw = roi.shape[:2]
        if rh < 4 or rw < 4:
            continue
        small = cv2.resize(roi, (max(4, rw // 10), max(4, rh // 10)), interpolation=cv2.INTER_LINEAR)
        mosaic = cv2.resize(small, (rw, rh), interpolation=cv2.INTER_NEAREST)
        ksize = max(15, (min(rw, rh) // 3) | 1)
        out[y0:y1, x0:x1] = cv2.GaussianBlur(mosaic, (ksize, ksize), 0)
    return out, len(boxes)


def scrub_and_transcode_image(raw_bytes: bytes) -> ScrubbedImage:
    """Validate image header & pixel bounds first, blur faces, strip 100% metadata, and encode WebP."""
    if not raw_bytes:
        raise ValueError("Uploaded image payload is empty")
    if len(raw_bytes) > MAX_RAW_UPLOAD_BYTES:
        raise ValueError("Uploaded image exceeds maximum permitted byte size")

    try:
        with Image.open(BytesIO(raw_bytes)) as src:
            sw, sh = src.size
            if sw < 32 or sh < 32:
                raise ValueError("Image dimensions too small for civic verification")
            if max(sw, sh) > MAX_SOURCE_DIMENSION_PX or (sw * sh) > MAX_SOURCE_PIXELS:
                raise ValueError("Image pixel dimensions exceed safe raster decoding bounds")
            transposed = ImageOps.exif_transpose(src)
            rgb_img = transposed.convert("RGB")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Invalid or corrupt image payload: {exc}") from exc

    w, h = rgb_img.size
    if max(w, h) > MAX_DIMENSION_PX:
        scale = MAX_DIMENSION_PX / float(max(w, h))
        rgb_img = rgb_img.resize(
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            Image.Resampling.LANCZOS,
        )

    rgb_arr = np.asarray(rgb_img, dtype=np.uint8)
    anonymized_arr, faces_blurred = _anonymize_faces(rgb_arr)

    clean_img = Image.fromarray(anonymized_arr, mode="RGB")
    phash_64 = compute_dhash_signed_64(clean_img)

    webp_bytes = b""
    for quality in (82, 72, 60, 48, 36):
        buf = BytesIO()
        clean_img.save(buf, format="WEBP", quality=quality, method=4)
        webp_bytes = buf.getvalue()
        if len(webp_bytes) <= TARGET_WEBP_MAX_BYTES:
            break

    return ScrubbedImage(
        webp_bytes=webp_bytes,
        width=clean_img.width,
        height=clean_img.height,
        phash_64=phash_64,
        faces_blurred=faces_blurred,
    )
