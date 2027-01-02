"""Config file schemas.

Each config file is one model. Every field has a default and a description: the description feeds the comment block
written into new config files, the settings forms and `thimbleby config show`.
"""

from __future__ import annotations

import math
import re
import string
from datetime import date
from typing import Any, ClassVar, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationInfo, field_validator, model_validator

from engine.config import fill_ins
from engine.due_phrases import DEFAULT_PHRASE_WORDS
from engine.extract.core import PDF_BLANK_PAGES, PDF_MAX_MB, PDF_PAGE_MAX_MB
from engine.scan_limits import SCAN_MAX_CHARS, TERM_SCAN_SECONDS
from engine.secrets import SecretHint

MAIL_IMPORT_MAX_DAYS = 14  # the furthest back the first onboarding import of mail may reach
MAIL_IMPORT_MAX_ITEMS = 500  # the most mail messages that first import hands in
MAIL_HISTORY_MAX_DAYS = 3650  # the furthest a stored reach or an authorized historical read may name


class ConfigModel(BaseModel):
    """Base for config models: unknown keys are errors, so a typo never silently does nothing."""

    model_config = ConfigDict(extra="forbid", validate_default=True)


class FileModel(ConfigModel):
    """Base for a whole config file."""

    version: int = Field(1, description="Format version of this file. Older files are migrated at start.")


# ---- config/workspace.yaml -------------------------------------------------------------------------------------------


class UserSettings(ConfigModel):
    person: str | None = Field(
        None,
        description="Your own person record id, e.g. PER-1. Your name and other names live on that record only.",
        json_schema_extra={"choices": "people"},
    )
    timezone: str = Field(
        "UTC",
        description="The time zone your own dates and times are read and shown in. Pick the city nearest you.",
        json_schema_extra={"choices": "time_zones"},
    )
    accounts: list[str] = Field(
        default_factory=list,
        description="The names you sign in or edit under on watched sources, so a change made under one reads as your "
        "own work. The app's own names go under our accounts, which are kept apart from these.",
    )


class SideWords(ConfigModel):
    personal: list[str] = Field(
        default_factory=list,
        description="Words or phrases that mean something is about your own life (a family name, a club, a street), "
        "matched as whole words whatever their case. They place an item only when what it says has words of just "
        "one side.",
    )
    business: list[str] = Field(
        default_factory=list,
        description="Words or phrases that mean something is about your business or job (a product, a client, a "
        "team), matched as whole words whatever their case. They place an item only when what it says has words of "
        "just one side.",
    )


class SideEntry(ConfigModel):
    hours: Literal["working", "any"] = Field(
        "working",
        description="When what the assistant adds to Today on its own for this side may appear: only in your working "
        "hours (outside quiet hours), or at any time outside quiet hours.",
    )
    project: str = Field(
        "",
        min_length=1,
        description="The top-level project that holds this side of the person's work: everything under it is on it.",
    )
    kind: Literal["job", "business"] = Field(
        "business",
        description="What the side is: a job (the person works for someone) or a business (their own).",
    )
    data_level: Literal["open", "internal", "restricted"] = Field(
        "internal",
        description="How sensitive what this side's mailboxes and calendars hold is: a connection that serves only "
        "this side takes this level (the most private of them when it serves several), unless the connection sets "
        "its own. Its items go only to AI accounts allowed this level.",
    )


class ProjectSettings(ConfigModel):
    summary_max_lines: int = Field(
        3,
        ge=1,
        le=50,
        description="The most lines a project's summary may have. A summary says where the project stands; what was "
        "found goes to facts, and a longer one is returned to the assistant to shorten.",
    )
    completed_status: str = Field(
        "Done",
        description="The project status that means a project is finished. Projects with it are listed under "
        "Completed at the bottom of the projects list, with everything about them kept; nothing is removed.",
        json_schema_extra={"choices": "project_status"},
    )
    quiet_weeks: int = Field(
        4,
        ge=1,
        le=52,
        description="How many weeks a project can go with no change before the projects list says so beside its "
        "status. "
        "A status that says all is well, shown beside overdue to-dos, a project quiet this long or a target day "
        "that has passed, is marked with a warning and the reasons, and offers Update status.",
    )
    personal: str | None = Field(
        None,
        description="The project that holds the person's own life (family, home, friends): what names only people on "
        "the personal side, and, while no business is set, everything filed under no project, goes there. Made when "
        "the workspace is set up; empty means none, and items stay unfiled.",
        json_schema_extra={"choices": "sides"},
    )
    business: str | None = Field(
        None,
        description="The older form of the sides list, for one business or job: read as one entry of kind business in "
        "the sides list, whatever else that holds. Use the sides list instead.",
        json_schema_extra={"choices": "sides"},
    )
    personal_data_level: Literal["open", "internal", "restricted"] = Field(
        "restricted",
        description="How sensitive what the person's own life holds is: a connection that serves the personal project "
        "takes this level (the most private of the sides it serves), unless the connection sets its own. The default "
        "is the most private level there is.",
    )
    personal_hours: Literal["working", "any"] = Field(
        "any",
        description="When what the assistant adds to Today on its own for your own life may appear: at any time "
        "outside quiet hours, or only in your working hours.",
    )
    sides: list[SideEntry] = Field(
        default_factory=list,
        description="The sides of the person's work beside their own life (the personal project): each a top-level "
        "project, with what it is (a job or a business). What names only people on one side is filed under it, and "
        "what can't be placed asks which side it belongs to. Empty means no other side, and everything unplaced goes "
        "to the personal project.",
    )
    side_words: SideWords = Field(
        default_factory=SideWords,
        description="Words that place an item on a side when the people it names don't: the names of the projects "
        "on each side always count, and these add to them. Used only when you have a side beside your own life; the "
        "business words apply when you have exactly one.",
    )

    @model_validator(mode="after")
    def _read_the_older_business_as_a_side(self) -> ProjectSettings:
        """The older single `business` is the first entry of the sides list, with no file rewritten."""
        if self.business and all(entry.project != self.business for entry in self.sides):
            self.sides = [SideEntry(project=self.business, kind="business"), *self.sides]
        return self


class ToolSettings(ConfigModel):
    timeout_seconds: float = Field(120, gt=0, description="How long a plugin's program may run if it sets no limit.")
    max_timeout_seconds: float = Field(
        1800, gt=0, description="The longest any program may run; plugins can't ask more."
    )
    probe_timeout_seconds: float = Field(10, gt=0, description="How long a program's version check may take.")
    output_kb: int = Field(512, gt=0, description="How much of a program's output and error stream is kept, in KB.")
    collect_file_mb: float = Field(25, gt=0, description="Largest file a program wrote that is returned to the plugin.")
    collect_total_mb: float = Field(100, gt=0, description="Most a program's returned files may add up to, in MB.")


class ActionSettings(ConfigModel):
    keep_minutes: float = Field(60, gt=0, description="How long a reviewed proposal waits for the person's go.")
    preview_mb: float = Field(5, gt=0, description="Largest single preview an action may show, in MB.")
    max_previews: int = Field(20, ge=0, description="Most previews one action may show.")
    max_items: int = Field(
        2000, ge=0, description="Most items one action may offer to keep or drop (a long file gives many)."
    )
    max_requests: int = Field(
        100, ge=0, description="Most pieces of follow-up work one action may queue for the assistant at once."
    )


class JobSettings(ConfigModel):
    enabled: bool = Field(True, description="Off: the job doesn't run.")
    every_minutes: int | None = Field(None, ge=5, description="How often it runs; unset means the plugin's default.")


class CatalogSettings(ConfigModel):
    enabled: bool = Field(
        True,
        description="List the add-ons the catalogs offer on the Add-ons screen. Off hides the catalogs and what they "
        "list.",
    )
    shipped_feed: bool = Field(
        True,
        description="Read the app's own catalog feed, which the maintainers set. Turn it off for a closed network or "
        "to try your own catalog alone.",
        json_schema_extra={"enabled_by": "enabled"},
    )
    feeds: list[str] = Field(
        default_factory=list,
        description="More catalog feeds to read, as https addresses (a team's own, say).",
        json_schema_extra={"enabled_by": "enabled"},
    )
    keys: list[str] = Field(
        default_factory=list,
        description="Public keys (base64 text) that may sign a catalog feed you added. A feed is used only when the "
        "signature kept beside it (its address with .sig added) verifies against one of them.",
        json_schema_extra={"enabled_by": "enabled", "advanced": True},
    )
    own_feeds: list[str] = Field(
        default_factory=list,
        description="Catalog feeds, by address, that are your own and may be used without a signature. Each of their "
        "add-ons is shown as not signed. A feed with a wrong signature is refused either way.",
        json_schema_extra={"enabled_by": "enabled", "advanced": True},
    )
    refresh_hours: int = Field(
        24,
        ge=1,
        le=720,
        description="How old the kept copy of a feed may be before opening the screen reads it again.",
        json_schema_extra={"enabled_by": "enabled"},
    )
    refused_retry_minutes: int = Field(
        10,
        ge=1,
        le=1440,
        description="How many minutes after a newer copy of a feed couldn't be checked the app reads it again; the "
        "copy kept earlier is shown meanwhile.",
        json_schema_extra={"enabled_by": "enabled", "advanced": True},
    )
    release_tokens: dict[str, str] = Field(
        default_factory=dict,
        description=SecretHint(
            "Read tokens for hosts that keep private packs' release files, by host name, as references "
            "(env:NAME or file:/path, never the token itself); sent only to that host when installing."
        ),
        json_schema_extra={"advanced": True, "screen_edit": True},
    )

    @field_validator("release_tokens")
    @classmethod
    def _references(cls, value: dict[str, str]) -> dict[str, str]:
        for host, ref in value.items():
            if not str(ref).startswith(("env:", "file:")):
                raise ValueError(f"{host}: a read token is a reference to where it is kept, never the token itself")
        return value

    @field_validator("keys")
    @classmethod
    def _keys(cls, value: list[str]) -> list[str]:
        from engine.catalog_signature import is_public_key

        for key in value:
            if not is_public_key(key):
                raise ValueError("a catalog key is an Ed25519 public key written as base64 text")
        return value

    @field_validator("feeds", "own_feeds")
    @classmethod
    def _https(cls, value: list[str]) -> list[str]:
        for url in value:
            if not url.startswith("https://"):
                raise ValueError(f"{url}: a catalog feed is an https address")
        return value


class PluginSettings(ConfigModel):
    enabled: list[str] = Field(default_factory=list, description="Plugins enabled in this workspace, by name.")
    actions: ActionSettings = Field(
        default_factory=ActionSettings, description="How person actions from plugins are reviewed."
    )
    tools: ToolSettings = Field(
        default_factory=ToolSettings,
        description="Limits on the outside programs plugins run (where they are found is set per computer, not here).",
    )
    preview_seconds: float = Field(
        10,
        gt=0,
        le=600,
        description="How long a preview beside a plugin's data form may take. One that takes longer says so beside the "
        "form; the save is never held up.",
        json_schema_extra={"advanced": True},
    )
    jobs: dict[str, JobSettings] = Field(
        default_factory=dict, description="Plugins' scheduled work, by job name: on or off, and how often."
    )
    secrets: dict[str, dict[str, str]] = Field(
        default_factory=dict,
        description=SecretHint(
            "Each plugin's secrets, by plugin then secret name, as references (env:NAME or file:/path), "
            "never the secret itself."
        ),
        json_schema_extra={"advanced": True},
    )
    failures_before_off: int = Field(
        3,
        ge=1,
        description="How many separate times a plugin's Today lines, interface items, event handler or job may fail "
        "before it is turned off; each failure is noted on the plugin. A call that only reads or shows (Today lines, "
        "a panel, interface items) is turned off on its own and the plugin keeps running; the person can start "
        "either again.",
    )
    failure_backoff_seconds: int = Field(
        60,
        ge=0,
        le=3600,
        description="How many seconds after a plugin's call failed a failure at the same place counts again; it "
        "doubles with each failure counted, so repeated reads of one fault count once.",
    )
    job_retry_minutes: int = Field(
        10,
        ge=1,
        le=1440,
        description="How many minutes after a plugin's scheduled job failed or found no network it is tried again, or "
        "the job's own interval when that is shorter. Only the first failure in each of the job's intervals counts "
        "toward turning the plugin off.",
    )
    catalog: CatalogSettings = Field(
        default_factory=CatalogSettings, description="Where the Add-ons screen finds packs to tell you about."
    )


class WorkspaceFile(FileModel):
    name: str = Field(
        "Workspace",
        max_length=80,
        description="Shown in the heading of the menu behind your initials, when you point at the logo, and in the "
        "title of its tab. Setup names it after you.",
    )
    assistant_name: str = Field(
        "Reginald",
        max_length=40,
        description="The assistant's display name; the only name people see. Setup offers it to rename.",
    )
    user: UserSettings = Field(default_factory=UserSettings, description="Who you are.")
    owner_format: str = Field(
        "{full_name}",
        description='How an action owner is shown: {full_name} and, if you like, {team}, e.g. "{team} ({full_name})". '
        "An owner with no team is shown by the full name alone.",
        json_schema_extra={"choices": "owner_formats"},
    )
    language: str = Field(
        "en-US",
        pattern=r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$",
        description="The English the assistant writes in for you, with its spelling, punctuation and dates.",
        json_schema_extra={"choices": "languages"},
    )
    project: ProjectSettings = Field(default_factory=ProjectSettings, description="How a project's own record is kept.")
    plugins: PluginSettings = Field(default_factory=PluginSettings, description="Which plugins run in this workspace.")
    contact_kinds: list[str] = Field(
        default_factory=lambda: ["email", "phone", "address"],
        description="The kinds of contact detail a person's record can hold, such as email or phone. A detail the "
        "assistant finds in a signature is offered under one of these, and the person picks from them when adding "
        "someone.",
    )
    phone_min_digits: int = Field(
        7,
        ge=3,
        le=15,
        description="The fewest digits a run of digits, spaces, dashes, dots and brackets in a mail signature needs to "
        "be offered as the sender's phone number (a leading plus sign is allowed). A shorter run is a year, a room or "
        "a house number, not a number to call.",
    )
    our_accounts: list[str] = Field(
        default_factory=list,
        description="The names this app uses on watched sources, so changes the app published read as ours. Your own "
        "names go under your accounts, which are kept apart from these.",
    )
    demo: bool = Field(
        False,
        description="Made-up example data: every screen says so, so nobody mistakes it for real work.",
    )

    @field_validator("contact_kinds")
    @classmethod
    def _kinds_are_words(cls, value: list[str]) -> list[str]:
        kinds = [" ".join(k.split()) for k in value]
        if any(not k for k in kinds):
            raise ValueError("a kind of contact detail can't be blank")
        if len({k.casefold() for k in kinds}) != len(kinds):
            raise ValueError("each kind of contact detail is listed once")
        return kinds

    @field_validator("owner_format")
    @classmethod
    def _owner_format_names_the_person(cls, value: str) -> str:
        fields = {name for _, name, _, _ in string.Formatter().parse(value) if name is not None}
        if "full_name" not in fields or not fill_ins.fits(value, ["full_name", "team"]):
            raise ValueError("write the owner with {full_name}, and {team} if you like, such as {team} ({full_name})")
        return value


# ---- config/server.yaml ----------------------------------------------------------------------------------------------


class ServerFile(FileModel):
    mode: Literal["local", "hosted"] = Field(
        "local",
        description="local: only this computer can reach the app. hosted: runs behind sign-in and deploy checks.",
        json_schema_extra={"advanced": True},
    )
    cookie_max_age_days: int = Field(
        30,
        ge=1,
        le=365,
        description="How many days a browser stays signed in after the person opens the app's own link. After that "
        "the person opens the app again from its icon or launcher. Takes effect the next time the link is opened.",
    )
    log_level: Literal["error", "warning", "info", "debug"] = Field(
        "warning",
        description="How much the app writes to its log file, which you can send with a bug report: error keeps only "
        "failures, warning adds things that went wrong and were handled, info and debug say more. The log never holds "
        "keys, addresses, file paths or the names of your own people and projects. Takes a restart.",
        json_schema_extra={"advanced": True},
    )
    log_max_mb: int = Field(
        5,
        ge=1,
        le=200,
        description="How large, in megabytes, one log file grows before the app starts a new one. Takes a restart.",
        json_schema_extra={"advanced": True},
    )
    log_files: int = Field(
        3,
        ge=1,
        le=50,
        description="How many log files are kept, the newest first; older ones are removed. Takes a restart.",
        json_schema_extra={"advanced": True},
    )
    slow_screen_ms: int = Field(
        3000,
        ge=100,
        le=600000,
        description="How long, in milliseconds, a main screen (Today, To-dos, People, Changes) may take to load. "
        "A screen slower than this three loads in a row becomes a line on Today that offers a report to the "
        "maintainers, and goes after three fast loads. Takes a restart.",
        json_schema_extra={"internal": True},
    )
    host: str = Field("127.0.0.1", description="Address to listen on.", json_schema_extra={"internal": True})
    port: int = Field(8765, ge=1, le=65535, description="Port to listen on.", json_schema_extra={"internal": True})
    port_tries: int = Field(
        20,
        ge=0,
        le=1000,
        description="How many ports after the one above the app tries when another program holds it, from the "
        "installed app or the command line. 0 uses only the one above. Takes a restart.",
        json_schema_extra={"internal": True},
    )
    base_path: str = Field(
        "/",
        description="Path the app is served under, e.g. /admin. Every route and link uses it.",
        json_schema_extra={"advanced": True},
    )
    public_url: str | None = Field(
        None,
        description="The address people use to reach the app. Required when hosted.",
        json_schema_extra={"internal": True},
    )
    secrets_dir: str | None = Field(
        None,
        description="The folder where a hosted install keeps the files its secrets are read from. When hosted, a "
        "setting that reads a secret from a file may name only a file inside this folder; the app refuses to start "
        "otherwise. Empty means the secrets folder inside the workspace's private folder. Local mode reads any file "
        "you name. Takes a restart.",
        json_schema_extra={"advanced": True},
    )
    open_browser: bool = Field(
        False,
        description="Open the app in this computer's browser when it starts (local mode only).",
        json_schema_extra={"advanced": True},
    )
    addons_dir: str | None = Field(
        None,
        description="The folder on this computer where add-ons installed from the Add-ons screen are kept, outside "
        "the app's own program files so updating the app never removes them. Empty means the app's own data place "
        "for this computer's system. Changing it takes a restart.",
        json_schema_extra={"advanced": True},
    )
    new_workspace_addons: list[str] = Field(
        default_factory=list,
        description="The names of installed add-ons a new workspace starts with turned on, so a person's first start "
        "shows them ready to set up with no Add-ons screen and no restart. An installer fills this in; a name that "
        "isn't installed on this computer is skipped. It applies when a workspace is made, never to one that exists.",
        json_schema_extra={"advanced": True},
    )

    @field_validator("base_path")
    @classmethod
    def _base_path_shape(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("must start with /")
        if value != "/" and value.endswith("/"):
            raise ValueError("must not end with / (except the root itself)")
        return value


# ---- config/storage.yaml ---------------------------------------------------------------------------------------------


class ExportSettings(ConfigModel):
    every_minutes: int = Field(
        60,
        ge=1,
        description="How often, in minutes, the readable export in data/ is written and committed while the app runs. "
        "A workspace with no repository is not exported on a schedule.",
    )
    commit: bool = Field(True, description="Commit the export and config to the workspace's git repository.")
    git_timeout_seconds: int = Field(
        60,
        ge=5,
        le=3600,
        description="How many seconds one git call of the export may take before it is stopped and the export counts "
        "as failed.",
    )
    remote: str | None = Field(
        None,
        description="A private repository address for an off-site copy of the export. Not used yet: nothing is sent.",
    )


class BackupTarget(ConfigModel):
    path: str = Field(
        "", description="A folder off this computer: a synced folder, an external drive or a network share."
    )
    label: str = Field("", description='What to call this target on screen, e.g. "cloud folder".')


class CloudFolder(ConfigModel):
    name: str = Field("", description="What the cloud drive is called on screen.")
    macos: list[str] = Field(
        default_factory=list,
        description="Where its folder is on a Mac, as places inside the home folder; a * matches any characters in a "
        "name. The first place that exists is used.",
    )
    windows: list[str] = Field(
        default_factory=list, description="Where its folder is on Windows, in the same form as for a Mac."
    )
    linux: list[str] = Field(
        default_factory=list, description="Where its folder is on Linux, in the same form as for a Mac."
    )
    personal: list[str] = Field(
        default_factory=list,
        description="Accounts that are personal, not an employer's: a folder named after an account (matched by `*` in "
        "a place above) is a work account unless the account's name ends with one of these. A work account is listed "
        "with its account's name and is never the recommended one.",
    )


def shipped_cloud_folders() -> list[CloudFolder]:
    """The cloud drives the app looks for unless the workspace lists its own (the app's shipped list)."""
    from engine.cloud_folders import shipped

    return shipped()


class BackupSettings(ConfigModel):
    automatic: bool = Field(
        True,
        description="Back up on a schedule while the app runs. Off means only when you ask.",
    )
    targets: list[BackupTarget] = Field(default_factory=list, description="Where full backups go. Use at least one.")
    cloud_folders: list[CloudFolder] = Field(
        default_factory=shipped_cloud_folders,
        description="The cloud drives the setup guide looks for on this computer and offers for backups, in the order "
        "they are offered. The first one found is recommended.",
    )
    cloud_path: list[str] = Field(
        default_factory=lambda: ["Backups", "Thimbleby"],
        description="The folders, one inside the next, that the guide makes inside a cloud drive for backups. They are "
        "shown to the person by name, joined with arrows.",
    )
    former_cloud_path: list[str] = Field(
        default_factory=lambda: ["Backups", "PM Cockpit"],
        description="The folders an earlier version made inside a cloud drive for backups. When one is found where the "
        "folders above would be, Today offers once to rename it; nothing is moved without the person's yes. Empty: "
        "never offered.",
    )
    every_hours: int = Field(
        24, ge=1, description="How often a full backup is made.", json_schema_extra={"enabled_by": "automatic"}
    )
    keep: int = Field(
        7,
        ge=1,
        description="How many daily backups to keep in each target. Every copy is a whole one, so a few keep a small "
        "disk or cloud folder from filling.",
    )
    local_keep: int = Field(
        3,
        ge=1,
        description="How many daily copies to keep on this computer itself. The app makes one a day there from the "
        "first day, and one before every update and every change to how records are saved, so a bad update can be "
        "undone even before a folder off this computer is chosen.",
    )
    before_keep: int = Field(
        3,
        ge=1,
        description="How many copies made just before a change that is hard to take back (an update, an add-on, "
        "releasing everything, a large removal) to keep in each place, beside the daily ones. They have their own "
        "small share, so a day of such changes never pushes the daily copies out.",
    )
    local_folder: str = Field(
        "",
        description="Where the copies on this computer are kept. Empty: a folder beside the workspace's own folder "
        "(inside the app's data folder in the installed app). It can't be inside the workspace.",
        json_schema_extra={"advanced": True},
    )
    nudge_again_days: int = Field(
        14,
        ge=1,
        description="How many days after Not now the reminder to pick a folder off this computer comes back on Today, "
        "while there is still none.",
        json_schema_extra={"advanced": True},
    )
    warn_after_hours: int = Field(
        48,
        ge=1,
        description="How old the newest backup copy may be before the header and Today say it is overdue. A copy "
        "whose last try failed is flagged whatever its age.",
    )
    shrink_percent: int = Field(
        50,
        ge=1,
        le=99,
        description="A new backup copy smaller than this percent of the one before it in the same place is flagged on "
        "Today as much smaller than the last: something may have gone missing from it.",
    )
    encrypt: str = Field(
        "",
        description=SecretHint(
            "Where the key that encrypts every backup copy is kept, as a reference (env:NAME or file:/path), never the "
            "key itself. Empty: backups aren't encrypted. A lost key means a backup that can't be read: keep the key "
            "somewhere other than the backup folder, and restoring asks for it."
        ),
        json_schema_extra={"advanced": True},
    )
    retry_minutes: int = Field(
        60,
        ge=5,
        description="After a failed backup (a drive not connected, say), how long before trying again.",
        json_schema_extra={"enabled_by": "automatic"},
    )
    before_changes: bool = Field(
        True,
        description="Make a backup first before a change that is hard to take back: loading a copy from the synced "
        "folder, installing or updating an add-on, releasing everything an answer holds, loading data from files, or "
        "removing many records at once. When backups are set up and the copy can't be made, the change doesn't "
        "happen and the message says why. Off makes none of them.",
    )
    bulk_change_records: int = Field(
        25,
        ge=1,
        description="A removal that touches at least this many records counts as many and makes a backup first (when "
        "backups before changes are on).",
        json_schema_extra={"enabled_by": "before_changes"},
    )

    key_min_chars: int = Field(
        12,
        ge=8,
        le=128,
        description="The fewest characters a backup key typed on a screen may have. A key the app makes is longer than "
        "this, and a key kept in a file or a variable is the person's own.",
    )
    key_max_chars: int = Field(
        256,
        ge=16,
        le=4096,
        description="The most characters a backup key typed on a screen may have; a longer one is refused with this "
        "number named.",
    )

    @field_validator("encrypt")
    @classmethod
    def _key_reference(cls, value: str) -> str:
        if value and not value.startswith(("env:", "file:")):
            raise ValueError("the key is named as a reference to where it is kept, never the key itself")
        return value


class FileLimits(ConfigModel):
    max_file_mb: float = Field(50, gt=0, description="The largest single file that can be added, in megabytes.")
    max_total_mb: float = Field(2000, gt=0, description="The most all added files may take together, in megabytes.")
    accepted_types: list[str] = Field(
        default_factory=lambda: [
            "image/png",
            "image/jpeg",
            "image/gif",
            "image/webp",
            "application/pdf",
            "text/plain",
            "text/markdown",
            "text/csv",
            "application/epub+zip",
            "font/otf",
            "font/ttf",
            "font/woff",
            "font/woff2",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "audio/mp4",
            "audio/mpeg",
            "audio/wav",
            "audio/ogg",
            "audio/webm",
            "audio/flac",
            "audio/aac",
        ],
        description="The kinds of file that may be added; a file kind can narrow this further. Sound files are voice "
        "notes, which are handed in to be turned into text.",
        json_schema_extra={"choices": "media_types"},
    )
    open_extensions: list[str] = Field(
        default_factory=lambda: [
            "pdf",
            "png",
            "jpg",
            "jpeg",
            "gif",
            "webp",
            "txt",
            "csv",
            "rtf",
            "md",
            "doc",
            "docx",
            "xls",
            "xlsx",
            "ppt",
            "pptx",
            "odt",
            "ods",
            "odp",
            "mp3",
            "m4a",
            "mp4",
            "mov",
        ],  # fmt: skip
        description="The endings of files the installed app opens with the computer's own program. A file whose name "
        "ends otherwise (a program, a script, a shortcut) is only shown in its folder, never started; the last "
        "ending counts, so 'invoice.pdf.command' is a '.command'.",
    )
    open_types: list[str] = Field(
        default_factory=lambda: [
            "application/pdf",
            "image/png",
            "image/jpeg",
            "image/gif",
            "image/webp",
            "text/plain",
            "text/csv",
            "text/markdown",
            "text/rtf",
            "application/rtf",
            "application/msword",
            "application/vnd.ms-excel",
            "application/vnd.ms-powerpoint",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "application/vnd.oasis.opendocument.text",
            "application/vnd.oasis.opendocument.spreadsheet",
            "application/vnd.oasis.opendocument.presentation",
            "audio/mpeg",
            "audio/mp4",
            "video/mp4",
            "video/quicktime",
        ],
        description="The media types of files the installed app opens with the computer's own program; a file is "
        "opened only when its ending (open_extensions) and its stored type are both listed.",
    )
    read_max_mb: float = Field(
        25,
        gt=0,
        description="The largest file whose text is read, in megabytes. A larger attachment or watched file is named "
        "as not read.",
    )
    read_max_chars: int = Field(
        30000,
        ge=1000,
        description="The most text taken from one file. A file with more is cut there, with a mark saying so.",
    )
    read_pdf_page_max_mb: float = Field(
        PDF_PAGE_MAX_MB,
        gt=0,
        le=100,
        description="The most content one page of a PDF may hold, unzipped, in megabytes, counting a drawing the page "
        "repeats each time it is drawn. A page with more is skipped, unread: reading a page takes about a second per "
        "megabyte.",
    )
    read_pdf_max_mb: float = Field(
        PDF_MAX_MB,
        gt=0,
        le=1000,
        description="The most page content read from one PDF, unzipped, in megabytes. The reading stops there, keeping "
        "the text it found, with a mark saying the text was cut.",
    )
    read_pdf_blank_pages: int = Field(
        PDF_BLANK_PAGES,
        ge=1,
        description="How many pages of a PDF with no text are read before the reading stops. Pages that are only "
        "pictures have no text to read.",
    )
    read_seconds: float = Field(
        30,
        gt=0,
        description="The longest the text of one file is read for, in seconds. A file that takes longer is stopped "
        "and named as not read; the message or item it came with is still read.",
    )
    read_memory_mb: int = Field(
        1024,
        ge=64,
        description="The most memory reading one file may take, in megabytes. A file that needs more is stopped and "
        "named as not read; the message or item it came with is still read.",
    )


class SyncSettings(ConfigModel):
    folder: str = Field(
        "",
        description="A folder a file-sync service keeps in step between your computers. After every change everything "
        "is written there. Your files, notes, to-dos and people's names stay readable in other "
        "apps; mail and other saved messages, the words quoted from them and the history of changes are locked with "
        "your backup key. Anyone who can open the folder can read what stays readable. Leave it empty to turn this "
        "off. It must not be inside the folder the app keeps its own data in.",
        json_schema_extra={"picker": "folder"},
    )
    watch_outside_edits: bool = Field(
        True,
        description="Bring back edits made to the folder's files in other programs, as changes for you to review. "
        "Off: they are only reported, and the files are left as they are.",
        json_schema_extra={"enabled_by": "folder"},
    )
    shared: bool = Field(
        False,
        description="Whether anyone else can change the files in this folder (a team drive, a family folder). When "
        "they can, an edit found in the folder is treated as outside content to check, not as your own words.",
        json_schema_extra={"enabled_by": "folder"},
    )
    lease_stale_after_minutes: int = Field(
        10,
        ge=1,
        description="How long after the other computer was last seen the workspace can be opened here without it "
        "closing first (when it went to sleep or lost power, say).",
        json_schema_extra={"enabled_by": "folder"},
    )


class KeptSecretSettings(ConfigModel):
    keep_days: int = Field(
        30,
        ge=1,
        le=3650,
        description="How many days an old password or key that nothing refers to any more is kept on this computer "
        "before it is removed (after one is replaced, the old one is kept so Undo works). Backup keys are never "
        "removed, because older backups need them.",
    )
    undo_grace_minutes: int = Field(
        10,
        ge=0,
        le=1440,
        description="How many minutes after a change a password or key it stopped using stays on this computer, so "
        "Undo can bring it back. Removing a source or an account removes the passwords and keys kept for it when this "
        "time has passed; 0 removes them at once.",
    )


class StorageFile(FileModel):
    backend: Literal["sqlite"] = Field("sqlite", description="Where records live. Postgres comes later.")
    export: ExportSettings = Field(default_factory=ExportSettings, description="The readable export and its history.")
    backups: BackupSettings = Field(default_factory=BackupSettings, description="Full backups to somewhere else.")
    files: FileLimits = Field(default_factory=FileLimits, description="Limits on files people and programs add.")
    sync: SyncSettings = Field(
        default_factory=SyncSettings, description="Handing the workspace between computers through a synced folder."
    )
    kept_secrets: KeptSecretSettings = Field(
        default_factory=KeptSecretSettings, description="How long passwords and keys typed on a screen are kept."
    )


# ---- config/ai.yaml --------------------------------------------------------------------------------------------------

DataLevel = Literal["open", "internal", "restricted"]


class AgentOutputFields(ConfigModel):
    text: str = Field("", description="Dotted path to the answer in the agent's JSON output; empty: the whole output.")
    input_tokens: str = Field("", description="Dotted path to the input token count, if the agent reports it.")
    output_tokens: str = Field("", description="Dotted path to the output token count, if the agent reports it.")
    cached_input_tokens: str = Field("", description="Dotted path to the cached input token count, if reported.")
    cost_usd: str = Field("", description="Dotted path to the cost the agent reports for the run, if any.")
    model: str = Field("", description="Dotted path to the model the agent says it used, if any.")
    error_flag: str = Field(
        "",
        description="Dotted path to a true-or-false flag in the agent's JSON output that marks the answer as an error.",
    )


class AgentErrorPatterns(ConfigModel):
    auth: list[str] = Field(default_factory=list, description="Patterns in the error stream meaning: not signed in.")
    unsupported: list[str] = Field(
        default_factory=list,
        description="Patterns in the error stream meaning: the service no longer lets this program be used with this "
        "kind of account, so signing in again does not help. The account is told to pick another or use a key.",
    )
    rate_limited: list[str] = Field(
        default_factory=list, description="Patterns in the error stream meaning: too many requests, try later."
    )
    quota: list[str] = Field(
        default_factory=list, description="Patterns in the error stream meaning: the plan's usage limit is reached."
    )
    reset: list[str] = Field(
        default_factory=list,
        description="Patterns in the error stream for a limit's reset time: the first group is a number of seconds "
        "from now or a date and time (ISO 8601). Used for a usage limit or a request to wait.",
    )
    no_work: list[str] = Field(
        default_factory=list,
        description="Patterns in the error stream meaning: the program ran but did no work (it only printed a banner "
        "or a sign-in prompt, or was cut off). Such a run is no try and is never sent back as a mistake. A run that "
        "fails with nothing at all on its error stream counts the same.",
    )
    exit_codes: dict[int, Literal["auth", "unsupported", "rate_limited", "quota", "provider_down", "no_work"]] = Field(
        default_factory=dict, description="Exit codes the agent documents, mapped to what they mean."
    )
    report_on_output: bool = Field(
        False,
        description="The agent prints its errors on its output, not only its error stream: when a run fails, its "
        "output is read as its error report, before the error stream (never for a run that succeeded).",
    )


class AgentSettings(ConfigModel):
    command: list[str] = Field(
        default_factory=list,
        description="The program and its arguments, locked-down flags included. Placeholders: {model}, {packet} "
        "(the packet file), {prompt} (the packet's text, for packet_via: argument), {outbox} (the folder for the "
        "answer), {scratch} (the run's folder).",
    )
    packet_via: Literal["stdin", "file", "argument"] = Field(
        "stdin",
        description="How the agent gets the packet: on its input, as a file named by {packet}, or as the argument "
        "{prompt} (for a program that takes its prompt only on the command line).",
    )
    output_via: Literal["stdout", "outbox"] = Field(
        "stdout", description="Where the agent puts its answer: its output, or a file in {outbox}."
    )
    output_json: bool = Field(False, description="The agent prints JSON; output_fields says where the answer is.")
    output_stream: bool = Field(
        False,
        description="The agent prints one JSON event per line as it works (with output_json). The answer, usage and "
        "error flag are read from the last event whose type is result, by output_fields; a run that is stopped "
        "keeps the end of what it streamed in the log, so it shows how far it got.",
    )
    output_fields: AgentOutputFields = Field(
        default_factory=AgentOutputFields, description="Where the answer and usage are in the agent's JSON output."
    )
    pass_env: list[str] = Field(
        default_factory=list,
        description="Environment variables the agent may see besides PATH, HOME and the language settings.",
    )
    key_env: str | None = Field(
        None, description="The environment variable the agent reads its key from, when the account uses a key."
    )
    errors: AgentErrorPatterns = Field(
        default_factory=AgentErrorPatterns,
        description="How to read the agent's exit code and error stream (never its answer).",
    )
    sign_in_hint: str = Field(
        "", description="What to do when the agent isn't signed in, such as its login command; shown with the question."
    )
    effort_option: list[str] = Field(
        default_factory=list,
        description="The arguments added to the command when the tier's work has an effort (low, medium or high), "
        "with {effort} replaced by it, such as an option name followed by {effort}. Empty: the program has no such "
        "option, or it isn't confirmed for it, and the effort is never passed on.",
    )
    max_output_env: str = Field(
        "",
        description="The environment variable the program reads its most output tokens from, set for each run to the "
        "kind of work's most output (ai.tasks.<kind>.max_output), so a run that never stops ends at that limit as a "
        "failed run. Empty: the program has no such variable, or it isn't confirmed for it, and no limit is passed.",
    )
    system_option: list[str] = Field(
        default_factory=list,
        description="The arguments that give the program its system instructions from a file, with {system} replaced "
        "by the file's path, such as an option name followed by {system}. Set: the task's instructions and the stable "
        "part of its packet go in that file, in place of the program's own default instructions, and only the request "
        "is sent as the packet. Empty: everything is sent as the packet.",
    )
    home: Literal["shared", "fresh"] = Field(
        "fresh",
        description="fresh: each run gets a home folder of its own that holds only home_files, so the agent can't read "
        "the rest of this user's home (the workspace's keys and database among it) and nothing one run keeps reaches "
        "the next. shared: the agent uses this user's home folder, where it may read anything and keep memory between "
        "runs.",
    )
    home_files: list[str] = Field(
        default_factory=list,
        description="With a fresh home: the folders or files, relative to this user's home, that hold the program's "
        "sign-in. A folder is linked into each run's home, so a sign-in the program refreshes reaches the real "
        "folder; a file is copied in and copied back when the run changed it.",
    )
    home_keys: dict[str, list[str]] = Field(
        default_factory=dict,
        description="With a fresh home: for a JSON file of home_files, only these top-level keys are copied in (which "
        "account is signed in, say), so the rest of the file never reaches the run; when the run changed them, only "
        "they are written back into the real file, whose other keys stay as they were.",
    )
    version_command: list[str] = Field(
        default_factory=list,
        description="The program and arguments that print the agent's version, so a report can say which version "
        "ran. Empty: the agent's program with --version.",
    )
    version_timeout_seconds: float = Field(
        10, gt=0, description="How long the agent's version check may take before the version is left unknown."
    )
    identity_command: list[str] = Field(
        default_factory=list,
        description="The program and arguments that print which account the agent is signed in as, so Settings can "
        "say whose sign-in it runs as and Today can ask when that changes. Empty: the program has no way to say, and "
        "the account shows that it can't tell.",
    )
    identity_field: str = Field(
        "",
        description="When the identity command prints JSON: the dotted path to the account in it. Empty: the output is "
        "read by line.",
    )
    identity_line: int = Field(
        1, ge=1, description="Without identity_field: the line of the output that holds the account, counting from 1."
    )
    identity_pattern: str = Field(
        "",
        description="A regular expression whose first group is the account within that line. Empty: the whole line.",
    )
    identity_timeout_seconds: float = Field(
        10, gt=0, description="How long the identity command may take before the sign-in is left unknown."
    )
    identity_recheck_seconds: float = Field(
        600,
        ge=0,
        description="How long a sign-in read stays current when runs look for a change: a run reads it again only "
        "after this many seconds. Zero reads it before every run.",
    )


class ProviderSettings(ConfigModel):
    adapter: str = Field("stub", description="Which installed adapter talks to this account.")
    label: str = Field(
        "",
        description="The name the person gave this account, shown in lists and messages. Empty: the screens use the "
        'service\'s name followed by "account".',
    )
    kind: str | None = Field(
        None, description="The kind of account from the app's list it was made from (its id), for showing its name."
    )
    base_url: str | None = Field(None, description="The API address, for adapters that need one.")
    auth: str | None = Field(
        None, description=SecretHint("A secret reference (env:NAME or file:/path), never the secret itself.")
    )
    billing_auth: str | None = Field(
        None,
        description=SecretHint(
            "A secret reference (env:NAME or file:/path), never the secret itself, for the key that lets the app read "
            "what this account's service charged. It is often a different key from the one that runs models, and it "
            "is sent only to the service's own report address, never to another address."
        ),
    )
    billing_key_id: str | None = Field(
        None,
        description="The key this account runs with, picked from the list its service gives when the billing key is "
        "added, so the report is narrowed to this account's own use. Empty: the report covers the whole organization, "
        "including use outside this app, and every figure says so.",
    )
    cost_report_hours: int = Field(
        0,
        ge=0,
        le=24,
        description="How many hours apart this account's service is asked what it actually charged, to show beside the "
        "app's own figure for each day. 0 turns it off. It needs the billing key, and nothing is read without both. "
        "The service's own figures lag by hours, so shorter than that only rereads the same numbers.",
    )
    models: dict[str, str] = Field(default_factory=dict, description="Short names for this account's models.")
    flat_rate: bool | None = Field(
        None,
        description="Whether this account costs nothing more per run (a subscription, or a model on your own "
        "computer). On: a run on it doesn't wait for your go for want of a price. Off: a model with no known price "
        "waits for your go every time, until you give its price or turn this on. Not set: a server on this "
        "computer is flat; a command-line agent counts as money until you say whether it is on a subscription; any "
        "other account is not.",
    )

    @field_validator("models", mode="before")
    @classmethod
    def _space_after_colon(cls, value: Any) -> Any:
        """`name:model-id` without a space reads as one name with no model; say so instead of a type error."""
        if isinstance(value, dict):
            for key, model in value.items():
                if model is None and ":" in str(key):
                    name, _, rest = str(key).partition(":")
                    raise ValueError(f"put a space after the colon: write '{name}: {rest}', not '{key}'")
        return value

    @model_validator(mode="after")
    def _cost_report_needs_its_key(self) -> ProviderSettings:
        if self.cost_report_hours and not self.billing_auth:
            raise ValueError("reading what the service charged needs the billing key; add it or set the hours to 0")
        return self

    allowed_data: list[DataLevel] = Field(
        default_factory=lambda: ["open"], description="The most sensitive material this account may see."
    )
    work_data: Literal["", "not_now"] = Field(
        "",
        description="What the person answered when asked whether this account may read their work mail and notes: "
        "not_now keeps asking on Today until they allow it; empty means they were not asked here, or allowed it.",
    )
    content_levels: list[str] | None = Field(
        None,
        description="The content levels this account takes (those defined for AI); unset means it takes every level "
        "except one made for an area (its name starts with area-), which only an account ticked for that area takes.",
    )
    transcribe_models: list[str] = Field(
        default_factory=list,
        description="The models of this account that turn a voice note into text, by the short names under models "
        "(or their ids). The app never assumes a model can; with none listed, and none the service says can, this "
        "account is never given a voice note.",
    )
    image_models: list[str] = Field(
        default_factory=list,
        description="The models of this account that read pictures, by the short names under models (or their ids). "
        "The app never assumes a model can; with none listed, and none the service says can, this account is never "
        "given a picture.",
    )
    identity_level: list[DataLevel] | None = Field(
        None,
        description="For a command-line agent: the data levels the sign-in it runs as may see, such as a personal "
        "sign-in set for open and internal material only. Work above them waits for you, even where the account is "
        "allowed more. Unset: the sign-in adds no limit of its own.",
    )
    timeout_seconds: int = Field(
        90,
        ge=5,
        description="How long to wait with nothing coming from the account: between the parts of an answer that has "
        "started, or for a command-line agent's whole run. Before the first words, and for an answer that comes in "
        "one piece, it is the least the account gets: it may be silent for its share of one AI step's time allowance, "
        "which is also the overall cap on an answer that keeps coming. A wait longer than the allowance counts "
        "instead of it.",
    )
    connect_seconds: int = Field(
        10,
        ge=1,
        description="How long to wait for the service to take the connection before the call counts as too slow.",
    )
    stream: bool = Field(
        True,
        description="Have the service send its answer as it is written, so a long answer from a thinking model or a "
        "model on this computer isn't cut off while it keeps coming. A service that refuses it is asked without it "
        "from then on, and the whole answer is waited for; off leaves it out from the start.",
    )
    stream_usage: bool = Field(
        True,
        description="Ask a chat-completions service to send the token counts at the end of an answer sent as it is "
        "written. A service that refuses that request field is asked without it from then on; off leaves it out from "
        "the start. The counts it sends anyway are still read.",
    )
    json_mode: bool = Field(True, description="Ask the provider for JSON output when it supports that.")
    send_temperature: bool = Field(
        True,
        description="Send each kind of work's temperature with the request. Off for a service whose current models "
        "refuse any temperature they don't set themselves; the model then uses its own.",
    )
    max_tokens_param: str = Field(
        "max_tokens",
        description="The request setting this service takes the most tokens an answer may have in. Some services "
        "refuse the older name on their newer models and want max_completion_tokens instead.",
    )
    auth_reasons: list[str] = Field(
        default_factory=list,
        description="Reason codes in an error answer's details (never its wording) that mean the service refused the "
        "key, for a service that answers a refused key with a status that also means any other bad request. Empty: "
        "the status alone says whether the key was refused.",
    )
    key_refused_status_on_models: list[int] = Field(
        default_factory=list,
        description="Statuses that, on the request for the service's model list (which takes no arguments, so it can "
        "only be about the key), mean the key was refused, for a service that answers a refused key with a status "
        "that also means any other bad request. The same status on a request for work is not read this way. Empty: "
        "the status alone says whether the key was refused.",
    )
    model_list_pages: int = Field(
        10,
        ge=1,
        le=100,
        description="The most pages of a service's model list that are read when it says there are more, so a long "
        "list is read in full but a service that never stops paging can't keep the request going.",
    )
    effort_param: str = Field(
        "",
        description="The request setting this service takes the effort of a tier's work in (low, medium or high), "
        "such as reasoning_effort. Empty: the service has no such setting, or it isn't confirmed for it, and the "
        "effort is never sent.",
    )
    thinking_room: int = Field(
        8000,
        ge=0,
        description="Tokens added to a kind of work's most output for a model this service says thinks on its own, "
        "because that thinking is counted in the answer's limit and can use it up before the answer starts. The limit "
        "never goes past what the model allows. Zero adds none; it applies only to a service that lists what each "
        "model can do.",
    )
    agent: AgentSettings | None = Field(
        None, description="For a command-line agent account: how to start it, pass the packet and read its answer."
    )
    credential_expires: date | None = Field(
        None,
        description="The day this account's key stops working, when the service gives one. Today says so ahead of "
        "that day (see how many days ahead in the AI settings), naming every place the same key is used. Empty: "
        "the key has no known end.",
    )
    accepted_unchecked: bool = Field(
        False,
        description="Accept this account as a fallback for a kind of work without its connection check. An account "
        "that stands in for another is a switch nobody chose in the moment, so only a checked account may do it "
        "unless you accept it here.",
    )
    accepted_unencrypted: bool = Field(
        False,
        description="Use this account's http:// address on your own network although nothing protects what is sent to "
        "it: anyone on that network could read the key and everything the assistant sends. An address on the internet "
        "has to be https:// whatever this says, and one on this computer needs neither.",
    )
    refused_models: list[str] = Field(
        default_factory=list,
        description="The ids of models this account's service refused as no longer offered. The app adds one when a "
        "check stops on it, and never picks one of these by itself or offers it as a replacement. It is kept by the "
        "app; you do not need to edit it.",
    )


class TierSettings(ConfigModel):
    use: str = Field(
        "", description="provider/model short name that does this tier's work; empty means no account is set up yet."
    )
    fallback: list[str] = Field(default_factory=list, description="Tried in order when the main one can't serve.")
    escalate_to: str | None = Field(
        None,
        description="A stronger tier to retry on when checks keep failing.",
        json_schema_extra={"screen_edit": True},
    )
    effort: Literal["low", "medium", "high"] | None = Field(
        None,
        description="How much thinking this tier's work asks of the model (low, medium or high). It is passed on only "
        "to an account that says how (effort_param, or the agent's effort_option); empty: the model's own default.",
    )
    thinking: Literal["default", "off"] = Field(
        "default",
        description="Whether this tier's work lets the model think as it would by itself (default) or asks it not to "
        "(off). Off is applied only to a model the account's service says can do without thinking at this tier's "
        "effort; for any other the connection test says why it wasn't.",
    )


class TaskSettings(ConfigModel):
    tier: str = Field(
        "routine", description="Which tier this kind of work uses.", json_schema_extra={"screen_edit": True}
    )
    temperature: float = Field(
        0.0, ge=0, le=2, description="Randomness: near zero for extraction, a little for drafting."
    )
    max_output: int = Field(4000, ge=256, description="The most tokens an answer may use.")
    expected_output: int = Field(
        800, ge=1, description="Typical answer size in tokens, for estimates until there are past runs to go by."
    )
    expected_image_tokens: int = Field(
        1600,
        ge=1,
        description="Tokens one picture counts as, for estimates until there are past runs to go by.",
    )
    same_account: bool | None = Field(
        None,
        description="For a check: accept a run on an account that wrote the work, as a fresh run that sees only its "
        "packet, when no other account can take it. Unset follows the same choice for checks in general.",
    )
    min_context: int = Field(
        0,
        ge=0,
        description="The smallest context window, in tokens, a model must have for this kind of work, so the estimate "
        "can name an account that fits before a packet is built. 0 leaves it to the size of each packet.",
        json_schema_extra={"advanced": True},
    )


class RoleSettings(ConfigModel):
    tier: str | None = Field(
        None,
        description="The tier for every kind of work in this role, unless tasks.<kind>.tier or the tier the kind of "
        "work declares for itself says otherwise.",
        json_schema_extra={"choices": "tiers"},
    )
    same_account: bool = Field(
        False,
        description="For checks: accept a run on an account that wrote the work, as a fresh run that sees only its "
        "packet, when no other account can take it. The check then says it came from the same account.",
    )


class Roles(ConfigModel):
    write: RoleSettings = Field(default_factory=RoleSettings, description="Work that writes or changes things.")
    check: RoleSettings = Field(
        default_factory=RoleSettings,
        description="Independent second opinions on work already done, on an account other than the one that did it.",
    )
    research: RoleSettings = Field(default_factory=RoleSettings, description="Work that gathers from sources.")


#: Marks a setting that holds an amount of money, in US dollars: the screens show it as currency with two decimals in
#: the person's number format, and read "1.5" and "$1.50" as the same amount.
MONEY: dict[str, bool] = {"money": True}


class TaskBudget(ConfigModel):
    per_day_usd: float | None = Field(
        None,
        ge=0,
        description="The most work of this kind may cost in a day. Nothing of this kind starts when its estimate, with "
        "what was already spent and what is still running, would pass it.",
        json_schema_extra=MONEY,
    )
    per_month_usd: float | None = Field(
        None,
        ge=0,
        description="The most work of this kind may cost in a month. Nothing of this kind starts when its estimate, "
        "with what was already spent and what is still running, would pass it.",
        json_schema_extra=MONEY,
    )


class Budgets(ConfigModel):
    per_run_usd: float = Field(
        0.5,
        ge=0,
        description="Never start one thing estimated to cost more than this.",
        json_schema_extra=MONEY,
    )
    confirm_unpriced: bool = Field(
        False,
        description="Ask me before starting something on a flat-rate account too (a subscription, or a model on this "
        "computer). A model whose price isn't known on any other account always waits for your go.",
        json_schema_extra={"advanced": True},
    )
    first_go: bool = Field(
        True,
        description="Until you start the assistant for the first time in a workspace, its work waits. Today shows one "
        "line with how many items are waiting and about what they cost, and one Go starts them all. After that, the "
        "amount to ask above applies.",
    )
    confirm_above_usd: float = Field(
        0.10,
        ge=0,
        description="Ask me before the assistant starts something estimated to cost more than this. Below it, it "
        "starts on its own. It counts money charged. A flat plan (a subscription) has its own usage limit, and its "
        "estimated cost is never counted.",
        json_schema_extra=MONEY,
    )
    per_task: dict[str, TaskBudget] = Field(
        default_factory=lambda: {"knowledge-person": TaskBudget(per_day_usd=0.25, per_month_usd=2.0)},
        description="Limits for one kind of work, on top of the overall ones. The weekly look at who you deal with "
        "has its own, so it never uses more than this. A limit named here is laid over the shipped one; write null to "
        "have none.",
        json_schema_extra={"laid_over": True},
    )
    per_day_usd: float = Field(
        2.0,
        ge=0,
        description="The most the assistant may spend in a day. Nothing starts when its estimate, with what was "
        "already spent and what is still running, would pass it. Only money charged counts; a flat plan's estimated "
        "cost never does.",
        json_schema_extra=MONEY,
    )
    per_month_usd: float = Field(
        30.0,
        ge=0,
        description="The most the assistant may spend in a month. Nothing starts when its estimate, with what "
        "was already spent and what is still running, would pass it. Only money charged counts; a flat plan's "
        "estimated cost never does.",
        json_schema_extra=MONEY,
    )
    warn_at: float = Field(0.8, gt=0, le=1, description="Warn when this share of a budget is used.")

    #: Whether the person's go already covers everything these settings run: a practice workspace's only, set in the
    #: running process and never a key a file could hold.
    _go_given: bool = PrivateAttr(default=False)

    @property
    def go_given(self) -> bool:
        return self._go_given

    def give_go(self) -> None:
        """Take the person's go as given for everything run with these settings: no amount is asked about again. The
        limits stay as they are."""
        self._go_given = True
        self.confirm_above_usd = math.inf

    @model_validator(mode="after")
    def _day_within_month(self) -> Budgets:
        if self.per_day_usd > self.per_month_usd:
            raise ValueError(
                "The daily limit can't be above the monthly limit. Raise the monthly limit or lower the daily one."
            )
        return self


class Price(ConfigModel):
    model: str | None = Field(
        None,
        description="The id of the model this price was given for. The price is ignored once its short name stands for "
        "another model; empty means whichever model the name stands for.",
    )
    input_per_million: float = Field(
        0.0, ge=0, description="Price in USD per million input tokens.", json_schema_extra=MONEY
    )
    output_per_million: float = Field(
        0.0, ge=0, description="Price in USD per million output tokens.", json_schema_extra=MONEY
    )
    cached_input_per_million: float | None = Field(
        None,
        ge=0,
        description="Price per million input tokens served from the provider's cache; empty means the input price.",
        json_schema_extra=MONEY,
    )
    cache_write_per_million: float | None = Field(
        None,
        ge=0,
        description="Price per million input tokens written to the provider's cache; empty means the input price.",
        json_schema_extra=MONEY,
    )
    audio_per_minute: float | None = Field(
        None,
        ge=0,
        description="Price in USD per minute of speech, for a model that turns a voice note into text; empty means "
        "the price isn't known, and the run waits for your go first.",
        json_schema_extra=MONEY,
    )


class EvaluationSettings(ConfigModel):
    runs: int = Field(3, ge=1, description="How many times each evaluation case runs.")
    min_score: float = Field(0.9, ge=0, le=1, description="Pass rate a model needs to be approved for a tier.")
    extra_allowance: float = Field(
        1.0,
        ge=0,
        le=20,
        description="How much an evaluation run may do beyond what its case expects and still pass. A fact the case "
        "didn't expect costs nothing, any other extra change that stays with the person costs 0.5, and anything that "
        "reaches another person fails the run whatever this is. A run passes while its extras together cost no "
        "more than this; 0 means no extra change at all, as before.",
    )


class SkillSettings(ConfigModel):
    min_score: float = Field(
        0.8,
        ge=0,
        le=1,
        description="The share of runs a model must get right for a skill before it counts as able to do that work. "
        "Skills below it are marked in the accounts list.",
    )
    stale_days: int = Field(
        60,
        ge=1,
        le=3650,
        description="How many days a measurement of what a model can do is trusted. After that it is shown as out "
        "of date and counts as unknown until it is measured again.",
    )


def _may_use_tier(user: str, tier: str) -> bool:
    """Whether work named `user` (a kind of work, or a tier) may use `tier`: any may use a core tier, and a tier of an
    add-on (`<add-on>/<name>`) is used only by that add-on's own work."""
    return "/" not in tier or user.partition("/")[0] == tier.partition("/")[0] and "/" in user


def _default_tiers() -> dict[str, TierSettings]:
    return {"routine": TierSettings(), "deep": TierSettings()}


def _default_tasks() -> dict[str, TaskSettings]:
    return {"notes": TaskSettings()}


class RateLimitSettings(ConfigModel):
    tries: int = Field(3, ge=1, le=6, description="How many times one account is tried when it says to slow down.")
    max_wait_seconds: float = Field(
        30, ge=0, le=300, description="The longest wait before trying again; a longer requested wait moves on."
    )
    pause_seconds: int = Field(
        600,
        ge=60,
        le=86400,
        description="How long an account is left alone, and its work waits or moves to the next account, when it keeps "
        "asking to slow down without saying for how long. A longer wait it asks for is used instead.",
    )


class RouteWhen(ConfigModel):
    task: str | None = Field(None, description="Only for this kind of work.")
    input_chars_over: int | None = Field(None, ge=0, description="Only when the input is longer than this.")
    quoted_messages_over: int | None = Field(
        None, ge=0, description="Only when the input quotes more earlier messages than this (long reply chains)."
    )
    data_level: Literal["open", "internal", "restricted"] | None = Field(
        None, description="Only for material at this data level."
    )


class EstimateSettings(ConfigModel):
    calibration_runs: int = Field(
        20,
        ge=1,
        le=200,
        description="How many of an account's latest runs its estimates are corrected from: each run whose service "
        "says how much it read moves the account's estimate toward what was really used, by the average of this many "
        "runs.",
    )
    cache_history_runs: int = Field(
        20,
        ge=1,
        le=200,
        description="How many of an account's latest runs show whether its cache is in use: the most a big read could "
        "cost counts the cache's price for the share of those runs it served, and the full price for the rest.",
    )
    context_margin: float = Field(
        0.1,
        ge=0,
        le=1,
        description="When a packet comes within this share of a model's context window, by the app's own count, the "
        "account's own count is asked for (where its service offers one) before the run goes to that model.",
        json_schema_extra={"advanced": True},
    )
    cut_share: float = Field(
        0.6,
        ge=0,
        le=0.9,
        description="A run is stopped, and its answer not used, when its service says it read less than this share of "
        "what the app counts it was sent: the model kept only part of it. 0 turns this off.",
        json_schema_extra={"advanced": True},
    )


class ModelSettings(ConfigModel):
    follow_newest: bool = Field(
        False,
        description="Always switch to a newer version of a model you use, after checking that it does the job as "
        "well, without asking. Off, you are asked each time, with what the change costs a day.",
    )
    check_every_days: int = Field(
        7,
        ge=1,
        le=90,
        description="How many days apart the check of each account's models and prices is made, to find a newer model "
        "of the same family as a tier's, or a changed price. Whether one is moved to without asking is "
        "set by follow_newest; a move to another family is never made on its own.",
    )
    use_days: int = Field(
        7,
        ge=1,
        le=90,
        description="How many days of the assistant's own use the cost change of a newer model is worked out from "
        "(what the same work would have cost on it, per day), and the days Settings reads each kind of work's cost "
        "from. A day's figure is worked out over the days of them there was any work.",
    )


class RouteRule(ConfigModel):
    when: RouteWhen = Field(default_factory=RouteWhen, description="What the request must match; all given parts.")
    tier: str = Field("deep", description="The tier that does the work when the rule matches.")


class AiFile(FileModel):
    providers: dict[str, ProviderSettings] = Field(
        default_factory=dict, description="Every AI account this workspace may use (none until one is added)."
    )
    tiers: dict[str, TierSettings] = Field(
        default_factory=_default_tiers,
        description="What the work needs.",
        json_schema_extra={"laid_over": True},
    )
    tasks: dict[str, TaskSettings] = Field(
        default_factory=_default_tasks,
        description="Tier and settings per task.",
        json_schema_extra={"new_entries": True, "laid_over": True},
    )
    roles: Roles = Field(
        default_factory=Roles, description="Tiers by the role a kind of work plays: write, check or research."
    )
    budgets: Budgets = Field(default_factory=Budgets, description="Spending limits across all accounts.")
    prices: dict[str, Price] = Field(
        default_factory=dict, description="Prices by provider/model, for models whose provider doesn't publish them."
    )
    evaluation: EvaluationSettings = Field(default_factory=EvaluationSettings, description="How models are compared.")
    skills: SkillSettings = Field(
        default_factory=SkillSettings, description="How measurements of what each model can do are judged."
    )
    estimates: EstimateSettings = Field(
        default_factory=EstimateSettings, description="How the cost estimates of AI work are corrected from use."
    )
    models: ModelSettings = Field(
        default_factory=ModelSettings,
        description="Whether a tier follows the newest model of its family, and how often newer models are looked for.",
    )
    catalog_refresh_hours: float = Field(
        24, ge=0, description="How often each account's model list and prices are fetched again from the provider."
    )
    cost_report_days: int = Field(
        35,
        ge=1,
        le=370,
        description="How many UTC days back each read of what an account's service charged covers, and how long the "
        "days are kept on this computer. The service revises a month's figures for about a week after it closes, so "
        "keep this above 31.",
    )
    cost_report_pages: int = Field(
        20,
        ge=1,
        le=200,
        description="The most requests one read of what a service charged may make. A read that reaches it is marked "
        "partial and is never shown as a total, so a service that never stops paging can't keep the read going.",
    )
    cost_gap_settle_days: int = Field(
        2,
        ge=0,
        le=31,
        description="How many days old a day must be before what the service charged is compared with the app's own "
        "figure for it, because the service's figures lag by hours and up to a day.",
    )
    cost_gap_percent: float = Field(
        20,
        ge=0,
        description="How far above the app's own figure, in percent, what the service charged for a day must be, and "
        "above the amount below as well, before Today says to check it.",
    )
    cost_gap_usd: float = Field(
        1.0,
        ge=0,
        description="How far above the app's own figure, in US dollars, what the service charged for a day must be, "
        "and above the percentage as well, before Today says to check it.",
        json_schema_extra=MONEY,
    )
    rate_limits: RateLimitSettings = Field(
        default_factory=RateLimitSettings, description="Waiting and trying again when an account says to slow down."
    )
    routing: list[RouteRule] = Field(
        default_factory=list,
        description="Rules checked in order before a call that send some requests to another tier; first match wins.",
        json_schema_extra={"screen_edit": True},
    )
    borrow_other_tier: Literal["ask", "never"] = Field(
        "ask",
        description="When every account a kind of work can use is waiting for its usage limit to reset and an account "
        "set up for another kind of work is free: ask means Today asks whether to use it until the reset (nothing "
        "is borrowed without a yes); never means the work always waits.",
    )
    credential_warn_days: int = Field(
        1,
        ge=0,
        le=365,
        description="How many days before a key or sign-in with a known end date stops working Today says so, naming "
        "everywhere the same key is used. A sign-in whose start is known is not warned about before three quarters of "
        "its life have passed.",
    )
    content_levels: dict[str, str] = Field(
        default_factory=dict,
        description="Kinds of material some accounts won't take, by id, each with what it covers. A project (or a "
        "plugin's record) is marked with the levels its material carries, and routing skips accounts that don't "
        "take them all.",
    )

    @model_validator(mode="after")
    def _tiers_name_real_accounts(self) -> AiFile:
        """A tier may be empty (no account yet), but never name an account or tier that doesn't exist."""
        problems = []
        for name, provider in self.providers.items():
            unknown = sorted(set(provider.content_levels or []) - set(self.content_levels))
            if unknown:
                problems.append(f"the account {name!r} takes content levels that aren't defined: {', '.join(unknown)}")
        for name, tier in self.tiers.items():
            for ref in ([tier.use] if tier.use else []) + tier.fallback:
                provider = ref.partition("/")[0]
                if provider not in self.providers:
                    problems.append(f"the {name!r} tier names {ref!r}, but there is no account {provider!r}")
            if tier.escalate_to and tier.escalate_to not in self.tiers:
                problems.append(f"the {name!r} tier escalates to {tier.escalate_to!r}, which isn't a tier")
            elif tier.escalate_to and not _may_use_tier(name, tier.escalate_to):
                problems.append(f"the {name!r} tier escalates to {tier.escalate_to!r}, a tier of an add-on")
        for index, rule in enumerate(self.routing):
            if rule.tier not in self.tiers:
                problems.append(f"routing rule {index + 1} names the tier {rule.tier!r}, which isn't a tier")
            elif not _may_use_tier(rule.when.task or "", rule.tier):
                problems.append(f"routing rule {index + 1} names {rule.tier!r}, a tier of an add-on's own work")
        for kind, task in self.tasks.items():
            if task.tier not in self.tiers:
                problems.append(f"the kind of work {kind!r} names the tier {task.tier!r}, which isn't a tier")
            elif not _may_use_tier(kind, task.tier):
                problems.append(f"the kind of work {kind!r} names {task.tier!r}, a tier of another add-on's work")
        for role in Roles.model_fields:
            tier = getattr(self.roles, role).tier
            if tier is not None and tier not in self.tiers:
                problems.append(f"the {role!r} role names the tier {tier!r}, which isn't a tier")
            elif tier is not None and "/" in tier:
                problems.append(f"the {role!r} role names {tier!r}, a tier of an add-on's own work")
        if problems:
            raise ValueError("; ".join(problems))
        return self


# ---- config/dispatch.yaml --------------------------------------------------------------------------------------------


class CleaningSettings(ConfigModel):
    remove_quoted: bool = Field(True, description="Remove quoted earlier messages in email threads before AI calls.")
    signature_markers: list[str] = Field(
        default_factory=lambda: ["-- ", "Sent from my "],
        description="A line starting with one of these, with only a few words after it, starts a signature (one with "
        "no letters, such as a dash delimiter, only as the whole line or before the sender's own name, so a dash list "
        "is read): it is dropped with the sender's name and the contact lines right under it (a title, a phone "
        "number, an address, a link), the text says how many lines were left out, and anything else (a request, a "
        "forwarded message, more text) is still read. On the first line it is read as the message's own text.",
    )
    remove_patterns: list[str] = Field(
        default_factory=lambda: [r"(?is)^(confidentiality notice|this e-?mail and any attachments).*"],
        description="Regular expressions for disclaimers and footers to remove.",
    )

    @field_validator("remove_patterns")
    @classmethod
    def _patterns_compile(cls, value: list[str]) -> list[str]:
        return fill_ins.check_patterns(value) or []

    compare_sources: int = Field(
        200,
        ge=0,
        le=100000,
        description="The most saved messages a quoted earlier message is compared with to see whether it is already "
        "saved: those with the same subject or sender first, then the newest. Past it, a quote that matches nothing "
        "among them is kept and marked as quoted, never removed.",
    )


class RefusalsToPacketSettings(ConfigModel):
    share: float = Field(
        0.05,
        ge=0,
        le=1,
        description="When a check refused at least this share of a kind of work's recent runs, its fuller guidance is "
        "added to that kind of work's packets. It leaves again once the share drops below it.",
    )
    of_last: int = Field(
        50,
        ge=1,
        le=1000,
        description="How many of a kind of work's most recent runs are counted when working out which checks refuse "
        "it often.",
    )
    min_runs: int = Field(
        10,
        ge=1,
        le=1000,
        description="How many recent runs of a kind of work must be counted before any check's guidance is added to "
        "its packets, so a few early refusals don't decide it.",
    )
    floor: int = Field(
        3,
        ge=1,
        le=1000,
        description="How many times within the floor window the same check may refuse a kind of work before its fuller "
        "guidance is added to that kind of work's packets, whatever the share and however few runs there have been, "
        "so rare work isn't left out because it never reaches the minimum.",
    )
    floor_days: int = Field(
        7, ge=1, le=365, description="How many days back the floor counts the same check's refusals of a kind of work."
    )


class AskSettings(ConfigModel):
    guide_max_tokens: int = Field(
        14000,
        ge=500,
        le=200000,
        description="How much of the guide a question reads. Every question reads the whole user guide and the "
        "add-ons' help while they are this many tokens or fewer (about four characters each). Past that, only the four "
        "sections that match the question best are read, and the answer says so.",
    )
    older_results: int = Field(
        6,
        ge=0,
        le=20,
        description="How many things from what was read and kept (messages, facts, entries, to-dos and what the "
        "assistant has learned) that match a question are found for it and sent with it, the newest first, only on the "
        "side asked about and at the privacy level the accounts that answer may see. Zero sends none.",
    )
    older_chars: int = Field(
        4000,
        ge=500,
        le=20000,
        description="The most characters of what was found that go with a question. They count in what it costs.",
    )


class KnowledgeSettings(ConfigModel):
    glossary_all_below: int = Field(
        150,
        ge=0,
        le=5000,
        description="The whole glossary goes in every packet while it has fewer terms than this; past it, only the "
        "terms an input uses.",
    )
    facts_budget: int = Field(
        4000,
        ge=0,
        le=100000,
        description="Characters of ranked facts per input. The rest are counted, said in the packet, and searchable.",
    )
    correction_days: int = Field(
        14,
        ge=0,
        le=365,
        description="A lesson, routing entry or style note that came from one of your corrections in the last this "
        "many days is always given to the runs it applies to, however large the workspace's knowledge has grown.",
    )
    lessons_budget: int = Field(
        24000,
        ge=500,
        le=400000,
        description="Characters of the workspace's lessons a run is given. Past it, the lessons that match the input's "
        "people, projects and words come first, newest first among equals; recent corrections and rules are always "
        "given. Each run's log says how many were left out and why.",
    )
    people_budget: int = Field(
        12000,
        ge=500,
        le=400000,
        description="Characters of the list of people a run is given. Past it, the people the input names, the people "
        "on the open work it is given, those you only watch or report to, and you come first, then the best matches.",
    )
    actions_budget: int = Field(
        12000,
        ge=500,
        le=400000,
        description="Characters of open to-dos a run is given. Past it, the to-dos that name a person in the input "
        "come first, then the best matches to its people, projects and words.",
    )
    questions_budget: int = Field(
        8000,
        ge=500,
        le=400000,
        description="Characters of open questions a run is given. Past it, the questions that name a person in the "
        "input come first, then the best matches to its people, projects and words.",
    )
    calendar_budget: int = Field(
        6000,
        ge=500,
        le=400000,
        description="Characters of calendar entries and series a run is given. Past it, the best matches to the "
        "input's people, projects and words come first, then the soonest.",
    )
    routing_match: float = Field(
        0.67,
        gt=0,
        le=1,
        description="How much of a routing entry's topic an input's words must share for the entry to go with it, "
        'compared word by word with plurals folded ("reviewers" matches "reviewer"). 1 means every word.',
    )
    stable_budget: int = Field(
        8000,
        ge=500,
        le=200000,
        description="Characters of standing rules, lessons and glossary sent with every run. Past it, the narrowest "
        "rules move to the part sent only to the runs they cover. Every run logs the size, so this can be set from "
        "real numbers.",
    )
    search_rounds: int = Field(
        2, ge=0, le=5, description="How many times a run may ask to search the workspace before it must answer."
    )
    search_results: int = Field(20, ge=1, le=200, description="Results returned for each search a run asks for.")
    pack_searches: int = Field(
        5,
        ge=0,
        le=50,
        description="How many times an add-on's packet function may search the workspace for one run. Each search "
        "is logged on the run.",
        json_schema_extra={"advanced": True},
    )
    refusals_to_packet: RefusalsToPacketSettings = Field(
        default_factory=RefusalsToPacketSettings,
        description="When a check that always refuses keeps refusing a kind of work, its fuller guidance joins that "
        "kind of work's packets.",
    )
    rule_review_days: int = Field(
        30,
        ge=1,
        le=730,
        description="How many days a standing rule may be given to runs without ever applying before it is offered "
        "for review.",
    )
    rule_review_every_days: int = Field(
        7,
        ge=1,
        le=365,
        description="How many days must pass after you open the review of standing rules before Today offers it again.",
    )
    unused_days: int = Field(
        60,
        ge=0,
        le=3650,
        description="A word learned from a message is taken out after this many days when the assistant never used it "
        "and no later message said it. It is one line in Handled for you, with Undo. Your own words, and the ones you "
        "kept or corrected, always stay. 0 takes none out.",
    )
    discards_hold_days: int = Field(
        90,
        ge=0,
        le=3650,
        description="For how many days after you say something the assistant learned is wrong, words close to it are "
        "not learned again. The same words never are.",
    )
    discard_similarity: float = Field(
        0.8,
        ge=0,
        le=1,
        description="How alike new words must be to something you said is wrong for them to count as close to it: 0 "
        "counts any shared word, 1 only the same words.",
    )
    catch_up_max: int = Field(
        20,
        ge=0,
        le=500,
        description="The most kinds of corrections, from before the assistant could learn from them, that it learns "
        "from once it can, the most repeated first. The rest are left out.",
    )
    learn: bool = Field(
        True,
        description="Whether the assistant looks at each correction you make (a send back, an undo, an edited "
        "message) and proposes one lesson from it. When this is off, corrections are still recorded and nothing is "
        "proposed.",
    )
    learn_every_minutes: int = Field(
        30,
        ge=1,
        le=1440,
        description="How often the assistant learns from corrections you made without writing anything (an undo, an "
        "edited message, a change you pulled back). What you wrote with a correction is looked at at once.",
    )
    learn_input_chars: int = Field(
        6000,
        ge=500,
        le=100000,
        description="The most characters of an earlier input that the assistant is shown when it learns from a "
        "correction. Longer inputs are cut and say so.",
    )
    follow_on: bool = Field(
        True,
        description="Whether a save that moves a dated record (a calendar entry's day or time, an action's due day) or "
        "replaces a fact makes one request to the assistant to bring what is tied to it in line. Changes to your own "
        "items apply with Undo; anything someone was already sent gets a drafted correction that waits for you. When "
        "this is off, nothing follows a move.",
    )
    apply_guesses: bool = Field(
        True,
        description="Whether a new to-do that lands on you is checked, in a small step of its own, against what you "
        "taught the assistant about who does what. If the to-do is the kind of thing you taught about, it goes to the "
        "person you named, marked as a guess you can take back in one click. When this is off, only the step that made "
        "the to-do sees what you taught.",
    )
    follow_on_max_tied: int = Field(
        20,
        ge=1,
        le=200,
        description="The most records tied to a moved date or a replaced fact that one follow-on request shows the "
        "assistant: those that name the entry first, then those whose words give the old day or repeat the replaced "
        "fact.",
    )
    correction_reach_items: int = Field(
        20,
        ge=0,
        le=200,
        description="The most other open questions, to-dos and drafts a correction's request shows the assistant after "
        "the item corrected, so a rule the person states can reach every one it covers in the same change: those for "
        "the same person, project or source, newest first. 0 shows none.",
    )
    question_body_chars: int = Field(
        400,
        ge=0,
        le=5000,
        description="The most characters of an open question's detail the assistant is shown beside its title, so an "
        "input that settles the problem the question asks about closes it. Longer detail is cut and says so. 0 shows "
        "only the title and the ticket or record keys the question names.",
    )
    project_summary_chars: int = Field(
        300,
        ge=0,
        le=5000,
        description="The most characters of a project's summary the assistant is shown beside the project's name, so a "
        "new summary keeps what still holds. A longer one is cut and says so, and a line that says the project is "
        "stopped is never the one cut. 0 shows none.",
    )
    related_mail_items: int = Field(
        5,
        ge=0,
        le=50,
        description="The most later messages, from any folder, that a run on mail the person deleted is shown when "
        "they come from the same sender or name the same booking or order reference, so a booking they called off "
        "is not put on the schedule. Newest first. 0 shows none.",
    )
    related_mail_chars: int = Field(
        600,
        ge=100,
        le=5000,
        description="The most characters of each such later message the assistant is shown, from its start. Longer "
        "text is cut.",
    )
    closed_questions: int = Field(
        15,
        ge=0,
        le=200,
        description="The most questions answered or dropped before that the assistant is shown, newest first, with the "
        "answer or the reason, so it never asks one again in other words. 0 shows none.",
    )
    follow_on_match: float = Field(
        0.67,
        gt=0,
        le=1,
        description="How much of a replaced fact's words another item on the same project must share for it to count "
        "as repeating the fact, compared word by word with plurals folded. 1 means every word.",
    )
    check_on_switch: bool = Field(
        True,
        description="Offer to check how the assistant does on the new choice, with its cost shown first, whenever you "
        "change the account or model it uses for a kind of task. A check that finds problems comes to Today with a "
        "way to switch back.",
    )
    new_terms_per_input: int = Field(
        3,
        ge=0,
        le=50,
        description="The most unknown terms (acronyms and system names the glossary lacks) the assistant may ask about "
        "from one input, chosen by the assistant from the words the language settings' patterns find. 0 turns "
        "these questions off.",
    )
    new_terms_per_day: int = Field(
        3,
        ge=0,
        le=50,
        description="The most questions about unknown words the assistant asks you in one day, over every input. Once "
        "the day's questions are asked, other new words wait for another day. The day's questions come to Today "
        "together as one line. 0 turns the questions off.",
    )
    learn_later_inputs: int = Field(
        5,
        ge=0,
        le=50,
        description="How many inputs that arrived after the corrected work, about the same items, the assistant is "
        "shown when it learns from a correction, so a change in the world isn't taken for a mistake.",
    )
    quality_window_days: int = Field(
        28,
        ge=7,
        le=365,
        description="How many days back the quality figures look: how often the assistant's work used what it was "
        "given, how many corrections repeated a mistake it had already been taught about, and how many closes nobody "
        "saw out of all closes.",
    )
    review_visit_max_seconds: int = Field(
        1800,
        ge=60,
        le=86400,
        description="The most seconds one visit to a screen that looks over the assistant's work counts toward the "
        "time you spend reviewing. A screen left open for hours doesn't add more than this.",
    )
    sample_consent: bool = Field(
        False,
        description="Whether you allow a sample of the messages the app read to be drawn for you to read on your own, "
        "so the promises it missed can be counted. Nothing is drawn while this is off, and the sample stays on this "
        "computer.",
    )
    sample_size: int = Field(
        50,
        ge=1,
        le=500,
        description="How many messages one sample for your own reading holds, drawn from the quality figures' days. "
        "A window with fewer messages gives all of them.",
    )
    min_corrections_per_week: int = Field(
        10,
        ge=1,
        le=1000,
        description="The fewest corrections a week needs, for one kind of work, before its repeat-correction rate is "
        "shown. A week with fewer is too small to say anything.",
    )
    quality_min_promises: int = Field(
        1,
        ge=1,
        le=1000,
        description="The fewest promises the assistant must have found in the quality window before the quality page "
        "shows figures. With fewer, the page says it is too early to tell and how many it is waiting for.",
    )
    person_look: bool = Field(
        True,
        description="Whether the assistant looks, once a week and once after your first read, at who you deal with in "
        "your mail and at your repeating calendar entries, and suggests the people and companies that matter to you "
        "and who answers what. Nothing it suggests is used until you keep it. When this is off, the tally of who "
        "you deal with is still kept and nothing is suggested from it.",
        json_schema_extra={"internal": True},
    )
    person_look_every_days: int = Field(
        7,
        ge=1,
        le=90,
        description="How many days pass between one look at who you deal with and the next.",
        json_schema_extra={"choices": "look_days"},
    )
    person_look_entries: int = Field(
        40,
        ge=1,
        le=500,
        description="The most people and companies from the tally of who you deal with (counts and names, never "
        "message text) that one look shows the assistant. The ones who aren't in People yet come first: those you "
        "write to, then those you deal with most.",
        json_schema_extra={"internal": True},
    )
    person_look_on_file: int = Field(
        8,
        ge=0,
        le=500,
        description="How many of the entries one look shows may be people already in People, so the assistant can "
        "learn who answers what. They never take more than half of a look. 0 shows none.",
        json_schema_extra={"internal": True},
    )
    person_look_min_messages: int = Field(
        2,
        ge=1,
        le=1000,
        description="The fewest messages, from and to you together, that an address needs before a look at who you "
        "deal with shows it to the assistant.",
        json_schema_extra={"internal": True},
    )
    person_look_series: int = Field(
        20,
        ge=0,
        le=200,
        description="The most repeating calendar entries (title and time only) that one look at who you deal with "
        "shows the assistant. 0 shows none.",
        json_schema_extra={"internal": True},
    )
    person_look_slot_weeks: int = Field(
        3,
        ge=2,
        le=52,
        description="How many different weeks an entry with no repeat rule must turn up at the same weekday and time, "
        "under the same title, before a look at who you deal with shows it to the assistant as a slot you keep "
        "week after week.",
        json_schema_extra={"internal": True},
    )


class DispatchFile(FileModel):
    max_input_chars: int = Field(
        60000,
        ge=1000,
        description="The largest input read in one call, in characters. A longer mail or other watched item is read "
        "in part, the newest message first, and its line says what wasn't read; anything longer that you hand in is "
        "not read, and you are asked for a shorter part.",
    )
    scan_max_chars: int = Field(
        SCAN_MAX_CHARS,
        ge=10_000,
        le=50_000_000,
        description="How many characters of one input are searched for new words, people's names and postal "
        "addresses: the first part and the last part of a longer input. The whole input is still kept and read by the "
        "assistant; only the middle of a very long one isn't searched, so a huge message can't hold up the app.",
    )
    term_scan_seconds: float = Field(
        TERM_SCAN_SECONDS,
        gt=0,
        le=60,
        description="The longest the search of one input for words the workspace doesn't know may take, in seconds. "
        "Past it, the words found so far are the ones offered, so an odd message can't hold up the app.",
    )
    fix_rounds: int = Field(1, ge=0, le=3, description="How many times a failing answer goes back to the AI.")
    retries: int = Field(
        2,
        ge=0,
        le=5,
        description="How many times a run that gave no usable answer, or failed, is tried again by itself before it "
        "goes to you with why.",
    )
    keep_stopped_answer_chars: int = Field(
        20000,
        ge=0,
        le=200000,
        description="How many characters of the assistant's last answer are kept on a request that stops for you, "
        "with each round's reasons, so you can see what went wrong. Kept on this computer only; 0 keeps no answer.",
    )
    retry_wait_seconds: int = Field(
        30,
        ge=1,
        le=3600,
        description="The wait before the first automatic retry; each later one waits twice as long as the one before.",
    )
    offline_check_seconds: int = Field(
        60,
        ge=5,
        le=3600,
        description="How long work that found no network connection waits before the assistant looks again. "
        "While there still is none it looks less and less often, at most 5 minutes apart. Being offline never uses up "
        "the automatic tries.",
    )
    offline_line_after_minutes: int = Field(
        60,
        ge=1,
        le=1440,
        description="How long work may wait for the network before Today asks you to check the connection. Most "
        "waits clear within minutes of opening the lid, so the default is an hour.",
    )
    no_work_tries: int = Field(
        5,
        ge=0,
        le=20,
        description="How many runs in a row may do no work (the program only printed a banner, or the call was cut "
        "off by the computer sleeping) before the request comes to you. Such a run is no try and uses up no automatic "
        "retry; each waits, with the wait doubling, then runs again.",
    )
    sleep_gap_seconds: int = Field(
        30,
        ge=1,
        le=3600,
        description="How much longer a failed call's clock time may be than the time the computer was awake before the "
        "call is taken as cut off by the computer sleeping. A call cut off that way did no work.",
    )
    cleaning: CleaningSettings = Field(default_factory=CleaningSettings, description="Input cleaning before AI calls.")
    ask: AskSettings = Field(default_factory=AskSettings, description="What a question to the assistant reads.")
    knowledge: KnowledgeSettings = Field(
        default_factory=KnowledgeSettings, description="What each run is given from what the assistant has learned."
    )


# ---- config/checks.yaml and config/language.yaml ---------------------------------------------------------------------

Severity = Literal["refuse", "return", "warn", "off"]


def _default_lints() -> dict[str, Severity]:
    return {
        "blocked-wording": "return",
        "run-on-list": "return",
        "near-duplicate-action": "return",
        "near-duplicate-promise": "return",
        "ending-reading": "return",
        "reply-not-needed": "return",
        "fact-from-notice": "return",
        "fact-repeated": "return",
        "sender-not-confirmed": "return",
        "stale-fact": "return",
        "project-unfiled": "return",
        "evidence-fit": "return",
        "another-order": "return",
        "goes-with-it": "return",
        "number-as-written": "return",
        "question-unanswered": "return",
        "answer-part-unbacked": "return",
        "already-known": "return",
        "near-duplicate-question": "warn",
        "question-reworded-before": "return",
        "summary-first-person": "return",
        "several-questions": "return",
        "question-without-stake": "return",
        "unnamed-recipient": "return",
        "unverified-quote": "return",
        "unverified-name": "warn",
        "asks-to-take-away": "return",
        "one-day-generalized": "return",
        "report-without-data": "return",
        "unknown-link": "return",
        "version-number": "return",
        "summary-is-status": "return",
        "summary-loses-stop": "return",
        "holds-secret": "return",
        "unlinked-made": "return",
        "watched-project": "return",
        "other-team-item": "return",
        "stance": "return",
        "rejected-ask": "return",
        "understand-tracks": "return",
        "chase-too-soon": "return",
        "question-changes-nothing": "return",
        "bookkeeping": "return",
        "long-quote": "return",
        "fact-is-raw-run": "return",
        "singling-out": "return",
        "message-without-subject": "return",
        "action-stands-alone": "return",
        "reasoning-in-title": "return",
        "question-is-statement": "return",
        "vague-question": "return",
        "thread-promise-unanswered": "return",
        "own-request-not-promise": "return",
        "own-promise-missed": "return",
        "quoted-in-own-mail": "return",
        "team-we-one-owner": "return",
        "promise-as-fact": "return",
        "someone-given-owner": "return",
        "due-move-missed": "return",
        "due-reading-differs": "return",
        "undated-todo": "return",
        "message-as-todo": "return",
        "senders-own-project": "return",
        "hold-as-note": "return",
        "undecided-as-note": "return",
        "kind-is-the-item": "return",
        "asked-draft-missing": "return",
        "note-on-the-reading": "refuse",
        "owner-asked-after-given": "return",
        "leap-day-without-year": "return",
        "guess-not-applied": "off",
        "away-span-long": "return",
        "own-note-kept-nothing": "return",
        "promise-left-out": "return",
        "due-on-day-off": "return",
        "owed-to-missing": "return",
        "project-start-as-fact": "return",
        "decision-from-list": "return",
        "decided-as-fact": "return",
        "claim-asked-of-the-person": "return",
        "reply-question-first": "return",
        "owner-mail-unanswered": "return",
        "promise-owed-to-reader": "return",
    }


class NearDuplicateActionTuning(ConfigModel):
    similarity: float = Field(
        0.8,
        ge=0,
        le=1,
        description="How alike a new action's words must be to an open or done action to count as a near-duplicate: "
        "0 flags any action that shares a word, 1 only one with the same words.",
    )
    date_window_days: int = Field(
        3,
        ge=0,
        le=60,
        description="How many days apart the dates of an identical repeat of the same input (the same words and the "
        "same quoted passage) may be and still be folded into the promise it already made. Whether a different "
        "input's promise is the same one is the assistant's to say, never a date window's.",
    )


class NearDuplicateMeetingTuning(ConfigModel):
    similarity: float = Field(
        0.8,
        ge=0,
        le=1,
        description="How alike a meeting added in one line must be to one already on the calendar to count as the "
        "same one: 0 counts any shared word, 1 only the same words.",
    )
    minutes: int = Field(
        30,
        ge=0,
        le=720,
        description="How many minutes apart two meetings with alike words may start and still be the same meeting.",
    )


class AlreadyKnownTuning(ConfigModel):
    similarity: float = Field(
        0.7,
        ge=0,
        le=1,
        description="How much of a question's or report's subject a recorded fact or a piece of knowledge must hold "
        "for it to count as already answering it: 0 counts any shared words, 1 only a fact holding every word.",
    )


class NearDuplicateQuestionTuning(ConfigModel):
    similarity: float = Field(
        0.8,
        ge=0,
        le=1,
        description="How alike a new question's words must be to an open question to the same person, or one answered "
        "recently, to count as a near-duplicate: 0 flags any question that shares a word, 1 only one with the same "
        "words.",
    )
    days: int = Field(
        14,
        ge=0,
        le=3650,
        description="How many days back a question answered by the same person is still compared with a new one. "
        "Open questions are always compared.",
    )
    closed_similarity: float = Field(
        0.5,
        ge=0,
        le=1,
        description="How alike a new question's words must be to one answered or dropped before, of any age, for the "
        "assistant to be told it may be asking it again in other words. Questions that name the same ticket or record "
        "need only half this likeness. The assistant decides whether it is the same question.",
    )


class SeveralQuestionsTuning(ConfigModel):
    minimum: int = Field(
        2,
        ge=2,
        le=20,
        description="How many things a question's or decision's title or text may ask before it counts as several "
        "questions, which are each asked on their own, so each has its own answer. Two sentences that ask are two, and "
        "so is one sentence that asks two things; the alternatives of one choice are one question.",
    )


class OwnerSuggestionTuning(ConfigModel):
    match: float = Field(
        0.5,
        gt=0,
        le=1,
        description="How much of a routing entry's topic an action's words must hold for the entry to suggest who "
        "owns it: 0 counts any shared word, 1 only an action that holds every word of the topic.",
    )


class UnverifiedQuoteTuning(ConfigModel):
    min_words: int = Field(
        3,
        ge=1,
        le=50,
        description="How many words a passage in quotation marks must have for the check that quoted words are in the "
        "material cited: shorter ones are taken as a name or a term in quotation marks, not as a quote.",
    )


class LongQuoteTuning(ConfigModel):
    max_words: int = Field(
        25,
        ge=3,
        le=200,
        description="The most words a passage in quotation marks may have in text written for someone else; anything "
        "longer is a link or a summary instead.",
    )


class RawFactTuning(ConfigModel):
    min_words: int = Field(
        12,
        ge=3,
        le=200,
        description="The fewest words a fact needs before the check that it isn't a copy of the source's own words "
        "applies: a short fact may be the words as they stood.",
    )
    copied_share: float = Field(
        0.8,
        gt=0,
        le=1,
        description="How much of a fact's words, as one unbroken run found in the source, make it a copy rather than "
        "a sentence written about it (0 to 1).",
    )
    caps_run: int = Field(
        2,
        ge=0,
        le=20,
        description="How many capitalized words in a row mark a fact as a copied label or heading; zero turns this "
        "part of the check off.",
    )
    label_run: int = Field(
        3,
        ge=0,
        le=20,
        description="How many labels with a colon and a value ('Unit size: 10x10') in one fact mark it as copied "
        "form fields; zero turns this part of the check off.",
    )


class ActionStandsAloneTuning(ConfigModel):
    min_words: int = Field(
        2,
        ge=1,
        le=20,
        description="The fewest words an action may have: one with fewer is a bare verb that says nothing about what "
        "to do it to.",
    )


class LintTuning(ConfigModel):
    """Settings of the core lints that have more than a severity: one entry per lint, named as the lint is in `lints`
    with underscores for hyphens, so each setting has a plain dotted key and environment variable."""

    near_duplicate_action: NearDuplicateActionTuning = Field(
        default_factory=NearDuplicateActionTuning, description="Settings of the near-duplicate action check."
    )
    near_duplicate_question: NearDuplicateQuestionTuning = Field(
        default_factory=NearDuplicateQuestionTuning, description="Settings of the near-duplicate question check."
    )
    near_duplicate_meeting: NearDuplicateMeetingTuning = Field(
        default_factory=NearDuplicateMeetingTuning,
        description="Settings of the check that a meeting added in one line isn't one already on the calendar.",
    )
    already_known: AlreadyKnownTuning = Field(
        default_factory=AlreadyKnownTuning,
        description="Settings of the check that a question or report isn't about something already recorded.",
    )
    several_questions: SeveralQuestionsTuning = Field(
        default_factory=SeveralQuestionsTuning,
        description="Settings of the check that a question or decision holds one question.",
    )
    owner_suggestion: OwnerSuggestionTuning = Field(
        default_factory=OwnerSuggestionTuning,
        description="Settings of the suggestion made for an action that has no owner.",
    )
    unverified_quote: UnverifiedQuoteTuning = Field(
        default_factory=UnverifiedQuoteTuning,
        description="Settings of the check that words in quotation marks are in the material cited.",
    )
    action_stands_alone: ActionStandsAloneTuning = Field(
        default_factory=ActionStandsAloneTuning,
        description="Settings of the check that an action is worded to be read on its own.",
    )
    long_quote: LongQuoteTuning = Field(
        default_factory=LongQuoteTuning,
        description="Settings of the check that text for someone else doesn't quote long passages back.",
    )
    raw_fact: RawFactTuning = Field(
        default_factory=RawFactTuning,
        description="Settings of the check that a fact is a sentence, not a run of the source's own words.",
    )


class ChecksFile(FileModel):
    lints: dict[str, Severity] = Field(
        default_factory=_default_lints,
        description="How strict each soft check is. A check named here is laid over the shipped list: one that isn't "
        "named keeps its shipped severity, and a check is off only where it says off.",
        json_schema_extra={"laid_over": True},
    )
    projects: dict[str, dict[str, Severity]] = Field(
        default_factory=dict,
        description="Severities for one project's work, by project id then check, over the ones above (a rule "
        "switched off for one piece of work only).",
    )
    tuning: LintTuning = Field(
        default_factory=LintTuning, description="Settings of the soft checks that have more than a severity."
    )


#: What the app fills into each of its lines, by the setting that holds the line.
MESSAGE_BLANKS: dict[str, tuple[str, ...]] = {
    "quiet_subject": ("text",),
    "nudge_intro": ("count", "date"),
    "nudge_intro_one": ("date",),
    "nudge_promise_intro": ("count", "date"),
    "nudge_promise_intro_one": ("date",),
    "nudge_promise_intro_undated": ("count",),
    "nudge_overdue": ("date",),
    "nudge_due": ("date",),
    "nudge_promise_ask_dated_one": ("date",),
    "nudge_second_intro": ("date",),
    "called_off_notice": ("item",),
    "source_by_person": ("who", "date"),
    "source_input": ("date", "what"),
    "source_recorded": ("date",),
    "withheld_where": ("name",),
    "resourced_summary": ("count",),
    "stale_fact": ("fact", "as_of", "days", "limit"),
    "withheld_name": ("where", "name"),
    "assistant_named_like_person": ("name",),
    "mentioned_name": ("where", "name"),
    "folded_note": ("text", "quote"),
    "merged_note": ("text",),
    "merged_reason": ("text",),
    "folded_reason": ("text",),
    "part_of_meaning": ("project",),
    "part_of_reason": ("project",),
    "merged_other": ("facts",),
    "merged_was": ("facts",),
    "merged_day": ("day",),
    "merged_day_unsure": ("day",),
    "merged_reply": ("name",),
    "merged_said_by": ("name",),
    "merged_reminder": ("when",),
    "merged_effort": ("minutes",),
    "merged_lead": ("days",),
    "merged_repeat": ("phrase",),
    "merged_entry": ("title",),
    "merged_hold": ("what",),
}


class MessageSettings(ConfigModel):
    greeting: str = Field("Hi {first_name},", description="The first line of a copied message.")
    actions_heading: str = Field("To-dos with you:", description="The line above someone's action items.")
    closing: str = Field("Thanks!", description="The last line of a copied message.")
    quiet_intro: str = Field(
        "Checking in on this:",
        description="The line above a promise in a follow-up message written from a line about a promise gone quiet.",
    )
    quiet_subject: str = Field(
        "Checking in: {text}",
        description="The subject of a follow-up message written from a line about a promise gone quiet: {text} is the "
        "promise.",
    )
    nudge_intro: str = Field(
        "Following up on {count} things from my note on {date}:",
        description="The line above the list in a follow-up message: {count} is how many things it lists and {date} "
        "is when the first message about them went out.",
    )
    nudge_intro_one: str = Field(
        "Following up on one thing from my note on {date}:",
        description="The same line when the follow-up message lists one thing.",
    )
    nudge_second_intro_undated: str = Field(
        "Checking in again on:",
        description="The line above the list in a second or later follow-up message when the record does not show "
        "the day the first message about them went out, or they went out on different days, so no day is said.",
    )
    nudge_promise_intro: str = Field(
        "Checking in on {count} things you said you would do, from {date}:",
        description="The line above the list in a follow-up message about promises made to you that you never wrote "
        "about: {count} is how many it lists and {date} is the day they were said or received.",
    )
    nudge_promise_intro_one: str = Field(
        "Checking in on something you said you would do, from {date}:",
        description="The same line when the follow-up message lists one promise; {date} is the day it was said or "
        "received.",
    )
    nudge_promise_intro_undated: str = Field(
        "Checking in on {count} things:",
        description="The line above the list when the record has no day for the promises it lists, what it lists went "
        "out on different days, or the list mixes promises with things you wrote about: {count} is how many it lists. "
        "No day is said.",
    )
    nudge_promise_intro_one_undated: str = Field(
        "Checking in on this:",
        description="The same line when the follow-up message lists one promise and the record has no day for it.",
    )
    nudge_promise_ask: str = Field(
        "When do you expect each to be ready?",
        description="The line under the list in a follow-up message about promises made to you.",
    )
    nudge_promise_ask_one: str = Field(
        "When do you expect it to be ready?",
        description="The same line when the follow-up message lists one promise.",
    )
    nudge_promise_ask_dated: str = Field(
        "Are these still on track?",
        description="The line under the list in a follow-up message about promises made to you, when each has a day "
        "that is still ahead.",
    )
    nudge_promise_ask_dated_one: str = Field(
        "Is it still on track for {date}?",
        description="The same line when the follow-up message lists one promise: {date} is the day it is promised for.",
    )
    nudge_ask: str = Field(
        "A quick yes or no, or a date, for each is plenty.",
        description="The line under the list in a follow-up message, asking for the smallest useful reply.",
    )
    nudge_ask_one: str = Field(
        "A quick yes or no, or a date, is plenty.",
        description="The same line when the follow-up message lists one thing.",
    )
    nudge_overdue: str = Field(
        "(it was due {date})",
        description="What follows an action in a follow-up message when its due date has passed: {date} is that date.",
    )
    nudge_due: str = Field(
        "(due {date})",
        description="What follows an action in a follow-up message that lists several, when its day is still ahead: "
        "{date} is that date.",
    )
    nudge_second_intro: str = Field(
        "Checking in again on what I first asked on {date}:",
        description="The line above the list in a second or later follow-up message: {date} is when the first message "
        "went out.",
    )
    nudge_second_ask: str = Field(
        "Is there someone else I should ask, or a date I can plan around?",
        description="The line under the list in a second or later follow-up message.",
    )
    called_off_notice: str = Field(
        "No longer needed, thanks: {item}",
        description="The one line drafted for someone who was already told about an action when it is called off, for "
        "you to send: {item} is the action. Nothing is sent by itself.",
    )
    called_off_subject: str = Field(
        "No longer needed",
        description="The subject of the note drafted for someone who was already told about an action when it is "
        "dropped and you chose to draft the note. The note's body is the line above. Nothing is sent until you say "
        "yes.",
    )
    source_by_person: str = Field(
        "{who}, {date}",
        description="What a history line's source says when the evidence is one known person (an input from them, or "
        "the person's own note): {who} is their name and {date} the day. Never the assistant.",
    )
    source_input: str = Field(
        "the {date} {what}",
        description="What a history line's source says when the evidence is an input that is not from one known "
        "person: {date} is the day it came in and {what} its title. Never the assistant.",
    )
    source_recorded: str = Field(
        "recorded {date}",
        description="What a history line's source says when nothing shows where the change came from: {date} is the "
        "day it was recorded.",
    )
    source_date_format: str = Field(
        "%b %d",
        description="How the day in a history line's source is written: pick one; each shows today's date written "
        "that way.",
        json_schema_extra={"choices": "date_formats"},
    )
    withheld_where: str = Field(
        "the message to {name}",
        description="How a message to one person is named in the reason it is held back: {name} is the person.",
    )
    undo_no_answer: str = Field(
        "The service gave no answer to taking this back. Look in it to see whether it was.",
        description="The reason shown when the service gave no clear answer to taking back a sent act, so the act "
        "stays sent and the person looks for themselves.",
    )
    resourced_summary: str = Field(
        "Took the assistant's name out of {count} history lines and said where each came from",
        description="The line saying what the sweep did when it re-sourced history lines that named the assistant: "
        "{count} is how many lines.",
    )
    resourced_label: str = Field(
        "Put where the change came from in a history line instead of the assistant's name",
        description="The line for one project's history lines in that change.",
    )
    stale_fact: str = Field(
        "Check this: {fact} was true as of {as_of}, {days} days ago, and facts of this kind are trusted for {limit} "
        "days. Confirm it still holds before this goes to anyone.",
        description="The line held with a draft for someone else that states a fact older than its freshness limit: "
        "{fact} is the fact, {as_of} the day it was true as of, {days} how old it is and {limit} the limit for its "
        "kind.",
    )
    withheld_name: str = Field(
        "Held back: {where} credits {name}, your assistant. Reword it, or say {name} is a person.",
        description="Why a message for someone else is not offered to copy: {where} says which part names the "
        "assistant and {name} is the name it holds.",
    )
    assistant_named_like_person: str = Field(
        "{name} is also the name of someone in People, so a message that credits {name} will be taken to mean that "
        "person and go out. Pick another name if the assistant should never be credited.",
        description="The warning shown when the person names the assistant after someone in People: {name} is the "
        "name. The name is kept all the same.",
    )
    mentioned_name: str = Field(
        "This mentions {name}, your assistant's name. Check it means someone else before this goes out.",
        description="The warning shown on a draft for someone else that mentions a name the assistant goes by (or "
        "went by) without attributing anything to it: {where} says which part mentions it and {name} is the name. "
        "The draft can still be sent.",
    )
    folded_note: str = Field(
        "Also came up: {text} (\u201c{quote}\u201d)",
        description="The line added to an action's notes when another action is added to it instead of being kept "
        "apart: {text} is the other action and {quote} the words it came from.",
    )
    merged_note: str = Field(
        "Merged with: {text}",
        description="The line added to an action's notes when another action that said the same is merged into it: "
        "{text} is the other action.",
    )
    merged_other: str = Field(
        "The one merged in said: {facts}",
        description="The line added to an action's notes when another action merged into it held something else than "
        "it does, where only one can be kept: {facts} is what the other one said.",
    )
    merged_was: str = Field(
        "This one said: {facts}",
        description="The line added to an action's notes when another action merged into it gave it an earlier or a "
        "surer day: {facts} is the day it had itself.",
    )
    merged_day: str = Field(
        "due {day}", description="What the note of a merge says of the other one: its due day: {day}."
    )
    merged_day_unsure: str = Field(
        "due {day}, to be checked",
        description="What the note of a merge says of the other one: its due day, read without being certain: {day}.",
    )
    merged_reply: str = Field(
        "a reply to {name}",
        description="What the note of a merge says of the other one: a reply it owed to somebody else: {name}.",
    )
    merged_said_by: str = Field(
        "said by {name}", description="What the note of a merge says of the other one: who said it: {name}."
    )
    merged_reminder: str = Field(
        "a reminder on {when}",
        description="What the note of a merge says of the other one: when it would remind the person: {when}.",
    )
    merged_effort: str = Field(
        "about {minutes} minutes",
        description="What the note of a merge says of the other one: how long it takes: {minutes}.",
    )
    merged_lead: str = Field(
        "{days} working days to prepare",
        description="What the note of a merge says of the other one: how many working days before its day it starts.",
    )
    merged_repeat: str = Field(
        "repeats {phrase}",
        description="What the note of a merge says of the other one: how it repeats, in its words: {phrase}.",
    )
    merged_entry: str = Field(
        "belongs to {title}",
        description="What the note of a merge says of the other one: the calendar entry it belongs to: {title}.",
    )
    merged_hold: str = Field(
        "waiting for {what}",
        description="What the note of a merge says of the other one: what it is on hold for: {what}.",
    )
    merged_draft: str = Field(
        "a text the assistant wrote for it, kept on that to-do",
        description="What the note of a merge says of the other one when both had a text written for them: the kept "
        "one's stays, and the other's is still on the to-do merged in.",
    )
    merged_reason: str = Field(
        "Merged into \u201c{text}\u201d",
        description="Why an action that was merged into another is closed as dropped: {text} is the action it went "
        "into.",
    )
    folded_reason: str = Field(
        "Added to \u201c{text}\u201d instead",
        description="Why an action that was added to another one is closed as dropped: {text} is the action it "
        "went into.",
    )
    link_not_read: str = Field(
        "Not read: nothing set up can open this link",
        description="What a project added from a link is labeled when no source set up reads that address, so the "
        "project is not filled in from the link's words alone.",
    )
    part_of_meaning: str = Field(
        "A name for {project}.",
        description="What the glossary entry says when the person tells the assistant that words it took for a new "
        "project are a name for an existing one: {project} is that project's name.",
    )
    part_of_reason: str = Field(
        "Filed under {project} instead",
        description="Why a proposed project is set aside when the person says it is part of another: {project} is "
        "the project the work went under.",
    )
    not_a_project_meaning: str = Field(
        "Not a project.",
        description="What the glossary entry says when the person tells the assistant that words it took for a "
        "project are not one.",
    )
    not_a_project_reason: str = Field(
        "You said this isn't a project",
        description="Why a proposed project is set aside when the person says the words aren't a project.",
    )
    date_format: str = Field(
        "%a, %b %d",
        description="How dates appear in messages: pick one; each shows today's date written that way.",
        json_schema_extra={"choices": "date_formats"},
    )
    date_time_format: str = Field(
        "%a, %b %d, %Y, %H:%M",
        description="How a date and time appear in the assistant's notes and other text it writes, in your time "
        "zone: pick one; each shows the present moment written that way.",
        json_schema_extra={"choices": "date_time_formats"},
    )

    @field_validator("greeting")
    @classmethod
    def _greeting_fills_in(cls, value: str) -> str:
        return fill_ins.check(value, ["first_name"], "a greeting")

    @field_validator("closing")
    @classmethod
    def _closing_has_no_blanks(cls, value: str) -> str:
        return fill_ins.check(value, [], "a closing is sent as it is written, so it")

    @field_validator(*MESSAGE_BLANKS)
    @classmethod
    def _message_fills_in(cls, value: str, info: ValidationInfo) -> str:
        return fill_ins.check(value, MESSAGE_BLANKS[str(info.field_name)], "this line")

    @field_validator("date_format", "date_time_format", "source_date_format")
    @classmethod
    def _date_can_be_written(cls, value: str) -> str:
        return fill_ins.check_date_format(value)


SHIPPED_LIST = "Not set by default: the core's shipped list is used, and setting this replaces that whole list."
SHIPPED_BY_MEANING = (
    "Not set by default: the core's shipped words are used for every meaning, and a meaning set here replaces the "
    "shipped words of that meaning alone."
)


def word_list(description: str, *, meaning: bool = False) -> Any:
    """A language word list: not set by default, because the core ships it (`engine/language_words.py` reads it, and
    the workspace's own value replaces it)."""
    return Field(None, description=f"{description} {SHIPPED_BY_MEANING if meaning else SHIPPED_LIST}")


class SecretWords(ConfigModel):
    """The words that mark a password, a code or an account number in a text (design 6.7, `engine/secret_words.py`)."""

    words_group: ClassVar[str] = "secrets"

    labels: list[str] | None = word_list(
        "Words that name a password, an access code, a one-time code or a key ('password', 'alarm code', 'PIN'): the "
        "value right after one, or before one ('4471 is the alarm code'), is a secret. Whole words, ignoring case."
    )
    phrase_labels: list[str] | None = word_list(
        "The same for a secret made of several words ('passphrase'), so all the words after its colon are the value."
    )
    account_labels: list[str] | None = word_list(
        "Words that name a full account or card number ('account number'). The value counts from eight digits on, so "
        "the last four alone never do."
    )
    code_labels: list[str] | None = word_list(
        "Words that name a one-time code only when the text around them says so ('code', 'confirmation code'), and "
        "only when the value is digits."
    )
    code_context_words: list[str] | None = word_list(
        "What the text around such a code says when it is one to get in with ('expires in', 'do not share')."
    )
    link_words: list[str] | None = word_list(
        "Words between the name of a secret and its value ('is', 'changed to', 'will be')."
    )
    place_words: list[str] | None = word_list(
        "Words that lead what a secret is for, between its name and its value ('the code for the side door is')."
    )
    lead_words: list[str] | None = word_list(
        "Words right before the name of a secret when its value came first ('4471 is the alarm code')."
    )
    plain_values: list[str] | None = word_list(
        "Plain words that follow the name of a secret and are never its value ('expired', 'required')."
    )
    number_words: list[str] | None = word_list(
        "Words that lead a number that is no secret ('tracking', 'order', 'room'), so a long one on the same line is "
        "never read as a card number."
    )
    give_words: list[str] | None = word_list(
        "Words with which the person asks for something to be in a draft ('send', 'tell', 'include')."
    )
    keep_back_words: list[str] | None = word_list(
        "Words with which the person keeps something out of a draft ('without the alarm code', 'don't send it', 'take "
        "the code out'). ' ... ' stands for up to a few words between two."
    )
    refusing_words: list[str] | None = word_list(
        "Those of `keep_back_words` that only say no ('not', 'never', 'can't'). They keep a thing out where they "
        "refuse to give it ('don't send the code', 'no code'), and not where they say something else ('she can't get "
        "in')."
    )
    earlier_words: list[str] | None = word_list(
        "Words before the name of a secret that mean another than the one kept now ('the old alarm code')."
    )
    newer_words: list[str] | None = word_list(
        "Words before a password or a code that say it takes the place of the one before it ('the code changed to')."
    )
    leaving_words: list[str] | None = word_list(
        "Those of `keep_back_words` that keep a thing out only when it is named after them ('without the code'), "
        "and say nothing about it elsewhere ('without a greeting')."
    )
    later_words: list[str] | None = word_list(
        "Words that say a thing is only too early ('not before Friday', 'don't send it yet')."
    )
    lacking_words: list[str] | None = word_list(
        "Words after 'can't' or 'don't' that say the person lacks a thing, and not that they keep it out "
        "('I can't find the code')."
    )
    put_back_words: list[str] | None = word_list(
        "Words with which the person, sending a draft back, asks for what was left out of it ('you left it out')."
    )
    greeted_words: list[str] | None = word_list("Words after a greeting that name nobody ('Hi there', 'Hello again').")
    cause_words: list[str] | None = word_list(
        "Words that begin why or what for, after what is asked ('send Ana the code because she can't get in')."
    )
    put_words: list[str] | None = word_list(
        "Those of `give_words` that put a thing in a draft whatever was said before ('yes, put it in', 'add it back')."
    )
    reader_words: list[str] | None = word_list(
        "Words for whoever writes ('send us the code'). In a line that may be somebody else's they mark a pasted "
        "message."
    )
    not_keeping_words: list[str] | None = word_list(
        "Words that hold one of those and still ask for the thing ('don't forget the alarm code')."
    )
    short_labels: list[str] | None = word_list(
        "Short names for a password that count only with a colon or an equals sign after them ('pw: ...'), since they "
        "are ordinary words anywhere else."
    )
    pair_labels: list[str] | None = word_list(
        "Words that lead a name and its password on one line ('Wi-Fi: <network> / <password>'): what stands after the "
        "slash is the value."
    )
    place_labels: list[str] | None = word_list(
        "Places and things a code opens: 'the code for the side door is ...' holds a value, whatever "
        "stands around them."
    )
    lock_labels: list[str] | None = word_list(
        "Things with a number of their own that a number after a colon opens ('Safe: ...')."
    )
    your_words: list[str] | None = word_list(
        "Words that say a code is the reader's own ('your code is ...'), which makes it one to get in with."
    )
    gap_words: list[str] | None = word_list(
        "Words that may stand between the name of a secret and what says its value ('the password you need is ...')."
    )
    plain_code_words: list[str] | None = word_list(
        "Words before 'code', 'PIN' or 'pass' that make it an ordinary one ('discount code', 'zip code', 'bowling "
        "pin', 'boarding pass')."
    )
    map_words: list[str] | None = word_list("Words after a number that make a pin before it one on a map or a board.")
    use_words: list[str] | None = word_list(
        "Words right before a value that is given with no name ('use ... to sign in', 'type ...'). A plain word or a "
        "short number already known as a secret is found on its own only after one of them."
    )
    entry_words: list[str] | None = word_list(
        "What a number is used for when it is a code to get in with ('use ... to sign in')."
    )
    key_starts: list[str] | None = word_list(
        "How the keys services give out begin, in their exact capitals. One of them and a long run of letters and "
        "digits is a key, with no word beside it."
    )
    named_key_labels: list[str] | None = word_list(
        "Words for a service's key that people give a name ('the API key Release Test'). Plain words after one of them "
        "that the message shows as its name are kept; the key itself never is."
    )
    link_names: list[str] | None = word_list(
        "The names of the parts of a link that carry a token or a password ('?token=...'). The value counts from "
        "sixteen characters on, and from four when the name is a password's."
    )
    opening_words: list[str] | None = word_list(
        "Words that may stand before what the person asks for ('please', 'can you') and still leave it a request."
    )
    draft_words: list[str] | None = word_list(
        "Words with which the person asks for a message ('draft', 'write', 'reply')."
    )
    message_words: list[str] | None = word_list(
        "Words for what is written to someone ('answer this mail'): after one of them, the lines below may be a "
        "message that was pasted in."
    )
    person_words: list[str] | None = word_list(
        "Words that stand for the people something is given to ('send them the alarm code'), known or not ('the team')."
    )
    follow_words: list[str] | None = word_list(
        "Words a sentence after the request may begin with ('She says it is urgent'), so it isn't read as somebody "
        "else's words, and words that sign a message ('Thanks, <name>')."
    )
    below_words: list[str] | None = word_list(
        "Words that ask for something to be done with words that stand below ('reply', 'translate'): only the line "
        "they are in counts as the person's own."
    )
    list_labels: list[str] | None = word_list(
        "Names several codes go by that hardly mean anything else ('backup code', 'recovery code'), each without its "
        "ending for several: a list under one is codes whatever the rest of its line says."
    )
    list_words: list[str] | None = word_list(
        "Words that say a list of codes follows ('here are', 'below', 'keep'): with one of them near 'backup codes', "
        "the lines under it are read as the codes."
    )
    list_words: list[str] | None = word_list(
        "Words that say a list of codes follows ('here are', 'below', 'keep'): with one of them near 'backup codes', "
        "the lines under it are read as the codes."
    )
    greeting_words: list[str] | None = word_list(
        "Words a message to somebody opens with. What follows one in the person's note may be a message they pasted, "
        "so it never counts as them asking for a secret to be given."
    )
    card_names: list[str] | None = word_list("Names for a payment card's number, for one found by its shape alone.")
    iban_names: list[str] | None = word_list("Names for a bank account's number, for one found by its shape alone.")
    key_names: list[str] | None = word_list(
        "Names for a key, a token or a link with one in it, for one found by its shape alone."
    )
    to_words: list[str] | None = word_list("Words before the person something is given to ('the alarm code to Ana').")
    for_words: list[str] | None = word_list(
        "Words before what a password or a code is for, or whose it is ('the password for the studio'). One known for "
        "something else is not the one asked for."
    )
    and_words: list[str] | None = word_list(
        "Words that join two things in one sentence ('leave the plan out and send her the alarm code')."
    )
    pointing_words: list[str] | None = word_list(
        "Words that point at something said before or pasted below ('reply to this', 'don't send it')."
    )


class ToYou(ConfigModel):
    """The words by which what the assistant wrote about the person is said to them as "you" (`engine/to_you.py`)."""

    words_group: ClassVar[str] = "to_you"

    person_words: list[str] | None = word_list(
        'What the person is called where words aren\'t said to them ("the user"): on their screens "you" stands there.'
    )
    after_person: list[str] | None = word_list(
        'Words that, right after one of those, show the person is meant ("gave the user a form", not "the user guide").'
    )
    verbs: list[str] | None = word_list(
        'Verbs as they go with a name and as they go with "you", two words each ("has have"). Other verbs lose their '
        '"s" where it is plain who does what.'
    )
    how_often: list[str] | None = word_list('Words that may stand between the person and the verb ("always carries").')
    clause_words: list[str] | None = word_list(
        'Words that start a part of a sentence, right before who does what ("because").'
    )
    pronouns: list[str] | None = word_list(
        'Words a sentence that starts with the person goes on to call them, with what stands there when it says "you", '
        'two words each ("his your"). They change only where the sentence names nobody else.'
    )
    somebody_else: list[str] | None = word_list(
        'Words for people ("friend"). In a sentence that holds one, "he" or "she" may be them, so it stays.'
    )
    own_verbs: list[str] | None = word_list(
        'Words that, right after "you", show that it is the person who does something ("the plan you sent"), so that a '
        'message in their name says "I" there and not "me".'
    )
    name_mentions: list[str] | None = word_list(
        'Words that mark a sentence about a name itself ("booked in the name of ..."), which keeps the person\'s name.'
    )
    everyday_names: list[str] | None = word_list(
        'First names that are everyday words too ("Will", "May"). One of them alone is not taken for the person.'
    )


class ReportedSpeech(ConfigModel):
    words_group: ClassVar[str] = "reported_speech"

    verbs: list[str] | None = word_list(
        "Words that, after a name or other speaker, mark a note as repeating someone else's words: "
        '"<name> said ...". Matched as whole words, ignoring case.'
    )
    lead_words: list[str] | None = word_list(
        "Words that, before a name or other speaker, mark a note as repeating someone else's words: "
        '"per <name> ...". The speaker has to start with a capital letter, so "per week" is not a speaker. Matched '
        "as whole words, ignoring case."
    )
    own_speakers: list[str] | None = word_list(
        'Speakers that are the person themselves, so "I said" and "I told <name>" stay the person\'s own words.'
    )
    request_words: list[str] | None = word_list(
        "Words that, right after one of the speech words, mean the speaker is asking the person to do "
        'something: "<name> asked me to ..." is a request to the person, not content they report. Matched as whole '
        "words, ignoring case."
    )
    quote_min_words: int = Field(
        3,
        ge=1,
        le=50,
        description="Text in quotation marks with at least this many words is someone else's words.",
    )
    chat_line_patterns: list[str] | None = word_list(
        "Patterns (regular expressions, matched at the start of a line) for a line of a pasted chat: a "
        "time and the name of who wrote it. A note with enough such lines is a chat pasted in, which is someone "
        "else's words as a whole."
    )

    @field_validator("chat_line_patterns")
    @classmethod
    def _chat_patterns_compile(cls, value: list[str] | None) -> list[str] | None:
        return fill_ins.check_patterns(value)

    chat_min_lines: int = Field(
        2,
        ge=1,
        le=20,
        description="How many lines that look like a chat make a note a pasted chat, reported as a whole.",
    )


class LanguageFile(FileModel):
    messages: MessageSettings = Field(default_factory=MessageSettings, description="Wording of copied messages.")
    self_words: list[str] | None = word_list(
        'The words the language uses for the person themselves ("assign it to me"). A name written as one '
        "of these means the person, whatever case it is in."
    )
    internal_terms: list[str] | None = word_list(
        "Words of the app's own workings that never belong in text written for someone else (a question "
        "to them, a reply). Matched as whole words, ignoring case."
    )
    rejecting_words: list[str] | None = word_list(
        "Words in your note on a question that reject asking it at all, not its wording. The question is "
        "then dropped with your words as the reason, never reworded into a politer version of the same ask. Matched "
        "as whole words, ignoring case."
    )
    owed_words: list[str] | None = word_list(
        "Words that, in the quoted words of an action for someone on another team, show the person owes "
        'it something: a request addressed to them, such as "can you send it" or "please send the plan". Without '
        "one of them, or the person's or their team's name followed by a request word, such an action is recorded as "
        "a fact instead. Matched as whole words, ignoring case."
    )
    request_words: list[str] | None = word_list(
        "Words that, right after the person's name or their team's (a comma or colon may come between), "
        'make the words a request addressed to them: "<name>, can you ..." or "<team> will need ...". A name with '
        "none of them after it only says who something is for. Matched as whole words, ignoring case."
    )
    blocked_phrases: list[str] | None = word_list(
        "Wording not allowed in actions and shared text; actions say what to do."
    )
    unanchored_words: list[str] | None = word_list(
        "Words that point at something the reader can't see, so an action built on them can't be read on "
        'its own ("send it", "follow up on that"). A single word counts as the thing the action is done to, right '
        "after its first word and the lead words, or as its last word after a lead word; a phrase counts anywhere. "
        "Matched as whole words, ignoring case."
    )
    unanchored_lead_words: list[str] | None = word_list(
        "Words that may come between an action's first word and the thing it is done to, such as the "
        "'up on' of 'follow up on'."
    )
    reasoning_phrases: list[str] | None = word_list(
        "Words and phrases that mark the assistant's reasoning, so a to-do's or a question's title that "
        "holds one is returned: a title says what to do or ask, and the reasoning belongs in the change's summary. "
        "Matched as whole words, ignoring case; words quoted from the input don't count."
    )
    open_question_phrases: list[str] | None = word_list(
        "Words and phrases a question's title holds when it asks something wide open (\"what should have "
        'happened?"). Such a question that quotes nothing the assistant saw and offers no choices is returned once, '
        "to say what was seen and offer the choices. Matched as whole words, ignoring case."
    )
    unnamed_item_phrases: list[str] | None = word_list(
        "Words and phrases a question's title holds when it points at one item in a list without naming it (\"what "
        'is the status of this item?"). Such a question that quotes nothing the assistant saw and links nothing is '
        "returned once, to give the item's exact title, say what is recorded about it and link it. Matched as whole "
        "words, ignoring case."
    )
    choice_words: list[str] | None = word_list(
        'Words that offer alternatives to pick from in a question ("or", "either"). A question that holds one '
        "is not returned for being open. Matched as whole words, ignoring case."
    )
    singling_out_phrases: list[str] | None = word_list(
        "Words and phrases that blame someone for a miss. A draft to several people that holds one in a "
        "sentence naming one of them is returned: a discrepancy in one person's work is asked of that person alone, in "
        "a draft to them. Matched as whole words, ignoring case."
    )
    question_marks: list[str] | None = word_list(
        "The characters that end a question in the language. A question's title that doesn't end in one "
        "(a closing quote or bracket may follow) is a statement, and is returned to be asked as a question."
    )
    question_words: dict[str, list[str]] | None = word_list(
        "The words that show how many things a question asks, by what they do: ask (who, when, how), open (the start "
        "of a question answered yes or no) and join (the words that put a second question beside the first). A "
        "sentence with a second ask joined to it holds two questions. Case is ignored."
    )
    ask_lead_words: list[str] | None = word_list(
        "Words a sentence starts with when it asks someone to do something. In mail the person sent, an "
        "action quoting such a sentence (or one that ends in a question mark) is the person asking someone else, not "
        "their own promise. Matched as whole words, ignoring case."
    )
    limiting_words: dict[str, list[str]] | None = word_list(
        "The words that turn a sentence round or narrow it, by what they mean: no, without, unless, except and only. "
        "A text the assistant writes from your note, where someone else's words sat beside it, counts as yours only "
        "when it keeps each of these that the note's sentence has. Case is ignored."
    )
    limiting_word_exceptions: list[str] | None = word_list(
        'The phrases that hold a limiting word but limit nothing ("don\'t forget", "no problem"). Case is ignored.'
    )
    move_words: dict[str, list[str]] | None = word_list(
        'The words that move an item from the day or time it has now ("push it back a day", "two hours earlier"), by '
        "what they mean: later, earlier, onward (a move with no direction said, read as later), either_way (read as "
        "no direction, so the change waits), the units minutes, weeks and months, one (a, an), half and and_half, more "
        '(may stand before a unit, "two more weeks") and it (points back at the item the sentence before named). The '
        "units hours, days and working days are the date phrases' own. Up to five other words may stand inside a "
        "phrase of a direction. Case is ignored."
    )
    yes_words: list[str] | None = word_list(
        'The words in your answer about a message that plainly say yes, it is from them ("yes", "that\'s my"). With '
        "none of them, or with a no, the assistant is asked once more before anything is recorded from that message. "
        "Case is ignored."
    )
    clearing_words: list[str] | None = word_list(
        'The words that ask for a value to be taken away ("remove", "no longer"). Up to five other '
        'words may stand inside a phrase ("take the date off"). Case is ignored.'
    )
    asked_field_words: dict[str, list[str]] | None = word_list(
        "The words by which a note speaks of a field, by the field's name: a value is taken away, or something is "
        "turned on, beside someone else's words only when the note says so with one of them. action.close, action.drop "
        "and action.hold are the words for finishing, dropping and pausing an item: a no beside one in your own note "
        "stops that. A field with none is spoken of by its own name. Case is ignored."
    )
    asking_words: list[str] | None = word_list(
        "Words that frame a question rather than say what it is about; they are left out when checking "
        "whether a recorded fact already answers it."
    )
    own_promise_words: list[str] | None = word_list(
        "Words that make a sentence the person's own promise even when it also asks something: a request "
        "holding one of them is not counted as the person asking someone else. Matched as whole words, ignoring case."
    )
    claim_words: list[str] | None = word_list(
        "Words that, right after a person's name, say that person stated something (\"Kit told me it ships "
        'on the 10th"). A question to you about it is sent back once to ask that person instead. Matched as whole '
        "words, ignoring case."
    )
    project_start_words: list[str] | None = word_list(
        'Words that start a new piece of work ("we are starting the Harbor Survey"). Followed by a '
        "name in capitals that no project has, and recorded only as a fact, they are sent back once to propose the "
        "project. Matched as whole words, ignoring case."
    )
    everyday_words: list[str] | None = word_list(
        'Common words that a project named by one of them alone never files an item by ("Launch", '
        '"Home"): they would match almost any message. Matched as whole words, ignoring case. Longer names, and a '
        "project's aliases, still count."
    )
    due_move_words: list[str] | None = word_list(
        'Words that give an open action a new day ("my review can wait until the 20th"). Followed by a '
        "date and answered with only a fact or a note, they are sent back once to move the action's date. Matched as "
        "whole words, ignoring case."
    )
    unassigned_words: list[str] | None = word_list(
        'Words that leave who does something open ("someone should find out"). An action quoting one, '
        "given owners the words don't name, is sent back once to leave its owners empty so you pick one. Matched as "
        "whole words, ignoring case."
    )
    promise_words: list[str] | None = word_list(
        'Words that make a sentence someone\'s promise to do something ("Kit will send it by Friday", "Kit\'s going to '
        'send it", "She promised to send it"). '
        "Such words after a name and before a date, recorded as a fact rather than as that person's action, are sent "
        "back once. Matched as whole words, ignoring case."
    )
    promise_state_words: list[str] | None = word_list(
        'Words that, right after a promise word, make it a state rather than a promise ("will be away on '
        'the 20th"): such a sentence stays a fact. Matched as whole words, ignoring case.'
    )
    team_promise_words: list[str] | None = word_list(
        "Words that make a promise a team's rather than one person's. An action quoting one of them, owned "
        "by the message's sender alone though the words don't name them, is sent back to leave its owners empty. "
        "Matched as whole words, ignoring case."
    )
    title_min_words: int = Field(
        3,
        ge=1,
        le=12,
        description="The fewest words a title's topic may have: a shorter one from the assistant (a bare 'Noted.') "
        "gives way to the first meaningful line of what came in, but only when that line fits whole; with no whole "
        "line a short topic of two words or more stays, and with none the title says its topic is missing.",
    )
    run_on_separators: list[str] | None = word_list("Separators that mean several items were crammed in one line.")
    rule_report_phrases: list[str] | None = word_list(
        "Phrases that mark a draft report to the product's maintainers as a standing rule for the "
        "assistant rather than a request for a change to the product. Such a report is sent back to be proposed as "
        "a rule, which waits for you."
    )
    new_term_patterns: list[str] | None = word_list(
        "Patterns (regular expressions) for words in an input that look like the name of a system or an "
        "acronym: by default two or more capital letters in a row, or a word of several capitalized parts. A word "
        "that matches and is not in the glossary, the people or the projects is suggested as a new term."
    )
    new_term_ignore: list[str] | None = word_list(
        "Words that match a new-term pattern but are everyday abbreviations, never suggested as new "
        "terms. Case is ignored."
    )
    address_patterns: list[str] | None = word_list(
        "Patterns (regular expressions) for a postal address in an input: a street and number, a city with its "
        "region and postal code, or a city and region. `{region}`, `{postal}` and `{country}` stand for the lists "
        "below. The words inside an address found by one of them are never suggested as new terms. A pattern "
        "that names a list with nothing in it is left out."
    )
    address_regions: list[str] | None = word_list(
        "The codes a state, province or other region has in an address (written as is, capitals matter). Used "
        "where an address pattern says `{region}`."
    )
    address_postal_codes: list[str] | None = word_list(
        "Patterns (regular expressions) for the postal codes of the countries addresses are read in. Used where an "
        "address pattern says `{postal}`."
    )
    address_countries: list[str] | None = word_list(
        "The names a country has on the last line of an address (written as is, capitals matter). Used where an "
        "address pattern says `{country}`."
    )
    settings_search_words: dict[str, list[str]] | None = word_list(
        'Words a person may search Settings by that no setting uses ("password", "money", "sign out"), each with '
        "the words that find the same things: a search for the first finds what holds any of the others, besides what "
        "holds the typed words. Case is ignored."
    )
    known_terms_shipped: bool = Field(
        True,
        description="Never ask what an unmistakable name means: the core's list of country names, time zone names, "
        "mail folder names and well-known service names. Short abbreviations are not on it, since they often mean "
        "something particular to you. Off turns the list off; the words you add in `known_terms` still count.",
    )
    known_terms: list[str] = Field(
        default_factory=list,
        description="Words of your own that the assistant never asks the meaning of, added to the core's list of "
        "well-known words. Case is ignored.",
    )
    never_shown: list[str] = Field(
        default_factory=list, description="Words that must never appear in anything people see (model names are added)."
    )
    title_skip: list[str] | None = word_list(
        "Lines an item's title never comes from: greetings, quoted mail headers, sign-offs (regular "
        "expressions, matched at the start of a line, ignoring case). A title is taken from the first line left."
    )
    to_you: ToYou = Field(
        default_factory=ToYou,
        description='How words written about the person, such as a fact from a mail, are said to them as "you".',
    )
    reported_speech: ReportedSpeech = Field(
        default_factory=ReportedSpeech,
        description="How a typed note that repeats someone else's words is recognized. Such a note is content the "
        "person reports, whatever button it was typed on: facts and dates from it apply, but a rule or lesson from it "
        "waits for the person.",
    )
    secrets: SecretWords = Field(
        default_factory=SecretWords,
        description="The words that mark a password, a code or an account number. One that is recognized in an outside "
        "message is never written down, and goes into words for someone else or the readable export only when the "
        "person asks for it there. No list finds every one.",
    )
    already_sent_phrases: list[str] | None = word_list(
        "Phrases that say the person already sent something. When an input says so and names no one it "
        "went to, a question or action that names a recipient for it is returned: the assistant asks the person "
        "who it went to instead of guessing."
    )
    due_lead_words: list[str] | None = word_list(
        "Words that may begin the words a due date is read from and say only that a date follows "
        '("by", "on", "due", "due by", "no later than"). The date reader steps past them, so "due Oct 22" and '
        '"on the 3rd" read as the date alone. Case is ignored.'
    )
    due_ordinal_suffixes: list[str] | None = word_list(
        'The endings that make a number the day of a month ("st", "nd", "rd" and "th" of "the 25th"). '
        'With none, "the 25th" is not read as a date. Case is ignored.'
    )
    due_condition_words: list[str] | None = word_list(
        'Words that make a promise\'s due a condition or leave it open ("once the keys arrive", "after the '
        'workshop", "soon"). Due words with one of them, as whole words, that the date reader can\'t read as a date '
        "keep their words and have no date, whatever date the assistant gave. Other due words the reader can't read "
        "keep the assistant's own date, marked for you to check. Case is ignored."
    )
    due_vague_words: list[str] | None = word_list(
        'Due words that name no day at all ("shortly", "when you can"), each the whole of what was said. A to-do keeps '
        "them as its words and gets no date, whatever date the assistant gave. Case is ignored."
    )
    due_hold_words: list[str] | None = word_list(
        'The condition words that wait for something to happen ("once the keys arrive", "after the '
        'workshop", "until you publish it"). A promise whose due words hold one, and that the date reader can\'t read '
        "as a date, is paused from the start, waiting for those words. Condition words not listed here only leave "
        "the date open. Case is ignored."
    )
    due_before_words: list[str] | None = word_list(
        'The condition words after which a calendar entry may be named ("before the print sync"). When the '
        "words that follow name one entry that is still ahead, the promise is due at that entry and moves with it; "
        "when they name none, or more than one, it has no date and keeps its words. Followed by a written date, "
        'one of these words means the day before it ("before November" is the last day of October, "before '
        'November 5" is November 4). Case is ignored.'
    )
    title_day_stop_words: list[str] | None = word_list(
        "The words that, just before a day at the end of a to-do's title, show it isn't the day the to-do is due "
        '("move the meeting from Tuesday to Thursday", "the minutes of Monday"): the title is kept as typed, with no '
        "day. Case is ignored."
    )
    title_day_keep_words: list[str] | None = word_list(
        "The words that, just before a day at the end of a to-do's title, say it is the day and are part of the title "
        '("buy a present for Friday"): the to-do is due that day and its title stays whole. Case is ignored.'
    )
    title_day_hint_words: dict[str, list[str]] | None = word_list(
        "The words that, with month names, weekdays and numbers, say when something is due at the end of a to-do's "
        'title: time (the spans, "month"), which (what tells one from another, "end", "next") and small (the words '
        'between, "the"). After "by", "due", "before" or "in", words that are all of these and still name no day that '
        'can be read ("by mid-June", "in two months") are named under the add box, so you know that the to-do has no '
        "day yet. Case is ignored.",
        meaning=True,
    )
    due_span_words: list[str] | None = word_list(
        'The words before a span that says how far ahead a day is ("in 2 days", "in two working days"). With '
        "none, such a span is not read as a day. Case is ignored."
    )
    message_request_verbs: list[str] | None = word_list(
        'The words a note of yours uses to ask for a message ("draft", "write"), read with the message words: '
        '"Draft a short message to the editor" asks for one. An answer that makes a to-do of it instead of a draft '
        "goes back once to the assistant. Case is ignored."
    )
    message_request_nouns: list[str] | None = word_list(
        'The words that name a message in a note of yours ("message", "email"), read with the asking words a few '
        "words before them. Case is ignored."
    )
    code_label_words: list[str] | None = word_list(
        'The words that, run together with a number, name a place or an amount, never a booking code: "ROOM101", '
        '"SUITE204", "USD1500". Case is ignored.'
    )
    code_lead_words: list[str] | None = word_list(
        "The words that lead a booking or order code, so a number of six or more digits right after one is a code "
        '("confirmation 48213977", "Order #: 48213977"); digits with no such word before them (a phone number, a date) '
        "are never one. Case is ignored."
    )
    case_lead_words: list[str] | None = word_list(
        "The words that lead the number a company gives a request or a case of yours (Service Request 40871262), so a "
        "carrier's or a bank's own number is not taken for another order's. Case is ignored."
    )
    second_number_words: list[str] | None = word_list(
        "The words that lead a second number a message about one order may give beside the order's own (\"Your refund "
        "reference is 55108842\"), so it is not taken for another order's. Case is ignored."
    )
    other_number_words: list[str] | None = word_list(
        'The words that lead a number that names no order ("account 40021877", "call 555-010-4477"), so a bill or a '
        "phone number on a to-do is never taken for another order's. Case is ignored."
    )
    message_request_alone: list[str] | None = word_list(
        'The words that ask for a message on their own when a sentence of yours starts with them ("Email the printer", '
        '"Text Sam", "Reply to the editor"). Case is ignored.'
    )
    message_request_not: list[str] | None = word_list(
        'The phrases that never ask for a message, though they hold an asking word and a message word ("write down", '
        '"mail merge", "note to remember"). Case is ignored.'
    )
    hold_request_words: list[str] | None = word_list(
        'The words a note of yours uses to hold something until a condition is met ("hold", "park"), read with a '
        'condition word after them ("Hold the venue deposit until the board signs off"). An answer to such a note '
        "of notes and facts alone goes back once (the lint `hold-as-note`). Case is ignored."
    )
    project_name_leads: list[str] | None = word_list(
        "The words that, right before a word of a project's name, show you mean that project by its short form (\"the "
        'gala" for "Volunteer Gala"). A short form also counts when it is written with a capital in the middle of a '
        "sentence. Case is ignored."
    )
    undecided_not_followed_by: list[str] | None = word_list(
        "The words that, right after one of your open-choice phrases, show no choice is open (\"I haven't decided to "
        'quit" is not "I haven\'t decided whether to quit"). Case is ignored.'
    )
    promise_pronouns: list[str] | None = word_list(
        'The words that stand for one person before a promise ("she", "he", "they"): "She\'ll confirm the quote next '
        'week" is the promise of the one person the input names before it. Case is ignored.'
    )
    promise_plural_pronouns: list[str] | None = word_list(
        'The words in `promise_pronouns` that can also stand for a group or a company ("they"). Before a promise, one '
        "of them stands for the one person the input names only when the input names no company or other name before "
        'it ("Marco is at Acme. They will confirm by Friday" is left for the assistant to read). Case is ignored.'
    )
    short_form_object_leads: list[str] | None = word_list(
        "The words that, right after a word at the start of a sentence, show that word is a verb with an object and "
        'not a project\'s short form ("Move it to Friday" is not about "Office Move", "Gala tickets sold out" is about '
        '"Volunteer Gala"). The words of `project_name_leads` count too. Case is ignored.'
    )
    ordinary_sentence_start_words: list[str] | None = word_list(
        'The words that are ordinary verbs or adjectives as well as the last word of a project\'s name ("Move" of '
        '"Office Move", "Report" of "Annual Report"). At a sentence\'s start such a word names the project only when '
        'the word after it is one the project\'s name holds ("Move fast on the hiring" and "Report cards come out '
        'Monday" name none). Case is ignored.'
    )
    undecided_words: list[str] | None = word_list(
        'The phrases of a note of yours that say a choice is still open ("I haven\'t decided", "we still have to '
        'pick"). An answer to such a note of notes and facts alone goes back once, asking whether it is a decision '
        "for you to make (the lint `undecided-as-note`). Case is ignored."
    )
    reading_remark_words: list[str] | None = word_list(
        'The phrases that show a note is about the reading itself and not about what was read ("the input", "message '
        'body", "actions are unchanged"). A note the assistant writes with one is sent back once, then refused (the '
        "lint `note-on-the-reading`), unless what was read holds those words itself. Case is ignored."
    )
    message_recipient_followers: list[str] | None = word_list(
        'The words that can follow the person or role a message goes to ("write the editor about the cover", "email '
        'the printer that the proofs are late"). A role in your notes counts as who a message goes to only when it '
        'ends its phrase or one of these words follows it, never inside another ("the cover letter", '
        '"the contact form"). Case is ignored.'
    )
    hold_condition_words: list[str] | None = word_list(
        "The words that lead the condition of a hold, at most eight words after the holding word "
        '("until", "till", "before"). Case is ignored.'
    )
    answer_later_words: list[str] | None = word_list(
        'The words of an answer that put a question off to a later day ("let\'s follow up on this in 2 days"). '
        "An answer to a question put to you with one of them, as whole words, and a later day (a weekday, a date, "
        '"in 2 days", or after a meeting) holds that question until that day instead of closing it, when that is all '
        "the answer says. Case is ignored."
    )
    answer_later_fill_words: dict[str, list[str]] | None = word_list(
        "The words that may stand around those in an answer that only puts a question off, by where they stand: "
        'sentence (the words the sentence is made of: "let\'s", "on", "this"), meeting (what may follow the day '
        'after "after": "after Thursday\'s meeting"), polite ("please", "thanks") and not_yet ("not yet", which with a '
        'day alone is a put-off too: "not yet, Friday"), cannot_say ("can\'t answer yet": with "not yet", an answer '
        "that can't be given yet, so the question is asked again a few days later) and cannot_say_beside (the words "
        'that may stand by those: "I", "sorry"). An answer with any other word in it is an answer, not a put-off. '
        "Case is ignored.",
        meaning=True,
    )
    not_known_words: dict[str, list[str]] | None = word_list(
        "The words of an answer that gives no meaning when you are asked what a word means, by what they are: phrases "
        '("I don\'t know", "no idea"), unsure (words that say it alone or before a mark, "Unsure, ask me later", and '
        'open a real meaning otherwise, "Unsure if final"), wondering (what follows those when you still don\'t know: '
        '"who uses it"), shrugs (answers that say nothing on their own: "n/a", "skip", "ok"), ask (the words before '
        'who would know: "ask Dana") and around (the words that may stand beside any of them: "sorry", "what that '
        "means\"). Such an answer is never kept as the word's meaning, and one that says nothing more closes the "
        "question. Case is ignored.",
        meaning=True,
    )
    due_phrase_words: dict[str, list[str]] | None = word_list(
        "The words of the day-and-time phrases the date reader knows, by what they mean: "
        'day_after_tomorrow, later_today, tonight, noon, midnight, first_thing ("first thing Monday"), '
        "end_of_month, end_of_next_month, end_of_year, this_weekend, this_week and next_week (after a weekday, "
        '"Monday next week"), within ("within 48 hours"), the units hours, days, working_days and weeks, one (the '
        'words for a single one, "in a week") and time_leads (the words before a time, "Friday at 5") and '
        'emphasis (words that only add force and are read past, "by the very end of the week"). Each is a '
        "list of whole phrases; a meaning left out keeps its default, and an empty list turns "
        "it off. Case is ignored.",
        meaning=True,
    )
    due_number_words: dict[str, int] | None = word_list(
        'The number words the date reader understands in "within two working days", each with its number. '
        "Digits are always read. Case is ignored."
    )
    time_zone_abbreviations: dict[str, str] | None = word_list(
        'Time zone abbreviations and plain names, and the zone each names (ET, or "Eastern", for Eastern '
        'time), so "by 5pm ET" is read in that zone and shown in yours. A name stands for the zone on that date, so '
        '"CST" in July is Central time. An abbreviation that means different zones in different places ("IST") is '
        "better left out: it is read in your own time zone when that zone goes by it on that date, and otherwise its "
        "words are left for you to check. Case is ignored."
    )
    holiday_calendar: str | None = Field(
        None,
        description='Which list of named days the date reader uses for words like "by Thanksgiving". Empty: the one '
        "for your language, when there is one; a language with none reads no holiday names.",
        json_schema_extra={"choices": "holiday_calendars"},
    )
    task_verbs: list[str] | None = word_list(
        'The verbs a task\'s title starts with ("pay", "send", "book"). A plain calendar entry (nobody '
        'else invited, no description) whose first word is one of them is offered as a to-do with one click ("Pay '
        'the deposit"); other entries are just kept in the calendar. Case is ignored.'
    )
    delivery_words: list[str] | None = word_list(
        'The words that say something was delivered ("sent", "finished", "it\'s in", "did it", "done"). '
        "An ending the assistant reads as done stands, and credits the people who owed it, only when the words it "
        "quotes hold one of these and none of the called-off words. Case is ignored."
    )
    called_off_words: list[str] | None = word_list(
        "The words that say something was learned another way, moved to a meeting or no longer matters "
        '("moot", "covered by", "no longer needed", "we\'ll get it in", "will cover"). An ending whose words hold one '
        "of these and none of the delivery words is called off instead of done: nobody is credited, and your words "
        "are the reason. Case is ignored."
    )
    meeting_words: list[str] | None = word_list(
        "The words that say something moved into a meeting ('we'll cover it', 'in the planning sessions', "
        "'take it up at'). An ending that is called off, whose words hold one of these and name a meeting the "
        "workspace knows (a calendar entry still ahead, or a series), also puts the action on that meeting's agenda, "
        "linked to it. Case is ignored."
    )
    dated_deadline_words: list[str] | None = word_list(
        "Words that, in a sentence of an input with one full date, make that date a deadline the assistant offers as "
        "a fact when its own reading missed it ('due', 'deadline'). Matched as whole words, ignoring case."
    )
    dated_renewal_words: list[str] | None = word_list(
        "Words that, in a sentence of an input with one full date, make that date a renewal the assistant offers as a "
        "fact when its own reading missed it ('renews', 'renewal'). Matched as whole words, ignoring case."
    )
    dated_expiry_words: list[str] | None = word_list(
        "Words that, in a sentence of an input with one full date, make that date an expiry the assistant offers as a "
        "fact when its own reading missed it ('expires', 'expiry'). Matched as whole words, ignoring case."
    )
    dated_doubt_words: list[str] | None = word_list(
        "Words that make the date in a sentence doubtful ('not', 'may', 'if', 'proposed'), so the sentence is not "
        "offered as a dated fact. Matched as whole words, ignoring case."
    )
    receipt_paid_words: list[str] | None = word_list(
        "Words with which a message says it is a receipt, or that something was paid ('your receipt from', 'payment "
        "received'). What a bill in such a message gives as its due day is no deadline, and nothing is asked about it. "
        "Matched as whole words, ignoring case."
    )
    receipt_owed_words: list[str] | None = word_list(
        "Words with which a message says that something is still owed ('balance due', 'overdue'). A message with one "
        "is a bill to pay, whatever it says was paid. Matched as whole words, ignoring case."
    )
    receipt_bill_words: list[str] | None = word_list(
        "Words that make a line with a day the line of a bill ('invoice', 'payment', 'due date'). In a message that "
        "says it is paid, the day of such a line is left alone when it is the paid bill's. Matched as whole words, "
        "ignoring case."
    )
    receipt_next_words: list[str] | None = word_list(
        "Words that make a bill's line about a later payment ('next', 'upcoming'), whose day is kept from a message "
        "that says the one before is paid. Matched as whole words, ignoring case."
    )
    receipt_earlier_words: list[str] | None = word_list(
        "Words that make a sentence about an earlier payment ('last', 'previous'), which says nothing about the bill "
        "it comes with. Matched as whole words, ignoring case."
    )
    receipt_line_words: list[str] | None = word_list(
        "Plain words that may stand in the line of a bill ('your', 'is', 'on'). In a message that says it is paid, a "
        "line with a word that is neither one of these nor in what it says of the payment is about something else, "
        "and keeps its day. Matched as whole words, ignoring case."
    )
    dated_end_words: list[str] | None = word_list(
        "Words that say something ends, closes or begins on a day ('ends', 'closes'). With the renewal, expiry and "
        "deadline words they are what a saved day's short title may end on. Matched as whole words, ignoring case."
    )
    payment_words: list[str] | None = word_list(
        "Words that say a line is a payment ('pay', 'autopay') and never which one. Two lines of the schedule on one "
        "day for one amount are compared without them, and a line with one stands before other things in a busy week. "
        "Matched as whole words, ignoring case."
    )
    money_back_words: list[str] | None = word_list(
        "Words that say money is coming back ('refund'), so a line with one is never taken for a payment of the same "
        "amount. Matched as whole words, ignoring case."
    )
    closed_words: list[str] | None = word_list(
        'The words that only say something is closed ("close", "closed", "mark it closed"). Closed with '
        'neither delivery words nor called-off words is neither done nor called off: you are asked "Done by the owner, '
        'or no longer needed?", even for your own note. Case is ignored.'
    )
    unsure_words: list[str] | None = word_list(
        "Words that leave what a message says open ('maybe', 'if', 'should'). A step read from a sentence with one is "
        "asked about instead of done. Matched as whole words, ignoring case."
    )
    not_yet_words: list[str] | None = word_list(
        "Words that speak of something still to come ('will', 'once', 'need'). A sentence with one doesn't say a to-do "
        "is done, so you are asked. Matched as whole words, ignoring case."
    )
    answer_put_off_words: list[str] | None = word_list(
        "Words that put an answer off ('get back to you', 'looking into'). A reply to what you asked that holds one "
        "doesn't close your to-do by itself: you are asked. Matched as whole words, ignoring case."
    )
    part_words: list[str] | None = word_list(
        "Words that speak of a part of something, or of the rest of it ('some of', 'the last one'). When a message "
        "that says a to-do is done holds one, you are asked. Matched as whole words, ignoring case."
    )
    project_over_words: list[str] | None = word_list(
        "Words that say a project has ended ('wrapped up', 'over'). A project that your note closes without one is "
        "asked about; one that any message closes always is. Matched as whole words, ignoring case."
    )
    canceled_words: list[str] | None = word_list(
        "Words that hint that a message cancels an order, a booking or an appointment ('canceled', 'called off'). A "
        "message that holds one is read beside the calendar entries whose day has gone by. Matched as whole words, "
        "ignoring case."
    )
    limit_markings: list[str] | None = word_list(
        "Phrases (whole words, ignoring case) with which a sender limits who may see a message. When the "
        "new text of a message holds one, the message is limited to the people it went to and came from: a question "
        "or reply drafted from it to anyone else is refused, until the person widens the limit."
    )
    own_document_phrases: list[str] | None = word_list(
        "What the note typed with a document says when the document is the person's own ('I wrote this', 'my notes'). "
        "It counts only as a sentence, or the start of one before a comma, and never in a question or a note that "
        "repeats someone else. Case is ignored."
    )
    others_document_words: list[str] | None = word_list(
        "Words that, anywhere in the note typed with a document, say it came from somebody else ('from', 'sent me'), "
        "so it is read as someone else's and nothing is asked, even when it carries their name. Matched as whole "
        "words, ignoring case; a phrase that says the person wrote it comes first."
    )
    away_words: list[str] | None = word_list(
        "Words that, in the title of an entry of an absence calendar, say the person is away (vacation, leave, out of "
        "office). The first one found is kept as the period's label; the rest of the title is never kept. Matched as "
        "whole words, ignoring case."
    )
    version_patterns: list[str] | None = word_list(
        "Patterns (regular expressions) for a tool's version number, such as v2.3 or build 1042. A "
        "question or draft for someone else that holds one is returned: it names the page, links it and says what "
        "changed or when. A version that is part of a name the workspace knows (a glossary term, a project, an "
        "organization or a team) passes."
    )
    date_patterns: list[str] | None = word_list(
        "Patterns (regular expressions) for how a day is written in running text, with {iso} (2026-10-22), "
        "{day}, {month} (the month's full or short name) and {year} standing for the day being looked for. When a "
        "date moves, records on the same project whose words match the old day are brought to the assistant as "
        "tied to it. Case is ignored."
    )
    project_stop_words: list[str] | None = word_list(
        "Words that say, in a project's summary, that its work is stopped ('paused', 'on hold', 'until further "
        "notice'). A new summary that leaves such a line out, when the input says nothing of it, goes back once. "
        "Matched as whole words, ignoring case."
    )
    project_restart_words: list[str] | None = word_list(
        "Words that say a stop is over ('resumed', 'lifted', 'back on'). An input that holds one, or one of "
        "`project_stop_words`, speaks of the stop, so what the assistant writes in the summary then stands. Matched as "
        "whole words, ignoring case."
    )
    findings_words: list[str] | None = word_list(
        "Words that show a project's summary holds findings instead of its status (a discrepancy found, "
        "a mismatch). The summary says where the project stands; what was found goes to facts. Case is ignored."
    )
    plan_joiner_words: list[str] | None = Field(
        None,
        description="More words for the ambiguity filter on a project summary's claims (whole words, ignoring case). "
        'Words that join more than one plan ("onboarding and the handover are both on Dec 5") leave the claim '
        "unverified, since a change can't be tied to a single plan. The core's shipped words always apply; the words "
        "set here are added to them, never in their place. The filter only rules a connection out: the evidence a "
        "change rests on still has to identify the plan.",
    )
    first_person_words: list[str] | None = word_list(
        "Words (whole words, ignoring case, outside quotation marks) with which a run's summary speaks as the "
        'assistant. Every summary is plain past tense about what was done, with the person as "you"; one that says '
        '"I" or "me" is returned once to be written again.'
    )
    made_phrases: list[str] | None = word_list(
        "Phrases that say a change made a draft, a write-up or a file. When a change's summary says so "
        "and the change holds nothing it made, it is returned: the draft or file is made where the person can open "
        "it, or the summary stops claiming it."
    )
    take_away_phrases: list[str] | None = word_list(
        "Phrases (whole words, ignoring case) with which a request asks someone else to remove, replace or stop "
        "something. A question or draft for someone else that holds one is returned once: a request adds the new thing "
        "beside what is there and never takes away what others may rely on."
    )
    one_day_patterns: list[str] | None = word_list(
        "Patterns (regular expressions, ignoring case) that read a note as about one particular day, such as "
        "'that Tuesday' or 'on the 13th'. A learning answer that turns such a note into a repeating pattern is "
        "returned: a note about one day stays that day."
    )
    recurring_day_patterns: list[str] | None = word_list(
        "Patterns (regular expressions, ignoring case) that read a text as about a day that comes round again, such "
        "as 'every Tuesday' or 'Tuesdays'. A learning answer that holds one, from a note that named one day and no "
        "repeat, is returned; a note that says the repeat itself is left alone."
    )
    sender_name_leads: list[str] | None = word_list(
        "Words that, before a name, say the name is a sender's ('offers from Dana'). What the person says is right "
        "instead of something learned is then for that sender's mail."
    )
    mail_treatment_patterns: list[str] | None = word_list(
        "Patterns (regular expressions, ignoring case) that read a message's words as saying how such messages are to "
        "be treated, such as 'treat every notice from us as a task'. Nothing is learned from them: a sender never says "
        "how the person's mail is handled."
    )
    name_skip_words: list[str] | None = word_list(
        "Everyday words that can start a sentence or a phrase and are never part of a person's name. The "
        "check that names are spelled as the workspace has them ignores them at the edges of a capitalized phrase. "
        "Case is ignored."
    )
    name_title_words: list[str] | None = word_list(
        "Titles, jobs and family words that stand before a name or in place of one, such as Mr, Coach or Aunt. A name "
        "that starts or ends with one is not written in full: when two messages have it, each is asked about on its "
        "own, and an answer about one leaves the other. Case and a full stop are ignored."
    )
    name_lead_words: list[str] | None = word_list(
        "Words before a name that are no first name, such as van, de or little. A name is written in full only when a "
        "first and a last name are left without them, and only such a name is asked about once for several messages. "
        "Case is ignored."
    )
    name_end_words: list[str] | None = word_list(
        "Words after a name that are no last name, such as Jr, or as often the second half of a first name, such as "
        "Ann. A name is written in full only when a first and a last name are left without them, and only such a name "
        "is asked about once for several messages. Case is ignored."
    )
    quote_skip_words: list[str] | None = word_list(
        "The plainest words (the, it is, and you): a quote of nothing else is in almost any message, so it proves "
        "nothing and the change resting on it is sent back. Plain words that are all somebody said there ('Will do.') "
        "still count. Case is ignored."
    )
    bare_confirmation_words: int | None = Field(
        None,
        description="No longer used: every note and answer the person writes is read by the assistant. Kept so a "
        "workspace that still sets it starts as before.",
    )

    @field_validator(
        "title_skip",
        "new_term_patterns",
        "version_patterns",
        "address_postal_codes",
        "one_day_patterns",
        "recurring_day_patterns",
        "mail_treatment_patterns",
    )
    @classmethod
    def _patterns_compile(cls, value: list[str] | None) -> list[str] | None:
        for pattern in value or []:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"{pattern!r} is not a regular expression: {exc}") from exc
        return value

    @field_validator("address_patterns")
    @classmethod
    def _address_patterns_compile(cls, value: list[str] | None) -> list[str] | None:
        for pattern in value or []:
            filled = re.sub(r"\{(?:region|postal|country)\}", "(?:x)", pattern)
            try:
                re.compile(filled)
            except re.error as exc:
                raise ValueError(f"{pattern!r} is not a regular expression: {exc}") from exc
        return value

    @field_validator("due_phrase_words")
    @classmethod
    def _phrase_words_are_known(cls, value: dict[str, list[str]] | None) -> dict[str, list[str]] | None:
        unknown = sorted(set(value or {}) - set(DEFAULT_PHRASE_WORDS))
        if unknown:
            raise ValueError(
                f"{', '.join(unknown)} is not a meaning the date reader knows; use {sorted(DEFAULT_PHRASE_WORDS)}"
            )
        return value

    @field_validator("time_zone_abbreviations")
    @classmethod
    def _abbreviations_name_zones(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        for abbreviation, name in (value or {}).items():
            try:
                ZoneInfo(name)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError(f"{abbreviation!r} names {name!r}, which is not a time zone") from exc
        return value

    @field_validator("date_patterns")
    @classmethod
    def _date_patterns_compile(cls, value: list[str] | None) -> list[str] | None:
        for pattern in value or []:
            filled = pattern
            for name, sample in (("iso", "2026-01-02"), ("day", "2"), ("month", "January"), ("year", "2026")):
                filled = filled.replace("{" + name + "}", sample)
            try:
                re.compile(filled)
            except re.error as exc:
                raise ValueError(f"{pattern!r} is not a date pattern: {exc}") from exc
        return value


# ---- config/ui.yaml -------------------------------------------------------------------------------------------------

DEFAULT_SHORTCUTS = {
    "next": "j",
    "previous": "k",
    "primary": "a",
    "send_back": "s",
    "copy": "c",
    "edit": "e",
    "move": "m",
    "undo": "u",
    "hand_in": "n",
    "help": "?",
    "ask": "/",
    "next_pane": "]",
    "previous_pane": "[",
    "show_new": "N",
}


class ScheduleSettings(ConfigModel):
    week_starts_on: Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"] = Field(
        "monday", description="The first day of a week on the calendar page. Its Week and Month views begin on it."
    )
    day_starts: str = Field(
        "07:00",
        description="The first hour the calendar page's time grid shows. An entry before it is still shown, because "
        "the grid grows to include it.",
        json_schema_extra={"choices": "times_of_day"},
    )
    day_ends: str = Field(
        "19:00",
        description="The last hour the calendar page's time grid shows. An entry after it is still shown, because "
        "the grid grows to include it.",
        json_schema_extra={"choices": "times_of_day"},
    )
    event_minutes: int = Field(
        60,
        ge=5,
        le=1440,
        description="How long, in minutes, a new entry on the calendar page lasts when only its start is given: the Add"
        " form offers an end this long after the start.",
    )
    month_entries: int = Field(
        2,
        ge=1,
        le=10,
        description="The fewest entries a day in the calendar page's Month view lists before it says how many more "
        "there are; a day lists more, one line each, when its row has room. The weeks share the window's height, and "
        "grow together where that is too little for this many.",
    )
    timeline_range: Literal["two_weeks", "ten_weeks", "quarter"] = Field(
        "ten_weeks",
        description="How far the calendar page's Timeline view looks when the person has not picked a range: two "
        "weeks, ten weeks or a quarter (thirteen weeks).",
    )

    @model_validator(mode="after")
    def _grid_runs_forward(self) -> ScheduleSettings:
        if self.day_starts >= self.day_ends:
            raise ValueError("the time grid must start before it ends")
        return self


class CarrierPage(ConfigModel):
    id: str = Field(
        "",
        min_length=1,
        description="What a setting names the carrier by; an entry with a shipped carrier's id replaces it.",
    )
    words: list[str] = Field(
        default_factory=list,
        description="Words of the carrier's name as a mail writes it. A parcel's carrier that holds all of them, in "
        "any order and in any capitals, is this carrier.",
    )
    page: str = Field(
        "",
        description="The carrier's public tracking page for one parcel, as a web address without its https:// start "
        "and with {number} where the tracking number goes. The schedule's Track link opens it and shows its real "
        "domain.",
    )
    name: str = Field(
        "",
        description="How the carrier is written on a delivery when the app works it out from a tracking number.",
    )
    number: str = Field(
        "",
        description="A pattern (a regular expression, matched against the whole number, capitals ignored) that only "
        "this carrier's tracking numbers fit; with it, a delivery given just a tracking number gets this carrier.",
    )

    @field_validator("page")
    @classmethod
    def _tracking_page(cls, value: str) -> str:
        if value and (
            "://" in value or value.startswith("/") or "{number}" not in value or "." not in value.split("/")[0]
        ):
            raise ValueError("a tracking page is a web address without https://, with {number} where the number goes")
        return value

    @field_validator("number")
    @classmethod
    def _number_pattern(cls, value: str) -> str:
        import re

        try:
            re.compile(value)
        except re.error as err:
            raise ValueError(f"a tracking number pattern must be a valid regular expression ({err})") from None
        return value


class TodaySettings(ConfigModel):
    mail_hours: int = Field(
        24, ge=1, le=336, description="How far back, in hours, Today's list of what came in reaches."
    )
    mail_max: int = Field(50, ge=1, le=500, description="The most messages Today lists at once.")
    mail_always_listed_words: list[str] = Field(
        default_factory=lambda: [
            "deadline",
            "expires",
            "expiring",
            "expired",
            "overdue",
            "past due",
            "final notice",
            "payment",
            "invoice",
            "charged",
            "refund",
            "tax",
            "court",
            "recall",
            "fraud",
        ],
        description="Words in the subject that keep an automatic message in Today's list of what came in, though it "
        "gave you nothing to do: money, a deadline or an official matter. A message about a sign-in or your account "
        "(the automated mail's `keep_words`) or a cancellation is always listed too. Matched as whole words.",
    )
    delivery_carriers_extra: list[CarrierPage] = Field(
        default_factory=list,
        description="Carriers of your own whose tracking page the schedule's Track link opens for a parcel, each with "
        "the words of its name and its page address. They are added to the carriers the app already knows; an entry "
        "with a shipped carrier's id replaces it.",
    )
    agenda_days_ahead: int = Field(
        6, ge=0, le=14, description="How many days after today the agenda also shows (0: today only)."
    )
    schedule_days: int = Field(
        3,
        ge=1,
        le=7,
        description="How many days the schedule gives when a request names no number of days; the calendar page "
        "always names its own.",
    )
    stale_after_days: int = Field(
        21,
        ge=0,
        le=3650,
        description="One of the person's own to-dos with no date that nothing has changed for this many days is stale, "
        "and Today asks whether to keep it. Zero turns the line off.",
    )
    fold_batches_after_days: int = Field(
        3,
        ge=0,
        le=365,
        description="Batches of the assistant's work to look over that have waited this many days fold into one line, "
        '"Look over 3 batches", oldest first, once there are two or more. Zero never folds them.',
    )
    fold_sends_from: int = Field(
        3,
        ge=0,
        le=100,
        description="When this many people or more have messages ready to send, Today shows one line, 'Send to 5 "
        "people', that opens the Follow-ups to send, in place of a line for each person. Zero never folds them.",
    )
    due_lines: int = Field(
        3,
        ge=1,
        le=50,
        description="How many of your own to-dos that are due today, or that somebody says can't wait, each have a "
        "line of their own on Today. What they leave over is one line, '2 more due today', that opens to list them.",
    )
    top_priorities_lines: int = Field(
        5,
        ge=1,
        le=50,
        description="The most lines Top priorities shows on Today, across every project. It lists the most pressing "
        "first: overdue, then due within the follow-up window, then waiting on the person, then at risk; the rest are "
        "counted, not listed.",
    )
    top_priorities_ahead_days: int = Field(
        14,
        ge=0,
        le=90,
        description="Top priorities also lists the dated to-dos that fall due in the next this many days, after its "
        "lines. Zero leaves that list out.",
    )
    rail_rows: int = Field(
        3,
        ge=1,
        le=10,
        description="How many rows each card beside Today's list shows before its line for the rest.",
    )
    heavy_day_from: int = Field(
        30,
        ge=1,
        le=1000,
        description="From this many things that need the person, Today is a heavy day. Each group then shows its first "
        "lines and a button for the rest, and the page ends with the count of open to-dos.",
    )
    group_rows: int = Field(
        5,
        ge=1,
        le=50,
        description="On a heavy day, how many lines each group of Today's list shows before its button for the rest.",
    )


class FollowupsSettings(ConfigModel):
    action_due_within_days: int = Field(
        7,
        ge=0,
        le=365,
        description="Something sent to a person about an action is chased only when the action's own due date is this "
        "many days away or less, or already past; a promise someone owes you that has a date gets its Today line from "
        "this many days before its date. A paused action is never chased.",
    )
    undated_after_days: int = Field(
        14,
        ge=1,
        le=365,
        description="An action with no due date is chased once this many days have passed since the person was told "
        "with no word back; a promise someone owes you that has no date gets its Today line after this many days "
        "with no news.",
    )
    question_after_days: int = Field(
        4,
        ge=1,
        le=365,
        description="A question sent to a person is chased once this many days have passed with no reply. A dated "
        "action is also chased only after this many days with no word.",
    )
    second_nudge_items: int = Field(
        2,
        ge=1,
        le=20,
        description="A second or later follow-up message to a person names only this many of what is still waiting, "
        "the longest-waiting first, and asks who else to ask or for a date.",
    )
    soon_days: int = Field(
        3,
        ge=0,
        le=30,
        description="Follow-ups lists what is overdue, due today or due within this many days at the top of each "
        "person's group, whichever tab is open, so nothing due soon is hidden on another tab. Zero turns the list off.",
    )
    escalate_after_chases: int = Field(
        2,
        ge=0,
        le=20,
        description="Once something has had this many follow-ups and the wait has run its length again with no answer, "
        "Today suggests asking someone else about it, with a choice of who. Nothing is sent. Zero turns the suggestion "
        "off.",
    )


class WalkthroughSettings(ConfigModel):
    first_promises: int = Field(
        5,
        ge=1,
        le=20,
        description="How many of the promises found in the person's own mail the new-start walkthrough shows on its "
        "first-result screen, soonest day first. The rest are still kept and followed.",
    )
    suggested_people: int = Field(
        5,
        ge=0,
        le=20,
        description="How many people the new-start walkthrough's people step suggests from the person's mail: the "
        "ones their sent mail went to most, else the ones who wrote to them most. Zero turns the suggestions off.",
    )
    reading_names: int = Field(
        3,
        ge=1,
        le=20,
        description='How many unread mailboxes and calendars the first reading screen names ("Still reading: Your '
        'sent mail, ..."). With more still to read it says how many of all of them are read instead.',
    )
    not_people_addresses: list[str] = Field(
        default_factory=lambda: [
            "info",
            "hello",
            "contact",
            "support",
            "help",
            "sales",
            "service",
            "services",
            "admin",
            "office",
            "billing",
            "accounts",
            "accounting",
            "orders",
            "team",
            "enquiries",
            "inquiries",
            "feedback",
            "marketing",
            "news",
            "newsletter",
            "notifications",
            "notify",
            "alerts",
            "updates",
            "mail",
            "postmaster",
            "webmaster",
            "security",
            "legal",
            "jobs",
            "careers",
            "press",
            "reception",
            "bookings",
            "invoices",
            "receipts",
            "payments",
            "subscriptions",
            "welcome",
            "unsubscribe",
            "unsub",
            "bounce",
            "bounces",
            "mailer",
        ],
        description="Words a mail address starts with (before the @ sign, up to the first dot, dash or number) when it "
        "is a role or a service rather than a person, including unsubscribe and bounce addresses. The people step "
        "never suggests such an address, nor one whose local part, or the tag after a plus sign in it, holds a long "
        "code (a run of eight or more letters and digits that is hexadecimal or at least half digits).",
    )
    not_people_domain_words: list[str] = Field(
        default_factory=lambda: ["reply", "replies", "respond", "responses", "bounce", "bounces", "mailer"],
        description="Words that name automated replying or bouncing when one is a whole word of the first part of an "
        "address's domain (the `replies` in an address at `replies.example.com`). The people step never suggests an "
        "address at such a domain: the service made it, not a person.",
    )
    not_people_names: list[str] = Field(
        default_factory=lambda: [
            "inc",
            "llc",
            "ltd",
            "limited",
            "corp",
            "corporation",
            "co",
            "company",
            "gmbh",
            "plc",
            "team",
            "support",
            "service",
            "services",
            "customer",
            "care",
            "notifications",
            "newsletter",
            "news",
            "bank",
            "store",
            "shop",
            "mail",
            "alerts",
            "updates",
            "billing",
            "accounts",
            "orders",
            "sales",
            "group",
            "agency",
            "department",
        ],
        description="Words in a sender's shown name that say it is a company or a service, not a person. The people "
        "step never suggests a name that holds one.",
    )


class SeriesSettings(ConfigModel):
    usually_with_share: float = Field(
        0.5,
        gt=0,
        le=1,
        description="A series' page lists, as who it is usually with, the people on more than this share of the "
        "meetings whose guest lists are known (0.5: more than half).",
    )
    usually_with_min_meetings: int = Field(
        2,
        ge=1,
        le=50,
        description="A series' page names who it is usually with only once at least this many of its meetings have a "
        "known guest list.",
    )
    usually_with_max: int = Field(
        6,
        ge=1,
        le=50,
        description="The most people a series' page lists as who it is usually with, the most regular first.",
    )


class BrandSettings(ConfigModel):
    color: str | None = Field(
        None,
        pattern=r"^#[0-9a-fA-F]{6}$",
        description="The accent color for buttons, links and the selected view. Lighter and darker shades are worked "
        "out from it; Settings warns when it would be hard to see.",
        json_schema_extra={"widget": "color"},
    )
    logo: str | None = Field(
        None,
        description="A picture shown in place of the product's mark at the top left; your initials stay at the "
        "top right. "
        "It is a PNG, JPEG, WebP or SVG picture "
        "that Settings uploads and keeps with your settings for you. Leave it empty to show the initials.",
        json_schema_extra={"widget": "image"},
    )
    logo_max_kb: int = Field(
        512,
        ge=16,
        le=4096,
        description="The largest logo picture Settings takes in, in kilobytes.",
    )

    @field_validator("logo")
    @classmethod
    def _logo_file(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if "/" in value or "\\" in value or value.startswith(".") or not value.strip():
            raise ValueError("the logo is a file name in the config folder, with no folder in it")
        if not value.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".svg")):
            raise ValueError("the logo is a .png, .jpg, .jpeg, .webp or .svg file")
        return value


class NotificationQuietHours(ConfigModel):
    start: str = Field(
        "21:00",
        description="The time notices stop. A notice that comes up in quiet hours waits and is sent, once, when they "
        "end.",
        json_schema_extra={"choices": "times_of_day"},
    )
    end: str = Field(
        "07:00",
        description="The time notices start again. Quiet hours may start in the evening and end the next morning.",
        json_schema_extra={"choices": "times_of_day"},
    )

    @field_validator("start", "end", mode="before")
    @classmethod
    def _a_time_of_day(cls, value: Any) -> Any:
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 24 * 60:
            value = f"{value // 60:02d}:{value % 60:02d}"
        if not isinstance(value, str) or not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", value):
            raise ValueError("pick a time of day, such as 21:00")
        return value

    @model_validator(mode="after")
    def _hours_differ(self) -> NotificationQuietHours:
        if self.start == self.end:
            raise ValueError("quiet hours must start and end at different times")
        return self


class NoticeApp(ConfigModel):
    id: str = Field(
        "", min_length=1, description="What a setting names the app by; an entry with a shipped app's id replaces it."
    )
    name: str = Field("", min_length=1, description="The app's name as the screen shows it.")
    shape: dict[str, Any] | None = Field(
        None,
        description="The message its address takes, as JSON with the notice's words where {text} stands; left out, "
        "the words alone are sent as plain text.",
    )
    where: str = Field("", description="One line on where to find the address in that app.")


class NotificationsSettings(ConfigModel):
    enabled: bool = Field(
        False,
        description="A notice on this computer when something needs you, never for routine things.",
    )
    browser: bool = Field(
        True,
        description="Show the notice on the computer that runs the app, while the app is open there. Needs that "
        "computer's permission for notifications from the app.",
        json_schema_extra={"enabled_by": "enabled"},
    )
    webhook: str | None = Field(
        None,
        description=SecretHint(
            "A secret reference (env:NAME or file:/path) to your own address for notices, never the address itself."
        ),
        json_schema_extra={"enabled_by": "enabled", "advanced": True},
    )
    webhook_format: Literal["json", "plain"] = Field(
        "json",
        description="What your address expects, when no app is chosen below. A chat app takes a small message with "
        "the text in it (json); a push notification topic takes the text alone (plain).",
        json_schema_extra={"enabled_by": "webhook", "advanced": True},
    )
    webhook_app: str | None = Field(
        None,
        description="The app your address belongs to, picked by name from the apps the app knows and your own "
        "(apps_extra). It decides the message sent; with none chosen, webhook_format does.",
        json_schema_extra={"enabled_by": "webhook", "advanced": True},
    )
    apps_extra: list[NoticeApp] = Field(
        default_factory=list,
        description="Apps of your own to pick from, each with its name, the message its address takes and where to "
        "find the address. An entry with a shipped app's id replaces it.",
    )
    quiet_hours: NotificationQuietHours = Field(
        default_factory=NotificationQuietHours, description="When notices wait instead of going out."
    )
    retry_minutes: int = Field(
        10,
        ge=1,
        le=1440,
        description="When a notice could not be delivered, how long to wait before trying again.",
    )
    message_one: str = Field(
        "1 decision waiting for you",
        min_length=1,
        description="The notice when one thing needs you. Notices carry a count and never what an item is about.",
    )
    message_many: str = Field(
        "{count} decisions waiting for you",
        min_length=1,
        description="The notice when several things need you; {count} is how many.",
    )
    mail_titles_level: Literal["none", "open", "internal"] = Field(
        "none",
        description="For a notice by mail to yourself: the most sensitive data level whose items may have their titles "
        "in it. none: a count only. open: titles of open items. internal: titles of open and internal items. "
        "Restricted items never appear. Mail goes through your own account, so this is about what that account may "
        "hold.",
    )
    test_message: str = Field(
        "This is a test. You will get a note like this when something needs you.",
        min_length=1,
        description='The note "Send me a test" sends.',
    )

    @field_validator("message_one", "message_many", "test_message")
    @classmethod
    def _fills_in(cls, value: str) -> str:
        if not fill_ins.fits(value, ["count"]):
            raise ValueError("a notice can only use {count}")
        return value


#: A header link's address: a web address with no spaces.
_LINK_ADDRESS = re.compile(r"^https?://\S+$")


def _check_links(links: list[dict[str, str]]) -> list[dict[str, str]]:
    """The links as a list of {name, address}: each named (up to 40 characters) with a web address, nothing else."""
    clean = []
    for link in links:
        if set(link) != {"name", "address"}:
            raise ValueError("each link has a name and an address, and nothing else")
        name, address = link["name"].strip(), link["address"].strip()
        if not name or len(name) > 40:
            raise ValueError("a link's name is one to 40 characters")
        if len(address) > 2000 or not _LINK_ADDRESS.match(address):
            raise ValueError(f"the address for {name} must be a web address starting with http:// or https://")
        clean.append({"name": name, "address": address})
    return clean


class UiFile(FileModel):
    wording: dict[str, str] = Field(
        default_factory=dict,
        description="Overrides for the UI's wording sheet, by key (by key, from the screens' wording sheet).",
    )

    @field_validator("wording")
    @classmethod
    def _wording_can_be_filled(cls, value: dict[str, str]) -> dict[str, str]:
        return fill_ins.own_sheet(value)

    shortcuts: dict[str, str] = Field(
        default_factory=lambda: dict(DEFAULT_SHORTCUTS),
        description="Single-key shortcuts by action; they never fire while typing.",
        json_schema_extra={"laid_over": True},
    )
    handled_group: Literal["kind", "reason", "sender", "account"] = Field(
        "kind",
        description="How the Handled for you screen groups what it lists to start with: by what the item is (a "
        "mail's kind, such as bills or orders, or the kind of file, page or entry), by the reason it was handled "
        "(a rule's own words), by sender or by the account it came in on. The other groupings are one click away.",
    )
    list_rows: int = Field(
        25,
        ge=5,
        le=500,
        description="How many rows a page of a long list shows, on every screen that has one (to-dos, follow-ups, "
        "people, files, notes, what the assistant did). Previous and Next at its foot turn the pages.",
    )
    handled_preview_lines: int = Field(
        3,
        ge=1,
        le=10,
        description="How many lines of a message a row on the Handled for you screen shows, taken from the copy kept "
        "on this computer, before Show the message opens it whole.",
    )
    twin_window_minutes: int = Field(
        10,
        ge=0,
        le=1440,
        description="How close in time, in minutes, the same change read from two of the person's accounts must be for "
        "the list of changes to show it as one row naming both accounts. Zero shows each account's row on its own.",
    )
    changes_recent_days: int = Field(
        90,
        ge=7,
        le=3650,
        description="How many days back the list of changes shows work that is finished. Work still waiting, running, "
        "in review or stopped is always listed, however old. Older finished work is kept, and is found where it is "
        "named (a to-do's history, the record page); only this list leaves it out, so it stays quick with years of "
        "mail.",
    )
    done_days: int = Field(
        30,
        ge=1,
        le=365,
        description="How many days back the Done tab on the To-dos screen lists finished to-dos. Older ones are found "
        "by search; they are kept, only this list leaves them out.",
    )

    narrow_below_px: int = Field(
        640,
        ge=320,
        le=1200,
        description="Below this width the screen uses the phone layout: one pane and a bottom bar.",
    )
    afternoon_from_hour: int = Field(
        12,
        ge=0,
        le=23,
        description="The hour of the person's day (0 to 23, on their clock) from which the brief that opens the day "
        "is called the afternoon brief.",
    )
    toast_seconds: float = Field(
        7,
        ge=0,
        description="How long a plain message stays on screen, in seconds; 0 keeps every plain message until "
        "dismissed. A message with a button stays for its own, longer time.",
    )
    toast_undo_seconds: float = Field(
        10,
        ge=0,
        description="How long a message with Undo or another button stays on screen, in seconds, never while the "
        "pointer or the keyboard is on it; 0 keeps it until dismissed or replaced. What it offers can still be done "
        "afterwards: a change stays listed under Changes, where it can be undone.",
    )
    request_timeout_seconds: int = Field(
        30,
        ge=5,
        le=600,
        description="How long, in seconds, the screens wait for the app to answer before they give up and say so, "
        "so a screen never hangs. Takes effect the next time the page is opened.",
    )
    long_request_timeout_seconds: int = Field(
        300,
        ge=5,
        le=3600,
        description="How long, in seconds, the screens wait for the few actions that take a while on purpose (testing "
        "an account, a backup or a restore, adding a file, signing in, checking for new mail) before they give up and "
        "say so. Takes effect the next time the page is opened.",
    )
    title_words: int = Field(
        12,
        ge=3,
        le=40,
        description="The most words a row's title holds before it is cut at a word and ends with an ellipsis: a to-do "
        "pasted from a long note shows its first sentence, or its first words, and the whole is on its page.",
    )
    links: list[dict[str, str]] = Field(
        default_factory=list,
        max_length=12,
        description="Links to your own pages (a board, a schedule, a shared folder) shown in the header, each opening "
        "in a new tab: a name and a web address.",
        json_schema_extra={"screen_edit": True},
    )
    feedback_to: str | None = Field(
        None,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
        description="The address an idea or a comment is emailed to when there is no form to send it to (report_to, "
        "or the one the app was packaged with). Empty uses the address the app was packaged with, if any; with "
        "neither, it is drafted to copy.",
    )
    report_to: str = Field(
        "",
        description="Where Send feedback sends a problem report, an idea or a comment, and the numbers you share, "
        "after you have read all of it and pressed Send, when it isn't the address the app was packaged with. An "
        "address that starts with https, or one on this computer. Leave it empty to use the built-in one.",
    )
    feedback_problem_days: int = Field(
        3,
        ge=1,
        le=60,
        description="How many days back Send feedback looks for failed work to offer to add: a failed request to an "
        "AI account, account check, source read or error in the app, with its settings, the kind of error and the "
        "status the service answered with, but never the service's own words or what you wrote or read.",
    )
    feedback_problem_max: int = Field(
        20,
        ge=1,
        le=100,
        description="The most failures Send feedback offers to add, newest first. A failure that happened again is "
        "one line with how many times and when first and last, so each kind of failure is offered. The app also keeps "
        "five times this many kinds of app error on this computer.",
    )

    @field_validator("links")
    @classmethod
    def _links_are_names_and_addresses(cls, value: list[dict[str, str]]) -> list[dict[str, str]]:
        return _check_links(value)

    today: TodaySettings = Field(
        default_factory=TodaySettings, description="What Today's agenda and its list of what came in cover."
    )
    schedule: ScheduleSettings = Field(
        default_factory=ScheduleSettings,
        description="What the calendar page shows, its week, its hours and its months.",
    )
    followups: FollowupsSettings = Field(
        default_factory=FollowupsSettings,
        description="When something sent to a person is due a follow-up, which Today and Follow-ups both use.",
    )
    walkthrough: WalkthroughSettings = Field(
        default_factory=WalkthroughSettings, description="What the new-start walkthrough shows."
    )
    series: SeriesSettings = Field(
        default_factory=SeriesSettings, description="What a series' page works out from its meetings' guest lists."
    )
    brand: BrandSettings = Field(default_factory=BrandSettings, description="The accent color and logo.")
    notifications: NotificationsSettings = Field(
        default_factory=NotificationsSettings,
        description="Notices that something needs you, sent outward to you only: off until you turn them on.",
    )
    theme: Literal["system", "light", "dark"] = Field(
        "system",
        description="Match the computer's own setting, or always Light or always Dark.",
    )
    density: Literal["comfortable", "compact"] = Field(
        "comfortable",
        description="How much fits on screen. Roomy leaves space around each row and Compact shows more rows.",
    )
    text_size: Literal["normal", "larger", "largest"] = Field(
        "normal",
        description="How big everything is drawn in the installed app's window, at the usual size, one and a half "
        "times or twice. Cmd or Ctrl with plus, minus and zero, and the View menu on a Mac, change it too.",
    )
    time_format: Literal["auto", "12h", "24h"] = Field(
        "auto",
        description="How times of day are written, by your language or always 12-hour or 24-hour.",
    )
    time_step: int = Field(
        15,
        ge=1,
        le=120,
        description="The minutes between the times offered in a list of times (a time can still be typed to the "
        "minute).",
    )
    short_wait_minutes: int = Field(
        5,
        ge=1,
        le=120,
        description="A wait shorter than this many minutes is said in words (in a minute or so, in a few minutes) "
        "wherever the screens say when a read carries on; a longer one names the time of day.",
    )

    @field_validator("shortcuts")
    @classmethod
    def _known_shortcuts(cls, value: dict[str, str]) -> dict[str, str]:
        unknown = sorted(set(value) - set(DEFAULT_SHORTCUTS))
        if unknown:
            raise ValueError(f"unknown shortcut actions {unknown}; known: {sorted(DEFAULT_SHORTCUTS)}")
        if any(len(k) != 1 for k in value.values()):
            raise ValueError("each shortcut is a single key")
        merged = {**DEFAULT_SHORTCUTS, **value}
        if len(set(merged.values())) != len(merged):
            raise ValueError("two actions share a shortcut key")
        return merged


# ---- config/stages.yaml ---------------------------------------------------------------------------------------------


class StageDefinition(ConfigModel):
    """One stage in a record type's steps, as a plugin's default or in the workspace's stages.yaml."""

    id: str = Field("", min_length=1, description="Stable stage identifier, unique within this record type.")
    label: str = Field(
        "", min_length=1, description="Editable wording for this stage; changing it does not change stored data."
    )
    description: str = Field(
        "", description="What being in this stage means, in plain words, shown beside the stage on screen."
    )
    entry: list[str] = Field(
        default_factory=list, description="Deterministic check or standing rule ids required on entry."
    )
    starts: list[str] = Field(
        default_factory=list, description="Task kinds requested on entry, waiting for the person's go."
    )
    applies_if: list[str] = Field(
        default_factory=list,
        description="Check or standing rule ids that must all pass for this stage to apply to a record; moves pass "
        "over a stage that doesn't apply, so a check here needn't also be an entry check. Empty: it applies to every "
        "record.",
    )


class TypeStages(ConfigModel):
    moves: Literal["person", "rule"] | None = Field(None, description="Override the workspace move mode for this type.")
    stages: list[StageDefinition] | None = Field(
        None, description="Ordered stages; leave out to keep the pack's stages, or give an empty list to remove them."
    )

    @model_validator(mode="before")
    @classmethod
    def list_form(cls, value):
        return {"stages": value} if isinstance(value, list) else value

    @model_validator(mode="after")
    def unique_ids(self):
        ids = [stage.id for stage in self.stages or []]
        if len(ids) != len(set(ids)):
            raise ValueError("stage ids must be unique within a record type")
        return self


STAGE_WORDING = {
    "record_missing": "That item no longer exists.",
    "record_changed": "That item changed since you opened it. Look again, then move it.",
    "stage_unknown": "There is no stage called {stage} for this item.",
    "stage_same": "It is already in that stage.",
    "stage_skip": "Move it one stage at a time, so each stage's checks run.",
    "stage_not_applicable": "That stage doesn't apply to this item.",
    "person_required": "This move needs you.",
    "check_unavailable_rule": "Every stage after the first needs an entry check when rules move items.",
    "not_waiting": "this stage task is not waiting for approval",
    "request_changed": "the request changed since it was read",
    "request_started": "The assistant has started on it, so it can't be removed.",
    "stage_left": "the record is no longer in the stage that requested this task",
    "stage_left_before_go": "Not started: it left this stage before you started it.",
    "retry_blocked": "stage tasks need an explicit go before they can run",
    "type_unavailable": "The record type plugin is disabled.",
    "check_unavailable": "The entry check is unavailable.",
    "check_access": "The entry check cannot read this record type.",
    "check_failed": "The entry check failed to run.",
    "rule_inactive": "The standing rule is not active.",
    "rule_scope": "The record is outside this rule's scope.",
    "rule_prose": "This rule needs a deterministic code check before it can allow a move.",
    "confirm": "This stage move waits for you to confirm it.",
    "waiting": "Waiting for you to start it before this task runs.",
}


class StagesFile(FileModel):
    wording: dict[str, str] = Field(
        default_factory=lambda: dict(STAGE_WORDING),
        description="Stage explanations by key; workspace values override the default wording.",
        json_schema_extra={"laid_over": True},
    )
    moves: Literal["person", "rule"] = Field(
        "person", description="Who advances records: the person, or deterministic rules."
    )
    types: dict[str, TypeStages] = Field(
        default_factory=dict, description="Stages by record type; each supplied list replaces pack defaults."
    )

    @model_validator(mode="before")
    @classmethod
    def record_type_keys(cls, value):
        if not isinstance(value, dict):
            return value
        value = dict(value)
        types = dict(value.get("types", {}))
        for key in set(value) - {"version", "moves", "types", "wording"}:
            if key in types:
                raise ValueError(f"record type {key} is configured twice")
            types[key] = value.pop(key)
        value["types"] = types
        return value


# ---- config/rules.yaml ----------------------------------------------------------------------------------------------


class RuleScope(ConfigModel):
    task_kinds: list[str] = Field(
        default_factory=list, description="Task kinds this standing rule applies to; empty means all."
    )
    records: list[str] = Field(
        default_factory=list, description="Record types or type.field targets of this standing rule."
    )
    filter: dict[str, object] = Field(
        default_factory=dict, description="Exact field values narrowing the rule's record targets."
    )


class StandingRule(ConfigModel):
    id: str = Field("", min_length=1, description="Stable standing rule identifier.")
    text: str = Field("", description="The person's wording of the rule, used as its explanation.")
    applies_to: RuleScope = Field(default_factory=RuleScope, description="The structured target of this rule.")
    source: str | None = Field(None, description="Request or other provenance for this rule.")
    added: date | None = Field(None, description="Date this rule was added, in ISO form.")
    status: Literal["active", "retired", "promoted"] = Field(
        "active", description="Whether the standing rule is active."
    )
    check: str | None = Field(
        None,
        description="Optional deterministic code check implementing this rule; prose alone cannot pass a stage gate.",
    )
    constrains: list[str] = Field(
        default_factory=list,
        description="What the rule is about: op kinds (`question.add`) or op fields (`action.add.owners`). A run that "
        "produces one counts the rule as applied; a rule that constrains nothing is only ever present.",
    )


class RulesFile(FileModel):
    rules: list[StandingRule] = Field(
        default_factory=list, description="Standing instructions, identified separately for overrides and retirement."
    )

    @model_validator(mode="after")
    def unique_ids(self):
        ids = [rule.id for rule in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("rule ids must be unique")
        return self


# ---- registry --------------------------------------------------------------------------------------------------------

#: Config file name (without .yaml) to its model, in the order `config show` lists them.
# ---- config/watch.yaml ----------------------------------------------------------------------------------------------


#: The small fixed palette a calendar source's mark is picked from, by name.
CalendarColor = Literal["blue", "teal", "green", "orange", "red", "pink", "purple", "gray"]


class WatchSource(ConfigModel):
    id: str = Field(
        "", pattern=r"^[a-z0-9][a-z0-9-]*$", description="The source's short name: lowercase letters, digits, dashes."
    )
    connector: str = Field(
        "", min_length=1, description='What reads it: a core connector ("folder") or a plugin\'s ("<plugin>/<name>").'
    )
    label: str = Field("", description="What to call it on screen.")
    enabled: bool = Field(True, description="Off keeps its history and stops reading it.")
    every_minutes: int | None = Field(
        None,
        ge=5,
        description="How often this one source is read while the app runs, in minutes, when it is set by hand. Unset "
        "(the usual case) it follows the mail or calendar interval in watch.yaml, whatever add-on made the source.",
    )
    data_fresh_hours: int = Field(
        72,
        ge=1,
        le=8760,
        description="How old this source's own data may be, in hours, before Today says it is old. Some sources say "
        "when their data was made (a calendar kept in a file, a calendar link that says when it last changed); data "
        'older than this is told to you as old and is never read as "no changes". Raise it for a source that '
        "rarely changes.",
    )
    expect_change_days: int | None = Field(
        None,
        ge=1,
        le=365,
        description="When set, Today says so if no change has arrived in this source in this many days (a folder "
        "whose newest file is older than that). Left out, nothing is said: a source that is quiet may simply have "
        "nothing new. A plain folder can't show whether it is still being kept in step with its cloud drive, so "
        "this is how to be told when a folder you expect to change stops changing.",
    )
    project: str | None = Field(None, description="The project its changes are about, if they all are.")
    stance: Literal["follow", "understand"] = Field(
        "follow",
        description="Whose work the source holds. follow (Mine to track): its items are yours to track, so the "
        "assistant adds to-dos and questions from them. understand (Only to understand): it is another group's, so "
        "its items are read, summarized and kept as facts, and the assistant asks nobody to chase them. A page or "
        "feed added from the screens starts as understand; a source saved before this stays follow.",
    )
    holds: Literal["meetings", "absence"] = Field(
        "meetings",
        description="For a calendar: what its entries are. meetings (Meetings): events on your schedule. absence (Who "
        "is away): vacations and days off, which are read into the days the people they name are away and are never "
        "meetings or prep. The rest of an entry is not kept.",
    )
    sides: list[str] = Field(
        default_factory=list,
        description="The sides of your work this source serves, as the top-level projects that hold them (your own "
        "life included): one side files what it hands in there when the people it names don't place it; several "
        "narrow the choice to them. Empty means not said.",
        json_schema_extra={"choices": "sides"},
    )
    first_run: Literal["intake", "baseline", "recent", "all"] = Field(
        "intake",
        description="What the first read of a source does. intake: it is taken in quietly: nothing is reported as new "
        "one by one; the mail of the last first_run_days and everything in any other kind of source is handed in "
        "together, priced as one total, and left as one list to look over. baseline: it only notes what is there; "
        "recent: it also hands in what arrived, changed or happens within first_run_hours of the read (the last "
        "day's mail, today's meetings); all: everything there is handed in as new.",
    )
    first_run_hours: int = Field(
        24, ge=1, le=336, description="With first_run recent: how many hours around the first read count as recent."
    )
    first_run_days: int = Field(
        7,
        ge=1,
        le=365,
        description="With first_run intake, for mail: how many days back the first read looks. The first import "
        "never looks further than 14 days or hands in more than 500 messages, whatever this says. A stored larger "
        "reach is kept for an authorized historical read. Older mail isn't read on that first import, and Today says "
        "so. Any other kind of source is taken in whole.",
    )
    report_removed: bool = Field(
        True,
        description="Hand in an item that disappeared from the source. Mail is never handed in for leaving a folder "
        "(filed, archived or deleted is routine); this covers other items, such as a page, a file or a feed entry.",
    )
    data_level: Literal["open", "internal", "restricted"] | None = Field(
        None,
        description="How sensitive what this source holds is: its items go only to AI accounts allowed this level. "
        "Empty: the level set for its kind of source, else the default for all sources.",
    )
    account: str | None = Field(
        None,
        description="For a source of an add-on that signs in as you: which signed-in account it reads, by its address. "
        "Empty: the only account signed in; with several signed in, a source must say which.",
    )
    color: CalendarColor | None = Field(
        None,
        description="For a calendar source: the color of the small mark the schedule shows beside the calendar's name, "
        "picked from a short list. The name is always shown as well, so the color is never the only way to tell "
        "calendars apart. Empty: no mark.",
    )
    capture: bool = Field(
        False,
        description="For a mail source: everything it reads is mail you put there for yourself to keep track of (a "
        "folder or label you move mail to, set where the source reads). Mail in it from one of your own addresses, "
        "when your mail service proved you sent it and a copy is in your Sent folder, is handed in as your own words, "
        "like a note you typed; any other mail is read as usual, as outside content, and what it asks to change waits "
        "for you.",
    )
    capture_address: str | None = Field(
        None,
        description="For a mail source: an address that mail to is yours to keep track of, such as an alias of your "
        "own address (name+capture@example.com). Mail to it from one of your own addresses, when your mail service "
        "proved you sent it and a copy is in your Sent folder, is handed in as your own words; any other mail is read "
        "as usual, as outside content.",
    )
    mailbox: str | None = Field(
        None,
        description="For a source that reads another folder of a mailbox that is connected (the mail you sent, say): "
        "the id of that mailbox's source. It serves the same sides, is as private, signs in the same way and is turned "
        "off and removed with it. Empty: a source of its own.",
    )
    role: Literal["sent", "deleted"] | None = Field(
        None,
        description="For a mail source the app started beside a mailbox: what its mail is. sent: the account's own "
        "sent mail (credited to you, read for the promises you made and the replies you sent). deleted: mail you "
        "deleted, read over first_run_days for your schedule and for learning what you ignore, and never for to-dos. "
        "Empty: an ordinary source.",
    )
    author: str | None = Field(
        None,
        description="Whose work the source holds when it is all one person's or one team's: a person's id (yours "
        "makes everything in it your own work) or a team's id. Empty: the author of each change is read from the "
        "change itself.",
    )
    settings: dict[str, Any] = Field(
        default_factory=dict, description="The connector's own settings (a folder's path, say), checked by it."
    )


class TriageRule(ConfigModel):
    name: str = Field("", min_length=1, description="What the rule is called, shown with what it closed.")
    kind: str = Field(
        "",
        min_length=1,
        description="The matcher: cosmetic, by-us, terms-absent, name-matches, bulk-mail, service-category, "
        'sender-rule, or a plugin\'s ("<plugin>/<name>").',
    )
    params: dict[str, Any] = Field(
        default_factory=dict, description="The matcher's settings (terms, patterns, senders, domains, categories)."
    )
    why: str = Field("", description="What the person reads; {reason} is the matcher's own words. Empty: just those.")

    @field_validator("why")
    @classmethod
    def _why_fills_in(cls, value: str) -> str:
        return fill_ins.check(value, ["reason"], "what a rule says")

    sources: list[str] = Field(default_factory=list, description="The sources it applies to; empty: all of them.")
    projects: list[str] = Field(
        default_factory=list,
        description="Projects the matcher looks for by name (terms-absent, name-matches), held by id: their names now "
        "count as terms, so a rename never detaches the rule. A name typed here is saved as the project's id; a "
        "project that is gone gives no terms, and the rule then closes nothing.",
    )
    people: list[str] = Field(
        default_factory=list,
        description="People the matcher looks for by name (terms-absent, name-matches), held by id like projects: "
        "their names and other names now count as terms.",
    )
    set_aside: Literal["personal", "sales", "notices", "never"] | None = Field(
        None,
        description="With a match, put mail in the Set aside folder (sales and promotions, or automated notices) "
        "instead of plainly closing it; never keeps the mail with the assistant, over any set-aside rule after it "
        "and over the built-in sorting. Personal (written by an earlier version) no longer sets mail aside: the "
        "mail is handed in and filed under the Personal project. Empty: the rule closes the change as usual.",
    )


class VersionLink(ConfigModel):
    source: str = Field("", description="The id of the watched folder the files are in.")
    files: list[str] = Field(
        default_factory=list,
        description="The files the person said are one document, as the folder lists them (their paths inside it).",
    )


class VersionFamilies(FileModel):
    enabled: bool = Field(
        True,
        description="Treat files in a watched folder that differ only by version marks or the words below as versions "
        "of one document: only the current copy is read, and a change to an older copy closes itself. Files of one "
        "name with different dates and no version mark are each their own document, and each is read.",
        json_schema_extra={"advanced": True},
    )
    ignore_words: list[str] = Field(
        default_factory=lambda: ["FOR REVIEW", "DRAFT", "FINAL", "ARCHIVE", "ARCHIVED", "COPY", "SUPERSEDED"],
        description="Words in a file name that mark a version and are left out when files are grouped into one "
        "document's versions. Version marks (v3, v3_1) and dates are always left out; a bare number is an id. "
        "Files with different dates and no version mark are never grouped.",
        json_schema_extra={"advanced": True},
    )
    final_words: list[str] = Field(
        default_factory=lambda: ["FINAL"],
        description="Which of those words say a document is finished. When an earlier file of the same name isn't "
        "marked so, the assistant is told that it may be a draft of the finished one, or a document of its own, and "
        "judges by what each says. No file closes for it.",
        json_schema_extra={"advanced": True},
    )
    archive_folders: list[str] = Field(
        default_factory=lambda: ["Archive", "Old", "Superseded"],
        description="Folder names that hold old copies: a file in one is never the current copy, and the folder "
        "doesn't make a new document.",
        json_schema_extra={"advanced": True},
    )
    same_document: list[VersionLink] = Field(
        default_factory=list,
        description="Files the person said are versions of one document although their names differ. Each entry names "
        "a watched folder and the files; the documents those files belong to, with versions saved later, are one. "
        'Made by "Same document as" on a file\'s page and on Handled for you; undone there too.',
        json_schema_extra={"internal": True},
    )
    not_same: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Files the person said are not versions of the document their name suggests, by watched folder: "
        'each stands on its own, so the name rule never joins it to another again. Made by "Not the same document".',
        json_schema_extra={"internal": True},
    )
    current: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Files the person said are the current copy of their document, by watched folder, when the "
        'version marks and dates in the names couldn\'t tell. Made by the answer to "Which copy is the current one?".',
        json_schema_extra={"internal": True},
    )


class AutomatedMail(FileModel):
    set_aside: bool = Field(
        True,
        description="Let the built-in rules notice automated notices, such as a one-time code from a no-reply address, "
        "and bulk mail from an automated sender or in the mail service's updates category, except a security or "
        "account notice, which comes through. With the assistant sorting your mail they are only hints it weighs. "
        "When you sort with rules only, they set that mail aside into the Automated notices section with no AI run, "
        "after your own rules, so a rule that keeps mail from a sender wins.",
    )
    senders: list[str] = Field(
        default_factory=lambda: ["no-reply", "noreply", "no_reply", "do-not-reply", "donotreply", "notification"],
        description="Words an automated sender's address starts with, before the @ sign (no-reply, notifications and "
        "the like). A one-time code or security mail from such a sender is an automated notice, and so is bulk mail "
        "from one.",
    )
    words: list[str] = Field(
        default_factory=lambda: [
            "verification code",
            "one-time code",
            "one-time password",
            "security code",
            "sign-in code",
            "login code",
            "passcode",
            "new sign-in",
            "new login",
            "sign-in attempt",
            "security alert",
            "suspicious activity",
            "reset your password",
            "access token",
            "personal access token",
            "app password",
            "api key was",
            "was added to your account",
            "was added to your",
            "new device",
            "signed in from",
            "security notice",
            "security notification",
            "verify your email",
            "confirm your email",
        ],
        description="Words in the subject or text that say a mail looks like an automated notice (a one-time code, a "
        "sign-in alert or a security notice). They only hint to the assistant and to the check on a fact from a "
        "notice; what rules-only sorting sets aside is decided by the routine words below.",
    )
    routine_words: list[str] = Field(
        default_factory=lambda: [
            "verification code",
            "one-time code",
            "one-time password",
            "security code",
            "sign-in code",
            "login code",
            "passcode",
            "use this code",
            "your code is",
        ],
        description="Words in the subject or text that say a mail from an automated sender is only a routine, "
        "standalone code (a one-time sign-in code). With rules-only sorting, only such mail is set aside as an "
        "automated notice. A security notice that asks you to do something, reports a change to your account or is "
        "unclear is never set aside by this.",
    )
    keep_words: list[str] = Field(
        default_factory=lambda: [
            "security",
            "sign-in",
            "sign in",
            "signed in",
            "login",
            "log in",
            "password",
            "recovery",
            "verify",
            "confirm",
            "suspicious",
            "locked",
            "your account",
            "action needed",
            "action required",
        ],
        description="Words in the subject that make an automated sender's bulk mail something to look at, not set "
        "aside: a security or account notice may ask for an action or report a change. With rules-only sorting, bulk "
        "mail from an automated sender whose subject holds one of them comes through.",
    )


class MailKind(FileModel):
    senders: list[str] = Field(
        default_factory=list,
        description="Words a sender's address starts with, before the @ sign. With one of these, a word below in the "
        "subject or text makes the mail this kind.",
    )
    subject_words: list[str] = Field(
        default_factory=list, description="Phrases in the subject line that alone make the mail this kind."
    )
    words: list[str] = Field(
        default_factory=list,
        description="Phrases in the subject or text that, from a sender above, make the mail this kind.",
    )


def _kind(what: str, senders: list[str], subject_words: list[str], words: list[str]) -> Any:
    return Field(
        default_factory=lambda: MailKind(senders=senders, subject_words=subject_words, words=words),
        description=f"How {what} is recognized.",
    )


class MailKinds(FileModel):
    enabled: bool = Field(
        True,
        description="Use the words below to spot bills and statements, orders, and shipping and delivery notices. The "
        "words only hint at the kind. With the assistant's sorting on, each message's hint goes beside its header and "
        "the assistant says what kind it is; with rules only sorting, or when that run can't be made, the words "
        "decide. "
        "Such mail is never set aside and is handed to the assistant as something to do for your own life. It applies "
        "after your own rules, so a rule that sets mail aside from a sender wins.",
    )
    bill: MailKind = _kind(
        "a bill or statement",
        [
            "billing",
            "bills",
            "statements",
            "statement",
            "invoice",
            "invoices",
            "accounts",
            "customerservice",
            "customer.service",
            "customer-service",
            "customercare",
            "ebill",
            "paperless",
        ],
        [
            "your bill",
            "your statement",
            "statement for",
            "statement is ready",
            "statement available",
            "new statement",
            "e-statement",
            "ebill",
            "bill is ready",
            "bill is due",
            "amount due",
            "payment due",
            "payment reminder",
            "invoice",
        ],
        ["amount due", "due date", "payment due", "due on", "minimum payment", "statement"],
    )
    order: MailKind = _kind(
        "an order confirmation",
        ["orders", "order", "receipts"],
        ["order confirmation", "your order", "thank you for your order", "order receipt", "order #"],
        ["order number", "order confirmation", "thank you for your order", "order total"],
    )
    shipping: MailKind = _kind(
        "a shipping or delivery notice",
        ["shipping", "delivery", "tracking", "dispatch", "shipment"],
        [
            "has shipped",
            "has been shipped",
            "shipping confirmation",
            "out for delivery",
            "has been delivered",
            "was delivered",
            "delivery update",
            "tracking number",
            "on its way",
            "your package",
            "your parcel",
        ],
        ["tracking number", "estimated delivery", "out for delivery", "has shipped"],
    )


class MailService(ConfigModel):
    id: str = Field(
        "",
        min_length=1,
        description="What a setting or a connection names the service by; an entry with a shipped id replaces it.",
    )
    name: str = Field("", min_length=1, description="The service's name as the screen shows it.")
    imap_host: str = Field("", min_length=1, description="The name of the service's incoming mail server.")
    imap_port: int = Field(993, ge=1, le=65535, description="The number the incoming mail server listens on.")
    user_hint: str = Field("", description="One line on what to type as the user name, such as the full address.")
    app_password_steps: list[str] = Field(
        default_factory=list, description="Short plain lines, in order, on making an app password in the service."
    )
    app_password_page: str = Field(
        "",
        description="The service's own page for making an app password, as a web address without its https:// start "
        "(the app adds it); empty when there is none.",
    )
    calendar_steps: list[str] = Field(
        default_factory=list,
        description="Short plain lines, in order, on finding the private address of the service's calendar; empty "
        "when the service has none to give.",
    )
    sent_folder: str | None = Field(
        None,
        description="The usual name of the service's sent folder, when it has one and keeps it in every language. "
        "Empty: the folder the server marks as sent mail.",
    )
    archive_to_all_mail: bool = Field(
        False,
        description="Whether the service keeps all mail in one folder and marks none as the archive, so Archive moves "
        "messages to the folder the server marks as all mail.",
    )

    @field_validator("app_password_page")
    @classmethod
    def _page_without_scheme(cls, value: str) -> str:
        if "://" in value or any(c.isspace() for c in value):
            raise ValueError("give the page as a web address without its https:// start, such as example.com/page")
        return value

    @property
    def page_url(self) -> str:
        """The page as a secure web address, or empty."""
        return f"https://{self.app_password_page}" if self.app_password_page else ""


class WatchFile(FileModel):
    sources: list[WatchSource] = Field(default_factory=list, description="The places the assistant keeps reading.")
    triage: list[TriageRule] = Field(
        default_factory=list,
        description="Rules, in order, that close a watched change before the assistant reads it; the first match wins.",
    )
    sent_folder_names: list[str] = Field(
        default_factory=lambda: ["Sent", "Sent Items", "Sent Mail", "Sent Messages", "INBOX.Sent"],
        description="The names a mailbox's sent folder may have, tried in this order (ignoring capitals) when the mail "
        "server doesn't mark which folder holds sent mail. The folder the server marks always comes first. A mailbox "
        "connected for the first time also reads its sent folder, found this way.",
        json_schema_extra={"internal": True},
    )
    mail_services_extra: list[MailService] = Field(
        default_factory=list,
        description="Mail services of your own to pick from when connecting a mailbox with an app password, each with "
        "its name, its mail server and the steps for making an app password. An entry with a shipped service's id "
        "replaces it.",
    )
    set_aside_defaults: bool = Field(
        True,
        description="What the app's built-in rules notice about mail: mailing lists and bulk mail, mail the mail "
        "service files under promotions, social, forums or updates, and automated notices. With the assistant sorting "
        "your mail, they only give it hints and set nothing aside. When you sort with rules only, they set that mail "
        "aside with no AI run, after your own rules, so a rule that keeps mail from a sender wins. Off, they notice "
        "nothing.",
    )
    versions: VersionFamilies = Field(
        default_factory=VersionFamilies,
        description="How versions of one document in a watched folder are told apart from the current copy.",
        json_schema_extra={"advanced": True},
    )
    automated_mail: AutomatedMail = Field(
        default_factory=AutomatedMail,
        description="How automated mail with a one-time code is recognized and set aside by rules.",
    )
    mail_kinds: MailKinds = Field(
        default_factory=MailKinds,
        description="How bills and statements, orders, and shipping and delivery notices are recognized by rules; "
        "they are tracked for the Personal project, never set aside.",
    )
    sorting: Literal["ai", "rules"] = Field(
        "ai",
        description="How mail that none of your own rules place is sorted. With the assistant, one small, low-cost "
        "run reads only each message's sender, subject line and the mail service's category (never the text) and says "
        "whether it is for your job or business, personal, sales or a notice, and whether it is a bill, an order or a "
        "delivery. The app's built-in rules (bulk mail, the mail service's categories, one-time codes) only give it "
        "hints beside each header, and it decides. Sales and notices are set aside, except a bill, an order or a "
        "delivery, which is never set aside, and personal mail is handed in and filed as personal. When it is unsure, "
        "the message is treated as for your job or business, so nothing is hidden on a guess. With rules only, there "
        "is no run and only the rules set mail aside.",
    )
    acting: list[str] = Field(
        default_factory=list,
        description="The accounts the assistant may act on after your yes (send a message, file mail, write an event): "
        "an account not ticked is only read, and what the assistant drafts for it is carried out by you with Copy. "
        "Only you change this; nothing the assistant reads or proposes can.",
        json_schema_extra={"choices": "acting_accounts"},
    )
    burst_items: int = Field(
        5,
        ge=1,
        le=100,
        description="When one read of a watched page, feed or tracker hands in more changed items than this, they are "
        "filed as one input for each project, every item its own block in it, instead of one input each. Mail, "
        "calendars and folders always stay one input per item.",
    )
    settle_after_seconds: int = Field(
        60,
        ge=5,
        le=3600,
        description="When a send got no clear answer (the connection dropped, or the service did not say), the app "
        "asks the service whether the message went out after this many seconds, and again after twice as long each "
        "time it still says nothing. It never sends the message again.",
    )
    settle_tries: int = Field(
        5,
        ge=1,
        le=20,
        description="How many times the app asks the service whether a message went out, after a send with no clear "
        "answer, before it shows the message as possibly sent and asks you to check.",
    )
    propose_days: int = Field(
        14,
        ge=1,
        le=90,
        description="How many days ahead to look for a free time when you propose another time for an invitation.",
    )
    propose_slots: int = Field(
        6,
        ge=1,
        le=20,
        description="How many free times to offer at most when you propose another time for an invitation. Each is as "
        "long as the invitation and starts a free gap in your working week.",
    )
    propose_round_minutes: int = Field(
        15,
        ge=1,
        le=60,
        description="The first free time offered when you propose another time starts at the next multiple of this "
        "many minutes after now, so no time starts at an odd moment.",
    )
    look_back_choices: list[int] = Field(
        default_factory=lambda: [7, 14],
        description="How many more days further back than the first read the person can ask a mail source to look, "
        "offered as a list to pick from. Each shows its item count and cost before anything is read.",
    )
    full_read_choices: list[int] = Field(
        default_factory=lambda: [7, 14],
        description="After a mail account is first signed in, how many days back its mail can be read in full, offered "
        'as a list to pick from with each one\'s item count and cost. None is chosen for the person, and "Not now" '
        "is always one of the choices. Empty: the question is not asked.",
    )

    @field_validator("look_back_choices", "full_read_choices")
    @classmethod
    def _reach_is_a_whole_span(cls, v: list[int]) -> list[int]:
        for days in v:
            if not 1 <= days <= MAIL_HISTORY_MAX_DAYS:
                raise ValueError(f"a mail reach is at most {MAIL_HISTORY_MAX_DAYS} days, not {days}")
        return v

    look_back_max_items: int = Field(
        100,
        ge=1,
        le=1000,
        description="The most older messages one look further back asks a mail source for. A look that would find "
        "more takes the newest of them and says where the mail it took starts.",
    )
    full_read_max_items: int = Field(
        500,
        ge=1,
        le=100000,
        description="The most older messages the full read after a first sign-in counts and reads for the reach the "
        'person chose, in pages of `full_read_page_items`. A reach with more says "at least" '
        "and reads the newest of them.",
    )
    full_read_page_items: int = Field(
        500,
        ge=1,
        le=1000,
        description="How many messages one page of the full read after a first sign-in asks the mail service for. "
        "Each page after the first starts on the day the one before ended on, so a larger page repeats a smaller "
        "share of what was already read. The read goes one page at a time in the background, taking turns with the "
        "person's other accounts.",
    )
    full_read_count_minutes: int = Field(
        15,
        ge=0,
        le=1440,
        description="How long the counts shown for the full-read choices are kept before the mail service is asked "
        "again, so that having the choice open never uses up the service's allowance. 0 asks every time. A count is "
        "dropped sooner when that source is read, its full read starts or carries on, or its settings change.",
    )
    older_read_throttle_minutes: int = Field(
        15,
        ge=1,
        le=1440,
        description="When the mail service asks a read of older mail to slow down and says nothing of how long, the "
        "read carries on after this many minutes. When it says how long, that is used.",
    )
    older_read_retry_minutes: int = Field(
        10,
        ge=1,
        le=1440,
        description="When a read of older mail stops because the mail service failed or couldn't be reached, it "
        "carries on after this many minutes, from where it stopped.",
    )
    older_read_tries: int = Field(
        3,
        ge=1,
        le=20,
        description="How many times in a row a read of older mail carries on after the mail service slowed it down, "
        "failed or couldn't be reached, without getting any further. After the last, Today offers to read the rest.",
    )
    first_headers_days: int = Field(
        MAIL_IMPORT_MAX_DAYS,
        ge=0,
        le=MAIL_HISTORY_MAX_DAYS,
        description="After a mail account is first signed in, how many days back its message headers (who wrote to "
        "whom, when and where each message ended up, never its text) are read once as ground for the assistant's "
        "first look at your habits. A new install reads 14 days. A stored larger reach is used as written. It costs "
        "no assistant work and holds nothing for you to do. 0: not read.",
    )
    first_headers_max_items: int = Field(
        500,
        ge=1,
        le=50000,
        description="The most message headers that first read asks a mail source for. A longer reach with more "
        "takes the newest. A stored larger number is used as written.",
    )
    first_headers_sample_items: int = Field(
        300,
        ge=0,
        le=5000,
        description="At sign-in, how many of a mail account's newest message headers are read straight after its first "
        "read, so the first look at your habits has something to go on. The rest of the days back are read later, in "
        "the background, at the pace the mail service allows. 0: none at sign-in, all of it later.",
    )
    gate_default_per_second: float = Field(
        2.0,
        gt=0,
        le=100,
        description="How many requests a second the app makes to one account's service when the add-on declared no "
        "pace of its own. Every part of the account (inbox, sent mail, counts, retries) shares it.",
    )
    gate_floor_per_second: float = Field(
        0.1,
        gt=0,
        le=100,
        description="The slowest pace an account is held to, in requests a second: each time the service asks to wait, "
        "the pace halves until it reaches this.",
    )
    gate_wait_seconds: float = Field(
        5.0,
        ge=0,
        le=300,
        description="The longest a request waits for its turn at an account's pace. A request whose turn is further "
        "off stops as slowed down, with the time left, and is tried again later.",
    )
    gate_throttle_seconds: int = Field(
        60,
        ge=1,
        le=86400,
        description="How long every request to an account's service is held when the service asks to wait and says "
        "nothing of how long. When it says how long, that is used.",
    )
    gate_recover_minutes: float = Field(
        5.0,
        ge=0,
        le=1440,
        description="After this many quiet minutes (no request asked to wait), an account's slowed pace is raised "
        "once, up to the pace it started at. 0 never raises it again until the app restarts.",
    )
    gate_recover_factor: float = Field(
        1.5,
        ge=1,
        le=10,
        description="How much an account's slowed pace is multiplied by each time quiet minutes raise it.",
    )
    check_reading_headers: int = Field(
        20,
        ge=1,
        le=200,
        description="How many of an account's newest message headers the Check reading button on its menu asks for, "
        "one after another at the account's pace, to show the requests sent, refusals and waits. Nothing is kept.",
    )
    arrival_reads_per_day: int = Field(
        2,
        ge=0,
        le=24,
        description="How many times a day a parcel's carrier page is read while the parcel has no arrival day. Each "
        "parcel is read once each time, and never once it has a day or has arrived. Zero never reads a carrier's page: "
        "nothing about a parcel leaves the computer.",
    )
    arrival_max_parcels: int = Field(
        10, ge=1, le=50, description="The most parcels whose carrier page is read in one pass."
    )
    arrival_weeks: int = Field(
        6,
        ge=1,
        le=52,
        description="For how many weeks from the day its mail came a parcel with no arrival day is looked up on its "
        "carrier's page. After that it keeps its Track link and is not looked up again.",
    )
    arrival_page_max_chars: int = Field(
        6000,
        ge=500,
        le=20000,
        description="The most characters of a carrier's page the assistant reads; the rest of a long page is left out.",
    )
    arrival_page_min_chars: int = Field(
        40,
        ge=0,
        le=1000,
        description="A page with less text than this once its scripts and markup are taken out (a page that only "
        "works with scripts) is not sent to the assistant, and the parcel stays without a day.",
    )
    sorting_batch: int = Field(
        25,
        ge=1,
        le=100,
        description="How many messages one sorting run covers: the unsorted mail of a read goes in groups of this "
        "size, one run for each group.",
    )
    sorting_typical_day: int = Field(
        60,
        ge=1,
        le=5000,
        description="How many messages a day to count on when the app shows what the assistant's sorting costs a day, "
        "until it has read enough of your mail to count them itself.",
    )
    estimate_message_chars: int = Field(
        4000,
        ge=200,
        le=100_000,
        description="How long a message is counted as, in characters, in the most a read could cost while none of the "
        "source's mail has been read yet. Afterwards its own messages are counted.",
        json_schema_extra={"advanced": True},
    )
    estimate_kept_share: float = Field(
        0.5,
        ge=0.0,
        le=1.0,
        description="The share of a source's messages to count on the assistant reading in full when a read's cost is "
        "shown, until it has sorted enough of that source's mail (one sorting run's worth) to count the share itself. "
        "The rest is set aside by the sorting and never read in full, so it costs only the sorting. Half is a middle "
        "guess for a busy inbox; the most the read could cost always counts every message as read.",
    )
    set_aside_keep_seconds: int = Field(
        60,
        ge=0,
        description="After you confirm set-aside mail is not work for you, how long the app keeps its copy so Undo can "
        "bring it back; then the copy is deleted from the app (it stays in your mailbox). 0 deletes at once.",
    )
    folders_cache_minutes: float = Field(
        5,
        ge=0,
        le=1440,
        description="How long the app keeps the list of an account's folders and labels after asking the account's "
        "service for it, so opening Move to or Label again doesn't ask again. 0 asks every time.",
    )
    folders_timeout_seconds: float = Field(
        10,
        gt=0,
        le=120,
        description="How long the app waits for an account's service to list its folders and labels. When it takes "
        "longer, Move to and Label ask you to type the name, as for an account that can't list them.",
    )
    handled_rule_section: Literal["sales", "notices"] = Field(
        "notices",
        description="Where mail goes when you choose Always set aside mail like this on mail the assistant already "
        "read and found nothing to do in (that mail has no section of its own): sales or notices (automated "
        "notices). A file that still says personal reads as notices, because personal mail is never set aside.",
    )

    @field_validator("handled_rule_section", mode="before")
    @classmethod
    def _handled_rule_section_was_personal(cls, value: Any) -> Any:
        """Personal mail is never set aside, so a file that still says personal means automated notices."""
        return "notices" if value == "personal" else value

    handled_keep_days: int = Field(
        30,
        ge=1,
        le=3650,
        description="How many days an item stays listed on Handled for you after the app set it aside, a rule closed "
        "it or the assistant read it with nothing to do. Then it leaves the list, and for mail set aside before it was "
        "read the app deletes its own copy; the original stays where it came from (your mailbox, say).",
    )
    public_mail_domains_extra: list[str] = Field(
        default_factory=list,
        description="Mail domains anyone can have an address at, added to the ones the app already knows. No sorting "
        "rule is offered for a whole domain listed here or known to the app; a rule for one sender still is.",
    )
    failures_before_asking: int = Field(
        3,
        ge=1,
        description="Failed reads in a row before the person is asked about a source; one question, not one per read.",
    )
    crash_wait_max_hours: int = Field(
        24,
        ge=1,
        le=168,
        description="The longest a source waits before it is read again after reads that stopped with an error nothing "
        "expected: one read interval after the first, doubled after each one in a row, up to this many hours.",
    )
    mail_read_minutes: int = Field(
        10,
        ge=5,
        description="How often every mail source is read while the app runs, in minutes, whether a core connector or "
        "an add-on made it. A source whose own interval is set by hand keeps it.",
        json_schema_extra={"choices": "read_minutes"},
    )
    calendar_read_minutes: int = Field(
        10,
        ge=5,
        description="How often every calendar source is read while the app runs, in minutes, whether a core "
        "connector or an add-on made it. A source whose own interval is set by hand keeps it.",
        json_schema_extra={"choices": "read_minutes"},
    )
    unread_gap_factor: float = Field(
        2,
        ge=1,
        description="How many times a source's own read interval it may go unread, failing, before it becomes a "
        "line on Today for you to act on (1 is as soon as one interval has passed). A source with no network is "
        "not counted.",
    )
    mass_removal_share: float = Field(
        0.5,
        gt=0,
        le=1,
        description="The share of a folder's known files that may be missing from one read before the read is held "
        "for you instead of taken as removals (at least five files must be missing too; a folder that held files "
        "and now lists none is always held, however few). A cloud drive that disconnected shows as an empty folder; "
        "you choose whether the files were removed.",
    )
    stale_after_hours: int = Field(
        24,
        ge=1,
        le=720,
        description="A source that is on and hasn't been read successfully for this many hours is named where Today "
        "would otherwise say nothing needs you, so a mailbox that isn't being read never looks like a quiet day.",
    )
    default_data_level: Literal["open", "internal", "restricted"] = Field(
        "internal",
        description="How sensitive what a watched source holds is, when the source and its kind say nothing.",
    )
    connector_data_levels: dict[str, Literal["open", "internal", "restricted"]] = Field(
        default_factory=dict,
        description="The data level for each kind of source (by its connector name), for sources that set none.",
    )

    @model_validator(mode="after")
    def unique_ids(self):
        ids = [source.id for source in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("source ids must be unique")
        return self


# ---- config/steward.yaml ---------------------------------------------------------------------------------------------


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class RemindersSettings(ConfigModel):
    working_start: str = Field(
        "09:00",
        description="The time the working day starts. What the assistant adds on its own that came in earlier waits "
        "until then, and Tomorrow morning snoozes to it. A reminder you set for an earlier time still comes at "
        "that time.",
        json_schema_extra={"choices": "times_of_day"},
    )
    working_end: str = Field(
        "17:30",
        description="The time the working day ends. What the assistant adds on its own that came in later waits for "
        "the next working day, and Later today is left out of the snooze choices once it would fall after it. An end "
        "before the start means a night shift, which runs past midnight into the next morning. A reminder you set "
        "for a later time still comes at that time.",
        json_schema_extra={"choices": "times_of_day"},
    )
    working_first_day: Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"] = Field(
        "monday", description="The first day of the working week. Next week snoozes to this day."
    )
    working_last_day: Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"] = Field(
        "friday",
        description="The last day of the working week. The days between the first and the last are working days.",
    )
    quiet_start: str = Field(
        "21:00",
        description="When quiet hours start. What falls in them waits and arrives once they end.",
        json_schema_extra={"choices": "times_of_day"},
    )
    quiet_end: str = Field(
        "07:00",
        description="The time quiet hours end. They may start in the evening and end the next morning.",
        json_schema_extra={"choices": "times_of_day"},
    )
    missed: Literal["each", "summary"] = Field(
        "each",
        description="How overdue reminders, ones that came due while the app wasn't running, arrive on waking. each: "
        "one line for each. summary: one line listing them.",
    )
    later_today_hours: int = Field(
        3, ge=1, le=12, description="How many hours from now Later today snoozes to, when that is still a working time."
    )
    evening: str = Field(
        "18:00",
        description="The time This evening snoozes to.",
        json_schema_extra={"choices": "times_of_day"},
    )
    late_after_minutes: int = Field(
        5,
        ge=1,
        le=1440,
        description="A reminder that came due this long ago or more, without being shown, is marked late: the app or "
        "the computer was not running when it came due.",
    )
    where: Literal["nowhere", "app", "calendar", "mail"] = Field(
        "nowhere",
        description="Where a reminder reaches you when the app isn't open. It can stay on Today only; be an entry in "
        "the app's own calendar with an alarm, which stays on this computer; be an event with an alarm on your own "
        "calendar at a signed-in calendar account; or be a message to your own address at a mailbox account. The "
        "last two are drafted for you to look at in Waiting to go out, and a standing yes you give in Settings lets "
        "them go without asking, and only that yes does.",
    )
    where_account: str = Field(
        "",
        description="The account the calendar or mail reminders go through, one that can act (see Let the assistant "
        "act after your yes). Empty until you pick one; not used for the app's own calendar.",
        json_schema_extra={"choices": "acting_accounts"},
    )
    look_ahead_hours: int = Field(
        24,
        ge=1,
        le=168,
        description="How far ahead a reminder is drafted: a reminder that comes due within this many hours gets its "
        "mail or event. An event goes on the calendar then. A mail goes at the reminder's time while the app runs, or "
        "earlier as the app closes, so it can still reach you.",
    )
    allowed_data: DataLevel = Field(
        "internal",
        description="The most sensitive to-do whose own words a reminder may carry out to the account it goes to. A "
        'to-do above this level goes out as a plain "A reminder from" line with only the time, and its words stay in '
        "the app.",
    )

    @field_validator("working_start", "working_end", "quiet_start", "quiet_end", "evening", mode="before")
    @classmethod
    def _a_time_of_day(cls, value: Any) -> Any:
        # An unquoted 17:30 is read by a YAML file as the number of minutes it is; give it back as the clock time.
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 24 * 60:
            value = f"{value // 60:02d}:{value % 60:02d}"
        if not isinstance(value, str) or not _CLOCK.match(value):
            raise ValueError("pick a time of day, such as 09:00")
        return value

    @model_validator(mode="after")
    def _hours_make_sense(self) -> RemindersSettings:
        # An end before the start is a night shift: the hours run past midnight into the next morning.
        if self.working_start == self.working_end:
            raise ValueError("working hours can't start and end at the same time: pick two different times")
        if self.quiet_start == self.quiet_end:
            raise ValueError("quiet hours can't start and end at the same time: pick two different times")
        return self


class SentMatchSettings(ConfigModel):
    window_days: int = Field(
        7,
        ge=1,
        le=60,
        description="A message you sent is matched to a message you copied from the app only when it went to the same "
        "person within this many days after you copied it. The difference between the two is what the assistant "
        "learns your wording from.",
    )
    similarity: float = Field(
        0.6,
        ge=0.1,
        le=1.0,
        description="How alike a sent message and a copied one must be, from 0 to 1 (the share of their words they "
        "have in common), for them to count as the same message. Lower matches messages you rewrote heavily; higher "
        "only matches those you hardly changed.",
    )
    ask_after_days: int = Field(
        2,
        ge=1,
        le=60,
        description="A message you copied that no sent message matches gets one line on Today asking whether it went "
        "out, after this many days. Only when a mailbox's sent folder is being read. Still to send asks again after "
        "the same number of days.",
    )


class WeekAheadSettings(ConfigModel):
    max_rows: int = Field(
        8,
        ge=1,
        le=20,
        description="The most rows the week ahead shows for the coming week, one for each thing that happens in it. "
        "What doesn't fit is left out, the soonest kept.",
    )


class BriefSettings(ConfigModel):
    enabled: bool = Field(
        True,
        description="Today opens with a card for the morning brief, the evening wrap-up and the Monday briefing.",
    )
    morning_from: str = Field(
        "06:00",
        description="The time the morning brief starts to show on Today. Before it, there is no brief.",
        json_schema_extra={"choices": "times_of_day"},
    )
    evening_from: str = Field(
        "17:00",
        description="The time the evening wrap-up takes the place of the morning brief on Today.",
        json_schema_extra={"choices": "times_of_day"},
    )
    overnight_from: str = Field(
        "18:00",
        description="What changed since this time on the last working day before today is what changed overnight, in "
        "the morning brief.",
        json_schema_extra={"choices": "times_of_day"},
    )
    weekly_day: Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"] = Field(
        "monday",
        description="The day of the week the Monday briefing shows, on the first time Today is opened that day. It "
        "covers this day through the last working day.",
    )
    max_lines: int = Field(
        5,
        ge=1,
        le=20,
        description="The most lines one section of a brief shows. What doesn't fit becomes one line saying how many "
        "more there are on Today.",
    )
    goals_min: int = Field(
        1,
        ge=1,
        le=10,
        description="The fewest goals for the week you confirm. One is enough. Fewer than this is not kept as the "
        "week's goals.",
    )
    goals_max: int = Field(
        5, ge=1, le=10, description="The most goals for the week you confirm, and how many the briefing proposes."
    )
    offer_reminders: bool = Field(
        True,
        description="Whether the morning brief offers a reminder for a to-do that has a day coming up and no "
        "reminder. Remind me sets one for the working morning before it is due.",
    )
    remind_within_days: int = Field(
        3,
        ge=1,
        le=60,
        description="How many days ahead a to-do's day can be for the morning brief to offer a reminder for it.",
    )
    dated_risk_days: int = Field(
        3,
        ge=0,
        le=60,
        description="How many days ahead a deadline, renewal or expiry that a mail or a booking states can be for the "
        "morning brief to list it as at risk, starting with the day itself. Zero turns these lines off.",
    )

    @field_validator("morning_from", "evening_from", "overnight_from", mode="before")
    @classmethod
    def _a_time_of_day(cls, value: Any) -> Any:
        # An unquoted 17:30 is read by a YAML file as the number of minutes it is; give it back as the clock time.
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 24 * 60:
            value = f"{value // 60:02d}:{value % 60:02d}"
        if not isinstance(value, str) or not _CLOCK.match(value):
            raise ValueError("pick a time of day, such as 09:00")
        return value

    @model_validator(mode="after")
    def _goals_make_sense(self) -> BriefSettings:
        if self.morning_from >= self.evening_from:
            raise ValueError("the evening wrap-up must start after the morning brief: pick a later evening time")
        if self.goals_min > self.goals_max:
            raise ValueError("the fewest goals can't be more than the most: pick a smaller fewest or a larger most")
        return self


class MeetingSettings(ConfigModel):
    prep_hours_before: int = Field(
        24,
        ge=1,
        le=168,
        description="How many hours before a calendar entry with other people on it its prep shows as a line on "
        "Today. It says who is coming, what is open with each of them and when you were last in touch. The line "
        "goes when the entry starts. A meeting you added yourself that repeats or has a part (you run it or attend "
        "it) is prepared from the start of the working day before it at the latest, each date on its own.",
    )
    prep_min_open: int = Field(
        0,
        ge=0,
        le=50,
        description="The fewest open things with the people coming that an entry needs before its prep gets a line "
        "on Today. Zero gives every entry with other people a line; its page always shows the prep.",
    )
    standup_days_ahead: int = Field(
        14,
        ge=1,
        le=90,
        description="How many days ahead the Schedule shows the dates of a repeating meeting you marked as only in "
        "your brief (a daily stand-up): they have no prep page, and listing them all the way out would crowd the "
        "calendar.",
    )
    capture_hours_after: int = Field(
        48,
        ge=1,
        le=336,
        description="How many hours after a calendar entry with other people ends the line asking what happened at it "
        "stays on Today. It goes at once when you write it down or say there is nothing to note.",
    )
    max_items: int = Field(
        6,
        ge=1,
        le=30,
        description="The most open things the prep shows for each person coming. The rest are counted.",
    )
    setup_lead_working_days: int = Field(
        2,
        ge=0,
        le=30,
        description="A meeting you set up (an open to-do that names one) counts on Today from this many working days "
        "before its day, not only in its week; on that day it says by when to set it up. Once its invitation is out it "
        "shows only on its day. A to-do with a lead time of its own uses that instead.",
    )
    setup_words: list[str] = Field(
        default_factory=lambda: ["meeting"],
        description="Words that mark an open to-do as a meeting you set up: one with any of them in its text and no "
        "lead time of its own gets the lead time above.",
    )
    invitation_days_ahead: int = Field(
        14,
        ge=0,
        le=365,
        description="An invitation you haven't answered gets a line on Today when its entry starts within this many "
        "days; the line opens the entry, where you accept, say maybe, decline or propose a time. Zero turns the line "
        "off.",
    )
    changes_days: int = Field(
        7,
        ge=1,
        le=90,
        description="How many days back an invitation's page looks for what changed in it: a new time, place, title or "
        "organizer, a call-off, and who was added, left out or answered.",
    )
    capture_alone: bool = Field(
        False,
        description="Whether the line asking what happened also shows for a calendar entry nobody else is on. Off, "
        "only entries with other people on them ask; every ended entry's page still lets you write down what "
        "happened.",
    )


class PeopleSettings(ConfigModel):
    quiet_promise_days: int = Field(
        7,
        ge=0,
        le=365,
        description="A promise to someone, or from someone, with no news for this many days gets a line on Today: "
        "follow up with them. The days count from when it was made or from its latest news, and a promise already "
        "on another line, paused or waiting for your yes is left out. Zero turns the line off.",
    )
    max_facts: int = Field(
        5,
        ge=1,
        le=30,
        description="The most facts a person's page shows under what matters to them, and under their dates.",
    )
    snooze_days: list[int] = Field(
        default_factory=lambda: [1, 3, 7, 14],
        description="The days a line about a promise gone quiet can be snoozed for, offered as a list to pick from. "
        "Each is that many days from today, and the line comes back on that day.",
    )
    date_words: list[str] = Field(
        default_factory=lambda: ["birthday", "anniversary"],
        description="Words that mark a fact about a person as a date that comes round every year. A fact about a "
        "person that has one of these words and a month and day shows under their dates, with the next day it falls "
        "on.",
    )


class CapacitySettings(ConfigModel):
    buffer_minutes: int = Field(
        0,
        ge=0,
        le=120,
        description="Minutes of free time kept clear before and after each meeting when the day's free time is added "
        "up, so a gap too short to start anything in isn't counted. Zero counts every gap.",
    )
    tentative_is_free: bool = Field(
        False,
        description="Whether a meeting you haven't accepted counts as free time. Off, it takes its time from the day.",
    )


class ClashSettings(ConfigModel):
    days_ahead: int = Field(
        7,
        ge=0,
        le=60,
        description="How many days after today the app looks for meetings that overlap, or that leave too little time "
        "to get from one place to the next. Zero looks only at today.",
    )
    travel_minutes: int = Field(
        30,
        ge=0,
        le=240,
        description="The least minutes between two meetings in different places before the second is at risk. An "
        "online meeting needs none, and zero turns the check off. Meetings that overlap are always at risk.",
    )
    same_words_percent: int = Field(
        60,
        ge=1,
        le=100,
        description="How much of the longer title two entries at the same moment must share in words before the app "
        "asks whether they are the same appointment (an entry made from a mail and a calendar event). A title that "
        "holds the other's always counts. Until you answer, the pair is never counted as a clash.",
    )


class ImportanceSettings(ConfigModel):
    escalate: float = Field(
        0.8,
        ge=0,
        le=1,
        description="How much it matters to be told that someone still hasn't answered after your follow-ups, from "
        "0 to 1. The most important suggestions come first and keep their place when there are too many.",
    )
    unfiled: float = Field(
        0.4, ge=0, le=1, description="How much it matters to be told what the assistant filed under no project."
    )
    stale: float = Field(
        0.4, ge=0, le=1, description="How much it matters to be told of to-dos nothing has touched for a while."
    )
    area: float = Field(
        0.3,
        ge=0,
        le=1,
        description="How much it matters to be offered an area of your life for items that keep coming up.",
    )
    pattern: float = Field(
        0.5,
        ge=0,
        le=1,
        description="How much it matters to be offered a choice about something you keep putting off, such as a to-do "
        "you have moved again and again or replies you owe the same person.",
    )


class PatternSettings(ConfigModel):
    moved_times: int = Field(
        3,
        ge=0,
        le=50,
        description="A to-do of yours whose day has been moved this many times gets one suggestion with choices: drop "
        "it, make it weekly or leave it. Zero turns the suggestion off.",
    )
    redated_times: int = Field(
        3,
        ge=0,
        le=50,
        description="A promise you made whose day has been moved this many times gets one suggestion with choices: "
        "drop it, pause it or leave it. Zero turns the suggestion off.",
    )
    owed_replies: int = Field(
        2,
        ge=0,
        le=50,
        description="When you owe the same person this many replies, you get one suggestion with choices: say none is "
        "needed or leave it. Zero turns the suggestion off.",
    )
    snooze_days: int = Field(
        7,
        ge=1,
        le=365,
        description="How many days a to-do nothing has touched stays out of Today after you choose to snooze it.",
    )


class ConversationSettings(ConfigModel):
    recent_turns: int = Field(
        4,
        ge=0,
        le=20,
        description="How many of the latest exchanges in a conversation on a to-do, question, person, project or "
        "meeting are sent to the assistant word for word. Older ones are sent as one short line each.",
    )
    older_turn_chars: int = Field(
        120,
        ge=20,
        le=1000,
        description="How many characters of an older question in a conversation are sent as its short line.",
    )
    record_chars: int = Field(
        3000,
        ge=200,
        le=20000,
        description="The most characters of what is written on the record a conversation is about that are sent with "
        "each message.",
    )
    history_results: int = Field(
        5,
        ge=0,
        le=20,
        description="How many older things the workspace already holds (facts, past messages and notes, records and "
        "what the assistant has learned) that match what you say in a conversation on a record are found for each "
        "message and sent as evidence, only at the privacy level the accounts that answer may see. Zero sends none.",
    )
    pointed_parts: int = Field(
        3,
        ge=0,
        le=20,
        description="How many saved links or files a hand-in or a question may point at that are read for it (each one "
        "cut at the same length as the record a conversation is about). Any more are named as not read. Zero reads "
        "none; every one is then named as not read.",
    )


class AttentionSettings(ConfigModel):
    quiet: bool = Field(
        True,
        description="Whether suggestions wait for the morning brief while quiet hours last (set under Reminders). "
        "Off, they show at any hour. What needs you today, such as a late to-do or a clash, is never held back.",
    )
    daily_cap: int = Field(
        5,
        ge=0,
        le=50,
        description="The most suggestions Today shows in a day, counting any you put off. The rest wait for the "
        "morning brief, most important first. Zero keeps every suggestion for the brief.",
    )
    threshold: float = Field(
        0.0,
        ge=0,
        le=1,
        description="Suggestions that matter less than this, from 0 to 1, are not shown on Today or in the brief. "
        "Zero shows them all.",
    )
    importance: ImportanceSettings = Field(
        default_factory=ImportanceSettings,
        description="How much each kind of suggestion matters, from 0 to 1, which decides what is shown first and what "
        "waits when there are more than the day's cap.",
    )
    quiet_after_dismissals: int = Field(
        3,
        ge=0,
        le=50,
        description="How many times you can put off the same kind of suggestion (Not now, or Leave it) before Today "
        "asks whether to quiet that kind into the morning brief. Nothing is quieted until you say yes. Putting a "
        "suggestion off and then taking it back doesn't count. Zero never asks.",
    )
    stop_after_dismissals: int = Field(
        0,
        ge=0,
        le=100,
        description="How many times you can put off the same kind of suggestion before Today asks whether to stop "
        "offering that kind at all, on Today and in the brief. Nothing is stopped until you say yes. Zero never asks.",
    )
    question_again_days: int = Field(
        2,
        ge=1,
        le=30,
        description="After Not now on a question, how many days it stays off Today before it comes back. Nothing it "
        "asks about changes meanwhile.",
    )
    answer_waits_days: int = Field(
        4,
        ge=1,
        le=60,
        description="When you answer a question with what has to happen first (the parcel hasn't come yet), how many "
        "days it waits before it is asked again. News of that thing brings it back sooner.",
    )
    learn_days: int = Field(
        30,
        ge=1,
        le=365,
        description="How many days back the assistant counts the times you put off a kind of suggestion. Older "
        "dismissals are forgotten.",
    )
    keep_showing_days: int = Field(
        14,
        ge=1,
        le=365,
        description="How many days Today waits before asking again about quieting or stopping a kind of suggestion, "
        "after you chose to keep showing it.",
    )
    quieted_kinds: list[str] = Field(
        default_factory=list,
        description="The kinds of suggestion you chose to keep for the morning brief instead of Today. Saying yes to "
        "the question on Today adds one; take one out to see that kind on Today again.",
        json_schema_extra={"choices": "attention_kinds"},
    )
    stopped_kinds: list[str] = Field(
        default_factory=list,
        description="The kinds of suggestion you chose not to be offered at all, on Today or in the brief. Saying yes "
        "to the question on Today adds one; take one out to be offered that kind again.",
        json_schema_extra={"choices": "attention_kinds"},
    )

    @model_validator(mode="after")
    def _stopping_comes_after_quieting(self) -> AttentionSettings:
        if (
            self.quiet_after_dismissals
            and self.stop_after_dismissals
            and self.stop_after_dismissals <= self.quiet_after_dismissals
        ):
            raise ValueError("stopping a kind of suggestion must take more dismissals than quieting it")
        known = set(ImportanceSettings.model_fields)
        for name in (*self.quieted_kinds, *self.stopped_kinds):
            if name not in known:
                raise ValueError(f"{name!r} is not a kind of suggestion")
        return self


class LeadDaysSettings(ConfigModel):
    deadline: int = Field(
        3, ge=0, le=365, description="How many days before a deadline the reminder offered for it falls."
    )
    renewal: int = Field(
        14, ge=0, le=365, description="How many days before a renewal the reminder offered for it falls."
    )
    expiry: int = Field(
        14, ge=0, le=365, description="How many days before something expires the reminder offered for it falls."
    )
    warranty: int = Field(
        30, ge=0, le=365, description="How many days before a warranty ends the reminder offered for it falls."
    )
    bill: int = Field(
        3,
        ge=0,
        le=365,
        description="How many days before a bill is due the reminder offered for it falls. Bills are reminders only: "
        "the app keeps no amount, balance or bank connection.",
    )


class DatesSettings(ConfigModel):
    bookings_to_calendar: bool = Field(
        True,
        description="Whether a booking confirmation (a flight, a stay, a table, a rental car, a train, an event) that "
        "carries its details as structured data becomes an entry in the app's own calendar, with the confirmation's "
        "words as its evidence. Nothing is sent to any calendar service.",
    )
    find_by_rules: bool = Field(
        True,
        description="Whether every input is also read for a deadline, renewal or expiry written with a full date in a "
        "sentence with words such as due, renews or expires, when the assistant's own reading missed it. What is found "
        "waits for your yes; nothing is added until you say so, because the words are not yours.",
    )
    find_most: int = Field(
        5,
        ge=1,
        le=50,
        description="The most dates the rules offer from one message, note or file. The assistant's own reading is not "
        "counted.",
    )
    suggest_reminders: bool = Field(
        True,
        description="A deadline, renewal or bill named in a message, note or file gets a reminder offered with it, "
        "waiting for your yes.",
    )
    lead_days: LeadDaysSettings = Field(
        default_factory=LeadDaysSettings,
        description="How long before each kind of day the offered reminder falls. It falls on the morning your "
        "working hours start (set under Reminders); one that would already be past is not offered.",
    )
    days_off_weeks: int = Field(
        6,
        ge=0,
        le=52,
        description="How many weeks ahead the assistant is told the days off (holidays, closures, time away) of the "
        "people a message, note or file names, so a to-do is given the working day that fits whoever does it. Zero "
        "tells it none.",
    )
    undated_line_days: int = Field(
        7,
        ge=0,
        le=365,
        description="For how many days after a to-do was added with no date Today asks you to date it. Older ones are "
        "left to the reminder about to-dos nobody has touched. Zero never asks.",
    )


class FreshnessDaysSettings(ConfigModel):
    deadline: int = Field(
        30,
        ge=0,
        le=3650,
        description="How many days old a fact about a deadline may be when a draft for someone else states it as "
        "current. An older one is held for you to check. Zero never holds.",
    )
    renewal: int = Field(
        60,
        ge=0,
        le=3650,
        description="How many days old a fact about a renewal may be when a draft for someone else states it. Zero "
        "never holds.",
    )
    expiry: int = Field(
        60,
        ge=0,
        le=3650,
        description="How many days old a fact about when something expires may be when a draft for someone else "
        "states it. Zero never holds.",
    )
    warranty: int = Field(
        180,
        ge=0,
        le=3650,
        description="How many days old a fact about a warranty may be when a draft for someone else states it. Zero "
        "never holds.",
    )
    bill: int = Field(
        30,
        ge=0,
        le=3650,
        description="How many days old a fact about a bill may be when a draft for someone else states it. Zero never "
        "holds.",
    )
    other: int = Field(
        90,
        ge=0,
        le=3650,
        description="How many days old any other fact may be when a draft for someone else states it. Zero never "
        "holds.",
    )


class FactsSettings(ConfigModel):
    freshness_days: FreshnessDaysSettings = Field(
        default_factory=FreshnessDaysSettings,
        description="How old a fact may be, by kind, before a draft for someone else that states it is held with a "
        "line asking you to check it. The age counts from the day the fact was true as of.",
    )


class AreasSettings(ConfigModel):
    propose_after: int = Field(
        4,
        ge=0,
        le=50,
        description="How many items filed under your personal project must share a word before the assistant offers "
        "an area of your life for them (health, home, money). Nothing is moved until you say yes. Zero never offers "
        "one.",
    )
    declined_share: float = Field(
        0.5,
        ge=0,
        le=1,
        description="After you turn an area down for good, how much of a later suggestion must come from the same "
        "senders or conversations as the one you turned down (0.5 is half of it) for it not to be made. Zero turns "
        "this off, so only the exact items and name are remembered.",
    )


class CaptureSettings(ConfigModel):
    audio_kbps: int = Field(
        64,
        ge=8,
        le=1024,
        description="How many thousand bits a second a voice note is assumed to take, to estimate its length, and "
        "so what turning it into text costs, from the size of the file before anything is sent.",
    )
    max_audio_mb: float = Field(
        25,
        gt=0,
        le=500,
        description="The largest voice note, in megabytes, that is handed in; a larger file is named as too large "
        "and not read.",
    )


class StewardFile(FileModel):
    default_stance: Literal["manage", "alongside", "report_to", "watch"] = Field(
        "alongside",
        description="Who a person is to you until you say otherwise: manage (you manage them), alongside (you work "
        "alongside them), report_to (you report to them) or watch (you only watch). It decides what the assistant "
        "may draft or ask them.",
    )
    tracks: list[Literal["dates", "decisions", "design"]] = Field(
        default_factory=lambda: ["dates", "decisions"],
        description="What you track for the work: delivery dates, decisions, and design quality. The assistant drafts "
        "no question about something you don't track, whoever it is for.",
    )
    second_move_days: int = Field(
        14,
        ge=0,
        le=365,
        description="A change that only moves a date isn't shown in a record's history. A second move of the same date "
        'within this many days of the one before is shown in your own history, as "moved again" with how many times '
        "and since when; it is never in anything drafted for someone else. Zero shows no second moves.",
    )
    background_stuck_after_minutes: int = Field(
        10,
        ge=2,
        le=1440,
        description="A part of the app's background work that has not checked in for this many minutes is shown as "
        "stuck, on the assistant's status and on Today. One AI task can run several minutes, so keep this longer "
        "than the longest you expect. The app never restarts itself; you choose Restart now.",
    )
    background_failing_after: int = Field(
        5,
        ge=2,
        le=1000,
        description="How many times in a row one step of the background work may fail before Today says it keeps "
        "failing and offers to report it. The log keeps the error's full detail the first time and "
        "every this-many times after, so a step that fails on every pass doesn't fill it.",
    )
    fetch_deadline_minutes: int = Field(
        5,
        ge=1,
        le=240,
        description="How long one fetch or import step may run before it is reported as over its time. This is a "
        "deadline on the work itself; whether a part is stuck is the check-in limit above.",
    )
    ai_step_deadline_minutes: int = Field(
        10,
        ge=1,
        le=240,
        description="How long one AI step may run before it is reported as over its time. A deadline on the work, "
        "apart from the check-in limit.",
    )
    job_deadline_minutes: int = Field(
        30,
        ge=1,
        le=1440,
        description="How long one whole pass of background work may run before it is noted as long. A long pass that "
        "keeps moving from step to step is not stuck and is never shown as stuck; only a step that stops moving is "
        "(the check-in limit above).",
    )
    requests_turn_seconds: int = Field(
        60,
        ge=5,
        le=3600,
        description="The assistant works through queued requests in turns of about this many seconds, judged between "
        "requests and never inside one; the next turn starts at once. Between turns it takes a restart you asked for. "
        "The order of work and what is queued are the same either way.",
    )
    screen_wait_seconds: int = Field(
        5,
        ge=0,
        le=60,
        description="While a screen is being answered, the assistant's background work waits before its next step, for "
        "at most this many seconds, so the screen comes back quickly while the assistant works through a backlog. "
        "Nothing is skipped and the wait always ends; 0 turns it off.",
    )
    screen_quiet_seconds: float = Field(
        2,
        ge=0,
        le=30,
        description="After a screen has been answered, the assistant's background work keeps waiting this many seconds "
        "before its next step, so a screen that reads several things one after another is not slowed by work in the "
        "gaps. Work you asked for yourself, a note or a question, doesn't wait for it. The wait is still bounded by "
        "the longest wait above and nothing is skipped; 0 waits only while a "
        "screen is being answered.",
    )
    packet_helpers: int = Field(
        1,
        ge=0,
        le=8,
        description="How many separate processes build what the assistant is shown, so the screens stay quick while it "
        "works; 0 builds them inside the app.",
    )
    packet_helper_timeout_seconds: int = Field(
        120,
        ge=10,
        le=600,
        description="The most seconds one of those processes may take to build what the assistant is shown. After "
        "that it is stopped and the app builds it itself, within the same time; work that runs over that too waits "
        "for you with the reason, so nothing else waits behind it.",
    )
    restart_wait_seconds: int = Field(
        20,
        ge=1,
        le=600,
        description="After you choose Restart now, work in progress is asked to stop and given this many seconds to "
        "finish; then the app restarts anyway, so a restart never fails because something is stuck. Requests that "
        "were running are put back in the queue when the app starts.",
    )
    pack_call_limit_seconds: int = Field(
        20,
        ge=1,
        le=600,
        description="The most seconds an add-on's event handler, validator, Today lines, or project-ending or drop "
        "hook may take for one call. A call still running then is given up on and counts as a failure of that add-on, "
        "as if it had crashed: it is noted on the add-on, and a validator or the third failure in a row turns the "
        "add-on off.",
        json_schema_extra={"internal": True},
    )
    reminders: RemindersSettings = Field(
        default_factory=RemindersSettings, description="When a reminder on a dated thing reaches the person."
    )
    hold_outside_hours: bool = Field(
        True,
        description="What the assistant adds on its own waits for your working hours, then arrives together.",
    )
    reply_thread_days: int = Field(
        14,
        ge=0,
        le=365,
        description="Two messages with the same subject and a person in common count as one conversation when they "
        "are no more than this many days apart and carry no thread headers. It decides whether a message you sent "
        "answers a reply you owe.",
    )
    sent_match: SentMatchSettings = Field(
        default_factory=SentMatchSettings,
        description="How a message you sent is matched to the one you copied from the app, and when you are asked "
        "whether a copied message went out.",
    )
    brief: BriefSettings = Field(
        default_factory=BriefSettings,
        description="When the morning brief, the evening wrap-up and the Monday briefing show on Today, and how much "
        "each shows.",
    )
    week_ahead: WeekAheadSettings = Field(
        default_factory=WeekAheadSettings,
        description="The assistant's reading of the coming week, at the top of the Schedule and in the Monday "
        "briefing.",
    )
    meetings: MeetingSettings = Field(
        default_factory=MeetingSettings,
        description="When the prep for a calendar entry with other people, and the question of what happened at it, "
        "show on Today.",
    )
    people: PeopleSettings = Field(
        default_factory=PeopleSettings,
        description="What a person's page remembers about them, and when a promise that has gone quiet gets a line "
        "on Today.",
    )
    capacity: CapacitySettings = Field(
        default_factory=CapacitySettings,
        description="How the free time left in your day is added up, for the check that your to-dos fit it. The "
        "working hours are the ones under Reminders.",
    )
    clashes: ClashSettings = Field(
        default_factory=ClashSettings,
        description="Which meetings are at risk of clashing: how far ahead the app looks and how much travel time "
        "two meetings in different places need.",
    )
    attention: AttentionSettings = Field(
        default_factory=AttentionSettings,
        description="How much the app interrupts you with suggestions: quiet hours, the most in a day, and how "
        "important one must be to show.",
    )
    dates: DatesSettings = Field(
        default_factory=DatesSettings,
        description="What happens to the days that documents and bookings state: calendar entries from bookings, and "
        "the reminders offered for deadlines, renewals, expiries, warranties and bills.",
    )
    facts: FactsSettings = Field(
        default_factory=FactsSettings,
        description="How old a fact may be before a draft for someone else that states it is held for a check.",
    )
    areas: AreasSettings = Field(
        default_factory=AreasSettings,
        description="When the assistant offers an area of your life for items filed under your personal project.",
    )
    capture: CaptureSettings = Field(
        default_factory=CaptureSettings,
        description="How voice notes dropped in a capture folder or handed in are sized before they are turned into "
        "text.",
    )
    conversation: ConversationSettings = Field(
        default_factory=ConversationSettings,
        description="How much of a conversation on a record, and of the record itself, is sent with each message.",
    )
    patterns: PatternSettings = Field(
        default_factory=PatternSettings,
        description="When the app offers you a choice about something you keep putting off, and how long a snoozed "
        "to-do stays away.",
    )


# ---- config/updates.yaml ---------------------------------------------------------------------------------------------


class UpdatesFile(FileModel):
    check: bool = Field(
        True,
        description="Once a day, look for a newer version of the app and offer it on Today. The request carries "
        "nothing about you or what you do, and the versions are compared on this computer.",
    )
    include_prereleases: bool = Field(
        False,
        description="Be offered versions that aren't finished yet, to try what is new first. They may have faults, and "
        "you can't go back to the version before. Off, you are offered finished versions only.",
    )
    check_every_hours: int = Field(
        24,
        ge=1,
        le=720,
        description="How many hours apart the look at the release feed is made. The menu's Check for a new version "
        "looks at once, whatever this says.",
    )
    retry_minutes: int = Field(
        60,
        ge=1,
        le=1440,
        description="How many minutes after a look at the release feed found no network or failed the look is made "
        "again, instead of waiting the full check interval.",
    )
    feed_address: str = Field(
        "",
        description="Where to look for a newer version, when it isn't the address built into the app. An address that "
        "starts with https, or one on this computer. Leave it empty to use the built-in one.",
    )
    trusted_keys: list[str] = Field(
        default_factory=list,
        description="More public keys (base64 text) that may sign a release's list of files, beside the one built "
        "into the app. A new version is offered and installed only when its list is signed by one of them. Add one "
        "only for releases you build yourself.",
        json_schema_extra={"advanced": True},
    )
    takeover_wait_seconds: int = Field(
        20,
        ge=5,
        le=600,
        description="How many seconds a newly opened, newer copy of the app waits for an older copy still running to "
        "close before it tells you how to quit the older one yourself.",
    )
    close_wait_seconds: int = Field(
        180,
        ge=10,
        le=3600,
        description="How many seconds an update waits for the app to close before it gives up and changes nothing. A "
        "slow disk needs longer.",
    )
    install_wait_seconds: int = Field(
        1800,
        ge=60,
        le=14400,
        description="How many seconds the installer of an update has to finish before the old version is put back.",
    )
    answer_wait_seconds: int = Field(
        300,
        ge=30,
        le=3600,
        description="How many seconds the new version has to open after an update before the old version is put back. "
        "A slow disk needs longer.",
    )

    @field_validator("trusted_keys")
    @classmethod
    def _keys(cls, value: list[str]) -> list[str]:
        from engine.catalog_signature import is_public_key

        for key in value:
            if not is_public_key(key):
                raise ValueError("a release key is an Ed25519 public key written as base64 text")
        return value


FILES: dict[str, type[FileModel]] = {
    "workspace": WorkspaceFile,
    "server": ServerFile,
    "storage": StorageFile,
    "ai": AiFile,
    "dispatch": DispatchFile,
    "checks": ChecksFile,
    "language": LanguageFile,
    "ui": UiFile,
    "stages": StagesFile,
    "rules": RulesFile,
    "watch": WatchFile,
    "steward": StewardFile,
    "updates": UpdatesFile,
}

from engine.config import levels as _levels  # noqa: E402

_levels.apply(FILES)

#: The newest version each file format has reached.
CURRENT_VERSIONS: dict[str, int] = {name: 1 for name in FILES}
