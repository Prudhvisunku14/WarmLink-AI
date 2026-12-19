"""Phase 5C: configuration for the AWS integration, read from WARMLINK_* environment variables only.

No value here is a secret. Resource names, a region, a Cognito user pool id and an app client id are identifiers, not credentials; AWS
credentials come from the Lambda execution role (or the developer's own profile) and are never read, stored or logged by this application.

The defaults describe the local application exactly as before: environment "local", SQLite, local sign-in, no AWS call possible.
A real AWS-backed object is refused unless WARMLINK_AWS_ENABLE=yes is set, so a stray variable cannot start a paid service.
"""

import os
import re
from dataclasses import dataclass, field

ENVIRONMENTS = ("local", "dev", "prod")
BACKENDS = ("sqlite", "dynamodb")
AUTH_PROVIDERS = ("local", "cognito")
NOTIFY_PROVIDERS = ("in_app", "mock", "ses", "sns")
_NAME = re.compile(r"^[A-Za-z0-9_.\-]{3,255}$")
_REGION = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")
_POOL = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d_[A-Za-z0-9]+$")
_LOOPBACK = re.compile(r"^http://(127\.0\.0\.1|localhost|\[::1\]):\d{2,5}$")


class ConfigError(ValueError):
    pass


def _yes(value):
    return str(value or "").strip().lower() in ("1", "yes", "true", "on")


@dataclass(frozen=True)
class AwsConfig:
    environment: str = "local"
    backend: str = "sqlite"
    auth_provider: str = "local"
    notify_provider: str = "in_app"
    aws_enabled: bool = False
    region: str = "ap-south-1"
    ddb_endpoint: str = ""
    table_prefix: str = "warmlink-local"
    cognito_pool_id: str = ""
    cognito_client_id: str = ""
    event_bus: str = ""
    queue_url: str = ""
    dlq_url: str = ""
    allowed_origins: tuple = ()
    public_url: str = ""
    bedrock_model: str = ""
    bedrock_invoke_allowed: bool = False
    location_calculator: str = ""
    location_allowed: bool = False
    notify_live: bool = False
    log_level: str = "INFO"
    csrf_secret_arn: str = ""
    origin_secret_arn: str = ""
    approvals_secret_arn: str = ""
    trusted_proxy_hops: int = 1
    extra: dict = field(default_factory=dict)

    # -- derived -----------------------------------------------------------------------------------------------------------------
    @property
    def table_name(self):
        """One DynamoDB table holds everything (board chunks, accounts, approvals, audit, events). See docs/aws-architecture.md."""
        return f"{self.table_prefix}-data"

    @property
    def uses_aws(self):
        return self.backend == "dynamodb" or self.auth_provider == "cognito"

    def require_aws(self, what):
        """Called before a real AWS object is built. Local runs and tests never get past this line."""
        if not self.aws_enabled:
            raise ConfigError(f"{what} needs AWS, which is switched off. Set WARMLINK_AWS_ENABLE=yes only for a deployment approved by the project owner.")

    def describe(self):
        """A summary safe to log or show: names and switches, never a credential."""
        return {"environment": self.environment, "backend": self.backend, "auth_provider": self.auth_provider, "notify_provider": self.notify_provider,
                "aws_enabled": self.aws_enabled, "region": self.region, "ddb_endpoint": "local" if self.ddb_endpoint else "",
                "table_prefix": self.table_prefix, "cognito_configured": bool(self.cognito_pool_id and self.cognito_client_id),
                "event_bus": bool(self.event_bus), "bedrock_invoke_allowed": self.bedrock_invoke_allowed, "location_allowed": self.location_allowed,
                "notify_live": self.notify_live}


_ARN = re.compile(r"^arn:aws[a-z\-]*:secretsmanager:[a-z0-9\-]+:\d{12}:secret:[A-Za-z0-9/_+=.@\-]+$")


def _arn(value, name):
    """A Secrets Manager secret ARN (a pointer, not a secret). Anything else is refused so a secret VALUE can never be pasted in by mistake."""
    if value and not _ARN.match(value):
        raise ConfigError(f"{name} must be the ARN of a Secrets Manager secret (arn:aws:secretsmanager:...). Put the ARN here, never the secret itself.")
    return value


def load(env=None):
    env = os.environ if env is None else env
    get = lambda name, default="": (env.get(name) or default).strip()  # noqa: E731
    environment = get("WARMLINK_ENV", "local").lower()
    backend = get("WARMLINK_BACKEND", "sqlite").lower()
    auth_provider = get("WARMLINK_AUTH_PROVIDER", "local").lower()
    notify = get("WARMLINK_NOTIFY_PROVIDER", "in_app").lower()
    for value, allowed, label in ((environment, ENVIRONMENTS, "WARMLINK_ENV"), (backend, BACKENDS, "WARMLINK_BACKEND"),
                                  (auth_provider, AUTH_PROVIDERS, "WARMLINK_AUTH_PROVIDER"), (notify, NOTIFY_PROVIDERS, "WARMLINK_NOTIFY_PROVIDER")):
        if value not in allowed:
            raise ConfigError(f"{label} must be one of {', '.join(allowed)}.")
    region = get("WARMLINK_AWS_REGION", "ap-south-1")
    if not _REGION.match(region):
        raise ConfigError("WARMLINK_AWS_REGION is not a region name such as ap-south-1.")
    prefix = get("WARMLINK_TABLE_PREFIX", f"warmlink-{environment}")
    if not _NAME.match(prefix):
        raise ConfigError("WARMLINK_TABLE_PREFIX may contain letters, digits, dot, dash and underscore only.")
    endpoint = get("WARMLINK_DDB_ENDPOINT")
    if endpoint and not _LOOPBACK.match(endpoint):
        raise ConfigError("WARMLINK_DDB_ENDPOINT is for DynamoDB Local and must be http://127.0.0.1:<port>. A hosted endpoint is chosen by the region.")
    pool, client = get("WARMLINK_COGNITO_POOL_ID"), get("WARMLINK_COGNITO_CLIENT_ID")
    if pool and not _POOL.match(pool):
        raise ConfigError("WARMLINK_COGNITO_POOL_ID is not a user pool id such as ap-south-1_AbCdEfGhI.")
    origins = tuple(o.strip().rstrip("/") for o in get("WARMLINK_ALLOWED_ORIGINS").split(",") if o.strip())
    for o in origins:
        if o == "*" or not (o.startswith("https://") or _LOOPBACK.match(o)):
            raise ConfigError("WARMLINK_ALLOWED_ORIGINS must list exact https:// origins (or loopback addresses for local work). A wildcard is refused.")
    if environment == "prod" and (not origins or any(o.startswith("http://") for o in origins)):
        raise ConfigError("A prod environment needs WARMLINK_ALLOWED_ORIGINS set to its https:// origin.")
    arn = lambda name: _arn(get(name), name)  # noqa: E731
    hops = get("WARMLINK_TRUSTED_PROXY_HOPS", "1")
    if not hops.isdigit() or not 0 <= int(hops) <= 3:
        raise ConfigError("WARMLINK_TRUSTED_PROXY_HOPS is the number of trusted proxies in front of the API (CloudFront = 1), 0 to 3.")
    hops = int(hops)
    return AwsConfig(
        environment=environment, backend=backend, auth_provider=auth_provider, notify_provider=notify, aws_enabled=_yes(env.get("WARMLINK_AWS_ENABLE")),
        region=region, ddb_endpoint=endpoint, table_prefix=prefix, cognito_pool_id=pool, cognito_client_id=client,
        event_bus=get("WARMLINK_EVENT_BUS"), queue_url=get("WARMLINK_QUEUE_URL"), dlq_url=get("WARMLINK_DLQ_URL"),
        allowed_origins=origins, public_url=get("WARMLINK_PUBLIC_URL").rstrip("/"), bedrock_model=get("WARMLINK_BEDROCK_MODEL_ID"),
        bedrock_invoke_allowed=_yes(env.get("WARMLINK_BEDROCK_ALLOW_INVOKE")), location_calculator=get("WARMLINK_LOCATION_CALCULATOR"),
        location_allowed=_yes(env.get("WARMLINK_LOCATION_ALLOW")), notify_live=_yes(env.get("WARMLINK_NOTIFY_LIVE")),
        log_level=get("WARMLINK_LOG_LEVEL", "INFO").upper(), csrf_secret_arn=arn("WARMLINK_CSRF_SECRET_ARN"), origin_secret_arn=arn("WARMLINK_ORIGIN_SECRET_ARN"),
        approvals_secret_arn=arn("WARMLINK_APPROVALS_SECRET_ARN"), trusted_proxy_hops=hops)
