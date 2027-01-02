// Whether the transcript is rendering on a public chat-share page. The share page reuses the
// owner's transcript as-is; the only thing it changes is the views whose content lives behind
// owner-only routes (generated images, tracks and videos, chat files, map tiles, live plans),
// which render a quiet placeholder there instead of a broken image or a failing request.

import { createContext } from "react";

export const ShareModeContext = createContext(false);

/** Views a share visitor can't load — their media or live state is owner-only. */
export const SHARE_WITHHELD_VIEWS: ReadonlyMap<string, string> = new Map([
  ["generated_image", "Image not included in shared chats"],
  ["past_chats_ask", "Past chats not included in shared chats"],
  ["health_stats_ask", "Health statistics not included in shared chats"],
  ["location_access_ask", "Location not included in shared chats"],
  ["widget_approval", "Widget approval not included in shared chats"],
  ["widget_card", "Widget not included in shared chats"],
  ["widget_schedule_ask", "Widget schedule not included in shared chats"],
  ["widget_library_save", "Widget library not included in shared chats"],
  ["watch_receipt", "Watch not included in shared chats"],
  ["shared_pad_receipt", "Shared pads not included in shared chats"],
  ["chat_message", "Messages to other chats not included in shared chats"],
  ["image_set", "Images not included in shared chats"],
  ["generated_music", "Track not included in shared chats"],
  ["generated_video", "Video not included in shared chats"],
  ["narration_lines", "Narration not included in shared chats"],
  ["pronunciation_picker", "Pronunciation not included in shared chats"],
  ["pronunciation_saved", "Pronunciation not included in shared chats"],
  ["pronunciation_removed", "Pronunciation not included in shared chats"],
  ["puppet_cast", "Puppets not included in shared chats"],
  ["puppet_draft", "Puppet not included in shared chats"],
  ["transcript", "Recording not included in shared chats"],
  ["video_analysis", "Video not included in shared chats"],
  ["location_map", "Map not included in shared chats"],
  ["navigation_card", "Directions not included in shared chats"],
  ["hurricane_card", "Map not included in shared chats"],
  ["minecraft_map", "Map not included in shared chats"],
  ["past_chats_results", "Past chats not included in shared chats"],
  ["plan_card", "Plan not included in shared chats"],
  ["future_task", "Future task not included in shared chats"],
  ["meal_card", "Meal not included in shared chats"],
]);
