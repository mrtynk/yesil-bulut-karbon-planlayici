"""AWS Price List API'den (herkese açık, anahtar gerekmez) Fargate on-demand fiyatlarını çeker.
regions.py'deki fiyatları güncellemek için kullanılır.

Kullanım: python scripts/fetch_fargate_prices.py
"""
import json
import urllib.request

REGIONS = ["eu-central-1", "eu-north-1", "eu-west-3", "eu-west-1"]
URL = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonECS/current/{}/index.json"

for region in REGIONS:
    data = json.loads(urllib.request.urlopen(URL.format(region)).read())
    prices = {}
    for sku, p in data["products"].items():
        ut = p["attributes"].get("usagetype", "")
        if any(x in ut for x in ("ARM", "Windows", "Spot")):
            continue
        kind = "vcpu_hour" if "Fargate-vCPU-Hours:perCPU" in ut else "gb_hour" if "Fargate-GB-Hours" in ut else None
        if kind:
            for term in data["terms"]["OnDemand"].get(sku, {}).values():
                for dim in term["priceDimensions"].values():
                    prices[kind] = float(dim["pricePerUnit"]["USD"])
    print(region, prices)
