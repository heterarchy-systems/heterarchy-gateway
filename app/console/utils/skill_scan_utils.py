"""Filesystem scanners and SKILL.md frontmatter parsers for Codex and Antigravity skills."""

from pathlib import Path

from app.console.schema.hub.console_hub_schema import ClientSkillItem
from app.console.utils.mcp_parser_utils import antigravity_plugins_root
from app.shared.ingredient_element.gateway.console_hub_enums import (
    ConsoleHubBudgetEnum,
    ConsoleMcpClientEnum,
)
from app.shared.utils.file_safety import read_bounded_utf8_text

_SKILL_MD_MAX_BYTES = 1_048_576


def codex_skills_root() -> Path:
    """Resolve the user's Codex skills directory.

    Args:
        None.
    Return:
        Path to ~/.codex/skills.
    """
    result = Path.home() / ".codex" / "skills"
    return result


def antigravity_skills_roots() -> list[Path]:
    """Resolve the user's Antigravity skill directories including installed plugins.

    Args:
        None.
    Return:
        Ordered list of Antigravity skill root paths.
    """
    home = Path.home()
    roots: list[Path] = [
        home / ".gemini" / "config" / "skills",
        home / ".gemini" / "antigravity" / "builtin" / "skills",
    ]
    plugins_root = antigravity_plugins_root()
    if plugins_root.is_dir():
        try:
            for plugin_dir in sorted(plugins_root.iterdir(), key=lambda p: p.name.lower()):
                if plugin_dir.is_dir() and not plugin_dir.is_symlink():
                    plugin_skills = plugin_dir / "skills"
                    if plugin_skills.is_dir():
                        roots.append(plugin_skills)
        except OSError:
            pass
    return roots


def parse_skill_frontmatter(*, skill_md_path: Path, fallback_id: str) -> tuple[str, str]:
    """Extract name and description from a SKILL.md YAML frontmatter block.

    Args:
        skill_md_path: Path to SKILL.md file.
        fallback_id: Directory name fallback.
    Return:
        Tuple of (name, description).
    """
    raw = read_bounded_utf8_text(
        path=skill_md_path,
        max_bytes=_SKILL_MD_MAX_BYTES,
        allow_symlinks=True,
        replace_errors=True,
    )
    if raw is None:
        return (fallback_id, "")
    name = fallback_id
    description = ""
    lines = raw.splitlines()
    scan_limit = int(ConsoleHubBudgetEnum.FRONTMATTER_SCAN_LINES)
    desc_limit = int(ConsoleHubBudgetEnum.DESCRIPTION_MAX_CHARS)
    if lines and lines[0].strip() == "---":
        for line in lines[1:scan_limit]:
            stripped = line.strip()
            if stripped == "---":
                break
            if stripped.startswith("name:"):
                val = stripped.removeprefix("name:").strip().strip('"').strip("'")
                if val:
                    name = val
            elif stripped.startswith("description:"):
                val = stripped.removeprefix("description:").strip().strip('"').strip("'")
                if val and val not in ("|", ">", "|-", ">-"):
                    description = val
    if not description:
        for line in lines:
            stripped = line.strip()
            if (
                stripped
                and not stripped.startswith("---")
                and not stripped.startswith("#")
                and not stripped.startswith("name:")
                and not stripped.startswith("description:")
            ):
                description = stripped[:desc_limit]
                break
    result = (name, description)
    return result


def scan_skills_in_dir(
    *,
    root: Path,
    client_name: str,
    allow_symlinks: bool,
) -> list[ClientSkillItem]:
    """Scan immediate skill subdirectories containing SKILL.md.

    Args:
        root: Directory containing skill subfolders.
        client_name: 'codex' or 'antigravity'.
        allow_symlinks: Whether symlinked skill directories are followed.
    Return:
        List of discovered ClientSkillItem objects.
    """
    if not root.is_dir():
        return []
    discovered: list[ClientSkillItem] = []
    try:
        children: list[Path] = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    for child in children:
        if child.name.startswith("."):
            continue
        if not allow_symlinks and child.is_symlink():
            continue
        if not child.is_dir():
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        name, desc = parse_skill_frontmatter(skill_md_path=skill_md, fallback_id=child.name)
        discovered.append(
            ClientSkillItem(
                id=child.name,
                name=name,
                client=client_name,
                description=desc or f"{name} skill",
                source_path=str(skill_md),
            )
        )
    return discovered


def read_codex_skills() -> list[ClientSkillItem]:
    """Discover all skills installed under ~/.codex/skills.

    Args:
        None.
    Return:
        List of Codex ClientSkillItem entries.
    """
    result = scan_skills_in_dir(
        root=codex_skills_root(),
        client_name=ConsoleMcpClientEnum.CODEX.value,
        allow_symlinks=True,
    )
    return result


def read_antigravity_skills() -> list[ClientSkillItem]:
    """Discover all skills installed in Antigravity config, builtin, and plugin directories.

    Args:
        None.
    Return:
        List of Antigravity ClientSkillItem entries deduplicated by skill ID.
    """
    by_id: dict[str, ClientSkillItem] = {}
    for root in antigravity_skills_roots():
        for item in scan_skills_in_dir(
            root=root,
            client_name=ConsoleMcpClientEnum.ANTIGRAVITY.value,
            allow_symlinks=True,
        ):
            if item.id not in by_id:
                by_id[item.id] = item
    result = list(by_id.values())
    return result
