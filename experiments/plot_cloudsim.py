"""CloudSim Plus simülasyon sonuçlarını (results/cloudsim/*.csv) grafiğe döker.

Kullanım: python experiments/plot_cloudsim.py
"""
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "results" / "cloudsim"

NAMES = {"baseline": "Tek bölge,\nhemen", "temporal": "Sadece\nzaman", "temporal_cap": "Zaman +\nkapasite",
         "spatial": "Sadece\nbölge", "carbon": "Zaman +\nbölge", "carbon_cap": "Zaman + bölge\n+ kapasite"}
COLORS = {"baseline": "#8c8c8c", "temporal": "#e3a21a", "temporal_cap": "#b57f0f", "spatial": "#3b82c4",
          "carbon": "#2e9e5b", "carbon_cap": "#1d6b3c"}


def main():
    s = list(csv.DictReader(open(D / "summary.csv")))
    keys = [r["scenario"] for r in s]
    fig, axs = plt.subplots(1, 3, figsize=(16, 4.4))
    for ax, (col, title) in zip(axs, [("emissions_kg", "Toplam salım (kg CO2e)"),
                                      ("avg_wait_h", "Ortalama bekleme (saat)"),
                                      ("miss_pct", "Son teslim kaçıran iş (%)")]):
        vals = [float(r[col]) for r in s]
        bars = ax.bar([NAMES[k] for k in keys], vals, color=[COLORS[k] for k in keys])
        ax.set_title(title); ax.grid(axis="y", alpha=.3); ax.tick_params(axis="x", labelsize=8)
        for b, v in zip(bars, vals):
            ax.annotate(f"{v:.2f}", (b.get_x() + b.get_width() / 2, v), ha="center", va="bottom", fontsize=8)
    n = s[0]["jobs"]
    fig.suptitle(f"CloudSim Plus: {n} iş, 4 veri merkezi, 28 gün", fontsize=11)
    fig.tight_layout(); fig.savefig(D / "05_cloudsim_karsilastirma.png", dpi=130); plt.close(fig)

    # Bölge başına eşzamanlı çalışan iş sayısı (carbon vs carbon_cap) -> kapasite etkisi
    rows = list(csv.DictReader(open(D / "jobs.csv")))
    fig, axs = plt.subplots(1, 2, figsize=(13, 4), sharey=True)
    for ax, sc in zip(axs, ("carbon", "carbon_cap")):
        r = [x for x in rows if x["scenario"] == sc and x["region"] == "eu-north-1"]
        # 7. gün boyunca saatlik kuyruk + çalışan iş sayısı
        t0, t1 = 7 * 24 * 60, 9 * 24 * 60
        xs = list(range(t0, t1, 15))
        busy = [sum(1 for x in r if float(x["planned_start_min"]) <= t < float(x["finish_min"])) for t in xs]
        ax.plot([(t - t0) / 60 for t in xs], busy, color=COLORS[sc])
        ax.axhline(12, ls="--", color="red", label="eu-north-1 kapasitesi (12 iş)")
        ax.set_title(f"{NAMES[sc].replace(chr(10), ' ')}: eu-north-1'de çalışan + bekleyen iş")
        ax.set_xlabel("Saat (7. günden itibaren)"); ax.grid(alpha=.3); ax.legend(fontsize=8)
    axs[0].set_ylabel("İş sayısı")
    fig.tight_layout(); fig.savefig(D / "06_kapasite_etkisi.png", dpi=130); plt.close(fig)
    print("Grafikler:", D)


if __name__ == "__main__":
    main()
