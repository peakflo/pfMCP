"""Command policy for the private Google Cloud CLI tools.

Google's remote Cloud CLI server marks every command as destructive. These
rules decide which commands we offer as reads, pin each command to the bound
project and reject flags that change identity or credentials. Google IAM on
the customer's service account still decides what actually runs.
"""

import re
import shlex

# Read verbs. The verb is the last word of the gcloud command path.
READ_VERBS = frozenset({"list", "describe", "read", "get-iam-policy", "ls"})

# Top-level gcloud groups offered for reads.
READ_GROUPS = frozenset(
    {
        "app",
        "artifacts",
        "builds",
        "compute",
        "container",
        "dns",
        "firestore",
        "functions",
        "iam",
        "logging",
        "monitoring",
        "projects",
        "pubsub",
        "redis",
        "run",
        "scheduler",
        "secrets",
        "services",
        "sql",
        "storage",
        "tasks",
    }
)

# Never allowed, even through the write tool. Google already blocks most of
# these; listing them here gives a clear reason and survives list changes.
BLOCKED_PREFIXES = (
    ("auth",),
    ("config",),
    ("billing",),
    ("components",),
    ("docker",),
    ("feedback",),
    ("info",),
    ("init",),
    ("meta",),
    ("survey",),
    ("app", "deploy"),
    ("app", "instances", "ssh"),
    ("compute", "ssh"),
    ("compute", "scp"),
    ("compute", "connect-to-serial-port"),
    ("container", "clusters", "get-credentials"),
    ("iam", "service-accounts"),
    ("logging", "tail"),
    # Organization and folder commands act outside the connected project.
    ("organizations",),
    ("resource-manager",),
    ("run", "services", "proxy"),
    ("secrets", "versions", "access"),
    ("sql", "connect"),
    ("sql", "generate-login-token"),
)

# Flags that change identity, credentials, configuration or the target project.
BLOCKED_FLAGS = frozenset(
    {
        "--access-token-file",
        "--account",
        "--billing-project",
        "--configuration",
        "--credential-file-override",
        "--flags-file",
        "--folder",
        "--impersonate-service-account",
        "--organization",
        "--project",
    }
)

# Words that only appear in commands that change or connect to something.
# A read command's group must not contain any of them, so a resource named
# `list` cannot turn `run services delete list` into a read.
MUTATING_WORDS = frozenset(
    {
        "abandon",
        "ack",
        "acknowledge",
        "activate",
        "add",
        "apply",
        "attach",
        "call",
        "cancel",
        "clone",
        "connect",
        "cp",
        "create",
        "delete",
        "deploy",
        "detach",
        "disable",
        "enable",
        "execute",
        "export",
        "failover",
        "import",
        "invoke",
        "migrate",
        "modify",
        "move",
        "mv",
        "patch",
        "pause",
        "promote",
        "publish",
        "pull",
        "purge",
        "remove",
        "replace",
        "reset",
        "resize",
        "restart",
        "restore",
        "resume",
        "rm",
        "rollback",
        "rotate",
        "rsync",
        "run",
        "scp",
        "seek",
        "set",
        "sign",
        "ssh",
        "start",
        "stop",
        "submit",
        "suspend",
        "tail",
        "truncate",
        "undelete",
        "update",
        "upload",
        "access",
    }
)
MUTATING_PREFIXES = ("add-", "remove-", "set-", "update-", "create-", "delete-")

BQ_READ_COMMANDS = frozenset({"ls", "show", "head", "query"})
BQ_BLOCKED_FLAGS = frozenset(
    {
        "--api",
        "--apilog",
        "--bigqueryrc",
        "--credential_file",
        "--discovery_file",
        "--project_id",
        "--quota_project_id",
        "--service_account",
        "--service_account_credential_file",
        "--service_account_private_key_file",
    }
)

MAX_COMMAND_LENGTH = 4000
DEFAULT_LOG_LIMIT = 100
MAX_LOG_LIMIT = 1000
DEFAULT_HEAD_ROWS = 20
MAX_HEAD_ROWS = 100


class PolicyError(ValueError):
    """A command our policy refuses. The message is safe to show the agent."""


def _split(command: object, program: str) -> list[str]:
    if not isinstance(command, str) or not command.strip():
        raise PolicyError("Provide the full command as a single string.")
    if len(command) > MAX_COMMAND_LENGTH or "\n" in command or "\r" in command:
        raise PolicyError("Send one command on a single line.")
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError as error:
        raise PolicyError("The command has unbalanced quotes.") from error
    # punctuation_chars turns unquoted shell operators into their own tokens.
    if any(token and set(token) <= set("();<>|&") for token in tokens):
        raise PolicyError("Pipes, redirects and command chaining are not supported.")
    if not tokens or tokens[0] != program:
        raise PolicyError(f"The command must start with `{program}`.")
    return tokens[1:]


def _flag_name(token: str) -> str:
    return token.split("=", 1)[0]


def _check_flags(tokens: list[str], blocked: frozenset) -> None:
    for token in tokens:
        if token.startswith("-") and _flag_name(token) in blocked:
            raise PolicyError(
                f"`{_flag_name(token)}` is set by the connection and cannot be used."
            )


def _gcloud_path(tokens: list[str]) -> list[str]:
    """Return the leading words before the first flag."""
    path = []
    for token in tokens:
        if token.startswith("-"):
            break
        path.append(token)
    return path


def _starts_with(path: list[str], prefix: tuple) -> bool:
    return tuple(path[: len(prefix)]) == prefix


# A full resource name such as projects/other/topics/t, anywhere in an
# argument or flag value. --project pins only the default project.
_PROJECT_REFERENCE = re.compile(r"(?<![A-Za-z0-9_-])projects/([^/\s\"'=,]+)")


def _check_project_references(tokens: list[str], project: str) -> None:
    for token in tokens:
        for name in _PROJECT_REFERENCE.findall(token):
            if name != project:
                raise PolicyError("Only the connected project can be used.")


def gcloud_command(command: object, project: str, *, write: bool) -> str:
    """Validate a gcloud command and return it pinned to `project`."""
    tokens = _split(command, "gcloud")
    path = _gcloud_path(tokens)
    if not path:
        raise PolicyError(
            "Name a gcloud command, for example `gcloud run services list`."
        )
    if path[0] in ("alpha", "beta", "preview"):
        raise PolicyError("alpha, beta and preview commands are not supported.")
    for prefix in BLOCKED_PREFIXES:
        if _starts_with(path, prefix):
            raise PolicyError(f"`gcloud {' '.join(prefix)}` is not allowed.")
    _check_flags(tokens, BLOCKED_FLAGS)
    _check_project_references(tokens, project)
    # `gcloud projects <verb> ID` names its target positionally, so the
    # appended --project flag would not pin it.
    if path[0] == "projects" and len(path) > 2 and path[2] != project:
        raise PolicyError("Only the connected project can be used.")
    if not write:
        if path[0] not in READ_GROUPS:
            raise PolicyError(f"`gcloud {path[0]}` is not offered for reads.")
        verb = next((word for word in path[1:] if word in READ_VERBS), None)
        if verb is None:
            raise PolicyError(
                "Only list, describe, read, ls and get-iam-policy commands are "
                "read-only. Use gcloud_run for other commands if the connection "
                "allows writes."
            )
        # Everything before the verb is the command group. It must be plain
        # words, so a resource named `list` cannot smuggle in another verb.
        group = path[: path.index(verb)]
        if any(
            not word.replace("-", "").isalnum()
            or word != word.lower()
            or (
                i > 0 and (word in MUTATING_WORDS or word.startswith(MUTATING_PREFIXES))
            )
            for i, word in enumerate(group)
        ):
            raise PolicyError("This command changes resources. Use gcloud_run.")
        if verb == "read":
            tokens = _limit(tokens)
    if not any(_flag_name(token) == "--format" for token in tokens):
        tokens.append("--format=json")
    tokens.append(f"--project={project}")
    return shlex.join(["gcloud", *tokens])


def _limit(tokens: list[str]) -> list[str]:
    out = []
    seen = False
    for token in tokens:
        if _flag_name(token) == "--limit":
            seen = True
            try:
                value = int(token.split("=", 1)[1])
            except (IndexError, ValueError) as error:
                raise PolicyError("Write the limit as `--limit=N`.") from error
            token = f"--limit={max(1, min(value, MAX_LOG_LIMIT))}"
        out.append(token)
    if not seen:
        out.append(f"--limit={DEFAULT_LOG_LIMIT}")
    return out


def bq_command(command: object, project: str) -> str:
    """Validate a read-only bq command and return it pinned to `project`."""
    tokens = _split(command, "bq")
    _check_flags(tokens, BQ_BLOCKED_FLAGS)
    index = next(
        (i for i, token in enumerate(tokens) if not token.startswith("-")), None
    )
    if index is None:
        raise PolicyError("Name a bq command, for example `bq ls`.")
    name = tokens[index]
    if name not in BQ_READ_COMMANDS:
        raise PolicyError("Only bq ls, show, head and query --dry_run are read-only.")
    if name != "query":
        # References are [project:]dataset[.table]; --project_id only sets
        # the default, so an explicit project prefix must be the bound one.
        for token in tokens[index + 1 :]:
            if not token.startswith("-") and ":" in token:
                if token.rsplit(":", 1)[0] != project:
                    raise PolicyError("Only the connected project can be used.")
    if name == "query":
        dry = [t for t in tokens if _flag_name(t) in ("--dry_run", "--nodry_run")]
        if dry != ["--dry_run"] and dry != ["--dry_run=true"]:
            raise PolicyError(
                "bq query is offered only with --dry_run. Use the BigQuery "
                "connection to run queries with its cost limit."
            )
    if name == "head":
        rows = [t for t in tokens if _flag_name(t) in ("--max_rows", "-n")]
        if not rows:
            tokens.append(f"--max_rows={DEFAULT_HEAD_ROWS}")
        else:
            try:
                value = int(rows[0].split("=", 1)[1])
            except (IndexError, ValueError) as error:
                raise PolicyError("Write the row limit as `--max_rows=N`.") from error
            if len(rows) > 1 or value > MAX_HEAD_ROWS or value < 1:
                raise PolicyError(f"bq head reads at most {MAX_HEAD_ROWS} rows.")
    # bq global flags go before the command name.
    pinned = [f"--project_id={project}"]
    if not any(_flag_name(t) == "--format" for t in tokens):
        pinned.append("--format=json")
    return shlex.join(["bq", *pinned, *tokens])
