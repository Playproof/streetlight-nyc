export interface TranscodedWebP {
  webpBlob: Blob;
  byteLength: number;
  width: number;
  height: number;
}

export async function stripExifAndEncodeWebP(rawBlob: Blob): Promise<TranscodedWebP> {
  if (typeof window !== "undefined" && typeof Worker !== "undefined") {
    try {
      return await new Promise<TranscodedWebP>((resolve, reject) => {
        const worker = new Worker("/webp-worker.js");
        const id = Math.random().toString(36).slice(2);
        const timer = window.setTimeout(() => {
          worker.terminate();
          reject(new Error("WebP worker timed out"));
        }, 8000);

        worker.onmessage = (ev) => {
          if (ev.data?.id !== id) return;
          window.clearTimeout(timer);
          worker.terminate();
          if (ev.data.ok && ev.data.webpBlob) {
            resolve({
              webpBlob: ev.data.webpBlob as Blob,
              byteLength: Number(ev.data.byteLength),
              width: Number(ev.data.width),
              height: Number(ev.data.height)
            });
          } else {
            reject(new Error(ev.data?.error || "WebP transcode failed"));
          }
        };

        worker.onerror = (err) => {
          window.clearTimeout(timer);
          worker.terminate();
          reject(err);
        };

        worker.postMessage({ id, blob: rawBlob });
      });
    } catch {
      // Fallback to main-thread canvas pixel re-encode (still strips 100% EXIF)
    }
  }

  const bitmap = await createImageBitmap(rawBlob);
  const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
  const width = Math.max(1, Math.round(bitmap.width * scale));
  const height = Math.max(1, Math.round(bitmap.height * scale));
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Canvas 2D context unavailable");
  ctx.drawImage(bitmap, 0, 0, width, height);
  bitmap.close();

  const webpBlob = await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(
      (b) => (b ? resolve(b) : reject(new Error("Canvas WebP encode failed"))),
      "image/webp",
      0.78
    );
  });

  return {
    webpBlob,
    byteLength: webpBlob.size,
    width,
    height
  };
}
