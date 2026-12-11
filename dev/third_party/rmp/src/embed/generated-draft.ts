import { MultiDirectedGraph } from 'graphology';
import { MonoColour } from '@railmapgen/rmg-palette-resources';
import { EdgeAttributes, GraphAttributes, NodeAttributes, NodeType, Theme } from '../constants/constants';
import { LinePathType, LineStyleType } from '../constants/lines';
import { MiscNodeType } from '../constants/nodes';
import { StationType } from '../constants/stations';
import stations from '../components/svgs/stations/stations';
import miscNodes from '../components/svgs/nodes/misc-nodes';
import { linePaths, lineStyles } from '../components/svgs/lines/lines';
import { FacilitiesType } from '../components/svgs/nodes/facilities';
import { TextLanguage } from '../util/fonts';
import { RMPSave } from '../util/save';

interface GeneratedDraft {
    version: number;
    stations: { id: string; x: number; y: number; name: string; transfer: boolean; name_source?: string }[];
    lines: { source_line_id: number; name?: string; chains: string[][]; color: string | number[] | null }[];
    corridors?: { id: number; start: string; end: string; points: [number, number][]; line_ids: number[]; turns: ('from' | 'to')[] }[];
    water: [number, number][][];
    facilities: { kind: 'airport' | 'rail' | 'port'; x: number; y: number; name: string }[];
}

const facilityTypes = {
    airport: FacilitiesType.Airport,
    rail: FacilitiesType.Railway,
    port: FacilitiesType.CruiseCentre,
};

// Only new drafts use these defaults; saved projects retain every edited attribute.
export function materializeDraft(project: RMPSave & { cmmDraft?: GeneratedDraft }): RMPSave {
    if (!project.cmmDraft) return project;
    const draft = project.cmmDraft;
    if (draft.version !== 1) throw new Error('Unsupported generated draft version');
    const graph = new MultiDirectedGraph<NodeAttributes, EdgeAttributes, GraphAttributes>();
    const node = (id: string, x: number, y: number, type: NodeType, data: object, zIndex: number) => {
        const defaults =
            type in stations
                ? stations[type as StationType].defaultAttrs
                : miscNodes[type as MiscNodeType].defaultAttrs;
        graph.addNode(id, { x, y, type, visible: true, zIndex, [type]: { ...structuredClone(defaults), ...data } });
    };
    draft.stations.forEach(row => {
        const type = row.transfer ? StationType.ShmetroInt : StationType.ShmetroBasic;
        const names = row.name.split('\n', 2);
        const importedNames: [string, ...string[]] = [names[0], names[1] ?? ''];
        const source = row.name_source === 'custom' || row.name_source === 'game' ? row.name_source : 'unknown';
        node(`stn_cmm_${row.id}`, row.x, row.y, type, { names: importedNames }, 5);
        graph.setNodeAttribute(`stn_cmm_${row.id}`, 'cmmName', { source, importedSource: source, importedNames });
    });
    const styles = new Map(draft.lines.map(line => {
        const style = structuredClone(lineStyles[LineStyleType.Generic].defaultAttrs);
        if (line.color !== null) {
            const color =
                typeof line.color === 'string'
                    ? line.color
                    : '#' +
                      line.color
                          .slice(0, 3)
                          .map(v => v.toString(16).padStart(2, '0'))
                          .join('');
            if (!/^#[0-9a-f]{6}$/i.test(color)) throw new Error('Invalid source line colour');
            style.layers[0].color = ['other', 'other', color, MonoColour.white] as Theme;
        }
        return [line.source_line_id, style] as const;
    }));
    const parallel = new Map<string, number>();
    if (draft.corridors) {
        graph.setAttribute('cmmRoutes', draft.lines.map(line => ({
            id: line.source_line_id, name: line.name || String(line.source_line_id), stops: line.chains,
            color: styles.get(line.source_line_id)!.layers[0].color,
        })));
        for (const corridor of draft.corridors) {
            const { id, points, line_ids: owners } = corridor;
            if (points.length < 2 || corridor.turns?.length !== points.length - 1 || !owners.length || !owners.every(key => styles.has(key)))
                throw new Error('Invalid shared metro corridor');
            const colors = [...new Map(owners.map(key => {
                const theme = styles.get(key)!.layers[0].color;
                return [theme[2].toLowerCase(), theme] as const;
            })).values()];
            let distance = 0;
            const keys = points.map(([x, y], i) => {
                const key = i === 0 ? corridor.start : i === points.length - 1 ? corridor.end : `misc_node_cmm_bend_${id}_${i}`;
                if (!graph.hasNode(key)) {
                    if (!key.startsWith('misc_node_cmm_')) throw new Error('Unknown corridor station');
                    node(key, x, y, MiscNodeType.Virtual, {}, 0);
                } else if (graph.getNodeAttribute(key, 'x') !== x || graph.getNodeAttribute(key, 'y') !== y)
                    throw new Error('Inconsistent corridor node coordinates');
                return key;
            });
            keys.slice(1).forEach((right, i) => {
                const base = styles.get(owners[0])!.layers[0];
                const layers = colors.map((color, index) => ({
                    ...base, id: color[2].toLowerCase(), color, ...(index ? {
                        dash: 18, gap: 18 * (colors.length - 1), dashOffset: distance - 18 * index,
                    } : {}),
                }));
                if (colors.some(color => color[2].toLowerCase() === '#ffffff'))
                    layers.unshift({ ...base, id: 'outline', color: ['other','other','#74848c',MonoColour.white] as Theme, width: base.width + 1.8 });
                graph.addDirectedEdgeWithKey(`line_corridor_${id}_${i}`, keys[i], right, {
                    type: LinePathType.Diagonal, diagonal: { ...linePaths[LinePathType.Diagonal].defaultAttrs, startFrom: corridor.turns[i], roundCornerFactor: 0 },
                    style: LineStyleType.Generic,
                    generic: { layers }, parallelIndex: -1, visible: true, zIndex: 0, reconcileId: '',
                    cmmSourceLineIds: owners,
                });
                const dx = Math.abs(points[i + 1][0] - points[i][0]);
                const dy = Math.abs(points[i + 1][1] - points[i][1]);
                distance += Math.max(dx, dy) + (Math.SQRT2 - 1) * Math.min(dx, dy);
            });
        }
    } else draft.lines.forEach((line, number) => {
        const style = styles.get(line.source_line_id)!;
        const seen = new Set<string>();
        line.chains.forEach((chain, chainNumber) => {
            const keys = chain.map(id => `stn_cmm_${id}`);
            if (keys.some(id => !graph.hasNode(id))) throw new Error('Generated line references a missing station');
            keys.slice(1).forEach((right, index) => {
                const left = keys[index];
                const pair = JSON.stringify([left, right].sort());
                if (left === right || seen.has(pair)) return;
                seen.add(pair);
                const parallelIndex = parallel.get(pair) ?? 0;
                parallel.set(pair, parallelIndex + 1);
                graph.addDirectedEdgeWithKey(`line_route_${number}_${chainNumber}_${index}`, left, right, {
                    visible: true,
                    zIndex: 0,
                    type: LinePathType.Diagonal,
                    style: LineStyleType.Generic,
                    diagonal: {
                        ...structuredClone(linePaths[LinePathType.Diagonal].defaultAttrs),
                        startFrom: left < right ? 'from' : 'to',
                    },
                    generic: structuredClone(style),
                    reconcileId: '',
                    parallelIndex,
                    cmmSourceLineId: line.source_line_id,
                    cmmSourceLineName: line.name,
                });
            });
        });
    });
    draft.water.forEach((points, number) => {
        if (points.length < 3 || points.length > 80) throw new Error('Invalid generated water contour');
        // Opaque faces share RMP's river colour so partition seams do not darken the water.
        const color = structuredClone(lineStyles[LineStyleType.River].defaultAttrs.color);
        const keys = points.map(([x, y], index) => {
            const id = `misc_node_water_${number}_${index}`;
            node(
                id,
                x,
                y,
                index === 0 ? MiscNodeType.Fill : MiscNodeType.Virtual,
                index === 0 ? { color, opacity: 1, selectedPatterns: [] } : {},
                -10
            );
            return id;
        });
        keys.forEach((id, index) =>
            graph.addDirectedEdgeWithKey(`line_water_${number}_${index}`, id, keys[(index + 1) % keys.length], {
                visible: false,
                zIndex: -10,
                type: LinePathType.Simple,
                style: LineStyleType.SingleColor,
                simple: structuredClone(linePaths[LinePathType.Simple].defaultAttrs),
                'single-color': structuredClone(lineStyles[LineStyleType.SingleColor].defaultAttrs),
                reconcileId: '',
                parallelIndex: -1,
            })
        );
    });
    draft.facilities.forEach((row, number) => {
        if (!(row.kind in facilityTypes)) throw new Error('Invalid generated facility');
        node(
            `misc_node_facility_${number}`,
            row.x,
            row.y,
            MiscNodeType.Facilities,
            { type: facilityTypes[row.kind] },
            6
        );
        if (row.name)
            node(
                `misc_node_facility_name_${number}`,
                row.x + 15,
                row.y,
                MiscNodeType.Text,
                { content: row.name, language: TextLanguage.zh, textAnchor: 'start' },
                6
            );
    });
    return {
        version: 77,
        svgViewBoxZoom: project.svgViewBoxZoom,
        svgViewBoxMin: project.svgViewBoxMin,
        graph: graph.export(),
    };
}
