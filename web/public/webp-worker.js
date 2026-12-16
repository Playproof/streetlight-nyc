// Dedicated Web Worker: strips EXIF/GPS metadata by pixel re-encode & compresses to WebP (<=1600px, <=180 KB)
self.onmessage = async (event) => {
  const { id, blob } = event.data;
  try {
    const bitmap = await createImageBitmap(blob);
    const maxDim = 1600;
    let width = bitmap.width;
    let height = bitmap.height;

    if (Math.max(width, height) > maxDim) {
      const scale = maxDim / Math.max(width, height);
      width = Math.max(1, Math.round(width * scale));
      height = Math.max(1, Math.round(height * scale));
    }

    const canvas = new OffscreenCanvas(width, height);
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("OffscreenCanvas 2D context unavailable");
    }
    ctx.drawImage(bitmap, 0, 0, width, height);
    bitmap.close();

    const targetBytes = 180 * 1024;
    const qualities = [0.82, 0.72, 0.6, 0.48, 0.36];
    let outBlob = null;

    for (const q of qualities) {
      outBlob = await canvas.convertToBlob({ type: "image/webp", quality: q });
      if (outBlob.size <= targetBytes) {
        break;
      }
    }

    self.postMessage({
      id,
      ok: true,
      webpBlob: outBlob,
      width,
      height,
      byteLength: outBlob ? outBlob.size : 0
    });
  } catch (err) {
    self.postMessage({
      id,
      ok: false,
      error: err instanceof Error ? err.message : String(err)
    });
  }
};
