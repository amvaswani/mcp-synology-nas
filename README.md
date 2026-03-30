# Synology NAS MCP Server

MCP server that exposes your Synology NAS (DSM 7.x) to Claude Code and Cowork via the Model Context Protocol. Built with FastMCP and the `synology-api` Python library.

## Features

### File Operations (FileStation)
- List shared folders and browse directories
- Search files by name, pattern, or extension
- Create, rename, and delete files/folders
- Copy and move files between locations
- Upload files from local machine to NAS
- Generate file trees for folder overview
- Create shareable links (with optional password/expiry)

### System Monitoring
- DSM version and system info
- CPU temperature and utilization
- Memory, disk, and network utilization
- Storage pool/volume status and capacity
- Disk health (SMART status)
- Installed packages
- Active connections and recent logs

### Download Station
- List, create, pause, resume, delete download tasks
- Supports HTTP, FTP, magnet links, torrents
- Transfer statistics

## Prerequisites

- Python 3.10+
- Synology NAS running DSM 7.x
- A DSM user account with appropriate permissions

## Installation

```bash
# Clone or copy the server files
cd synology-mcp

# Install dependencies
pip install synology-api mcp[cli] httpx pydantic

# Copy and edit environment config
cp .env.example .env
# Edit .env with your NAS details
```

## Configuration for Claude Code

### Credential Setup (macOS Keychain)

This server reads your DSM password from **macOS Keychain** — no passwords in code or config files.

```bash
# Store your DSM password
security add-generic-password -a "your_username" -s "synology-mcp" -w "your_password"

# To update an existing password
security add-generic-password -a "your_username" -s "synology-mcp" -w "new_password" -U
```

### Claude Code MCP Config

Add to your Claude Code MCP config (project-level `.mcp.json` or `~/.claude.json`):

```json
{
  "mcpServers": {
    "synology": {
      "command": "python",
      "args": ["/path/to/synology-mcp/server.py"],
      "env": {
        "SYNOLOGY_HOST": "192.168.1.100",
        "SYNOLOGY_PORT": "5001",
        "SYNOLOGY_USERNAME": "your_username",
        "SYNOLOGY_SECURE": "true",
        "SYNOLOGY_CERT_VERIFY": "false"
      }
    }
  }
}
```

> **Note:** Do not pass `SYNOLOGY_PASSWORD` in the config. The server will automatically retrieve it from macOS Keychain using the username and service name `synology-mcp`.

## Configuration for Cowork

For Cowork, since it runs in the cloud, your NAS needs to be reachable from the internet. Options:

### Option A: Tailscale (Recommended)
1. Install Tailscale on your NAS (available in Package Center)
2. Install Tailscale on the machine running Cowork
3. Use the Tailscale IP as `SYNOLOGY_HOST`
4. This is the most secure option - no ports exposed to the public internet

### Option B: Synology QuickConnect
- QuickConnect uses Synology's relay servers
- Note: The Web API may not work over QuickConnect relay - direct connection is preferred

### Option C: Reverse Proxy / VPN
- Set up a VPN (e.g., WireGuard) on your router or NAS
- Or use Cloudflare Tunnel / ngrok for HTTPS access
- Use the external hostname as `SYNOLOGY_HOST`

## Network Access Decision Guide

| Use Case | Access Method | Security |
|----------|--------------|----------|
| Claude Code on same LAN | Local IP (192.168.x.x) | High |
| Claude Code remotely | Tailscale | High |
| Cowork | Tailscale or VPN | High |
| Quick testing | Reverse proxy + HTTPS | Medium |

## Available Tools

### File Operations
| Tool | Description |
|------|-------------|
| `synology_list_shares` | List all shared folders |
| `synology_list_files` | Browse files in a folder |
| `synology_file_info` | Get detailed file/folder metadata |
| `synology_search_files` | Search by pattern/extension |
| `synology_create_folder` | Create new folder |
| `synology_rename` | Rename file or folder |
| `synology_delete` | Delete file or folder (destructive) |
| `synology_copy_move` | Copy or move files |
| `synology_upload_file` | Upload local file to NAS |
| `synology_create_sharing_link` | Generate shareable link |
| `synology_file_tree` | Get folder hierarchy |

### System Monitoring
| Tool | Description |
|------|-------------|
| `synology_system_info` | Model, RAM, serial number |
| `synology_dsm_info` | DSM version and build |
| `synology_system_health` | Overall health status |
| `synology_storage_info` | Storage pools and RAID |
| `synology_volume_info` | Volume capacity and usage |
| `synology_disk_list` | Disk models, temps, SMART |
| `synology_utilization` | CPU, memory, disk, network usage |
| `synology_cpu_temp` | CPU temperature |
| `synology_network_info` | Network interfaces |
| `synology_installed_packages` | Installed packages |
| `synology_active_connections` | Connected users |
| `synology_recent_logs` | System log entries |
| `synology_shared_folders` | Shared folder config |

### Download Station
| Tool | Description |
|------|-------------|
| `synology_download_list` | List download tasks |
| `synology_download_info` | Download Station settings |
| `synology_download_stats` | Transfer statistics |
| `synology_download_create` | Create download task |
| `synology_download_pause` | Pause a task |
| `synology_download_resume` | Resume a task |
| `synology_download_delete` | Delete a task |

## Example Usage (in Claude Code)

```
> "Show me what's on my NAS"
  -> calls synology_list_shares

> "Find all PDF files in /documents"
  -> calls synology_search_files with pattern="*.pdf"

> "How much storage do I have left?"
  -> calls synology_volume_info

> "Is my NAS healthy?"
  -> calls synology_system_health, synology_disk_list, synology_cpu_temp

> "Create a folder called 'backups' in /shared"
  -> calls synology_create_folder
```

## Security Notes

- Store credentials in macOS Keychain, never in code or config files
- Use a dedicated NAS account with minimal required permissions
- Enable HTTPS (port 5001) rather than HTTP (5000)
- If exposing to the internet, use Tailscale or VPN - never expose DSM ports directly
- Consider enabling 2FA on the NAS account
- The self-signed SSL cert on most NAS devices means `SYNOLOGY_CERT_VERIFY=false` is typical

## Troubleshooting

**Connection refused**: Check that DSM web interface is accessible at `https://<host>:<port>`. Verify firewall rules on NAS allow the port.

**Authentication failed**: Verify username/password. If 2FA is enabled, provide `SYNOLOGY_OTP_CODE`. Check that the account isn't locked.

**Permission denied**: The DSM user needs FileStation and system info permissions. Check user group permissions in DSM Control Panel.

**SSL errors**: If using HTTPS with self-signed cert, ensure `SYNOLOGY_CERT_VERIFY=false`.

**Download Station not found**: Download Station package must be installed from Package Center.
