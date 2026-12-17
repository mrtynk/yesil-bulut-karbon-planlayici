"""Gerçek bulut deneyinin sonuçlarını DynamoDB'den toplar, özetler ve grafiğe döker.

Kullanım:
  python experiments/collect_results.py --experiment exp1
Çıktı: results/cloud/<deney>/jobs.csv, summary.csv, 07_bulut_karsilastirma.png, 08_karar_zaman_cizelgesi.png
"""
import argparse
import csv
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from green_scheduler.store import Store  # noqa: E402

COLS = ["job_id", "name", "mode", "status", "region", "created_at", "dispatched_at", "started_at", "stopped_at",
        "deadline", "runtime_s", "delay_s", "met_deadline", "intensity_at_start", "home_intensity_at_start",
        "intensity_actual", "energy_kwh", "emissions_g", "cost_usd", "reason"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--experiment", required=True)
    ap.add_argument("--region", default="eu-north-1")
    a = ap.parse_args()

    store = Store("green-jobs", "green-carbon-log", session=boto3.Session(region_name=a.region))
    jobs = store.scan_jobs(a.experiment)
    if not jobs:
        sys.exit("Bu deney için iş bulunamadı.")
    st = Counter(j["status"] for j in jobs)
    print("Durumlar:", dict(st))

    out = ROOT / "results" / "cloud" / a.experiment
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "jobs.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(jobs, key=lambda j: (j["mode"], j.get("name", ""))))

    done = [j for j in jobs if j["status"] == "SUCCEEDED" and j.get("emissions_g") is not None]
    summary = {}
    for mode in ("baseline", "carbon"):
        r = [j for j in done if j["mode"] == mode]
        if not r:
            continue
        summary[mode] = {
            "jobs": len(r),
            "emissions_g": sum(j["emissions_g"] for j in r),
            "avg_intensity": sum(j["intensity_actual"] for j in r) / len(r),
            "cost_usd": sum(j["cost_usd"] for j in r),
            "avg_delay_min": sum(j["delay_s"] for j in r) / len(r) / 60,
            "avg_runtime_min": sum(j["runtime_s"] for j in r) / len(r) / 60,
            "deadline_met": sum(bool(j.get("met_deadline")) for j in r),
            "regions": dict(Counter(j["region"] for j in r)),
        }
    # Karşı-olgusal: baseline işleri aynı saatlerde başka bölgelerde çalışsaydı (gerçek şebeke verisiyle).
    # Tek bölgeye kilitli hesapta "Frankfurt'ta hemen çalıştır" senaryosu böyle hesaplanır.
    base_jobs = [j for j in done if j["mode"] == "baseline" and j.get("counterfactual_g")]
    counterfactual = {}
    for j in base_jobs:
        for r, g in j["counterfactual_g"].items():
            counterfactual[r] = counterfactual.get(r, 0.0) + g
    if counterfactual:
        print("Karşı-olgusal (baseline işleri aynı anda şu bölgede çalışsaydı, toplam g CO2e):")
        for r, g in sorted(counterfactual.items(), key=lambda x: x[1]):
            print(f"  {r:14} {g:10.4f}")
        with open(out / "counterfactual.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["region", "emissions_g_if_run_here"])
            w.writerows(sorted(counterfactual.items()))

    with open(out / "summary.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["mode", "jobs", "emissions_g", "avg_intensity", "cost_usd", "avg_delay_min", "avg_runtime_min",
                    "deadline_met", "regions"])
        for m, v in summary.items():
            w.writerow([m, *[round(x, 4) if isinstance(x, float) else x for x in v.values()]])
    for m, v in summary.items():
        print(m, {k: round(x, 3) if isinstance(x, float) else x for k, x in v.items()})
    if "baseline" in summary and "carbon" in summary:
        b, c = summary["baseline"], summary["carbon"]
        print(f"Salım azalması: %{100 * (1 - c['emissions_g'] / b['emissions_g']):.1f}  "
              f"Maliyet farkı: %{100 * (c['cost_usd'] / b['cost_usd'] - 1):+.1f}  "
              f"Ek gecikme: {c['avg_delay_min'] - b['avg_delay_min']:.1f} dk")
        plot(done, summary, out, counterfactual)


def plot(done, summary, out, counterfactual=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = {"baseline": "Tek bölge, hemen", "carbon": "Karbon farkındalıklı"}
    colors = {"baseline": "#8c8c8c", "carbon": "#2e9e5b"}
    fig, axs = plt.subplots(1, 4, figsize=(15, 3.8))
    for ax, (k, t) in zip(axs, [("emissions_g", "Toplam salım (g CO2e)"), ("avg_intensity", "Ort. yoğunluk (g/kWh)"),
                                ("cost_usd", "Maliyet (USD)"), ("avg_delay_min", "Ort. gecikme (dk)")]):
        vals = [summary[m][k] for m in summary]
        bars = ax.bar([names[m] for m in summary], vals, color=[colors[m] for m in summary])
        ax.set_title(t); ax.grid(axis="y", alpha=.3); ax.tick_params(axis="x", labelsize=8)
        for b, v in zip(bars, vals):
            ax.annotate(f"{v:.3g}", (b.get_x() + b.get_width() / 2, v), ha="center", va="bottom", fontsize=8)
    fig.tight_layout(); fig.savefig(out / "07_bulut_karsilastirma.png", dpi=130); plt.close(fig)

    if counterfactual:
        fig, ax = plt.subplots(figsize=(8, 4))
        bars = list(counterfactual.items()) + [("Karbon farkındalıklı\n(gerçek)", summary["carbon"]["emissions_g"])]
        ax.bar([b[0] for b in bars], [b[1] for b in bars],
               color=["#8c8c8c"] * len(counterfactual) + ["#2e9e5b"])
        ax.set_ylabel("Toplam salım (g CO2e)"); ax.grid(axis="y", alpha=.3)
        ax.set_title("Aynı iş seti: bölgelere göre (gri: karşı-olgusal, hemen)")
        fig.tight_layout(); fig.savefig(out / "09_bolge_karsi_olgusal.png", dpi=130); plt.close(fig)

    # Zaman çizelgesi: her iş ne zaman gönderildi, ne zaman ve nerede çalıştı
    fig, ax = plt.subplots(figsize=(11, 0.35 * len(done) + 1.5))
    rc = {"eu-central-1": "#8c8c8c", "eu-north-1": "#2e9e5b", "eu-west-3": "#3b82c4", "eu-west-1": "#e3a21a"}
    for i, j in enumerate(sorted(done, key=lambda j: (j["mode"], j["created_at"]))):
        c, s, e = (datetime.fromisoformat(j[k]) for k in ("created_at", "started_at", "stopped_at"))
        ax.plot([c, s], [i, i], color="#cccccc", lw=1)
        ax.plot([s, e], [i, i], color=rc.get(j["region"], "black"), lw=6, solid_capstyle="butt")
        ax.text(e, i, f" {j['mode']} {j['region']}", va="center", fontsize=7)
    ax.set_yticks([]); ax.set_title("İşlerin gönderilme (gri çizgi) ve çalışma (renkli) zamanları")
    fig.autofmt_xdate(); fig.tight_layout(); fig.savefig(out / "08_karar_zaman_cizelgesi.png", dpi=130); plt.close(fig)
    print("Grafikler:", out)


if __name__ == "__main__":
    main()
