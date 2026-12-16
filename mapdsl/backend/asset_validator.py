"""MapDSL Asset Validator — checks material/model/sound references against game assets.

Usage:
    from mapdsl.backend.asset_validator import AssetValidator
    validator = AssetValidator("asset_db.json")
    errors = validator.validate_map(ast)
"""
from __future__ import annotations
import json
import difflib
from pathlib import Path
from mapdsl.frontend.ast_nodes import MapFile, Brush, Entity
from mapdsl.console_compat import enable_utf8_console


class AssetValidator:
    def __init__(self, asset_db_path: str):
        # Explicit UTF-8 (Windows would otherwise default to the ANSI code page).
        with open(asset_db_path, encoding='utf-8') as f:
            db = json.load(f)
        self.materials = set(db.get("materials", []))
        self.models = set(db.get("models", []))
        self.sounds = set(db.get("sounds", []))
    
    def validate_material(self, material: str) -> tuple[bool, str]:
        """Check if a material exists. Returns (found, suggestion)."""
        mat_lower = material.lower()
        if mat_lower in self.materials:
            return True, ""
        # Try without extension
        if mat_lower.endswith(".vmt"):
            mat_lower = mat_lower[:-4]
            if mat_lower in self.materials:
                return True, ""
        # Fuzzy match for suggestions
        suggestions = difflib.get_close_matches(mat_lower, list(self.materials), n=3, cutoff=0.6)
        suggestion = suggestions[0] if suggestions else ""
        return False, suggestion
    
    def validate_model(self, model: str) -> tuple[bool, str]:
        """Check if a model exists. Returns (found, suggestion)."""
        model_lower = model.lower()
        if model_lower in self.models:
            return True, ""
        # The asset DB stores paths without the extension (as the game's
        # manifest does); `.mdl` is how maps and VMFs spell them.
        if model_lower.endswith(".mdl"):
            model_lower = model_lower[:-4]
            if model_lower in self.models:
                return True, ""
        if not model_lower.startswith("models/"):
            model_lower = f"models/{model_lower}"
            if model_lower in self.models:
                return True, ""
        suggestions = difflib.get_close_matches(model_lower, list(self.models), n=3, cutoff=0.6)
        suggestion = suggestions[0] if suggestions else ""
        return False, suggestion
    
    def validate_map(self, m: MapFile) -> list[dict]:
        """Validate all material/model/sound references in a parsed map.
        
        Returns a list of issues, each with:
          - severity: "error" (missing model) or "warning" (missing material/sound)
          - type: "material", "model", "sound", "entity", "missing_skybox", "missing_spawn"
          - reference: the referenced asset name
          - suggestion: closest match (if any)
          - line: approximate line number (if available)
        """
        issues = []
        seen_materials = set()
        
        # Check materials on all brush sides (deduplicated)
        for brush in m.brushes:
            for side in brush.sides:
                if side.material and side.material not in seen_materials:
                    seen_materials.add(side.material)
                    found, suggestion = self.validate_material(side.material)
                    if not found:
                        issues.append({
                            "severity": "warning",
                            "type": "material",
                            "reference": side.material,
                            "suggestion": suggestion,
                        })
        
        # Check materials on entity brush sides (deduplicated)
        for ent in m.entities:
            for brush in ent.brushes:
                for side in brush.sides:
                    if side.material and side.material not in seen_materials:
                        seen_materials.add(side.material)
                        found, suggestion = self.validate_material(side.material)
                        if not found:
                            issues.append({
                                "severity": "warning",
                                "type": "material",
                                "reference": side.material,
                                "suggestion": suggestion,
                            })
        
        # Check entity keyvalues for model references
        model_kvs = {"model", "model1", "model2", "prop_model", "world_model"}
        for ent in m.entities:
            for kv in ent.keyvalues:
                if kv.key.lower() in model_kvs:
                    found, suggestion = self.validate_model(kv.value)
                    if not found:
                        issues.append({
                            "severity": "error",
                            "type": "model",
                            "reference": kv.value,
                            "suggestion": suggestion,
                        })
        
        # Check skyname
        skyname = m.header.get("skyname", "")
        if skyname:
            # Check if skybox materials exist (sky_day01_01 → sky_day01_01lf, etc.)
            sky_prefixes = ["lf", "rt", "bk", "ft", "up", "dn"]
            sky_found = False
            for suffix in sky_prefixes:
                sky_mat = f"skybox/{skyname}{suffix}"
                found, _ = self.validate_material(sky_mat)
                if found:
                    sky_found = True
                    break
            if not sky_found:
                issues.append({
                    "severity": "warning",
                    "type": "skybox",
                    "reference": skyname,
                    "suggestion": "",
                })
        
        # Check for info_player_start
        has_spawn = any(e.classname == "info_player_start" for e in m.entities)
        if not has_spawn:
            issues.append({
                "severity": "error",
                "type": "missing_spawn",
                "reference": "info_player_start",
                "suggestion": "Add: entity info_player_start { origin = 0 0 9 }",
            })
        
        # Check for light_environment or at least one light
        has_light = any(e.classname in ("light", "light_spot", "light_environment", "light_dynamic") 
                       for e in m.entities)
        if not has_light:
            issues.append({
                "severity": "warning",
                "type": "missing_light",
                "reference": "light",
                "suggestion": "Add a light entity or use light_environment for outdoor maps",
            })
        
        # Check for tools/toolsskybox if there's a skybox (for sealed map)
        # This is a soft check — not all maps need a skybox brush
        skybox_materials = {"tools/toolsskybox", "tools/toolsskybox2d"}
        has_skybox_brush = False
        for brush in m.brushes:
            for side in brush.sides:
                if side.material and side.material.lower() in skybox_materials:
                    has_skybox_brush = True
                    break
        if not has_skybox_brush and skyname:
            issues.append({
                "severity": "info",
                "type": "no_skybox_brush",
                "reference": "tools/toolsskybox",
                "suggestion": "Consider adding a hollow skybox brush around the map for proper rendering",
            })
        
        return issues
    
    def print_report(self, issues: list[dict]):
        """Print a human-readable validation report."""
        # The report uses ✓ / ✗ / ⚠ / ℹ glyphs; make sure writing them to a
        # Windows console can't raise UnicodeEncodeError.
        enable_utf8_console()
        errors = [i for i in issues if i["severity"] == "error"]
        warnings = [i for i in issues if i["severity"] == "warning"]
        infos = [i for i in issues if i["severity"] == "info"]
        
        if not issues:
            print("✓ All asset references valid!")
            return
        
        if errors:
            print(f"✗ {len(errors)} error(s):")
            for i in errors:
                msg = f"  {i['type']}: '{i['reference']}'"
                if i.get("suggestion"):
                    msg += f" — did you mean '{i['suggestion']}'?"
                print(msg)
        
        if warnings:
            print(f"⚠ {len(warnings)} warning(s):")
            for i in warnings:
                msg = f"  {i['type']}: '{i['reference']}'"
                if i.get("suggestion"):
                    msg += f" — did you mean '{i['suggestion']}'?"
                print(msg)
        
        if infos:
            for i in infos:
                print(f"  ℹ {i['type']}: {i['suggestion']}")
