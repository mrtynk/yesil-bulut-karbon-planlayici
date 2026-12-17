"""Gerçek bulut deneyi: aynı iş setini iki senaryoda (baseline ve carbon) kurulu sisteme gönderir.

Her iş iki kez gönderilir: bir kez mode=baseline (eu-central-1, hemen), bir kez mode=carbon
(planlayıcı karar verir). İşler bitince collect_results.py ile sonuçlar toplanır.

Maliyet: varsayılan 10 iş x 2 senaryo x 5 dk x 1 vCPU/2GB Fargate ≈ 0.1 USD.

Kullanım:
  python experiments/run_experiment.py --experiment exp1 --jobs 10 --work-seconds 300 --slack-hours 6
"""
import argparse
import json
import random

import boto3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--experiment", required=True)
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--work-seconds", type=int, default=300)
    ap.add_argument("--slack-hours", type=float, default=6)
    ap.add_argument("--region", default="eu-central-1")
    ap.add_argument("--function", default="green-submit")
    ap.add_argument("--only-region", help="Sadece bu bölgeye izin ver (ör. veri egemenliği senaryosu)")
    a = ap.parse_args()

    rng = random.Random(a.experiment)
    specs = []
    for i in range(a.jobs):
        work = int(a.work_seconds * rng.choice([0.5, 1, 1.5]))
        for mode in ("baseline", "carbon"):
            s = {"name": f"is-{i}", "est_minutes": round(work / 60, 1), "work_seconds": work,
                 "slack_hours": a.slack_hours, "mode": mode, "vcpu": 1, "memory_gb": 2}
            if a.only_region and mode == "carbon":
                s["allowed_regions"] = [a.only_region]
            specs.append(s)

    lam = boto3.client("lambda", region_name=a.region)
    resp = lam.invoke(FunctionName=a.function,
                      Payload=json.dumps({"experiment_id": a.experiment, "jobs": specs}).encode())
    out = json.loads(resp["Payload"].read())
    print(json.dumps(out, indent=2))
    print(f"{len(specs)} iş kuyruğa alındı. Planlayıcı en geç {a.slack_hours} saat içinde hepsini çalıştıracak.")
    print(f"Durum: python experiments/collect_results.py --experiment {a.experiment}")


if __name__ == "__main__":
    main()
