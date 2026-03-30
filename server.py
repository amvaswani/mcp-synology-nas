"""
Synology NAS MCP Server
=======================
Exposes Synology DSM 7 APIs as MCP tools for Claude Code and Cowork.
Covers FileStation (browse, search, upload, download, manage files),
system monitoring (health, storage, utilization), and DownloadStation.

Uses the `synology-api` Python library for all API interactions.

Environment variables:
    SYNOLOGY_HOST       - NAS IP or hostname (e.g., 192.168.1.100)
    SYNOLOGY_PORT       - DSM port (default: 5001 for HTTPS, 5000 for HTTP)
    SYNOLOGY_USERNAME   - DSM login username
    SYNOLOGY_PASSWORD   - DSM login password
    SYNOLOGY_SECURE     - Use HTTPS (true/false, default: true)
    SYNOLOGY_CERT_VERIFY - Verify SSL cert (true/false, default: false)
    SYNOLOGY_OTP_CODE   - Optional 2FA OTP code
"""

import asyncio
import json
import os
import subprocess
from contextlib import asynccontextmanager
from enum import Enum
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

KEYCHAIN_SERVICE = "synology-mcp"


def _get_from_keychain(account: str, service: str = KEYCHAIN_SERVICE) -> str:
    """Retrieve a secret from macOS Keychain."""
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-a", account, "-s", service, "-w"],
            capture_output=True, text=True, check=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError:
        return ""


SYNOLOGY_HOST = os.environ.get("SYNOLOGY_HOST", "")
SYNOLOGY_PORT = os.environ.get("SYNOLOGY_PORT", "5001")
SYNOLOGY_USERNAME = os.environ.get("SYNOLOGY_USERNAME", "")
SYNOLOGY_PASSWORD = os.environ.get("SYNOLOGY_PASSWORD", "") or _get_from_keychain(SYNOLOGY_USERNAME)
SYNOLOGY_DEVICE_ID = os.environ.get("SYNOLOGY_DEVICE_ID", "") or _get_from_keychain(SYNOLOGY_USERNAME, f"{KEYCHAIN_SERVICE}-device-id")
SYNOLOGY_SECURE = os.environ.get("SYNOLOGY_SECURE", "true").lower() == "true"
SYNOLOGY_CERT_VERIFY = os.environ.get("SYNOLOGY_CERT_VERIFY", "false").lower() == "true"
SYNOLOGY_OTP_CODE = os.environ.get("SYNOLOGY_OTP_CODE", None)
DSM_VERSION = 7

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_config() -> dict:
    """Return connection config dict, validating required env vars."""
    if not SYNOLOGY_HOST or not SYNOLOGY_USERNAME or not SYNOLOGY_PASSWORD:
        raise ValueError(
            "Missing required environment variables. "
            "Set SYNOLOGY_HOST, SYNOLOGY_USERNAME, and SYNOLOGY_PASSWORD."
        )
    return dict(
        ip_address=SYNOLOGY_HOST,
        port=SYNOLOGY_PORT,
        username=SYNOLOGY_USERNAME,
        password=SYNOLOGY_PASSWORD,
        secure=SYNOLOGY_SECURE,
        cert_verify=SYNOLOGY_CERT_VERIFY,
        dsm_version=DSM_VERSION,
        debug=False,
        otp_code=SYNOLOGY_OTP_CODE,
        device_id=SYNOLOGY_DEVICE_ID or None,
        device_name="claude-mcp",
        interactive_output=False,
    )


def _format_result(data: Any) -> str:
    """Safely serialize API response to JSON string."""
    if isinstance(data, str):
        return data
    try:
        return json.dumps(data, indent=2, default=str)
    except (TypeError, ValueError):
        return str(data)


def _handle_error(e: Exception) -> str:
    """Consistent error formatting."""
    return json.dumps({"error": type(e).__name__, "message": str(e)})


def _create_filestation():
    from synology_api.filestation import FileStation

    cfg = _get_config()
    # FileStation expects interactive_output param
    return FileStation(**cfg)


def _create_sysinfo():
    from synology_api.core_sys_info import SysInfo

    cfg = _get_config()
    cfg.pop("interactive_output", None)
    return SysInfo(**cfg)


def _create_downloadstation():
    from synology_api.downloadstation import DownloadStation

    cfg = _get_config()
    cfg.pop("interactive_output", None)
    return DownloadStation(**cfg)


async def _run_sync(func, *args, **kwargs):
    """Run a synchronous synology-api call in a thread."""
    return await asyncio.to_thread(func, *args, **kwargs)


# ---------------------------------------------------------------------------
# Lifespan - validate connection on startup
# ---------------------------------------------------------------------------


@asynccontextmanager
async def app_lifespan(server):
    """Validate Synology connection on startup."""
    if not SYNOLOGY_HOST:
        print("[synology_mcp] WARNING: SYNOLOGY_HOST not set. Tools will fail until configured.")
        yield {}
        return

    try:
        fs = await asyncio.to_thread(_create_filestation)
        info = await asyncio.to_thread(fs.get_info)
        print(f"[synology_mcp] Connected to Synology NAS at {SYNOLOGY_HOST}:{SYNOLOGY_PORT}")
        print(f"[synology_mcp] FileStation info: {info}")
        await asyncio.to_thread(fs.logout)
    except Exception as e:
        print(f"[synology_mcp] WARNING: Connection test failed: {e}")
        print("[synology_mcp] Tools may fail. Check credentials and network access.")

    yield {}


# ---------------------------------------------------------------------------
# MCP Server
# ---------------------------------------------------------------------------

mcp = FastMCP("synology_mcp", lifespan=app_lifespan)

# ===========================================================================
# INPUT MODELS
# ===========================================================================


class SortDirection(str, Enum):
    ASC = "asc"
    DESC = "desc"


class FileSortBy(str, Enum):
    NAME = "name"
    SIZE = "size"
    USER = "user"
    GROUP = "group"
    MTIME = "mtime"
    ATIME = "atime"
    CTIME = "ctime"
    CRTIME = "crtime"
    POSIX = "posix"


class ListSharesInput(BaseModel):
    """Input for listing shared folders."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    offset: Optional[int] = Field(default=None, description="Number of shared folders to skip", ge=0)
    limit: Optional[int] = Field(default=None, description="Max shared folders to return (0 = all)", ge=0)
    sort_by: Optional[FileSortBy] = Field(default=None, description="Field to sort by")
    sort_direction: Optional[SortDirection] = Field(default=None, description="Sort direction")


class ListFilesInput(BaseModel):
    """Input for listing files in a folder."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    folder_path: str = Field(..., description="Folder path, e.g. '/shared_folder' or '/shared_folder/subfolder'", min_length=1)
    offset: Optional[int] = Field(default=None, description="Number of files to skip", ge=0)
    limit: Optional[int] = Field(default=None, description="Max files to return", ge=0)
    sort_by: Optional[FileSortBy] = Field(default=None, description="Field to sort by")
    sort_direction: Optional[SortDirection] = Field(default=None, description="Sort direction")
    pattern: Optional[str] = Field(default=None, description="Filename pattern filter (glob), e.g. '*.pdf'")
    filetype: Optional[str] = Field(default=None, description="Filter: 'file', 'dir', or 'all'")
    additional: Optional[str] = Field(
        default="real_path,size,owner,time,perm,type",
        description="Comma-separated additional info fields"
    )


class FileInfoInput(BaseModel):
    """Input for getting detailed file/folder info."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    path: str = Field(..., description="Full file or folder path, e.g. '/shared_folder/file.txt'", min_length=1)
    additional: Optional[str] = Field(
        default="real_path,size,owner,time,perm,type,mount_point_type",
        description="Comma-separated additional info fields"
    )


class SearchInput(BaseModel):
    """Input for searching files."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    folder_path: str = Field(..., description="Folder path to search within", min_length=1)
    pattern: str = Field(..., description="Search pattern (glob), e.g. '*.pdf' or 'report*'", min_length=1)
    extension: Optional[str] = Field(default=None, description="File extension filter, e.g. 'pdf'")
    filetype: Optional[str] = Field(default=None, description="Filter: 'file', 'dir', or 'all'")
    recursive: bool = Field(default=True, description="Search subdirectories recursively")


class CreateFolderInput(BaseModel):
    """Input for creating a new folder."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    folder_path: str = Field(..., description="Parent folder path, e.g. '/shared_folder'", min_length=1)
    name: str = Field(..., description="New folder name", min_length=1, max_length=255)
    force_parent: bool = Field(default=False, description="Create parent directories if they don't exist")


class RenameInput(BaseModel):
    """Input for renaming a file or folder."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    path: str = Field(..., description="Full path of file/folder to rename", min_length=1)
    name: str = Field(..., description="New name", min_length=1, max_length=255)


class DeleteInput(BaseModel):
    """Input for deleting files/folders."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    path: str = Field(..., description="Full path of file/folder to delete", min_length=1)
    recursive: bool = Field(default=True, description="Delete contents of folder recursively")


class CopyMoveInput(BaseModel):
    """Input for copying or moving files."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    path: str = Field(..., description="Source file/folder path", min_length=1)
    dest_folder_path: str = Field(..., description="Destination folder path", min_length=1)
    overwrite: bool = Field(default=False, description="Overwrite existing files")
    remove_src: bool = Field(default=False, description="If True, move instead of copy")


class UploadFileInput(BaseModel):
    """Input for uploading a file."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    dest_path: str = Field(..., description="Destination folder path on NAS, e.g. '/shared_folder/uploads'", min_length=1)
    local_file_path: str = Field(..., description="Local file path to upload", min_length=1)
    overwrite: bool = Field(default=False, description="Overwrite if file exists")


class SharingLinkInput(BaseModel):
    """Input for creating a sharing link."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    path: str = Field(..., description="File/folder path to share", min_length=1)
    password: Optional[str] = Field(default=None, description="Optional password for the link")
    date_expired: Optional[str] = Field(default=None, description="Expiry date in YYYY-MM-DD format")


class DownloadTaskInput(BaseModel):
    """Input for creating a download task."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    uri: str = Field(..., description="URL to download from (HTTP, FTP, magnet, etc.)", min_length=1)
    destination: Optional[str] = Field(default=None, description="Destination shared folder path")


class DownloadTaskActionInput(BaseModel):
    """Input for pausing/resuming/deleting a download task."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    task_id: str = Field(..., description="Task ID from task listing", min_length=1)


class FileTreeInput(BaseModel):
    """Input for generating a file tree."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    folder_path: str = Field(..., description="Root folder path for the tree", min_length=1)


# ===========================================================================
# FILE STATION TOOLS
# ===========================================================================


@mcp.tool(
    name="synology_list_shares",
    annotations={
        "title": "List Shared Folders",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_list_shares(params: ListSharesInput) -> str:
    """List all shared folders on the Synology NAS.

    Returns shared folder names, paths, and metadata. This is typically
    the starting point for browsing NAS files.

    Args:
        params: Optional offset, limit, and sort parameters.

    Returns:
        str: JSON with list of shared folders and their properties.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(fs.get_list_share)
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_list_files",
    annotations={
        "title": "List Files in Folder",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_list_files(params: ListFilesInput) -> str:
    """List files and subdirectories in a specific folder on the NAS.

    Supports pagination, sorting, and pattern filtering.

    Args:
        params: Folder path (required), plus optional offset, limit,
                sort, pattern, filetype, and additional info fields.

    Returns:
        str: JSON with file listing including names, sizes, dates, permissions.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(
                fs.get_file_list,
                folder_path=params.folder_path,
                offset=params.offset,
                limit=params.limit,
                sort_by=params.sort_by.value if params.sort_by else None,
                sort_direction=params.sort_direction.value if params.sort_direction else None,
                pattern=params.pattern,
                filetype=params.filetype,
                additional=params.additional,
            )
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_file_info",
    annotations={
        "title": "Get File/Folder Info",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_file_info(params: FileInfoInput) -> str:
    """Get detailed information about a specific file or folder.

    Returns size, owner, permissions, timestamps, and more.

    Args:
        params: File/folder path and optional additional info fields.

    Returns:
        str: JSON with detailed file metadata.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(
                fs.get_file_info,
                path=params.path,
                additional=params.additional,
            )
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_search_files",
    annotations={
        "title": "Search Files",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
async def synology_search_files(params: SearchInput) -> str:
    """Search for files on the NAS by pattern, extension, or type.

    Starts a search task, waits briefly, then returns results.
    For large file systems, results may be partial.

    Args:
        params: Folder path to search, pattern (glob), optional extension
                and filetype filters.

    Returns:
        str: JSON with matching files and their paths.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            # Start search
            search_result = await _run_sync(
                fs.search_start,
                folder_path=params.folder_path,
                pattern=params.pattern,
                extension=params.extension,
                filetype=params.filetype,
                recursive=params.recursive,
            )

            if not search_result or not search_result.get("success"):
                return _format_result(search_result or {"error": "Search failed to start"})

            taskid = search_result.get("data", {}).get("taskid")
            if not taskid:
                return _format_result({"error": "No task ID returned from search"})

            # Poll for results (max ~10 seconds)
            import time
            for _ in range(10):
                await asyncio.sleep(1)
                results = await _run_sync(fs.get_search_list, taskid=taskid)
                if results and results.get("data", {}).get("finished"):
                    break

            # Stop search task
            await _run_sync(fs.stop_search_task, taskid=taskid)

            return _format_result(results)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_create_folder",
    annotations={
        "title": "Create Folder",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_create_folder(params: CreateFolderInput) -> str:
    """Create a new folder on the NAS.

    Args:
        params: Parent folder path, new folder name, and whether to
                create parent directories automatically.

    Returns:
        str: JSON confirmation with created folder details.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(
                fs.create_folder,
                folder_path=params.folder_path,
                name=params.name,
                force_parent=params.force_parent,
            )
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_rename",
    annotations={
        "title": "Rename File/Folder",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_rename(params: RenameInput) -> str:
    """Rename a file or folder on the NAS.

    Args:
        params: Current path and new name.

    Returns:
        str: JSON confirmation with renamed item details.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(
                fs.rename_folder,
                path=params.path,
                name=params.name,
            )
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_delete",
    annotations={
        "title": "Delete File/Folder",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
async def synology_delete(params: DeleteInput) -> str:
    """Delete a file or folder from the NAS.

    WARNING: This is a destructive operation. Deleted items may not be recoverable
    unless the Recycle Bin is enabled on the shared folder.

    Args:
        params: Path to delete, and whether to delete recursively.

    Returns:
        str: JSON confirmation of deletion task.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(
                fs.start_delete_task,
                path=params.path,
                recursive=params.recursive,
            )
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_copy_move",
    annotations={
        "title": "Copy or Move Files",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
async def synology_copy_move(params: CopyMoveInput) -> str:
    """Copy or move a file/folder to another location on the NAS.

    Set remove_src=True to move instead of copy.

    Args:
        params: Source path, destination folder, overwrite flag, and
                whether to remove source (move vs copy).

    Returns:
        str: JSON with copy/move task ID and status.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(
                fs.start_copy_move,
                path=params.path,
                dest_folder_path=params.dest_folder_path,
                overwrite=params.overwrite,
                remove_src=params.remove_src,
            )
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_upload_file",
    annotations={
        "title": "Upload File to NAS",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
async def synology_upload_file(params: UploadFileInput) -> str:
    """Upload a local file to the NAS.

    The local_file_path should be accessible from where this MCP server runs.

    Args:
        params: Destination path on NAS, local file path, overwrite flag.

    Returns:
        str: JSON confirmation of upload.
    """
    try:
        if not os.path.exists(params.local_file_path):
            return json.dumps({"error": f"Local file not found: {params.local_file_path}"})

        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(
                fs.upload_file,
                dest_path=params.dest_path,
                file_path=params.local_file_path,
                overwrite=params.overwrite,
            )
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_create_sharing_link",
    annotations={
        "title": "Create Sharing Link",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def synology_create_sharing_link(params: SharingLinkInput) -> str:
    """Create a shareable link for a file or folder.

    Optionally protect with a password and set an expiry date.

    Args:
        params: File/folder path, optional password and expiry date.

    Returns:
        str: JSON with the sharing link URL.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(
                fs.create_sharing_link,
                path=params.path,
                password=params.password or "",
                date_expired=params.date_expired or "0",
            )
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_file_tree",
    annotations={
        "title": "Generate File Tree",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_file_tree(params: FileTreeInput) -> str:
    """Generate a hierarchical file tree for a folder.

    Useful for getting an overview of a folder's structure.

    Args:
        params: Root folder path.

    Returns:
        str: JSON tree structure of files and folders.
    """
    try:
        fs = await _run_sync(_create_filestation)
        try:
            result = await _run_sync(
                fs.generate_file_tree,
                folder_path=params.folder_path,
            )
            return _format_result(result)
        finally:
            await _run_sync(fs.logout)
    except Exception as e:
        return _handle_error(e)


# ===========================================================================
# SYSTEM MONITORING TOOLS
# ===========================================================================


@mcp.tool(
    name="synology_system_info",
    annotations={
        "title": "Get System Info",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_system_info() -> str:
    """Get DSM system information including model, version, uptime, and more.

    Returns:
        str: JSON with system info (model, RAM, DSM version, serial, etc.)
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.get_system_info)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_dsm_info",
    annotations={
        "title": "Get DSM Info",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_dsm_info() -> str:
    """Get DSM version and build information.

    Returns:
        str: JSON with DSM version, build number, update info.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.dsm_info)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_system_health",
    annotations={
        "title": "Get System Health",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_system_health() -> str:
    """Get overall system health status.

    Returns:
        str: JSON with system health indicators.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.get_system_health)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_storage_info",
    annotations={
        "title": "Get Storage Info",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_storage_info() -> str:
    """Get storage pool and volume information.

    Shows disk/volume usage, RAID status, and capacity.

    Returns:
        str: JSON with storage details.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.storage)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_volume_info",
    annotations={
        "title": "Get Volume Info",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_volume_info() -> str:
    """Get volume usage and status details.

    Returns:
        str: JSON with volume sizes, used/free space, filesystem info.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.get_volume_info)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_disk_list",
    annotations={
        "title": "List Disks",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_disk_list() -> str:
    """List all installed disks and their status.

    Shows disk model, size, temperature, health status (SMART).

    Returns:
        str: JSON with disk inventory and health data.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.disk_list)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_utilization",
    annotations={
        "title": "Get System Utilization",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_utilization() -> str:
    """Get current CPU, memory, disk, and network utilization.

    Useful for monitoring NAS performance in real-time.

    Returns:
        str: JSON with CPU %, memory %, disk I/O, network throughput.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.get_all_system_utilization)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_cpu_temp",
    annotations={
        "title": "Get CPU Temperature",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_cpu_temp() -> str:
    """Get current CPU temperature.

    Returns:
        str: JSON with CPU temperature reading.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.get_cpu_temp)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_network_info",
    annotations={
        "title": "Get Network Info",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_network_info() -> str:
    """Get network interface information.

    Shows IP addresses, MAC addresses, and link status.

    Returns:
        str: JSON with network interface details.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.get_network_info)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_installed_packages",
    annotations={
        "title": "List Installed Packages",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_installed_packages() -> str:
    """List all installed packages on the NAS.

    Returns:
        str: JSON with package names, versions, and status.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.installed_package_list)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_active_connections",
    annotations={
        "title": "List Active Connections",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_active_connections() -> str:
    """List currently active connections to the NAS.

    Shows connected users, IP addresses, and connection types.

    Returns:
        str: JSON with active connection details.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.current_connection)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_recent_logs",
    annotations={
        "title": "Get Recent Logs",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_recent_logs() -> str:
    """Get recent system log entries.

    Returns:
        str: JSON with recent log messages.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.latest_logs)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_shared_folders",
    annotations={
        "title": "Get Shared Folder Details",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_shared_folders() -> str:
    """Get detailed shared folder configuration via Core API.

    Returns permissions, encryption status, recycle bin settings, etc.

    Returns:
        str: JSON with detailed shared folder configuration.
    """
    try:
        si = await _run_sync(_create_sysinfo)
        try:
            result = await _run_sync(si.shared_folders_info)
            return _format_result(result)
        finally:
            await _run_sync(si.logout)
    except Exception as e:
        return _handle_error(e)


# ===========================================================================
# DOWNLOAD STATION TOOLS
# ===========================================================================


@mcp.tool(
    name="synology_download_list",
    annotations={
        "title": "List Download Tasks",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_download_list() -> str:
    """List all download tasks in Download Station.

    Shows task status, progress, speed, and file details.

    Returns:
        str: JSON with download task listing.
    """
    try:
        ds = await _run_sync(_create_downloadstation)
        try:
            result = await _run_sync(ds.get_task_list)
            return _format_result(result)
        finally:
            await _run_sync(ds.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_download_info",
    annotations={
        "title": "Download Station Info",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_download_info() -> str:
    """Get Download Station configuration and info.

    Returns:
        str: JSON with Download Station settings and version.
    """
    try:
        ds = await _run_sync(_create_downloadstation)
        try:
            result = await _run_sync(ds.get_info)
            return _format_result(result)
        finally:
            await _run_sync(ds.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_download_stats",
    annotations={
        "title": "Download Statistics",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_download_stats() -> str:
    """Get download/upload speed statistics.

    Returns:
        str: JSON with current and total transfer statistics.
    """
    try:
        ds = await _run_sync(_create_downloadstation)
        try:
            result = await _run_sync(ds.get_statistic_info)
            return _format_result(result)
        finally:
            await _run_sync(ds.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_download_create",
    annotations={
        "title": "Create Download Task",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def synology_download_create(params: DownloadTaskInput) -> str:
    """Create a new download task in Download Station.

    Supports HTTP, FTP, magnet links, and torrent URLs.

    Args:
        params: Download URI and optional destination folder.

    Returns:
        str: JSON confirmation of created task.
    """
    try:
        ds = await _run_sync(_create_downloadstation)
        try:
            result = await _run_sync(
                ds.create_task,
                uri=params.uri,
                destination=params.destination,
            )
            return _format_result(result)
        finally:
            await _run_sync(ds.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_download_pause",
    annotations={
        "title": "Pause Download Task",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_download_pause(params: DownloadTaskActionInput) -> str:
    """Pause an active download task.

    Args:
        params: Task ID to pause.

    Returns:
        str: JSON confirmation.
    """
    try:
        ds = await _run_sync(_create_downloadstation)
        try:
            result = await _run_sync(ds.pause_task, id=params.task_id)
            return _format_result(result)
        finally:
            await _run_sync(ds.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_download_resume",
    annotations={
        "title": "Resume Download Task",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def synology_download_resume(params: DownloadTaskActionInput) -> str:
    """Resume a paused download task.

    Args:
        params: Task ID to resume.

    Returns:
        str: JSON confirmation.
    """
    try:
        ds = await _run_sync(_create_downloadstation)
        try:
            result = await _run_sync(ds.resume_task, id=params.task_id)
            return _format_result(result)
        finally:
            await _run_sync(ds.logout)
    except Exception as e:
        return _handle_error(e)


@mcp.tool(
    name="synology_download_delete",
    annotations={
        "title": "Delete Download Task",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
async def synology_download_delete(params: DownloadTaskActionInput) -> str:
    """Delete a download task from Download Station.

    Args:
        params: Task ID to delete.

    Returns:
        str: JSON confirmation.
    """
    try:
        ds = await _run_sync(_create_downloadstation)
        try:
            result = await _run_sync(ds.delete_task, id=params.task_id)
            return _format_result(result)
        finally:
            await _run_sync(ds.logout)
    except Exception as e:
        return _handle_error(e)


# ===========================================================================
# ENTRY POINT
# ===========================================================================

if __name__ == "__main__":
    mcp.run()
