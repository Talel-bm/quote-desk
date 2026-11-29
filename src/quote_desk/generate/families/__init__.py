"""Product families of the world, one module each (generator-only rules, SPEC 1.2).

Each module has FIELDS (the config columns), `sample`, `part_number`, `description`,
`materials`, `bom`, `routing`, `unusual_options` and `material_extra`; the rest of the
generator only goes through `module(cfg)`.
"""

from types import ModuleType

from quote_desk.generate.families import enclosure, transformer

FAMILIES: dict[str, ModuleType] = {m.FAMILY: m for m in (transformer, enclosure)}


def module(cfg: dict) -> ModuleType:
    """The family module of a config."""
    return FAMILIES[cfg["product_family"]]
