import json
import os
import re
import shutil
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, BinaryIO

import yaml

from core.logging_manager import get_logger
from core.prompt_manager import Prompt
from core.utils.path_utils import get_config_path, get_data_path, safe_extract_zip

logger = get_logger("skills", "green")


@dataclass
class SkillInfo:
    name: str
    description: str
    path: Path
    enabled: bool = True
    plugin_id: str | None = None

    @property
    def readonly(self) -> bool:
        return self.plugin_id is not None


def select_unique_skills(
    candidates: list[SkillInfo], existing: list[SkillInfo]
) -> list[SkillInfo]:
    """Keep the existing owner of each name, then the first candidate in order."""
    owners = {skill.name: skill for skill in existing}
    accepted = []
    for skill in candidates:
        if skill.name in owners:
            logger.error(
                f"Skipping {skill.path}: skill '{skill.name}' already provided by {owners[skill.name].path}"
            )
            continue
        owners[skill.name] = skill
        accepted.append(skill)
    return accepted


class SkillValidationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class SkillsManager:
    def __init__(self) -> None:
        self.skills_lock = Lock()
        self.skills_dir = get_data_path() / "skills"
        self.skills_config = get_config_path() / "skills.json"
        self.skills_info: list[SkillInfo] = []
        self.refresh_skills()
        logger.info(f"Loaded skills: {[info.name for info in self.skills_info]}")

    def _load_raw_config(self) -> dict:
        """Load the full JSON config (including _scope)."""
        if not self.skills_config.exists():
            self.skills_config.write_text("{}", encoding="utf-8")
        with open(self.skills_config, encoding="utf-8") as f:
            try:
                return json.loads(f.read())
            except json.JSONDecodeError:
                logger.error("Error loading data/config/skills.json")
                return {}

    def _build_enabled_dict(self) -> dict:
        """Build {name: bool} dict from raw config, excluding reserved keys."""
        return {k: v for k, v in self._raw_config.items() if not k.startswith("_")}

    def _save_config(self) -> None:
        """Write full config (enabled states + _scope) back to disk."""
        full = {}
        full.update(self.skills_config_dict)
        scope = self._raw_config.get("_scope", {})
        if scope:
            full["_scope"] = scope
        with tempfile.TemporaryDirectory(dir=self.skills_config.parent) as temp:
            staged = Path(temp) / "skills.json"
            staged.write_text(
                json.dumps(full, indent=4, ensure_ascii=False), encoding="utf-8"
            )
            staged.replace(self.skills_config)
        self._raw_config = full

    def refresh_skills(self) -> None:
        local = self.scan_skill_dir()
        # WebUI refresh runs in a worker while plugins register on the event loop.
        with self.skills_lock:
            plugins = [s for s in self.skills_info if s.plugin_id is not None]
            self.skills_info = select_unique_skills(local, plugins) + plugins

    def apply_enabled(self, skill: SkillInfo) -> None:
        enabled = self.skills_config_dict.get(skill.name, True)
        skill.enabled = enabled if isinstance(enabled, bool) else True

    def delete_skill(self, skill_name: str) -> bool:
        skill = next((s for s in self.skills_info if s.name == skill_name), None)
        if skill is None:
            return False
        if skill.readonly:
            raise PermissionError("Plugin skills are read-only")
        path = skill.path.resolve()
        root = self.skills_dir.resolve()
        if path.parent != root or path != root / skill.path.name or not path.is_dir():
            raise ValueError("Invalid skill path")

        # Keep the directory recoverable until the config has been committed.
        staged = root / f"_deleting_{uuid.uuid4().hex}"
        path.rename(staged)
        try:
            self.skills_config_dict.pop(skill_name, None)
            self._raw_config.get("_scope", {}).pop(skill_name, None)
            self._save_config()
        except Exception:
            staged.rename(path)
            raise
        finally:
            self.refresh_skills()
        shutil.rmtree(staged)
        return True

    def install_skill(self, archive: BinaryIO) -> str:
        with tempfile.TemporaryDirectory(
            dir=self.skills_dir, prefix="_install_"
        ) as temp:
            root = Path(temp) / "extracted"
            archive_path = Path(temp) / "upload.zip"
            with archive_path.open("wb") as output:
                shutil.copyfileobj(archive, output)
            with zipfile.ZipFile(archive_path) as bundle:
                safe_extract_zip(bundle, root)
            source = next(
                (
                    Path(folder)
                    for folder, _, files in os.walk(root)
                    if "SKILL.md" in files
                ),
                None,
            )
            if source is None:
                raise ValueError("No valid skill found in the uploaded archive")
            info = self.parse_skill_content(
                (source / "SKILL.md").read_text(encoding="utf-8"), source
            )
            destination = self.skills_dir / source.name
            if source.name.startswith("_"):
                raise ValueError("Invalid skill path")
            if destination.exists() or any(
                s.name == info.name for s in self.skills_info
            ):
                raise ValueError(f"Skill '{info.name}' already exists")
            source.rename(destination)
        self.refresh_skills()
        return destination.name

    def scan_skill_dir(self) -> list[SkillInfo]:
        skills_info = []
        self._raw_config = self._load_raw_config()
        self.skills_config_dict = self._build_enabled_dict()

        for s in sorted(os.listdir(self.skills_dir)):
            skill_path = self.skills_dir / s
            if skill_path.is_dir() and not s.startswith("_"):
                skill_info = self.parse_skill_info(skill_path)
                if not skill_info:
                    continue
                self.apply_enabled(skill_info)

                skills_info.append(skill_info)

        return skills_info

    def get_skill_config_dict(self) -> dict[Any, Any]:
        self._raw_config = self._load_raw_config()
        return self._build_enabled_dict()

    def set_skill_enabled(self, skill_name: str, enabled: bool) -> bool:
        for skill in self.skills_info:
            if skill.name == skill_name:
                if skill.enabled != enabled:
                    skill.enabled = enabled
                    self.skills_config_dict[skill_name] = enabled
                    self._save_config()
                    return True
                return False
        return False

    @staticmethod
    def parse_skill_info(skill_path: Path) -> SkillInfo | None:
        skill_md = skill_path.resolve() / "SKILL.md"
        if not skill_md.exists():
            logger.error(f"SKILL.md not found in {skill_path}")
            return None

        try:
            with open(skill_md, encoding="utf-8") as f:
                text = f.read()

            return SkillsManager.parse_skill_content(text, skill_path)
        except Exception as e:
            logger.error(f"Failed to parse {skill_md}: {e}")
            return None

    @staticmethod
    def parse_skill_content(text: str, skill_path: Path) -> SkillInfo:
        """Parse and validate skill metadata before loading or saving it."""
        frontmatter = re.match(
            r"\A\ufeff?---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|\Z)",
            text,
            re.MULTILINE | re.DOTALL,
        )
        if frontmatter is None:
            raise SkillValidationError(
                "missing_frontmatter",
                "SKILL.md must contain YAML frontmatter between --- delimiters",
            )
        try:
            data = yaml.safe_load(frontmatter.group(1))
        except yaml.YAMLError as e:
            raise SkillValidationError(
                "invalid_yaml", f"Invalid SKILL.md frontmatter: {e}"
            ) from e
        if not isinstance(data, dict) or any(
            not isinstance(data.get(key), str) or not data[key].strip()
            for key in ("name", "description")
        ):
            raise SkillValidationError(
                "invalid_metadata",
                "SKILL.md must contain non-empty string name and description fields",
            )
        return SkillInfo(
            name=data["name"], description=data["description"], path=skill_path
        )

    def build_skills_prompt(self, skills_info: list[SkillInfo] | None = None) -> Prompt:
        if skills_info is None:
            skills_info = self.skills_info
        p = Prompt(name="skills", source="system", content="## Skills\n")

        p.content += "You have **Skills**,reusable instruction bundles stored\nBefore replying: scan description entries of the skills below.\n- If exactly one skill clearly applies: read its SKILL.md with `read_file` tool, then follow it.\n  e.g. if the path is `data/skills/skill_name`, read `data/skills/skill_name/SKILL.md`\n- If multiple could apply: choose the most specific one, then read/follow it.\n- If none clearly apply: do not read any SKILL.md.\nConstraints: never read more than one skill up front; only read after selecting.\nIf you need to store files while executing skills, use the current session workspace. Explicit `data/temp` paths remain available for temporary storage.\nDO NOT read a specific skill file if the user just asked what skills you have\n\nAvailable skills are listed below:\n"

        for s in skills_info:
            if not s.enabled:
                continue

            p.content += f"- **{s.name}**: {s.description}\n  Path: {s.path!s}\n"

        return p

    # ====== Scope methods ======

    def get_skill_scope(self, skill_name: str) -> dict | None:
        """Return scope entry for a skill. None = global.
        Format: {"allow": [sids]} or {"deny": [sids]}"""
        return self._raw_config.get("_scope", {}).get(skill_name)

    def is_skill_allowed(self, skill_name: str, session_id: str) -> bool:
        """Check if a session is allowed to use a skill."""
        scope = self.get_skill_scope(skill_name)
        if not scope:
            return True  # global
        if "allow" in scope:
            return session_id in scope["allow"]
        if "deny" in scope:
            return session_id not in scope["deny"]
        return True

    def set_skill_scope(
        self, skill_name: str, mode: str | None, sessions: list[str]
    ) -> None:
        """Set scope for a skill. mode='allow'|'deny', or None to clear."""
        scope = self._raw_config.get("_scope", {})
        if mode and sessions:
            scope[skill_name] = {mode: sessions}
        else:
            scope.pop(skill_name, None)
        if scope:
            self._raw_config["_scope"] = scope
        else:
            self._raw_config.pop("_scope", None)
        self._save_config()

    def remove_session_from_scopes(self, session_id: str) -> None:
        """Remove a session from all skill scope entries (cleanup on session delete)."""
        scope = self._raw_config.get("_scope", {})
        changed = False
        for name in list(scope.keys()):
            entry = scope[name]
            for mode_key in ("allow", "deny"):
                if mode_key in entry and session_id in entry[mode_key]:
                    entry[mode_key].remove(session_id)
                    if not entry[mode_key]:
                        del scope[name]
                    changed = True
                    break
        if changed:
            if scope:
                self._raw_config["_scope"] = scope
            else:
                self._raw_config.pop("_scope", None)
            self._save_config()
