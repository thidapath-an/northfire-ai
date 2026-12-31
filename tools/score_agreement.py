import json, sys, zipfile
import pandas as pd
pts = pd.read_csv(sys.argv[1])
with zipfile.ZipFile(sys.argv[2]) as z:
    res = json.load(z.open("result.json"))
thr = {f"{m['year']}_{m['period']}": {k: v["threshold"] for k, v in m.get("prior", {}).items()} for m in res["metrics"]}
rows = []
for (per, mod), d in pts.groupby(["period", "model"]):
    t = thr.get(per, {}).get(mod)
    p, p1 = d.probability.astype(float), d.multi_p1.astype(float)
    ok = p.notna() & p1.notna()
    rows.append({"period": per, "model": mod, "n": int(ok.sum()),
                 "max_abs_diff": round(float((p[ok] - p1[ok]).abs().max()), 4),
                 "threshold": t,
                 "agreement_at_threshold": None if t is None else round(float(((p[ok] >= t) == (p1[ok] >= t)).mean()), 4),
                 "points_changing_class": None if t is None else int(((p[ok] >= t) != (p1[ok] >= t)).sum())})
print(pd.DataFrame(rows).to_string(index=False))
