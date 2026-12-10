"""Render a frame range of the CART-0001 project in headless Blender (Cycles CPU).

Run: blender -b -P scripts/render_chunk_cart.py -- <profile> <start> <end> <outdir>

Adapted from tahseen's render_chunk.py. Differences:
- the cart build.py defines build(use_hdri, hdri_id, animate) — NOT
  build(profile, fps) — so this script imports it and calls build(animate=True).
  The full 52 s animation (1560 frames, 12 shots) is keyframed by build.animate_all.
- timeline markers bind each shot's camera, so rendering an animation range
  switches cameras automatically per shot.
- MPFB must already be installed in this Blender (run scripts/install_mpfb.py
  first in the workflow); build.py enables the extension itself.
- doc_pose.py must be on the path: build.py looks in <repo>/scripts/ first.
Finished frames are skipped on re-run (crash-safe resume).
"""
import json
import os
import sys

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_DIR = os.path.join(ROOT, "projects", "CART-0001")
sys.path.insert(0, PROJECT_DIR)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

profile_name, start, end, outdir = sys.argv[sys.argv.index("--") + 1:][:4]
start, end = int(start), int(end)

prof = json.load(open(os.path.join(ROOT, "profiles.json")))[profile_name]
proj = json.load(open(os.path.join(PROJECT_DIR, "project.json")))
fps = prof["render_fps"]

import build as cart_build  # noqa: E402
cart_build.build(use_hdri=True, hdri_id="mall_parking_lot", animate=True)

scene = bpy.context.scene
scene.render.fps = fps
scene.render.resolution_x, scene.render.resolution_y = 1080, 1920
scene.render.resolution_percentage = int(prof.get("resolution_pct", 100))
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = int(proj.get("samples_override", prof["samples"]))
scene.cycles.use_denoising = bool(prof["denoise"])
scene.cycles.max_bounces = int(prof["max_bounces"])
scene.cycles.use_adaptive_sampling = True
scene.cycles.adaptive_threshold = float(prof["adaptive_threshold"])
scene.render.use_motion_blur = bool(prof["motion_blur"])
scene.render.motion_blur_shutter = float(prof.get("shutter", 0.5))

scene.frame_start, scene.frame_end = start, end
scene.render.image_settings.file_format = "PNG"
scene.render.use_overwrite = False
scene.render.use_placeholder = True
os.makedirs(outdir, exist_ok=True)
scene.render.filepath = os.path.join(outdir, "f_")

bpy.ops.render.render(animation=True)
print(f"CHUNK_DONE CART-0001 frames {start}-{end} samples={scene.cycles.samples}")
