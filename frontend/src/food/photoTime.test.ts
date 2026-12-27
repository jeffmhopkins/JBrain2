import { describe, expect, it } from "vitest";
import { exifInstant, exifTakenAt, photoTakenAt } from "./photoTime";

/** A JPEG's head with one APP1 Exif segment: IFD0 holding DateTime and a pointer to an Exif IFD
 *  holding DateTimeOriginal and, when given, OffsetTimeOriginal. */
function jpeg(opts: {
  original?: string;
  offset?: string;
  saved?: string;
  little?: boolean;
}): Uint8Array<ArrayBuffer> {
  const little = opts.little ?? true;
  const tiff: number[] = [];
  const u16 = (n: number) => (little ? [n & 255, n >> 8] : [n >> 8, n & 255]);
  const u32 = (n: number) =>
    little
      ? [n & 255, (n >> 8) & 255, (n >> 16) & 255, n >>> 24]
      : [n >>> 24, (n >> 16) & 255, (n >> 8) & 255, n & 255];
  const str = (s: string) => [...s].map((c) => c.charCodeAt(0)).concat(0);
  const ifd0Tags: [number, string | number][] = [];
  if (opts.saved) ifd0Tags.push([0x0132, opts.saved]);
  const exifTags: [number, string][] = [];
  if (opts.original) exifTags.push([0x9003, opts.original]);
  if (opts.offset) exifTags.push([0x9011, opts.offset]);
  ifd0Tags.push([0x8769, 0]);
  const ifd0At = 8;
  const ifdSize = (n: number) => 2 + n * 12 + 4;
  const exifAt = ifd0At + ifdSize(ifd0Tags.length);
  let dataAt = exifAt + ifdSize(exifTags.length);
  const data: number[] = [];
  const entry = (tag: number, value: string | number): number[] => {
    if (typeof value === "number") return [...u16(tag), ...u16(4), ...u32(1), ...u32(exifAt)];
    const bytes = str(value);
    const at = dataAt;
    dataAt += bytes.length;
    data.push(...bytes);
    return [...u16(tag), ...u16(2), ...u32(bytes.length), ...u32(at)];
  };
  tiff.push(...(little ? [0x49, 0x49] : [0x4d, 0x4d]), ...u16(42), ...u32(ifd0At));
  tiff.push(...u16(ifd0Tags.length));
  for (const [t, v] of ifd0Tags) tiff.push(...entry(t, v));
  tiff.push(...u32(0), ...u16(exifTags.length));
  for (const [t, v] of exifTags) tiff.push(...entry(t, v));
  tiff.push(...u32(0), ...data);
  const app1 = [0x45, 0x78, 0x69, 0x66, 0, 0, ...tiff];
  const len = app1.length + 2;
  return new Uint8Array([0xff, 0xd8, 0xff, 0xe1, len >> 8, len & 255, ...app1, 0xff, 0xda, 0, 2]);
}

const buf = (b: Uint8Array<ArrayBuffer>): ArrayBuffer =>
  b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);

describe("photoTime", () => {
  it("reads the taken time and its offset, either byte order", () => {
    for (const little of [true, false]) {
      const got = exifTakenAt(
        buf(jpeg({ original: "2026:12:26 08:10:00", offset: "-05:00", little })),
      );
      expect(got?.at.toISOString()).toBe("2026-12-26T13:10:00.000Z");
      expect(got?.original).toBe(true);
    }
  });

  it("reads a time with no offset on this phone's clock", () => {
    const got = exifTakenAt(buf(jpeg({ original: "2026:12:26 08:10:00" })));
    expect(got?.at.getTime()).toBe(new Date(2026, 11, 26, 8, 10, 0).getTime());
  });

  it("falls back to the picture's saved time, and finds nothing in a picture without EXIF", () => {
    const got = exifTakenAt(buf(jpeg({ saved: "2026:12:25 19:00:00" })));
    expect(got).toEqual({ at: new Date(2026, 11, 25, 19, 0, 0), original: false });
    expect(exifTakenAt(buf(new Uint8Array([0xff, 0xd8, 0xff, 0xda, 0, 2])))).toBeNull();
    expect(exifTakenAt(buf(new Uint8Array([0x89, 0x50, 0x4e, 0x47])))).toBeNull();
    expect(exifInstant("not a time", null)).toBeNull();
    // A camera with no clock: zeros, or fields Date would roll into another day.
    for (const bad of [
      "0000:00:00 00:00:00",
      "2026:13:01 08:00:00",
      "2026:12:32 08:00:00",
      "2026:02:30 08:00:00",
      "2025:02:29 08:00:00",
      "2026:04:31 08:00:00",
      "2026:12:26 24:00:00",
      "2026:12:26 08:60:00",
      "2026:12:26 08:00:61",
    ]) {
      expect(exifInstant(bad, null)).toBeNull();
      expect(exifInstant(bad, "+02:00")).toBeNull();
    }
    expect(exifInstant("2028:02:29 08:00:00", null)).toEqual(new Date(2028, 1, 29, 8, 0, 0));
  });

  it("uses the file's date when the picture has none, and nothing later than now", async () => {
    const now = new Date(2026, 11, 27, 12, 0);
    const exif = new File([jpeg({ original: "2026:12:26 08:10:00", offset: "+00:00" })], "a.jpg", {
      type: "image/jpeg",
      lastModified: now.getTime() - 60_000,
    });
    expect(await photoTakenAt(exif, now)).toEqual({
      at: new Date("2026-12-26T08:10:00Z"),
      from: "photo",
    });
    // Only IFD0's DateTime (the file's last write) is a file date, not the photo's.
    const resaved = new File([jpeg({ saved: "2026:12:25 19:00:00" })], "r.jpg", {
      lastModified: now.getTime() - 60_000,
    });
    expect((await photoTakenAt(resaved, now))?.from).toBe("file");
    const png = new File(["png"], "b.png", { type: "image/png", lastModified: 1_000_000 });
    expect(await photoTakenAt(png, now)).toEqual({ at: new Date(1_000_000), from: "file" });
    const ahead = new File([jpeg({ original: "2027:01:01 08:00:00" })], "c.jpg", {
      lastModified: now.getTime() + 3_600_000,
    });
    expect(await photoTakenAt(ahead, now)).toBeNull();
  });
});
