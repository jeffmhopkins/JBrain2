// When a picture chosen from the phone was taken, so the meal lands at that time and not at the
// moment it was picked. The camera's own record is EXIF DateTimeOriginal, a wall-clock time with
// no zone, and OffsetTimeOriginal (EXIF 2.31) when the phone wrote one; a picture with neither
// falls back to the file's own date. Only JPEG carries EXIF this way, and a picture shrunk by the
// page loses it, so this reads the file as picked.

/** A picture's taken time, and where it came from: the picture's own record, or the file. */
export interface TakenAt {
  at: Date;
  from: "photo" | "file";
}

// Enough for the APP1 segment, which sits at the front and is capped at 64 KB.
const HEAD_BYTES = 128 * 1024;

const TAG_EXIF_IFD = 0x8769;
const TAG_DATETIME = 0x0132;
const TAG_ORIGINAL = 0x9003;
const TAG_OFFSET_ORIGINAL = 0x9011;

interface Ifd {
  entries: Map<number, number>;
}

function readIfd(view: DataView, at: number, little: boolean): Ifd | null {
  if (at + 2 > view.byteLength) return null;
  const count = view.getUint16(at, little);
  const entries = new Map<number, number>();
  for (let i = 0; i < count; i++) {
    const e = at + 2 + i * 12;
    if (e + 12 > view.byteLength) break;
    // The entry's own offset: its value is read from there (inline) or from the offset it holds.
    entries.set(view.getUint16(e, little), e);
  }
  return { entries };
}

function ascii(view: DataView, tiff: number, entry: number, little: boolean): string | null {
  if (view.getUint16(entry + 2, little) !== 2) return null;
  const n = view.getUint32(entry + 4, little);
  const start = n <= 4 ? entry + 8 : tiff + view.getUint32(entry + 8, little);
  if (n === 0 || start + n > view.byteLength) return null;
  let s = "";
  for (let i = 0; i < n; i++) {
    const c = view.getUint8(start + i);
    if (c === 0) break;
    s += String.fromCharCode(c);
  }
  return s;
}

function long(view: DataView, entry: number, little: boolean): number {
  return view.getUint32(entry + 8, little);
}

/** `2026:12:27 08:10:00` with an optional `-05:00`, as an instant. Without an offset the time is
 *  read on this phone's clock, which is where it was taken nearly always. */
export function exifInstant(stamp: string, offset: string | null): Date | null {
  const m = /^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/.exec(stamp.trim());
  if (!m) return null;
  const [, y, mo, d, h, mi, s] = m.map(Number) as [number, ...number[]];
  if (!y || !mo || !d) return null;
  const off = offset ? /^([+-])(\d{2}):(\d{2})$/.exec(offset.trim()) : null;
  if (off) {
    const sign = off[1] === "-" ? -1 : 1;
    const mins = sign * (Number(off[2]) * 60 + Number(off[3]));
    const at = new Date(Date.UTC(y, mo - 1, d, h, mi, s) - mins * 60_000);
    return Number.isNaN(at.getTime()) ? null : at;
  }
  const at = new Date(y, mo - 1, d, h, mi, s);
  return Number.isNaN(at.getTime()) ? null : at;
}

/** The EXIF taken time in a JPEG's first bytes, or null. */
export function exifTakenAt(buf: ArrayBuffer): Date | null {
  const view = new DataView(buf);
  if (view.byteLength < 4 || view.getUint16(0) !== 0xffd8) return null;
  let at = 2;
  while (at + 4 <= view.byteLength) {
    if (view.getUint8(at) !== 0xff) return null;
    const marker = view.getUint8(at + 1);
    const size = view.getUint16(at + 2);
    // Start of scan: the picture itself, past every header.
    if (marker === 0xda) return null;
    if (marker === 0xe1 && at + 10 <= view.byteLength && view.getUint32(at + 4) === 0x45786966) {
      return fromTiff(view, at + 10);
    }
    at += 2 + size;
  }
  return null;
}

function fromTiff(view: DataView, tiff: number): Date | null {
  if (tiff + 8 > view.byteLength) return null;
  const order = view.getUint16(tiff);
  if (order !== 0x4949 && order !== 0x4d4d) return null;
  const little = order === 0x4949;
  const ifd0 = readIfd(view, tiff + view.getUint32(tiff + 4, little), little);
  if (!ifd0) return null;
  const exifAt = ifd0.entries.get(TAG_EXIF_IFD);
  const exif =
    exifAt !== undefined ? readIfd(view, tiff + long(view, exifAt, little), little) : null;
  const pick = (ifd: Ifd | null, tag: number) => {
    const e = ifd?.entries.get(tag);
    return e === undefined ? null : ascii(view, tiff, e, little);
  };
  const original = pick(exif, TAG_ORIGINAL);
  if (original) {
    const taken = exifInstant(original, pick(exif, TAG_OFFSET_ORIGINAL));
    if (taken) return taken;
  }
  const saved = pick(ifd0, TAG_DATETIME);
  return saved ? exifInstant(saved, null) : null;
}

// An older WebView's Blob has no arrayBuffer(); FileReader reads it everywhere.
function readHead(blob: Blob): Promise<ArrayBuffer> {
  if (typeof blob.arrayBuffer === "function") return blob.arrayBuffer();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(blob);
  });
}

/** When the picture was taken: its EXIF time, else the file's date. Null when neither is a
 *  time a meal could have been eaten at (none, or later than now). */
export async function photoTakenAt(file: File, now: Date = new Date()): Promise<TakenAt | null> {
  let taken: Date | null = null;
  try {
    taken = exifTakenAt(await readHead(file.slice(0, HEAD_BYTES)));
  } catch {
    // an unreadable header falls back to the file's date
  }
  // A phone's clock can run a little ahead of the box's; a picture "taken" later than that
  // has a wrong clock, and its meal is logged now instead.
  const ahead = now.getTime() + 5 * 60_000;
  if (taken && taken.getTime() <= ahead) return { at: taken, from: "photo" };
  if (file.lastModified > 0 && file.lastModified <= ahead) {
    return { at: new Date(file.lastModified), from: "file" };
  }
  return null;
}
