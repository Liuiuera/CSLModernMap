"""Refresh the committed SVG subsets from a local npm node_modules directory.

npm install --ignore-scripts --no-save @fluentui/svg-icons@1.1.348 @material-design-icons/svg@0.14.15 ionicons@8.1.1
python tools/renderer/map_icons.py path/to/node_modules
"""
import json
from pathlib import Path
import sys
from xml.etree import ElementTree

renderer = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer"
modules = Path(sys.argv[1])
# Semantic key, Fluent Regular, Material Round, Ionicons.
icons = """
stack-2 layer layers layers-outline
mountain mountain_trail terrain image-outline
building-community building_multiple location_city business-outline
map map map map-outline
droplet drop water_drop water-outline
road road add_road git-branch-outline
building building apartment business-outline
track vehicle_subway tram train-outline
traffic-lights road_cone traffic stop-circle-outline
train vehicle_subway train train-outline
map-pin location place location-outline
typography text_font title text-outline
border-outer border_outside border_outer square-outline
border-all border_all border_all grid-outline
cube cube view_in_ar cube-outline
copyright info copyright information-circle-outline
route directions directions navigate
x dismiss close close
car vehicle_car directions_car car-outline
bus vehicle_bus directions_bus bus-outline
flag flag flag flag-outline
arrows-up-down arrow_sort swap_vert swap-vertical-outline
refresh arrow_clockwise refresh refresh-outline
check checkmark check checkmark
trash delete delete trash-outline
zoom-scan arrow_fit center_focus_strong scan-outline
3d-cube-sphere cube view_in_ar cube-outline
zoom-in add add add
zoom-out subtract remove remove
help question_circle help_outline help-circle-outline
player-play play play_arrow play
player-pause pause pause pause
player-skip-back previous skip_previous play-skip-back
arrow-back-up arrow_left arrow_back chevron-back
navigation location_arrow navigation navigate-outline
adjustments options tune options-outline
logout arrow_exit logout exit-outline
search search search search-outline
swap arrow_sort swap_vert swap-vertical-outline
sort arrow_sort_down_lines sort filter-outline
chevron-down chevron_down expand_more chevron-down
rail vehicle_subway train train-outline
park tree_deciduous park leaf-outline
health heart_pulse local_hospital medkit-outline
school hat_graduation school school-outline
shop building_shop shopping_bag bag-outline
plane airplane flight airplane-outline
hotel bed hotel bed-outline
settings settings settings settings-outline
scale ruler straighten resize-outline
"""
tables = [('fluent', '@fluentui/svg-icons/icons', '_24_regular'),
          ('material', '@material-design-icons/svg/round', ''),
          ('ionicons', 'ionicons/dist/svg', '')]
for index, (platform, folder, suffix) in enumerate(tables, 1):
    names = {row[0]: row[index] for row in map(str.split, icons.strip().splitlines())}
    dest = renderer / 'viewer/src'
    if platform == 'ionicons':
        names.update(library='folder-outline', receive='download-outline', close='close',
                     carFilled='car', busFilled='bus', layersFilled='layers')
        dest = renderer / 'resources/ios'
    data = {}
    for key, name in names.items():
        source = (modules / folder / (name + suffix + '.svg')).read_text('utf-8').strip()
        svg = ElementTree.fromstring(source)
        assert svg.attrib['viewBox'] == ('0 0 512 512' if platform == 'ionicons' else '0 0 24 24')
        for node in svg.iter():
            assert node.tag.split('}')[-1] in {'svg','path','circle','rect','line','ellipse','polyline','polygon','g'}
            assert all(not a.startswith('on') and 'href' not in a for a in node.attrib)
        data[key] = source.split('>', 1)[1].removesuffix('</svg>')
    (dest / (platform + '.json')).write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
