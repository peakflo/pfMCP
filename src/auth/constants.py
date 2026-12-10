# Service name mapping from MCP to Nango
# This maps the service names used in MCP to their equivalents in Nango

AUTH_TYPE_OAUTH2 = "oauth2"
AUTH_TYPE_API_KEY = "API_KEY"
AUTH_TYPE_TBA = "tba"
AUTH_TYPE_UNAUTHENTICATED = "unauthenticated"

SERVICE_NAME_MAP = {
    # Google services
    "gsheets": {"nango_service_name": "google-sheet", "auth_type": AUTH_TYPE_OAUTH2},
    "gcalendar": {
        "nango_service_name": "google-calendar",
        "auth_type": AUTH_TYPE_OAUTH2,
    },
    "gmail": {"nango_service_name": "google-mail", "auth_type": AUTH_TYPE_OAUTH2},
    "gdocs": {"nango_service_name": "google-docs", "auth_type": AUTH_TYPE_OAUTH2},
    "gdrive": {"nango_service_name": "google-drive", "auth_type": AUTH_TYPE_OAUTH2},
    "gmaps": {"nango_service_name": "google", "auth_type": AUTH_TYPE_OAUTH2},
    "gmeet": {"nango_service_name": "google", "auth_type": AUTH_TYPE_OAUTH2},
    "firestore": {
        "nango_service_name": "google-firestore",
        "auth_type": AUTH_TYPE_OAUTH2,
    },
    "bigquery": {
        "nango_service_name": "google",
        "auth_type": AUTH_TYPE_OAUTH2,
    },
    "notion": {"nango_service_name": "notion", "auth_type": AUTH_TYPE_OAUTH2},
    "tldv": {"nango_service_name": "tldv", "auth_type": AUTH_TYPE_API_KEY},
    "peakflo": {
        "nango_service_name": "peakflo",
        "auth_type": AUTH_TYPE_API_KEY,
    },
    "peakflo-api-key": {
        "nango_service_name": "peakflo-api-key",
        "auth_type": AUTH_TYPE_API_KEY,
    },
    "netsuite": {
        "nango_service_name": "netsuite-tba",
        "auth_type": AUTH_TYPE_TBA,
    },
    "xero": {
        "nango_service_name": "xero",
        "auth_type": AUTH_TYPE_OAUTH2,
    },
    # Google Search Console
    "gsc": {
        "nango_service_name": "google-search-console",
        "auth_type": AUTH_TYPE_OAUTH2,
    },
    # Google Analytics 4
    "ga4": {
        "nango_service_name": "google-analytics",
        "auth_type": AUTH_TYPE_OAUTH2,
    },
    "zendesk": {
        "nango_service_name": "zendesk",
        "auth_type": AUTH_TYPE_OAUTH2,
    },
    # Slack user-level token integration (xoxp- tokens for posting as the user)
    "slack-user": {
        "nango_service_name": "slack-user",
        "auth_type": AUTH_TYPE_OAUTH2,
    },
    # Telegram Bot API: Nango built-in "telegram" provider, apiKey is the
    # bot token from @BotFather.
    "telegram": {
        "nango_service_name": "telegram",
        "auth_type": AUTH_TYPE_API_KEY,
    },
    # SAP Business One Service Layer: Nango built-in "sap-business-one"
    # provider (TWO_STEP). The server calls the Nango proxy, which logs in and
    # sends the session cookie, so it never reads these credentials itself.
    "sap-business-one": {
        "nango_service_name": "sap-business-one",
    },
    # # Add more mappings as needed
}
