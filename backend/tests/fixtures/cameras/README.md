# Camera detector fixtures

- `person.jpg` (192 x 192, ~8 KB): the astronaut Eileen Collins, from NASA's Great Images
  database (<https://flic.kr/p/r9qvLn>), as shipped in scikit-image's `skimage/data/astronaut.png`
  (0.25.2), whose docs record it as "No known copyright restrictions, released into the public
  domain". Downscaled from 512 px and saved as a JPEG at quality 70. Used by
  `tests/unit/test_object_detector_model.py` (the real YOLOX-nano), by the moving-figure stream
  test in `tests/unit/test_camera_watcher_stream.py`, and by `deploy/Dockerfile.rapidocr`'s build
  smoke.

The sample stream those tests read is generated from this picture at test time (the figure
sliding across a plain background), so no video is committed.
