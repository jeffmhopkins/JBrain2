// The JPEG encode for a camera shot (photoEncode.ts), off the page's thread: there, Chrome only
// encodes in the thread's idle time, which a live viewfinder leaves little of.

interface Ask {
  id: number;
  bmp: ImageBitmap;
  w: number;
  h: number;
  quality: number;
}

const scope = self as unknown as {
  onmessage: ((e: MessageEvent<Ask>) => void) | null;
  postMessage: (m: unknown) => void;
};

scope.onmessage = (e) => {
  const { id, bmp, w, h, quality } = e.data;
  void (async () => {
    try {
      const canvas = new OffscreenCanvas(w, h);
      const ctx = canvas.getContext("2d");
      if (!ctx) throw new Error("no 2d context");
      ctx.drawImage(bmp, 0, 0, w, h);
      const blob = await canvas.convertToBlob({ type: "image/jpeg", quality });
      scope.postMessage({ id, blob });
    } catch (err) {
      scope.postMessage({ id, error: String(err) });
    } finally {
      bmp.close();
    }
  })();
};

// A module, so a test can import it to run its handler.
export {};
