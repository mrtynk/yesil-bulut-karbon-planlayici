"""DynamoDB erişimi: iş kayıtları (jobs) ve karbon yoğunluğu günlüğü (carbon_log).

jobs tablosu
  pk: job_id
  status: QUEUED (planlayıcıda bekliyor) -> SUBMITTED (Batch'e gönderildi) -> RUNNING -> SUCCEEDED / FAILED
  GSI "status-index": (status, created_at) ile bekleyen / aktif işler hızlı sorgulanır.

carbon_log tablosu
  pk: region, sk: ts (ISO zaman). Her planlayıcı tetiklemesinde her bölgenin anlık yoğunluğu yazılır.
  İş bittiğinde, işin gerçekten çalıştığı aralıktaki ortalama yoğunluk buradan hesaplanır.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

ACTIVE = ("SUBMITTED", "RUNNING")


def to_ddb(v):
    """float -> Decimal (DynamoDB float kabul etmez), datetime -> ISO metin."""
    if isinstance(v, float):
        return Decimal(str(round(v, 6)))
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).isoformat()
    if isinstance(v, dict):
        return {k: to_ddb(x) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [to_ddb(x) for x in v]
    return v


def from_ddb(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, dict):
        return {k: from_ddb(x) for k, x in v.items()}
    if isinstance(v, list):
        return [from_ddb(x) for x in v]
    return v


class Store:
    def __init__(self, jobs_table: str | None = None, carbon_table: str | None = None, session=None):
        ddb = (session or boto3).resource("dynamodb")
        self.jobs = ddb.Table(jobs_table or os.environ["JOBS_TABLE"])
        self.carbon = ddb.Table(carbon_table or os.environ["CARBON_TABLE"])

    # --- işler ---
    def put_job(self, item: dict):
        self.jobs.put_item(Item=to_ddb(item))

    def update_job(self, job_id: str, **fields):
        fields = {k: v for k, v in fields.items() if v is not None}
        names = {f"#{k}": k for k in fields}
        values = {f":{k}": to_ddb(v) for k, v in fields.items()}
        expr = "SET " + ", ".join(f"#{k} = :{k}" for k in fields)
        self.jobs.update_item(Key={"job_id": job_id}, UpdateExpression=expr,
                              ExpressionAttributeNames=names, ExpressionAttributeValues=values)

    def jobs_with_status(self, status: str) -> list[dict]:
        items, kwargs = [], {"IndexName": "status-index", "KeyConditionExpression": Key("status").eq(status)}
        while True:
            resp = self.jobs.query(**kwargs)
            items += resp["Items"]
            if "LastEvaluatedKey" not in resp:
                return [from_ddb(i) for i in items]
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    def get_job(self, job_id: str) -> dict | None:
        item = self.jobs.get_item(Key={"job_id": job_id}).get("Item")
        return from_ddb(item) if item else None

    def scan_jobs(self, experiment_id: str | None = None) -> list[dict]:
        items, kwargs = [], {}
        while True:
            resp = self.jobs.scan(**kwargs)
            items += resp["Items"]
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        items = [from_ddb(i) for i in items]
        return [i for i in items if experiment_id is None or i.get("experiment_id") == experiment_id]

    # --- karbon günlüğü ---
    def log_carbon(self, region: str, ts: datetime, intensity: float, provider: str, zone: str):
        ttl = int((ts + timedelta(days=60)).timestamp())
        self.carbon.put_item(Item=to_ddb({"region": region, "ts": ts, "intensity": intensity,
                                          "provider": provider, "zone": zone, "expires_at": ttl}))

    def carbon_between(self, region: str, start: datetime, end: datetime) -> list[float]:
        resp = self.carbon.query(KeyConditionExpression=Key("region").eq(region)
                                 & Key("ts").between(to_ddb(start), to_ddb(end)))
        return [float(i["intensity"]) for i in resp["Items"]]
