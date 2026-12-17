"""Çevrim dışı simülasyon: planlayıcının (src/green_scheduler/planner.py) AYNI karar fonksiyonu,
saatlik karbon profilleri üzerinde 4 haftalık bir iş akışıyla yeniden oynatılır.

Dört senaryo karşılaştırılır:
  baseline   : her iş hemen, ev bölgesinde (eu-central-1)       -> ödevdeki "tek bölge, hemen"
  temporal   : sadece ev bölgesi, ama zamanda kaydırma serbest  -> veri yurt dışına çıkamıyorsa
  spatial    : hemen, ama en temiz bölgede                       -> erteleme yok
  carbon     : hem zaman hem bölge kaydırma                      -> önerilen sistem

Tahmin hatası: Planlayıcı gerçek değeri değil, %FORECAST_ERR gürültü eklenmiş tahmini görür;
salım ise gerçek (profil) değerle hesaplanır. Böylece kusursuz tahmin varsayımı yapılmaz.

Kullanım:
  python experiments/offline_sim.py                       # sentetik profil
  python experiments/offline_sim.py --profile gercek.csv  # gerçek saatlik veriyle
Çıktı: results/offline/*.csv ve *.png
"""
from __future__ import annotations

import argparse
import csv
import math
import random
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from green_scheduler import emissions, regions  # noqa: E402
from green_scheduler.carbon import DEFAULT_PROFILE, Point, ProfileProvider  # noqa: E402
from green_scheduler.planner import Job, decide  # noqa: E402

TICK_MIN = 15


def true_intensity(prov: ProfileProvider, zone: str, start, minutes: float) -> float:
    """İşin çalıştığı aralığın (dakika ağırlıklı) gerçek ortalama yoğunluğu."""
    total, t, left = 0.0, start, minutes
    while left > 1e-9:
        nxt = (t.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
        step = min(left, (nxt - t).total_seconds() / 60)
        total += prov.latest(zone, now=t).intensity * step
        t += timedelta(minutes=step)
        left -= step
    return total / minutes


def make_jobs(prov: ProfileProvider, n: int, rng: random.Random):
    """Gün içine yayılmış toplu işler: süre 15-120 dk, esneklik (slack) 2-12 saat."""
    horizon_h = prov.length - 48  # son 2 gün tahmin penceresi için boş kalsın
    jobs = []
    for i in range(n):
        t = prov.start + timedelta(minutes=rng.randrange(0, horizon_h * 60, TICK_MIN))
        est = rng.choice([15, 30, 45, 60, 90, 120])
        slack = rng.choice([2, 4, 6, 8, 12])
        jobs.append(Job(f"j{i}", est, t, t + timedelta(hours=slack, minutes=est), vcpu=1, memory_gb=2))
    jobs.sort(key=lambda j: j.submitted_at)
    return jobs


def noisy_signals(prov, region_names, now, err, rng):
    out = {}
    for r in region_names:
        z = regions.get(r).grid_zone
        pts = prov.forecast(z, 24, now=now)
        # İlk nokta = anlık ölçüm (hatasız), sonrakiler tahmin (hatalı)
        out[r] = [pts[0]] + [Point(p.time, max(1.0, p.intensity * (1 + rng.gauss(0, err)))) for p in pts[1:]]
    return out


def simulate(prov, jobs, scenario, err, seed):
    rng = random.Random(seed)
    home = regions.HOME_REGION
    allowed = {"baseline": [home], "temporal": [home], "spatial": list(regions.REGIONS), "carbon": list(regions.REGIONS)}[scenario]
    mode = "baseline" if scenario == "baseline" else "carbon"
    pending, results = [], []
    queue = list(jobs)
    now = jobs[0].submitted_at
    end = jobs[-1].deadline + timedelta(hours=1)
    while now <= end and (queue or pending):
        while queue and queue[0].submitted_at <= now:
            j = queue.pop(0)
            pending.append(Job(j.job_id, j.est_minutes, j.submitted_at, j.deadline, j.vcpu, j.memory_gb, mode, allowed))
        if pending:
            sig = noisy_signals(prov, allowed, now, err, rng)
            for j in list(pending):
                if scenario == "spatial":
                    # erteleme yok: deadline = şimdi gibi davran
                    j2 = Job(j.job_id, j.est_minutes, j.submitted_at, now + timedelta(minutes=j.est_minutes), mode="carbon", allowed_regions=allowed)
                    d = decide(j2, now, sig, home, TICK_MIN)
                else:
                    d = decide(j, now, sig, home, TICK_MIN)
                if d.action == "run":
                    pending.remove(j)
                    zone = regions.get(d.region).grid_zone
                    ci = true_intensity(prov, zone, now, j.est_minutes)
                    hours = j.est_minutes / 60
                    e = emissions.energy_kwh(j.vcpu, j.memory_gb, hours)
                    results.append({
                        "scenario": scenario, "job_id": j.job_id, "region": d.region,
                        "submitted": j.submitted_at.isoformat(), "start": now.isoformat(),
                        "delay_h": (now - j.submitted_at).total_seconds() / 3600,
                        "est_minutes": j.est_minutes,
                        "met_deadline": now + timedelta(minutes=j.est_minutes) <= j.deadline,
                        "intensity": ci, "energy_kwh": e, "emissions_g": e * ci,
                        "cost_usd": emissions.fargate_cost_usd(d.region, j.vcpu, j.memory_gb, hours),
                    })
        now += timedelta(minutes=TICK_MIN)
    return results


def summarize(rows):
    out = {}
    for sc in ("baseline", "temporal", "spatial", "carbon"):
        r = [x for x in rows if x["scenario"] == sc]
        if not r:
            continue
        out[sc] = {
            "jobs": len(r),
            "emissions_kg": sum(x["emissions_g"] for x in r) / 1000,
            "avg_intensity": sum(x["intensity"] for x in r) / len(r),
            "avg_delay_h": sum(x["delay_h"] for x in r) / len(r),
            "p95_delay_h": sorted(x["delay_h"] for x in r)[int(0.95 * (len(r) - 1))],
            "cost_usd": sum(x["cost_usd"] for x in r),
            "deadline_miss": sum(not x["met_deadline"] for x in r),
        }
    base = out["baseline"]["emissions_kg"]
    for v in out.values():
        v["reduction_pct"] = 100 * (1 - v["emissions_kg"] / base)
    return out


def plot(prov, rows, summary, outdir: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = {"baseline": "Tek bölge, hemen", "temporal": "Sadece zaman", "spatial": "Sadece bölge", "carbon": "Zaman + bölge"}
    colors = {"baseline": "#8c8c8c", "temporal": "#e3a21a", "spatial": "#3b82c4", "carbon": "#2e9e5b"}
    keys = list(summary)

    # 1) Karbon profilleri (ilk 7 gün)
    fig, ax = plt.subplots(figsize=(10, 4))
    for r in regions.REGIONS.values():
        pts = prov.series[r.grid_zone][:24 * 7]
        ax.plot([p.time for p in pts], [p.intensity for p in pts], label=f"{r.aws_region} ({r.city}, {r.grid_zone})")
    ax.set_ylabel("gCO2e/kWh"); ax.set_title("Bölgelerin saatlik karbon yoğunluğu (ilk 7 gün)")
    ax.legend(fontsize=8, ncol=2); ax.grid(alpha=.3); fig.autofmt_xdate(); fig.tight_layout()
    fig.savefig(outdir / "01_karbon_profilleri.png", dpi=130); plt.close(fig)

    # 2) Toplam salım, maliyet ve gecikme karşılaştırması
    fig, axs = plt.subplots(1, 3, figsize=(13, 4))
    metrics = [("emissions_kg", "Toplam salım (kg CO2e)"), ("cost_usd", "Toplam maliyet (USD)"), ("avg_delay_h", "Ortalama bekleme (saat)")]
    for ax, (m, title) in zip(axs, metrics):
        vals = [summary[k][m] for k in keys]
        bars = ax.bar([names[k] for k in keys], vals, color=[colors[k] for k in keys])
        ax.set_title(title); ax.tick_params(axis="x", rotation=20); ax.grid(axis="y", alpha=.3)
        for b, v in zip(bars, vals):
            ax.annotate(f"{v:.2f}", (b.get_x() + b.get_width() / 2, v), ha="center", va="bottom", fontsize=8)
    fig.tight_layout(); fig.savefig(outdir / "02_senaryo_karsilastirma.png", dpi=130); plt.close(fig)

    # 3) Ev bölgesinde günün saatine göre iş başlangıçları (zamansal kaydırmanın etkisi)
    fig, ax = plt.subplots(figsize=(10, 4))
    for k in ("baseline", "temporal"):
        hours = [int(x["start"][11:13]) for x in rows if x["scenario"] == k]
        ax.hist(hours, bins=range(25), alpha=.6, label=names[k], color=colors[k])
    de = prov.series["DE"]
    avg_by_hour = [sum(p.intensity for p in de if p.time.hour == h) / (len(de) / 24) for h in range(24)]
    ax2 = ax.twinx(); ax2.plot([h + .5 for h in range(24)], avg_by_hour, color="black", lw=2, label="DE ort. yoğunluk")
    ax.set_xlabel("Başlangıç saati (UTC)"); ax.set_ylabel("İş sayısı"); ax2.set_ylabel("gCO2e/kWh")
    ax.set_title("Zamansal kaydırma: işler öğlen (güneş) saatlerine kayıyor")
    ax.legend(loc="upper left"); ax2.legend(loc="upper right"); fig.tight_layout()
    fig.savefig(outdir / "03_saatlik_dagilim.png", dpi=130); plt.close(fig)

    # 4) Bölge dağılımı
    fig, ax = plt.subplots(figsize=(7, 4))
    regs = list(regions.REGIONS)
    w = 0.2
    for i, k in enumerate(keys):
        cnt = [sum(1 for x in rows if x["scenario"] == k and x["region"] == r) for r in regs]
        ax.bar([j + i * w for j in range(len(regs))], cnt, w, label=names[k], color=colors[k])
    ax.set_xticks([j + 1.5 * w for j in range(len(regs))], regs); ax.set_ylabel("İş sayısı")
    ax.set_title("İşlerin bölgelere dağılımı"); ax.legend(fontsize=8); fig.tight_layout()
    fig.savefig(outdir / "04_bolge_dagilimi.png", dpi=130); plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE))
    ap.add_argument("--jobs", type=int, default=500)
    ap.add_argument("--forecast-error", type=float, default=0.10)
    ap.add_argument("--seed", type=int, default=32)
    ap.add_argument("--out", default=str(ROOT / "results" / "offline"))
    a = ap.parse_args()

    prov = ProfileProvider(a.profile, cyclic=False)
    jobs = make_jobs(prov, a.jobs, random.Random(a.seed))
    rows = []
    for sc in ("baseline", "temporal", "spatial", "carbon"):
        rows += simulate(prov, jobs, sc, a.forecast_error, a.seed)
    summary = summarize(rows)

    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    with open(out / "jobs.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    with open(out / "summary.csv", "w", newline="") as f:
        cols = ["scenario", *next(iter(summary.values())).keys()]
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader()
        for k, v in summary.items():
            w.writerow({"scenario": k, **{m: round(x, 4) if isinstance(x, float) else x for m, x in v.items()}})
    plot(prov, rows, summary, out)

    print(f"{a.jobs} iş, tahmin hatası %{a.forecast_error*100:.0f}, profil: {Path(a.profile).name}")
    print(f"{'senaryo':10} {'kgCO2e':>8} {'azalma%':>8} {'ort.g/kWh':>10} {'ort.bekleme':>12} {'p95':>6} {'maliyet$':>9} {'kaçan':>6}")
    for k, v in summary.items():
        print(f"{k:10} {v['emissions_kg']:8.3f} {v['reduction_pct']:8.1f} {v['avg_intensity']:10.1f} "
              f"{v['avg_delay_h']:11.2f}s {v['p95_delay_h']:5.1f}s {v['cost_usd']:9.3f} {v['deadline_miss']:6d}")


if __name__ == "__main__":
    main()
