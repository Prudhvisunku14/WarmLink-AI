"""WarmLink AI local server: SQLite, DynamoDB Local or signed private Lambda relay. No public listener."""

import argparse
import hmac
import json
import os
import sys
import threading
import time
import types
import webbrowser
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "app"))
from urllib.parse import parse_qs

def load_env_file(path, environ=None):
    """Optional local settings. Reads `KEY=VALUE` lines from a `.env` file (never committed; see `.env.example`) and sets ONLY names that start with
    WARMLINK_ and that are not already set, so a value typed in the shell always wins. No quoting rules, no expansion, no code. Returns the names set."""
    import os
    environ = os.environ if environ is None else environ
    path = Path(path)
    if not path.is_file():
        return []
    set_now = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key.startswith("WARMLINK_") and key.replace("_", "").isalnum() and value and key not in environ:
            environ[key] = value
            set_now.append(key)
    return set_now


load_env_file(BASE / ".env")


from cities import CITIES, DEFAULT_CITY
from feeds import IST
from access import ENDPOINTS, Forbidden, check_volunteer_code, key_of, link_record, officer_directory, role_allowed
import analytics as an
import ai_provider
import automation as auto_mod
import contact as contact_mod
import demand as dm
import demo as demo_mod
import geo
import route_api
import route_provider
from approvals import ApprovalStore, Refused
from storage_errors import StorageUnavailable as _StorageUnavailable
from auth import (AVAILABILITY, ORG_TYPES, VEHICLES, AuthError, LocalAuthProvider, _area, _choice)
from service import (DynamoStore, SQLiteStore, analysis_view, execute, import_commit, import_preview, public_view,
                     secure_board, secure_execute, sync)

REFRESH_CHECK_SECONDS = 300  # each source still honours its own 1 h / 6 h cadence
WEB = (BASE / "web").resolve()
MIME = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}


def static_file(path):
    """Map a URL path to a file inside web/ only. No traversal, no other types."""
    rel = "index.html" if path in ("", "/") else path.lstrip("/")
    if "\\" in rel or ".." in rel.split("/") or rel.startswith("."):
        return None
    target = (WEB / rel).resolve()
    if WEB not in target.parents or target.suffix not in MIME or not target.is_file():
        return None
    return target, MIME[target.suffix]


def check_sources():
    """Fetch both public sources live, validate them and print a summary. Stores nothing."""
    from feeds import IST, fetch, freshness, parse
    from monitoring import analyse

    now = datetime.now(IST)
    ok = True
    for key in ("shelter", "weather"):
        t0 = time.perf_counter()
        try:
            value = parse(key, fetch(key, now), now)
        except Exception as exc:
            ok = False
            print(f"[FAIL] {key}: {type(exc).__name__} {str(exc)[:160]}")
            continue
        took = time.perf_counter() - t0
        fresh = freshness(key, {"fetched": now.isoformat(), "value": value}, now)
        if key == "shelter":
            a = analyse(value)
            c = a["counts"]
            print(f"[ OK ] DUSIB report in {took:.1f}s: {c['shelters']} shelters, nights {value['nights'][0]} to "
                  f"{value['nights'][-1]}, latest night {value['latest_night']} ({fresh['label']})")
            print(f"       {c['reported']} reported the latest night, {c['missing']} missing it, "
                  f"{c['no_reports']} with no report in the window")
            for chk in value["checks"]:
                mark = "ok" if chk["ok"] else ("n/a" if chk["ok"] is None else "MISMATCH")
                print(f"       check {chk['name']}: {mark} - {chk['detail']}")
            print(f"       follow-up: {c['tier1']} contact first, {c['tier2']} follow up, "
                  f"{c['tier3']} recent missing reports")
        else:
            n = value["night"]
            cur = value["current"]
            print(f"[ OK ] Open-Meteo in {took:.1f}s: grid {value['grid']['lat']}, {value['grid']['lon']} ({fresh['label']})")
            if cur:
                print(f"       now {cur['time']}: {cur['temperature_c']} C, feels like {cur['apparent_c']} C")
            print(f"       night {n['start']} to {n['end']}: low {n['min_temperature_c']} C, "
                  f"apparent low {n['min_apparent_c']} C at {n['min_apparent_time'][11:]}")
    return 0 if ok else 1


COOKIE = "wl_session"
# Only the tile host a browser is asked to contact is added to the content-security policy, and only when that map background is chosen.
TILE_ORIGIN = {"osm": " https://tile.openstreetmap.org", "none": ""}
AUTH_BODY = 4096
COMMAND_BODY = 2048
IMPORT_BODY = 96 * 1024
PUBLIC_BODY = 6 * 1024
PROFILE_KEYS = {
    "supplier": {"collection_area", "collection_window", "org_type"},
    "volunteer": {"service_area", "vehicle_type", "capacity", "availability"},
    "duty_officer": set(),
}


def approvals_path(args):
    """Where the automated-approval records live. The default is next to the accounts file, so a run that is given its own
    --auth-db or --db (a test, a rehearsal) keeps its approval records there too, and never touches the project folder's own file."""
    if args.approvals_db:
        return Path(args.approvals_db)
    for given in (args.auth_db, args.demand_db, args.db):
        if given:
            return Path(given).with_name("approvals.sqlite")
    return BASE / "approvals.sqlite"


def make_parser():
    parser = argparse.ArgumentParser()
    dest = parser.add_mutually_exclusive_group()
    dest.add_argument("--ddb", help="Example http://127.0.0.1:8000 (local only)")
    dest.add_argument("--cloud", help="Private Lambda function name (Duty Officer access only until Phase 5.5B)")
    dest.add_argument("--db", help="SQLite file (default live-counts.sqlite in this folder)")
    parser.add_argument("--auth-db", help="SQLite file for accounts and sessions (default auth.sqlite in this folder)")
    parser.add_argument("--demand-db", help="SQLite file for incoming requests and citizen reports (default demand.sqlite in this folder)")
    parser.add_argument("--approvals-db", help="SQLite file for automated-approval records (default approvals.sqlite in this folder)")
    parser.add_argument("--demo", action="store_true",
                        help="Demonstration mode: real public data plus SIMULATED relief operations, in separate storage under demo/ "
                             "(cannot be combined with --db, --auth-db, --demand-db, --ddb or --cloud)")
    parser.add_argument("--aws-board", action="store_true",
                        help="With --demo: keep the SIMULATED relief board in Amazon DynamoDB (or DynamoDB Local when WARMLINK_DDB_ENDPOINT is set). "
                             "Needs WARMLINK_AWS_ENABLE=yes. Everything else stays local.")
    parser.add_argument("--demo-dir", help="Folder for demonstration storage (default demo/ in this folder). Only used with --demo")
    parser.add_argument("--offline", action="store_true", help="With --demo: use the recorded DUSIB and weather fixture instead of fetching public data")
    parser.add_argument("--reseed", action="store_true", help="With --demo: rebuild the simulated operations now, then start")
    parser.add_argument("--map-tiles", choices=("osm", "none"), default="osm",
                        help="Map background: osm = OpenStreetMap standard tiles loaded by your browser (default), none = no external requests, markers on a plain background")
    parser.add_argument("--secure-cookies", action="store_true", help="Mark the session cookie Secure (use behind HTTPS)")
    parser.add_argument(
        "--no-feeds",
        action="store_true",
        help="Do not refresh the public DUSIB and Open-Meteo context",
    )
    parser.add_argument(
        "--check-sources",
        action="store_true",
        help="Fetch and validate both public sources once, print a summary and exit",
    )
    parser.add_argument("--port", default=8080, type=int)
    parser.add_argument("--open", action="store_true")
    return parser


class LocalServer(ThreadingHTTPServer):
    # A page load opens dozens of connections at once. The default backlog of 5 lets Windows refuse some of them while a
    # background route calculation is holding the interpreter, which showed up as a blank page on the first load.
    request_queue_size = 128


def main():
    parser = make_parser()
    args = parser.parse_args()
    route_provider.enable_road_graph(True, lambda m: print(m, flush=True))  # before the demo world is built, so every part agrees
    if args.check_sources:
        sys.exit(check_sources())
    app = build(args, parser)
    server = LocalServer(("127.0.0.1", args.port), app.Web)
    print(f"WarmLink AI  {app.url}   /   Ctrl+C to stop", flush=True)
    if app.demo_on:
        print(demo_mod.BANNER, flush=True)
        print(f"  Simulated data lives in {app.stores.env.root} (the live databases are not opened).", flush=True)
    print(f"  Map background: {'OpenStreetMap tiles, requested by your browser' if args.map_tiles == 'osm' else 'none (no external requests)'}", flush=True)
    if args.open:
        webbrowser.open(app.url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


def build(args, parser=None, inject=None):
    """Assemble the application: stores, rules, and the request handler class `Web`. Returns a namespace (Web, url, demo_on, stores, store, auth, demand, automation, routes).

    `inject` is for the AWS Lambda adapter (app/aws/lambda_handler.py) and is None for every local run, which behaves exactly as before. It supplies already-built
    stores (`store`, `auth`, `demand`, `approvals`), optionally `provider`, `contact`, `advisory`, `hosts` (the Host header values to accept; None accepts any, because
    API Gateway has already routed the request) and `origins` (the Origin values a state-changing request may carry), and `cookie_name`. With it no thread is started."""
    parser = parser or make_parser()
    if args.demo and (args.db or args.auth_db or args.demand_db or args.approvals_db or args.ddb or args.cloud):
        parser.error("--demo uses its own storage under the demo folder and cannot be combined with --db, --auth-db, --demand-db, --approvals-db, --ddb or --cloud")
    if (args.demo_dir or args.offline or args.reseed or getattr(args, "aws_board", False)) and not args.demo:
        parser.error("--demo-dir, --offline, --reseed and --aws-board are only for --demo")
    demo_on, stores, cookie_name = bool(args.demo), None, (inject or {}).get("cookie_name", "wl_session")
    if inject:
        demo_on, auth, store = False, inject["auth"], inject["store"]
    elif demo_on:
        try:
            env = demo_mod.prepare(Path(args.demo_dir) if args.demo_dir else BASE / "demo")
        except demo_mod.IsolationError as exc:
            parser.error(str(exc))
        stores = demo_mod.Stores(env)
        cookie_name = demo_mod.COOKIE
        args.no_feeds = args.no_feeds or args.offline
        if args.reseed or not env.seeded() or not stores.demand.meta_get("demo_world"):
            print("Building the demonstration data (about 10 seconds)…", flush=True)
            built = demo_mod.build(stores, offline=args.offline, log=lambda m: print("  " + m, flush=True))
            written = demo_mod.write_credentials(env, built["credentials"])
            if written:
                print(f"Demonstration sign-in details were written once to {written} (local, never committed).", flush=True)
        if getattr(args, "aws_board", False):  # the simulated board moves to DynamoDB; accounts, reports and approvals of the demonstration stay in demo/
            from aws import config as aws_config
            from aws import demo_board
            try:
                demo_board.attach(stores, os.environ, reseed=args.reseed, log=lambda m: print(m, flush=True))
            except (aws_config.ConfigError, _StorageUnavailable) as exc:
                parser.error(f"--aws-board: {exc}")
        auth, store = stores.auth, stores.store
    else:
        try:
            demo_mod.guard_live(args.db, args.auth_db, args.demand_db, args.approvals_db)
        except demo_mod.IsolationError as exc:
            parser.error(str(exc))
        auth = LocalAuthProvider(Path(args.auth_db) if args.auth_db else BASE / "auth.sqlite")
        store = None
    routes = None  # Phase 5B routing and matching; created once the board and demand stores exist
    gate = (lambda cmd, identity=None: routes.gate(cmd, identity) if routes else {"ok": True, "refusal": None, "reason": None, "manual": None, "stamp": None})
    if demo_on:
        dispatch = lambda ident, req: secure_execute(store, auth, ident, req, gate)
        public = lambda city: public_view(store, city=city)
        update = lambda: sync(store)
        analysis = lambda: analysis_view(store)
        importer_api = None  # simulated data is never imported
    elif args.cloud:
        import boto3

        client = boto3.client("lambda")

        def remote(event):
            response = client.invoke(
                FunctionName=args.cloud, Payload=json.dumps(event).encode()
            )
            if "FunctionError" in response:
                raise RuntimeError("Lambda error. See CloudWatch.")
            return json.load(response["Payload"])

        dispatch = lambda ident, req: remote({"command": req})
        public = lambda city: remote({"public": True, "city": city})
        update = lambda: remote({"scheduled": True})
        analysis = lambda: remote({"analysis": True})
        importer_api = None  # import is local-coordinator only
    else:
        store = inject["store"] if inject else (
            DynamoStore("WarmLinkLive", args.ddb)
            if args.ddb
            else SQLiteStore(Path(args.db) if args.db else BASE / "live-counts.sqlite")
        )
        dispatch = lambda ident, req: secure_execute(store, auth, ident, req, gate)
        public = lambda city: public_view(store, city=city)
        update = lambda: sync(store)
        analysis = lambda: analysis_view(store)
        importer_api = {"preview": lambda body: import_preview(store, body), "commit": lambda body: import_commit(store, body)}

    demand = None
    if inject:
        demand = inject["demand"]       # purging is a scheduled job in the AWS deployment, not something every cold start does
    elif demo_on:
        demand = stores.demand
        demand.purge()
    elif store is not None:  # incoming requests need the local store; the cloud relay has no demand storage yet
        demand = dm.DemandStore(Path(args.demand_db) if args.demand_db else BASE / "demand.sqlite")
        demand.purge()
    if demand is not None:
        provider = (inject or {}).get("provider") or route_provider.choose(demo_on)
        print("Routing: " + route_provider.KIND_LABEL[provider.kind] + " (" + provider.name + ")", flush=True)
        routes = route_api.Routes(store, demand, auth, demo_on, roster=(lambda: demo_mod.roster_profile(demand)) if demo_on else None,
                                  provider=provider)
    if routes is not None and provider.expensive and not inject:
        threading.Thread(target=routes.warm, name="route-warmup", daemon=True).start()
    automation = None  # Phase 5B.2: automated approval, verification and dispatch intelligence (needs the local store)
    if demand is not None:
        approvals = inject["approvals"] if inject else stores.approvals if demo_on else ApprovalStore(approvals_path(args))
        automation = auto_mod.Automation(store, auth, demand, approvals, routes, demo=demo_on,
                                         contact=inject.get("contact") if inject and inject.get("contact") else contact_mod.choose(demo_on, os.environ),
                                         advisory=inject.get("advisory") if inject and inject.get("advisory") else ai_provider.choose(os.environ),
                                         background=not inject)
        print("Automation: " + ("switched off (WARMLINK_AUTOMATION=off)" if automation.settings().get("master_off") else
              f"approval rules on; dispatch {automation.settings()['dispatch']}; contact verification: {automation.contact.label}"), flush=True)
    work = threading.Lock()  # one demonstration scenario, reset or recalculation at a time
    url = f"http://127.0.0.1:{args.port}"
    if not args.no_feeds:
        print("Starting public context checks…", flush=True)

        def refresh_loop():
            while True:
                try:
                    print(update(), flush=True)
                except Exception as e:
                    print("Public refresh failed", type(e).__name__, flush=True)
                time.sleep(REFRESH_CHECK_SECONDS)

        threading.Thread(target=refresh_loop, daemon=True).start()

    geocoders = geo.default_providers()

    allowed_hosts = (inject or {}).get("hosts", (f"127.0.0.1:{args.port}", f"localhost:{args.port}"))
    allowed_origins = (inject or {}).get("origins") or (url, f"http://localhost:{args.port}")

    def live_profile(kind, key):
        owner = auth.owner_of(kind, key)
        ident = auth.get(owner) if owner else None
        return dict(ident.profile) if ident else None

    class Web(BaseHTTPRequestHandler):
        def serve(self, data, mime="application/json", code=200, headers=()):
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                f"default-src 'self'; img-src 'self' data:{TILE_ORIGIN[args.map_tiles]}; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'",
            )
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def reply(self, obj, code=200, headers=()):
            self.serve(json.dumps(obj).encode(), code=code, headers=headers)

        def fail(self, code, message, reason, headers=()):
            self.reply({"error": message, "reason": reason}, code, headers)

        # ------------------------------------------------------------ helpers
        def same_origin(self):
            return (self.headers.get("Origin") in allowed_origins
                    and self.headers.get_content_type() == "application/json")

        def read_json(self, limit):
            try:
                size = int(self.headers["Content-Length"])
                if not 1 <= size <= limit:
                    raise ValueError
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError
                return body
            except (ValueError, TypeError, KeyError):
                return None

        def token(self):
            raw = self.headers.get("Cookie")
            if not raw:
                return None
            try:
                jar = SimpleCookie()
                jar.load(raw)
                return jar[cookie_name].value if cookie_name in jar else None
            except Exception:
                return None

        def cookie(self, value, max_age=None):
            parts = [f"{cookie_name}={value}", "HttpOnly", "SameSite=Strict", "Path=/"]
            if max_age is not None:
                parts.append(f"Max-Age={max_age}")
            if args.secure_cookies:
                parts.append("Secure")
            return ("Set-Cookie", "; ".join(parts))

        def client(self):
            return self.client_address[0]

        def auth_error(self, exc):
            headers = [("Retry-After", str(exc.retry_after))] if exc.retry_after else []
            self.fail(exc.status, str(exc), exc.reason, headers)

        # ------------------------------------------------------------ routing
        def handle_request(self):
            if allowed_hosts is not None and self.headers.get("Host") not in allowed_hosts:
                return self.send_error(403)
            path, _, query = self.path.partition("?")
            is_api = path == "/api" or path.startswith("/api/")
            if self.command == "GET" and not is_api:
                asset = static_file(path)
                if not asset:
                    return self.send_error(404)
                return self.serve(asset[0].read_bytes(), asset[1])
            try:
                if self.command == "GET" and path == "/api/public":
                    return self.public_api(query)
                if path in ("/api/auth/login", "/api/auth/register", "/api/auth/verify-contact"):
                    return self.pre_auth(path)
                if path.startswith("/api/public/"):
                    return self.public_post(path)
                return self.protected(path, query)
            except (BrokenPipeError, ConnectionResetError):
                return
            except AuthError as exc:
                return self.auth_error(exc)
            except Refused as exc:
                return self.fail(exc.status, str(exc), exc.reason, [("Retry-After", str(exc.retry_after))] if exc.retry_after else [])
            except Forbidden as exc:
                return self.fail(403, str(exc), exc.reason)
            except _StorageUnavailable as exc:   # AWS failed: say so plainly. Nothing was reported as saved.
                print("AWS storage unavailable:", exc.reason, exc.detail, flush=True)
                return self.fail(503, str(exc), exc.reason)
            except dm.Invalid as exc:
                return self.reply({"error": str(exc), "reason": "invalid", "fields": exc.fields}, 422)
            except Exception as e:
                print("Backend error", type(e).__name__, flush=True)
                self.send_error(502)

        def public_api(self, query):
            city = parse_qs(query).get("city", [DEFAULT_CITY])[0]
            if city not in CITIES:
                return self.reply({"error": "Unsupported city"}, 400)
            out = public(city)
            if isinstance(out, dict):
                out = {**out, "mode": {"demo": demo_on, "banner": demo_mod.BANNER if demo_on else ""},
                       "map": {"tiles": args.map_tiles, "provider": "osm" if args.map_tiles == "osm" else "none"}}
            return self.reply(out)

        def public_post(self, path):
            """Public, sessionless submissions. Same-origin JSON only, small bodies, per-address rate limits,
            generic errors. Nothing here reads or returns a session, an account or the operational board."""
            if self.command != "POST":
                return self.send_error(405)
            if not self.same_origin():
                return self.send_error(403)
            if demand is None:
                return self.fail(501, "Submissions are not available through the cloud relay yet.", "unsupported")
            body = self.read_json(PUBLIC_BODY)
            if body is None:
                return self.send_error(400)
            ip = self.client()
            name = path[len("/api/public/"):]
            if name == "request":
                out = dm.submit_request(demand, store, body, ip)
                if automation:
                    automation.after_request(out["reference"], out["created"])
                return self.reply(out, 201)
            if name == "report":
                out = dm.submit_report(demand, body, ip)
                if automation and out["created"]:
                    import secrets
                    tok = secrets.token_urlsafe(18)
                    if automation.after_report(out["reference"], tok) is not None or automation.ap.report_track_status(out["reference"]):
                        out["tracking_token"] = tok
                        out["track_note"] = "Keep this reference and tracking code to see the status of your report. It is not a request for blankets."
                return self.reply(out, 201)
            if name == "track":
                ref = body.get("reference")
                if automation and isinstance(ref, str) and ref.startswith("CR-"):
                    return self.reply(automation.track_report(ref, body.get("token"), ip))
                if automation:
                    return self.reply(automation.track_request(ref, body.get("token"), ip))
                return self.reply(dm.track(demand, store, ref, body.get("token"), ip))
            if name == "dispute" and automation:
                return self.reply(automation.shelter_dispute(body.get("reference"), body.get("token"), body.get("delivery"), body.get("reason"), ip), 201)
            if name == "invite":
                _, info = dm.invite_info(demand, body.get("token"), ip, store)
                return self.reply(info)
            if name == "invite/submit":
                out = dm.invite_submit(demand, store, body, ip)
                if automation and out.get("created"):
                    verdict = automation.after_request(out["reference"], True)
                    out["automatic"] = bool(verdict and verdict["decision"] == "auto_approved")
                return self.reply(out, 201)
            return self.send_error(404)

        def demand_api(self, endpoint, ident, query):
            if demand is None:
                return self.fail(501, "Demand tools are not available through the cloud relay yet.", "unsupported")
            q = {k: v[0] for k, v in parse_qs(query).items()}
            if endpoint == "GET /api/demand/summary":
                out = dm.summary(demand, store)
                if automation:
                    out["notifications"] = automation.extend_notifications(out["notifications"])
                return self.reply(out)
            if endpoint == "GET /api/demand/requests":
                return self.reply(dm.list_requests(demand, q, store))
            if endpoint == "GET /api/demand/request":
                return self.reply(dm.request_detail(demand, store, q.get("ref", "")))
            if endpoint == "GET /api/demand/reports":
                return self.reply(dm.list_reports(demand, q))
            if endpoint == "GET /api/demand/priority":
                return self.reply(dm.priority(demand, store))
            if endpoint == "GET /api/demand/map":
                return self.reply(dm.demand_map(demand, store))
            body = self.read_json(AUTH_BODY)
            if body is None:
                return self.send_error(400)
            if endpoint == "POST /api/demand/act":
                return self.reply(dm.act(demand, store, str(body.get("op")), body, ident))
            if endpoint == "POST /api/demand/contact":
                fn = dm.report_contact if str(body.get("ref", "")).startswith("CR-") else dm.contact_for
                return self.reply(fn(demand, body.get("ref"), ident))
            if endpoint == "POST /api/demand/report":
                return self.reply(dm.act_report(demand, str(body.get("op")), body, ident))
            if endpoint == "POST /api/demand/invite":
                return self.reply(dm.make_invite(demand, store, body, ident), 201)
            if endpoint == "POST /api/demand/invite/revoke":
                return self.reply(dm.revoke_invite(demand, body, ident))
            if endpoint == "POST /api/demand/coords":
                return self.reply(dm.set_coordinates(demand, store, body, ident))
            if endpoint == "POST /api/demand/coords/remove":
                return self.reply(dm.remove_coordinates(demand, body, ident))
            return self.send_error(404)

        def geo_api(self, endpoint, ident, query):
            """Locations. The officer map and location tools are Duty Officer only; suppliers and volunteers can only read and
            set their OWN location, after an explicit confirmation. Nothing here ever returns a citizen-report location."""
            if demand is None:
                return self.fail(501, "Maps are not available through the cloud relay yet.", "unsupported")
            if endpoint == "GET /api/geo/map":
                prof = demo_mod.roster_profile(demand) if demo_on else live_profile
                t0 = time.perf_counter()
                out = geo.ops_map(demand, store, prof, demo_on)
                out["seconds"] = round(time.perf_counter() - t0, 3)
                out["mode"] = {"demo": demo_on, "banner": demo_mod.BANNER if demo_on else ""}
                out["tiles"] = {**out["tiles"]}
                out["tile_provider"] = args.map_tiles
                return self.reply(out)
            now = datetime.now(IST) if not demo_on else demo_mod.plan.current()
            if endpoint == "GET /api/geo/mylocation":
                if ident.role == "supplier":
                    hubs = {k: store.get()["hubs"].get(k, {}).get("name", k) for k in auth.owned("hub", ident.id)}
                    locs, coords = demand.locations(), demand.coords()
                    rows = []
                    for k, name in sorted(hubs.items()):
                        c = coords.get("hub:" + k)
                        l = {"lat": c["lat"], "lon": c["lon"], "state": "verified", "extra": {}} if c else locs.get("hub:" + k)
                        rows.append({"hub": k, "name": name, "location": None if not l else {"lat": l["lat"], "lon": l["lon"], "state": l["state"],
                                                                                           "label": geo.STATE_LABEL.get(l["state"], l["state"]), "area": l.get("extra", {}).get("area", ""), "pin": l.get("extra", {}).get("pin", "")}})
                    return self.reply({"role": "supplier", "hubs": rows})
                loc = geo.own_location(demand, "volunteer:" + key_of(ident.code), now)
                return self.reply({"role": "volunteer", "location": None if not loc else {"lat": loc["lat"], "lon": loc["lon"], "until": loc["extra"].get("until"), "max_km": loc["extra"].get("max_km"),
                                                                                           "area": loc["extra"].get("area", ""), "expired": bool(loc.get("expired")), "state": loc["state"]}})
            body = self.read_json(AUTH_BODY)
            if body is None:
                return self.send_error(400)
            if endpoint == "POST /api/geo/mylocation":
                if ident.role == "supplier":
                    owned = auth.owned("hub", ident.id)
                    key = key_of(body.get("hub") or "")
                    if not key and len(owned) == 1:
                        key = next(iter(owned))
                    if key not in owned:
                        auth.audit(ident.id, "location_denied", key[:40], ident.role)
                        raise Forbidden("You can only set the location of your own collection point.", "ownership")
                    name = store.get()["hubs"].get(key, {}).get("name", key)
                    return self.reply(geo.set_supplier_location(demand, key, name, body, ident))
                return self.reply(geo.set_volunteer_location(demand, ident.code, body, ident, now))
            if endpoint == "POST /api/geo/verify":
                return self.reply(geo.verify_location(demand, str(body.get("key") or ""), body, ident))
            if endpoint == "POST /api/geo/locate":
                key = str(body.get("key") or "")
                if not (key.startswith("shelter:") or key.startswith("hub:")):
                    raise AuthError("Choose a shelter or a collection point.", 400, "key")
                lat, lon = geo.check_point(body.get("lat"), body.get("lon"))
                state = body.get("state")
                if state not in ("candidate", "approximate"):
                    raise AuthError("A hand-placed position is a candidate or approximate, never verified until you verify it.", 400, "state")
                note = " ".join(str(body.get("note") or "").split())[:160]
                demand.loc_set(key, lat, lon, state, "officer_placed", "map", note or "Placed by a Duty Officer.", ident.code, {"address": " ".join(str(body.get("address") or "").split())[:120]})
                demand.event("coord:" + key, ident.code, "location_placed", {"state": state})
                return self.reply({"key": key, "state": state})
            if endpoint == "POST /api/geo/geocode":
                code = str(body.get("code") or "")
                row = dm.official_shelters(store).get(code)
                if not row:
                    raise AuthError("That shelter code is not in the DUSIB list.", 404, "not_found")
                res = geo.geocode_shelter(demand, code, row["name"], demo=demo_on, providers=geocoders, use_external=body.get("external") is True, force=body.get("force") is True)
                return self.reply({k: res.get(k) for k in ("key", "state", "lat", "lon", "ambiguous", "review", "reason", "providers", "candidates", "reused", "normalised", "original")})
            return self.send_error(404)

        def routes_api(self, endpoint, ident, query):
            """Route Intelligence, matching and the What-If Simulator. Read-only, except an officer's decision on a revised plan (audited; it never changes a reservation)."""
            if routes is None:
                return self.fail(501, "Route intelligence is not available through the cloud relay yet.", "unsupported")
            if endpoint == "GET /api/routes/intelligence":
                return self.reply(routes.intelligence(wait=1.0))
            if endpoint == "GET /api/routes/pickup":
                return self.reply(routes.pickup(parse_qs(query).get("id", [""])[0]))
            if endpoint == "GET /api/routes/criticality":
                return self.reply(routes.criticality(wait=1.0))
            if endpoint == "GET /api/routes/allocation":
                return self.reply(routes.allocation(wait=1.0))
            if endpoint == "GET /api/routes/backups":
                return self.reply(routes.backups(wait=1.0))
            if endpoint == "GET /api/routes/journeys":
                return self.reply(routes.journeys(wait=1.0))
            if endpoint == "GET /api/routes/reallocation":
                return self.reply(routes.reallocation(wait=1.0))
            if endpoint == "POST /api/routes/reallocation":  # the only handler here that writes: an officer's decision (audited); it never changes a reservation
                body = self.read_json(AUTH_BODY)
                if body is None:
                    return
                return self.reply(routes.reallocation_decision(ident, body))
            if endpoint == "GET /api/routes/traffic":
                return self.reply(routes.traffic())
            if endpoint == "POST /api/routes/traffic":  # Demo Mode only (refused in Live Mode): a simulated scenario, audited; it writes nothing to the board
                body = self.read_json(AUTH_BODY)
                if body is None:
                    return
                return self.reply(routes.set_traffic(ident, body))
            if endpoint == "GET /api/routes/compare":
                return self.reply(routes.compare())
            if endpoint == "GET /api/routes/options":
                return self.reply(routes.options())
            if endpoint == "GET /api/routes/mine":
                return self.reply(routes.mine(ident))
            if endpoint == "POST /api/routes/simulate":
                body = self.read_json(AUTH_BODY)
                if body is None:
                    return self.send_error(400)
                return self.reply(routes.simulate(body))
            return self.send_error(404)

        def automation_api(self, endpoint, ident, query):
            """Approval Automation (Duty Officer) and one-time-code delivery confirmation (supplier and volunteer). Every handler calls the
            same objects the rest of the server uses; ownership is checked inside them, from the session, never from the request body."""
            if automation is None:
                return self.fail(501, "Automation is not available through the cloud relay yet.", "unsupported")
            q = {k: v[0] for k, v in parse_qs(query).items()}
            A, V = automation, automation.verify
            if self.command == "GET":
                if endpoint == "GET /api/automation/summary":
                    return self.reply(A.summary())
                if endpoint == "GET /api/automation/evaluations":
                    return self.reply(A.listing(q))
                if endpoint == "GET /api/automation/evaluation":
                    return self.reply(A.detail(q.get("id", "")))
                if endpoint == "GET /api/automation/orgs":
                    return self.reply(A.orgs())
                if endpoint == "GET /api/automation/dispatch":
                    return self.reply(A.dispatch_view())
                if endpoint == "GET /api/automation/stock":
                    return self.reply(A.stock_overview())
                if endpoint == "GET /api/automation/audit":
                    return self.reply(A.history(100))
                if endpoint == "GET /api/automation/delivery":
                    return self.reply(V.overview())
                if endpoint == "GET /api/verify/mine":
                    return self.reply(V.volunteer_view(ident))
                if endpoint == "GET /api/verify/supplier":
                    return self.reply(V.supplier_view(ident))
                return self.send_error(404)
            body = self.read_json(AUTH_BODY)
            if body is None:
                return self.send_error(400)
            if endpoint == "POST /api/automation/decision":
                return self.reply(A.act(ident, str(body.get("id") or ""), str(body.get("action") or ""), body.get("reason"), body))
            if endpoint == "POST /api/automation/org":
                return self.reply(A.add_org(ident, body), 201)
            if endpoint == "POST /api/automation/org/revoke":
                A.ap.revoke_org(str(body.get("id") or ""), ident.code, body.get("reason"))
                return self.reply({"ok": True})
            if endpoint == "POST /api/automation/enrolment":
                return self.reply(A.issue_enrolment(ident, body), 201)
            if endpoint == "POST /api/automation/settings":
                return self.reply(A.set_settings(ident, body))
            if endpoint == "POST /api/automation/dispatch/run":
                return self.reply(A.run_dispatch("officer", ident.code))
            if endpoint == "POST /api/automation/dispatch/post":
                import dispatch as dispatch_mod
                return self.reply(dispatch_mod.post_recommended(A, ident, str(body.get("id") or "")))
            if endpoint == "POST /api/automation/stock/verify":
                return self.reply(A.verify_stock(ident, body))
            if endpoint == "POST /api/automation/dispute/resolve":
                return self.reply(V.resolve_dispute(ident.code, str(body.get("id") or ""), body.get("reason")))
            if endpoint == "POST /api/automation/otp/reissue":
                return self.reply(V.reissue(ident.code, str(body.get("unit") or ""), str(body.get("stage") or ""), body.get("reason")))
            if endpoint == "POST /api/automation/ai/explain":
                return self.reply(A.explain_alert(str(body.get("id") or "")))
            if endpoint == "POST /api/verify/collect":
                return self.reply(V.collect(ident, str(body.get("unit") or ""), body.get("qty")))
            if endpoint == "POST /api/verify/receipt":
                return self.reply(V.receipt(ident, str(body.get("delivery") or ""), body.get("code"), body.get("qty")))
            if endpoint == "POST /api/verify/failed":
                return self.reply(V.failed(ident, str(body.get("delivery") or ""), body.get("reason")))
            if endpoint == "POST /api/verify/handover":
                return self.reply(V.handover(ident, str(body.get("unit") or ""), body.get("code"), body.get("qty")))
            if endpoint == "POST /api/verify/return":
                return self.reply(V.returned(ident, str(body.get("delivery") or ""), body.get("code"), body.get("qty")))
            if endpoint == "POST /api/verify/dispute":
                return self.reply(A.dispute_by(ident, str(body.get("unit") or ""), body.get("reason")), 201)
            return self.send_error(404)

        def demo_api(self, endpoint, ident):
            """Demonstration controls. Exist only with --demo; answer 404 in live mode so the live application has no such surface."""
            if not demo_on:
                return self.send_error(404)
            if endpoint == "GET /api/demo/status":
                info = demand.meta_get("demo_info", {}) or {}
                w = demo_mod.world(demand)
                return self.reply({"banner": demo_mod.BANNER, "info": info, "counts": w.get("counts", {}), "built_for": w.get("built_for"), "seed": w.get("seed"),
                                   "scenarios": demo_mod.scenario_list(), "analysis": demand.meta_get("demo_analysis"), "metrics": demo_mod.metrics(stores),
                                   "assumptions": w.get("assumptions", {}), "locations": w.get("locations", {}),
                                   "showcase": demand.meta_get("demo_showcase", []) or [],
                                   "automation_scenarios": __import__("demo_automation").listing(), "automation_runs": automation.ap.meta_get("scenario_runs", []) if automation else []})
            if endpoint == "GET /api/demo/changes":
                return self.reply({"changes": demo_mod.changes(stores)})
            body = self.read_json(AUTH_BODY)
            if body is None:
                return self.send_error(400)
            if not work.acquire(blocking=False):
                return self.fail(409, "Another demonstration action is still running. Wait a moment and try again.", "busy")
            try:
                if endpoint == "POST /api/demo/scenario":
                    entry = demo_mod.apply_scenario(stores, str(body.get("scenario") or ""))
                    if entry.get("traffic"):  # scenarios U and Z ask the server to switch its simulated traffic: the officer's plan then really changes
                        try:
                            routes.set_traffic(ident, entry["traffic"])
                        except AuthError as exc:  # e.g. a closure with no road network: the scenario's own text already says nothing was re-routed
                            entry["traffic_note"] = str(exc)
                    return self.reply(entry)
                if endpoint == "POST /api/demo/reset":
                    if body.get("confirm") is not True:
                        raise AuthError("Confirm that you want to reset the simulated operations.", 400, "confirm")
                    if getattr(args, "aws_board", False):  # rebuilt locally in one go, then written to DynamoDB as one board revision
                        from aws import demo_board
                        built = demo_board.rebuild(stores, lambda: demo_mod.build(stores, offline=args.offline, accounts=False, log=lambda *_: None))
                    else:
                        built = demo_mod.build(stores, offline=args.offline, accounts=False, log=lambda *_: None)
                    routes.set_traffic(ident, {"scenario": "normal"})  # the rebuilt demonstration starts with no simulated traffic
                    return self.reply({"counts": built["world"]["counts"], "seconds": built["seconds"]})
                if endpoint == "POST /api/demo/recalculate":
                    return self.reply(demo_mod.recalculate(stores))
                if endpoint == "POST /api/demo/automation":  # Phase 5B.2: a SIMULATED approval, verification or dispatch scenario (Demo Mode only)
                    import demo_automation
                    return self.reply(demo_automation.apply(automation, stores, str(body.get("scenario") or "")))
            finally:
                work.release()
            return self.send_error(404)

        def pre_auth(self, path):
            if self.command != "POST":
                return self.send_error(405)
            if not self.same_origin():
                return self.send_error(403)
            body = self.read_json(AUTH_BODY)
            if body is None:
                return self.send_error(400)
            if path.endswith("login"):
                token, ident = auth.login(body.get("email"), body.get("password"), self.client())
                return self.reply({"account": ident.public(), "csrf": ident.csrf}, 200, [self.cookie(token)])
            if path.endswith("verify-contact"):
                if automation is None:
                    return self.fail(501, "Contact verification is not available here.", "unsupported")
                return self.reply(automation.verify_contact(body.get("email"), body.get("code"), self.client()))
            role = body.get("role")
            if role in ("supplier", "volunteer") and store is None:
                return self.fail(501, "Supplier and volunteer accounts are not available through the cloud relay yet.", "unsupported")
            if role == "volunteer":
                check_volunteer_code(store.get(), body.get("display_name") or "")
            initial = automation.initial_status(role) if automation else None
            made = auth.register(role, body, self.client(), body.get("invitation"), initial_status=initial)
            if role == "volunteer":
                auth.claim("volunteer", key_of(body["display_name"]), made["id"])
            msg = {"pending": "Application received. A Duty Officer must approve it before you can sign in.",
                   "active": "Account created. You can sign in now."}[made["status"]]
            out = {"status": made["status"], "message": msg}
            if automation and made["status"] == "pending" and role in ("supplier", "volunteer"):
                extra = (automation.after_supplier_registration(made["id"], body) if role == "supplier" else automation.after_volunteer_registration(made["id"]))
                if extra:
                    out = {"status": extra["status"], "message": extra["message"], **({"contact": extra["contact"]} if extra.get("contact") else {}),
                           **({"enrolment": extra["enrolment"]} if extra.get("enrolment") else {})}
            return self.reply(out, 201)

        def protected(self, path, query):
            ident = auth.identify(self.token())
            endpoint = f"{self.command} {path}"
            if endpoint not in ("GET /api", "POST /api") and not path.startswith(("/api/auth/", "/api/account/", "/api/officer/", "/api/import/", "/api/analysis", "/api/aws/", "/api/demand/", "/api/geo/", "/api/analytics", "/api/demo/", "/api/routes/", "/api/automation/", "/api/verify/")):
                return self.send_error(404)
            if ident is None:
                return self.fail(401, "Sign in required.", "unauthenticated")
            if self.command == "POST":
                if not self.same_origin():
                    return self.send_error(403)
                sent = self.headers.get("X-CSRF-Token") or ""
                if not hmac.compare_digest(sent.encode(), ident.csrf.encode()):
                    return self.fail(403, "Your session needs to be refreshed. Reload the page.", "csrf")
            if endpoint not in ENDPOINTS:
                return self.send_error(404 if self.command == "GET" else 405)
            if not role_allowed(ident, endpoint):
                auth.audit(ident.id, "endpoint_denied", endpoint[:60], ident.role)
                return self.fail(403, "Your account is not permitted to use this.", "role")
            if endpoint == "GET /api/auth/me":
                return self.reply({"account": ident.public(), "csrf": ident.csrf})
            if endpoint == "POST /api/auth/logout":
                auth.logout(self.token())
                return self.reply({"ok": True}, 200, [self.cookie("", 0)])
            if endpoint == "POST /api/auth/password":
                body = self.read_json(AUTH_BODY)
                if body is None:
                    return self.send_error(400)
                auth.change_password(ident.id, body.get("current"), body.get("new"), self.token())
                return self.reply({"ok": True})
            if endpoint == "POST /api/account/profile":
                body = self.read_json(AUTH_BODY)
                if body is None:
                    return self.send_error(400)
                patch = {k: v for k, v in body.items() if k in PROFILE_KEYS[ident.role]}
                clean = {}
                for k, v in patch.items():
                    if k in ("collection_area", "service_area"):
                        clean[k] = _area(v, k.replace("_", " "))
                    elif k == "collection_window":
                        clean[k] = _area(v, "collection window") if v else ""
                    elif k == "vehicle_type":
                        clean[k] = _choice(v, VEHICLES, "vehicle type")
                    elif k == "availability":
                        clean[k] = _choice(v, AVAILABILITY, "availability")
                    elif k == "org_type":
                        clean[k] = _choice(v, ORG_TYPES, "organisation type")
                    elif k == "capacity":
                        if type(v) is not int or not 1 <= v <= 100000:
                            raise AuthError("Enter a carrying capacity of at least 1 blanket.", 400, "capacity")
                        clean[k] = v
                auth.update_profile(ident.id, clean)
                return self.reply({"account": auth.get(ident.id).public()})
            if endpoint == "GET /api":
                out = secure_board(store, auth, ident) if store else (dispatch(ident, {}) if ident.role == "duty_officer" else None)
                if out is None:
                    return self.fail(501, "Role dashboards are not available through the cloud relay yet.", "unsupported")
                return self.reply(out, out["code"])
            if endpoint == "POST /api":
                body = self.read_json(COMMAND_BODY)
                if body is None or not isinstance(body.get("action"), str):
                    return self.send_error(400)
                if store is None and ident.role != "duty_officer":
                    return self.fail(501, "Role dashboards are not available through the cloud relay yet.", "unsupported")
                if automation:
                    blocked = automation.verification_gate(ident, body, getattr(store, "name", "")) or automation.guard_count(ident, body)
                    if blocked:
                        return self.reply(blocked, blocked["code"])
                out = dispatch(ident, {**body, "by": ident.code} if store is None else body)
                if automation and isinstance(out, dict):
                    automation.after_count(ident, body, out)
                    if out.get("code") == 200 and body.get("action") in ("available", "unavailable", "count", "request", "cancel", "return", "return_start", "receive", "claim"):
                        automation.board_changed("command")
                return self.reply(out, out["code"])
            if endpoint == "GET /api/analysis":
                return self.reply(analysis())
            if endpoint == "GET /api/aws/board":
                # Reads the stored record back from DynamoDB and verifies its hash; the local stores have nothing to verify.
                describe = getattr(store, "describe", None)
                if not describe:
                    return self.reply({"service": None, "mode": "local", "persisted": False, "verified": False,
                                       "message": "This session keeps the board in local SQLite. Start with --demo --aws-board to persist it in DynamoDB."})
                from aws import demo_board
                function = demo_board.audit_function(os.environ)
                audits = demo_board.recent_audits(store) if function and not store.endpoint else []
                return self.reply({**describe(), "audit": {"function": function, "enabled": bool(function) and not store.endpoint, "recent": audits}})
            if endpoint == "POST /api/aws/audit":
                from aws import demo_board
                function = demo_board.audit_function(os.environ)
                if not function or not hasattr(store, "describe"):
                    return self.fail(501, "The AWS Lambda audit is not configured for this session.", "unsupported")
                verdict = demo_board.invoke_audit(store, function)
                auth.audit(ident.id, "aws_lambda_audit", f"revision {verdict.get('revision')}"[:60], ident.role)
                return self.reply(verdict)
            if endpoint == "GET /api/import/template":
                import importer
                kind = parse_qs(query).get("kind", [""])[0]
                if kind not in importer.KINDS:
                    return self.send_error(404)
                data = importer.template_csv(kind).encode()
                return self.serve(data, "text/csv", 200, [("Content-Disposition", f'attachment; filename="warmlink-{kind}-template.csv"')])
            if endpoint in ("POST /api/import/preview", "POST /api/import/commit"):
                if importer_api is None:
                    return self.send_error(404)
                body = self.read_json(IMPORT_BODY)
                if body is None:
                    return self.send_error(400)
                body = {**body, "by": ident.code}  # the importing officer, from the session
                out = importer_api[path.rsplit("/", 1)[1]](body)
                return self.reply(out, out["code"])
            if endpoint.split(" ", 1)[1].startswith("/api/demand/"):
                return self.demand_api(endpoint, ident, query)
            if endpoint.split(" ", 1)[1].startswith("/api/geo/"):
                return self.geo_api(endpoint, ident, query)
            if endpoint.split(" ", 1)[1].startswith("/api/routes/"):
                return self.routes_api(endpoint, ident, query)
            if endpoint.split(" ", 1)[1].startswith(("/api/automation/", "/api/verify/")):
                return self.automation_api(endpoint, ident, query)
            if endpoint == "GET /api/analytics":
                if demand is None:
                    return self.fail(501, "Analytics are not available through the cloud relay yet.", "unsupported")
                prof = demo_mod.roster_profile(demand) if demo_on else live_profile
                return self.reply(an.analytics(demand, store, demo_on, None, demand.meta_get("demo_analysis") if demo_on else None, prof))
            if endpoint.split(" ", 1)[1].startswith("/api/demo/"):
                return self.demo_api(endpoint, ident)
            return self.officer(endpoint, ident)

        def officer(self, endpoint, ident):
            if store is None:
                return self.fail(501, "Officer account tools are not available through the cloud relay yet.", "unsupported")
            if endpoint == "GET /api/officer/directory":
                out = officer_directory(store.get(), auth)
                if automation:
                    automation.directory_extra(out["pending"])
                return self.reply(out)
            if endpoint == "GET /api/officer/audit":
                return self.reply({"audit": auth.recent_audit(100)})
            body = self.read_json(AUTH_BODY)
            if body is None:
                return self.send_error(400)
            if endpoint == "POST /api/officer/decision":
                decision = {"approve": "active", "reject": "rejected", "suspend": "suspended", "reactivate": "active"}.get(body.get("decision"))
                if not decision or not isinstance(body.get("account_id"), str):
                    return self.send_error(400)
                auth.set_status(ident.id, body["account_id"], decision)
                if automation:
                    automation.officer_decision(ident, body["account_id"], decision, body.get("reason"))
                return self.reply({"ok": True})
            if endpoint == "POST /api/officer/invitation":
                return self.reply(auth.create_invitation(ident.id, body.get("note")), 201)
            if endpoint == "POST /api/officer/link":
                link_record(auth, store.get(), ident, body.get("kind"), key_of(body.get("key") or ""), body.get("account_id"))
                return self.reply({"ok": True})
            if endpoint == "POST /api/officer/verify":
                doc = store.get()
                kind, ref = body.get("kind"), str(body.get("ref") or "")[:64]
                known = {"receipt": {t.get("id") for t in doc["trips"].values()} | {h.get("id") for h in doc.get("history", [])},
                         "request": set(doc["sites"])}
                if kind not in known or ref not in known[kind]:
                    return self.fail(404, "Record not found.", "not_found")
                auth.verify(kind, ref, ident.id, body.get("note"))
                return self.reply({"ok": True})
            return self.send_error(404)

        do_GET = do_POST = handle_request

        def log_message(self, *unused):
            pass

    return types.SimpleNamespace(Web=Web, url=url, demo_on=demo_on, stores=stores, store=store, auth=auth, demand=demand, automation=automation, routes=routes)


if __name__ == "__main__":
    main()
