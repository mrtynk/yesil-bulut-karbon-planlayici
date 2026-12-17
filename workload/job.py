"""AWS Batch (Fargate) üzerinde çalışan örnek toplu iş.

Gece çalışan bir veri işleme / model eğitimi işini temsil eder: WORK_SECONDS boyunca CPU'yu
tam kullanan bir Monte Carlo hesaplaması (pi tahmini) yapar ve sonucu log'a yazar.
Bu dosya Terraform tarafından base64 olarak iş tanımına gömülür; ayrı bir imaj (ECR) gerekmez.
"""
import json
import os
import random
import time

work_seconds = int(os.environ.get("WORK_SECONDS", "300"))
job_id = os.environ.get("JOB_ID", "local")
region = os.environ.get("AWS_REGION", "local")

start = time.time()
inside = total = 0
rng = random.Random(42)
while time.time() - start < work_seconds:
    for _ in range(100_000):
        x, y = rng.random(), rng.random()
        inside += x * x + y * y <= 1.0
    total += 100_000

print(json.dumps({
    "job_id": job_id,
    "region": region,
    "seconds": round(time.time() - start, 1),
    "samples": total,
    "pi_estimate": 4 * inside / total if total else None,
}))
