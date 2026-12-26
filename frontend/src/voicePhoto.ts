/* A person's profile photo for the Voices tab (docs/plans/FACE_ID_PLAN.md): the picture taken
 * or picked, turned upright and shrunk to PHOTO_MAX px on its long side as a JPEG, so the box
 * keeps a few tens of KB rather than a phone's few MB. SFace reads a face at 112 px, so a
 * close-up loses nothing it needs. */

export const PHOTO_MAX = 512;
/** A meal photo: the box's vision model reads a plate's portions better from more pixels than a
 *  face needs, and ingest downscales it again for the model (docs/plans/FOOD_TRACKER_PLAN.md §4). */
export const FOOD_PHOTO_MAX = 1280;
const QUALITY = 0.85;

export function photoSize(w: number, h: number, max = PHOTO_MAX): { w: number; h: number } {
  const k = Math.min(1, max / Math.max(w, h));
  return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) };
}

/** The file as the JPEG the box keeps. Rejects when the browser can't read it. */
export async function shrinkPhoto(file: Blob, max = PHOTO_MAX): Promise<Blob> {
  // createImageBitmap honours the photo's EXIF rotation, so a phone portrait stays upright.
  const bmp = await createImageBitmap(file);
  try {
    const size = photoSize(bmp.width, bmp.height, max);
    const canvas = document.createElement("canvas");
    canvas.width = size.w;
    canvas.height = size.h;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("This browser can't read that picture.");
    ctx.drawImage(bmp, 0, 0, size.w, size.h);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob(
        (b) => (b ? resolve(b) : reject(new Error("This browser can't read that picture."))),
        "image/jpeg",
        QUALITY,
      ),
    );
  } finally {
    bmp.close();
  }
}
