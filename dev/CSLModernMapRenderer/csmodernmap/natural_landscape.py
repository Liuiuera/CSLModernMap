"""Native CS1 identities for independent natural landscape objects."""

CS1_LANDSCAPE_IDS = frozenset({
    "BUILDING_TITLE[Boulder 01]",
    "BUILDING_TITLE[Boulder 02]",
    "BUILDING_TITLE[Boulder 03]",
    "BUILDING_TITLE[Boulder 04]",
    "BUILDING_TITLE[Cave 01]",
    "BUILDING_TITLE[Cave 02]",
    "BUILDING_TITLE[Cave 03]",
    "BUILDING_TITLE[Cliff 01]",
    "BUILDING_TITLE[Cliff 02]",
    "BUILDING_TITLE[Cliff 03]",
    "BUILDING_TITLE[Cliff 04]",
    "BUILDING_TITLE[Cliff 05]",
    "BUILDING_TITLE[Cliff 06]",
    "BUILDING_TITLE[Cliff 07]",
    "BUILDING_TITLE[Cliff 08]",
    "BUILDING_TITLE[Cliff 09]",
    "BUILDING_TITLE[Cliff 10]",
    "BUILDING_TITLE[Cliff 11]",
    "BUILDING_TITLE[Cliff 12]",
    "BUILDING_TITLE[Rock Area 01]",
    "BUILDING_TITLE[Rock Area 02]",
    "BUILDING_TITLE[Rock Area 03]",
    "BUILDING_TITLE[Rock Area 04]",
    "BUILDING_TITLE[Rock Formation 01 B]",
    "BUILDING_TITLE[Rock Formation 01 C]",
    "BUILDING_TITLE[Rock Formation 01]",
    "BUILDING_TITLE[Rock Formation 02 B]",
    "BUILDING_TITLE[Rock Formation 02 C]",
    "BUILDING_TITLE[Rock Formation 02]",
    "BUILDING_TITLE[Rock Formation 03 B]",
    "BUILDING_TITLE[Rock Formation 03 C]",
    "BUILDING_TITLE[Rock Formation 03]",
    "BUILDING_TITLE[Rock Formation 04 B]",
    "BUILDING_TITLE[Rock Formation 04 C]",
    "BUILDING_TITLE[Rock Formation 04]",
})


def is_natural_landscape(building, game: str) -> bool:
    if game != "cs1" or building.parent_id is not None or building.child_ids:
        return False
    if building.category_id:
        return building.category_id in CS1_LANDSCAPE_IDS
    return (building.service == "Beautification" and building.icls == "Beautification Item"
            and f"BUILDING_TITLE[{building.name}]" in CS1_LANDSCAPE_IDS)


def landscape_center(points):
    return (sum(p.x for p in points) / len(points), sum(p.z for p in points) / len(points))
