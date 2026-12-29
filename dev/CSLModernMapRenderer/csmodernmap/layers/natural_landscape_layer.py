"""Render natural landscape with the regular building drawing."""

from .building_layer import BuildingLayer


class NaturalLandscapeLayer(BuildingLayer):
    name = "natural_landscape"

    def supports(self, document):
        return document.metadata.origin.game.lower() == "cs1"

    def __init__(self):
        super().__init__(landscape_only=True)
