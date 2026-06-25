# Microsoft Fabric notebook source
# Notebook: 02_validate_onelake_workspace_access
# Purpose: Validate OneLake workspace read access before enabling backup jobs.

# %% [markdown]
# # Validate OneLake workspace access
#
# Reads the same backup configuration used by the main notebook and lists the
# top-level OneLake folders/items for each enabled workspace job.

# %%
configPath = "Files/config/onelake-backup-config.json"
jobIds = ""

# %%
import json
from urllib.parse import quote

try:
    from notebookutils import mssparkutils  # type: ignore
except Exception:
    try:
        import mssparkutils  # type: ignore
    except Exception:
        mssparkutils = None  # type: ignore

ONELAKE_DFS_ENDPOINT = "onelake.dfs.fabric.microsoft.com"

# %%
def normalize_path(value):
    if not value:
        return ""
    return "/".join(part for part in str(value).replace("\\", "/").split("/") if part)


def join_uri(base, *parts):
    suffix = "/".join(normalize_path(part) for part in parts if normalize_path(part))
    return f"{base.rstrip('/')}/{suffix}" if suffix else base.rstrip("/")


def read_text(path):
    if mssparkutils is None:
        raise RuntimeError("Run this notebook in Microsoft Fabric Spark.")
    return mssparkutils.fs.head(path, 1024 * 1024 * 20)


def build_onelake_root(job):
    source = job.get("source", {})
    workspace_ref = str(source.get("workspaceReference") or source.get("workspace") or "").strip()
    if not workspace_ref:
        raise ValueError(f"Job {job.get('id')}: source.workspace or source.workspaceReference is required")
    return join_uri(f"abfss://{quote(workspace_ref, safe='')}@{ONELAKE_DFS_ENDPOINT}", source.get("path", ""))

# %%
config = json.loads(read_text(configPath))
selected = {item.strip() for item in jobIds.split(",") if item.strip()}

for job in config.get("jobs", []):
    if not job.get("enabled", True):
        continue
    if selected and job.get("id") not in selected:
        continue
    root = build_onelake_root(job)
    print(f"\nJob: {job['id']}")
    print(f"Workspace: {job.get('source', {}).get('workspace')}")
    print(f"Root: {root}")
    entries = mssparkutils.fs.ls(root)
    print(f"Top-level entries: {len(entries)}")
    for entry in entries[:100]:
        print(f" - {entry.name} | {entry.path}")
