---
name: generation_models
version: 1
permission: web
params:
  type: object
  properties: {}
  required: []
---
Report which models `generate_image`, `edit_image`, `generate_music` and `make_loop` run on
this box: each model's exact name and maker, whether it is installed, its text encoder, steps,
CFG and sampler, and what that means for writing its prompt. Reads the box's own catalog;
nothing renders.

Call it before you research how to prompt a picture or a track, then search for THAT model by
name. Generic "AI image prompt" advice is written for other models and often does not apply.
