"""Check what Earth Engine's PROBABILITY output means for the four NorthFire-AI classifiers.

For each validation_<YYYY>_<Mon>.csv of a job, the script trains RF, GTB, SVM and CART on the
satellite-derived training labels (ref_clean) with exactly the settings of backend/gee_engine.py,
then classifies every point three times:
  CLASSIFICATION   -> hard label 0/1
  PROBABILITY      -> the scalar score used by NorthFire-AI
  MULTIPROBABILITY -> [P(class 0), P(class 1)]
and reports whether PROBABILITY equals P(class 1) (burned), P(class 0), or the confidence of the
predicted class.

Usage (from the northfire folder, with the same .env / gee-key.json as ./start.sh):
    .venv/bin/python tools/check_score_semantics.py path/to/NorthFire_results.zip
    .venv/bin/python tools/check_score_semantics.py path/to/folder_with_validation_csvs
Writes score_semantics_points.csv and score_semantics_summary.csv next to the input.
"""
import io
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import ee  # noqa: E402
import gee_engine as G  # noqa: E402

CHUNK = 400   # points per getInfo call


def load_csvs(src: Path) -> dict:
    out = {}
    if src.suffix == ".zip":
        z = zipfile.ZipFile(src)
        for n in z.namelist():
            if Path(n).name.startswith("validation_") and n.endswith(".csv"):
                out[Path(n).stem.replace("validation_", "")] = pd.read_csv(io.BytesIO(z.read(n)))
    else:
        for f in sorted(src.glob("validation_*.csv")):
            out[f.stem.replace("validation_", "")] = pd.read_csv(f)
    return out


def classify(clf, rows, prop="classification"):
    vals = []
    for i in range(0, len(rows), CHUNK):
        fc = G._fc(rows[i:i + CHUNK], with_label=False)
        vals += fc.classify(clf).aggregate_array(prop).getInfo()
    return vals


def run_period(tag: str, df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna(subset=G.MFEAT).reset_index(drop=True)
    tr = df[df.ref_clean.notna()].assign(ref=lambda d: d.ref_clean.astype(int))
    if tr.ref.nunique() < 2:
        print(f"[{tag}] skipped: training labels have one class")
        return pd.DataFrame()
    train_rows, test_rows = tr.to_dict("records"), df.to_dict("records")
    vals = {f: tr[f].astype(float) for f in G.MFEAT}
    ms = ({f: float(v.mean()) for f, v in vals.items()}, {f: (float(v.std(ddof=0)) or 1.0) for f, v in vals.items()})
    res = []
    for key, (name, make) in G.MODELS.items():
        a, b = (G._standardise(train_rows, ms), G._standardise(test_rows, ms)) if key == "svm" else (train_rows, test_rows)
        fc = G._fc(a)
        c_cls = make().train(fc, "label", G.MFEAT)
        c_prb = make().setOutputMode("PROBABILITY").train(fc, "label", G.MFEAT)
        c_mpr = make().setOutputMode("MULTIPROBABILITY").train(fc, "label", G.MFEAT)
        hard = classify(c_cls, b)
        prob = classify(c_prb, b)
        try:
            multi = classify(c_mpr, b)
        except Exception as e:  # noqa: BLE001
            print(f"[{tag}] {name}: MULTIPROBABILITY not available ({e})")
            multi = [None] * len(b)
        p0 = [m[0] if isinstance(m, list) and len(m) > 1 else np.nan for m in multi]
        p1 = [m[1] if isinstance(m, list) and len(m) > 1 else np.nan for m in multi]
        res.append(pd.DataFrame({"period": tag, "model": key, "pid": df.pid, "ref_clean": df.ref_clean,
                                 "is_random": df.is_random, "classification": hard, "probability": prob,
                                 "multi_p0": p0, "multi_p1": p1}))
        print(f"[{tag}] {name}: done")
    return pd.concat(res, ignore_index=True)


def summarise(pts: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (per, mod), d in pts.groupby(["period", "model"]):
        p, p1, p0, h = d.probability.astype(float), d.multi_p1.astype(float), d.multi_p0.astype(float), d.classification.astype(int)
        conf = np.maximum(p0, p1)
        lab = d.ref_clean
        rows.append({
            "period": per, "model": mod, "n": len(d),
            "max_abs_diff_vs_P1": round(float((p - p1).abs().max()), 4),
            "max_abs_diff_vs_P0": round(float((p - p0).abs().max()), 4),
            "max_abs_diff_vs_confidence": round(float((p - conf).abs().max()), 4),
            "share_probability_below_0.5": round(float((p < 0.5).mean()), 3),
            "agree_classification_vs_probability>=0.5": round(float((h == (p >= 0.5)).mean()), 3),
            "mean_probability_burned_labels": round(float(p[lab == 1].mean()), 3),
            "mean_probability_unburned_labels": round(float(p[lab == 0].mean()), 3),
        })
    s = pd.DataFrame(rows)
    def verdict(r):
        best = min(("burned-class P(1)", r.max_abs_diff_vs_P1), ("unburned-class P(0)", r.max_abs_diff_vs_P0),
                   ("predicted-class confidence", r.max_abs_diff_vs_confidence), key=lambda x: x[1])
        return best[0] if best[1] < 0.01 else f"none exactly (closest: {best[0]})"
    s["PROBABILITY_equals"] = s.apply(verdict, axis=1)
    return s


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    src = Path(sys.argv[1]).expanduser()
    G.init_ee()
    csvs = load_csvs(src)
    if not csvs:
        sys.exit("no validation_*.csv found")
    pts = pd.concat([run_period(t, d) for t, d in csvs.items()], ignore_index=True)
    out_dir = src.parent if src.is_file() else src
    pts.to_csv(out_dir / "score_semantics_points.csv", index=False)
    s = summarise(pts)
    s.to_csv(out_dir / "score_semantics_summary.csv", index=False)
    pd.set_option("display.width", 200)
    print(s[["period", "model", "PROBABILITY_equals", "max_abs_diff_vs_P1", "share_probability_below_0.5",
             "mean_probability_burned_labels", "mean_probability_unburned_labels"]].to_string(index=False))
    print(f"\nSaved: {out_dir / 'score_semantics_summary.csv'}")


if __name__ == "__main__":
    main()
