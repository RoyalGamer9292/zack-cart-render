"""Join chunks, interpolate (fast profile), mix narration, validate, write final.mp4.

Run: python scripts/finalize.py <project> <profile> <chunks_dir> <voice_dir> <out_dir>
The file is written as final.tmp.mp4 and renamed to final.mp4 only after QC passes.
"""
import glob
import json
import os
import subprocess
import sys

project, profile, chunks, voice, out = sys.argv[1:6]
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
proj = json.load(open(os.path.join(root, "projects", project, "project.json")))
prof = json.load(open(os.path.join(root, "profiles.json")))[profile]
dur = float(proj["duration_s"])
os.makedirs(out, exist_ok=True)

files = sorted(glob.glob(os.path.join(chunks, "chunk_*.mp4")))
if not files:
    sys.exit("no chunks found")
lst = os.path.join(out, "list.txt")
with open(lst, "w") as f:
    for p in files:
        f.write(f"file '{os.path.abspath(p)}'\n")
joined = os.path.join(out, "joined.mp4")
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined], check=True)


def probe(path):
    raw = subprocess.check_output(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path])
    return json.loads(raw)


wav = os.path.join(voice, "narration.wav")
nd = float(probe(wav)["format"]["duration"])
if nd > dur:
    sys.exit(f"narration {nd:.2f}s is longer than the video {dur:.2f}s")

vchain = ([prof["interpolate"]] if prof.get("interpolate") else []) + ["format=yuv420p"]
lufs = float(proj.get("lufs", -12))
sfx = os.path.join(voice, "sfx.wav")
inputs = ["-i", joined, "-i", wav]
if os.path.exists(sfx):  # narration + synthesized SFX/bed (already leveled under the voice)
    inputs += ["-i", sfx]
    fc = (f"[0:v]{','.join(vchain)}[v];[1:a]aresample=48000,pan=stereo|c0=c0|c1=c0[n];[2:a]aresample=48000[s];"
          f"[n][s]amix=inputs=2:duration=longest:normalize=0,loudnorm=I={lufs}:TP=-1.0:LRA=7,aresample=48000,apad[a]")
else:
    fc = f"[0:v]{','.join(vchain)}[v];[1:a]loudnorm=I={lufs}:TP=-1.0:LRA=4,aresample=48000,apad[a]"
tmp = os.path.join(out, "final.tmp.mp4")
subprocess.run([
    "ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", fc,
    "-map", "[v]", "-map", "[a]", "-t", str(dur), "-r", str(prof["output_fps"]), "-ac", "2",
    "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-colorspace", "bt709",
    "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp,
], check=True)

# ---- QC (never trust the requested settings) ----
info = probe(tmp)
v = next(s for s in info["streams"] if s["codec_type"] == "video")
a = [s for s in info["streams"] if s["codec_type"] == "audio"]
pct = int(prof.get("resolution_pct", 100))
W, H = 1080 * pct // 100, 1920 * pct // 100
checks = {
    f"width_{W}": v["width"] == W,
    f"height_{H}": v["height"] == H,
    f"fps_{prof['output_fps']}": v["r_frame_rate"] == f"{prof['output_fps']}/1",
    "codec_h264": v["codec_name"] == "h264",
    "audio_aac": bool(a) and a[0]["codec_name"] == "aac",
    "duration_ok": abs(float(info["format"]["duration"]) - dur) < 0.15,
}
bd = subprocess.run(["ffmpeg", "-v", "info", "-i", tmp, "-vf", "blackdetect=d=0.4:pix_th=0.08", "-an", "-f", "null", "-"],
                    capture_output=True, text=True).stderr
checks["no_black_frames"] = "black_start" not in bd
ld = subprocess.run(["ffmpeg", "-i", tmp, "-af", "ebur128=peak=true", "-vn", "-f", "null", "-"],
                    capture_output=True, text=True).stderr
tail = ld[ld.rfind("Summary:"):] if "Summary:" in ld else ""
report = {"checks": checks, "format": info["format"]["duration"], "size_bytes": os.path.getsize(tmp), "loudness_summary": tail.strip()}
json.dump(report, open(os.path.join(out, "qc.json"), "w"), indent=1)
print(json.dumps(report, indent=1))
if not all(checks.values()):
    sys.exit("QC FAILED: " + ", ".join(k for k, ok in checks.items() if not ok))
final = os.path.join(out, "final.mp4")
os.replace(tmp, final)
# review sheets: hook frames every 0.5 s for 0-4 s, and 1 frame per second
subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", final, "-t", "4.2", "-vf", "fps=2,scale=200:-2,tile=9x1:padding=4",
                "-frames:v", "1", os.path.join(out, "hook.png")], check=False)
subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", final, "-vf", "fps=1,scale=180:-2,tile=8x5:padding=4",
                "-frames:v", "1", os.path.join(out, "contact.png")], check=False)
subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", final, "-vf", "fps=4,scale=120:-2,tile=12x8:padding=2",
                "-frames:v", "1", os.path.join(out, "contact4.png")], check=False)
# motion score gate (CLAUDE.md Section 14 step 4): mean YAVG of frame differences at 10 fps, 270 px wide
mt = os.path.join(out, "motion.txt")
subprocess.run(["ffmpeg", "-v", "error", "-i", final, "-vf", "fps=10,scale=270:-1,tblend=all_mode=difference,signalstats,"
                f"metadata=print:key=lavfi.signalstats.YAVG:file={mt}", "-f", "null", "-"], check=False)
per, t = {}, 0.0
for line in (open(mt) if os.path.exists(mt) else []):
    if "pts_time:" in line:
        t = float(line.split("pts_time:")[1].split()[0])
    elif "YAVG=" in line:
        per.setdefault(int(t), []).append(float(line.split("=")[1]))
secs = {k: round(sum(v) / len(v), 2) for k, v in sorted(per.items())}
allv = [x for v in per.values() for x in v]
ms = {"average": round(sum(allv) / max(1, len(allv)), 2), "per_second": secs,
      "low_seconds": [k for k, v in secs.items() if v < 6], "target_avg": 14}
json.dump(ms, open(os.path.join(out, "motion.json"), "w"), indent=1)
print("MOTION", json.dumps(ms))
print("FINAL_OK")
