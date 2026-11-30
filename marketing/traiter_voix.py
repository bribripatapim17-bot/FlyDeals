"""Nettoie une voix enregistree au telephone et la prepare pour mix_voix.py.

Deux facons d'enregistrer :
  - un fichier par replique, nomme comme les id du fichier voix (t1.m4a, t2.m4a...) ;
  - une seule prise avec toutes les repliques dans l'ordre, separees d'une seconde de silence.

usage :
  traiter_voix.py <dossier_ou_fichier> <dossier_sortie> --voix voix-trains.json

Chaine (ffmpeg) : coupe des basses (80 Hz), debruitage, -2 dB vers 300 Hz (son « carton »),
+3 dB vers 3,5 kHz (presence), de-esseur, compresseur, silences de debut/fin retires.
Le volume final (-16 LUFS) est fait par mix_voix.py au moment du mixage.
"""
import argparse, json, re, subprocess
from pathlib import Path

CHAIN = ",".join([
    "highpass=f=80",
    "afftdn=nf=-25",
    "equalizer=f=300:t=q:w=1:g=-2",
    "equalizer=f=3500:t=q:w=1:g=3",
    "deesser=i=0.4",
    "acompressor=threshold=-20dB:ratio=3:attack=5:release=80:makeup=4",
    # silences de debut et de fin
    "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05",
    "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.08,areverse",
    "aresample=48000",
])

ap = argparse.ArgumentParser()
ap.add_argument("src")
ap.add_argument("out")
ap.add_argument("--voix", required=True)
a = ap.parse_args()
L = json.load(open(a.voix, encoding="utf-8"))
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)
src = Path(a.src)


def dur(p):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                                capture_output=True, text=True).stdout)


def clean(inp, dst, start=None, end=None):
    cut = (["-ss", f"{start:.3f}"] if start is not None else []) + (["-to", f"{end:.3f}"] if end is not None else [])
    subprocess.run(["ffmpeg", "-y", "-v", "error", *cut, "-i", str(inp), "-ac", "1", "-af", CHAIN, str(dst)], check=True)


if src.is_dir():
    for l in L:
        found = [p for p in src.iterdir() if p.stem.lower() == l["id"].lower()]
        if not found:
            raise SystemExit(f"manque le fichier de la replique {l['id']} dans {src}")
        clean(found[0], out / f"{l['id']}.wav")
else:
    # une seule prise : on coupe au milieu des silences de plus de 0,6 s
    log = subprocess.run(["ffmpeg", "-v", "info", "-i", str(src), "-af", "silencedetect=noise=-38dB:d=0.6", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
    cuts = [(s + e) / 2 for s, e in zip(starts, ends) if s > 0.3]
    bounds = [0.0] + cuts + [dur(src)]
    segs = [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1) if bounds[i + 1] - bounds[i] > 0.5]
    if len(segs) != len(L):
        raise SystemExit(f"{len(segs)} morceaux trouves pour {len(L)} repliques : laisse une vraie seconde de silence entre chaque phrase")
    for l, (s, e) in zip(L, segs):
        clean(src, out / f"{l['id']}.wav", s, e)

for l in L:
    d = dur(out / f"{l['id']}.wav")
    slot = l["end"] - l["t"]
    r = d / slot
    note = "ok" if r <= 1.0 else ("legerement accelere au mixage" if r <= 1.15 else "TROP LONG : redis-la un peu plus vite")
    print(f"{l['id']}  {d:.2f} s pour {slot:.2f} s  -> {note}")
