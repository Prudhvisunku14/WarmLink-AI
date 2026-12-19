"""A transparent monthly cost model for the WarmLink AWS stack. A CALCULATION, not a quote and not a bill: nothing here talks to AWS.

    py -3.12 tools/aws_cost_model.py            print the three workloads
    py -3.12 tools/aws_cost_model.py --json     the same as JSON

Every number below is an ASSUMPTION written down so it can be argued with. The unit prices are approximate list prices. Phase 5D.2 (2026-12-19) compared them with AWS's own public pages; see PROVENANCE below for
what was confirmed, what was only seen at the US East rate (the Mumbai rate was not visible on the page), and what could not be found. AWS changes prices:
re-check before relying on a total, and re-run this script with the corrected PRICES. The shape of the answer (which lines are fixed, which scale with use) is
more reliable than the third digit.
"""

import argparse
import json

PRICES = {
    "lambda_per_million_requests": 0.20,
    "lambda_per_gb_second_arm64": 0.0000133334,
    "httpapi_per_million_requests": 1.00,
    "ddb_per_million_write_units": 0.71,
    "ddb_per_million_read_units": 0.14,
    "ddb_storage_per_gb_month": 0.285,
    "ddb_pitr_per_gb_month": 0.228,
    "ddb_free_storage_gb": 25,
    "cognito_per_mau": 0.015,
    "cognito_free_mau": 10_000,
    "cloudfront_per_gb": 0.109,
    "cloudfront_per_10k_https_requests": 0.012,
    "cloudfront_free_gb": 1024,
    "cloudfront_free_million_requests": 10,
    "s3_per_gb_month": 0.025,
    "sqs_per_million_requests": 0.40,
    "sqs_free_million_requests": 1,
    "eventbridge_per_million_events": 1.00,
    "logs_ingest_per_gb": 0.67,
    "logs_storage_per_gb_month": 0.033,
    "alarm_each": 0.10,
    "alarms_free": 10,
    "dashboard_each": 3.00,
    "dashboards_free": 3,
    "custom_metric_each": 0.30,
    "custom_metrics_free": 10,
    "secret_each": 0.40,
    "location_per_thousand_routes": 0.50,
    "waf_acl": 5.00,
    "waf_rule": 1.00,
    "waf_per_million_requests": 0.60,
}

# What Phase 5D.2 could confirm from AWS's public pages (no account, no price-list API). "US only" = the page showed the N. Virginia rate, not Mumbai's.
PROVENANCE = {
    "confirmed for India/any region": ["CloudFront: 1 TB and 10 M requests free every month; HTTPS requests 0.012 USD per 10,000 and the first 9 TB 0.109 USD/GB (India column)",
                                       "Cognito: Essentials is the default tier for new pools; 10,000 free MAU a month, 0.015 USD per MAU after",
                                       "EventBridge custom bus 1.00 USD per million events (the template uses this classic bus; the page also lists a newer per-GB bus: confirm before changing)",
                                       "API Gateway HTTP API 1.00 USD per million for the first 300 M (read from a worked example)"],
    "seen at the US East rate only (Mumbai not visible)": ["DynamoDB on-demand writes 0.625 / reads 0.125 per million and storage 0.25 per GB, transactional = 2x units (so the model's 0.71 / 0.14 / 0.285 are an assumed ~14% Mumbai uplift)",
                                                            "Lambda 0.20 per million requests and 0.0000166667 per GB-second on x86 (Arm is 20% cheaper: 0.0000133334 is the model's figure)",
                                                            "CloudWatch alarm 0.10, custom metric 0.30 (first 10,000), 3 free dashboards, Logs ingestion about 0.50 per GB and storage 0.03 (the model uses 0.67 / 0.033, deliberately higher)",
                                                            "Secrets Manager 0.40 per secret per month and 0.05 per 10,000 calls; SQS 1 M requests free (the rate after is not visible)"],
    "not found, still an assumption": ["Amazon Location CalculateRoutes price per 1,000 requests (the page's price cells did not load); only a trial of 10,000 routes a month for 3 months was visible",
                                       "dashboard price beyond the 3 free (0.00 for these workloads)", "WAF prices (not fetched)", "Bedrock (off; not priced)"],
}

STACK = {"secrets": 3, "alarms": 14, "dashboards": 1, "custom_metrics": 13}

WORKLOADS = {
    "small hackathon demo": {
        "note": "a handful of testers and a judging demo; schedules on; no WAF, no Bedrock, no Location",
        "api_requests": 60_000, "active_users": 50, "page_loads": 3_000, "avg_ms": 150, "memory_gb": 1.0, "write_share": 0.08,
        "board_kb_gz": 25, "stored_gb": 0.05, "events": 3_000, "schedule_invocations": 19_440, "log_kb_per_request": 1.5, "optional": {},
    },
    "moderate testing": {
        "note": "a pilot with a few hundred accounts; real traffic from volunteers and suppliers during one relief week",
        "api_requests": 1_000_000, "active_users": 600, "page_loads": 40_000, "avg_ms": 150, "memory_gb": 1.0, "write_share": 0.10,
        "board_kb_gz": 40, "stored_gb": 0.5, "events": 60_000, "schedule_invocations": 19_440, "log_kb_per_request": 1.5, "optional": {"location_routes": 20_000},
    },
    "larger operational workload": {
        "note": "a city-scale season: thousands of active accounts, constant polling, WAF in front, route calculation on",
        "api_requests": 20_000_000, "active_users": 12_000, "page_loads": 600_000, "avg_ms": 180, "memory_gb": 1.0, "write_share": 0.12,
        "board_kb_gz": 90, "stored_gb": 5, "events": 1_500_000, "schedule_invocations": 19_440, "log_kb_per_request": 1.5, "optional": {"location_routes": 400_000, "waf": True},
    },
}


def model(w, p=PRICES, stack=STACK):
    n = w["api_requests"]
    read_units_per_request = max(1, w["board_kb_gz"] / 4)          # a strongly consistent read is one unit per 4 KB
    write_units_per_board_write = w["board_kb_gz"] + 10             # one unit per KB, plus the audit and approval items written with it
    writes = n * w["write_share"]
    reads = n
    # a transactional write costs TWO units per KB (DynamoDB prices TransactWriteItems at double); every state change here is a transaction
    ddb_write_units = 2 * (writes * write_units_per_board_write + n * 1.0)    # plus small counters, rate-limit items, idempotency leases
    ddb_read_units = reads * read_units_per_request * 0.6                     # 60% of requests read the board; the rest read small items
    lines = {}
    lines["Lambda requests"] = (n + w["schedule_invocations"] + w["events"] / 10) / 1e6 * p["lambda_per_million_requests"]
    lines["Lambda compute"] = (n * w["avg_ms"] / 1000 * w["memory_gb"] + w["schedule_invocations"] * 0.5 * w["memory_gb"] + w["events"] * 0.2 * w["memory_gb"]) * p["lambda_per_gb_second_arm64"]
    lines["API Gateway HTTP API"] = n / 1e6 * p["httpapi_per_million_requests"]
    lines["DynamoDB writes"] = ddb_write_units / 1e6 * p["ddb_per_million_write_units"]
    lines["DynamoDB reads"] = ddb_read_units / 1e6 * p["ddb_per_million_read_units"]
    lines["DynamoDB storage + point-in-time recovery"] = max(0, w["stored_gb"] - p["ddb_free_storage_gb"]) * p["ddb_storage_per_gb_month"] + w["stored_gb"] * p["ddb_pitr_per_gb_month"]
    lines["Cognito"] = max(0, w["active_users"] - p["cognito_free_mau"]) * p["cognito_per_mau"]
    cf_requests = n + w["page_loads"] * 25
    cf_gb = (n * 6 / 1e6) + (w["page_loads"] * 1.2 / 1e3)                    # ~6 KB per API response on the wire, ~1.2 MB per full page load (gzip)
    lines["CloudFront"] = (max(0, cf_gb - p["cloudfront_free_gb"]) * p["cloudfront_per_gb"]
                           + max(0, cf_requests / 1e6 - p["cloudfront_free_million_requests"]) * 100 * p["cloudfront_per_10k_https_requests"])
    lines["S3 (front end, ~3 MB with versions)"] = 0.01 * p["s3_per_gb_month"] + 0.01
    lines["EventBridge + SQS"] = w["events"] / 1e6 * p["eventbridge_per_million_events"] + max(0, w["events"] * 4 / 1e6 - p["sqs_free_million_requests"]) * p["sqs_per_million_requests"]
    log_gb = n * w["log_kb_per_request"] / 1e6
    lines["CloudWatch Logs"] = log_gb * p["logs_ingest_per_gb"] + log_gb * p["logs_storage_per_gb_month"]
    lines["Alarms, dashboard, custom metrics (fixed)"] = (max(0, stack["alarms"] - p["alarms_free"]) * p["alarm_each"] + max(0, stack["dashboards"] - p["dashboards_free"]) * p["dashboard_each"]
                                                          + max(0, stack["custom_metrics"] - p["custom_metrics_free"]) * p["custom_metric_each"])
    lines["Secrets Manager (fixed)"] = stack["secrets"] * p["secret_each"]
    opt = w["optional"]
    lines["Amazon Location routes (optional)"] = opt.get("location_routes", 0) / 1000 * p["location_per_thousand_routes"]
    lines["AWS WAF (optional, fixed)"] = (p["waf_acl"] + 2 * p["waf_rule"] + cf_requests / 1e6 * p["waf_per_million_requests"]) if opt.get("waf") else 0.0
    lines["Amazon Bedrock (optional)"] = 0.0
    total = sum(lines.values())
    fixed = lines["Secrets Manager (fixed)"] + lines["Alarms, dashboard, custom metrics (fixed)"] + lines["AWS WAF (optional, fixed)"]
    return {"lines": {k: round(v, 2) for k, v in lines.items()}, "total": round(total, 2), "fixed_part": round(fixed, 2), "ddb_write_units": int(ddb_write_units), "ddb_read_units": int(ddb_read_units)}


RANGE_FACTORS = (0.5, 1.0, 2.0)      # low / likely / high: the assumed volumes halved and doubled. Prices are not varied; check them separately.


def volume_range(w):
    """Totals at half, the assumed and double the volume. Fixed items (secrets, alarms, scheduled invocations, WAF's own price) do not move."""
    out = []
    for f in RANGE_FACTORS:
        scaled = dict(w, api_requests=int(w["api_requests"] * f), active_users=int(w["active_users"] * f), page_loads=int(w["page_loads"] * f), events=int(w["events"] * f),
                      optional={k: (v * f if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in w["optional"].items()})
        out.append(model(scaled)["total"])
    return out


def idle_month():
    """A dev stack that exists but nobody uses: only the fixed items and the schedules."""
    w = dict(WORKLOADS["small hackathon demo"], api_requests=0, active_users=0, page_loads=0, events=0, optional={})
    return model(w)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    out = {name: {**w, **model(w), "range_low_likely_high": volume_range(w)} for name, w in WORKLOADS.items()}
    out["idle dev stack (no traffic)"] = {**idle_month(), "note": "created and left running with schedules enabled"}
    if args.json:
        print(json.dumps(out, indent=2))
        return
    idle = out.pop("idle dev stack (no traffic)")
    names = list(out)
    print(f"{'line (USD per month)':50s}" + "".join(f"{n[:26]:>28s}" for n in names))
    for line in out[names[0]]["lines"]:
        print(f"{line:50s}" + "".join(f"{out[n]['lines'][line]:28.2f}" for n in names))
    print(f"{'TOTAL':50s}" + "".join(f"{out[n]['total']:28.2f}" for n in names))
    print(f"{'  of which fixed regardless of use':50s}" + "".join(f"{out[n]['fixed_part']:28.2f}" for n in names))
    print(f"{'  range: half / assumed / double the volume':50s}" + "".join(f"{'/'.join(f'{x:.0f}' for x in out[n]['range_low_likely_high']):>28s}" for n in names))
    print(f"\nIdle dev stack with schedules on and no users: about {idle['total']:.2f} USD per month (lines: " + ", ".join(f"{k} {v:.2f}" for k, v in idle["lines"].items() if v) + ")")
    print("\nApproximate list prices, partly confirmed (see PROVENANCE in this file), not a quote. See docs/aws-cost-estimate.md for what each line assumes.")


if __name__ == "__main__":
    main()
