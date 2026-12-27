import { MultiDirectedGraph } from 'graphology';
import { MonoColour } from '@railmapgen/rmg-palette-resources';
import { EdgeAttributes, NodeAttributes, NodeType, Theme } from '../constants/constants';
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
    stations: {
        id: string;
        x: number;
        y: number;
        name: string;
        transfer: boolean;
        name_source?: string;
        virtual?: boolean;
        name_offset?: { x: number; y: number; anchor: 'start' | 'middle' | 'end' };
        int_size?: number;
    }[];
    lines: { source_line_id: number; name?: string; chains: string[][]; color: string | number[] | null }[];
    water: [number, number][][];
    facilities: {
        kind: 'airport' | 'rail' | 'port';
        x: number;
        y: number;
        name: string;
        text_x?: number;
        text_y?: number;
    }[];
    edge_orientations?: Record<string, boolean>;
    corridors?: Record<string, unknown>;
    river_style?: boolean;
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
    const graph = new MultiDirectedGraph<
        NodeAttributes,
        EdgeAttributes & { cmmSourceLineId?: number; cmmSourceLineName?: string }
    >();
    const node = (id: string, x: number, y: number, type: NodeType, data: object, zIndex: number) => {
        const defaults =
            type in stations
                ? stations[type as StationType].defaultAttrs
                : miscNodes[type as MiscNodeType].defaultAttrs;
        graph.addNode(id, { x, y, type, visible: true, zIndex, [type]: { ...structuredClone(defaults), ...data } });
    };
    const nodeKey = (id: string, virtual?: boolean) => (virtual ? `misc_node_${id}` : `stn_cmm_${id}`);
    const stationKeys = new Map<string, string>();
    draft.stations.forEach(row => {
        const key = nodeKey(row.id, row.virtual);
        stationKeys.set(row.id, key);
        if (row.virtual) {
            node(key, row.x, row.y, MiscNodeType.Virtual, {}, 0);
            return;
        }
        const type = row.transfer ? StationType.ShmetroInt : StationType.ShmetroBasic;
        const names = row.name.split('\n', 2);
        const importedNames: [string, ...string[]] = [names[0], names[1] ?? ''];
        const source = row.name_source === 'custom' || row.name_source === 'game' ? row.name_source : 'unknown';
        const extra: Record<string, unknown> = { names: importedNames };
        if (row.name_offset) extra.preciseNameOffsets = row.name_offset;
        if (row.transfer && row.int_size && row.int_size > 10) {
            extra.width = Math.max(13, row.int_size);
            extra.height = row.int_size;
        }
        node(key, row.x, row.y, type, extra, 5);
        graph.setNodeAttribute(key, 'cmmName', { source, importedSource: source, importedNames });
    });
    if (draft.corridors && Object.keys(draft.corridors).length) {
        graph.setAttribute('cmmCorridors', draft.corridors);
    }
    const orientations = draft.edge_orientations ?? {};
    const parallel = new Map<string, number>();
    draft.lines.forEach((line, number) => {
        const style = structuredClone(lineStyles[LineStyleType.Generic].defaultAttrs);
        let hexColor: string | null = null;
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
            hexColor = color;
            style.layers[0].color = ['other', 'other', color, MonoColour.white] as Theme;
        }
        if (draft.river_style && style.layers[0]) {
            style.layers[0].linecap = 'round';
            const topColor = hexColor ?? style.layers[0].color[2];
            if (typeof topColor === 'string' && /^#[0-9a-f]{6}$/i.test(topColor)) {
                const r = parseInt(topColor.slice(1, 3), 16);
                const g = parseInt(topColor.slice(3, 5), 16);
                const b = parseInt(topColor.slice(5, 7), 16);
                if (0.2126 * r + 0.7152 * g + 0.0722 * b > 201) {
                    const outline = structuredClone(style.layers[0]);
                    outline.width = 6.9;
                    outline.color = ['other', 'other', '#59687a', MonoColour.white] as Theme;
                    style.layers.unshift(outline);
                }
            }
        }
        const seen = new Set<string>();
        line.chains.forEach((chain, chainNumber) => {
            const keys = chain.map(id => stationKeys.get(id) ?? `stn_cmm_${id}`);
            if (keys.some(id => !graph.hasNode(id))) throw new Error('Generated line references a missing station');
            keys.slice(1).forEach((right, index) => {
                const left = keys[index];
                const rawLeft = chain[index];
                const rawRight = chain[index + 1];
                const pair = JSON.stringify([left, right].sort());
                if (left === right || seen.has(pair)) return;
                seen.add(pair);
                const parallelIndex = parallel.get(pair) ?? 0;
                parallel.set(pair, parallelIndex + 1);
                let startFrom: 'from' | 'to' = left < right ? 'from' : 'to';
                if (`${rawLeft}|${rawRight}` in orientations) {
                    startFrom = orientations[`${rawLeft}|${rawRight}`] ? 'to' : 'from';
                } else if (`${rawRight}|${rawLeft}` in orientations) {
                    startFrom = orientations[`${rawRight}|${rawLeft}`] ? 'from' : 'to';
                }
                graph.addDirectedEdgeWithKey(`line_route_${number}_${chainNumber}_${index}`, left, right, {
                    visible: true,
                    zIndex: 0,
                    type: LinePathType.Diagonal,
                    style: LineStyleType.Generic,
                    diagonal: {
                        ...structuredClone(linePaths[LinePathType.Diagonal].defaultAttrs),
                        startFrom,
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
                row.text_x ?? row.x + 15,
                row.text_y ?? row.y,
                MiscNodeType.Text,
                {
                    content: row.name,
                    language: TextLanguage.zh,
                    textAnchor: 'start',
                    ...(draft.river_style ? { fontSize: 12, lineHeight: 14, outline: 2.5 } : {}),
                },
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
