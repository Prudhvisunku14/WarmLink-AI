"""Phase 5B.1: is the folder fit to be put on GitHub, and does a clean copy start?

Run with:  py -3.12 -X utf8 -B -m unittest tests.test_repository_ready
Nothing is pushed or committed; these tests only read the project and, for the clean-copy test, copy its tracked-style files into a TEMPORARY folder.
The user's own databases, demo folder and credentials are never opened: they are excluded from the copy by the same rules .gitignore states.
"""

import importlib.util
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED = ("README.md", "requirements.txt", "requirements-dev.txt", ".env.example", ".gitignore", ".gitattributes", "start_demo.bat", "start_live.bat",
            "setup_windows.ps1", "start_demo.sh", "start_live.sh", "setup.sh", "run.py", "manage.py", "CONTRIBUTING.md", "THIRD_PARTY_NOTICES.md",
            "docs/quick-start.md", "docs/screenshots/README.md", "web/vendor/leaflet/LICENSE", ".github/ISSUE_TEMPLATE/bug_report.yml",
            ".github/ISSUE_TEMPLATE/ui_improvement.yml", ".github/ISSUE_TEMPLATE/feature_request.yml", ".github/ISSUE_TEMPLATE/algorithm_issue.yml")
TEXT = {".py", ".md", ".bat", ".sh", ".ps1", ".js", ".html", ".css", ".yaml", ".yml", ".txt", ".json", ".example"}
SKIP_PARTS = {"__pycache__", ".git", ".venv", "demo", "data", "tests/fixtures"}
# A machine-specific path, or the local account name anywhere. The ONLY allowed mentions of the owner's name are the public repository address
# (removed before searching) and the team-credit line of the prompts file.
PRIVATE = re.compile(r"C:\\Users\\|D:\\WarmLink|/Users/[a-z]|Users[\\/]prudh|/home/[a-z]|prudh", re.I)
PUBLIC_REPO = re.compile(r"github\.com/Prudhvisunku14/WarmLink-AI", re.I)
NAME_ALLOWED_IN = {"WarmLink_Claude_Prompts.md"}
# Values that are placeholders for local emulators and temporary test databases, not credentials. Anything else that matches is a failure.
def is_placeholder(match):
    value = re.split(r"=", match, maxsplit=1)[-1].strip().strip("\"';, ")
    return value in {"local", "localonly"} or value.startswith("Test-only-")
SECRET = re.compile(r"(AKIA[0-9A-Z]{16}|aws_secret_access_key\s*=\s*\S+|-----BEGIN [A-Z ]*PRIVATE KEY-----|password\s*=\s*['\"][^'\"]{4,})", re.I)


def project_files():
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT).as_posix()
        if not p.is_file() or any(rel == s or rel.startswith(s + "/") or f"/{s}/" in f"/{rel}" for s in SKIP_PARTS) or rel.startswith("UI_Audit"):
            continue
        if p.suffix.lower() in TEXT or p.name in {".gitignore", ".gitattributes", ".env.example"}:
            yield p, rel


class TestFilesExist(unittest.TestCase):
    def test_every_required_file_is_present(self):
        missing = [f for f in REQUIRED if not (ROOT / f).is_file()]
        self.assertEqual(missing, [])

    def test_the_requirements_name_no_third_party_package(self):
        for name in ("requirements.txt", "requirements-dev.txt"):
            lines = [x.strip() for x in (ROOT / name).read_text(encoding="utf-8").splitlines() if x.strip() and not x.strip().startswith("#")]
            self.assertTrue(all(x.startswith("-r ") for x in lines), (name, lines))

    def test_the_example_settings_hold_no_secret_and_every_setting_is_commented_out(self):
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIsNone(SECRET.search(text))
        active = [x for x in text.splitlines() if x.strip() and not x.lstrip().startswith("#")]
        self.assertEqual(active, [], "an example file must change nothing until a person uncomments a line")
        for name in re.findall(r"^#\s*(WARMLINK_[A-Z_]+)=", text, re.M):
            self.assertTrue(any(name in p.read_text(encoding="utf-8", errors="replace") for p, _ in project_files() if p.suffix in {".py"}), f"{name} is documented but read nowhere")


class TestNothingPrivateIsInTheSource(unittest.TestCase):
    def test_no_machine_specific_path_or_personal_name(self):
        hits = []
        for p, rel in project_files():
            if rel.startswith("tests/test_repository_ready.py"):
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            text = PUBLIC_REPO.sub("", text)
            if rel in NAME_ALLOWED_IN:
                text = re.sub(r"Prudhvi", "", text)
            if PRIVATE.search(text):
                hits.append(rel)
        self.assertEqual(hits, [])

    def test_no_credential_or_key_is_committed_to_source(self):
        hits = []
        for p, rel in project_files():
            if rel.startswith("tests/"):
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            if any(not is_placeholder(m.group(0)) for m in SECRET.finditer(text)):
                hits.append(rel)
        self.assertEqual(hits, [])

    def test_the_ignore_file_keeps_databases_credentials_secrets_and_downloads_out(self):
        text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for needle in ("*.sqlite", "demo/", "credentials.txt", ".env", "data/", "__pycache__/", ".venv/", "*.pem"):
            self.assertIn(needle, text, needle)
        self.assertIn("!.env.example", text, "the example settings file must stay in Git")

    def test_git_agrees_when_it_is_available(self):
        if not shutil.which("git") or not (ROOT / ".git").exists():
            self.skipTest("git or a repository is not available here")
        def ignored(path):
            return subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0
        for path in ("auth.sqlite", "live-counts.sqlite", "demo/credentials.txt", ".env", "data/roads/delhi-roads.graph", "app/__pycache__/x.pyc"):
            self.assertTrue(ignored(path), f"{path} must be ignored")
        for path in (".env.example", "run.py", "requirements.txt", "tests/fixtures/open_meteo_2026-12-17T1400.json"):
            self.assertFalse(ignored(path), f"{path} must not be ignored")


class TestEnvironmentFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("warmlink_run_for_test", ROOT / "run.py")
        cls.mod = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(ROOT / "app"))
        spec.loader.exec_module(cls.mod)

    def write(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".env", delete=False, encoding="utf-8")
        f.write(text)
        f.close()
        self.addCleanup(lambda: Path(f.name).unlink(missing_ok=True))
        return f.name

    def test_only_warmlink_names_are_read_and_the_shell_wins(self):
        path = self.write("# comment\nWARMLINK_ROUTING=estimate\nPATH=/evil\nWARMLINK_OSRM_URL='http://127.0.0.1:5001'\nWARMLINK_ROAD_GRAPH=C:\\x\n\nnot a setting\nWARMLINK_EMPTY=\n")
        env = {"WARMLINK_ROAD_GRAPH": "already-set"}
        set_now = self.mod.load_env_file(path, env)
        self.assertEqual(sorted(set_now), ["WARMLINK_OSRM_URL", "WARMLINK_ROUTING"])
        self.assertEqual(env["WARMLINK_OSRM_URL"], "http://127.0.0.1:5001")
        self.assertEqual(env["WARMLINK_ROAD_GRAPH"], "already-set")
        self.assertNotIn("PATH", env)
        self.assertNotIn("WARMLINK_EMPTY", env)

    def test_a_missing_file_is_not_an_error(self):
        self.assertEqual(self.mod.load_env_file(ROOT / "no-such.env", {}), [])


def credentials_of(folder):
    """{role: [{email, password, code}]} from a demonstration folder's own credentials file (here: the temporary copy's, never the user's)."""
    out = {}
    for line in (Path(folder) / "credentials.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)\s+code:\s+(\S+)", line)
        if m and m.group(2) == "active":
            out.setdefault(m.group(1), []).append({"email": m.group(3), "password": m.group(4), "code": m.group(5)})
    return out


class TestCleanCopyStarts(unittest.TestCase):
    """Copy only what Git would hold into a temporary folder, start Demo Mode there on a free port and use it. A fresh clone has no databases,
    no credentials and no road graph: all of that must be generated locally, and the application must work without the road graph."""

    @classmethod
    def setUpClass(cls):
        import os
        import threading
        from tests.authhelp import free_port
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name) / "clone"
        skip = shutil.ignore_patterns("__pycache__", ".git", ".venv", "demo", "data", "*.sqlite*", "credentials.txt", ".env", "UI_Audit*", "*.zip")
        shutil.copytree(ROOT, cls.dir, ignore=skip)
        cls.port = free_port()
        cls.lines = []
        env = {k: v for k, v in os.environ.items() if k not in ("WARMLINK_OSRM_URL", "WARMLINK_OSRM_URLS", "WARMLINK_ROAD_GRAPH")}
        env["WARMLINK_ROUTING"] = "auto"      # the road graph is allowed, but this copy has none
        cls.proc = subprocess.Popen([sys.executable, "-X", "utf8", "-B", "run.py", "--demo", "--offline", "--port", str(cls.port), "--map-tiles", "none"], cwd=cls.dir,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=env)
        threading.Thread(target=lambda: [cls.lines.append(x.rstrip()) for x in cls.proc.stdout], daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.up = False
        for _ in range(360):
            if cls.proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(cls.base + "/api/public", timeout=2).read()
                cls.up = True
                break
            except Exception:
                time.sleep(0.5)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.tmp.cleanup()

    def login(self, role):
        from tests.authhelp import Client
        c = Client(self.base)
        a = credentials_of(self.dir / "demo")[role][0]
        status, _, body = c.login(a["email"], a["password"])
        self.assertEqual(status, 200, body)
        return c

    def test_it_started(self):
        self.assertTrue(self.up, "the clean copy did not start:\n" + "\n".join(self.lines[-15:]))

    def test_demo_storage_and_logins_are_generated_locally_and_no_live_file_is_created(self):
        self.assertTrue(self.up)
        self.assertTrue((self.dir / "demo" / "credentials.txt").is_file())
        roles = set(credentials_of(self.dir / "demo"))
        self.assertTrue({"duty_officer", "supplier", "volunteer"} <= roles, roles)
        for live in ("auth.sqlite", "live-counts.sqlite", "demand.sqlite"):
            self.assertFalse((self.dir / live).exists(), f"Demo Mode must not create {live}")

    def test_all_three_roles_sign_in_and_reach_their_own_pages(self):
        self.assertTrue(self.up)
        officer, supplier, volunteer = self.login("duty_officer"), self.login("supplier"), self.login("volunteer")
        s, _, intel = officer.get("/api/routes/intelligence")
        self.assertEqual(s, 200)
        self.assertTrue(intel["pickups"])
        self.assertEqual(officer.get("/api/routes/allocation")[0], 200)
        self.assertEqual(volunteer.get("/api/routes/mine")[0], 200)
        self.assertEqual(supplier.get("/api/geo/mylocation")[0], 200)
        self.assertEqual(supplier.get("/api/routes/intelligence")[0], 403, "a supplier must not reach the officer's routing pages")
        self.assertEqual(volunteer.get("/api/routes/intelligence")[0], 403)

    def test_the_map_works_and_the_fallback_is_labelled_not_a_road_claim(self):
        self.assertTrue(self.up)
        self.assertFalse((self.dir / "data" / "roads" / "delhi-roads.graph").exists())
        officer = self.login("duty_officer")
        s, _, m = officer.get("/api/geo/map")
        self.assertEqual(s, 200)
        self.assertGreater(len(m["markers"]), 100)
        s, _, intel = officer.get("/api/routes/intelligence")
        provider = intel["provider"]
        self.assertFalse(provider["road_network"], provider)
        self.assertIn("estimate", provider["label"].lower())
        routing_lines = [x for x in self.lines if x.startswith("Routing:")]
        self.assertTrue(routing_lines, self.lines[-10:])
        self.assertNotIn("road-network", routing_lines[0].lower())

    def test_the_optimisation_runs_on_the_clean_copy(self):
        self.assertTrue(self.up)
        officer = self.login("duty_officer")
        deadline = time.time() + 120
        out = None
        while time.time() < deadline:
            s, _, out = officer.get("/api/routes/allocation")
            if s == 200 and not out.get("pending"):
                break
            time.sleep(1)
        self.assertFalse(out.get("pending"), out)
        self.assertGreater(out["metrics"]["geographic"]["blankets"], 0)


if __name__ == "__main__":
    unittest.main()
