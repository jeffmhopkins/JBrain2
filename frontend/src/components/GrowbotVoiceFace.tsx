/** A household voice's disc, shared by the Voices tab and Test recognition: their newest photo
 *  when they have one, else their initial. */
import { type GrowbotVoice, growbotVoicePhotoUrl } from "../api/client";

/** At this many samples a voice is told apart reliably (VOICE_ID_PLAN §1: three lines name a
 *  reader, but a short "hi" still falls under the floor until there are more). */
export const KNOWS_WELL = 10;

export function VoiceFace({
  v,
  className = "",
}: {
  v: GrowbotVoice;
  className?: string;
}) {
  return (
    <span className={`gb-av gb-vo-av${v.samples < KNOWS_WELL ? " low" : ""} ${className}`}>
      {v.photo_at ? (
        <img className="gb-vo-photo" src={growbotVoicePhotoUrl(v.id, v.photo_at)} alt="" />
      ) : (
        v.name.charAt(0).toUpperCase()
      )}
    </span>
  );
}
