"""Read settlement history and write an attribution report; never submit tasks."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.radar_billing import RadarBillingCache
from app.settings import load_settings
from app.subscription import SubscriptionService, SubscriptionStore


async def reconcile(workspace):
    cache = RadarBillingCache(workspace)
    service = SubscriptionService(SubscriptionStore(workspace), load_settings())
    await cache.sync(service)
    report = cache.report(service)
    status = cache.view(service, "")["syncStatus"]
    report["syncStatus"] = status
    account_file = workspace / "accounts.json"
    accounts = json.loads(account_file.read_text()) if account_file.exists() else []
    names = {str(item["id"]): str(item.get("name") or "") for item in accounts}
    report["accountNames"] = names
    if report["complete"]:
        for ident in names:
            report["accounts"].setdefault(ident, "0.000")
    report["note"] = "仅按流水中明确的雷达来源和账号 ID 归属。来源或账号不明的记录未分配，旧全局累计不参与计算。"
    output = workspace / "radar-billing" / "reconciliation-report.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"report": str(output), "syncStatus": status, "complete": report["complete"],
                      "accounts": report["accounts"], "unattributedPoints": report["unattributedPoints"],
                      "unattributedEntryCount": len(report["unattributedEntries"])}, ensure_ascii=False))
    return 0 if status == "ready" and report["complete"] else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=ROOT / "workspace")
    raise SystemExit(asyncio.run(reconcile(parser.parse_args().workspace)))
