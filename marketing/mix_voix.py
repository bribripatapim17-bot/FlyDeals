"""Mixe une voix off (voix.json + dossier de repliques .wav) avec les bruitages sur la video muette, puis mesure.

usage : mix_voix.py <voice_dir> <out.mp4> [--voix voix.json] [--video silent-A.mp4] [--sfx son-A/mix_raw.wav]
"""
import argparse, json, re, subprocess

ap = argparse.ArgumentParser()
ap.add_argument("voice_dir")
ap.add_argument("out")
ap.add_argument("--voix", default="voix.json")
ap.add_argument("--video", default="silent-A.mp4")
ap.add_argument("--sfx", default="son-A/mix_raw.wav")
a = ap.parse_args()

L = json.load(open(a.voix, encoding="utf-8"))
dur = lambda p: float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], capture_output=True, text=True).stdout)
ins = ["-i", a.video, "-i", a.sfx]
f = ["[1:a]volume=-9dB[sfx]"]  # priorite : voix > bruitages
labs = ["[sfx]"]
for i, l in enumerate(L):
    p = f"{a.voice_dir}/{l['id']}.wav"
    r = min(1.15, max(1.0, dur(p) / (l["end"] - l["t"])))
    ms = int(l["t"] * 1000)
    ins += ["-i", p]
    f.append(f"[{i + 2}:a]atempo={r:.3f},aresample=48000,adelay={ms}|{ms}[v{i}]")
    labs.append(f"[v{i}]")
f.append("".join(labs) + f"amix=inputs={len(labs)}:normalize=0,loudnorm=I=-16:TP=-4.5:LRA=11[a]")
subprocess.run(["ffmpeg", "-y", "-v", "error", *ins, "-filter_complex", ";".join(f), "-map", "0:v", "-map", "[a]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-t", f"{dur(a.video):.3f}", a.out], check=True)
for mono in (False, True):
    o = subprocess.run(["ffmpeg", "-nostats", "-i", a.out] + (["-ac", "1"] if mono else []) + ["-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True).stderr
    print("mono" if mono else "stereo", re.findall(r"I:\s+([-\d.]+) LUFS", o)[-1], "LUFS, pic", re.findall(r"Peak:\s+([-\d.]+) dBFS", o)[-1], "dBFS")
