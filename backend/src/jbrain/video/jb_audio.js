/*
 * jb-audio.js: the page's view of its soundtrack (docs/plans/HTML_VIDEO_PLAN.md section 4).
 *
 * Nothing plays during a render, so the api analyzes the track beforehand and writes
 * audio/audio-data.js, which sets window.__audio. This file runs after it and before the
 * page's own scripts. It rebuilds HyperFrames' audio-reactive shape as window.__hfAudio, so
 * HyperFrames' own examples work unchanged, and adds window.JBAudio for beat-synced motion.
 * Plain ES5 with no imports: it is loaded by a bare <script> tag.
 */
(function (root) {
  "use strict";

  var src = root.__audio || {};
  var fps = src.fps > 0 ? src.fps : 30;
  var count = src.frames > 0 ? src.frames | 0 : 0;
  var nBands = src.bandHz && src.bandHz.length > 1 ? src.bandHz.length - 1 : 16;
  var beats = src.beats || [];
  var downbeats = src.downbeats || [];
  var bpm = src.bpm > 0 ? src.bpm : 0;

  function bytes(b64) {
    if (!b64) {
      return new Uint8Array(0);
    }
    var s = root.atob(b64);
    var out = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) {
      out[i] = s.charCodeAt(i);
    }
    return out;
  }

  var rmsQ = bytes(src.rms);
  var onsetQ = bytes(src.onset);
  var bandsQ = bytes(src.bands);

  var frames = new Array(count);
  for (var i = 0; i < count; i++) {
    var bands = new Array(nBands);
    for (var k = 0; k < nBands; k++) {
      bands[k] = (bandsQ[i * nBands + k] || 0) / 255;
    }
    frames[i] = { time: i / fps, rms: (rmsQ[i] || 0) / 255, bands: bands };
  }

  root.__hfAudio = {
    duration: src.duration || 0,
    fps: fps,
    totalFrames: count,
    frames: frames,
  };

  function frameAt(t) {
    var i = Math.round(t * fps);
    return i < 0 ? 0 : i >= count ? count - 1 : i;
  }

  function bandsAt(t) {
    if (!count) {
      var silent = new Array(nBands);
      for (var k = 0; k < nBands; k++) {
        silent[k] = 0;
      }
      return silent;
    }
    return frames[frameAt(t)].bands.slice();
  }

  function rmsAt(t) {
    return count ? frames[frameAt(t)].rms : 0;
  }

  function onsetAt(t) {
    return count ? (onsetQ[frameAt(t)] || 0) / 255 : 0;
  }

  function wrap(x) {
    return x - Math.floor(x);
  }

  // Where t sits in its beat, 0 at the beat and rising to 1 at the next one. Beyond the first
  // or last beat the nearest beat interval is carried on, so motion keeps its pulse there.
  function phaseIn(times, t, fallback) {
    var n = times.length;
    if (!n) {
      return fallback > 0 ? wrap(t / fallback) : 0;
    }
    if (n === 1) {
      return fallback > 0 ? wrap((t - times[0]) / fallback) : 0;
    }
    if (t < times[0]) {
      return wrap((t - times[0]) / (times[1] - times[0]));
    }
    if (t >= times[n - 1]) {
      return wrap((t - times[n - 1]) / (times[n - 1] - times[n - 2]));
    }
    var lo = 0;
    var hi = n - 1;
    while (hi - lo > 1) {
      var mid = (lo + hi) >> 1;
      if (times[mid] <= t) {
        lo = mid;
      } else {
        hi = mid;
      }
    }
    return (t - times[lo]) / (times[hi] - times[lo]);
  }

  root.JBAudio = {
    duration: src.duration || 0,
    fps: fps,
    bpm: bpm,
    beats: beats,
    downbeats: downbeats,
    downbeatConfidence: src.downbeatConfidence || 0,
    bandHz: src.bandHz || [],
    // The song's sung lines, timed from what the box heard: [{text, start, end, section}].
    lyrics: src.lyrics || [],
    bandsAt: bandsAt,
    rmsAt: rmsAt,
    onsetAt: onsetAt,
    beatPhase: function (t) {
      return phaseIn(beats, t, bpm > 0 ? 60 / bpm : 0);
    },
    barPhase: function (t) {
      return phaseIn(downbeats, t, bpm > 0 ? 240 / bpm : 0);
    },
  };
})(typeof window !== "undefined" ? window : this);
