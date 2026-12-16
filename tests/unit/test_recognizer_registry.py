"""The reverse recognizer registry: order, wiring and chamfer kind mapping."""
from types import SimpleNamespace

from mapdsl.reverse.converter import MapDSLEmitter


EXPECTED_ORDER = [
    "displacement",
    "cylinder",
    "cylinder_shear",
    "cylinder_rot",
    "wedge",
    "wedge_rot",
    "angled_wall",
    "wedge_shear",
    "aw_simple",
    "prism",
    "prism_shear",
    "chamfer",       # dynamic key, labelled by intent
    "frustum",
    "box",
]


def _label(spec):
    return spec.key if isinstance(spec.key, str) else "chamfer"


def test_registry_order_is_pinned():
    specs = MapDSLEmitter()._recognizer_specs()
    assert [_label(s) for s in specs] == EXPECTED_ORDER


def test_registry_entries_are_wired():
    emitter = MapDSLEmitter()
    for spec in emitter._recognizer_specs():
        assert callable(spec.recognize), spec
        assert callable(getattr(emitter, spec.emit)), spec
        assert spec.family is None or spec.family in emitter.stats, spec
        assert getattr(emitter, spec.gate, None) is not None, spec


def test_static_keys_are_unique():
    keys = [s.key for s in MapDSLEmitter()._recognizer_specs()
            if isinstance(s.key, str)]
    assert len(keys) == len(set(keys))


def test_chamfer_kind_splits_only_in_legacy_mode():
    bevel = SimpleNamespace(is_bevel=True)
    clip = SimpleNamespace(is_bevel=False)
    modern = MapDSLEmitter(legacy_emit=False)
    assert modern._chamfer_kind(bevel) == "chamfer"
    assert modern._chamfer_kind(clip) == "chamfer"
    legacy = MapDSLEmitter(legacy_emit=True)
    assert legacy._chamfer_kind(bevel) == "bevel"
    assert legacy._chamfer_kind(clip) == "clip"
