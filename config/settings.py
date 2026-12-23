"""Django settings. Every value comes from LAMNEZIA_* environment variables (see .env.example)."""

import os
from datetime import timedelta
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
env.prefix = "LAMNEZIA_"
env.read_env(BASE_DIR / ".env")

SECRET_KEY = env.str("SECRET_KEY")
DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])

# The panel runs behind nginx or Caddy, which terminates TLS and sets X-Forwarded-Proto and
# X-Forwarded-For. They are believed only from TRUSTED_PROXIES: by default this host and the
# docker networks, where nginx on the host and the bundled Caddy come from.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
TRUSTED_PROXIES = env.list(
    "TRUSTED_PROXIES",
    default=["127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"],
)
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
# Pages put the CSRF token into forms and HTMX headers, so scripts never need the cookie.
CSRF_COOKIE_HTTPONLY = True
# No SECURE_SSL_REDIRECT: nginx redirects to HTTPS, and healthchecks come over plain HTTP.
SECURE_HSTS_SECONDS = env.int("HSTS_SECONDS", default=0 if DEBUG else 365 * 24 * 60 * 60)
CSRF_FAILURE_VIEW = "apps.core.errors.csrf_failure"
DEFAULT_EXCEPTION_REPORTER_FILTER = "apps.core.reporting.PanelExceptionReporterFilter"
# No inline scripts and no eval: Alpine is the CSP build, handlers live in static/js/ui.js.
# HTMX, Alpine x-show and the Django admin set inline styles.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'"
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.forms",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    "axes",
    "apps.core",
    "apps.accounts",
    "apps.servers",
    "apps.ssh",
    "apps.operations",
    "apps.protocols",
    "apps.keys",
    "apps.plans",
    "apps.traffic",
    "apps.portal",
    "apps.dashboard",
    "apps.guides",
    "apps.notifications",
    "apps.support",
    "apps.bots",
    "apps.audit",
    "apps.backups",
    "apps.billing",
    "apps.groups",
    "apps.netlists",
    "apps.relays",
    "apps.cascade",
    "apps.relocation",
    "apps.updates",
    "apps.api",
    # Django apps that extend the panel, such as payment providers (docs/wiki Billing-plugins).
    *env.list("PLUGINS", default=[]),
]

MIDDLEWARE = [
    # First: everything after it, the HTTPS check and the client address, reads its result.
    "config.security.TrustedProxyMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "config.security.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "apps.accounts.middleware.HtmxSignInMiddleware",
    "apps.accounts.middleware.TwoFactorMiddleware",
    "apps.accounts.middleware.PasswordChangeRequiredMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # While the panel moves to another machine it answers changes with 503 (apps/relocation).
    "apps.relocation.middleware.PanelFreezeMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Last, as django-axes requires: it turns a refused login into the lockout page.
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.site",
                "apps.relocation.context_processors.panel_move",
            ],
        },
    },
]

DATABASES = {"default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Redis carries the Channels layer, the Celery broker and the cache. Without it (local runs
# without docker) WebSocket groups and the cache stay in-process and Celery has no broker.
REDIS_URL = env.str("REDIS_URL", default="")
if REDIS_URL:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {"hosts": [REDIS_URL]},
        }
    }
else:
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
CELERY_BROKER_URL = REDIS_URL or "memory://"
CACHES = {
    "default": (
        {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}
        if REDIS_URL
        else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    )
}

AUTH_USER_MODEL = "accounts.User"
# django-axes goes first: it refuses a locked-out login before the password is checked.
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "accounts:login"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Administrators must set up an authenticator app before they can use the panel.
REQUIRE_ADMIN_2FA = env.bool("REQUIRE_ADMIN_2FA", default=True)
OTP_TOTP_ISSUER = "Lamnezia"

# Login lockout (django-axes): after LOGIN_FAILURE_LIMIT wrong passwords for one account from
# one address, that pair waits LOGIN_LOCKOUT_MINUTES. A successful login resets the counter.
AXES_FAILURE_LIMIT = env.int("LOGIN_FAILURE_LIMIT", default=5)
AXES_COOLOFF_TIME = timedelta(minutes=env.int("LOGIN_LOCKOUT_MINUTES", default=15))
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_CALLABLE = "apps.accounts.views.lockout"
# The client address is the last X-Forwarded-For entry from a trusted proxy (TRUSTED_PROXIES).
AXES_CLIENT_IP_CALLABLE = "apps.audit.services.journal.client_ip"

# Open registration: at most REGISTRATION_RATE_LIMIT new accounts an hour from one address
# (0: no limit). A sign-in link from a letter works for MAGIC_LINK_MINUTES.
REGISTRATION_RATE_LIMIT = env.int("REGISTRATION_RATE_LIMIT", default=5)
MAGIC_LINK_MINUTES = env.int("MAGIC_LINK_MINUTES", default=15)
# A code that links Telegram or Discord works once, for LINK_CODE_MINUTES (DESIGN.md 6.8);
# a Telegram Login Widget answer is accepted for MESSENGER_LOGIN_MAX_AGE after Telegram signed it.
LINK_CODE_MINUTES = 10
MESSENGER_LOGIN_MAX_AGE = timedelta(minutes=10)
# Subscription links: at most SUBSCRIPTION_RATE_LIMIT fetches a minute from one address
# (0: no limit); more get 429.
SUBSCRIPTION_RATE_LIMIT = env.int("SUBSCRIPTION_RATE_LIMIT", default=30)
# API (DESIGN.md 5.7): at most API_RATE_LIMIT calls a minute with one token, and as many calls
# with a wrong token from one address (0: no limit); more get 429.
API_RATE_LIMIT = env.int("API_RATE_LIMIT", default=120)
# Support: at most SUPPORT_RATE_LIMIT new requests an hour from one user (0: no limit).
SUPPORT_RATE_LIMIT = env.int("SUPPORT_RATE_LIMIT", default=5)
# ... and at most SUPPORT_MESSAGE_RATE_LIMIT messages a minute in chats and requests (0: no limit).
SUPPORT_MESSAGE_RATE_LIMIT = env.int("SUPPORT_MESSAGE_RATE_LIMIT", default=10)
# Guides: at most SUGGESTION_RATE_LIMIT article suggestions a day from one user (0: no limit).
SUGGESTION_RATE_LIMIT = env.int("SUGGESTION_RATE_LIMIT", default=3)
# "Server does not work" reports this many minutes apart group into one incident.
SUPPORT_INCIDENT_WINDOW_MINUTES = env.int("SUPPORT_INCIDENT_WINDOW_MINUTES", default=30)
# A request page asks for the result of its server check every SUPPORT_CHECK_POLL_SECONDS.
SUPPORT_CHECK_POLL_SECONDS = 3

# Address of the panel in links the bots send; by default https:// and LAMNEZIA_DOMAIN.
_DOMAIN = env.str("DOMAIN", default="")
SITE_URL = env.str("SITE_URL", default=f"https://{_DOMAIN}" if _DOMAIN else "http://localhost:8000")
# Bots: at most BOT_RATE_LIMIT commands a minute from one messenger account (0: no limit).
BOT_RATE_LIMIT = env.int("BOT_RATE_LIMIT", default=20)
# A step of a bot dialog (a comment to a report) waits this many minutes for the answer.
BOT_DIALOG_MINUTES = 10
# Telegram: updates come by a webhook at SITE_URL/bots/telegram/ instead of long polling; Caddy or
# nginx passes it to the bots service on BOTS_WEBHOOK_PORT. The panel needs a public HTTPS domain.
TELEGRAM_WEBHOOK = env.bool("TELEGRAM_WEBHOOK", default=False)
# Where the bot and the Telegram notifications reach the Bot API: a self-hosted server instead of
# api.telegram.org, and a proxy (http:// or socks5://, maybe with user:password@) for a panel
# where Telegram is blocked. The proxy holds a password: it is never logged.
TELEGRAM_API_SERVER = env.str("TELEGRAM_API_SERVER", default="")
TELEGRAM_PROXY = env.str("TELEGRAM_PROXY", default="")
# A proxy for the Discord bot and the Discord notifications (DMs and channel webhooks on
# discord.com), like TELEGRAM_PROXY. Webhooks to other sites go directly, with their guard.
DISCORD_PROXY = env.str("DISCORD_PROXY", default="")
BOTS_WEBHOOK_PORT = 8081
# The bots service checks the panel for "turn on/off/restart" and reports the bots' state every
# BOT_SUPERVISOR_SECONDS; a report older than BOT_SUPERVISOR_STALE means the service does not run.
# A bot that failed to start tries again after BOT_RETRY_SECONDS.
BOT_SUPERVISOR_SECONDS = 5
BOT_SUPERVISOR_STALE = timedelta(seconds=3 * BOT_SUPERVISOR_SECONDS)
BOT_RETRY_SECONDS = 60

# Outgoing mail (password reset): the SMTP server from the panel settings, or LAMNEZIA_EMAIL_URL
# while none is set there. The default prints letters to the web container log.
_email = env.email_url("EMAIL_URL", default="consolemail://")
EMAIL_FALLBACK_BACKEND = _email.pop("EMAIL_BACKEND")
vars().update(_email)
EMAIL_BACKEND = "apps.core.mail.SiteEmailBackend"
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="Lamnezia <noreply@localhost>")

# The interface language comes from the switcher cookie, then from the browser's Accept-Language.
LANGUAGE_CODE = "ru"
LANGUAGES = [("ru", "Русский"), ("en", "English")]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = env.str("TIME_ZONE", default="UTC")
USE_I18N = True
FORMAT_MODULE_PATH = ["config.formats"]
USE_TZ = True

# Fernet key for secrets in the database (SSH credentials, private keys). Losing it loses them.
ENCRYPTION_KEY = env.str("ENCRYPTION_KEY")

# SSH timeouts in seconds: connect and log in, one command, waiting for the server lock.
SSH_CONNECT_TIMEOUT = env.float("SSH_CONNECT_TIMEOUT", default=15)
SSH_COMMAND_TIMEOUT = env.float("SSH_COMMAND_TIMEOUT", default=120)
SSH_LOCK_TIMEOUT = env.float("SSH_LOCK_TIMEOUT", default=300)

# Background jobs. Results and progress live in the Operation journal, not in Celery results.
CELERY_TIMEZONE = TIME_ZONE
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TASK_IGNORE_RESULT = True
# SSH jobs are long: a worker process takes the next job only when it is free.
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
# Server polling has its own queue and worker, so long operations do not hold it up.
CELERY_TASK_ROUTES = ("apps.operations.queues.route",)
# A page that shows a running operation reloads its progress every PROGRESS_POLL_SECONDS.
PROGRESS_POLL_SECONDS = 2
# Seconds between traffic readings from the servers (DESIGN.md 5.5).
TRAFFIC_INTERVAL = env.int("TRAFFIC_INTERVAL", default=300)
# A peer is online if its latest handshake is newer than this many seconds.
TRAFFIC_ONLINE_WINDOW = 180
# Bearer token for the Prometheus endpoint /metrics; empty keeps the endpoint off.
METRICS_TOKEN = env.str("METRICS_TOKEN", default="")
# Seconds between comparisons of the panel keys with the server files (drift).
RECONCILE_INTERVAL = env.int("RECONCILE_INTERVAL", default=900)
# Seconds between attempts to give lagging group members the group files (FALLBACK.md 6).
GROUP_CATCH_UP_INTERVAL = env.int("GROUP_CATCH_UP_INTERVAL", default=300)
# Seconds between checks that every relay forwards the groups and members of now.
RELAY_SYNC_INTERVAL = env.int("RELAY_SYNC_INTERVAL", default=60)
# Seconds between readings of the relay agent state; a relay is reported after two without one.
RELAY_MONITOR_INTERVAL = env.int("RELAY_MONITOR_INTERVAL", default=60)
# Seconds between checks that every cascade agent has the settings of now.
CASCADE_SYNC_INTERVAL = env.int("CASCADE_SYNC_INTERVAL", default=60)
# Seconds between readings of the cascade agent state; it is reported after two without one.
CASCADE_MONITOR_INTERVAL = env.int("CASCADE_MONITOR_INTERVAL", default=60)
# Seconds a group member may lag behind its group before the panel notifies of it.
GROUP_LAG_ALERT = env.int("GROUP_LAG_ALERT", default=3600)
# Seconds between copies of the protocol files of every server into the panel, for a restore.
PROTOCOL_BACKUP_INTERVAL = env.int("PROTOCOL_BACKUP_INTERVAL", default=3600)
# Encrypted panel archives (database, .env, uploaded files); the newest PANEL_ARCHIVE_KEEP stay.
PANEL_ARCHIVE_DIR = BASE_DIR / "archives"
PANEL_ARCHIVE_KEEP = env.int("PANEL_ARCHIVE_KEEP", default=3)
# The largest archive the reverse proxy lets through the restore form, in MB, for the page to name;
# 0 is no limit. The nginx config of the installer takes 20 MB, the bundled Caddy has no limit.
PANEL_ARCHIVE_UPLOAD_MB = env.int(
    "PANEL_ARCHIVE_UPLOAD_MB",
    default=0 if "caddy" in os.environ.get("COMPOSE_PROFILES", "").split(",") else 20,
)
# Archives on schedule: one every PANEL_ARCHIVE_INTERVAL hours with this password, only while it is
# set. The password never goes into the archive itself.
PANEL_ARCHIVE_PASSWORD = env.str("PANEL_ARCHIVE_PASSWORD", default="")
PANEL_ARCHIVE_INTERVAL = env.int("PANEL_ARCHIVE_INTERVAL", default=24)
# A copy of every archive made in System -> Panel archive or on schedule goes to
# s3://bucket/folder or sftp://user@host:port/folder when PANEL_ARCHIVE_REMOTE is set.
PANEL_ARCHIVE_REMOTE = env.str("PANEL_ARCHIVE_REMOTE", default="")
PANEL_ARCHIVE_REMOTE_ENDPOINT = env.str(
    "PANEL_ARCHIVE_REMOTE_ENDPOINT", default="https://s3.amazonaws.com"
)
PANEL_ARCHIVE_REMOTE_REGION = env.str("PANEL_ARCHIVE_REMOTE_REGION", default="us-east-1")
PANEL_ARCHIVE_REMOTE_ACCESS_KEY = env.str("PANEL_ARCHIVE_REMOTE_ACCESS_KEY", default="")
PANEL_ARCHIVE_REMOTE_SECRET_KEY = env.str("PANEL_ARCHIVE_REMOTE_SECRET_KEY", default="")
PANEL_ARCHIVE_REMOTE_PASSWORD = env.str("PANEL_ARCHIVE_REMOTE_PASSWORD", default="")
PANEL_ARCHIVE_REMOTE_HOST_KEY = env.str("PANEL_ARCHIVE_REMOTE_HOST_KEY", default="")
# Seconds a silent storage may keep the copy waiting.
PANEL_ARCHIVE_REMOTE_TIMEOUT = 60
# Panel update (System -> Panel update). Beat reads the latest release of UPDATE_REPOSITORY from
# GitHub (updates-check-release); nothing about the installation is sent. UPDATE_CHECK=False
# turns the check off, and with it the update from the panel.
UPDATE_CHECK = env.bool("UPDATE_CHECK", default=True)
UPDATE_REPOSITORY = "AGLamake/Lamnezia"
UPDATE_CHECK_INTERVAL = 12 * 60 * 60
# The panel leaves the update request in UPDATE_DIR/request; the host (lamnezia-update.path of
# install.sh) runs the update and writes UPDATE_DIR/status.
UPDATE_DIR = BASE_DIR / "update"
# Seconds after which a request the host did not take, or an update the host did not finish,
# counts as stuck, and a new update can be asked for.
UPDATE_TIMEOUT = 60 * 60
# Moving the panel to another machine (System -> Panel move): the installer may build the image.
RELOCATION_INSTALL_TIMEOUT = 45 * 60
# The installer runs on the new machine apart from the SSH session; its log is read this often.
RELOCATION_INSTALL_POLL_SECONDS = 5
# A preparation renews its flag for the host (services/heartbeat.py) at every step; one silent
# for this long is failed and the panel accepts changes again.
RELOCATION_HEARTBEAT_TIMEOUT = 15 * 60
# An operation of a move that no worker took for this long fails: the worker does not run. The
# move page says the queue stands after RELOCATION_QUEUE_WARNING.
RELOCATION_QUEUE_TIMEOUT = 10 * 60
RELOCATION_QUEUE_WARNING = 60
# Free disk the new machine needs: images, the database and the uploaded files.
RELOCATION_MIN_FREE_MB = 3 * 1024
# Memory with swap the new machine needs; a machine sold as 1 GB reports a little less.
RELOCATION_MIN_MEMORY_MB = 900
# Requests that passed before the freeze finish before the archive is taken.
RELOCATION_SETTLE_SECONDS = 5
# Resolvers the move asks where the panel domain points: "system" and IP addresses of public ones.
DOMAIN_RESOLVERS = env.list("DOMAIN_RESOLVERS", default=["system", "1.1.1.1", "8.8.8.8"])
# Seconds between server health readings; a server is offline after two intervals without an answer.
MONITOR_INTERVAL = env.int("MONITOR_INTERVAL", default=60)
# A round of checks from the probe points in Russia; a block takes three failed rounds in a row.
RUSSIA_CHECK_INTERVAL = 5 * 60
# Seconds between masking checks of every ready server that answers; 0 turns them off.
STEALTH_CHECK_INTERVAL = env.int("STEALTH_CHECK_INTERVAL", default=24 * 60 * 60)
# Days of server readings and relay load readings; readings older than MONITOR_DETAIL_DAYS keep
# one per quarter of an hour.
MONITOR_HISTORY_DAYS = env.int("MONITOR_HISTORY_DAYS", default=7)
MONITOR_DETAIL_DAYS = env.int("MONITOR_DETAIL_DAYS", default=1)
# Retention: finished operations and sent or failed notification deliveries are deleted after
# this many days; hourly traffic older than TRAFFIC_HOURLY_DAYS is folded into one row a day.
OPERATION_RETENTION_DAYS = env.int("OPERATION_RETENTION_DAYS", default=90)
NOTIFICATION_RETENTION_DAYS = env.int("NOTIFICATION_RETENTION_DAYS", default=90)
# API calls in the audit journal are deleted after this many days; other events stay.
API_CALL_RETENTION_DAYS = env.int("API_CALL_RETENTION_DAYS", default=30)
TRAFFIC_HOURLY_DAYS = env.int("TRAFFIC_HOURLY_DAYS", default=35)
# Outcomes of browser speed tests are summed up on the server card and deleted after this many days.
SPEED_TEST_RETENTION_DAYS = env.int("SPEED_TEST_RETENTION_DAYS", default=90)
CELERY_BEAT_SCHEDULE = {
    "operations-fail-stale": {"task": "operations.fail_stale", "schedule": 10 * 60},
    # Only works after a panel move is handed over, until the domain points to the new machine.
    "relocation-check-domain": {
        "task": "relocation.check_domain",
        "schedule": 60,
        "options": {"expires": 60},
    },
    # Fails a move operation whose worker died or never took it, so the panel does not stay frozen.
    "relocation-fail-interrupted": {
        "task": "relocation.fail_interrupted",
        "schedule": 60,
        "options": {"expires": 60},
    },
    "traffic-collect": {"task": "traffic.collect", "schedule": TRAFFIC_INTERVAL},
    # Limits are applied as often as traffic is read: newer numbers would not come sooner.
    "traffic-enforce-limits": {"task": "traffic.enforce_limits", "schedule": TRAFFIC_INTERVAL},
    "traffic-apply-speed-limits": {
        "task": "traffic.apply_speed_limits",
        "schedule": TRAFFIC_INTERVAL,
    },
    "keys-reconcile": {"task": "keys.reconcile", "schedule": RECONCILE_INTERVAL},
    "groups-catch-up": {"task": "groups.catch_up", "schedule": GROUP_CATCH_UP_INTERVAL},
    # Members are compared with the keys of their group as often as servers with the panel.
    "groups-check-replicas": {"task": "groups.check_replicas", "schedule": RECONCILE_INTERVAL},
    "relays-sync": {"task": "relays.sync", "schedule": RELAY_SYNC_INTERVAL},
    "relays-monitor": {
        "task": "relays.monitor",
        "schedule": RELAY_MONITOR_INTERVAL,
        "options": {"expires": RELAY_MONITOR_INTERVAL},
    },
    "cascade-sync": {"task": "cascade.sync", "schedule": CASCADE_SYNC_INTERVAL},
    "cascade-monitor": {
        "task": "cascade.monitor",
        "schedule": CASCADE_MONITOR_INTERVAL,
        "options": {"expires": CASCADE_MONITOR_INTERVAL},
    },
    "backups-save-protocols": {
        "task": "backups.save_protocols",
        "schedule": PROTOCOL_BACKUP_INTERVAL,
    },
    # Hourly, so a restart of beat does not put an archive off; it is due by the newest archive.
    "backups-archive-panel": {"task": "backups.archive_panel", "schedule": 60 * 60},
    # A reading that waited in the queue longer than an interval is stale: the next one replaces it.
    "servers-monitor": {
        "task": "servers.monitor",
        "schedule": MONITOR_INTERVAL,
        "options": {"expires": MONITOR_INTERVAL},
    },
    "servers-check-russia": {
        "task": "servers.check_russia",
        "schedule": RUSSIA_CHECK_INTERVAL,
        "options": {"expires": RUSSIA_CHECK_INTERVAL},
    },
    # Quarantines start and end by the verdicts of the Russia check, so as often as it runs.
    "groups-quarantine": {
        "task": "groups.quarantine",
        "schedule": RUSSIA_CHECK_INTERVAL,
        "options": {"expires": RUSSIA_CHECK_INTERVAL},
    },
    "notifications-warn-expiring": {"task": "notifications.warn_expiring", "schedule": 60 * 60},
    # As often as the limits: a user hears before the keys go off, not after.
    "notifications-warn-traffic": {
        "task": "notifications.warn_traffic",
        "schedule": TRAFFIC_INTERVAL,
    },
    # As often as traffic is read: a new key is seen in use no sooner.
    "notifications-tell-first-connections": {
        "task": "notifications.tell_first_connections",
        "schedule": TRAFFIC_INTERVAL,
    },
    "notifications-recover-stuck": {"task": "notifications.recover_stuck", "schedule": 10 * 60},
    "servers-thin-history": {"task": "servers.thin_history", "schedule": 60 * 60},
    # Hourly, so a restart of beat does not put a check off; each server is due by its report.
    "servers-check-stealth": {"task": "servers.check_stealth", "schedule": 60 * 60},
    "relays-thin-history": {"task": "relays.thin_history", "schedule": 60 * 60},
    # Hourly, so a restart of beat does not put the daily update off; each list is due once a
    # day, a failed one at the next run.
    "netlists-update": {"task": "netlists.update", "schedule": 60 * 60},
    "operations-prune": {"task": "operations.prune", "schedule": 24 * 60 * 60},
    "notifications-prune": {"task": "notifications.prune", "schedule": 24 * 60 * 60},
    "audit-prune-api-calls": {"task": "audit.prune_api_calls", "schedule": 24 * 60 * 60},
    # Servers added before the cloud metadata block, or closed by an older script of it.
    "protocols-metadata-catch-up": {"task": "protocols.metadata_catch_up", "schedule": 60 * 60},
    # Servers whose exit address rule was written by an older script.
    "protocols-exit-address-catch-up": {
        "task": "protocols.exit_address_catch_up",
        "schedule": 60 * 60,
    },
    "protocols-prune-speed-results": {
        "task": "protocols.prune_speed_results",
        "schedule": 24 * 60 * 60,
    },
    "traffic-roll-up": {"task": "traffic.roll_up", "schedule": 24 * 60 * 60},
    "guides-refresh-release": {"task": "guides.refresh_release", "schedule": 6 * 60 * 60},
    "guides-check-materials": {"task": "guides.check_materials", "schedule": 7 * 24 * 60 * 60},
    "updates-check-release": {"task": "updates.check_release", "schedule": UPDATE_CHECK_INTERVAL},
    "billing-expire-orders": {"task": "billing.expire_orders", "schedule": 60 * 60},
    # Hourly: the report goes in the first run after its hour, once a day or a week.
    "dashboard-send-reports": {"task": "dashboard.send_reports", "schedule": 60 * 60},
}
# An order not paid this long after checkout is marked expired; a payment that still arrives
# counts all the same.
ORDER_EXPIRES_AFTER = timedelta(hours=env.int("ORDER_EXPIRES_HOURS", default=24))
# Notification delivery: seconds to wait for a channel, attempts, delay before the second attempt
# (it doubles with every next one).
NOTIFICATION_TIMEOUT = 10
NOTIFICATION_MAX_ATTEMPTS = 5
NOTIFICATION_RETRY_DELAY = 30
# A delivery still "sending" this long after it was taken lost its worker: it is sent again.
NOTIFICATION_STUCK_AFTER = timedelta(minutes=10)
# Chat messages of one user within this time make one notification, sent when it ends.
NOTIFICATION_JOIN_WINDOW = timedelta(minutes=2)
# An answer of support the user neither read nor answered this long reminds them in their own
# channel.
SUPPORT_REMINDER_DELAY = timedelta(minutes=2)
# Users hear that their access ends this long before the end.
ACCESS_EXPIRY_NOTICE = timedelta(days=3)
# A server check warns when less disk space than this is free (bytes).
SERVER_MIN_FREE_DISK = 1024**3
# Seconds after which a waiting or running operation counts as interrupted and can be retried.
OPERATION_TIMEOUT = env.int("OPERATION_TIMEOUT", default=3600)

# Amnezia app downloads (guides). The token is optional and only raises the GitHub API limit.
GITHUB_TOKEN = env.str("GITHUB_TOKEN", default="")
GITHUB_TIMEOUT = 10
# A proxy for the requests to api.github.com (the app release and the panel update check), like
# TELEGRAM_PROXY.
GITHUB_PROXY = env.str("GITHUB_PROXY", default="")
# Beat asks GitHub every 6 hours (guides-refresh-release); pages read the cache or the database.
RELEASES_CACHE_TIMEOUT = 6 * 60 * 60
# Seconds to wait for a useful material link in the weekly check (guides-check-materials).
MATERIALS_CHECK_TIMEOUT = 15
# A proxy for that check, like TELEGRAM_PROXY: blocked sites do not count as broken links.
MATERIALS_PROXY = env.str("MATERIALS_PROXY", default="")
AMNEZIA_APP_STORE_URL = env.str(
    "AMNEZIA_APP_STORE_URL", default="https://apps.apple.com/app/id1600529900"
)
AMNEZIA_GOOGLE_PLAY_URL = env.str(
    "AMNEZIA_GOOGLE_PLAY_URL",
    default="https://play.google.com/store/apps/details?id=org.amnezia.vpn",
)

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

FORM_RENDERER = "config.forms.FormRenderer"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
