/**
 * Client-side image optimizer for character screenshot processing.
 * Downscales images to <= 1280px on the longest dimension and encodes
 * as JPEG at 85% quality to reduce payload size
 * while preserving readable character attribute text.
 */

export interface OptimizedScreenshot {
  dataUrl: string;
  base64: string;
  mimeType: string;
  width: number;
  height: number;
  sizeBytes: number;
}

export function optimizeScreenshotForScan(
  file: File | Blob,
  maxDimension = 1280,
  quality = 0.85
): Promise<OptimizedScreenshot> {
  return new Promise((resolve, reject) => {
    if (typeof window === "undefined" || !window.FileReader) {
      return reject(new Error("Image optimization is only supported in browser environments."));
    }

    if (!file || typeof (file as any).size !== "number" || (file as any).size === 0) {
      return reject(new Error("Invalid file or blob provided for image optimization."));
    }

    if (file.type && !file.type.startsWith("image/")) {
      return reject(new Error("Unsupported file format. Please upload an image file."));
    }

    let settled = false;
    let timeoutId: NodeJS.Timeout | null = null;

    const safeResolve = (val: OptimizedScreenshot) => {
      if (!settled) {
        settled = true;
        if (timeoutId) clearTimeout(timeoutId);
        resolve(val);
      }
    };
    const safeReject = (err: Error) => {
      if (!settled) {
        settled = true;
        if (timeoutId) clearTimeout(timeoutId);
        reject(err);
      }
    };

    timeoutId = setTimeout(() => {
      safeReject(new Error("Image processing timed out."));
    }, 15000);

    try {
      const reader = new FileReader();
      reader.onerror = () => safeReject(new Error("Failed to read image file."));
      reader.onload = (event) => {
        try {
          const rawDataUrl = event.target?.result as string;
          if (!rawDataUrl) {
            return safeReject(new Error("Empty image data."));
          }

          const img = new Image();
          img.onerror = () => safeReject(new Error("Failed to decode image."));
          img.onload = () => {
            try {
              let { width, height } = img;
              if (!width || !height) {
                return safeReject(new Error("Invalid image dimensions."));
              }

              if (width > maxDimension || height > maxDimension) {
                if (width > height) {
                  height = Math.round((height * maxDimension) / width);
                  width = maxDimension;
                } else {
                  width = Math.round((width * maxDimension) / height);
                  height = maxDimension;
                }
              }

              const canvas = document.createElement("canvas");
              canvas.width = width;
              canvas.height = height;

              const ctx = canvas.getContext("2d");
              if (!ctx) {
                // Fallback if canvas context is unavailable
                const base64Fallback = rawDataUrl.includes(",") ? rawDataUrl.split(",")[1] : rawDataUrl;
                return safeResolve({
                  dataUrl: rawDataUrl,
                  base64: base64Fallback,
                  mimeType: file.type || "image/jpeg",
                  width: img.width,
                  height: img.height,
                  sizeBytes: file.size
                });
              }

              ctx.imageSmoothingEnabled = true;
              ctx.imageSmoothingQuality = "high";
              ctx.drawImage(img, 0, 0, width, height);

              const optimizedDataUrl = canvas.toDataURL("image/jpeg", quality);
              if (!optimizedDataUrl || !optimizedDataUrl.includes(",")) {
                return safeReject(new Error("Canvas conversion produced invalid data."));
              }
              const base64 = optimizedDataUrl.split(",")[1];
              const approxSizeBytes = Math.round((base64.length * 3) / 4);

              safeResolve({
                dataUrl: optimizedDataUrl,
                base64,
                mimeType: "image/jpeg",
                width,
                height,
                sizeBytes: approxSizeBytes
              });
            } catch (err: any) {
              safeReject(err instanceof Error ? err : new Error(String(err)));
            }
          };
          img.src = rawDataUrl;
        } catch (err: any) {
          safeReject(err instanceof Error ? err : new Error(String(err)));
        }
      };

      reader.readAsDataURL(file);
    } catch (err: any) {
      safeReject(err instanceof Error ? err : new Error(String(err)));
    }
  });
}
