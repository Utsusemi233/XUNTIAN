"""Read-only input paths through the existing project resolver, without rewriting refs."""
from functools import lru_cache
import importlib.util
from pathlib import Path

@lru_cache(maxsize=1)
def _project_resolver_module():
    workspace = next((parent for parent in Path(__file__).resolve().parents
                      if (parent / "tools/resolve_project_path.py").is_file()
                      and (parent / "AGENTS.md").is_file()), None)
    if workspace is None:
        raise FileNotFoundError("PROJECT_PATH_RESOLVER_NOT_AVAILABLE")
    path = workspace / "tools/resolve_project_path.py"
    spec = importlib.util.spec_from_file_location("_paperlab_existing_project_resolver", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, workspace / "private/path_maps/project-path-map.json"

@lru_cache(maxsize=2)
def _resolver_at_revision(mapping_path, modified_ns, size):
    module, _ = _project_resolver_module()
    return module.ProjectPathResolver(mapping_path)

def resolve_input_path(value, expected_sha256=None):
    _, mapping = _project_resolver_module()
    stat = mapping.stat()
    resolver = _resolver_at_revision(str(mapping), stat.st_mtime_ns, stat.st_size)
    result = resolver.resolve(str(value), expected_sha256)
    if not result.get("readable") or result.get("status") != "readable":
        raise FileNotFoundError("PROJECT_SOURCE_PATH_NOT_READABLE:" + str(result.get("status")))
    return Path(result["target"])

