"""AWS Lambda entry points. The application is NOT re-implemented here: `run.build(args, inject=...)` assembles the very same request handler class (`Web`) that
serves the local application, over DynamoDB repositories and Cognito instead of SQLite and local sign-in, and this module only converts between an API Gateway
HTTP API (payload format 2.0) event and that handler.

Entry points (all four are in this file so one deployment package serves them):
  api_handler(event, context)         API Gateway HTTP API -> the application's request handler (paths under /api only; the page and its assets come from S3 via CloudFront)
  events_handler(event, context)      SQS event source (ReportBatchItemFailures) -> idempotent consumers (recommend and notify only)
  scheduled_handler(event, context)   EventBridge schedule: {"task": "relay" | "reconcile" | "maintenance" | "dispatch"}
  worker_handler(event, context)      SQS -> queued heavy jobs (the optimiser executor; declared in the template, not provisioned by default)

Request handling decisions
  * Host header: not checked here (API Gateway routed the request). The ORIGIN header is checked on every state-changing request against WARMLINK_ALLOWED_ORIGINS
    exactly as the local server checks its own origin; with none configured every POST is refused.
  * Origin verification: when WARMLINK_ORIGIN_SECRET_ARN is set, a request must carry the secret CloudFront adds as `x-origin-verify`; anything else (a direct call to the
    API Gateway address) is refused. This keeps rate limits and the client address meaningful.
  * Client address: with CloudFront in front, API Gateway sees CloudFront. The viewer address is read from X-Forwarded-For, counted from the RIGHT by the number of
    trusted proxies (WARMLINK_TRUSTED_PROXY_HOPS), because everything to the left is supplied by the client and can be forged.
  * Session: the session cookie works as locally (HttpOnly, SameSite=Strict, Secure). A request without the cookie may carry `Authorization: Bearer <access token>`.
  * Correlation id: `x-correlation-id` if well formed, else the API Gateway request id. Returned on every response and logged. No cookie, token, password, one-time code,
    e-mail address or coordinate is logged (aws/observability.py redacts by key and by pattern).
  * No background thread is started (Lambda may freeze the process between calls): refreshes, dispatch re-plans, outbox publishing and retention run as scheduled invocations.
  * Live and Demo are separate: this adapter never builds Demo Mode; `/api/demo/*` is refused by the application because demo_on is False, and the demo cookie name is not accepted.
"""

import base64
import hmac
import http.client
import io
import json
import re
import time
import types

from aws import config as cfgmod
from aws import observability as obs

MAX_BODY = 200_000
SKIP_HEADERS = {"content-length", "date", "server", "connection", "transfer-encoding"}
_IP = re.compile(r"^[0-9a-fA-F:.]{3,45}$")
SECURITY_HEADERS = {"Strict-Transport-Security": "max-age=31536000; includeSubDomains", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}


class Runtime:
    """Everything one warm Lambda instance holds. Built once per cold start."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


# ======================================================================================================================================
# Assembly
# ======================================================================================================================================
def lambda_args(config):
    """The command-line arguments the local server would have, for a Lambda: no demo, no feeds thread, Secure cookies, no listener."""
    return types.SimpleNamespace(demo=False, ddb=None, cloud=None, db=None, auth_db=None, demand_db=None, approvals_db=None, demo_dir=None, offline=False, reseed=False,
                                 map_tiles="osm", secure_cookies=True, no_feeds=True, check_sources=False, port=0, open=False)


def assemble(config, *, table, cognito_client, jwks_loader, csrf_key, origin_secret=None, approvals_secret=None, clock=time.time, bus=None, queue=None,
             provider=None, location_client=None, bedrock_client=None, notifier_providers=None, log_stream=None):
    """Build the runtime from explicit parts. Tests pass in-memory parts; `from_environment` passes real ones. Nothing here reads the environment."""
    import contact as contact_mod
    import route_provider
    import run
    from aws import bedrock, cognito, consumers, events, notifications, routing_aws
    from aws.accounts_repo import DynamoAccountStore
    from aws.approvals_repo import DynamoApprovalStore
    from aws.board_store import DynamoBoardStore
    from aws.demand_repo import DynamoDemandStore

    log = obs.Logger(config.log_level, log_stream)
    accounts = DynamoAccountStore(table)
    keys = cognito.JwksCache(jwks_loader)
    auth = cognito.CognitoAuthProvider(accounts, cognito_client, config.cognito_pool_id, config.cognito_client_id, config.region, keys, csrf_key, clock=clock)
    board = DynamoBoardStore(table, clock=clock)
    demand = DynamoDemandStore(table)
    approvals = DynamoApprovalStore(table, secret=approvals_secret)
    fallback = route_provider.choose(False, env={"WARMLINK_ROUTING": "estimate"}, road_graph=False)
    routing = provider or routing_aws.build_provider(config, fallback, location_client)
    advisory = bedrock.advisory_for(config, bedrock_client)
    outbox = events.Outbox(table)
    providers = notifications.providers_for(config, table, clients=notifier_providers or {})
    notifier = notifications.Notifier(table, providers, lambda account_id, channel: _contact_of(accounts, approvals, account_id, channel))
    inject = {"store": board, "auth": auth, "demand": demand, "approvals": approvals, "provider": routing, "contact": contact_mod.NotConfigured(), "advisory": advisory,
              "hosts": None, "origins": list(config.allowed_origins) + ([config.public_url] if config.public_url else []), "cookie_name": "wl_session"}
    app = run.build(lambda_args(config), inject=inject)
    handlers = consumers.Handlers(app.automation, notifier, lambda: [a["id"] for a in accounts.list_accounts("duty_officer", "active")],
                                  log=lambda record: log.info(record.pop("event"), **record))
    consumer = events.Consumer("main", table, handlers.table(), log=lambda record: log.info(record.pop("event"), **record))
    return Runtime(config=config, table=table, accounts=accounts, auth=auth, board=board, demand=demand, approvals=approvals, app=app, outbox=outbox, notifier=notifier,
                   handlers=handlers, consumer=consumer, bus=bus, queue=queue, log=log, origin_secret=origin_secret, clock=clock, advisory=advisory, routing=routing)


def _contact_of(accounts, approvals, account_id, channel):
    """(address, verified) for a notification. Only email is held; it counts as verified when the contact check or an officer confirmed it."""
    if channel != "email":
        return None, False
    state = approvals.contact_state(account_id) if hasattr(approvals, "contact_state") else None
    verified = bool(state and state.get("verified"))
    return (accounts.email_of(account_id) if verified else None), verified


_RUNTIME = None


def from_environment(env=None):
    """The real thing, for a deployed Lambda: reads WARMLINK_* variables, refuses unless AWS is switched on, builds boto3 clients lazily. NOT cloud-tested."""
    config = cfgmod.load(env)
    config.require_aws("The Lambda deployment")
    if config.backend != "dynamodb" or config.auth_provider != "cognito":
        raise cfgmod.ConfigError("The Lambda deployment needs WARMLINK_BACKEND=dynamodb and WARMLINK_AUTH_PROVIDER=cognito.")
    if not (config.cognito_pool_id and config.cognito_client_id and config.csrf_secret_arn):
        raise cfgmod.ConfigError("WARMLINK_COGNITO_POOL_ID, WARMLINK_COGNITO_CLIENT_ID and WARMLINK_CSRF_SECRET_ARN are required.")
    import boto3
    from aws import cognito, events
    from aws.tables import DynamoTable
    secrets = boto3.client("secretsmanager", region_name=config.region)

    def secret(arn):
        return secrets.get_secret_value(SecretId=arn)["SecretString"] if arn else None

    table = DynamoTable(config.table_name, region=config.region, endpoint=config.ddb_endpoint or None)
    bus = events.EventBridgeBus(config.event_bus, region=config.region) if config.event_bus else None
    queue = events.SqsQueue(config.queue_url, region=config.region) if config.queue_url else None
    return assemble(config, table=table, cognito_client=boto3.client("cognito-idp", region_name=config.region),
                    jwks_loader=lambda: cognito.fetch_jwks(config.region, config.cognito_pool_id), csrf_key=secret(config.csrf_secret_arn),
                    origin_secret=secret(config.origin_secret_arn), approvals_secret=secret(config.approvals_secret_arn), bus=bus, queue=queue)


def runtime():
    global _RUNTIME
    if _RUNTIME is None:
        _RUNTIME = from_environment()
    return _RUNTIME


# ======================================================================================================================================
# API Gateway HTTP API (payload 2.0) <-> the application's handler
# ======================================================================================================================================
def _viewer_address(value):
    """`CloudFront-Viewer-Address` is "ip:port" (an IPv6 address is not bracketed). Returns the address or ""."""
    host = str(value or "").strip().rsplit(":", 1)[0].strip("[]")
    return host if _IP.match(host) else ""


def client_ip(headers, source_ip, hops, verified=False):
    """The viewer's address.

    `verified` means the request carried the CloudFront-only shared value, so CloudFront (which sets `CloudFront-Viewer-Address` itself) is the sender and the header
    can be believed. Without it, or when the header is absent or malformed, fall back to X-Forwarded-For: the right-most entries were added by trusted proxies and
    the entry `hops` places from the right is the viewer as the outermost trusted proxy saw them. The X-Forwarded-For layout (API Gateway appending CloudFront's
    address) is an ASSUMPTION that has not been observed on AWS, which is why the viewer-address header is preferred."""
    if hops <= 0:
        return source_ip
    if verified:
        viewer = _viewer_address(headers.get("cloudfront-viewer-address"))
        if viewer:
            return viewer
    parts = [p.strip() for p in headers.get("x-forwarded-for", "").split(",") if p.strip()]
    # API Gateway appends the address of its caller (CloudFront), so the viewer is `hops` entries from the right
    if len(parts) > hops:
        candidate = parts[-(hops + 1)]
        if _IP.match(candidate):
            return candidate
    return source_ip


def _response(status, body, headers=None, cookies=None, cid=""):
    out = {"statusCode": status, "headers": {"Content-Type": "application/json; charset=utf-8", **SECURITY_HEADERS, **(headers or {})}, "body": body if isinstance(body, str) else json.dumps(body)}
    if cid:
        out["headers"]["X-Correlation-Id"] = cid
    if cookies:
        out["cookies"] = cookies
    return out


def _parse_raw(raw):
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    status = int(lines[0].split()[1])
    msg = http.client.parse_headers(io.BytesIO(b"\r\n".join(lines[1:]) + b"\r\n\r\n"))
    return status, msg, body


def invoke_web(rt, event):
    """Run one API Gateway event through the application's own handler. Returns an API Gateway response dict."""
    started = time.perf_counter()
    http_ctx = (event.get("requestContext") or {}).get("http") or {}
    method, path = str(http_ctx.get("method", "GET")).upper(), event.get("rawPath") or http_ctx.get("path") or "/"
    headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
    cid = obs.set_correlation_id(headers.get("x-correlation-id"), (event.get("requestContext") or {}).get("requestId"))
    route = obs.route_template(method, path)
    status = 500
    try:
        if rt.origin_secret and not hmac.compare_digest(headers.get("x-origin-verify", "").encode(), rt.origin_secret.encode()):
            status = 403
            return _response(403, {"error": "Forbidden", "reason": "origin"}, cid=cid)
        if not (path == "/api" or path.startswith("/api/")):
            status = 404
            return _response(404, {"error": "Not found", "reason": "not_found"}, cid=cid)
        if method not in ("GET", "POST"):
            status = 405
            return _response(405, {"error": "Method not allowed", "reason": "method"}, {"Allow": "GET, POST"}, cid=cid)
        body = event.get("body") or ""
        raw = base64.b64decode(body) if event.get("isBase64Encoded") else body.encode("utf-8")
        if len(raw) > MAX_BODY:
            status = 413
            return _response(413, {"error": "Request too large", "reason": "too_large"}, cid=cid)
        msg = http.client.HTTPMessage()
        for k, v in headers.items():
            if k not in ("cookie", "content-length", "x-origin-verify"):
                msg[k] = v
        cookies = event.get("cookies") or ([headers["cookie"]] if headers.get("cookie") else [])
        jar = "; ".join(cookies)
        auth_h = headers.get("authorization", "")
        if "wl_session=" not in jar and auth_h[:7].lower() == "bearer " and len(auth_h) < 4200:
            jar = (jar + "; " if jar else "") + "wl_session=" + auth_h[7:].strip()
        if jar:
            msg["Cookie"] = jar
        msg["Content-Length"] = str(len(raw))
        ip = client_ip(headers, str(http_ctx.get("sourceIp", "0.0.0.0")), rt.config.trusted_proxy_hops, verified=bool(rt.origin_secret))
        query = event.get("rawQueryString") or ""
        h = rt.app.Web.__new__(rt.app.Web)
        h.rfile, h.wfile, h.headers = io.BytesIO(raw), io.BytesIO(), msg
        h.path = path + (("?" + query) if query else "")
        h.command, h.client_address, h.request_version, h.requestline = method, (ip, 0), "HTTP/1.1", f"{method} {path} HTTP/1.1"
        h.server, h.close_connection = None, True
        h.handle_request()
        code, resp, payload = _parse_raw(h.wfile.getvalue())
        out_headers, out_cookies = {}, []
        for k, v in resp.items():
            if k.lower() == "set-cookie":
                out_cookies.append(v)
            elif k.lower() not in SKIP_HEADERS:
                out_headers[k] = v
        out_headers.update({k: v for k, v in SECURITY_HEADERS.items() if k not in out_headers})
        out_headers["X-Correlation-Id"] = cid
        status = code
        try:
            text, b64 = payload.decode("utf-8"), False
        except UnicodeDecodeError:
            text, b64 = base64.b64encode(payload).decode("ascii"), True
        out = {"statusCode": code, "headers": out_headers, "body": text}
        if b64:
            out["isBase64Encoded"] = True
        if out_cookies:
            out["cookies"] = out_cookies
        return out
    except Exception as exc:                 # the application's own handler maps its errors; this is the last net
        rt.log.error("request_failed", route=route, error=type(exc).__name__)
        status = 500
        return _response(500, {"error": "Something went wrong. Try again.", "reason": "server_error"}, cid=cid)
    finally:
        ms = round((time.perf_counter() - started) * 1000, 1)
        rt.log.info("request", route=route, status=status, ms=ms)
        # Metrics carry NO dimensions on purpose: every distinct (metric, dimension value) pair is a separate paid custom metric, and a per-route dimension would
        # multiply them by the number of routes. The route is in the log line, which Logs Insights can group by at no per-metric cost.
        obs.put_metric("Requests", 1)
        obs.put_metric("LatencyMs", ms, "Milliseconds")
        if status >= 500:
            obs.put_metric("ServerErrors", 1)
        elif status >= 400:
            obs.put_metric("ClientErrors", 1)
            if status in (401, 403) and path.startswith("/api/auth/"):
                obs.put_metric("AuthFailures", 1)


def api_handler(event, context=None):
    return invoke_web(runtime(), event)


# ======================================================================================================================================
# Events, schedule, jobs
# ======================================================================================================================================
def events_handler(event, context=None):
    from aws import events
    rt = runtime()
    out = events.sqs_handler(rt.consumer)(event, context)
    total, failed = len(event.get("Records", [])), len(out["batchItemFailures"])
    obs.put_metric("EventsProcessed", total - failed)
    obs.put_metric("EventsFailed", failed)
    return out


def run_schedule(rt, task):
    """One scheduled task. Every task is safe to run twice and safe to run concurrently with itself."""
    from aws import events
    out = {"task": task}
    if task == "reconcile":
        out["reconcile"] = events.BoardEventReconciler(rt.board, rt.outbox, rt.table).run()
        task = "relay"
    if task == "relay":
        if rt.bus is None:
            out["relay"] = {"skipped": "no event bus configured", "pending": rt.outbox.depth()}
        else:
            out["relay"] = events.Relay(rt.outbox, rt.bus).run()
        obs.put_metric("OutboxPending", out["relay"].get("pending", 0))
    elif task == "maintenance":
        out["sweep"] = len(rt.demand.sweep())
        out["purge"] = rt.demand.purge()
        out["board_gc"] = rt.board.collect_garbage()
        out["cognito_sync"] = rt.auth.reconcile()
        out["audit"] = audit_health(rt)
    elif task == "health":
        out["health"] = health_metrics(rt)
    elif task == "dispatch":
        out["opportunities"] = len(rt.handlers.recommend({"type": "schedule", "id": "schedule", "subject": "schedule", "correlation_id": obs.correlation_id()}).get("opportunities", []))
    else:
        raise ValueError("unknown task")
    rt.log.info("scheduled_task", **{k: v for k, v in out.items() if k == "task"})
    return out


def audit_health(rt):
    """Verify the hash chain of every audit stream and publish AuditChainBroken (the number of broken streams). This makes tampering DETECTED within the hour; it does not
    prevent it (an administrator of the table can still rewrite history, see docs/aws-security.md). Only stream names and the first bad position are reported."""
    streams = {"auth": rt.accounts.log, "approvals": rt.approvals.log, "notifications": rt.notifier.log}
    broken, counted = {}, {}
    for name, log in streams.items():
        ok, n = log.verify()
        counted[name] = n if ok else 0
        if not ok:
            broken[name] = n
    obs.put_metric("AuditChainBroken", len(broken))
    if broken:
        rt.log.error("audit_chain_broken", streams=sorted(broken), first_bad_position=broken)
    return {"streams": len(streams), "entries": counted, "broken": broken}


def health_metrics(rt):
    """Publish the gauges the alarms watch. Failure counters are cumulative in the audit log, so the DIFFERENCE since the last run is what is emitted."""
    state = rt.table.get("METRICSTATE#health", "S") or {}
    now = {"automation_error": rt.approvals.log.count_of("automation_error"), "dispatch_error": rt.approvals.log.count_of("dispatch_error")}
    delta = {k: max(0, now[k] - int(state.get(k, now[k]))) for k in now}       # the first run only records the baseline
    rt.table.put({"pk": "METRICSTATE#health", "sk": "S", **now})
    obs.put_metric("ApprovalFailures", delta["automation_error"])
    obs.put_metric("DispatchFailures", delta["dispatch_error"])
    obs.put_metric("OutboxPending", rt.outbox.depth())
    return {**delta, "outbox_pending": rt.outbox.depth()}


def scheduled_handler(event, context=None):
    return run_schedule(runtime(), (event or {}).get("task", ""))


def worker_handler(event, context=None):
    from aws import execution
    rt = runtime()
    worker = execution.Worker(rt.table, {})
    failures = []
    for rec in event.get("Records", []):
        try:
            worker.handle(json.loads(rec["body"])["job"])
        except Exception:
            failures.append({"itemIdentifier": rec["messageId"]})
    return {"batchItemFailures": failures}
