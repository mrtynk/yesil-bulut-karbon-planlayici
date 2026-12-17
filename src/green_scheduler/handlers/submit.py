"""İş gönderme Lambda'sı: işleri planlayıcı kuyruğuna (DynamoDB, status=QUEUED) ekler.

Örnek olay:
{
  "experiment_id": "exp-1",
  "jobs": [
    {"name": "gece-raporu", "est_minutes": 10, "slack_hours": 8, "vcpu": 1, "memory_gb": 2,
     "mode": "carbon", "work_seconds": 600}
  ]
}
mode="baseline" olan işler karşılaştırma senaryosudur: ev bölgesinde, hemen çalışır.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

from ..store import Store


def handler(event, context=None, store: Store | None = None, now: datetime | None = None):
    store = store or Store()
    now = now or datetime.now(timezone.utc)
    specs = event.get("jobs") or [event]
    ids = []
    for spec in specs:
        est = float(spec.get("est_minutes", 10))
        slack = float(spec.get("slack_hours", 6))
        mode = spec.get("mode", "carbon")
        if mode not in ("carbon", "baseline"):
            raise ValueError("mode 'carbon' veya 'baseline' olmalı")
        allowed = spec.get("allowed_regions") or os.environ.get("REGIONS", "").split(",")
        job_id = f"{mode[:4]}-{uuid.uuid4().hex[:10]}"
        store.put_job({
            "job_id": job_id,
            "name": spec.get("name", "job"),
            "experiment_id": event.get("experiment_id", spec.get("experiment_id", "default")),
            "mode": mode,
            "status": "QUEUED",
            "created_at": now,
            "deadline": now + timedelta(hours=slack, minutes=est),
            "est_minutes": est,
            "work_seconds": int(spec.get("work_seconds", est * 60)),
            "vcpu": float(spec.get("vcpu", 1)),
            "memory_gb": float(spec.get("memory_gb", 2)),
            "allowed_regions": [r for r in allowed if r],
        })
        ids.append(job_id)
    return {"queued": ids}
