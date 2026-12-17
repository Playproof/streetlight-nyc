"""Server-side PII scrubbing (YuNet ONNX face blur + tiled YOLOv9 ONNX plate blur + EXIF/GPS strip) and 64-bit dHash."""

from __future__ import annotations

import hashlib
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
PLATE_INPUT_SIZE = 384
PLATE_CONF_THRESHOLD = 0.25
PLATE_TILE_W = 640
PLATE_TILE_H = 480
PLATE_TILE_OVERLAP = 0.45

Image.MAX_IMAGE_PIXELS = MAX_SOURCE_PIXELS

_MODELS_DIR = Path(__file__).resolve().parent / "models"
_YUNET_MODEL_PATH = _MODELS_DIR / "face_detection_yunet_2023mar.onnx"
_PLATE_MODEL_PATH = _MODELS_DIR / "yolo_v9_t_384_license_plates.onnx"

if not _YUNET_MODEL_PATH.exists() or not hasattr(cv2, "FaceDetectorYN"):
    raise RuntimeError(
        f"Mandatory YuNet face-anonymization model or OpenCV FaceDetectorYN missing at {_YUNET_MODEL_PATH}"
    )

if not _PLATE_MODEL_PATH.exists():
    raise RuntimeError(
        f"Mandatory YOLOv9 license-plate anonymization ONNX model missing at {_PLATE_MODEL_PATH}"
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

_PLATE_DETECTOR_LOCK = Lock()
_PLATE_NET = cv2.dnn.readNetFromONNX(str(_PLATE_MODEL_PATH))


@dataclass(frozen=True)
class ScrubbedImage:
    webp_bytes: bytes
    width: int
    height: int
    phash_64: int
    faces_blurred: int
    plates_blurred: int = 0
    webp_sha256: str = ""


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


def _letterbox_rgb(rgb: np.ndarray, size: int = PLATE_INPUT_SIZE) -> tuple[np.ndarray, float, float, float]:
    h, w = rgb.shape[:2]
    r = min(size / float(h), size / float(w))
    nw, nh = max(1, int(round(w * r))), max(1, int(round(h * r)))
    dw = (size - nw) / 2.0
    dh = (size - nh) / 2.0
    resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)
    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    padded = cv2.copyMakeBorder(
        resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114)
    )
    return padded, r, dw, dh


def _infer_plates_on_crop(
    crop: np.ndarray,
    offset_x: int,
    offset_y: int,
    full_w: int,
    full_h: int,
) -> list[tuple[int, int, int, int, float]]:
    padded, ratio, dw, dh = _letterbox_rgb(crop, PLATE_INPUT_SIZE)
    blob = np.expand_dims(padded.transpose(2, 0, 1).astype(np.float32) / 255.0, 0)

    with _PLATE_DETECTOR_LOCK:
        _PLATE_NET.setInput(blob)
        raw_out = _PLATE_NET.forward()

    preds = np.asarray(raw_out)
    if preds.ndim == 3 and preds.shape[0] == 1:
        preds = preds[0]
    if preds.ndim != 2 or preds.shape[1] < 7:
        return []

    detections: list[tuple[int, int, int, int, float]] = []
    for row in preds:
        score = float(row[6])
        if score < PLATE_CONF_THRESHOLD:
            continue
        x1 = int(round((float(row[1]) - dw) / ratio)) + offset_x
        y1 = int(round((float(row[2]) - dh) / ratio)) + offset_y
        x2 = int(round((float(row[3]) - dw) / ratio)) + offset_x
        y2 = int(round((float(row[4]) - dh) / ratio)) + offset_y
        x1 = max(0, min(full_w - 1, x1))
        y1 = max(0, min(full_h - 1, y1))
        x2 = max(0, min(full_w, x2))
        y2 = max(0, min(full_h, y2))
        bw, bh = x2 - x1, y2 - y1
        if bw >= 8 and bh >= 5:
            detections.append((x1, y1, bw, bh, score))
    return detections


def _nms_boxes(
    detections: list[tuple[int, int, int, int, float]],
    iou_thresh: float = 0.35,
) -> list[tuple[int, int, int, int]]:
    if not detections:
        return []
    ordered = sorted(detections, key=lambda d: d[4], reverse=True)
    kept: list[tuple[int, int, int, int]] = []
    for x, y, w, h, _score in ordered:
        x2, y2 = x + w, y + h
        area = float(w * h)
        duplicate = False
        for kx, ky, kw, kh in kept:
            ix1 = max(x, kx)
            iy1 = max(y, ky)
            ix2 = min(x2, kx + kw)
            iy2 = min(y2, ky + kh)
            if ix2 > ix1 and iy2 > iy1:
                inter = float((ix2 - ix1) * (iy2 - iy1))
                union = area + float(kw * kh) - inter
                if union > 0 and (inter / union) >= iou_thresh:
                    duplicate = True
                    break
        if not duplicate:
            kept.append((x, y, w, h))
    return kept


def _detect_plate_boxes(rgb: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Detect license plates across full frame + overlapping 640x480 tiles for small distant curb plates."""
    h_img, w_img = rgb.shape[:2]
    all_dets = _infer_plates_on_crop(rgb, 0, 0, w_img, h_img)

    # Wide-angle curb shots (e.g. 1600x1200) shrink distant 64-90px plates below single-pass recall.
    # Sliding 640x480 tiles with 45% overlap keep every plate well inside tile bounds (~0.38s total on CPU).
    if w_img > PLATE_TILE_W or h_img > PLATE_TILE_H:
        tw = min(w_img, PLATE_TILE_W)
        th = min(h_img, PLATE_TILE_H)
        step_x = max(1, int(tw * (1.0 - PLATE_TILE_OVERLAP)))
        step_y = max(1, int(th * (1.0 - PLATE_TILE_OVERLAP)))
        xs = sorted(set(list(range(0, max(1, w_img - tw), step_x)) + [max(0, w_img - tw)]))
        ys = sorted(set(list(range(0, max(1, h_img - th), step_y)) + [max(0, h_img - th)]))

        for oy in ys:
            for ox in xs:
                crop = rgb[oy : min(h_img, oy + th), ox : min(w_img, ox + tw)]
                if crop.shape[0] >= 32 and crop.shape[1] >= 32:
                    all_dets.extend(_infer_plates_on_crop(crop, ox, oy, w_img, h_img))

    return _nms_boxes(all_dets, iou_thresh=0.35)


def _anonymize_regions(
    rgb: np.ndarray,
    boxes: list[tuple[int, int, int, int]],
    pad_x_ratio: float = 0.15,
    pad_y_ratio: float = 0.18,
) -> np.ndarray:
    if not boxes:
        return rgb
    out = rgb.copy()
    h_img, w_img = out.shape[:2]
    for x, y, w, h in boxes:
        pad_x = max(2, int(w * pad_x_ratio))
        pad_y = max(2, int(h * pad_y_ratio))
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
    return out


def _anonymize_faces(rgb: np.ndarray) -> tuple[np.ndarray, int]:
    boxes = _detect_face_boxes(rgb)
    if not boxes:
        return rgb, 0
    return _anonymize_regions(rgb, boxes, pad_x_ratio=0.15, pad_y_ratio=0.18), len(boxes)


def _anonymize_plates(rgb: np.ndarray) -> tuple[np.ndarray, int]:
    boxes = _detect_plate_boxes(rgb)
    if not boxes:
        return rgb, 0
    return _anonymize_regions(rgb, boxes, pad_x_ratio=0.14, pad_y_ratio=0.24), len(boxes)


def scrub_and_transcode_image(raw_bytes: bytes) -> ScrubbedImage:
    """Validate image header & pixel bounds first, blur faces & license plates, strip 100% metadata, and encode WebP."""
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
    anonymized_arr, plates_blurred = _anonymize_plates(anonymized_arr)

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
        plates_blurred=plates_blurred,
        webp_sha256=hashlib.sha256(webp_bytes).hexdigest(),
    )
