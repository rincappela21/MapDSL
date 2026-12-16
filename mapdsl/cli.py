#!/usr/bin/env python3
"""MapDSL Compiler — main entry point.

Usage:
    python -m mapdsl compile input.vmdsl [-o output.vmf]
    python -m mapdsl check input.vmdsl
    python -m mapdsl preview input.vmf [-o output.png] [--size 1024] [--views top,perspective]

Commands:
    compile   Parse .vmdsl and emit .vmf
    check     Parse only, report errors
    preview   Render a .vmf file to a flat-shaded PNG (Phase 5)
"""
from __future__ import annotations
import sys
import argparse
from dataclasses import dataclass
from pathlib import Path

from mapdsl.console_compat import enable_utf8_console
from mapdsl.frontend.parser import parse
from mapdsl.backend.emitter import emit_vmf
from mapdsl.midend.brush_helpers import collapse_duplicate_planes


def _brush_summary(ast) -> str:
    """One-line Source-readiness summary for the emitted world.

    Counts are post-dedupe, so `0 duplicate planes` is a statement about the
    VMF that was just written, not about the helper's raw side list.
    """
    world = detail = sides = merged = 0
    for brush in ast.brushes:
        if brush.helper_params.get('_csg_consumed', False):
            continue
        unique, _conflicts = collapse_duplicate_planes(brush.sides)
        sides += len(unique)
        merged += len(brush.sides) - len(unique)
        if brush.func == 'detail':
            detail += 1
        else:
            world += 1
    return (f"{world + detail} brushes ({world} world, {detail} detail), "
            f"{sides} brush sides, {merged} duplicate planes merged")


def compile_file(input_path: str, output_path: str = None,
                config: 'ErrorConfig' = None, fgd=None) -> bool:
    """Compile a .vmdsl file to .vmf.

    `fgd` (optional) is an ``fgd.FGD``: it supplies spawnflag bit values and
    enables classname/keyvalue validation.  Returns True on success (no fatal
    errors), False otherwise.
    """
    if config is None:
        config = ErrorConfig()
    source = Path(input_path).read_text(encoding='utf-8')

    # Parse (collects errors instead of raising). The source path lets
    # `include` resolve relative to this file (§9.4.1).
    ast = parse(source, fgd=fgd, source_path=input_path)

    # Print collected errors
    print_errors(ast.errors, config)

    # Check for fatal errors
    has_fatal = any(config.is_fatal(e) for e in ast.errors)
    if has_fatal:
        print(f"Compile failed: {input_path} has "
              f"{sum(1 for e in ast.errors if e.severity == 'error')} error(s)",
              file=sys.stderr)
        return False

    if config.validate_only:
        print(f"Validation OK: {input_path} ({len(ast.brushes)} brushes, "
              f"{len(ast.entities)} entities, {len(ast.scatters)} scatters, "
              f"{len(ast.displacements)} displacements)", file=sys.stderr)
        return True

    # Emit. New diagnostics (duplicate planes, named static lights, winding
    # conflicts) are produced here, not during parse, so they need printing
    # and a fatal check of their own before the file is written.
    errors_before_emit = len(ast.errors)
    vmf = emit_vmf(ast)
    emit_errors = ast.errors[errors_before_emit:]
    print_errors(emit_errors, config)
    if any(config.is_fatal(e) for e in emit_errors):
        print(f"Compile failed: emitted VMF for {input_path} has "
              f"{sum(1 for e in emit_errors if e.severity == 'error')} error(s)",
              file=sys.stderr)
        return False

    # Write output
    summary = _brush_summary(ast)
    if output_path:
        Path(output_path).write_text(vmf, encoding='utf-8')
        print(f"Compiled: {input_path} → {output_path} ({len(vmf)} bytes; "
              f"{summary})", file=sys.stderr)
    else:
        print(vmf)

    return True


def main():
    # Ensure Unicode diagnostics (✗ ⚠ ✓ ℹ →) never crash on Windows consoles.
    enable_utf8_console()
    parser = argparse.ArgumentParser(description='MapDSL Compiler')
    # Global flags that apply to compile and check
    parser.add_argument('--strict', action='store_true',
                        help='Promote all warnings to errors')
    parser.add_argument('--no-warn', action='append', default=[],
                        help='Suppress a specific warning class (e.g. --no-warn step_h_deprecated)')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Show info messages (default: silent)')
    parser.add_argument('--validate-only', action='store_true',
                        help='Run validation; do not write the .vmf')
    parser.add_argument('--fgd', default=None,
                        help='FGD file describing entity classes (spawnflag '
                             'bits, keyvalue and I/O validation)')

    sub = parser.add_subparsers(dest='command')

    compile_p = sub.add_parser('compile', help='Compile .vmdsl to .vmf')
    compile_p.add_argument('input', help='Input .vmdsl file')
    compile_p.add_argument('-o', '--output', help='Output .vmf file (default: stdout)')
    # SUPPRESS, not None: a subparser default would overwrite the value set by
    # the global `--fgd` when the flag appears before the subcommand.
    compile_p.add_argument('--fgd', default=argparse.SUPPRESS,
                           help='FGD file (overrides the global --fgd)')

    check_p = sub.add_parser('check', help='Parse and validate .vmdsl')
    check_p.add_argument('input', help='Input .vmdsl file')
    check_p.add_argument('--assets', help='Path to asset_db.json', default='asset_db.json')
    check_p.add_argument('--fgd', default=argparse.SUPPRESS,
                         help='FGD file (overrides the global --fgd)')
    check_p.add_argument('--leak', action='store_true',
                         help='Also run a VBSP-style leak check (world brushes '
                              'must seal the entities / interior)')
    check_p.add_argument('--vis', action='store_true',
                         help='Also report vis/detail analysis (enclosed world '
                              'brushes that are safe to mark func = detail)')

    preview_p = sub.add_parser('preview',
                                help='Render .vmf to flat-shaded PNG (Phase 5)')
    preview_p.add_argument('input', help='Input .vmf file')
    preview_p.add_argument('-o', '--output',
                            help='Output .png file (default: <input>_preview.png)')
    preview_p.add_argument('--size', type=int, default=1024,
                            help='Image width in pixels (default: 1024)')
    preview_p.add_argument('--views', default=None,
                            help='Comma-separated views '
                                 '(top,perspective,north,east,iso,camera,camera:N). '
                                 'Default: camera,perspective if VMF has cameras, '
                                 'else top,perspective.')
    preview_p.add_argument('--no-stuck-check', action='store_true',
                            help='Skip light-stuck-in-brush detection')
    preview_p.add_argument('--cutaway', action='store_true',
                            help='Hide ceiling brushes for inspecting interiors '
                                 '(useful when camera is outside the room)')

    args = parser.parse_args()

    # Store global flags on a config object that compile/check can read.
    config = ErrorConfig(
        strict=args.strict,
        no_warn=set(args.no_warn),
        verbose=args.verbose,
        validate_only=args.validate_only,
    )

    # Load the FGD once, before dispatching: a bad path or malformed file is a
    # usage error, not a per-entity warning.
    fgd = None
    if getattr(args, 'fgd', None):
        from mapdsl.backend.fgd import FGDParseError, load_fgd
        try:
            fgd = load_fgd(args.fgd)
        except FGDParseError as e:
            print(f"error: {e}", file=sys.stderr)
            sys.exit(2)
        if config.verbose:
            print(f"FGD: {args.fgd} ({len(fgd)} classes)", file=sys.stderr)

    if args.command == 'compile':
        output = args.output
        if not output and args.input.endswith('.vmdsl'):
            output = args.input[:-6] + '.vmf'
        ok = compile_file(args.input, output, config, fgd=fgd)
        sys.exit(0 if ok else 1)
    elif args.command == 'check':
        ok = validate_file(args.input, getattr(args, 'assets', None), config,
                           fgd=fgd, leak=getattr(args, 'leak', False),
                           vis=getattr(args, 'vis', False))
        sys.exit(0 if ok else 1)
    elif args.command == 'preview':
        _run_preview(args)
    else:
        parser.print_help()


@dataclass
class ErrorConfig:
    """Configuration for error/warning/info message handling (§9.8.4)."""
    strict: bool = False
    no_warn: set = None
    verbose: bool = False
    validate_only: bool = False

    def __post_init__(self):
        if self.no_warn is None:
            self.no_warn = set()

    def should_show(self, err) -> bool:
        """Return True if this error should be displayed (per config)."""
        if err.severity == 'info' and not self.verbose:
            return False
        if err.class_name in self.no_warn:
            return False
        return True

    def is_fatal(self, err) -> bool:
        """Return True if this error should cause a non-zero exit code."""
        if err.severity == 'error':
            return True
        if self.strict and err.severity == 'warning':
            return True
        return False


def print_errors(errors: list, config: ErrorConfig):
    """Print collected errors to stderr per spec §9.8.3."""
    for err in errors:
        if not config.should_show(err):
            continue
        print(err.format(), file=sys.stderr)


def _run_preview(args) -> None:
    """Dispatch the preview subcommand to the preview package."""
    from mapdsl.preview import render_vmf_to_png

    out_path = args.output
    if not out_path:
        if args.input.endswith('.vmf'):
            out_path = args.input[:-4] + '_preview.png'
        else:
            out_path = args.input + '_preview.png'

    views = None
    if args.views is not None:
        views = tuple(v.strip() for v in args.views.split(',') if v.strip())
        # Valid view names (camera:N is also accepted — N is 1-indexed).
        valid_prefixes = ("camera:",)
        valid_names = {"top", "perspective", "north", "east", "iso", "camera"}
        bad = []
        for v in views:
            if v in valid_names:
                continue
            if any(v.startswith(p) for p in valid_prefixes):
                # Validate the numeric part.
                try:
                    int(v.split(":", 1)[1])
                except (ValueError, IndexError):
                    bad.append(v)
                continue
            bad.append(v)
        if bad:
            print(f"error: unknown view(s): {bad}. Valid: top, perspective, "
                  f"north, east, iso, camera, camera:N",
                  file=sys.stderr)
            sys.exit(2)

    result = render_vmf_to_png(
        args.input,
        out_path,
        size=args.size,
        views=views,
        check_stuck_lights=not args.no_stuck_check,
        cutaway=args.cutaway,
        verbose=True,
    )
    print(f"Rendered {result['brush_count']} brushes "
          f"({result['view_count']} views, "
          f"{result['stuck_count']} stuck-light warnings) "
          f"to {result['out_path']}")



def validate_file(input_path: str, asset_db_path: str = None, config=None,
                  fgd=None, leak: bool = False, vis: bool = False):
    """Parse and validate a .vmdsl file against the asset database.

    `config` controls which diagnostics are shown / treated as fatal, and
    `fgd` (an ``fgd.FGD``) enables entity-class validation.  Without `config`
    only errors are shown and only errors are fatal.  `leak` additionally runs
    the VBSP-style leak check.
    """
    from pathlib import Path

    if config is None:
        config = ErrorConfig()

    source = Path(input_path).read_text(encoding='utf-8')
    ast = parse(source, fgd=fgd, source_path=input_path)

    # Parse/validation diagnostics (spec §9.8): show them, and fail on the
    # fatal ones.  Previously `check` ignored parse errors entirely and
    # reported success for a file that would not compile.
    print_errors(ast.errors, config)
    if any(config.is_fatal(e) for e in ast.errors):
        print(f"Validation failed: {input_path} has "
              f"{sum(1 for e in ast.errors if e.severity == 'error')} error(s)",
              file=sys.stderr)
        return False
    
    print(f"File: {input_path}", file=sys.stderr)
    print(f"  Brushes: {len(ast.brushes)}", file=sys.stderr)
    print(f"  Entities: {len(ast.entities)}", file=sys.stderr)
    print(f"  Variables: {len(ast.variables)}", file=sys.stderr)

    if leak:
        from mapdsl.midend.leak_check import check_leaks, format_leak
        if ast.header.get('skybox') == 'auto':
            print("Leak check skipped: skybox = auto seals the map at compile time.",
                  file=sys.stderr)
        else:
            result = check_leaks(ast.brushes, ast.entities)
            print(format_leak(result, input_path), file=sys.stderr)
            if result.leaked:
                return False

    if vis:
        from mapdsl.midend.vis_estimate import (analyze_vis, estimate_leaves,
                                               format_leaf_estimate,
                                               format_vis_report)
        print(format_vis_report(analyze_vis(ast.brushes, ast.entities)),
              file=sys.stderr)
        print(format_leaf_estimate(estimate_leaves(ast.brushes)),
              file=sys.stderr)

    # Run asset validation if DB is available
    if asset_db_path and Path(asset_db_path).exists():
        from mapdsl.backend.asset_validator import AssetValidator
        validator = AssetValidator(asset_db_path)
        issues = validator.validate_map(ast)
        validator.print_report(issues)
        return len([i for i in issues if i["severity"] == "error"]) == 0
    else:
        print("\nNo asset DB found — skipping material/model validation.", file=sys.stderr)
        print("Build one with: python3 build_asset_db.py", file=sys.stderr)
        return True

if __name__ == '__main__':
    main()
