"""Closed OAuth 2.0 and Streamable HTTP MCP vocabularies and budgets."""

from enum import IntEnum, StrEnum


class OAuthMcpBudgetEnum(IntEnum):
    """Time and token lifetime budgets for OAuth 2.0 and MCP flows."""

    ACCESS_TOKEN_TTL_SECONDS = 86_400
    REFRESH_TOKEN_TTL_SECONDS = 30 * 86_400
    STALE_CLIENT_TTL_SECONDS = 7 * 86_400
    AUTH_CODE_TTL_SECONDS = 600
    AUTH_CODE_TTL_MS = 600_000
    CLIENT_ID_TOKEN_BYTES = 16
    SECRET_TOKEN_BYTES = 32
    AUTH_CODE_TOKEN_BYTES = 32
    BEARER_TOKEN_BYTES = 32


class OAuthRateLimitBudgetEnum(IntEnum):
    """Fixed-window request limits and window duration for public OAuth 2.0 and MCP routes."""

    REGISTER_LIMIT = 20
    AUTHORIZE_LIMIT = 60
    TOKEN_LIMIT = 60
    MCP_POST_LIMIT = 180
    WINDOW_SECONDS = 60
    SUBJECT_DIGEST_HEX_LENGTH = 32


class OAuthRedisKeyEnum(StrEnum):
    """Canonical logical Redis key prefixes for OAuth PKCE codes and public rate-limit buckets."""

    PKCE_CODE_PREFIX = "oauth:pkce:"
    RATE_LIMIT_REGISTER_PREFIX = "oauth:register:"
    RATE_LIMIT_AUTHORIZE_PREFIX = "oauth:authorize:"
    RATE_LIMIT_TOKEN_PREFIX = "oauth:token:"  # noqa: S105 - Redis key prefix, not a credential
    RATE_LIMIT_MCP_PREFIX = "mcp:post:"


class OAuthClientAuthMethodEnum(StrEnum):
    """Supported OAuth 2.0 token endpoint client authentication methods."""

    NONE = "none"
    CLIENT_SECRET_POST = "client_secret_post"  # noqa: S105 - OAuth RFC wire value, not a credential
    CLIENT_SECRET_BASIC = "client_secret_basic"  # noqa: S105 - OAuth RFC wire value, not a credential


CONFIDENTIAL_AUTH_METHODS: tuple[OAuthClientAuthMethodEnum, ...] = (
    OAuthClientAuthMethodEnum.CLIENT_SECRET_POST,
    OAuthClientAuthMethodEnum.CLIENT_SECRET_BASIC,
)
SUPPORTED_AUTH_METHODS: tuple[OAuthClientAuthMethodEnum, ...] = (
    OAuthClientAuthMethodEnum.NONE,
    *CONFIDENTIAL_AUTH_METHODS,
)


class OAuthTokenKindEnum(StrEnum):
    """Persisted OAuth token categories in SQLite storage."""

    ACCESS = "access"
    REFRESH = "refresh"


class OAuthGrantTypeEnum(StrEnum):
    """Supported OAuth 2.0 grant types."""

    AUTHORIZATION_CODE = "authorization_code"
    CLIENT_CREDENTIALS = "client_credentials"
    REFRESH_TOKEN = "refresh_token"  # noqa: S105 - OAuth RFC wire value, not a credential


class OAuthPkceMethodEnum(StrEnum):
    """Supported OAuth 2.0 PKCE code challenge methods."""

    S256 = "S256"
    PLAIN = "plain"


class McpScopeEnum(StrEnum):
    """Supported OAuth 2.0 scopes for the Streamable HTTP MCP resource."""

    TOOLS = "mcp:tools"
    READ = "mcp:read"
    WRITE = "mcp:write"


MCP_SCOPES: tuple[str, ...] = tuple(scope.value for scope in McpScopeEnum)


class McpProtocolVersionEnum(StrEnum):
    """Supported Streamable HTTP MCP protocol versions."""

    V_2024_11_05 = "2024-11-05"
    V_2025_03_26 = "2025-03-26"
    V_2025_06_18 = "2025-06-18"


MCP_PROTOCOL_VERSION = McpProtocolVersionEnum.V_2025_03_26.value
MCP_SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = tuple(
    ver.value for ver in McpProtocolVersionEnum
)


class McpRpcMethodEnum(StrEnum):
    """JSON-RPC 2.0 method names supported by the Streamable HTTP MCP endpoint."""

    INITIALIZE = "initialize"
    NOTIFICATIONS_INITIALIZED = "notifications/initialized"
    PING = "ping"
    TOOLS_LIST = "tools/list"
    TOOLS_CALL = "tools/call"


class McpJsonRpcErrorCodeEnum(IntEnum):
    """Standard JSON-RPC 2.0 error codes."""

    PARSE_ERROR = -32700
    INVALID_REQUEST = -32600
    METHOD_NOT_FOUND = -32601
    INVALID_PARAMS = -32602


class HeterarchyMcpToolNameEnum(StrEnum):
    """Tool names exposed by the Heterarchy Gateway Streamable HTTP MCP server."""

    STATUS = "heterarchy_status"
    LIST_TEAMS = "heterarchy_list_teams"
    LIST_SKILL_PACKAGES = "heterarchy_list_skill_packages"
    LIST_SCHEDULES = "heterarchy_list_schedules"
    CREATE_SCHEDULE = "heterarchy_create_schedule"
    UPDATE_SCHEDULE = "heterarchy_update_schedule"
    DELETE_SCHEDULE = "heterarchy_delete_schedule"
    RUN_SCHEDULE_NOW = "heterarchy_run_schedule_now"
    BROKER_STATUS = "heterarchy_broker_status"
    LIST_ORGANIZATIONS = "heterarchy_list_organizations"
    GET_ORGANIZATION_LEDGER = "heterarchy_get_organization_ledger"
    LIST_TEAM_MISSIONS = "heterarchy_list_team_missions"
    GET_TEAM_MISSION = "heterarchy_get_team_mission"
    GET_TEAM_GOVERNANCE = "heterarchy_get_team_governance"
    GET_TEAM_MOTION = "heterarchy_get_team_motion"
    GET_TEAM_SUCCESSOR_SELECTION = "heterarchy_get_team_successor_selection"
    LIST_INSTALLED_SKILLS = "heterarchy_list_installed_skills"
    LIST_AGENT_PROFILES = "heterarchy_list_agent_profiles"
    CREATE_AGENT_PROFILE = "heterarchy_create_agent_profile"
    UPDATE_AGENT_PROFILE = "heterarchy_update_agent_profile"
    CREATE_ORGANIZATION = "heterarchy_create_organization"
    DELETE_ORGANIZATION = "heterarchy_delete_organization"
    CREATE_ORGANIZATION_TEAM = "heterarchy_create_organization_team"
    ADD_ORGANIZATION_TEAM_MEMBER = "heterarchy_add_organization_team_member"
    DELETE_ORGANIZATION_TEAM = "heterarchy_delete_organization_team"
    STOP_ORGANIZATION_TEAM = "heterarchy_stop_organization_team"
    STOP_ORGANIZATION = "heterarchy_stop_organization"
    LIST_TEAM_PRESETS = "heterarchy_list_team_presets"
    SAVE_TEAM_PRESET = "heterarchy_save_team_preset"
    DELETE_TEAM_PRESET = "heterarchy_delete_team_preset"
    APPLY_TEAM_PRESET = "heterarchy_apply_team_preset"
    LIST_DAG_RUN_RECORDS = "heterarchy_list_dag_runs"
    STOP_DAG_RUN = "heterarchy_stop_dag_run"
    DELETE_DAG_RUN_RECORDS = "heterarchy_delete_dag_runs"
    LIST_DISCUSSION_RECORDS = "heterarchy_list_discussions"
    STOP_DISCUSSION = "heterarchy_stop_discussion"
    DELETE_DISCUSSION_RECORDS = "heterarchy_delete_discussions"
    LIST_ITEM_FOLDERS = "heterarchy_list_item_folders"
    CREATE_ITEM_FOLDER = "heterarchy_create_item_folder"
    RENAME_ITEM_FOLDER = "heterarchy_rename_item_folder"
    DELETE_ITEM_FOLDER = "heterarchy_delete_item_folder"
    MOVE_ITEMS_TO_FOLDER = "heterarchy_move_items_to_folder"
