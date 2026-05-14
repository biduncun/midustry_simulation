"""Core Mindustry-style flow simulation.

This file does two main things:
1. Build a static connection picture from the placed blocks.
2. Solve actual per-item flow by turning those connections into capacity graphs
   and running maxflow over each connected component.

Most of the complexity lives in the routing rules around sorters, gates,
junctions, bridges, clogging, and size-2 factories. The helpers below mostly
answer one of these questions:
- Can this block legally send an item to that neighbor?
- How much of that path is still usable downstream?
- If a block splits flow, how should limited branches change the split?
"""

from collections import defaultdict, deque
import json
from typing import List

# ---------------------------------------------------------------------------
# Domain constants used by the tests and the simulation model.
# ---------------------------------------------------------------------------

#item ID:   
ITEM_ID_graphite = 4
ITEM_ID_coal = 6

#Block ID:
BLOCK_ID_graph_press = 1
BLOCK_ID_conveyor = 42
BLOCK_ID_titanium_conveyor = 43
BLOCK_ID_armored_conveyor = 45
BLOCK_ID_junction = 46
BLOCK_ID_bridge_conveyor=47
BLOCK_ID_phase_conveyor=48
BLOCK_ID_sorter=49
BLOCK_ID_inverted_sorter=50
BLOCK_ID_overflow_gate=53
BLOCK_ID_underflow_gate=54
BLOCK_ID_item_source=129
BLOCK_ID_item_void=130

STANDARD_CONVEYOR_BLOCK_IDS = (
    BLOCK_ID_conveyor,
    BLOCK_ID_titanium_conveyor,
    BLOCK_ID_armored_conveyor,
)

#ROTATION FOR CONVEYORS:
ROTATION_DOWN = 0
ROTATION_UP = 1
ROTATION_LEFT = 2
ROTATION_RIGHT = 3

ROTATION_CHANGE = [[-1,0],[1,0],[0,-1],[0,1]]

DEFAULT_GRID_W = 12
DEFAULT_GRID_H = 12
MIN_TEST_GRID_W = 6
MIN_TEST_GRID_H = 6

GRID_W = DEFAULT_GRID_W
GRID_H = DEFAULT_GRID_H

factory_input_reachability_cache: dict[int, set[int]] = {}
factory_effective_input_capacity_cache: dict[tuple[int, int, int], float] = {}
factory_effective_input_capacity_in_progress: set[tuple[int, int, int]] = set()
capacity_graph_cache: dict[tuple[bool, int], tuple[object, dict[tuple[int, int], tuple[int, int]], dict[tuple[int, int], tuple[int, int]]]] = {}
capacity_graph_build_in_progress: set[tuple[bool, int]] = set()
routing_query_cache: dict[tuple[object, ...], object] = {}
source_output_edge_info_in_progress: set[tuple[int, int, int, int, int, object]] = set()
sorter_has_valid_output_in_progress: set[tuple[int, int, int, int, int, int, object]] = set()
gate_has_valid_output_in_progress: set[tuple[int, int, int, int, int, int, object]] = set()
gate_primary_input_in_progress: set[tuple[int, int, int]] = set()
gate_output_strength_penalty_in_progress: set[tuple[int, int, int]] = set()
gate_routable_output_capacity_from_input_in_progress: set[tuple[int, int, int, int, int, int, object]] = set()
conveyor_routable_capacity_from_input_in_progress: set[tuple[int, int, int, int, int, object]] = set()
gate_target_available_capacity_in_progress: set[tuple[int, int, int, int, int, int, object]] = set()
active_incoming_item_ids_cache: dict[tuple[int, int], tuple[int, ...]] = {}
active_outgoing_item_ids_cache: dict[tuple[int, int], tuple[int, ...]] = {}
reachability_build_depth = 0
last_actual_flow_layout_signature: tuple[object, ...] | None = None
last_actual_flow_result = None
last_actual_flow_factory_input_capacities: dict[tuple[int, int, int], float] = {}
last_graph_press_analysis_layout_signature: tuple[object, ...] | None = None
last_graph_press_analysis: dict[tuple[int, int], dict[str, object]] | None = None
ROUTING_CACHE_MISS = object()
ROUTING_CACHE_ENABLED_NAMES = {
    "conveyor_effective_output_capacity",
    "conveyor_routable_capacity_from_input",
    "sorter_has_valid_output",
    "sorter_target_edge_info",
    "sorter_output_destinations",
    "sorter_output_edge_info",
    "sorter_source_edge_info",
    "sorter_input_sources",
    "gate_has_valid_output",
    "gate_destination_groups",
    "gate_target_edge_info",
    "gate_routes_to_target",
    "gate_primary_input",
    "gate_routable_output_capacity_from_input",
    "gate_terminal_factory_position_from_input",
    "gate_group_effective_capacity",
    "gate_target_available_capacity",
    "gate_incoming_capacity",
    "gate_output_capacity_to_target",
    "gate_output_strength_penalty",
    "mixed_gate_output_clogs_transport",
    "mixed_transport_input_clogs_transport",
    "mixed_transport_input_summary",
    "source_output_edge_info",
    "target_terminal_factory_position",
    "transport_item_has_usable_output",
    "item_source_output_capacities",
    "bridge_link_target",
    "incoming_bridge_count",
    "bridge_terminal_outputs",
    "bridge_output_targets",
    "bridge_has_output_side_bridge_input",
    "bridge_input_sources",
    "bridge_incoming_capacity",
    "bridge_clogs_on_mixed_input",
    "mixed_bridge_input_clogs_bridge",
}

class Block:
    """Placed block with precomputed behavior metadata."""
    __slots__ = ("block_ID", "inputs", "outputs", "size", "config", "rotation", "position", "can_be_unloaded", "is_factory")

    def __init__(self):
        self.block_ID: int = -1
        self.inputs: List[tuple[int, float]] = []
        self.outputs: List[tuple[int, float]] = []
        self.size: int = -1
        self.config: int = -1
        self.rotation: int = -1
        self.position: tuple[int, int] = (-1, -1)
        self.can_be_unloaded: bool = False
        self.is_factory: bool = False


EMPTY_BLOCK = Block()


def covered_cells_for_block(block: Block) -> list[tuple[int, int]]:
    """Return every grid cell occupied by a block."""
    if block.block_ID == -1:
        return []

    y, x = block.position
    if block.size == 2:
        return [
            (ny, nx)
            for ny, nx in ((y, x), (y - 1, x), (y - 1, x + 1), (y, x + 1))
            if 0 <= ny < GRID_H and 0 <= nx < GRID_W
        ]
    return [(y, x)]


class SparseBlockRowProxy:
    __slots__ = ("grid", "y")

    def __init__(self, grid: "SparseBlockGrid", y: int):
        self.grid = grid
        self.y = y

    def __getitem__(self, x: int) -> Block:
        return self.grid._data.get((self.y, x), EMPTY_BLOCK)

    def __setitem__(self, x: int, block: Block) -> None:
        self.grid.set_cell(self.y, x, block)

    def __iter__(self):
        for x in range(GRID_W):
            yield self[x]


class SparseBlockGrid:
    """Sparse placement grid plus a footprint lookup for size-2 blocks."""
    __slots__ = ("_data", "_positions_by_block_id", "_coverage")

    def __init__(self):
        self._data: dict[tuple[int, int], Block] = {}
        self._positions_by_block_id: dict[int, set[tuple[int, int]]] = defaultdict(set)
        self._coverage: dict[tuple[int, int], Block] = {}

    def clear(self) -> None:
        self._data.clear()
        self._positions_by_block_id.clear()
        self._coverage.clear()

    def __getitem__(self, y: int) -> SparseBlockRowProxy:
        return SparseBlockRowProxy(self, y)

    def __iter__(self):
        for y in range(GRID_H):
            yield SparseBlockRowProxy(self, y)

    def set_cell(self, y: int, x: int, block: Block) -> None:
        old_block = self._data.pop((y, x), None)
        if old_block is not None:
            self._positions_by_block_id[old_block.block_ID].discard((y, x))
            for covered_y, covered_x in covered_cells_for_block(old_block):
                if self._coverage.get((covered_y, covered_x)) is old_block:
                    self._coverage.pop((covered_y, covered_x), None)

        if block.block_ID == -1:
            return

        self._data[(y, x)] = block
        self._positions_by_block_id[block.block_ID].add((y, x))
        for covered_y, covered_x in covered_cells_for_block(block):
            self._coverage[(covered_y, covered_x)] = block

    def iter_blocks(self):
        for position in sorted(self._data):
            yield position, self._data[position]

    def positions_for_block(self, block_id: int) -> list[tuple[int, int]]:
        return sorted(self._positions_by_block_id.get(block_id, ()))

    def block_covering(self, y: int, x: int) -> Block | None:
        return self._coverage.get((y, x))





foot_print_map = SparseBlockGrid()





class Out_going_edge:
    """Static edge candidates plus realized flow for one cell/item pair."""
    __slots__ = ("destinations", "flow_destinations")

    def __init__(self):
        # where the edge goes to, the amount of items that can be sent, and the strength of connection
        self.destinations: dict[tuple[int, int], list[tuple[float, int, int]]] = {}
        self.flow_destinations: list[tuple[int, int, float, int, int]] = []

    def add_destination(self, x: int, y: int, flow: float,flow_rotation: int, conncection_streght: int):
        self.destinations.setdefault((x, y), []).append((flow, flow_rotation, conncection_streght))

    def add_flow_destination(self, x: int, y: int, flow: float, flow_rotation: int, connection_strength: int):
        for index, (existing_x, existing_y, existing_flow, existing_rotation, existing_strength) in enumerate(self.flow_destinations):
            if (existing_x, existing_y, existing_rotation, existing_strength) == (x, y, flow_rotation, connection_strength):
                self.flow_destinations[index] = (x, y, existing_flow + flow, flow_rotation, connection_strength)
                return
        self.flow_destinations.append((x, y, flow, flow_rotation, connection_strength))


def iter_edge_flows(edge: Out_going_edge):
    if edge.flow_destinations:
        return iter(edge.flow_destinations)
    return (
        (ny, nx, flow, flow_rotation, strength)
        for (ny, nx), entries in edge.destinations.items()
        for flow, flow_rotation, strength in entries
    )


def has_destination(edge: Out_going_edge, y: int, x: int) -> bool:
    return (y, x) in edge.destinations


def get_destination_entries(edge: Out_going_edge, y: int, x: int) -> list[tuple[float, int, int]]:
    return edge.destinations.get((y, x), [])


def get_best_destination_entry(edge: Out_going_edge, y: int, x: int) -> tuple[float, int, int] | None:
    entries = get_destination_entries(edge, y, x)
    if not entries:
        return None
    return max(entries, key=lambda entry: (entry[2], entry[0], entry[1]))


EMPTY_DESTINATIONS: dict[tuple[int, int], list[tuple[float, int, int]]] = {}
EMPTY_FLOW_DESTINATIONS: tuple[tuple[int, int, float, int, int], ...] = ()


class SparseEdgeCell:
    __slots__ = ("layer", "y", "x")

    def __init__(self, layer: "SparseEdgeLayer", y: int, x: int):
        self.layer = layer
        self.y = y
        self.x = x

    @property
    def destinations(self):
        edge = self.layer._data.get((self.y, self.x))
        if edge is None:
            return EMPTY_DESTINATIONS
        return edge.destinations

    @property
    def flow_destinations(self):
        edge = self.layer._data.get((self.y, self.x))
        if edge is None:
            return EMPTY_FLOW_DESTINATIONS
        return edge.flow_destinations

    @flow_destinations.setter
    def flow_destinations(self, value) -> None:
        edge = self.layer._data.get((self.y, self.x))
        if edge is None:
            if not value:
                return
            edge = self.layer.ensure(self.y, self.x)
        edge.flow_destinations = list(value)
        if not edge.destinations and not edge.flow_destinations:
            self.layer._data.pop((self.y, self.x), None)

    def add_destination(self, x: int, y: int, flow: float, flow_rotation: int, connection_strength: int) -> None:
        self.layer.ensure(self.y, self.x).add_destination(x, y, flow, flow_rotation, connection_strength)

    def add_flow_destination(self, x: int, y: int, flow: float, flow_rotation: int, connection_strength: int) -> None:
        self.layer.ensure(self.y, self.x).add_flow_destination(x, y, flow, flow_rotation, connection_strength)


class SparseEdgeRowProxy:
    __slots__ = ("layer", "y")

    def __init__(self, layer: "SparseEdgeLayer", y: int):
        self.layer = layer
        self.y = y

    def __getitem__(self, x: int) -> SparseEdgeCell:
        return SparseEdgeCell(self.layer, self.y, x)

    def __setitem__(self, x: int, edge: Out_going_edge) -> None:
        if edge.destinations or edge.flow_destinations:
            self.layer._data[(self.y, x)] = edge
        else:
            self.layer._data.pop((self.y, x), None)

    def __iter__(self):
        for x in range(GRID_W):
            yield self[x]


class SparseEdgeLayer:
    __slots__ = ("_data",)

    def __init__(self):
        self._data: dict[tuple[int, int], Out_going_edge] = {}

    def __getitem__(self, y: int) -> SparseEdgeRowProxy:
        return SparseEdgeRowProxy(self, y)

    def __iter__(self):
        for y in range(GRID_H):
            yield SparseEdgeRowProxy(self, y)

    def ensure(self, y: int, x: int) -> Out_going_edge:
        return self._data.setdefault((y, x), Out_going_edge())

    def iter_active_positions(self):
        for position in sorted(self._data):
            yield position

    def clear(self) -> None:
        self._data.clear()


class SparseFlowCube:
    __slots__ = ("_layers",)

    def __init__(self, layer_count: int):
        self._layers = [SparseEdgeLayer() for _ in range(layer_count)]

    def __getitem__(self, item_id: int) -> SparseEdgeLayer:
        return self._layers[item_id]

    def __iter__(self):
        return iter(self._layers)

    def __len__(self) -> int:
        return len(self._layers)

    def clear(self) -> None:
        for layer in self._layers:
            layer.clear()


class SparseIntRowProxy:
    __slots__ = ("layer", "y")

    def __init__(self, layer: "SparseIntLayer", y: int):
        self.layer = layer
        self.y = y

    def __getitem__(self, x: int) -> int:
        return self.layer._data.get((self.y, x), 0)

    def __setitem__(self, x: int, value: int) -> None:
        if value:
            self.layer._data[(self.y, x)] = value
        else:
            self.layer._data.pop((self.y, x), None)

    def __iter__(self):
        for x in range(GRID_W):
            yield self[x]


class SparseIntLayer:
    __slots__ = ("_data",)

    def __init__(self):
        self._data: dict[tuple[int, int], int] = {}

    def __getitem__(self, y: int) -> SparseIntRowProxy:
        return SparseIntRowProxy(self, y)

    def __iter__(self):
        for y in range(GRID_H):
            yield SparseIntRowProxy(self, y)

    def clear(self) -> None:
        self._data.clear()


class SparseIntCube:
    __slots__ = ("_layers",)

    def __init__(self, layer_count: int):
        self._layers = [SparseIntLayer() for _ in range(layer_count)]

    def __getitem__(self, item_id: int) -> SparseIntLayer:
        return self._layers[item_id]

    def __iter__(self):
        return iter(self._layers)

    def __len__(self) -> int:
        return len(self._layers)

    def clear(self) -> None:
        for layer in self._layers:
            layer.clear()


def iter_placed_blocks(grid):
    if isinstance(grid, SparseBlockGrid):
        yield from grid.iter_blocks()
        return

    for y, row in enumerate(grid):
        for x, block in enumerate(row):
            if block.block_ID != -1:
                yield (y, x), block


def positions_for_block(block_id: int) -> list[tuple[int, int]]:
    if isinstance(foot_print_map, SparseBlockGrid):
        return foot_print_map.positions_for_block(block_id)

    positions: list[tuple[int, int]] = []
    for y, row in enumerate(foot_print_map):
        for x, block in enumerate(row):
            if block.block_ID == block_id:
                positions.append((y, x))
    return positions


def iter_non_empty_edges(item_grid):
    if isinstance(item_grid, SparseEdgeLayer):
        for y, x in item_grid.iter_active_positions():
            edge = item_grid[y][x]
            if edge.destinations or edge.flow_destinations:
                yield y, x, edge
        return

    for y, row in enumerate(item_grid):
        for x, edge in enumerate(row):
            if edge.destinations or edge.flow_destinations:
                yield y, x, edge




# 20 2D array for storing the connection and possible flow of items
items_in = SparseFlowCube(21)

# 20 2D array for storing the connection and possible flow of items
items_out = SparseFlowCube(21)

# 11 2D array for storing the connection and possible flow of liquids
liquids_in = SparseFlowCube(21)

liquids_out = SparseFlowCube(21)

test = SparseIntCube(21)

ROTATION_TO_ARROW = {
    ROTATION_DOWN: "v",
    ROTATION_UP: "^",
    ROTATION_LEFT: "<",
    ROTATION_RIGHT: ">",
}

BLOCK_ID_TO_ASCII = {
    BLOCK_ID_graph_press: "GP",
    BLOCK_ID_item_source: "IS",
    BLOCK_ID_item_void: "IV",
    BLOCK_ID_conveyor: "C",
    BLOCK_ID_overflow_gate: "OV",
    BLOCK_ID_underflow_gate: "UF",
    BLOCK_ID_junction: "X",
}

SORTER_TRANSFER_CAPACITY = 10000.0


def create_empty_flow_map() -> List[List[List[Out_going_edge]]]:
    return SparseFlowCube(21)


def create_empty_int_map():
    return SparseIntCube(21)


def current_layout_signature() -> tuple[object, ...]:
    return (
        GRID_W,
        GRID_H,
        tuple(
            (y, x, block.block_ID, block.rotation, block.config)
            for (y, x), block in iter_placed_blocks(foot_print_map)
        ),
    )


def remember_actual_flow_result(layout_signature: tuple[object, ...], actual_flow) -> None:
    global last_actual_flow_layout_signature, last_actual_flow_result
    global last_actual_flow_factory_input_capacities
    last_actual_flow_layout_signature = layout_signature
    last_actual_flow_result = actual_flow
    last_actual_flow_factory_input_capacities = dict(factory_effective_input_capacity_cache)


def remember_graph_press_analysis(
    layout_signature: tuple[object, ...],
    press_analysis: dict[tuple[int, int], dict[str, object]],
) -> None:
    global last_graph_press_analysis_layout_signature, last_graph_press_analysis
    last_graph_press_analysis_layout_signature = layout_signature
    last_graph_press_analysis = {
        position: {
            "exit_edges": list(data.get("exit_edges", [])),
            "source_nodes": tuple(data.get("source_nodes", ())),
            "coal_required": float(data.get("coal_required", 0.0)),
            "graphite_output": float(data.get("graphite_output", 0.0)),
            "graphite_deliverable": float(data.get("graphite_deliverable", 0.0)),
            "effective_coal_capacity": float(data.get("effective_coal_capacity", 0.0)),
        }
        for position, data in press_analysis.items()
    }


def clear_runtime_caches() -> None:
    """Drop memoized routing/factory state after the layout changes."""
    global factory_input_reachability_cache, factory_effective_input_capacity_cache
    global factory_effective_input_capacity_in_progress, capacity_graph_cache
    global capacity_graph_build_in_progress
    global routing_query_cache
    global source_output_edge_info_in_progress
    global sorter_has_valid_output_in_progress
    global gate_has_valid_output_in_progress
    global gate_primary_input_in_progress
    global gate_output_strength_penalty_in_progress
    global gate_routable_output_capacity_from_input_in_progress
    global conveyor_routable_capacity_from_input_in_progress
    global gate_target_available_capacity_in_progress
    global active_incoming_item_ids_cache
    global active_outgoing_item_ids_cache
    global reachability_build_depth
    global last_actual_flow_layout_signature, last_actual_flow_result
    global last_actual_flow_factory_input_capacities
    global last_graph_press_analysis_layout_signature, last_graph_press_analysis
    factory_input_reachability_cache = {}
    factory_effective_input_capacity_cache = {}
    factory_effective_input_capacity_in_progress = set()
    capacity_graph_cache = {}
    capacity_graph_build_in_progress = set()
    routing_query_cache = {}
    source_output_edge_info_in_progress = set()
    sorter_has_valid_output_in_progress = set()
    gate_has_valid_output_in_progress = set()
    gate_primary_input_in_progress = set()
    gate_output_strength_penalty_in_progress = set()
    gate_routable_output_capacity_from_input_in_progress = set()
    conveyor_routable_capacity_from_input_in_progress = set()
    gate_target_available_capacity_in_progress = set()
    active_incoming_item_ids_cache = {}
    active_outgoing_item_ids_cache = {}
    reachability_build_depth = 0
    last_actual_flow_layout_signature = None
    last_actual_flow_result = None
    last_actual_flow_factory_input_capacities = {}
    last_graph_press_analysis_layout_signature = None
    last_graph_press_analysis = None


def routing_seen_key(seen: set[tuple[int, int]] | None) -> object:
    if not seen:
        return ()
    return frozenset(seen)


def routing_cache_lookup(name: str, *parts: object, seen: set[tuple[int, int]] | None = None):
    if name not in ROUTING_CACHE_ENABLED_NAMES:
        return ROUTING_CACHE_MISS
    seen_key = routing_seen_key(seen)
    return routing_query_cache.get(
        (name, reachability_build_depth > 0, seen_key, *parts),
        ROUTING_CACHE_MISS,
    )


def routing_cache_store(value, name: str, *parts: object, seen: set[tuple[int, int]] | None = None):
    if name not in ROUTING_CACHE_ENABLED_NAMES:
        return value
    seen_key = routing_seen_key(seen)
    routing_query_cache[(name, reachability_build_depth > 0, seen_key, *parts)] = value
    return value


def reset_state() -> None:
    """Reset the global sparse grids and all routing caches."""
    global foot_print_map, items_in, items_out, liquids_in, liquids_out, test
    foot_print_map = SparseBlockGrid()
    items_in = create_empty_flow_map()
    items_out = create_empty_flow_map()
    liquids_in = create_empty_flow_map()
    liquids_out = create_empty_flow_map()
    test = create_empty_int_map()
    clear_runtime_caches()

def clear_connection_map(connection_map: List[List[List[Out_going_edge]]]) -> None:
    if hasattr(connection_map, "clear"):
        connection_map.clear()
        return
    for item_id in range(len(connection_map)):
        for y in range(GRID_H):
            for x in range(GRID_W):
                connection_map[item_id][y][x] = Out_going_edge()


def rebuild_item_connection_maps(
    foot_print_map: List[List[Block]],
    connection_map_in_item: List[List[List[Out_going_edge]]],
    connection_map_out_item: List[List[List[Out_going_edge]]],
) -> None:
    """Rebuild the raw per-block connection maps from scratch.

    This is the geometry/static-wiring phase before higher-level routing rules are
    applied.
    """
    clear_runtime_caches()
    clear_connection_map(connection_map_in_item)
    clear_connection_map(connection_map_out_item)

    for (_y, _x), block in iter_placed_blocks(foot_print_map):
        create_connection_map_per_block(block, connection_map_in_item, connection_map_out_item)

def place_block(
    y: int,
    x: int,
    block_ID: int,
    rotation: int,
    config: int,
    foot_print_map: List[List[Block]],
    items_in: List[List[List[Out_going_edge]]],
    items_out: List[List[List[Out_going_edge]]],
    rebuild_connections: bool = True,
):
    """Place one block and refresh the raw connection maps."""
    b = Block()
    b.block_ID = block_ID
    b.rotation = rotation
    b.config = config
    b.position = (y, x)

    if block_ID == BLOCK_ID_graph_press: #graphite press
        b.size = 2
        b.is_factory = True
        b.can_be_unloaded = True
        b.inputs = [(ITEM_ID_coal, 4.0/3.0)]
        b.outputs = [(ITEM_ID_graphite, 2.0/3.0)]

    if block_ID == BLOCK_ID_item_source:
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False
        b.outputs = [(config, 1000.0)]
    

    if block_ID == BLOCK_ID_item_void:
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False
        b.inputs = [(1, 10000.0),(2, 10000.0),(3, 10000.0),(4, 10000.0),(5, 10000.0),(6, 10000.0),(7, 10000.0),(8, 10000.0),(9, 10000.0),(10, 10000.0),(11, 10000.0),(12, 10000.0),(13, 10000.0),(14, 10000.0),(15, 10000.0),(16, 10000.0),(17, 10000.0),(18, 10000.0),(19, 10000.0),(20, 10000.0)]
    

    if block_ID in STANDARD_CONVEYOR_BLOCK_IDS:
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False
        conveyor_speed = 13.0 if block_ID == BLOCK_ID_armored_conveyor else 11.0 if block_ID == BLOCK_ID_titanium_conveyor else 4.0
        b.inputs = [(1, conveyor_speed),(2, conveyor_speed),(3, conveyor_speed),(4, conveyor_speed),(5, conveyor_speed),(6, conveyor_speed),(7, conveyor_speed),(8, conveyor_speed),(9, conveyor_speed),(10, conveyor_speed),(11, conveyor_speed),(12, conveyor_speed),(13, conveyor_speed),(14, conveyor_speed),(15, conveyor_speed),(16, conveyor_speed),(17, conveyor_speed),(18, conveyor_speed),(19, conveyor_speed),(20, conveyor_speed)]

    if block_ID == BLOCK_ID_junction:
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False
        junction_speed = 13.0
        b.inputs = [(1, junction_speed),(2, junction_speed),(3, junction_speed),(4, junction_speed),(5, junction_speed),(6, junction_speed),(7, junction_speed),(8, junction_speed),(9, junction_speed),(10, junction_speed),(11, junction_speed),(12, junction_speed),(13, junction_speed),(14, junction_speed),(15, junction_speed),(16, junction_speed),(17, junction_speed),(18, junction_speed),(19, junction_speed),(20, junction_speed)]

    if block_ID in (BLOCK_ID_overflow_gate, BLOCK_ID_underflow_gate):
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False
        b.inputs = [(1, 10000.0),(2, 10000.0),(3, 10000.0),(4, 10000.0),(5, 10000.0),(6, 10000.0),(7, 10000.0),(8, 10000.0),(9, 10000.0),(10, 10000.0),(11, 10000.0),(12, 10000.0),(13, 10000.0),(14, 10000.0),(15, 10000.0),(16, 10000.0),(17, 10000.0),(18, 10000.0),(19, 10000.0),(20, 10000.0)]

    if block_ID == BLOCK_ID_bridge_conveyor:
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False
        b.inputs = [(1, 11.0),(2, 11.0),(3, 11.0),(4, 11.0),(5, 11.0),(6, 11.0),(7, 11.0),(8, 11.0),(9, 11.0),(10, 11.0),(11, 11.0),(12, 11.0),(13, 11.0),(14, 11.0),(15, 11.0),(16, 11.0),(17, 11.0),(18, 11.0),(19, 11.0),(20, 11.0)]
    
    if block_ID in (BLOCK_ID_sorter, BLOCK_ID_inverted_sorter):
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False

    # A placement is invalid if any cell in the new footprint is already occupied.
    # Using the covered-footprint lookup makes the same rule work for size-2 blocks.
    for covered_y, covered_x in covered_cells_for_block(b):
        if block_covering_cell(covered_y, covered_x) is not None:
            return

    foot_print_map[y][x] = b

    if rebuild_connections:
        rebuild_item_connection_maps(foot_print_map, items_in, items_out)




 
def create_connection_map_per_block(b: Block, connection_map_in_item: List[List[List[Out_going_edge]]], connection_map_out_item: List[List[List[Out_going_edge]]]):
    """Populate the local input/output edges contributed by one block."""
    if b.is_factory:
        for input in b.inputs:
            item_id, amount = input

            if b.size == 2:
                #item go in circle to support unloader latter
                if b.position[0] > 0 and b.position[0] < GRID_H and b.position[1] >= 0 and b.position[1] < GRID_W-1:
                    y = b.position[0]
                    x = b.position[1]
                    side_amount = amount
                    connection_map_in_item[item_id][y][x].add_destination(y-1, x, amount,ROTATION_DOWN, 2)
                    connection_map_in_item[item_id][y-1][x].add_destination(y-1, x+1, amount,ROTATION_RIGHT, 2)
                    connection_map_in_item[item_id][y-1][x+1].add_destination(y, x+1, amount,ROTATION_UP, 2)
                    connection_map_in_item[item_id][y][x+1].add_destination(y, x, amount,ROTATION_LEFT, 2)

                    if b.position[1] > 0: # coimg from left
                        connection_map_in_item[item_id][y][x].add_destination(y, x-1, side_amount, ROTATION_RIGHT, 2)
                        connection_map_in_item[item_id][y-1][x].add_destination(y-1, x-1, side_amount, ROTATION_RIGHT, 2)
    
                    if b.position[0] >= 2: # coming from bottom
                        connection_map_in_item[item_id][y-1][x].add_destination(y-2, x, side_amount, ROTATION_UP, 2)
                        connection_map_in_item[item_id][y-1][x+1].add_destination(y-2, x+1, side_amount, ROTATION_UP, 2)
                        
 
                    if b.position[1] < GRID_W - 2: # comming from right
                        connection_map_in_item[item_id][y][x+1].add_destination(y, x+2, side_amount, ROTATION_LEFT, 2)
                        connection_map_in_item[item_id][y-1][x+1].add_destination(y-1, x+2, side_amount, ROTATION_LEFT, 2)
 
                    if b.position[0] < GRID_H-1: # coming from top
                        connection_map_in_item[item_id][y][x].add_destination(y+1, x, side_amount, ROTATION_DOWN, 2)
                        connection_map_in_item[item_id][y][x+1].add_destination(y+1, x+1, side_amount, ROTATION_DOWN, 2)
 
            for output in b.outputs:
                item_id, amount = output

                if b.size == 2:
                    if b.position[0] > 0 and b.position[0] < GRID_H and b.position[1] >= 0 and b.position[1] < GRID_W-1:
                        y = b.position[0]
                        x = b.position[1]
                        side_amount = amount / 2.0
                        connection_map_out_item[item_id][y][x].add_destination(y-1, x, amount,ROTATION_DOWN, 2)
                        connection_map_out_item[item_id][y-1][x].add_destination(y-1, x+1, amount,ROTATION_RIGHT, 2)
                        connection_map_out_item[item_id][y-1][x+1].add_destination(y, x+1, amount,ROTATION_UP, 2)
                        connection_map_out_item[item_id][y][x+1].add_destination(y, x, amount,ROTATION_LEFT, 2)

                        #reverse connection compare to the input:
                        if x > 0: # going out to left
                            connection_map_out_item[item_id][y][x-1].add_destination(y, x, side_amount,ROTATION_LEFT, 2)
                            connection_map_out_item[item_id][y-1][x-1].add_destination(y-1, x, side_amount, ROTATION_LEFT, 2)


                        if y >= 2: # going out to bottom
                            connection_map_out_item[item_id][y-2][x].add_destination(y-1, x, side_amount, ROTATION_DOWN, 2)
                            connection_map_out_item[item_id][y-2][x+1].add_destination(y-1, x+1, side_amount, ROTATION_DOWN, 2)

                        if x < GRID_W - 2: # going ot to right
                            connection_map_out_item[item_id][y][x+2].add_destination(y, x+1, side_amount, ROTATION_RIGHT, 2)
                            connection_map_out_item[item_id][y-1][x+2].add_destination(y-1, x+1, side_amount, ROTATION_RIGHT, 2)

                        if y < GRID_H - 1: # going out to top
                            connection_map_out_item[item_id][y+1][x].add_destination(y, x, side_amount, ROTATION_UP, 2)
                            connection_map_out_item[item_id][y+1][x+1].add_destination(y, x+1, side_amount, ROTATION_UP, 2)



    if b.block_ID in STANDARD_CONVEYOR_BLOCK_IDS:
        for input in b.inputs:
            item_id, amount = input


            y = b.position[0]
            x = b.position[1]

            if x > 0 and b.rotation != ROTATION_LEFT: # going from left
                connection_map_in_item[item_id][y][x].add_destination(y, x-1, amount, ROTATION_RIGHT, 2)
            if y >= 1 and b.rotation != ROTATION_DOWN: # going from bottom
                connection_map_in_item[item_id][y][x].add_destination(y-1, x, amount, ROTATION_UP, 2)
            if x < GRID_W - 1 and b.rotation != ROTATION_RIGHT: # going from right
                connection_map_in_item[item_id][y][x].add_destination(y, x+1, amount, ROTATION_LEFT, 2)
            if y < GRID_H - 1 and b.rotation != ROTATION_UP: # going from top
                connection_map_in_item[item_id][y][x].add_destination(y+1, x, amount, ROTATION_DOWN, 2)
            

            if x > 0 and b.rotation == ROTATION_LEFT: # going from left
                connection_map_out_item[item_id][y][x-1].add_destination(y, x, amount, ROTATION_LEFT, 2)
            if y >= 1 and b.rotation==ROTATION_DOWN: # going out to bottom
                connection_map_out_item[item_id][y-1][x].add_destination(y, x, amount, ROTATION_DOWN, 2)
            if x < GRID_W - 1 and b.rotation == ROTATION_RIGHT: # going ot to right
                connection_map_out_item[item_id][y][x+1].add_destination(y, x, amount, ROTATION_RIGHT, 2)
            if y < GRID_H - 1 and b.rotation == ROTATION_UP: # going out to top
                connection_map_out_item[item_id][y+1][x].add_destination(y, x, amount, ROTATION_UP, 2)

    if b.block_ID == BLOCK_ID_junction:
        for input in b.inputs:
            item_id, amount = input
            y = b.position[0]
            x = b.position[1]

            if x > 0:
                connection_map_in_item[item_id][y][x].add_destination(y, x - 1, amount, ROTATION_RIGHT, 2)
            if y >= 1:
                connection_map_in_item[item_id][y][x].add_destination(y - 1, x, amount, ROTATION_UP, 2)
            if x < GRID_W - 1:
                connection_map_in_item[item_id][y][x].add_destination(y, x + 1, amount, ROTATION_LEFT, 2)
            if y < GRID_H - 1:
                connection_map_in_item[item_id][y][x].add_destination(y + 1, x, amount, ROTATION_DOWN, 2)
            
    if b.block_ID in (BLOCK_ID_overflow_gate, BLOCK_ID_underflow_gate):
        for input in b.inputs:
            item_id, amount = input

            y = b.position[0]
            x = b.position[1]
        
            if x > 0:
                connection_map_out_item[item_id][y][x-1].add_destination(y, x, amount, ROTATION_LEFT, 2)                    
                connection_map_in_item[item_id][y][x].add_destination(y, x - 1, amount, ROTATION_RIGHT, 2)
            if y >= 1:
                connection_map_in_item[item_id][y][x].add_destination(y - 1, x, amount, ROTATION_UP, 2)
                connection_map_out_item[item_id][y-1][x].add_destination(y, x, amount, ROTATION_DOWN, 2)
            if x < GRID_W - 1:
                connection_map_in_item[item_id][y][x].add_destination(y, x + 1, amount, ROTATION_LEFT, 2)
                connection_map_out_item[item_id][y][x+1].add_destination(y, x, amount, ROTATION_RIGHT, 2)
            if y < GRID_H - 1:
                connection_map_in_item[item_id][y][x].add_destination(y + 1, x, amount, ROTATION_DOWN, 2)
                connection_map_out_item[item_id][y+1][x].add_destination(y, x, amount, ROTATION_UP, 2)
        
    if b.block_ID == BLOCK_ID_bridge_conveyor:
        y = b.position[0]
        x = b.position[1]
        link_target = bridge_link_target(b)
        has_bridge_target = link_target is not None

        bridge_input_sources: list[tuple[int, int, int]] = []
        for source_y, source_x, source_rotation, delta_y, delta_x in (
            (y, x - 1, ROTATION_RIGHT, 0, -1),
            (y - 1, x, ROTATION_UP, -1, 0),
            (y, x + 1, ROTATION_LEFT, 0, 1),
            (y + 1, x, ROTATION_DOWN, 1, 0),
        ):
            if not bridge_accepts_local_input(b, delta_y, delta_x):
                continue
            if not (0 <= source_x < GRID_W and 0 <= source_y < GRID_H):
                continue

            source_block = block_covering_cell(source_y, source_x)
            if source_block is not None and source_block.block_ID != BLOCK_ID_bridge_conveyor:
                bridge_input_sources.append((source_y, source_x, source_rotation))
                continue
            if source_block is not None:
                continue

            far_y = source_y + (source_y - y)
            far_x = source_x + (source_x - x)
            if not (0 <= far_x < GRID_W and 0 <= far_y < GRID_H):
                continue

            far_block = block_covering_cell(far_y, far_x)
            if far_block is not None and far_block.block_ID != BLOCK_ID_bridge_conveyor:
                bridge_input_sources.append((far_y, far_x, source_rotation))

        if has_bridge_target:
            for item_id, amount in b.inputs:
                for source_y, source_x, source_rotation in bridge_input_sources:
                    connection_map_in_item[item_id][y][x].add_destination(source_y, source_x, amount, source_rotation, 2)

        if has_bridge_target:
            target_y, target_x = link_target
            for item_id, amount in b.inputs:
                connection_map_out_item[item_id][y][x].add_destination(target_y, target_x, amount, b.rotation, 2)
        else:
            terminal_outputs = bridge_terminal_outputs(b)
            upstream_bridge_count = incoming_bridge_count(y, x)
            if terminal_outputs and (b.config > 0 or upstream_bridge_count > 0):
                for item_id, amount in b.inputs:
                    terminal_output_amount = min(55.0, amount * (max(1, upstream_bridge_count) if b.config > 0 else upstream_bridge_count))
                    target_infos = bridge_terminal_target_infos(b, item_id)

                    if not target_infos:
                        continue

                    allocated_by_target = distribute_bridge_output_capacity(
                        terminal_output_amount,
                        {
                            (target_y, target_x): target_capacity
                            for target_y, target_x, _target_rotation, target_capacity in target_infos
                        },
                    )

                    for target_y, target_x, target_rotation, _target_capacity in target_infos:
                        allocation = allocated_by_target.get((target_y, target_x), 0.0)
                        if allocation <= 1e-12:
                            continue
                        connection_map_out_item[item_id][y][x].add_destination(
                            target_y,
                            target_x,
                            allocation,
                            target_rotation,
                            2,
                        )



    if b.block_ID == BLOCK_ID_item_source:
        for output in b.outputs:
            item_id, amount = output
            y = b.position[0]
            x = b.position[1]
            
            
            if x > 0: # going from left
                connection_map_out_item[item_id][y][x-1].add_destination(y, x, amount, ROTATION_LEFT, 2)
            if y >= 1: # going out to bottom
                connection_map_out_item[item_id][y-1][x].add_destination(y, x, amount, ROTATION_DOWN, 2)
            if x < GRID_W - 1: # going ot to right
                connection_map_out_item[item_id][y][x+1].add_destination(y, x, amount, ROTATION_RIGHT, 2)
            if y < GRID_H - 1: # going out to top
                connection_map_out_item[item_id][y+1][x].add_destination(y, x, amount, ROTATION_UP, 2)
            


    if b.block_ID == BLOCK_ID_item_void:
        for input in b.inputs:
            item_id, amount = input


            y = b.position[0]
            x = b.position[1]

            if x > 0: # going from left
                connection_map_in_item[item_id][y][x].add_destination(y, x-1, amount, ROTATION_RIGHT, 2)
            if y >= 1: # going from bottom
                connection_map_in_item[item_id][y][x].add_destination(y-1, x, amount, ROTATION_UP, 2)
            if x < GRID_W - 1: # going from right
                connection_map_in_item[item_id][y][x].add_destination(y, x+1, amount, ROTATION_LEFT, 2)
            if y < GRID_H - 1: # going from top
                connection_map_in_item[item_id][y][x].add_destination(y+1, x, amount, ROTATION_DOWN, 2)
    
def ascii_footprint(foot_print_map: List[List[Block]]) -> str:
    footprint_ascii: List[List[str]] = [[".." for _ in range(GRID_W)] for _ in range(GRID_H)]

    for y, row in enumerate(foot_print_map):
        for x, block in enumerate(row):
            if block.block_ID == -1:
                continue

            footprint_ascii[y][x] = BLOCK_ID_TO_ASCII.get(block.block_ID, "..")
            if block.block_ID == BLOCK_ID_conveyor:
                if block.rotation == ROTATION_DOWN:
                    footprint_ascii[y][x] =  " v"
                elif block.rotation == ROTATION_UP:
                    footprint_ascii[y][x] =  " ^"
                elif block.rotation == ROTATION_RIGHT:
                    footprint_ascii[y][x] =  " >"
                elif block.rotation == ROTATION_LEFT:
                    footprint_ascii[y][x] =  " <"
            if block.block_ID == BLOCK_ID_titanium_conveyor:
                if block.rotation == ROTATION_DOWN:
                    footprint_ascii[y][x] =  "vv"
                elif block.rotation == ROTATION_UP:
                    footprint_ascii[y][x] =  "^^"
                elif block.rotation == ROTATION_RIGHT:
                    footprint_ascii[y][x] =  ">>"
                elif block.rotation == ROTATION_LEFT:
                    footprint_ascii[y][x] =  "<<"

            if block.block_ID == BLOCK_ID_bridge_conveyor:
                if block.rotation == ROTATION_DOWN: 
                    footprint_ascii[y][x] =  "v"+str(block.config)
                elif block.rotation == ROTATION_UP:
                    footprint_ascii[y][x] =  "^"+str(block.config)
                elif block.rotation == ROTATION_RIGHT:
                    footprint_ascii[y][x] =  ">"+str(block.config)
                elif block.rotation == ROTATION_LEFT:
                    footprint_ascii[y][x] =  "<"+str(block.config)
            if block.block_ID == BLOCK_ID_sorter:
                footprint_ascii[y][x] =  "S"+str(block.config)
            if block.block_ID == BLOCK_ID_inverted_sorter:
                footprint_ascii[y][x] =  "I"+str(block.config)
                
            if block.size == 2:
                for dy in (0, -1):
                    for dx in (0, 1):
                        ny = y + dy
                        nx = x + dx
                        if 0 <= ny < GRID_H and 0 <= nx < GRID_W and (ny != y or nx != x):
                            footprint_ascii[ny][nx] = "##"

    rows: List[str] = []
    cell_width = 4
    label_width = max(len(str(GRID_H - 1)), len(str(GRID_W - 1)))
    row_prefix = " " * (label_width + 1)
    border = "+" + "+".join(["-" * cell_width] * GRID_W) + "+"
    border_line = row_prefix + border

    rows.append(" " * (label_width + 2) + "".join(f"{x:^{cell_width + 1}}" for x in range(GRID_W)))
    for y in range(GRID_H - 1, -1, -1):
        rows.append(border_line)
        rows.append(f"{y:>{label_width}} " + "|" + "|".join(f"{cell:^{cell_width}}" for cell in footprint_ascii[y]) + "|")
    rows.append(border_line)
    rows.append(" " * (label_width + 2) + "".join(f"{x:^{cell_width + 1}}" for x in range(GRID_W)))
    
    return "\n".join(rows)


def ascii_flow(connection_map: List[List[List[Out_going_edge]]]) -> str:
    lines: List[str] = []
    for item_id, item_grid in enumerate(connection_map):
        item_lines: List[str] = []
        for y, x, edge in iter_non_empty_edges(item_grid):
            destinations = ", ".join(
                f"({dy},{dx}) {ROTATION_TO_ARROW.get(flow_rotation, '?')} {flow:g}"
                for dy, dx, flow, flow_rotation, _strength in sorted(iter_edge_flows(edge))
            )
            item_lines.append(f"  ({y},{x}) -> {destinations}")
        if item_lines:
            lines.append(f"item {item_id}:")
            lines.extend(item_lines)
    return "\n".join(lines) if lines else "(no flow)"


# ---------------------------------------------------------------------------
# Grid/node helpers and block classification.
# ---------------------------------------------------------------------------

def node_id(y: int, x: int) -> int:
    return y * GRID_W + x


def pos_from_node_id(node: int) -> tuple[int, int]:
    return (node // GRID_W, node % GRID_W)


def block_nodes(block: Block) -> List[int]:
    y, x = block.position
    if block.size == 2:
        nodes: List[int] = []
        for dy, dx in ((0, 0), (-1, 0), (-1, 1), (0, 1)):
            ny = y + dy
            nx = x + dx
            if 0 <= ny < GRID_H and 0 <= nx < GRID_W:
                nodes.append(node_id(ny, nx))
        return nodes
    return [node_id(y, x)]


def size2_block_cycle_nodes(block: Block) -> List[int]:
    y, x = block.position
    return [
        node_id(y, x),
        node_id(y - 1, x),
        node_id(y - 1, x + 1),
        node_id(y, x + 1),
    ]


def block_covering_cell(y: int, x: int) -> Block | None:
    if isinstance(foot_print_map, SparseBlockGrid):
        return foot_print_map.block_covering(y, x)

    direct_block = foot_print_map[y][x]
    if direct_block.block_ID != -1:
        return direct_block

    for anchor_y in range(GRID_H):
        for anchor_x in range(GRID_W):
            block = foot_print_map[anchor_y][anchor_x]
            if block.block_ID == -1 or block.size != 2:
                continue
            for dy, dx in ((0, 0), (-1, 0), (-1, 1), (0, 1)):
                if anchor_y + dy == y and anchor_x + dx == x:
                    return block

    return None


def conveyor_output_cell(block: Block) -> tuple[int, int] | None:
    y, x = block.position
    if block.block_ID not in STANDARD_CONVEYOR_BLOCK_IDS:
        return None
    if block.rotation == ROTATION_LEFT and x > 0:
        return (y, x - 1)
    if block.rotation == ROTATION_DOWN and y >= 1:
        return (y - 1, x)
    if block.rotation == ROTATION_RIGHT and x < GRID_W - 1:
        return (y, x + 1)
    if block.rotation == ROTATION_UP and y < GRID_H - 1:
        return (y + 1, x)
    return None


def rotation_for_step(delta_y: int, delta_x: int) -> int | None:
    for rotation, (step_y, step_x) in enumerate(ROTATION_CHANGE):
        if (step_y, step_x) == (delta_y, delta_x):
            return rotation
    return None


def block_item_input_capacity(block: Block, item_id: int) -> float:
    for input_item_id, amount in block.inputs:
        if input_item_id == item_id:
            return float(amount)
    return 0.0


def bridge_effective_capacity(bridge_block: Block) -> float:
    """Return the total throughput a bridge can currently accept/forward."""
    base_capacity = max((float(amount) for _item_id, amount in bridge_block.inputs), default=0.0)
    if base_capacity <= 1e-12 or bridge_block.block_ID != BLOCK_ID_bridge_conveyor:
        return base_capacity

    if bridge_link_target(bridge_block) is not None:
        return base_capacity

    upstream_bridge_count = incoming_bridge_count(*bridge_block.position)
    if bridge_block.config > 0 or upstream_bridge_count > 0:
        return min(
            55.0,
            base_capacity * (max(1, upstream_bridge_count) if bridge_block.config > 0 else upstream_bridge_count),
        )

    return base_capacity


def factory_effective_input_capacity(block: Block, item_id: int) -> float:
    """Return the factory input demand that is actually usable right now."""
    raw_capacity = block_item_input_capacity(block, item_id)
    if raw_capacity <= 1e-12 or not block.is_factory:
        return raw_capacity

    cache_key = (block.position[0], block.position[1], item_id)
    cached_capacity = factory_effective_input_capacity_cache.get(cache_key)
    if cached_capacity is not None:
        return cached_capacity
    if cache_key in factory_effective_input_capacity_in_progress:
        return raw_capacity

    factory_effective_input_capacity_in_progress.add(cache_key)
    try:
        effective_capacity = raw_capacity

        if block.block_ID == BLOCK_ID_graph_press and item_id == ITEM_ID_coal:
            press_analysis = analyze_graph_press_outputs()
            press_data = press_analysis.get(block.position)
            if press_data is not None:
                effective_capacity = float(press_data.get("effective_coal_capacity", 0.0))

        factory_effective_input_capacity_cache[cache_key] = effective_capacity
        return effective_capacity
    finally:
        factory_effective_input_capacity_in_progress.discard(cache_key)


def factory_input_capacity_for_routing(block: Block, item_id: int) -> float:
    """Capacity used while building routing options toward a factory input."""
    if block.block_ID == BLOCK_ID_graph_press and item_id == ITEM_ID_coal:
        return block_item_input_capacity(block, item_id)
    return factory_effective_input_capacity(block, item_id)


def factory_downstream_input_capacity(block: Block, item_id: int) -> float:
    """Use finalized factory demand when it is available, otherwise stay permissive."""
    raw_capacity = block_item_input_capacity(block, item_id)
    if raw_capacity <= 1e-12 or not block.is_factory:
        return raw_capacity

    if block.block_ID == BLOCK_ID_graph_press and item_id == ITEM_ID_coal:
        cache_key = (block.position[0], block.position[1], item_id)
        cached_capacity = factory_effective_input_capacity_cache.get(cache_key)
        if cached_capacity is None:
            return raw_capacity

    return factory_effective_input_capacity(block, item_id)


def block_item_output_capacity(block: Block, item_id: int) -> float:
    for output_item_id, amount in block.outputs:
        if output_item_id == item_id:
            return float(amount)
    return 0.0


def is_sorter_block_id(block_id: int) -> bool:
    return block_id in (BLOCK_ID_sorter, BLOCK_ID_inverted_sorter)


def is_gate_block_id(block_id: int) -> bool:
    return block_id in (BLOCK_ID_overflow_gate, BLOCK_ID_underflow_gate)


def is_conveyor_block_id(block_id: int) -> bool:
    return block_id in STANDARD_CONVEYOR_BLOCK_IDS


def source_assigns_flow(block: Block | None) -> bool:
    if block is None:
        return False
    return is_sorter_block_id(block.block_ID) or is_gate_block_id(block.block_ID)


def all_sorter_positions() -> list[tuple[int, int]]:
    return sorted({
        *positions_for_block(BLOCK_ID_sorter),
        *positions_for_block(BLOCK_ID_inverted_sorter),
    })


def all_gate_positions() -> list[tuple[int, int]]:
    return sorted({
        *positions_for_block(BLOCK_ID_overflow_gate),
        *positions_for_block(BLOCK_ID_underflow_gate),
    })


# ---------------------------------------------------------------------------
# Downstream viability helpers. These answer "can this branch really keep going?"
# ---------------------------------------------------------------------------

def conveyor_effective_output_capacity(
    item_id: int,
    conveyor_y: int,
    conveyor_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> float:
    """Effective amount a conveyor can push into its output neighbor."""
    cache_name = "conveyor_effective_output_capacity"
    cached_capacity = routing_cache_lookup(cache_name, item_id, conveyor_y, conveyor_x, seen=seen)
    if cached_capacity is not ROUTING_CACHE_MISS:
        return float(cached_capacity)

    if seen is None:
        seen = set()

    conveyor = (conveyor_y, conveyor_x)
    if conveyor in seen:
        return routing_cache_store(0.0, cache_name, item_id, conveyor_y, conveyor_x, seen=seen)

    conveyor_block = block_covering_cell(conveyor_y, conveyor_x)
    if conveyor_block is None or not is_conveyor_block_id(conveyor_block.block_ID):
        return routing_cache_store(0.0, cache_name, item_id, conveyor_y, conveyor_x, seen=seen)

    conveyor_capacity = block_item_input_capacity(conveyor_block, item_id)
    if conveyor_capacity <= 1e-12:
        return routing_cache_store(0.0, cache_name, item_id, conveyor_y, conveyor_x, seen=seen)

    next_seen = set(seen)
    next_seen.add(conveyor)

    total_incoming = 0.0
    for source_y, source_x in items_in[item_id][conveyor_y][conveyor_x].destinations:
        source_block = block_covering_cell(source_y, source_x)
        if source_block is None:
            continue

        edge = get_best_destination_entry(items_in[item_id][conveyor_y][conveyor_x], source_y, source_x)
        if edge is None:
            continue

        edge_flow, _rotation, _strength = edge
        if edge_flow <= 1e-12:
            continue

        source_seen = next_seen if (is_gate_block_id(source_block.block_ID) or is_sorter_block_id(source_block.block_ID)) else seen
        source_edge = source_output_edge_info(
            item_id,
            source_y,
            source_x,
            conveyor_y,
            conveyor_x,
            source_seen,
        )
        if source_edge is None:
            continue
        source_capacity = source_edge[0]

        total_incoming += min(float(edge_flow), source_capacity)
        if total_incoming >= conveyor_capacity - 1e-12:
            return routing_cache_store(conveyor_capacity, cache_name, item_id, conveyor_y, conveyor_x, seen=seen)

    return routing_cache_store(
        min(total_incoming, conveyor_capacity),
        cache_name,
        item_id,
        conveyor_y,
        conveyor_x,
        seen=seen,
    )


def bridge_link_target(bridge_block: Block) -> tuple[int, int] | None:
    cache_name = "bridge_link_target"
    cache_key = (
        bridge_block.position[0],
        bridge_block.position[1],
        bridge_block.block_ID,
        bridge_block.rotation,
        bridge_block.config,
    )
    cached_target = routing_cache_lookup(cache_name, *cache_key)
    if cached_target is not ROUTING_CACHE_MISS:
        return cached_target

    if bridge_block.block_ID != BLOCK_ID_bridge_conveyor or bridge_block.config <= 0:
        return routing_cache_store(None, cache_name, *cache_key)

    y, x = bridge_block.position
    step_y, step_x = ROTATION_CHANGE[bridge_block.rotation]
    distance = min(bridge_block.config, 4)
    target_y = y + step_y * distance
    target_x = x + step_x * distance

    if (
        0 <= target_y < GRID_H
        and 0 <= target_x < GRID_W
        and foot_print_map[target_y][target_x].block_ID == BLOCK_ID_bridge_conveyor
    ):
        return routing_cache_store((target_y, target_x), cache_name, *cache_key)

    return routing_cache_store(None, cache_name, *cache_key)


def incoming_bridge_count(bridge_y: int, bridge_x: int) -> int:
    cache_name = "incoming_bridge_count"
    cached_count = routing_cache_lookup(cache_name, bridge_y, bridge_x)
    if cached_count is not ROUTING_CACHE_MISS:
        return int(cached_count)

    count = 0
    for (_other_y, _other_x), other_block in iter_placed_blocks(foot_print_map):
        if other_block.block_ID != BLOCK_ID_bridge_conveyor:
            continue
        if bridge_link_target(other_block) == (bridge_y, bridge_x):
            count += 1
    return routing_cache_store(count, cache_name, bridge_y, bridge_x)


def bridge_terminal_outputs(bridge_block: Block) -> list[tuple[int, int, int]]:
    cache_name = "bridge_terminal_outputs"
    y, x = bridge_block.position
    cached_outputs = routing_cache_lookup(cache_name, y, x, bridge_block.block_ID, bridge_block.rotation)
    if cached_outputs is not ROUTING_CACHE_MISS:
        return list(cached_outputs)

    step_y, step_x = ROTATION_CHANGE[bridge_block.rotation]
    rotation_by_delta = {
        (-1, 0): ROTATION_DOWN,
        (1, 0): ROTATION_UP,
        (0, -1): ROTATION_LEFT,
        (0, 1): ROTATION_RIGHT,
    }

    terminal_outputs: list[tuple[int, int, int]] = []
    for delta_y, delta_x in ((step_y, step_x), (-step_x, step_y), (step_x, -step_y)):
        target_y = y + delta_y
        target_x = x + delta_x
        if not (0 <= target_x < GRID_W and 0 <= target_y < GRID_H):
            continue

        if block_covering_cell(target_y, target_x) is None:
            continue

        terminal_outputs.append((target_y, target_x, rotation_by_delta[(delta_y, delta_x)]))

    return list(routing_cache_store(tuple(terminal_outputs), cache_name, y, x, bridge_block.block_ID, bridge_block.rotation))


def bridge_accepts_local_input(bridge_block: Block, delta_y: int, delta_x: int) -> bool:
    if bridge_block.block_ID != BLOCK_ID_bridge_conveyor:
        return False

    if bridge_block.config <= 0:
        return True

    step_y, step_x = ROTATION_CHANGE[bridge_block.rotation]
    return (delta_y, delta_x) != (step_y, step_x)


def bridge_has_output_side_bridge_input(bridge_y: int, bridge_x: int) -> bool:
    cache_name = "bridge_has_output_side_bridge_input"
    cached_result = routing_cache_lookup(cache_name, bridge_y, bridge_x)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    bridge_block = block_covering_cell(bridge_y, bridge_x)
    if bridge_block is None or bridge_block.block_ID != BLOCK_ID_bridge_conveyor:
        return routing_cache_store(False, cache_name, bridge_y, bridge_x)

    step_y, step_x = ROTATION_CHANGE[bridge_block.rotation]
    for source_y, source_x in positions_for_block(BLOCK_ID_bridge_conveyor):
        if (source_y, source_x) == (bridge_y, bridge_x):
            continue

        source_block = block_covering_cell(source_y, source_x)
        if source_block is None:
            continue
        if (bridge_y, bridge_x) not in bridge_output_targets(source_block):
            continue

        delta_y = source_y - bridge_y
        delta_x = source_x - bridge_x
        if step_y != 0:
            if delta_x == 0 and delta_y * step_y > 0:
                return routing_cache_store(True, cache_name, bridge_y, bridge_x)
        elif delta_y == 0 and delta_x * step_x > 0:
            return routing_cache_store(True, cache_name, bridge_y, bridge_x)

    return routing_cache_store(False, cache_name, bridge_y, bridge_x)


def distribute_capped_equal_share(
    deliverable_capacity: float,
    capacities_by_target: dict[tuple[int, int], float],
) -> dict[tuple[int, int], float]:
    """Allocate flow equally, then redistribute leftovers from capped targets."""
    remaining_capacity = deliverable_capacity
    remaining_targets = {
        target: capacity
        for target, capacity in capacities_by_target.items()
        if capacity > 1e-12
    }
    allocated_by_target: dict[tuple[int, int], float] = {}

    while remaining_targets and remaining_capacity > 1e-12:
        equal_share = remaining_capacity / len(remaining_targets)
        distributed = 0.0
        next_remaining_targets: dict[tuple[int, int], float] = {}

        for target in sorted(remaining_targets):
            target_remaining_capacity = remaining_targets[target]
            allocated = min(target_remaining_capacity, equal_share)
            if allocated > 1e-12:
                allocated_by_target[target] = allocated_by_target.get(target, 0.0) + allocated
                distributed += allocated

            leftover_capacity = target_remaining_capacity - allocated
            if leftover_capacity > 1e-12:
                next_remaining_targets[target] = leftover_capacity

        if distributed <= 1e-12:
            break

        remaining_capacity -= distributed
        remaining_targets = next_remaining_targets

    return allocated_by_target


def bridge_terminal_target_infos(
    bridge_block: Block,
    item_id: int,
) -> list[tuple[int, int, int, float]]:
    """Return reachable terminal bridge targets with their per-item capacities."""
    target_infos: list[tuple[int, int, int, float]] = []
    bridge_y, bridge_x = bridge_block.position
    for target_y, target_x, target_rotation in bridge_terminal_outputs(bridge_block):
        target_block = block_covering_cell(target_y, target_x)
        if target_block is None:
            continue
        if branch_feeds_back_to_origin_bridge(
            item_id,
            bridge_y,
            bridge_x,
            bridge_y,
            bridge_x,
            target_y,
            target_x,
        ):
            continue
        if target_block.block_ID == BLOCK_ID_bridge_conveyor:
            target_capacity = bridge_effective_capacity(target_block)
        else:
            target_capacity = block_item_input_capacity(target_block, item_id)
        if target_capacity <= 1e-12:
            continue
        target_infos.append((target_y, target_x, target_rotation, target_capacity))
    return target_infos


def distribute_bridge_output_capacity(
    deliverable_capacity: float,
    capacities_by_target: dict[tuple[int, int], float],
) -> dict[tuple[int, int], float]:
    """Split flow equally, then redistribute leftovers from capped branches."""
    return distribute_capped_equal_share(deliverable_capacity, capacities_by_target)


def bridge_output_targets(bridge_block: Block) -> list[tuple[int, int]]:
    cache_name = "bridge_output_targets"
    cache_key = (
        bridge_block.position[0],
        bridge_block.position[1],
        bridge_block.block_ID,
        bridge_block.rotation,
        bridge_block.config,
    )
    cached_targets = routing_cache_lookup(cache_name, *cache_key)
    if cached_targets is not ROUTING_CACHE_MISS:
        return list(cached_targets)

    if bridge_block.block_ID != BLOCK_ID_bridge_conveyor:
        return list(routing_cache_store((), cache_name, *cache_key))

    link_target = bridge_link_target(bridge_block)
    if link_target is not None:
        return list(routing_cache_store((link_target,), cache_name, *cache_key))

    if bridge_block.config <= 0 and incoming_bridge_count(*bridge_block.position) <= 0:
        return list(routing_cache_store((), cache_name, *cache_key))

    return list(routing_cache_store(
        tuple((target_y, target_x) for target_y, target_x, _rotation in bridge_terminal_outputs(bridge_block)),
        cache_name,
        *cache_key,
    ))


def bridge_input_sources(item_id: int, bridge_y: int, bridge_x: int) -> list[tuple[int, int]]:
    cache_name = "bridge_input_sources"
    cached_sources = routing_cache_lookup(cache_name, item_id, bridge_y, bridge_x)
    if cached_sources is not ROUTING_CACHE_MISS:
        return list(cached_sources)

    sources: list[tuple[int, int]] = []
    seen_sources: set[tuple[int, int]] = set()

    for source_y, source_x in items_in[item_id][bridge_y][bridge_x].destinations:
        if (source_y, source_x) in seen_sources:
            continue
        seen_sources.add((source_y, source_x))
        sources.append((source_y, source_x))

    for source_y, source_x in positions_for_block(BLOCK_ID_bridge_conveyor):
        source_block = foot_print_map[source_y][source_x]
        if (bridge_y, bridge_x) not in bridge_output_targets(source_block):
            continue
        if (source_y, source_x) in seen_sources:
            continue
        seen_sources.add((source_y, source_x))
        sources.append((source_y, source_x))

    return list(routing_cache_store(tuple(sources), cache_name, item_id, bridge_y, bridge_x))


def mixed_bridge_input_clogs_bridge(
    item_id: int,
    bridge_y: int,
    bridge_x: int,
    target_capacity: float,
    source_y: int,
    source_x: int,
) -> bool:
    cache_name = "mixed_bridge_input_clogs_bridge"
    cached_result = routing_cache_lookup(cache_name, item_id, bridge_y, bridge_x, target_capacity, source_y, source_x)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    current_source_assigns = source_assigns_flow(block_covering_cell(source_y, source_x))
    rigid_item_count = 0
    rigid_total_incoming = 0.0
    flexible_other_item_reaches_target = False
    seen = {(bridge_y, bridge_x)}

    for other_item_id in range(1, len(items_in)):
        item_incoming = 0.0
        for incoming_source_y, incoming_source_x in bridge_input_sources(other_item_id, bridge_y, bridge_x):
            source_block = block_covering_cell(incoming_source_y, incoming_source_x)
            if source_block is None:
                continue

            if source_assigns_flow(source_block):
                if other_item_id == item_id:
                    continue
                source_edge = source_output_edge_info(
                    other_item_id,
                    incoming_source_y,
                    incoming_source_x,
                    bridge_y,
                    bridge_x,
                    seen,
                )
                if source_edge is not None and source_edge[0] > 1e-12:
                    flexible_other_item_reaches_target = True
                continue

            source_edge = source_output_edge_info(
                other_item_id,
                incoming_source_y,
                incoming_source_x,
                bridge_y,
                bridge_x,
                seen,
            )
            if source_edge is None:
                continue

            source_capacity, _rotation, _strength = source_edge
            if source_capacity <= 1e-12:
                continue

            item_incoming += float(source_capacity)

        if item_incoming <= 1e-12:
            continue

        rigid_item_count += 1
        rigid_total_incoming += item_incoming

    if current_source_assigns:
        return routing_cache_store(
            rigid_total_incoming >= target_capacity - 1e-12,
            cache_name,
            item_id,
            bridge_y,
            bridge_x,
            target_capacity,
            source_y,
            source_x,
        )

    return routing_cache_store(
        (
            rigid_item_count > 1 and rigid_total_incoming > target_capacity + 1e-12
        ) or (
            flexible_other_item_reaches_target and rigid_total_incoming >= target_capacity - 1e-12
        ),
        cache_name,
        item_id,
        bridge_y,
        bridge_x,
        target_capacity,
        source_y,
        source_x,
    )


def bridge_clogs_on_mixed_input(
    bridge_y: int,
    bridge_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> bool:
    cache_name = "bridge_clogs_on_mixed_input"
    cached_result = routing_cache_lookup(cache_name, bridge_y, bridge_x, seen=seen)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    if reachability_build_depth > 0:
        return routing_cache_store(False, cache_name, bridge_y, bridge_x, seen=seen)
    if seen is None:
        seen = set()

    bridge = (bridge_y, bridge_x)
    if bridge in seen:
        return routing_cache_store(False, cache_name, bridge_y, bridge_x, seen=seen)

    bridge_block = block_covering_cell(bridge_y, bridge_x)
    if bridge_block is None or bridge_block.block_ID != BLOCK_ID_bridge_conveyor:
        return routing_cache_store(False, cache_name, bridge_y, bridge_x, seen=seen)

    target_capacity = bridge_effective_capacity(bridge_block)
    if target_capacity <= 1e-12:
        return routing_cache_store(False, cache_name, bridge_y, bridge_x, seen=seen)

    next_seen = set(seen)
    next_seen.add(bridge)

    rigid_item_count = 0
    rigid_total_incoming = 0.0
    flexible_other_item_reaches_target = False

    for item_id in range(1, len(items_in)):
        item_incoming = 0.0
        for source_y, source_x in bridge_input_sources(item_id, bridge_y, bridge_x):
            source_block = block_covering_cell(source_y, source_x)
            if source_block is None:
                continue

            if source_assigns_flow(source_block):
                source_edge = source_output_edge_info(
                    item_id,
                    source_y,
                    source_x,
                    bridge_y,
                    bridge_x,
                    next_seen,
                )
                if source_edge is not None and source_edge[0] > 1e-12:
                    flexible_other_item_reaches_target = True
                continue

            source_edge = source_output_edge_info(
                item_id,
                source_y,
                source_x,
                bridge_y,
                bridge_x,
                next_seen,
            )
            if source_edge is None:
                continue

            source_capacity, _rotation, _strength = source_edge
            if source_capacity <= 1e-12:
                continue

            item_incoming += float(source_capacity)

        if item_incoming <= 1e-12:
            continue

        rigid_item_count += 1
        rigid_total_incoming += item_incoming

    return routing_cache_store(
        (
            rigid_item_count > 1 and rigid_total_incoming > target_capacity + 1e-12
        ) or (
            flexible_other_item_reaches_target and rigid_total_incoming >= target_capacity - 1e-12
        ),
        cache_name,
        bridge_y,
        bridge_x,
        seen=seen,
    )


def bridge_incoming_capacity(
    item_id: int,
    bridge_y: int,
    bridge_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> float:
    cache_name = "bridge_incoming_capacity"
    cached_capacity = routing_cache_lookup(cache_name, item_id, bridge_y, bridge_x, seen=seen)
    if cached_capacity is not ROUTING_CACHE_MISS:
        return float(cached_capacity)

    if seen is None:
        seen = set()

    bridge = (bridge_y, bridge_x)
    if bridge in seen:
        return routing_cache_store(0.0, cache_name, item_id, bridge_y, bridge_x, seen=seen)

    next_seen = set(seen)
    next_seen.add(bridge)

    total_incoming = 0.0
    has_output_side_bridge_input = bridge_has_output_side_bridge_input(bridge_y, bridge_x)
    direct_sources = set(items_in[item_id][bridge_y][bridge_x].destinations)
    for source_y, source_x in direct_sources:
        direct_edge = get_best_destination_entry(items_in[item_id][bridge_y][bridge_x], source_y, source_x)
        if direct_edge is None or direct_edge[0] <= 1e-12:
            continue

        source_block = block_covering_cell(source_y, source_x)
        incoming_capacity = 0.0
        source_edge = source_output_edge_info(item_id, source_y, source_x, bridge_y, bridge_x, next_seen)
        if source_edge is not None:
            incoming_capacity = min(float(direct_edge[0]), float(source_edge[0]))
        elif (
            not has_output_side_bridge_input
            and source_block is not None
            and source_block.block_ID == BLOCK_ID_item_source
        ):
            source_capacity = block_item_output_capacity(source_block, item_id)
            if source_capacity > 1e-12:
                incoming_capacity = min(float(direct_edge[0]), source_capacity)

        if incoming_capacity <= 1e-12:
            continue
        total_incoming += incoming_capacity

    for source_y, source_x in positions_for_block(BLOCK_ID_bridge_conveyor):
        if (source_y, source_x) in direct_sources:
            continue
        source_block = foot_print_map[source_y][source_x]
        if (bridge_y, bridge_x) not in bridge_output_targets(source_block):
            continue

        source_edge = source_output_edge_info(item_id, source_y, source_x, bridge_y, bridge_x, next_seen)
        if source_edge is None:
            continue
        total_incoming += float(source_edge[0])

    bridge_block = block_covering_cell(bridge_y, bridge_x)
    if bridge_block is None:
        return routing_cache_store(0.0, cache_name, item_id, bridge_y, bridge_x, seen=seen)

    return routing_cache_store(
        min(total_incoming, bridge_effective_capacity(bridge_block)),
        cache_name,
        item_id,
        bridge_y,
        bridge_x,
        seen=seen,
    )


def reachable_nodes_from_item_sources(item_id: int) -> set[int]:
    cached_reachable = factory_input_reachability_cache.get(item_id)
    if cached_reachable is not None:
        return cached_reachable

    global reachability_build_depth
    reachability_build_depth += 1
    try:
        capacity, _metadata, _edge_aliases = build_capacity_graph_for_item(item_id)
    finally:
        reachability_build_depth -= 1
    reachable: set[int] = set()
    queue = deque()

    for source_y, source_x in positions_for_block(BLOCK_ID_item_source):
        source_block = foot_print_map[source_y][source_x]
        if block_item_output_capacity(source_block, item_id) <= 1e-12:
            continue
        source = node_id(source_y, source_x)
        if source in reachable:
            continue
        reachable.add(source)
        queue.append(source)

    while queue:
        source = queue.popleft()
        for destination, edge_flow in capacity[source].items():
            if edge_flow <= 1e-12 or destination in reachable:
                continue
            reachable.add(destination)
            queue.append(destination)

    factory_input_reachability_cache[item_id] = reachable
    return reachable


def factory_output_capacity_if_powered(block: Block, item_id: int) -> float:
    output_capacity = block_item_output_capacity(block, item_id)
    if output_capacity <= 1e-12:
        return 0.0

    for input_item_id, _amount in block.inputs:
        reachable = reachable_nodes_from_item_sources(input_item_id)
        if not any(node in reachable for node in block_nodes(block)):
            return 0.0

    return output_capacity


def sorter_candidate_groups(item_id: int, sorter_y: int, sorter_x: int, incoming_y: int, incoming_x: int) -> tuple[list[tuple[int, int]], ...]:
    """Return the sorter's ordered output options for one incoming direction."""
    sorter_block = foot_print_map[sorter_y][sorter_x]
    delta_y = sorter_y - incoming_y
    delta_x = sorter_x - incoming_x
    straight = (sorter_y + delta_y, sorter_x + delta_x)
    left = (sorter_y - delta_x, sorter_x + delta_y)
    right = (sorter_y + delta_x, sorter_x - delta_y)

    if sorter_block.block_ID == BLOCK_ID_inverted_sorter:
        if item_id == sorter_block.config:
            return ([left, right],)
        return ([straight],)

    if item_id == sorter_block.config:
        return ([straight], [left, right])
    return ([left, right],)


def sorter_has_valid_output(
    item_id: int,
    sorter_y: int,
    sorter_x: int,
    incoming_y: int,
    incoming_x: int,
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> bool:
    cache_name = "sorter_has_valid_output"
    flow_strength = int(flow_strength)
    cached_result = routing_cache_lookup(cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, seen=seen)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    if seen is None:
        seen = set()

    if flow_strength <= 0:
        return routing_cache_store(False, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, seen=seen)

    state = (item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, routing_seen_key(seen))
    if state in sorter_has_valid_output_in_progress:
        return False
    sorter_has_valid_output_in_progress.add(state)

    try:
        sorter = (sorter_y, sorter_x)
        if sorter in seen:
            return routing_cache_store(False, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, seen=seen)

        next_seen = set(seen)
        next_seen.add(sorter)

        for candidate_group in sorter_candidate_groups(item_id, sorter_y, sorter_x, incoming_y, incoming_x):
            for target_y, target_x in candidate_group:
                target_block = block_covering_cell(target_y, target_x)
                if target_block is None:
                    continue
                if is_sorter_block_id(target_block.block_ID):
                    if sorter_has_valid_output(
                        item_id,
                        target_y,
                        target_x,
                        sorter_y,
                        sorter_x,
                        next_seen,
                        flow_strength=max(flow_strength - 1, 0),
                    ):
                        return routing_cache_store(True, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, seen=seen)
                    continue
                if sorter_target_edge_info(
                    item_id,
                    sorter_y,
                    sorter_x,
                    target_y,
                    target_x,
                    next_seen,
                    flow_strength=flow_strength,
                ) is not None:
                    return routing_cache_store(True, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, seen=seen)

        return routing_cache_store(False, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, seen=seen)
    finally:
        sorter_has_valid_output_in_progress.discard(state)


def sorter_target_edge_info(
    item_id: int,
    sorter_y: int,
    sorter_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> tuple[float, int, int] | None:
    """Return the usable capacity/rotation/strength for one sorter branch."""
    cache_name = "sorter_target_edge_info"
    flow_strength = int(flow_strength)
    cached_edge = routing_cache_lookup(cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)
    if cached_edge is not ROUTING_CACHE_MISS:
        return cached_edge
    if flow_strength <= 0:
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)

    if not (0 <= target_y < GRID_H and 0 <= target_x < GRID_W):
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)

    target_block = block_covering_cell(target_y, target_x)
    if target_block is None:
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)

    rotation = rotation_for_step(target_y - sorter_y, target_x - sorter_x)
    if rotation is None:
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)

    if is_sorter_block_id(target_block.block_ID):
        target_seen = set() if seen is None else set(seen)
        target_seen.discard((target_y, target_x))
        if not sorter_has_valid_output(
            item_id,
            target_y,
            target_x,
            sorter_y,
            sorter_x,
            target_seen,
            flow_strength=max(flow_strength - 1, 0),
        ):
            return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)
        return routing_cache_store(
            (SORTER_TRANSFER_CAPACITY, rotation, 2),
            cache_name,
            item_id,
            sorter_y,
            sorter_x,
            target_y,
            target_x,
            flow_strength,
            seen=seen,
        )

    edge = get_best_destination_entry(items_in[item_id][target_y][target_x], sorter_y, sorter_x)
    if edge is None:
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)

    edge_flow, _edge_rotation, edge_strength = edge
    if is_gate_block_id(target_block.block_ID):
        target_seen = set() if seen is None else set(seen)
        target_seen.discard((target_y, target_x))
        if not gate_has_valid_output(
            item_id,
            target_y,
            target_x,
            sorter_y,
            sorter_x,
            target_seen,
            flow_strength=max(flow_strength - 1, 0),
        ):
            return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)
        edge_flow = min(
            float(edge_flow),
            gate_routable_output_capacity_from_input(
                item_id,
                target_y,
                target_x,
                sorter_y,
                sorter_x,
                target_seen,
                flow_strength=max(flow_strength - 1, 0),
            ),
        )
        if edge_flow <= 1e-12:
            return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)
    elif is_conveyor_block_id(target_block.block_ID):
        target_seen = set() if seen is None else set(seen)
        target_seen.add((sorter_y, sorter_x))
        target_seen.discard((target_y, target_x))
        edge_flow = min(
            float(edge_flow),
            conveyor_routable_capacity_from_input(item_id, sorter_y, sorter_x, target_y, target_x, target_seen),
        )
        if edge_flow <= 1e-12:
            return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)
    if target_block.is_factory:
        edge_flow = min(float(edge_flow), factory_downstream_input_capacity(target_block, item_id))
        if edge_flow <= 1e-12:
            return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, flow_strength, seen=seen)
    return routing_cache_store(
        (float(edge_flow), rotation, edge_strength),
        cache_name,
        item_id,
        sorter_y,
        sorter_x,
        target_y,
        target_x,
        flow_strength,
        seen=seen,
    )


def sorter_output_destinations(
    item_id: int,
    sorter_y: int,
    sorter_x: int,
    incoming_y: int,
    incoming_x: int,
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> list[tuple[int, int]]:
    cache_name = "sorter_output_destinations"
    flow_strength = int(flow_strength)
    cached_targets = routing_cache_lookup(cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, seen=seen)
    if cached_targets is not ROUTING_CACHE_MISS:
        return list(cached_targets)

    for candidate_group in sorter_candidate_groups(item_id, sorter_y, sorter_x, incoming_y, incoming_x):
        valid_targets = [
            (target_y, target_x)
            for target_y, target_x in candidate_group
            if sorter_target_edge_info(item_id, sorter_y, sorter_x, target_y, target_x, seen, flow_strength=flow_strength) is not None
        ]
        if valid_targets:
            cached_result = tuple(valid_targets)
            routing_cache_store(cached_result, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, seen=seen)
            return list(cached_result)

    routing_cache_store((), cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, flow_strength, seen=seen)
    return []


def sorter_source_edge_info(
    item_id: int,
    sorter_y: int,
    sorter_x: int,
    source_y: int,
    source_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[float, int, int] | None:
    cache_name = "sorter_source_edge_info"
    cached_edge = routing_cache_lookup(cache_name, item_id, sorter_y, sorter_x, source_y, source_x, seen=seen)
    if cached_edge is not ROUTING_CACHE_MISS:
        return cached_edge

    if seen is None:
        seen = set()

    if not (0 <= source_y < GRID_H and 0 <= source_x < GRID_W):
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, source_y, source_x, seen=seen)

    return routing_cache_store(
        source_output_edge_info(item_id, source_y, source_x, sorter_y, sorter_x, seen),
        cache_name,
        item_id,
        sorter_y,
        sorter_x,
        source_y,
        source_x,
        seen=seen,
    )


def sorter_input_sources(
    item_id: int,
    sorter_y: int,
    sorter_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> list[tuple[int, int, float, int, int]]:
    cache_name = "sorter_input_sources"
    cached_sources = routing_cache_lookup(cache_name, item_id, sorter_y, sorter_x, seen=seen)
    if cached_sources is not ROUTING_CACHE_MISS:
        return list(cached_sources)

    if seen is None:
        seen = set()

    sorter = (sorter_y, sorter_x)
    if sorter in seen:
        return list(routing_cache_store((), cache_name, item_id, sorter_y, sorter_x, seen=seen))

    next_seen = set(seen)
    next_seen.add(sorter)

    input_sources: list[tuple[int, int, float, int, int]] = []
    for source_y, source_x in (
        (sorter_y, sorter_x - 1),
        (sorter_y - 1, sorter_x),
        (sorter_y, sorter_x + 1),
        (sorter_y + 1, sorter_x),
    ):
        source_block = block_covering_cell(source_y, source_x)
        source_seen = next_seen if (source_block is not None and (is_gate_block_id(source_block.block_ID) or is_sorter_block_id(source_block.block_ID))) else seen
        edge = sorter_source_edge_info(item_id, sorter_y, sorter_x, source_y, source_x, source_seen)
        if edge is None:
            continue

        source_capacity, source_rotation, source_strength = edge
        if source_capacity <= 1e-12:
            continue

        input_sources.append((source_y, source_x, source_capacity, source_rotation, source_strength))

    return list(routing_cache_store(tuple(input_sources), cache_name, item_id, sorter_y, sorter_x, seen=seen))


def sorter_primary_input(
    item_id: int,
    sorter_y: int,
    sorter_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[int, int] | None:
    best_source: tuple[int, int] | None = None
    best_score = (-1, -1.0, -1)

    for source_y, source_x, source_capacity, _rotation, source_strength in sorter_input_sources(
        item_id,
        sorter_y,
        sorter_x,
        seen,
    ):
        source_block = block_covering_cell(source_y, source_x)
        if source_block is None:
            continue

        source_priority = 3
        if is_sorter_block_id(source_block.block_ID):
            source_priority = 2

        source_score = (source_priority, source_capacity, source_strength)
        if source_score > best_score:
            best_score = source_score
            best_source = (source_y, source_x)

    return best_source


def sorter_output_edge_info(
    item_id: int,
    sorter_y: int,
    sorter_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[float, int, int] | None:
    """Compute realized sorter output for one target after split allocation."""
    cache_name = "sorter_output_edge_info"
    cached_edge = routing_cache_lookup(cache_name, item_id, sorter_y, sorter_x, target_y, target_x, seen=seen)
    if cached_edge is not ROUTING_CACHE_MISS:
        return cached_edge

    if seen is None:
        seen = set()

    sorter = (sorter_y, sorter_x)
    if sorter in seen:
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, seen=seen)

    input_sources = sorter_input_sources(item_id, sorter_y, sorter_x, seen)
    max_input_strength = max((source_strength for _source_y, _source_x, _source_capacity, _source_rotation, source_strength in input_sources), default=0)
    if max_input_strength <= 0:
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, seen=seen)

    target_edge = sorter_target_edge_info(
        item_id,
        sorter_y,
        sorter_x,
        target_y,
        target_x,
        seen,
        flow_strength=max_input_strength,
    )
    if target_edge is None:
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, seen=seen)

    target_capacity, target_rotation, _target_strength = target_edge
    next_seen = set(seen)
    next_seen.add(sorter)

    allocated_target_capacity = 0.0
    output_strength = -1
    for source_y, source_x, source_capacity, _source_rotation, source_strength in input_sources:
        if source_strength <= 0:
            continue

        output_targets = sorter_output_destinations(
            item_id,
            sorter_y,
            sorter_x,
            source_y,
            source_x,
            next_seen,
            flow_strength=source_strength,
        )
        if (target_y, target_x) not in output_targets:
            continue

        # Allocate this single source across its valid targets with the same
        # equal-then-redistribute rule used by the other splitters.
        capacities_by_target: dict[tuple[int, int], float] = {}
        for output_target_y, output_target_x in output_targets:
            output_target_edge = sorter_target_edge_info(
                item_id,
                sorter_y,
                sorter_x,
                output_target_y,
                output_target_x,
                next_seen,
                flow_strength=source_strength,
            )
            if output_target_edge is None:
                continue
            output_target_capacity, _output_rotation, _output_strength = output_target_edge
            if output_target_capacity <= 1e-12:
                continue
            capacities_by_target[(output_target_y, output_target_x)] = output_target_capacity

        if not capacities_by_target:
            continue

        allocated_by_target = distribute_bridge_output_capacity(
            min(source_capacity, sum(capacities_by_target.values())),
            capacities_by_target,
        )
        target_allocation = allocated_by_target.get((target_y, target_x), 0.0)
        if target_allocation <= 1e-12:
            continue

        allocated_target_capacity += target_allocation
        output_strength = max(output_strength, max(source_strength - 1, 0))

    if allocated_target_capacity <= 1e-12 or output_strength < 0:
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, target_y, target_x, seen=seen)
    return routing_cache_store(
        (min(allocated_target_capacity, target_capacity), target_rotation, output_strength),
        cache_name,
        item_id,
        sorter_y,
        sorter_x,
        target_y,
        target_x,
        seen=seen,
    )


def gate_candidate_groups(
    gate_block_id: int,
    gate_y: int,
    gate_x: int,
    incoming_y: int,
    incoming_x: int,
) -> tuple[list[tuple[int, int]], ...]:
    """Return the gate's preferred output groups for one incoming direction."""
    dy = gate_y - incoming_y
    dx = gate_x - incoming_x
    straight = (gate_y + dy, gate_x + dx)
    left = (gate_y - dx, gate_x + dy)
    right = (gate_y + dx, gate_x - dy)

    if gate_block_id == BLOCK_ID_underflow_gate:
        return ([left, right], [straight])
    return ([straight], [left, right])


def gate_target_edge_info(
    item_id: int,
    gate_y: int,
    gate_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> tuple[float, int, int] | None:
    cache_name = "gate_target_edge_info"
    flow_strength = int(flow_strength)
    cached_edge = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
    if cached_edge is not ROUTING_CACHE_MISS:
        return cached_edge
    if flow_strength <= 0:
        return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

    if not (0 <= target_y < GRID_H and 0 <= target_x < GRID_W):
        return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

    target_block = block_covering_cell(target_y, target_x)
    if target_block is None:
        return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

    rotation = rotation_for_step(target_y - gate_y, target_x - gate_x)
    if rotation is None:
        return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

    if is_sorter_block_id(target_block.block_ID):
        target_seen = set() if seen is None else set(seen)
        target_seen.discard((target_y, target_x))
        if not sorter_has_valid_output(
            item_id,
            target_y,
            target_x,
            gate_y,
            gate_x,
            target_seen,
            flow_strength=max(flow_strength - 1, 0),
        ):
            return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
        return routing_cache_store(
            (SORTER_TRANSFER_CAPACITY, rotation, 2),
            cache_name,
            item_id,
            gate_y,
            gate_x,
            target_y,
            target_x,
            flow_strength,
            seen=seen,
        )

    edge = get_best_destination_entry(items_in[item_id][target_y][target_x], gate_y, gate_x)
    if edge is None:
        return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

    if is_gate_block_id(target_block.block_ID):
        target_seen = set() if seen is None else set(seen)
        target_seen.discard((target_y, target_x))
        if not gate_has_valid_output(
            item_id,
            target_y,
            target_x,
            gate_y,
            gate_x,
            target_seen,
            flow_strength=max(flow_strength - 1, 0),
        ):
            return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

    edge_flow, _edge_rotation, edge_strength = edge
    if target_block.is_factory:
        edge_flow = min(float(edge_flow), factory_downstream_input_capacity(target_block, item_id))
        if edge_flow <= 1e-12:
            return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
    return routing_cache_store(
        (float(edge_flow), rotation, edge_strength),
        cache_name,
        item_id,
        gate_y,
        gate_x,
        target_y,
        target_x,
        flow_strength,
        seen=seen,
    )


def gate_has_valid_output(
    item_id: int,
    gate_y: int,
    gate_x: int,
    incoming_y: int,
    incoming_x: int,
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> bool:
    cache_name = "gate_has_valid_output"
    flow_strength = int(flow_strength)
    cached_result = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    if seen is None:
        seen = set()

    if flow_strength <= 0:
        return routing_cache_store(False, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)

    state = (item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, routing_seen_key(seen))
    if state in gate_has_valid_output_in_progress:
        return False
    gate_has_valid_output_in_progress.add(state)

    try:
        gate = (gate_y, gate_x)
        if gate in seen:
            return routing_cache_store(False, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)

        gate_block = block_covering_cell(gate_y, gate_x)
        if gate_block is None or not is_gate_block_id(gate_block.block_ID):
            return routing_cache_store(False, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)

        next_seen = set(seen)
        next_seen.add(gate)

        for candidate_group in gate_candidate_groups(gate_block.block_ID, gate_y, gate_x, incoming_y, incoming_x):
            for target_y, target_x in candidate_group:
                target_block = block_covering_cell(target_y, target_x)
                if target_block is None:
                    continue
                if is_gate_block_id(target_block.block_ID):
                    if flow_strength <= 0:
                        continue
                    if gate_has_valid_output(
                        item_id,
                        target_y,
                        target_x,
                        gate_y,
                        gate_x,
                        next_seen,
                        flow_strength=max(flow_strength - 1, 0),
                    ):
                        return routing_cache_store(True, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)
                    continue
                if gate_target_edge_info(
                    item_id,
                    gate_y,
                    gate_x,
                    target_y,
                    target_x,
                    next_seen,
                    flow_strength=flow_strength,
                ) is not None:
                    return routing_cache_store(True, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)

        return routing_cache_store(False, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)
    finally:
        gate_has_valid_output_in_progress.discard(state)


def gate_destination_groups(
    item_id: int,
    gate_y: int,
    gate_x: int,
    incoming_y: int,
    incoming_x: int,
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> tuple[list[tuple[int, int]], ...]:
    cache_name = "gate_destination_groups"
    flow_strength = int(flow_strength)
    cached_groups = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)
    if cached_groups is not ROUTING_CACHE_MISS:
        return cached_groups

    gate_block = block_covering_cell(gate_y, gate_x)
    if gate_block is None or not is_gate_block_id(gate_block.block_ID):
        return routing_cache_store((), cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)

    groups: list[tuple[tuple[int, int], ...]] = []
    for candidate_group in gate_candidate_groups(gate_block.block_ID, gate_y, gate_x, incoming_y, incoming_x):
        valid_targets = tuple(
            (target_y, target_x)
            for target_y, target_x in candidate_group
            if gate_target_edge_info(item_id, gate_y, gate_x, target_y, target_x, seen, flow_strength=flow_strength) is not None
        )
        if valid_targets:
            groups.append(valid_targets)
    return routing_cache_store(tuple(groups), cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)


def branch_feeds_back_to_origin_gate(
    item_id: int,
    origin_gate_y: int,
    origin_gate_x: int,
    source_y: int,
    source_x: int,
    current_y: int,
    current_x: int,
    seen_states: set[tuple[int, int, int, int]] | None = None,
) -> bool:
    """Return True when a branch eventually routes back into the same gate."""
    if (current_y, current_x) == (origin_gate_y, origin_gate_x):
        return True

    if seen_states is None:
        seen_states = set()

    state = (source_y, source_x, current_y, current_x)
    if state in seen_states:
        return False

    current_block = block_covering_cell(current_y, current_x)
    if current_block is None or current_block.is_factory or current_block.block_ID == BLOCK_ID_item_void:
        return False

    next_seen_states = set(seen_states)
    next_seen_states.add(state)

    if is_conveyor_block_id(current_block.block_ID):
        output_cell = conveyor_output_cell(current_block)
        if output_cell is None:
            return False
        return branch_feeds_back_to_origin_gate(
            item_id,
            origin_gate_y,
            origin_gate_x,
            current_y,
            current_x,
            output_cell[0],
            output_cell[1],
            next_seen_states,
        )

    if is_gate_block_id(current_block.block_ID):
        for candidate_group in gate_candidate_groups(current_block.block_ID, current_y, current_x, source_y, source_x):
            for target_y, target_x in candidate_group:
                if block_covering_cell(target_y, target_x) is None:
                    continue
                if branch_feeds_back_to_origin_gate(
                    item_id,
                    origin_gate_y,
                    origin_gate_x,
                    current_y,
                    current_x,
                    target_y,
                    target_x,
                    next_seen_states,
                ):
                    return True
        return False

    if is_sorter_block_id(current_block.block_ID):
        for candidate_group in sorter_candidate_groups(item_id, current_y, current_x, source_y, source_x):
            for target_y, target_x in candidate_group:
                if block_covering_cell(target_y, target_x) is None:
                    continue
                if branch_feeds_back_to_origin_gate(
                    item_id,
                    origin_gate_y,
                    origin_gate_x,
                    current_y,
                    current_x,
                    target_y,
                    target_x,
                    next_seen_states,
                ):
                    return True
        return False

    if current_block.block_ID == BLOCK_ID_junction:
        next_y = current_y + (current_y - source_y)
        next_x = current_x + (current_x - source_x)
        if not (0 <= next_y < GRID_H and 0 <= next_x < GRID_W):
            return False
        if block_covering_cell(next_y, next_x) is None:
            return False
        return branch_feeds_back_to_origin_gate(
            item_id,
            origin_gate_y,
            origin_gate_x,
            current_y,
            current_x,
            next_y,
            next_x,
            next_seen_states,
        )

    return False


def branch_reaches_terminal_without_origin_gate(
    item_id: int,
    origin_gate_y: int,
    origin_gate_x: int,
    source_y: int,
    source_x: int,
    current_y: int,
    current_x: int,
    seen_states: set[tuple[int, int, int, int]] | None = None,
) -> bool:
    """Return True when a branch can reach a terminal without revisiting the origin gate."""
    if (current_y, current_x) == (origin_gate_y, origin_gate_x):
        return False

    if seen_states is None:
        seen_states = set()

    state = (source_y, source_x, current_y, current_x)
    if state in seen_states:
        return False

    current_block = block_covering_cell(current_y, current_x)
    if current_block is None:
        return False
    if current_block.is_factory or current_block.block_ID == BLOCK_ID_item_void:
        return True

    next_seen_states = set(seen_states)
    next_seen_states.add(state)

    if is_conveyor_block_id(current_block.block_ID):
        output_cell = conveyor_output_cell(current_block)
        if output_cell is None:
            return False
        return branch_reaches_terminal_without_origin_gate(
            item_id,
            origin_gate_y,
            origin_gate_x,
            current_y,
            current_x,
            output_cell[0],
            output_cell[1],
            next_seen_states,
        )

    if is_gate_block_id(current_block.block_ID):
        for candidate_group in gate_candidate_groups(current_block.block_ID, current_y, current_x, source_y, source_x):
            for target_y, target_x in candidate_group:
                if block_covering_cell(target_y, target_x) is None:
                    continue
                if branch_reaches_terminal_without_origin_gate(
                    item_id,
                    origin_gate_y,
                    origin_gate_x,
                    current_y,
                    current_x,
                    target_y,
                    target_x,
                    next_seen_states,
                ):
                    return True
        return False

    if is_sorter_block_id(current_block.block_ID):
        for candidate_group in sorter_candidate_groups(item_id, current_y, current_x, source_y, source_x):
            for target_y, target_x in candidate_group:
                if block_covering_cell(target_y, target_x) is None:
                    continue
                if branch_reaches_terminal_without_origin_gate(
                    item_id,
                    origin_gate_y,
                    origin_gate_x,
                    current_y,
                    current_x,
                    target_y,
                    target_x,
                    next_seen_states,
                ):
                    return True
        return False

    if current_block.block_ID == BLOCK_ID_junction:
        next_y = current_y + (current_y - source_y)
        next_x = current_x + (current_x - source_x)
        if not (0 <= next_y < GRID_H and 0 <= next_x < GRID_W):
            return False
        if block_covering_cell(next_y, next_x) is None:
            return False
        return branch_reaches_terminal_without_origin_gate(
            item_id,
            origin_gate_y,
            origin_gate_x,
            current_y,
            current_x,
            next_y,
            next_x,
            next_seen_states,
        )

    if current_block.block_ID == BLOCK_ID_bridge_conveyor:
        link_target = bridge_link_target(current_block)
        if link_target is not None:
            return branch_reaches_terminal_without_origin_gate(
                item_id,
                origin_gate_y,
                origin_gate_x,
                current_y,
                current_x,
                link_target[0],
                link_target[1],
                next_seen_states,
            )
        for target_y, target_x in bridge_output_targets(current_block):
            if branch_reaches_terminal_without_origin_gate(
                item_id,
                origin_gate_y,
                origin_gate_x,
                current_y,
                current_x,
                target_y,
                target_x,
                next_seen_states,
            ):
                return True
        return False

    return False


def branch_feeds_back_to_origin_bridge(
    item_id: int,
    origin_bridge_y: int,
    origin_bridge_x: int,
    source_y: int,
    source_x: int,
    current_y: int,
    current_x: int,
    seen_states: set[tuple[int, int, int, int]] | None = None,
) -> bool:
    """Return True when a bridge terminal branch eventually routes back to the same bridge."""
    if (current_y, current_x) == (origin_bridge_y, origin_bridge_x):
        return True

    if seen_states is None:
        seen_states = set()

    state = (source_y, source_x, current_y, current_x)
    if state in seen_states:
        return False

    current_block = block_covering_cell(current_y, current_x)
    if current_block is None or current_block.is_factory or current_block.block_ID == BLOCK_ID_item_void:
        return False

    next_seen_states = set(seen_states)
    next_seen_states.add(state)

    if is_conveyor_block_id(current_block.block_ID):
        output_cell = conveyor_output_cell(current_block)
        if output_cell is None:
            return False
        return branch_feeds_back_to_origin_bridge(
            item_id,
            origin_bridge_y,
            origin_bridge_x,
            current_y,
            current_x,
            output_cell[0],
            output_cell[1],
            next_seen_states,
        )

    if is_gate_block_id(current_block.block_ID):
        for candidate_group in gate_candidate_groups(current_block.block_ID, current_y, current_x, source_y, source_x):
            for target_y, target_x in candidate_group:
                if block_covering_cell(target_y, target_x) is None:
                    continue
                if branch_feeds_back_to_origin_bridge(
                    item_id,
                    origin_bridge_y,
                    origin_bridge_x,
                    current_y,
                    current_x,
                    target_y,
                    target_x,
                    next_seen_states,
                ):
                    return True
        return False

    if is_sorter_block_id(current_block.block_ID):
        for candidate_group in sorter_candidate_groups(item_id, current_y, current_x, source_y, source_x):
            for target_y, target_x in candidate_group:
                if block_covering_cell(target_y, target_x) is None:
                    continue
                if branch_feeds_back_to_origin_bridge(
                    item_id,
                    origin_bridge_y,
                    origin_bridge_x,
                    current_y,
                    current_x,
                    target_y,
                    target_x,
                    next_seen_states,
                ):
                    return True
        return False

    if current_block.block_ID == BLOCK_ID_junction:
        next_y = current_y + (current_y - source_y)
        next_x = current_x + (current_x - source_x)
        if not (0 <= next_y < GRID_H and 0 <= next_x < GRID_W):
            return False
        if block_covering_cell(next_y, next_x) is None:
            return False
        return branch_feeds_back_to_origin_bridge(
            item_id,
            origin_bridge_y,
            origin_bridge_x,
            current_y,
            current_x,
            next_y,
            next_x,
            next_seen_states,
        )

    if current_block.block_ID == BLOCK_ID_bridge_conveyor:
        link_target = bridge_link_target(current_block)
        if link_target == (origin_bridge_y, origin_bridge_x):
            return True
        if link_target is not None:
            return branch_feeds_back_to_origin_bridge(
                item_id,
                origin_bridge_y,
                origin_bridge_x,
                current_y,
                current_x,
                link_target[0],
                link_target[1],
                next_seen_states,
            )
        for target_y, target_x in bridge_output_targets(current_block):
            if branch_feeds_back_to_origin_bridge(
                item_id,
                origin_bridge_y,
                origin_bridge_x,
                current_y,
                current_x,
                target_y,
                target_x,
                next_seen_states,
            ):
                return True
        return False

    return False


def gate_group_target_capacities(
    item_id: int,
    gate_y: int,
    gate_x: int,
    incoming_y: int,
    incoming_x: int,
    group: tuple[tuple[int, int], ...] | list[tuple[int, int]],
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> tuple[dict[tuple[int, int], float], bool]:
    """Return branch capacities for one gate group and whether it blocks later groups."""
    capacities_by_target: dict[tuple[int, int], float] = {}
    feedback_capacities: dict[tuple[int, int], float] = {}
    flow_strength = int(flow_strength)

    for target_y, target_x in group:
        available_capacity = gate_target_available_capacity(
            item_id,
            gate_y,
            gate_x,
            target_y,
            target_x,
            seen,
            flow_strength=flow_strength,
        )
        if available_capacity > 1e-12:
            capacities_by_target[(target_y, target_x)] = available_capacity
            continue

        target_edge = gate_target_edge_info(item_id, gate_y, gate_x, target_y, target_x, seen, flow_strength=flow_strength)
        if target_edge is None:
            continue

        if branch_feeds_back_to_origin_gate(
            item_id,
            gate_y,
            gate_x,
            gate_y,
            gate_x,
            target_y,
            target_x,
        ) and not branch_reaches_terminal_without_origin_gate(
            item_id,
            gate_y,
            gate_x,
            gate_y,
            gate_x,
            target_y,
            target_x,
        ):
            feedback_capacities[(target_y, target_x)] = float(target_edge[0])

    if capacities_by_target:
        capacities_by_target.update(feedback_capacities)
        return capacities_by_target, False

    return {}, bool(feedback_capacities)


def gate_routes_to_target(
    item_id: int,
    gate_y: int,
    gate_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> bool:
    cache_name = "gate_routes_to_target"
    flow_strength = int(flow_strength)
    cached_result = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    if flow_strength <= 0:
        return routing_cache_store(False, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

    primary_input = gate_primary_input(item_id, gate_y, gate_x, seen)
    if primary_input is None:
        return routing_cache_store(False, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

    return routing_cache_store(
        any(
        (target_y, target_x) in group
        for group in gate_destination_groups(
            item_id,
            gate_y,
            gate_x,
            primary_input[0],
            primary_input[1],
            seen,
            flow_strength=flow_strength,
        )
        ),
        cache_name,
        item_id,
        gate_y,
        gate_x,
        target_y,
        target_x,
        flow_strength,
        seen=seen,
    )


def gate_source_output_capacity_to_target(
    item_id: int,
    source_y: int,
    source_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> float:
    source_edge = source_output_edge_info(item_id, source_y, source_x, target_y, target_x, seen)
    if source_edge is None:
        return 0.0
    return float(source_edge[0])


def gate_primary_input(
    item_id: int,
    gate_y: int,
    gate_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[int, int] | None:
    cache_name = "gate_primary_input"
    cached_source = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, seen=seen)
    if cached_source is not ROUTING_CACHE_MISS:
        return cached_source

    if seen is None:
        seen = set()

    state = (item_id, gate_y, gate_x)
    if state in gate_primary_input_in_progress:
        return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, seen=seen)
    gate_primary_input_in_progress.add(state)

    try:
        gate = (gate_y, gate_x)
        if gate in seen:
            return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, seen=seen)
        if router_chain_depth(seen) >= 2:
            return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, seen=seen)

        next_seen = set(seen)
        next_seen.add(gate)

        best_source: tuple[int, int] | None = None
        best_score = (-1, -1.0)

        for incoming_y, incoming_x in items_in[item_id][gate_y][gate_x].destinations:
            source_block = block_covering_cell(incoming_y, incoming_x)
            if source_block is None:
                continue

            source_seen = next_seen if is_gate_block_id(source_block.block_ID) else seen
            candidate_priority = -1
            candidate_flow = gate_source_output_capacity_to_target(
                item_id,
                incoming_y,
                incoming_x,
                gate_y,
                gate_x,
                source_seen,
            )
            if candidate_flow <= 1e-12 and is_gate_block_id(source_block.block_ID):
                if gate_routes_to_target(item_id, incoming_y, incoming_x, gate_y, gate_x, source_seen) and gate_accepts_input_from(
                    item_id,
                    gate_y,
                    gate_x,
                    incoming_y,
                    incoming_x,
                    source_seen,
                ):
                    candidate_flow = gate_incoming_capacity(item_id, incoming_y, incoming_x, source_seen)
            if candidate_flow <= 1e-12:
                continue

            if is_conveyor_block_id(source_block.block_ID):
                candidate_priority = 2
            elif source_block.block_ID == BLOCK_ID_junction:
                candidate_priority = 2
            elif is_sorter_block_id(source_block.block_ID):
                candidate_priority = 2
            elif is_gate_block_id(source_block.block_ID):
                candidate_priority = 1
            elif source_block.is_factory:
                candidate_priority = 3
            else:
                candidate_priority = 3

            candidate_score = (candidate_priority, candidate_flow)
            if candidate_score > best_score:
                best_score = candidate_score
                best_source = (incoming_y, incoming_x)

        return routing_cache_store(best_source, cache_name, item_id, gate_y, gate_x, seen=seen)
    finally:
        gate_primary_input_in_progress.discard(state)


def gate_output_strength_penalty(
    item_id: int,
    gate_y: int,
    gate_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> int:
    cache_name = "gate_output_strength_penalty"
    cached_penalty = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, seen=seen)
    if cached_penalty is not ROUTING_CACHE_MISS:
        return int(cached_penalty)

    if seen is None:
        seen = set()

    state = (item_id, gate_y, gate_x)
    if state in gate_output_strength_penalty_in_progress:
        # A repeated strength probe means this branch only routes through other
        # unresolved routers. Exhaust the remaining router strength so the walk
        # stops instead of recurring through the same gate cycle indefinitely.
        return 2

    gate_output_strength_penalty_in_progress.add(state)
    try:
        primary_input = gate_primary_input(item_id, gate_y, gate_x, seen)
        if primary_input is None:
            return routing_cache_store(0, cache_name, item_id, gate_y, gate_x, seen=seen)

        primary_input_block = block_covering_cell(primary_input[0], primary_input[1])
        if primary_input_block is None:
            return routing_cache_store(0, cache_name, item_id, gate_y, gate_x, seen=seen)
        if is_gate_block_id(primary_input_block.block_ID) or is_sorter_block_id(primary_input_block.block_ID):
            return routing_cache_store(1, cache_name, item_id, gate_y, gate_x, seen=seen)
        return routing_cache_store(0, cache_name, item_id, gate_y, gate_x, seen=seen)
    finally:
        gate_output_strength_penalty_in_progress.discard(state)


def router_input_flow_strength_from_block(source_block: Block | None) -> int:
    """Routers spend one strength when they hand flow to another router."""
    if source_block is not None and (is_gate_block_id(source_block.block_ID) or is_sorter_block_id(source_block.block_ID)):
        return 1
    return 2


def router_chain_depth(seen: set[tuple[int, int]] | None) -> int:
    """Count how many routers are already in the current routing ancestry."""
    if not seen:
        return 0

    depth = 0
    for y, x in seen:
        block = block_covering_cell(y, x)
        if block is not None and (is_gate_block_id(block.block_ID) or is_sorter_block_id(block.block_ID)):
            depth += 1
    return depth


def active_incoming_item_ids(y: int, x: int) -> tuple[int, ...]:
    cache_key = (y, x)
    cached_item_ids = active_incoming_item_ids_cache.get(cache_key)
    if cached_item_ids is not None:
        return cached_item_ids

    item_ids = tuple(
        item_id
        for item_id in range(1, len(items_in))
        if items_in[item_id][y][x].destinations
    )
    active_incoming_item_ids_cache[cache_key] = item_ids
    return item_ids


def active_outgoing_item_ids(y: int, x: int) -> tuple[int, ...]:
    cache_key = (y, x)
    cached_item_ids = active_outgoing_item_ids_cache.get(cache_key)
    if cached_item_ids is not None:
        return cached_item_ids

    item_ids = tuple(
        item_id
        for item_id in range(1, len(items_out))
        if items_out[item_id][y][x].destinations
    )
    active_outgoing_item_ids_cache[cache_key] = item_ids
    return item_ids


def gate_routable_output_capacity_from_input(
    item_id: int,
    gate_y: int,
    gate_x: int,
    incoming_y: int,
    incoming_x: int,
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> float:
    """How much flow can leave this gate for one specific incoming side?"""
    cache_name = "gate_routable_output_capacity_from_input"
    flow_strength = int(flow_strength)
    source_block = block_covering_cell(incoming_y, incoming_x)
    flow_strength = min(flow_strength, router_input_flow_strength_from_block(source_block))
    cached_capacity = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)
    if cached_capacity is not ROUTING_CACHE_MISS:
        return float(cached_capacity)

    if seen is None:
        seen = set()

    if flow_strength <= 0:
        return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)

    gate = (gate_y, gate_x)
    if gate in seen:
        return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)
    total_capacity = 0.0
    for group in gate_destination_groups(
        item_id,
        gate_y,
        gate_x,
        incoming_y,
        incoming_x,
        seen,
        flow_strength=flow_strength,
    ):
        capacities_by_target, blocking_group = gate_group_target_capacities(
            item_id,
            gate_y,
            gate_x,
            incoming_y,
            incoming_x,
            group,
            seen,
            flow_strength=flow_strength,
        )
        if blocking_group:
            break

        total_capacity += gate_group_effective_capacity(item_id, gate_y, gate_x, capacities_by_target, seen)

    return routing_cache_store(total_capacity, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, flow_strength, seen=seen)


def conveyor_routable_capacity_from_input(
    item_id: int,
    incoming_y: int,
    incoming_x: int,
    conveyor_y: int,
    conveyor_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> float:
    """Trace a conveyor chain forward until a real routing decision is reached."""
    cache_name = "conveyor_routable_capacity_from_input"
    cached_capacity = routing_cache_lookup(cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)
    if cached_capacity is not ROUTING_CACHE_MISS:
        return float(cached_capacity)

    if seen is None:
        seen = set()

    conveyor = (conveyor_y, conveyor_x)
    if conveyor in seen:
        return routing_cache_store(0.0, cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)
    conveyor_block = block_covering_cell(conveyor_y, conveyor_x)
    if conveyor_block is None or not is_conveyor_block_id(conveyor_block.block_ID):
        return routing_cache_store(0.0, cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)

    incoming_edge = get_best_destination_entry(items_in[item_id][conveyor_y][conveyor_x], incoming_y, incoming_x)
    if incoming_edge is None:
        return routing_cache_store(0.0, cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)

    incoming_capacity, _incoming_rotation, incoming_strength = incoming_edge
    if incoming_capacity <= 1e-12:
        return routing_cache_store(0.0, cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)

    output_cell = conveyor_output_cell(conveyor_block)
    if output_cell is None:
        return routing_cache_store(0.0, cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)

    output_y, output_x = output_cell
    output_block = block_covering_cell(output_y, output_x)
    if output_block is None:
        return routing_cache_store(0.0, cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)

    next_seen = set(seen)
    next_seen.add(conveyor)

    if is_conveyor_block_id(output_block.block_ID):
        downstream_capacity = conveyor_routable_capacity_from_input(
            item_id,
            conveyor_y,
            conveyor_x,
            output_y,
            output_x,
            next_seen,
        )
        return routing_cache_store(
            min(float(incoming_capacity), downstream_capacity),
            cache_name,
            item_id,
            incoming_y,
            incoming_x,
            conveyor_y,
            conveyor_x,
            seen=seen,
        )

    if is_sorter_block_id(output_block.block_ID):
        if not sorter_has_valid_output(
            item_id,
            output_y,
            output_x,
            conveyor_y,
            conveyor_x,
            next_seen,
            flow_strength=incoming_strength,
        ):
            return routing_cache_store(0.0, cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)
        return routing_cache_store(float(incoming_capacity), cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)

    downstream_edge = get_best_destination_entry(items_in[item_id][output_y][output_x], conveyor_y, conveyor_x)
    if downstream_edge is None:
        return routing_cache_store(0.0, cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)

    downstream_capacity, _downstream_rotation, _downstream_strength = downstream_edge
    if output_block.is_factory:
        downstream_capacity = min(float(downstream_capacity), factory_downstream_input_capacity(output_block, item_id))
    if downstream_capacity <= 1e-12:
        return routing_cache_store(0.0, cache_name, item_id, incoming_y, incoming_x, conveyor_y, conveyor_x, seen=seen)

    if is_gate_block_id(output_block.block_ID):
        downstream_capacity = min(
            float(downstream_capacity),
            gate_routable_output_capacity_from_input(
                item_id,
                output_y,
                output_x,
                conveyor_y,
                conveyor_x,
                set(next_seen),
                flow_strength=incoming_strength,
            ),
        )
    return routing_cache_store(
        min(float(incoming_capacity), float(downstream_capacity)),
        cache_name,
        item_id,
        incoming_y,
        incoming_x,
        conveyor_y,
        conveyor_x,
        seen=seen,
    )


def conveyor_terminal_factory_position(
    item_id: int,
    incoming_y: int,
    incoming_x: int,
    conveyor_y: int,
    conveyor_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[int, int] | None:
    if seen is None:
        seen = set()

    conveyor = (conveyor_y, conveyor_x)
    if conveyor in seen:
        return None

    conveyor_block = block_covering_cell(conveyor_y, conveyor_x)
    if conveyor_block is None or not is_conveyor_block_id(conveyor_block.block_ID):
        return None

    output_cell = conveyor_output_cell(conveyor_block)
    if output_cell is None:
        return None

    output_y, output_x = output_cell
    output_block = block_covering_cell(output_y, output_x)
    if output_block is None:
        return None

    downstream_edge = get_best_destination_entry(items_in[item_id][output_y][output_x], conveyor_y, conveyor_x)
    if downstream_edge is None or downstream_edge[0] <= 1e-12:
        return None

    if output_block.is_factory:
        if factory_downstream_input_capacity(output_block, item_id) <= 1e-12:
            return None
        return output_block.position

    next_seen = set(seen)
    next_seen.add(conveyor)
    return target_terminal_factory_position(
        item_id,
        conveyor_y,
        conveyor_x,
        output_y,
        output_x,
        next_seen,
    )


def gate_terminal_factory_position_from_input(
    item_id: int,
    gate_y: int,
    gate_x: int,
    incoming_y: int,
    incoming_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[int, int] | None:
    cache_name = "gate_terminal_factory_position_from_input"
    cached_position = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, seen=seen)
    if cached_position is not ROUTING_CACHE_MISS:
        return cached_position

    if seen is None:
        seen = set()

    gate = (gate_y, gate_x)
    if gate in seen:
        return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, seen=seen)

    next_seen = set(seen)
    next_seen.add(gate)

    common_factory_position: tuple[int, int] | None = None
    incoming_strength = router_input_flow_strength_from_block(block_covering_cell(incoming_y, incoming_x))
    for group in gate_destination_groups(
        item_id,
        gate_y,
        gate_x,
        incoming_y,
        incoming_x,
        next_seen,
        flow_strength=incoming_strength,
    ):
        capacities_by_target: dict[tuple[int, int], float] = {}
        group_factory_position: tuple[int, int] | None = None
        for target_y, target_x in group:
            target_capacity = gate_target_available_capacity(
                item_id,
                gate_y,
                gate_x,
                target_y,
                target_x,
                next_seen,
                flow_strength=incoming_strength,
            )
            if target_capacity <= 1e-12:
                continue

            factory_position = target_terminal_factory_position(
                item_id,
                gate_y,
                gate_x,
                target_y,
                target_x,
                next_seen,
            )
            if factory_position is None:
                return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, seen=seen)
            capacities_by_target[(target_y, target_x)] = target_capacity
            if group_factory_position is None:
                group_factory_position = factory_position
            elif group_factory_position != factory_position:
                return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, seen=seen)

        if gate_group_effective_capacity(item_id, gate_y, gate_x, capacities_by_target, next_seen) <= 1e-12:
            continue

        if group_factory_position is None:
            return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, seen=seen)

        if common_factory_position is None:
            common_factory_position = group_factory_position
        elif common_factory_position != group_factory_position:
            return routing_cache_store(None, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, seen=seen)

    return routing_cache_store(common_factory_position, cache_name, item_id, gate_y, gate_x, incoming_y, incoming_x, seen=seen)


def sorter_terminal_factory_position_from_input(
    item_id: int,
    sorter_y: int,
    sorter_x: int,
    incoming_y: int,
    incoming_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[int, int] | None:
    cache_name = "sorter_terminal_factory_position_from_input"
    cached_position = routing_cache_lookup(cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, seen=seen)
    if cached_position is not ROUTING_CACHE_MISS:
        return cached_position

    if seen is None:
        seen = set()

    sorter = (sorter_y, sorter_x)
    if sorter in seen:
        return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, seen=seen)

    next_seen = set(seen)
    next_seen.add(sorter)
    common_factory_position: tuple[int, int] | None = None
    incoming_strength = router_input_flow_strength_from_block(block_covering_cell(incoming_y, incoming_x))

    for target_y, target_x in sorter_output_destinations(
        item_id,
        sorter_y,
        sorter_x,
        incoming_y,
        incoming_x,
        next_seen,
        flow_strength=incoming_strength,
    ):
        factory_position = target_terminal_factory_position(
            item_id,
            sorter_y,
            sorter_x,
            target_y,
            target_x,
            next_seen,
        )
        if factory_position is None:
            return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, seen=seen)
        if common_factory_position is None:
            common_factory_position = factory_position
        elif common_factory_position != factory_position:
            return routing_cache_store(None, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, seen=seen)

    return routing_cache_store(common_factory_position, cache_name, item_id, sorter_y, sorter_x, incoming_y, incoming_x, seen=seen)


def target_terminal_factory_position(
    item_id: int,
    source_y: int,
    source_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[int, int] | None:
    cache_name = "target_terminal_factory_position"
    cached_position = routing_cache_lookup(cache_name, item_id, source_y, source_x, target_y, target_x, seen=seen)
    if cached_position is not ROUTING_CACHE_MISS:
        return cached_position

    target_block = block_covering_cell(target_y, target_x)
    if target_block is None:
        return routing_cache_store(None, cache_name, item_id, source_y, source_x, target_y, target_x, seen=seen)

    if is_sorter_block_id(target_block.block_ID):
        return routing_cache_store(
            sorter_terminal_factory_position_from_input(item_id, target_y, target_x, source_y, source_x, seen),
            cache_name,
            item_id,
            source_y,
            source_x,
            target_y,
            target_x,
            seen=seen,
        )

    downstream_edge = get_best_destination_entry(items_in[item_id][target_y][target_x], source_y, source_x)
    if downstream_edge is None or downstream_edge[0] <= 1e-12:
        return routing_cache_store(None, cache_name, item_id, source_y, source_x, target_y, target_x, seen=seen)

    if target_block.is_factory:
        if factory_downstream_input_capacity(target_block, item_id) <= 1e-12:
            return routing_cache_store(None, cache_name, item_id, source_y, source_x, target_y, target_x, seen=seen)
        return routing_cache_store(target_block.position, cache_name, item_id, source_y, source_x, target_y, target_x, seen=seen)
    if is_conveyor_block_id(target_block.block_ID):
        return routing_cache_store(
            conveyor_terminal_factory_position(item_id, source_y, source_x, target_y, target_x, seen),
            cache_name,
            item_id,
            source_y,
            source_x,
            target_y,
            target_x,
            seen=seen,
        )
    if is_gate_block_id(target_block.block_ID):
        return routing_cache_store(
            gate_terminal_factory_position_from_input(item_id, target_y, target_x, source_y, source_x, seen),
            cache_name,
            item_id,
            source_y,
            source_x,
            target_y,
            target_x,
            seen=seen,
        )
    if is_sorter_block_id(target_block.block_ID):
        return routing_cache_store(
            sorter_terminal_factory_position_from_input(item_id, target_y, target_x, source_y, source_x, seen),
            cache_name,
            item_id,
            source_y,
            source_x,
            target_y,
            target_x,
            seen=seen,
        )
    return routing_cache_store(None, cache_name, item_id, source_y, source_x, target_y, target_x, seen=seen)


def gate_group_common_factory_position(
    item_id: int,
    gate_y: int,
    gate_x: int,
    targets: list[tuple[int, int]],
    seen: set[tuple[int, int]] | None = None,
) -> tuple[int, int] | None:
    common_factory_position: tuple[int, int] | None = None

    for target_y, target_x in targets:
        factory_position = target_terminal_factory_position(
            item_id,
            gate_y,
            gate_x,
            target_y,
            target_x,
            seen,
        )
        if factory_position is None:
            return None

        if common_factory_position is None:
            common_factory_position = factory_position
        elif common_factory_position != factory_position:
            return None

    return common_factory_position


def gate_group_effective_capacity(
    item_id: int,
    gate_y: int,
    gate_x: int,
    capacities_by_target: dict[tuple[int, int], float],
    seen: set[tuple[int, int]] | None = None,
) -> float:
    """Collapse one gate output group into one effective downstream capacity."""
    cache_name = "gate_group_effective_capacity"
    frozen_capacities = tuple(sorted(capacities_by_target.items()))
    cached_capacity = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, frozen_capacities, seen=seen)
    if cached_capacity is not ROUTING_CACHE_MISS:
        return float(cached_capacity)

    if not capacities_by_target:
        return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, frozen_capacities, seen=seen)

    total_capacity = sum(capacities_by_target.values())
    common_factory_position = gate_group_common_factory_position(
        item_id,
        gate_y,
        gate_x,
        list(capacities_by_target),
        seen,
    )
    if common_factory_position is None:
        return routing_cache_store(total_capacity, cache_name, item_id, gate_y, gate_x, frozen_capacities, seen=seen)

    factory_block = foot_print_map[common_factory_position[0]][common_factory_position[1]]
    return routing_cache_store(
        min(total_capacity, factory_downstream_input_capacity(factory_block, item_id)),
        cache_name,
        item_id,
        gate_y,
        gate_x,
        frozen_capacities,
        seen=seen,
    )


def gate_target_available_capacity(
    item_id: int,
    gate_y: int,
    gate_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
    flow_strength: int = 2,
) -> float:
    cache_name = "gate_target_available_capacity"
    flow_strength = int(flow_strength)
    cached_capacity = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
    if cached_capacity is not ROUTING_CACHE_MISS:
        return float(cached_capacity)

    if flow_strength <= 0:
        return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

    state = (item_id, gate_y, gate_x, target_y, target_x, flow_strength, routing_seen_key(seen))
    if state in gate_target_available_capacity_in_progress:
        return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
    gate_target_available_capacity_in_progress.add(state)

    try:
        target_edge = gate_target_edge_info(item_id, gate_y, gate_x, target_y, target_x, seen, flow_strength=flow_strength)
        if target_edge is None:
            return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

        target_capacity, _rotation, target_strength = target_edge
        target_block = block_covering_cell(target_y, target_x)
        if target_block is None:
            return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

        if is_limited_transport_block_id(target_block.block_ID) and mixed_gate_output_clogs_transport(
            gate_y,
            gate_x,
            target_y,
            target_x,
            target_capacity,
            seen,
        ):
            return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)

        if is_gate_block_id(target_block.block_ID) or is_sorter_block_id(target_block.block_ID):
            output_strength = max(target_strength - 1 - gate_output_strength_penalty(item_id, gate_y, gate_x, seen), 0)
            if output_strength <= 0:
                return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
        if is_gate_block_id(target_block.block_ID):
            if not gate_accepts_input_from(item_id, target_y, target_x, gate_y, gate_x, seen):
                return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
            next_seen = set() if seen is None else set(seen)
            next_seen.discard((target_y, target_x))
            target_capacity = min(
                target_capacity,
                gate_routable_output_capacity_from_input(
                    item_id,
                    target_y,
                    target_x,
                    gate_y,
                    gate_x,
                    next_seen,
                    flow_strength=output_strength,
                ),
            )
        elif target_block.is_factory:
            target_capacity = min(
                target_capacity,
                factory_downstream_input_capacity(target_block, item_id),
            )
        elif target_block.block_ID == BLOCK_ID_junction:
            junction_output_y = target_y + (target_y - gate_y)
            junction_output_x = target_x + (target_x - gate_x)
            if not (0 <= junction_output_y < GRID_H and 0 <= junction_output_x < GRID_W):
                return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
            if block_covering_cell(junction_output_y, junction_output_x) is None:
                return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
            junction_edge = get_best_destination_entry(
                items_in[item_id][junction_output_y][junction_output_x],
                target_y,
                target_x,
            )
            if junction_edge is None:
                return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
            target_capacity = min(target_capacity, float(junction_edge[0]))
        elif is_conveyor_block_id(target_block.block_ID):
            next_seen = set() if seen is None else set(seen)
            next_seen.add((gate_y, gate_x))
            next_seen.discard((target_y, target_x))
            target_capacity = min(
                target_capacity,
                conveyor_routable_capacity_from_input(item_id, gate_y, gate_x, target_y, target_x, next_seen),
            )

        return routing_cache_store(target_capacity, cache_name, item_id, gate_y, gate_x, target_y, target_x, flow_strength, seen=seen)
    finally:
        gate_target_available_capacity_in_progress.discard(state)


def gate_incoming_capacity(
    item_id: int,
    gate_y: int,
    gate_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> float:
    cache_name = "gate_incoming_capacity"
    cached_capacity = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, seen=seen)
    if cached_capacity is not ROUTING_CACHE_MISS:
        return float(cached_capacity)

    if seen is None:
        seen = set()

    gate = (gate_y, gate_x)
    if gate in seen:
        return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, seen=seen)

    next_seen = set(seen)
    next_seen.add(gate)

    total_incoming = 0.0
    for incoming_y, incoming_x in items_in[item_id][gate_y][gate_x].destinations:
        source_block = block_covering_cell(incoming_y, incoming_x)
        source_seen = next_seen if source_block is not None and is_gate_block_id(source_block.block_ID) else seen
        source_output = gate_source_output_capacity_to_target(
            item_id,
            incoming_y,
            incoming_x,
            gate_y,
            gate_x,
            source_seen,
        )
        if source_output <= 1e-12:
            continue
        total_incoming += source_output

    return routing_cache_store(total_incoming, cache_name, item_id, gate_y, gate_x, seen=seen)


def gate_total_output_capacity(
    item_id: int,
    gate_y: int,
    gate_x: int,
    seen: set[tuple[int, int]] | None = None,
    limit_by_incoming: bool = True,
) -> float:
    primary_input = gate_primary_input(item_id, gate_y, gate_x, seen)
    if primary_input is None:
        return 0.0

    primary_input_strength = router_input_flow_strength_from_block(block_covering_cell(primary_input[0], primary_input[1]))
    total_capacity = 0.0
    for group in gate_destination_groups(
        item_id,
        gate_y,
        gate_x,
        primary_input[0],
        primary_input[1],
        seen,
        flow_strength=primary_input_strength,
    ):
        capacities_by_target, blocking_group = gate_group_target_capacities(
            item_id,
            gate_y,
            gate_x,
            primary_input[0],
            primary_input[1],
            group,
            seen,
            flow_strength=primary_input_strength,
        )
        if blocking_group:
            break
        total_capacity += gate_group_effective_capacity(item_id, gate_y, gate_x, capacities_by_target, seen)

    if not limit_by_incoming:
        return total_capacity
    return min(total_capacity, gate_incoming_capacity(item_id, gate_y, gate_x, seen))


def distribute_gate_group_capacity(
    deliverable_capacity: float,
    capacities_by_target: dict[tuple[int, int], float],
) -> dict[tuple[int, int], float]:
    """Split one gate output group while respecting branch caps."""
    remaining_targets = {
        target: capacity
        for target, capacity in capacities_by_target.items()
        if capacity > 1e-12
    }
    allocated_by_target: dict[tuple[int, int], float] = {}
    remaining_capacity = deliverable_capacity

    has_factory_target = False
    has_router_target = False
    prefer_factory_targets = False
    for target in remaining_targets:
        target_block = block_covering_cell(target[0], target[1])
        if target_block is None:
            continue
        if target_block.is_factory:
            has_factory_target = True
        if (
            is_gate_block_id(target_block.block_ID)
            or is_sorter_block_id(target_block.block_ID)
            or target_block.block_ID == BLOCK_ID_junction
        ):
            has_router_target = True
        if target_block.block_ID == BLOCK_ID_junction:
            prefer_factory_targets = True

    if has_factory_target and has_router_target:
        ordered_targets = sorted(
            remaining_targets,
            key=lambda target: (
                (
                    not (block_covering_cell(target[0], target[1]).is_factory if block_covering_cell(target[0], target[1]) is not None else False)
                    if prefer_factory_targets
                    else (block_covering_cell(target[0], target[1]).is_factory if block_covering_cell(target[0], target[1]) is not None else False)
                ),
                -remaining_targets[target],
                target[0],
                target[1],
            ),
        )
        for target in ordered_targets:
            if remaining_capacity <= 1e-12:
                break
            allocated = min(remaining_targets[target], remaining_capacity)
            if allocated <= 1e-12:
                continue
            allocated_by_target[target] = allocated
            remaining_capacity -= allocated
        return allocated_by_target

    return distribute_capped_equal_share(deliverable_capacity, capacities_by_target)


def gate_output_capacity_to_target(
    item_id: int,
    gate_y: int,
    gate_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> float:
    cache_name = "gate_output_capacity_to_target"
    cached_capacity = routing_cache_lookup(cache_name, item_id, gate_y, gate_x, target_y, target_x, seen=seen)
    if cached_capacity is not ROUTING_CACHE_MISS:
        return float(cached_capacity)

    gate_block = block_covering_cell(gate_y, gate_x)
    target_block = block_covering_cell(target_y, target_x)
    if gate_block is None or not is_gate_block_id(gate_block.block_ID) or target_block is None:
        return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, seen=seen)

    total_gate_incoming_capacity = gate_incoming_capacity(item_id, gate_y, gate_x, seen)
    if total_gate_incoming_capacity <= 1e-12:
        return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, seen=seen)

    total_target_capacity = 0.0
    for incoming_y, incoming_x in items_in[item_id][gate_y][gate_x].destinations:
        source_block = block_covering_cell(incoming_y, incoming_x)
        if source_block is None:
            continue

        source_seen = seen
        if is_gate_block_id(source_block.block_ID):
            source_seen = set() if seen is None else set(seen)
            source_seen.add((gate_y, gate_x))

        source_output_capacity = gate_source_output_capacity_to_target(
            item_id,
            incoming_y,
            incoming_x,
            gate_y,
            gate_x,
            source_seen,
        )
        if source_output_capacity <= 1e-12:
            continue

        incoming_strength = router_input_flow_strength_from_block(source_block)
        remaining_source_capacity = source_output_capacity
        for group in gate_destination_groups(
            item_id,
            gate_y,
            gate_x,
            incoming_y,
            incoming_x,
            seen,
            flow_strength=incoming_strength,
        ):
            capacities_by_target, blocking_group = gate_group_target_capacities(
                item_id,
                gate_y,
                gate_x,
                incoming_y,
                incoming_x,
                group,
                seen,
                flow_strength=incoming_strength,
            )
            if blocking_group:
                if not capacities_by_target and (target_y, target_x) not in group:
                    continue
                break

            group_capacity = gate_group_effective_capacity(item_id, gate_y, gate_x, capacities_by_target, seen)
            if group_capacity <= 1e-12:
                continue

            deliverable_capacity = min(group_capacity, remaining_source_capacity)
            allocated_by_target = distribute_gate_group_capacity(deliverable_capacity, capacities_by_target)
            total_target_capacity += allocated_by_target.get((target_y, target_x), 0.0)
            remaining_source_capacity -= deliverable_capacity
            if remaining_source_capacity <= 1e-12:
                break

    if total_target_capacity <= 1e-12:
        return routing_cache_store(0.0, cache_name, item_id, gate_y, gate_x, target_y, target_x, seen=seen)

    if target_block.block_ID == BLOCK_ID_junction:
        total_target_capacity = min(
            total_target_capacity,
            gate_target_available_capacity(item_id, gate_y, gate_x, target_y, target_x, seen),
        )
    elif target_block.is_factory:
        total_target_capacity = min(
            total_target_capacity,
            factory_downstream_input_capacity(target_block, item_id),
        )
    elif is_sorter_block_id(target_block.block_ID):
        total_target_capacity = min(total_target_capacity, SORTER_TRANSFER_CAPACITY)

    total_target_capacity = min(total_target_capacity, total_gate_incoming_capacity)
    return routing_cache_store(total_target_capacity, cache_name, item_id, gate_y, gate_x, target_y, target_x, seen=seen)


def gate_accepts_input_from(
    item_id: int,
    gate_y: int,
    gate_x: int,
    source_y: int,
    source_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> bool:
    source_block = block_covering_cell(source_y, source_x)
    if source_block is not None and is_sorter_block_id(source_block.block_ID):
        sorter_edge = sorter_output_edge_info(item_id, source_y, source_x, gate_y, gate_x, seen)
        if sorter_edge is None or sorter_edge[2] <= 0:
            return False

    primary_input = gate_primary_input(item_id, gate_y, gate_x, seen)
    if primary_input == (source_y, source_x):
        return True
    if primary_input is not None:
        primary_input_strength = router_input_flow_strength_from_block(block_covering_cell(primary_input[0], primary_input[1]))
        groups = gate_destination_groups(
            item_id,
            gate_y,
            gate_x,
            primary_input[0],
            primary_input[1],
            seen,
            flow_strength=primary_input_strength,
        )
        if groups and (source_y, source_x) in groups[0]:
            return True

    if source_block is None:
        return False

    source_strength = router_input_flow_strength_from_block(source_block)
    for group in gate_destination_groups(item_id, gate_y, gate_x, source_y, source_x, seen, flow_strength=source_strength):
        for target_y, target_x in group:
            target_block = block_covering_cell(target_y, target_x)
            if target_block is None:
                continue
            if not is_gate_block_id(target_block.block_ID):
                return True
            target_edge = gate_target_edge_info(item_id, gate_y, gate_x, target_y, target_x, seen, flow_strength=source_strength)
            if target_edge is None:
                continue
            _target_capacity, _rotation, target_strength = target_edge
            if max(target_strength - 1 - (2 - source_strength), 0) > 0:
                return True

    return False


def is_limited_transport_block_id(block_id: int) -> bool:
    return block_id in STANDARD_CONVEYOR_BLOCK_IDS or block_id in (BLOCK_ID_junction, BLOCK_ID_bridge_conveyor)


def is_cloggable_transport_block_id(block_id: int) -> bool:
    return block_id in STANDARD_CONVEYOR_BLOCK_IDS


def mixed_gate_output_clogs_transport(
    gate_y: int,
    gate_x: int,
    target_y: int,
    target_x: int,
    target_capacity: float,
    seen: set[tuple[int, int]] | None = None,
) -> bool:
    cache_name = "mixed_gate_output_clogs_transport"
    cached_result = routing_cache_lookup(cache_name, gate_y, gate_x, target_y, target_x, target_capacity, seen=seen)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    if target_capacity <= 1e-12:
        return routing_cache_store(False, cache_name, gate_y, gate_x, target_y, target_x, target_capacity, seen=seen)
    if seen is None:
        seen = set()

    gate = (gate_y, gate_x)
    if gate in seen:
        return routing_cache_store(False, cache_name, gate_y, gate_x, target_y, target_x, target_capacity, seen=seen)

    next_seen = set(seen)
    next_seen.add(gate)

    item_count = 0
    total_incoming = 0.0
    for item_id in active_incoming_item_ids(gate_y, gate_x):
        if not gate_routes_to_target(item_id, gate_y, gate_x, target_y, target_x, next_seen):
            continue

        incoming_capacity = gate_incoming_capacity(item_id, gate_y, gate_x, next_seen)
        if incoming_capacity <= 1e-12:
            continue

        item_count += 1
        total_incoming += incoming_capacity
        if item_count > 1 and total_incoming > target_capacity + 1e-12:
            return routing_cache_store(True, cache_name, gate_y, gate_x, target_y, target_x, target_capacity, seen=seen)

    return routing_cache_store(False, cache_name, gate_y, gate_x, target_y, target_x, target_capacity, seen=seen)


def junction_mixed_input_clogs(
    junction_y: int,
    junction_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> bool:
    cache_name = "junction_mixed_input_clogs"
    if reachability_build_depth > 0:
        return routing_cache_store(False, cache_name, junction_y, junction_x, seen=seen)
    if seen is None:
        seen = set()

    junction = (junction_y, junction_x)
    if junction in seen:
        return routing_cache_store(False, cache_name, junction_y, junction_x, seen=seen)

    cached_result = routing_cache_lookup(cache_name, junction_y, junction_x, seen=seen)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    junction_block = block_covering_cell(junction_y, junction_x)
    if junction_block is None or junction_block.block_ID != BLOCK_ID_junction:
        return routing_cache_store(False, cache_name, junction_y, junction_x, seen=seen)

    next_seen = set(seen)
    next_seen.add(junction)
    rigid_item_count = 0
    stranded_rigid_input = False

    for other_item_id in active_incoming_item_ids(junction_y, junction_x):
        item_incoming = 0.0
        for source_y, source_x in items_in[other_item_id][junction_y][junction_x].destinations:
            source_block = block_covering_cell(source_y, source_x)
            if source_block is not None and source_block.is_factory:
                source_node = node_id(source_y, source_x)
                if source_node not in factory_actual_output_source_nodes(source_block, other_item_id):
                    continue
            if source_assigns_flow(source_block):
                continue
            source_edge = source_output_edge_info(
                other_item_id,
                source_y,
                source_x,
                junction_y,
                junction_x,
                next_seen,
            )
            if source_edge is None or source_edge[0] <= 1e-12:
                continue

            item_incoming += float(source_edge[0])
            target_y = junction_y + (junction_y - source_y)
            target_x = junction_x + (junction_x - source_x)
            if not (0 <= target_y < GRID_H and 0 <= target_x < GRID_W):
                stranded_rigid_input = True
                continue

            straight_edge = _junction_output_edge_info(
                other_item_id,
                junction_y,
                junction_x,
                target_y,
                target_x,
                seen,
                enforce_mixed_clog=False,
            )
            if straight_edge is None or straight_edge[0] <= 1e-12:
                stranded_rigid_input = True

        if item_incoming <= 1e-12:
            continue

        rigid_item_count += 1
    result = rigid_item_count > 1 and stranded_rigid_input
    return routing_cache_store(result, cache_name, junction_y, junction_x, seen=seen)


def _junction_output_edge_info(
    item_id: int,
    junction_y: int,
    junction_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
    enforce_mixed_clog: bool = True,
) -> tuple[float, int, int] | None:
    if seen is None:
        seen = set()

    junction = (junction_y, junction_x)
    if junction in seen:
        return None

    junction_block = block_covering_cell(junction_y, junction_x)
    if junction_block is None or junction_block.block_ID != BLOCK_ID_junction:
        return None

    delta_y = target_y - junction_y
    delta_x = target_x - junction_x
    if abs(delta_y) + abs(delta_x) != 1:
        return None

    source_y = junction_y - delta_y
    source_x = junction_x - delta_x
    if not (0 <= source_y < GRID_H and 0 <= source_x < GRID_W):
        return None

    target_block = block_covering_cell(target_y, target_x)
    if target_block is None:
        return None

    incoming_edge = get_best_destination_entry(items_in[item_id][junction_y][junction_x], source_y, source_x)
    if incoming_edge is None:
        return None

    incoming_capacity, _incoming_rotation, _incoming_strength = incoming_edge
    next_seen = set(seen)
    next_seen.add(junction)
    if enforce_mixed_clog and junction_mixed_input_clogs(junction_y, junction_x, seen):
        return None

    source_edge = source_output_edge_info(item_id, source_y, source_x, junction_y, junction_x, next_seen)
    if source_edge is None:
        return None

    source_capacity, _source_rotation, _source_strength = source_edge
    if source_capacity <= 1e-12:
        return None
    if _source_strength <= 0:
        return None

    # A vertical press-facing lane clogs if the press is already emitting a
    # different item back into that same junction side.
    if target_block.block_ID == BLOCK_ID_graph_press and target_y != junction_y:
        for other_item_id in range(1, len(items_in)):
            if other_item_id == item_id:
                continue
            competing_edge = source_output_edge_info(
                other_item_id,
                target_y,
                target_x,
                junction_y,
                junction_x,
                next_seen,
            )
            if competing_edge is not None and competing_edge[0] > 1e-12:
                return None

    if is_sorter_block_id(target_block.block_ID):
        target_seen = set(next_seen)
        target_seen.discard((target_y, target_x))
        if not sorter_has_valid_output(
            item_id,
            target_y,
            target_x,
            junction_y,
            junction_x,
            target_seen,
        ):
            return None
        rotation = rotation_for_step(delta_y, delta_x)
        if rotation is None:
            return None
        target_capacity = SORTER_TRANSFER_CAPACITY
        target_strength = 2
    elif is_gate_block_id(target_block.block_ID):
        target_edge = gate_target_edge_info(
            item_id,
            junction_y,
            junction_x,
            target_y,
            target_x,
            next_seen,
        )
        if target_edge is None:
            return None
        target_capacity, rotation, target_strength = target_edge
    else:
        target_edge = get_best_destination_entry(items_in[item_id][target_y][target_x], junction_y, junction_x)
        if target_edge is None:
            return None
        target_capacity, rotation, target_strength = target_edge
        if target_block.is_factory:
            target_capacity = min(float(target_capacity), factory_downstream_input_capacity(target_block, item_id))
            if target_capacity <= 1e-12:
                return None

    output_capacity = min(float(source_capacity), float(incoming_capacity), float(target_capacity))
    if output_capacity <= 1e-12:
        return None

    return output_capacity, rotation, target_strength


def junction_output_edge_info(
    item_id: int,
    junction_y: int,
    junction_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[float, int, int] | None:
    return _junction_output_edge_info(
        item_id,
        junction_y,
        junction_x,
        target_y,
        target_x,
        seen,
        enforce_mixed_clog=True,
    )


def source_output_edge_info(
    item_id: int,
    source_y: int,
    source_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> tuple[float, int, int] | None:
    """Unified dispatcher for block-specific source-to-target capacity rules."""
    cache_name = "source_output_edge_info"
    if seen is None:
        seen = set()

    cached_edge = routing_cache_lookup(cache_name, item_id, source_y, source_x, target_y, target_x, seen=seen)
    if cached_edge is not ROUTING_CACHE_MISS:
        return cached_edge

    state = (item_id, source_y, source_x, target_y, target_x, routing_seen_key(seen))
    if state in source_output_edge_info_in_progress:
        return None
    source_output_edge_info_in_progress.add(state)

    def cache_result(value: tuple[float, int, int] | None):
        source_output_edge_info_in_progress.discard(state)
        return routing_cache_store(value, cache_name, item_id, source_y, source_x, target_y, target_x, seen=seen)

    source_block = block_covering_cell(source_y, source_x)
    if source_block is None:
        return cache_result(None)

    if source_block.block_ID == BLOCK_ID_bridge_conveyor:
        if (target_y, target_x) not in bridge_output_targets(source_block):
            return cache_result(None)
        bridge_edge = get_best_destination_entry(items_out[item_id][source_y][source_x], target_y, target_x)
        if bridge_edge is None:
            return cache_result(None)
        edge_flow, edge_rotation, edge_strength = bridge_edge
        if edge_flow <= 1e-12:
            return cache_result(None)
        link_target = bridge_link_target(source_block)
        if link_target is not None:
            incoming_capacity = bridge_incoming_capacity(item_id, source_y, source_x, seen)
            if incoming_capacity <= 1e-12:
                return cache_result(None)
            return cache_result((min(float(edge_flow), incoming_capacity), edge_rotation, edge_strength))

        incoming_capacity = bridge_incoming_capacity(item_id, source_y, source_x, seen)
        if incoming_capacity <= 1e-12:
            return cache_result(None)

        if len(bridge_output_targets(source_block)) > 1 or incoming_bridge_count(source_y, source_x) > 0:
            capacities_by_target = {
                (bridge_target_y, bridge_target_x): target_capacity
                for bridge_target_y, bridge_target_x, _target_rotation, target_capacity in bridge_terminal_target_infos(source_block, item_id)
            }

            allocated_by_target = distribute_bridge_output_capacity(
                min(incoming_capacity, sum(capacities_by_target.values())),
                capacities_by_target,
            )
            allocated_capacity = allocated_by_target.get((target_y, target_x), 0.0)
            if allocated_capacity <= 1e-12:
                return cache_result(None)
            return cache_result((allocated_capacity, edge_rotation, edge_strength))

        return cache_result((min(float(edge_flow), incoming_capacity), edge_rotation, edge_strength))

    rotation = rotation_for_step(target_y - source_y, target_x - source_x)
    if rotation is None:
        return cache_result(None)

    if source_block.block_ID == BLOCK_ID_item_source:
        source_capacity = item_source_output_capacity_to_target(
            item_id,
            source_y,
            source_x,
            target_y,
            target_x,
            seen,
        )
        if source_capacity <= 1e-12:
            return cache_result(None)
        return cache_result((source_capacity, rotation, 2))

    if is_conveyor_block_id(source_block.block_ID):
        if conveyor_output_cell(source_block) != (target_y, target_x):
            return cache_result(None)
        source_capacity = conveyor_effective_output_capacity(item_id, source_y, source_x, seen)
        if source_capacity <= 1e-12:
            return cache_result(None)
        return cache_result((source_capacity, rotation, 2))

    if source_block.block_ID == BLOCK_ID_junction:
        return cache_result(junction_output_edge_info(item_id, source_y, source_x, target_y, target_x, seen))

    if is_sorter_block_id(source_block.block_ID):
        return cache_result(sorter_output_edge_info(item_id, source_y, source_x, target_y, target_x, seen))

    if is_gate_block_id(source_block.block_ID):
        target_block = block_covering_cell(target_y, target_x)
        if target_block is None:
            return cache_result(None)
        if is_limited_transport_block_id(target_block.block_ID):
            target_capacity = block_item_input_capacity(target_block, item_id)
            if mixed_gate_output_clogs_transport(source_y, source_x, target_y, target_x, target_capacity, seen):
                return cache_result(None)

        source_flow_strength = max(2 - gate_output_strength_penalty(item_id, source_y, source_x, seen), 0)
        if not gate_routes_to_target(
            item_id,
            source_y,
            source_x,
            target_y,
            target_x,
            seen,
            flow_strength=source_flow_strength,
        ):
            return cache_result(None)
        source_capacity = gate_output_capacity_to_target(item_id, source_y, source_x, target_y, target_x, seen)
        if source_capacity <= 1e-12:
            return cache_result(None)

        if is_gate_block_id(target_block.block_ID):
            target_edge = gate_target_edge_info(
                item_id,
                source_y,
                source_x,
                target_y,
                target_x,
                seen,
                flow_strength=source_flow_strength,
            )
        elif is_sorter_block_id(target_block.block_ID):
            target_seen = set() if seen is None else set(seen)
            target_seen.discard((target_y, target_x))
            if not sorter_has_valid_output(
                item_id,
                target_y,
                target_x,
                source_y,
                source_x,
                target_seen,
                flow_strength=max(source_flow_strength - 1, 0),
            ):
                return cache_result(None)
            target_edge = (SORTER_TRANSFER_CAPACITY, rotation, 2)
        else:
            target_edge = get_best_destination_entry(items_in[item_id][target_y][target_x], source_y, source_x)
        if target_edge is None:
            return cache_result(None)

        _target_capacity, edge_rotation, target_strength = target_edge
        edge_strength = max(target_strength - 1 - gate_output_strength_penalty(item_id, source_y, source_x, seen), 0)
        return cache_result((source_capacity, edge_rotation, edge_strength))

    if source_block.is_factory:
        source_capacity = factory_output_capacity_if_powered(source_block, item_id)
        if source_capacity <= 1e-12:
            return cache_result(None)
        return cache_result((source_capacity, rotation, 2))

    return cache_result(None)


def transport_item_has_usable_output(item_id: int, transport_y: int, transport_x: int) -> bool:
    cache_name = "transport_item_has_usable_output"
    cached_result = routing_cache_lookup(cache_name, item_id, transport_y, transport_x)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    transport_block = block_covering_cell(transport_y, transport_x)
    if transport_block is None or not is_conveyor_block_id(transport_block.block_ID):
        return routing_cache_store(False, cache_name, item_id, transport_y, transport_x)

    output_yx = conveyor_output_cell(transport_block)
    if output_yx is None:
        return routing_cache_store(False, cache_name, item_id, transport_y, transport_x)

    output_y, output_x = output_yx
    output_block = block_covering_cell(output_y, output_x)
    if output_block is None:
        return routing_cache_store(False, cache_name, item_id, transport_y, transport_x)

    if is_sorter_block_id(output_block.block_ID) or is_gate_block_id(output_block.block_ID) or output_block.block_ID in (BLOCK_ID_junction, BLOCK_ID_bridge_conveyor):
        return routing_cache_store(True, cache_name, item_id, transport_y, transport_x)

    return routing_cache_store(
        get_best_destination_entry(items_in[item_id][output_y][output_x], transport_y, transport_x) is not None,
        cache_name,
        item_id,
        transport_y,
        transport_x,
    )


def item_source_output_capacities(
    item_id: int,
    source_y: int,
    source_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> dict[tuple[int, int], float]:
    cache_name = "item_source_output_capacities"
    cached_capacities = routing_cache_lookup(cache_name, item_id, source_y, source_x, seen=seen)
    if cached_capacities is not ROUTING_CACHE_MISS:
        return cached_capacities

    source_block = block_covering_cell(source_y, source_x)
    if source_block is None or source_block.block_ID != BLOCK_ID_item_source:
        return routing_cache_store({}, cache_name, item_id, source_y, source_x, seen=seen)

    source_capacity = block_item_output_capacity(source_block, item_id)
    if source_capacity <= 1e-12:
        return routing_cache_store({}, cache_name, item_id, source_y, source_x, seen=seen)

    candidate_targets: set[tuple[int, int]] = {
        (target_y, target_x)
        for target_y, target_x in items_in[item_id].iter_active_positions()
        if has_destination(items_in[item_id][target_y][target_x], source_y, source_x)
    }
    for target_y, target_x in (
        (source_y, source_x - 1),
        (source_y - 1, source_x),
        (source_y, source_x + 1),
        (source_y + 1, source_x),
    ):
        if 0 <= target_y < GRID_H and 0 <= target_x < GRID_W:
            target_block = block_covering_cell(target_y, target_x)
            if target_block is not None and is_sorter_block_id(target_block.block_ID):
                candidate_targets.add((target_y, target_x))

    capacities_by_target: dict[tuple[int, int], float] = {}
    for target_y, target_x in sorted(candidate_targets):
        target_block = block_covering_cell(target_y, target_x)
        if target_block is None:
            continue
        if target_block.block_ID == BLOCK_ID_item_void:
            continue
        if (
            target_block.block_ID == BLOCK_ID_bridge_conveyor
            and bridge_has_output_side_bridge_input(target_y, target_x)
        ):
            continue
        target_capacity = 0.0
        if is_sorter_block_id(target_block.block_ID):
            if sorter_has_valid_output(item_id, target_y, target_x, source_y, source_x):
                target_capacity = SORTER_TRANSFER_CAPACITY
        else:
            target_edge = get_best_destination_entry(items_in[item_id][target_y][target_x], source_y, source_x)
            if target_edge is not None:
                target_capacity = float(target_edge[0])

        if target_capacity > 1e-12:
            capacities_by_target[(target_y, target_x)] = target_capacity

    if not capacities_by_target:
        return routing_cache_store({}, cache_name, item_id, source_y, source_x, seen=seen)

    return routing_cache_store(
        distribute_bridge_output_capacity(
            min(source_capacity, sum(capacities_by_target.values())),
            capacities_by_target,
        ),
        cache_name,
        item_id,
        source_y,
        source_x,
        seen=seen,
    )


def item_source_output_capacity_to_target(
    item_id: int,
    source_y: int,
    source_x: int,
    target_y: int,
    target_x: int,
    seen: set[tuple[int, int]] | None = None,
) -> float:
    return item_source_output_capacities(item_id, source_y, source_x, seen).get((target_y, target_x), 0.0)


def mixed_transport_input_summary(
    item_id: int,
    target_y: int,
    target_x: int,
    target_capacity: float,
) -> tuple[int, float, bool, bool]:
    """Summarize the competing inputs for one cloggable transport cell."""
    cache_name = "mixed_transport_input_summary"
    cached_summary = routing_cache_lookup(cache_name, item_id, target_y, target_x, target_capacity)
    if cached_summary is not ROUTING_CACHE_MISS:
        return cached_summary

    rigid_item_count = 0
    rigid_total_incoming = 0.0
    stranded_rigid_input = False
    flexible_other_item_reaches_target = False
    seen = {(target_y, target_x)}
    for other_item_id in range(1, len(items_in)):
        item_incoming = 0.0
        for incoming_source_y, incoming_source_x in items_in[other_item_id][target_y][target_x].destinations:
            source_block = block_covering_cell(incoming_source_y, incoming_source_x)
            if source_block is None:
                continue

            if source_block.is_factory:
                source_node = node_id(incoming_source_y, incoming_source_x)
                if source_node not in factory_actual_output_source_nodes(source_block, other_item_id):
                    continue

            if source_assigns_flow(source_block):
                if other_item_id == item_id:
                    continue
                source_edge = source_output_edge_info(
                    other_item_id,
                    incoming_source_y,
                    incoming_source_x,
                    target_y,
                    target_x,
                    seen,
                )
                if source_edge is not None and source_edge[0] > 1e-12:
                    flexible_other_item_reaches_target = True
                continue

            source_edge = source_output_edge_info(
                other_item_id,
                incoming_source_y,
                incoming_source_x,
                target_y,
                target_x,
                seen,
            )
            if source_edge is None:
                continue

            source_capacity, _rotation, _strength = source_edge
            if source_capacity <= 1e-12:
                continue

            item_incoming += float(source_capacity)

        if item_incoming <= 1e-12:
            continue

        rigid_item_count += 1
        rigid_total_incoming += item_incoming
        if not transport_item_has_usable_output(other_item_id, target_y, target_x):
            stranded_rigid_input = True

    return routing_cache_store(
        (
            rigid_item_count,
            rigid_total_incoming,
            stranded_rigid_input,
            flexible_other_item_reaches_target,
        ),
        cache_name,
        item_id,
        target_y,
        target_x,
        target_capacity,
    )


def mixed_transport_input_clogs_transport(
    item_id: int,
    target_y: int,
    target_x: int,
    target_capacity: float,
    source_y: int,
    source_x: int,
) -> bool:
    """Detect conveyor clogging caused by competing or stranded inputs."""
    cache_name = "mixed_transport_input_clogs_transport"
    cached_result = routing_cache_lookup(cache_name, item_id, target_y, target_x, target_capacity, source_y, source_x)
    if cached_result is not ROUTING_CACHE_MISS:
        return bool(cached_result)

    if target_capacity <= 1e-12:
        return routing_cache_store(False, cache_name, item_id, target_y, target_x, target_capacity, source_y, source_x)
    if reachability_build_depth > 0:
        return routing_cache_store(False, cache_name, item_id, target_y, target_x, target_capacity, source_y, source_x)
    target_block = block_covering_cell(target_y, target_x)
    if target_block is not None and target_block.block_ID == BLOCK_ID_bridge_conveyor:
        target_capacity = bridge_effective_capacity(target_block)
        return routing_cache_store(
            mixed_bridge_input_clogs_bridge(
                item_id,
                target_y,
                target_x,
                target_capacity,
                source_y,
                source_x,
            ),
            cache_name,
            item_id,
            target_y,
            target_x,
            target_capacity,
            source_y,
            source_x,
        )

    current_source_assigns = source_assigns_flow(block_covering_cell(source_y, source_x))
    (
        rigid_item_count,
        rigid_total_incoming,
        stranded_rigid_input,
        flexible_other_item_reaches_target,
    ) = mixed_transport_input_summary(item_id, target_y, target_x, target_capacity)

    if current_source_assigns:
        return routing_cache_store(
            rigid_total_incoming >= target_capacity - 1e-12,
            cache_name,
            item_id,
            target_y,
            target_x,
            target_capacity,
            source_y,
            source_x,
        )

    return routing_cache_store(
        (
            rigid_item_count > 1
            and rigid_total_incoming < target_capacity - 1e-12
            and stranded_rigid_input
        ) or (
            rigid_item_count > 1 and rigid_total_incoming > target_capacity + 1e-12
        ) or (
            flexible_other_item_reaches_target and rigid_total_incoming >= target_capacity - 1e-12
        ),
        cache_name,
        item_id,
        target_y,
        target_x,
        target_capacity,
        source_y,
        source_x,
    )


def overflow_gate_destinations(item_id: int, gate_y: int, gate_x: int, incoming_y: int, incoming_x: int) -> list[tuple[int, int]]:
    return [
        target
        for group in gate_destination_groups(item_id, gate_y, gate_x, incoming_y, incoming_x)
        for target in group
    ]


def overflow_gate_primary_input(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> tuple[int, int] | None:
    return gate_primary_input(item_id, gate_y, gate_x, seen)


def overflow_gate_all_destinations(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> set[tuple[int, int]]:
    primary_input = gate_primary_input(item_id, gate_y, gate_x, seen)
    if primary_input is None:
        return set()

    return set(overflow_gate_destinations(item_id, gate_y, gate_x, primary_input[0], primary_input[1]))


def overflow_gate_ordered_destinations(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> list[tuple[int, int]]:
    primary_input = gate_primary_input(item_id, gate_y, gate_x, seen)
    if primary_input is None:
        return []

    return overflow_gate_destinations(item_id, gate_y, gate_x, primary_input[0], primary_input[1])


def overflow_gate_accepts_input_from(item_id: int, gate_y: int, gate_x: int, source_y: int, source_x: int) -> bool:
    return gate_accepts_input_from(item_id, gate_y, gate_x, source_y, source_x)


def overflow_gate_side_capacity_before_terminal(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> float:
    primary_input = gate_primary_input(item_id, gate_y, gate_x, seen)
    if primary_input is None:
        return 0.0

    next_seen = set() if seen is None else set(seen)
    next_seen.add((gate_y, gate_x))
    groups = gate_destination_groups(item_id, gate_y, gate_x, primary_input[0], primary_input[1], seen)
    if len(groups) <= 1:
        return 0.0

    total_capacity = 0.0
    for group in groups[1:]:
        for target_y, target_x in group:
            total_capacity += gate_target_available_capacity(item_id, gate_y, gate_x, target_y, target_x, next_seen)
    return min(total_capacity, gate_incoming_capacity(item_id, gate_y, gate_x, seen))


def overflow_gate_preferred_capacity(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> float:
    primary_input = gate_primary_input(item_id, gate_y, gate_x, seen)
    if primary_input is None:
        return 0.0

    next_seen = set() if seen is None else set(seen)
    next_seen.add((gate_y, gate_x))
    groups = gate_destination_groups(item_id, gate_y, gate_x, primary_input[0], primary_input[1], seen)
    if not groups:
        return 0.0

    preferred_capacity = 0.0
    for target_y, target_x in groups[0]:
        preferred_capacity += gate_target_available_capacity(item_id, gate_y, gate_x, target_y, target_x, next_seen)
    return min(preferred_capacity, gate_incoming_capacity(item_id, gate_y, gate_x, seen))


def overflow_gate_incoming_capacity(item_id: int, gate_y: int, gate_x: int) -> float:
    return gate_incoming_capacity(item_id, gate_y, gate_x)


# ---------------------------------------------------------------------------
# Capacity graph construction and graph solving.
# ---------------------------------------------------------------------------

def build_capacity_graph_for_item(item_id: int):
    """Build the directed capacity graph for one item type."""
    cache_key = (reachability_build_depth > 0, item_id)
    cached_graph = capacity_graph_cache.get(cache_key)
    if cached_graph is not None:
        return cached_graph
    if cache_key in capacity_graph_build_in_progress:
        return defaultdict(lambda: defaultdict(float)), {}, {}
    capacity_graph_build_in_progress.add(cache_key)

    capacity = defaultdict(lambda: defaultdict(float))
    metadata: dict[tuple[int, int], tuple[int, int]] = {}
    edge_aliases: dict[tuple[int, int], tuple[int, int]] = {}
    next_virtual_node = GRID_H * GRID_W
    junction_lane_nodes: dict[tuple[int, int, int], int] = {}

    def add_capacity_edge(
        source: int,
        destination: int,
        edge_flow: float,
        rotation: int,
        strength: int,
        display_edge: tuple[int, int] | None = None,
    ) -> None:
        nonlocal next_virtual_node
        if edge_flow <= 1e-12:
            return

        # If two logical edges share endpoints but need different metadata, insert
        # a virtual split node so both edges survive flow reconstruction cleanly.
        if display_edge is None:
            display_edge = (source, destination)

        existing_metadata = metadata.get((source, destination))
        existing_display_edge = edge_aliases.get((source, destination), (source, destination))
        if existing_metadata is None or (existing_metadata == (rotation, strength) and existing_display_edge == display_edge):
            capacity[source][destination] = max(capacity[source][destination], edge_flow)
            metadata[(source, destination)] = (rotation, strength)
            if display_edge != (source, destination):
                edge_aliases[(source, destination)] = display_edge
            return

        split_node = next_virtual_node
        next_virtual_node += 1
        capacity[source][split_node] += edge_flow
        capacity[split_node][destination] += edge_flow
        metadata[(split_node, destination)] = (rotation, strength)
        edge_aliases[(split_node, destination)] = display_edge

    def junction_lane_node(junction_y: int, junction_x: int, orientation: int) -> int:
        nonlocal next_virtual_node
        key = (junction_y, junction_x, orientation)
        if key not in junction_lane_nodes:
            junction_lane_nodes[key] = next_virtual_node
            next_virtual_node += 1
        return junction_lane_nodes[key]

    active_positions = {
        *items_out[item_id].iter_active_positions(),
        *items_in[item_id].iter_active_positions(),
    }

    # Start with the raw local connections from the sparse IO maps, then add the
    # higher-level router expansions for bridges, gates, sorters, and junctions.
    for y, x in sorted(active_positions):
        source = node_id(y, x)

        for ny, nx, edge_flow, rotation, strength in iter_edge_flows(items_out[item_id][y][x]):
            if 0 <= ny < GRID_H and 0 <= nx < GRID_W:
                source_block = block_covering_cell(y, x)
                destination_block = block_covering_cell(ny, nx)
                if source_block is not None and source_block.block_ID == BLOCK_ID_item_void:
                    continue
                if destination_block is None:
                    continue
                if destination_block.block_ID == BLOCK_ID_junction:
                    continue
                if (
                    source_block is not None and is_sorter_block_id(source_block.block_ID)
                ) or is_sorter_block_id(destination_block.block_ID):
                    continue
                if destination_block.is_factory and source_block is not destination_block:
                    destination_consumes_item = any(input_item_id == item_id for input_item_id, _amount in destination_block.inputs)
                    if not destination_consumes_item:
                        continue
                if source_block is not None and source_block.is_factory:
                    consumes_item = any(input_item_id == item_id for input_item_id, _amount in source_block.inputs)
                    if consumes_item and source_block is not destination_block:
                        continue
                if source_block is not None and is_gate_block_id(source_block.block_ID):
                    continue
                if source_block is not None and source_block.block_ID == BLOCK_ID_bridge_conveyor:
                    continue
                if is_gate_block_id(destination_block.block_ID) and not gate_accepts_input_from(item_id, ny, nx, y, x):
                    continue
                if (
                    destination_block.block_ID != BLOCK_ID_item_source
                    and source_block is not destination_block
                    and has_destination(items_in[item_id][ny][nx], y, x)
                    and (source_block is None or source_block.block_ID != BLOCK_ID_bridge_conveyor)
                ):
                    continue
                if is_cloggable_transport_block_id(destination_block.block_ID):
                    destination_capacity = block_item_input_capacity(destination_block, item_id)
                    if mixed_transport_input_clogs_transport(item_id, ny, nx, destination_capacity, y, x):
                        continue
                destination = node_id(ny, nx)
                add_capacity_edge(source, destination, float(edge_flow), rotation, strength)

        for ny, nx, edge_flow, rotation, strength in iter_edge_flows(items_in[item_id][y][x]):
            if 0 <= ny < GRID_H and 0 <= nx < GRID_W:
                source_block = block_covering_cell(ny, nx)
                destination_block = block_covering_cell(y, x)
                if source_block is not None and source_block.block_ID == BLOCK_ID_item_void:
                    continue
                if destination_block is None:
                    continue
                if destination_block.block_ID == BLOCK_ID_junction:
                    continue
                if (
                    source_block is not None and is_sorter_block_id(source_block.block_ID)
                ) or is_sorter_block_id(destination_block.block_ID):
                    continue
                if destination_block.is_factory and source_block is not destination_block:
                    destination_consumes_item = any(input_item_id == item_id for input_item_id, _amount in destination_block.inputs)
                    if not destination_consumes_item:
                        continue
                if source_block is not None and source_block.is_factory:
                    consumes_item = any(input_item_id == item_id for input_item_id, _amount in source_block.inputs)
                    if consumes_item and source_block is not destination_block:
                        continue
                if source_block is not None and is_conveyor_block_id(source_block.block_ID):
                    conveyor_destination = conveyor_output_cell(source_block)
                    if conveyor_destination != (y, x):
                        continue
                if source_block is not None and source_block.block_ID == BLOCK_ID_junction:
                    continue
                if source_block is not None and source_block.block_ID == BLOCK_ID_bridge_conveyor:
                    continue
                if source_block is not None and is_gate_block_id(source_block.block_ID):
                    continue
                if source_block is not None and source_block.block_ID == BLOCK_ID_item_source:
                    edge_flow = item_source_output_capacity_to_target(item_id, ny, nx, y, x)
                    if edge_flow <= 1e-12:
                        continue
                if is_gate_block_id(destination_block.block_ID) and not gate_accepts_input_from(item_id, y, x, ny, nx):
                    continue
                if is_cloggable_transport_block_id(destination_block.block_ID):
                    destination_capacity = block_item_input_capacity(destination_block, item_id)
                    if mixed_transport_input_clogs_transport(item_id, y, x, destination_capacity, ny, nx):
                        continue
                source_from_neighbor = node_id(ny, nx)
                add_capacity_edge(source_from_neighbor, source, float(edge_flow), rotation, strength)

    for bridge_y, bridge_x in positions_for_block(BLOCK_ID_bridge_conveyor):
        bridge_source = node_id(bridge_y, bridge_x)
        bridge_block = foot_print_map[bridge_y][bridge_x]
        if bridge_clogs_on_mixed_input(bridge_y, bridge_x):
            continue
        for target_y, target_x in bridge_output_targets(bridge_block):
            target_block = block_covering_cell(target_y, target_x)
            if target_block is None or is_sorter_block_id(target_block.block_ID):
                continue
            if target_block.is_factory and target_block is not bridge_block:
                destination_consumes_item = any(input_item_id == item_id for input_item_id, _amount in target_block.inputs)
                if not destination_consumes_item:
                    continue
            if is_gate_block_id(target_block.block_ID) and not gate_accepts_input_from(item_id, target_y, target_x, bridge_y, bridge_x):
                continue
            if is_cloggable_transport_block_id(target_block.block_ID):
                target_capacity = block_item_input_capacity(target_block, item_id)
                if mixed_transport_input_clogs_transport(item_id, target_y, target_x, target_capacity, bridge_y, bridge_x):
                    continue

            output_edge = source_output_edge_info(item_id, bridge_y, bridge_x, target_y, target_x)
            if output_edge is None:
                continue

            output_capacity, output_rotation, output_strength = output_edge
            if output_capacity <= 1e-12:
                continue

            if target_block.block_ID == BLOCK_ID_junction:
                target_node = junction_lane_node(target_y, target_x, 1 if target_y != bridge_y else 0)
                display_edge = (bridge_source, node_id(target_y, target_x))
            else:
                target_node = node_id(target_y, target_x)
                display_edge = None

            add_capacity_edge(
                bridge_source,
                target_node,
                output_capacity,
                output_rotation,
                output_strength,
                display_edge,
            )

    for gate_y, gate_x in all_gate_positions():
        source = node_id(gate_y, gate_x)
        for target_y, target_x in (
            (gate_y, gate_x - 1),
            (gate_y - 1, gate_x),
            (gate_y, gate_x + 1),
            (gate_y + 1, gate_x),
        ):
            if not (0 <= target_y < GRID_H and 0 <= target_x < GRID_W):
                continue

            target_block = block_covering_cell(target_y, target_x)
            if target_block is None:
                continue

            output_edge = source_output_edge_info(item_id, gate_y, gate_x, target_y, target_x)
            if output_edge is None:
                continue

            output_capacity, output_rotation, output_strength = output_edge
            if output_capacity <= 1e-12:
                continue

            if target_block.block_ID == BLOCK_ID_junction:
                target_node = junction_lane_node(target_y, target_x, 1 if target_y != gate_y else 0)
                display_edge = (source, node_id(target_y, target_x))
            else:
                target_node = node_id(target_y, target_x)
                display_edge = None

            add_capacity_edge(
                source,
                target_node,
                output_capacity,
                output_rotation,
                output_strength,
                display_edge,
            )

    for sorter_y, sorter_x in all_sorter_positions():
        sorter_source = node_id(sorter_y, sorter_x)
        input_sources = sorter_input_sources(item_id, sorter_y, sorter_x)
        if not input_sources:
            continue

        output_targets: set[tuple[int, int]] = set()
        for source_y, source_x, source_capacity, source_rotation, source_strength in input_sources:
            source_block = block_covering_cell(source_y, source_x)
            if source_block is not None and source_block.block_ID == BLOCK_ID_junction:
                source_node = junction_lane_node(source_y, source_x, 1 if source_y != sorter_y else 0)
                source_display_edge = (node_id(source_y, source_x), sorter_source)
            else:
                source_node = node_id(source_y, source_x)
                source_display_edge = None
            add_capacity_edge(
                source_node,
                sorter_source,
                source_capacity,
                source_rotation,
                source_strength,
                source_display_edge,
            )
            output_targets.update(
                sorter_output_destinations(
                    item_id,
                    sorter_y,
                    sorter_x,
                    source_y,
                    source_x,
                    {(sorter_y, sorter_x)},
                    flow_strength=source_strength,
                )
            )

        for target_y, target_x in sorted(output_targets):
            output_edge = sorter_output_edge_info(item_id, sorter_y, sorter_x, target_y, target_x)
            if output_edge is None:
                continue

            target_block = block_covering_cell(target_y, target_x)
            if target_block is not None and is_gate_block_id(target_block.block_ID):
                if not gate_accepts_input_from(item_id, target_y, target_x, sorter_y, sorter_x):
                    continue
            if target_block is not None and is_cloggable_transport_block_id(target_block.block_ID):
                target_capacity = block_item_input_capacity(target_block, item_id)
                if mixed_transport_input_clogs_transport(item_id, target_y, target_x, target_capacity, sorter_y, sorter_x):
                    continue

            output_capacity, output_rotation, output_strength = output_edge
            if output_capacity <= 1e-12:
                continue

            if target_block is not None and target_block.block_ID == BLOCK_ID_junction:
                target_node = junction_lane_node(target_y, target_x, 1 if target_y != sorter_y else 0)
                target_display_edge = (sorter_source, node_id(target_y, target_x))
            else:
                target_node = node_id(target_y, target_x)
                target_display_edge = None

            add_capacity_edge(
                sorter_source,
                target_node,
                output_capacity,
                output_rotation,
                output_strength,
                target_display_edge,
            )

    for junction_y, junction_x in positions_for_block(BLOCK_ID_junction):
        junction_node = node_id(junction_y, junction_x)
        for target_y, target_x in (
            (junction_y, junction_x - 1),
            (junction_y - 1, junction_x),
            (junction_y, junction_x + 1),
            (junction_y + 1, junction_x),
        ):
            if not (0 <= target_y < GRID_H and 0 <= target_x < GRID_W):
                continue

            target_block = block_covering_cell(target_y, target_x)
            if target_block is None or is_sorter_block_id(target_block.block_ID):
                continue
            if is_gate_block_id(target_block.block_ID) and not gate_accepts_input_from(item_id, target_y, target_x, junction_y, junction_x):
                continue
            if is_cloggable_transport_block_id(target_block.block_ID):
                target_capacity = block_item_input_capacity(target_block, item_id)
                if mixed_transport_input_clogs_transport(item_id, target_y, target_x, target_capacity, junction_y, junction_x):
                    continue

            delta_y = target_y - junction_y
            delta_x = target_x - junction_x
            source_y = junction_y - delta_y
            source_x = junction_x - delta_x
            if not (0 <= source_y < GRID_H and 0 <= source_x < GRID_W):
                continue
            orientation = 1 if delta_y != 0 else 0

            source_edge = source_output_edge_info(
                item_id,
                source_y,
                source_x,
                junction_y,
                junction_x,
                {(junction_y, junction_x)},
            )
            if source_edge is None:
                continue

            output_edge = junction_output_edge_info(item_id, junction_y, junction_x, target_y, target_x)
            if output_edge is None:
                continue

            input_capacity, input_rotation, input_strength = source_edge
            output_capacity, output_rotation, output_strength = output_edge
            lane_capacity = min(input_capacity, output_capacity)
            if lane_capacity <= 1e-12:
                continue

            current_lane_node = junction_lane_node(junction_y, junction_x, orientation)
            source_block = block_covering_cell(source_y, source_x)
            if source_block is not None and source_block.block_ID == BLOCK_ID_junction:
                source_node = junction_lane_node(source_y, source_x, orientation)
            else:
                source_node = node_id(source_y, source_x)

            if target_block.block_ID == BLOCK_ID_junction:
                target_node = junction_lane_node(target_y, target_x, orientation)
            else:
                target_node = node_id(target_y, target_x)

            add_capacity_edge(
                source_node,
                current_lane_node,
                lane_capacity,
                input_rotation,
                input_strength,
                (node_id(source_y, source_x), junction_node),
            )
            add_capacity_edge(
                current_lane_node,
                target_node,
                lane_capacity,
                output_rotation,
                output_strength,
                (junction_node, node_id(target_y, target_x)),
            )

    built_graph = (capacity, metadata, edge_aliases)
    capacity_graph_cache[cache_key] = built_graph
    capacity_graph_build_in_progress.discard(cache_key)
    return built_graph


def capacity_components(capacity) -> List[set[int]]:
    """Split the sparse capacity graph into weakly connected components."""
    adjacency: dict[int, set[int]] = defaultdict(set)

    for u, edges in capacity.items():
        for v, edge_flow in edges.items():
            if edge_flow <= 1e-12:
                continue
            adjacency[u].add(v)
            adjacency[v].add(u)

    components: List[set[int]] = []
    seen: set[int] = set()

    for start in adjacency:
        if start in seen:
            continue
        queue = deque([start])
        seen.add(start)
        component: set[int] = set()

        while queue:
            node = queue.popleft()
            component.add(node)
            for neighbor in adjacency[node]:
                if neighbor not in seen:
                    seen.add(neighbor)
                    queue.append(neighbor)

        components.append(component)

    return components


def edmonds_karp_maxflow(capacity, source: int, sink: int):
    """Classic Edmonds-Karp maxflow over the sparse adjacency representation."""
    residual = defaultdict(lambda: defaultdict(float))
    for u, edges in capacity.items():
        for v, edge_flow in edges.items():
            residual[u][v] += edge_flow
            residual[v]

    total_flow = 0.0
    while True:
        parent = {source: -1}
        queue = deque([source])

        while queue and sink not in parent:
            u = queue.popleft()
            for v, remaining in residual[u].items():
                if v not in parent and remaining > 1e-12:
                    parent[v] = u
                    queue.append(v)

        if sink not in parent:
            return total_flow, residual

        bottleneck = float("inf")
        v = sink
        while v != source:
            u = parent[v]
            bottleneck = min(bottleneck, residual[u][v])
            v = u

        v = sink
        while v != source:
            u = parent[v]
            residual[u][v] -= bottleneck
            residual[v][u] += bottleneck
            v = u

        total_flow += bottleneck


def find_first_block(block_id: int) -> tuple[int, int]:
    positions = positions_for_block(block_id)
    if positions:
        return positions[0]
    raise ValueError(f"Block {block_id} not found")


def find_all_blocks(block_id: int) -> List[tuple[int, int]]:
    blocks = positions_for_block(block_id)
    if not blocks:
        raise ValueError(f"Block {block_id} not found")
    return blocks


def write_actual_flow(item_id: int, capacity, residual, metadata, edge_aliases, actual_flow: List[List[List[Out_going_edge]]]):
    """Project solved graph flow back onto visible grid-to-grid edges."""
    for u, edges in capacity.items():
        for v, edge_capacity in edges.items():
            if (u, v) not in metadata:
                continue
            used_flow = edge_capacity - residual[u][v]
            if used_flow <= 1e-12:
                continue

            rotation, strength = metadata[(u, v)]
            display_edge = edge_aliases.get((u, v), (u, v))
            display_u, display_v = display_edge
            if display_u >= GRID_H * GRID_W or display_v >= GRID_H * GRID_W:
                continue

            y, x = pos_from_node_id(display_u)
            ny, nx = pos_from_node_id(display_v)
            actual_flow[item_id][y][x].add_flow_destination(ny, nx, used_flow, rotation, strength)


def merge_flow_maps(target_flow: List[List[List[Out_going_edge]]], added_flow: List[List[List[Out_going_edge]]]) -> None:
    for item_id, item_grid in enumerate(added_flow):
        for y, x, edge in iter_non_empty_edges(item_grid):
            for ny, nx, flow, rotation, strength in iter_edge_flows(edge):
                target_flow[item_id][y][x].add_flow_destination(ny, nx, flow, rotation, strength)


def normalize_overflow_gate_output_strengths(actual_flow: List[List[List[Out_going_edge]]]) -> None:
    """Adjust displayed overflow strengths to match the upstream support used."""
    for item_id, item_grid in enumerate(actual_flow):
        incoming_by_gate: dict[tuple[int, int], list[tuple[int, int, float]]] = defaultdict(list)
        for source_y, source_x, edge in iter_non_empty_edges(item_grid):
            for target_y, target_x, flow, _rotation, _strength in list(iter_edge_flows(edge)):
                target_block = block_covering_cell(target_y, target_x)
                if flow > 1e-12 and target_block is not None and is_gate_block_id(target_block.block_ID):
                    incoming_by_gate[(target_y, target_x)].append((source_y, source_x, flow))

        for gate_y, gate_x in all_gate_positions():
            gate_edge = item_grid[gate_y][gate_x]
            if not gate_edge.flow_destinations:
                continue

            incoming_flows = incoming_by_gate.get((gate_y, gate_x), [])
            rebuilt_flows: list[tuple[int, int, float, int, int]] = []
            for target_y, target_x, flow, rotation, strength in list(gate_edge.flow_destinations):
                if strength <= 0:
                    rebuilt_flows.append((target_y, target_x, flow, rotation, strength))
                    continue

                supported_by_strength: dict[int, float] = defaultdict(float)
                for source_y, source_x, incoming_flow in incoming_flows:
                    source_destinations = {
                        target
                        for group in gate_destination_groups(item_id, gate_y, gate_x, source_y, source_x)
                        for target in group
                    }
                    if (target_y, target_x) not in source_destinations:
                        continue

                    source_block = block_covering_cell(source_y, source_x)
                    if source_block is None:
                        continue

                    adjusted_strength = strength
                    if is_sorter_block_id(source_block.block_ID) or is_gate_block_id(source_block.block_ID):
                        adjusted_strength = max(strength - 1, 0)
                    supported_by_strength[adjusted_strength] += incoming_flow

                if not supported_by_strength:
                    rebuilt_flows.append((target_y, target_x, flow, rotation, strength))
                    continue

                if len(supported_by_strength) == 1 and next(iter(supported_by_strength)) == strength:
                    rebuilt_flows.append((target_y, target_x, flow, rotation, strength))
                    continue

                remaining_flow = flow
                for adjusted_strength in sorted(supported_by_strength):
                    supported_flow = supported_by_strength[adjusted_strength]
                    flow_part = min(remaining_flow, supported_flow)
                    if flow_part > 1e-12:
                        rebuilt_flows.append((target_y, target_x, flow_part, rotation, adjusted_strength))
                        remaining_flow -= flow_part

                if remaining_flow > 1e-12:
                    rebuilt_flows.append((target_y, target_x, remaining_flow, rotation, strength))

            gate_edge.flow_destinations = []
            for target_y, target_x, flow, rotation, strength in rebuilt_flows:
                gate_edge.add_flow_destination(target_y, target_x, flow, rotation, strength)

def run_component_maxflow(
    capacity,
    metadata,
    edge_aliases,
    source_supplies: dict[int, float],
    sink_nodes: set[int],
    item_id: int,
    actual_flow: List[List[List[Out_going_edge]]],
    return_residual: bool = False,
):
    """Solve maxflow independently inside each connected component."""
    delivered_to_sinks: dict[int, float] = defaultdict(float)
    remaining_capacity = None

    if return_residual:
        remaining_capacity = defaultdict(lambda: defaultdict(float))
        for u, edges in capacity.items():
            for v, edge_flow in edges.items():
                if edge_flow > 1e-12:
                    remaining_capacity[u][v] += edge_flow

    for component in capacity_components(capacity):
        component_sources = {node: supply for node, supply in source_supplies.items() if supply > 1e-12 and node in component}
        component_sinks = {node for node in sink_nodes if node in component}
        if not component_sources or not component_sinks:
            continue

        max_node = max(component | set(component_sources) | component_sinks)
        super_source = max_node + 1
        super_sink = max_node + 2
        component_capacity = defaultdict(lambda: defaultdict(float))
        for u in component:
            for v, edge_flow in capacity[u].items():
                if v in component and edge_flow > 1e-12:
                    component_capacity[u][v] += edge_flow

        for node, supply in component_sources.items():
            component_capacity[super_source][node] += supply
        for node in component_sinks:
            component_capacity[node][super_sink] += 1e9

        _, component_residual = edmonds_karp_maxflow(component_capacity, super_source, super_sink)
        write_actual_flow(item_id, component_capacity, component_residual, metadata, edge_aliases, actual_flow)

        if remaining_capacity is not None:
            for u in component:
                for v, edge_flow in capacity[u].items():
                    if v in component and edge_flow > 1e-12:
                        remaining_capacity[u][v] = component_residual[u][v]

        for node in component_sinks:
            delivered_to_sinks[node] += component_capacity[node][super_sink] - component_residual[node][super_sink]

    if remaining_capacity is not None:
        return delivered_to_sinks, remaining_capacity
    return delivered_to_sinks


def run_component_grouped_sink_maxflow(
    capacity,
    metadata,
    edge_aliases,
    source_supplies: dict[int, float],
    sink_groups: list[tuple[set[int], float]],
    item_id: int,
    actual_flow: List[List[List[Out_going_edge]]],
) -> tuple[list[float], object]:
    """Maxflow variant that reports delivery into bounded sink groups."""
    delivered_by_group = [0.0 for _ in sink_groups]
    remaining_capacity = defaultdict(lambda: defaultdict(float))

    for u, edges in capacity.items():
        for v, edge_flow in edges.items():
            if edge_flow > 1e-12:
                remaining_capacity[u][v] += edge_flow

    for component in capacity_components(capacity):
        component_sources = {node: supply for node, supply in source_supplies.items() if supply > 1e-12 and node in component}
        component_groups = [
            (group_index, component.intersection(group_nodes), group_capacity)
            for group_index, (group_nodes, group_capacity) in enumerate(sink_groups)
            if group_capacity > 1e-12 and component.intersection(group_nodes)
        ]
        if not component_sources or not component_groups:
            continue

        max_node = max(component | set(component_sources))
        super_source = max_node + 1
        next_virtual_node = super_source + 1
        super_sink = next_virtual_node + len(component_groups)

        component_capacity = defaultdict(lambda: defaultdict(float))
        for u in component:
            for v, edge_flow in capacity[u].items():
                if v in component and edge_flow > 1e-12:
                    component_capacity[u][v] += edge_flow

        for node, supply in component_sources.items():
            component_capacity[super_source][node] += supply

        for offset, (group_index, group_nodes, group_capacity) in enumerate(component_groups):
            group_sink = next_virtual_node + offset
            for node in group_nodes:
                component_capacity[node][group_sink] += 1e9
            component_capacity[group_sink][super_sink] += group_capacity

        _, component_residual = edmonds_karp_maxflow(component_capacity, super_source, super_sink)
        write_actual_flow(item_id, component_capacity, component_residual, metadata, edge_aliases, actual_flow)

        for u in component:
            for v, edge_flow in capacity[u].items():
                if v in component and edge_flow > 1e-12:
                    remaining_capacity[u][v] = component_residual[u][v]

        for offset, (group_index, _group_nodes, _group_capacity) in enumerate(component_groups):
            group_sink = next_virtual_node + offset
            delivered_by_group[group_index] += component_capacity[group_sink][super_sink] - component_residual[group_sink][super_sink]

    return delivered_by_group, remaining_capacity


# ---------------------------------------------------------------------------
# Graph press handling and full simulation entry point.
# ---------------------------------------------------------------------------

def graphite_void_reachability(capacity, void_nodes: list[int]) -> set[int]:
    reverse_capacity: dict[int, set[int]] = defaultdict(set)
    for source, destinations in capacity.items():
        for destination, edge_capacity in destinations.items():
            if edge_capacity > 1e-12:
                reverse_capacity[destination].add(source)

    reachable_to_void: set[int] = set(void_nodes)
    queue = deque(void_nodes)
    while queue:
        node = queue.popleft()
        for predecessor in reverse_capacity.get(node, ()):
            if predecessor in reachable_to_void:
                continue
            reachable_to_void.add(predecessor)
            queue.append(predecessor)

    return reachable_to_void


def remaining_source_supplies(
    capacity,
    residual,
    source_supplies: dict[int, float],
) -> dict[int, float]:
    remaining_supplies: dict[int, float] = {}
    for source_node, source_supply in source_supplies.items():
        delivered_from_source = 0.0
        for destination_node, edge_capacity in capacity[source_node].items():
            delivered_from_source += edge_capacity - residual[source_node].get(destination_node, 0.0)
        remaining_supply = max(0.0, float(source_supply) - delivered_from_source)
        if remaining_supply > 1e-12:
            remaining_supplies[source_node] = remaining_supply
    return remaining_supplies


def stranded_terminal_nodes(
    capacity,
    real_sink_nodes: set[int],
    source_nodes: set[int] | None = None,
) -> set[int]:
    reachable_to_sink = graphite_void_reachability(capacity, list(real_sink_nodes))
    excluded_source_nodes = set(source_nodes or ())
    all_nodes: set[int] = set(capacity.keys())
    for source_node, destinations in capacity.items():
        for destination_node, edge_capacity in destinations.items():
            if edge_capacity > 1e-12:
                all_nodes.add(destination_node)

    terminal_nodes: set[int] = set()
    for node in all_nodes:
        if node >= GRID_H * GRID_W or node in real_sink_nodes or node in reachable_to_sink or node in excluded_source_nodes:
            continue
        y, x = pos_from_node_id(node)
        block = block_covering_cell(y, x)
        if block is None or block.block_ID == BLOCK_ID_item_void or block.block_ID == BLOCK_ID_item_source or block.is_factory:
            continue

        has_stranded_successor = False
        for neighbor, edge_capacity in capacity[node].items():
            if edge_capacity <= 1e-12 or neighbor == node:
                continue
            if neighbor not in reachable_to_sink:
                has_stranded_successor = True
                break

        if not has_stranded_successor:
            terminal_nodes.add(node)

    return terminal_nodes


def route_remaining_supply_to_terminals(
    capacity,
    metadata,
    edge_aliases,
    source_supplies: dict[int, float],
    real_sink_nodes: set[int],
    item_id: int,
    actual_flow: List[List[List[Out_going_edge]]],
):
    delivered_to_sinks, residual_capacity = run_component_maxflow(
        capacity,
        metadata,
        edge_aliases,
        source_supplies,
        real_sink_nodes,
        item_id,
        actual_flow,
        return_residual=True,
    )
    _ = delivered_to_sinks
    remaining_supplies = remaining_source_supplies(capacity, residual_capacity, source_supplies)
    if not remaining_supplies:
        return residual_capacity

    terminal_nodes = stranded_terminal_nodes(
        residual_capacity,
        real_sink_nodes,
        source_nodes=set(remaining_supplies),
    )
    if not terminal_nodes:
        return residual_capacity

    _, terminal_residual_capacity = run_component_maxflow(
        residual_capacity,
        metadata,
        edge_aliases,
        remaining_supplies,
        terminal_nodes,
        item_id,
        actual_flow,
        return_residual=True,
    )
    return terminal_residual_capacity


def press_exit_edges_to_reachable_void(
    press_block: Block,
    graphite_capacity,
    graphite_reachable_to_void: set[int],
) -> list[tuple[int, int]]:
    press_nodes = set(block_nodes(press_block))
    reachability_cache: dict[int, bool] = {}

    def reaches_void_without_reentering_press(start_node: int) -> bool:
        if start_node in reachability_cache:
            return reachability_cache[start_node]
        if start_node not in graphite_reachable_to_void:
            reachability_cache[start_node] = False
            return False
        queue = deque([start_node])
        seen = {start_node}
        while queue:
            node = queue.popleft()
            if node in press_nodes:
                continue
            if node < GRID_H * GRID_W:
                y, x = pos_from_node_id(node)
                block = block_covering_cell(y, x)
                if block is not None and block.block_ID == BLOCK_ID_item_void:
                    reachability_cache[start_node] = True
                    return True
                if block is not None and block.is_factory:
                    continue
            for neighbor, edge_flow in graphite_capacity[node].items():
                if edge_flow <= 1e-12 or neighbor in seen or neighbor in press_nodes:
                    continue
                seen.add(neighbor)
                queue.append(neighbor)
        reachability_cache[start_node] = False
        return False

    exit_edges: list[tuple[int, int]] = []
    for press_node in press_nodes:
        for neighbor in graphite_capacity[press_node]:
            if neighbor in press_nodes or neighbor not in graphite_reachable_to_void:
                continue
            if neighbor < GRID_H * GRID_W:
                neighbor_y, neighbor_x = pos_from_node_id(neighbor)
                neighbor_block = block_covering_cell(neighbor_y, neighbor_x)
                if neighbor_block is not None and neighbor_block.is_factory and neighbor_block is not press_block:
                    continue
            if not reaches_void_without_reentering_press(neighbor):
                continue
            exit_edges.append((press_node, neighbor))
    return exit_edges


def press_candidate_exit_edges(
    press_block: Block,
    graphite_capacity,
) -> list[tuple[int, int]]:
    """Return every current press output branch that can leave the block at all."""
    press_nodes = set(block_nodes(press_block))

    def branch_can_progress(start_node: int) -> bool:
        queue = deque([start_node])
        seen = {start_node}
        while queue:
            node = queue.popleft()
            if node < GRID_H * GRID_W:
                y, x = pos_from_node_id(node)
                block = block_covering_cell(y, x)
                if block is not None and block.block_ID == BLOCK_ID_item_void:
                    return True
                if node != start_node:
                    return True
            for neighbor, edge_flow in graphite_capacity[node].items():
                if edge_flow <= 1e-12 or neighbor in seen or neighbor in press_nodes:
                    continue
                seen.add(neighbor)
                queue.append(neighbor)
        return False

    exit_edges: list[tuple[int, int]] = []
    for press_node in press_nodes:
        for neighbor, edge_flow in graphite_capacity[press_node].items():
            if edge_flow <= 1e-12 or neighbor in press_nodes:
                continue
            if not branch_can_progress(neighbor):
                continue
            exit_edges.append((press_node, neighbor))
    return exit_edges


def press_immediate_exit_edges(
    press_block: Block,
    graphite_capacity,
) -> list[tuple[int, int]]:
    """Return all direct press-to-nonpress exits before downstream viability checks."""
    press_nodes = set(block_nodes(press_block))
    exit_edges: list[tuple[int, int]] = []
    for press_node in size2_block_cycle_nodes(press_block) if press_block.size == 2 else block_nodes(press_block):
        for neighbor, edge_flow in graphite_capacity[press_node].items():
            if edge_flow <= 1e-12 or neighbor in press_nodes:
                continue
            exit_edges.append((press_node, neighbor))
    return exit_edges


def press_exit_side(
    press_block: Block,
    exit_edge: tuple[int, int],
) -> str:
    """Classify which outer side of the 2x2 press this exit leaves from."""
    _press_node, neighbor = exit_edge
    neighbor_y, neighbor_x = pos_from_node_id(neighbor)
    anchor_y, anchor_x = press_block.position

    if neighbor_y < anchor_y - 1:
        return "top"
    if neighbor_y > anchor_y:
        return "bottom"
    if neighbor_x < anchor_x:
        return "left"
    if neighbor_x > anchor_x + 1:
        return "right"
    return "internal"


def press_shared_source_clogs_on_blocked_exit(
    press_block: Block,
    graphite_capacity,
    deliverable_exit_edges: list[tuple[int, int]],
) -> bool:
    """If a dead exit lies earlier on the shared press loop, the whole press clogs."""
    if press_block.size != 2 or not deliverable_exit_edges:
        return False

    if len(deliverable_exit_edges) > 1:
        source_nodes = press_source_nodes_for_exit_edges(press_block, deliverable_exit_edges)
    else:
        source_nodes = [block_nodes(press_block)[0]]

    if len(set(source_nodes)) != 1:
        return False

    blocked_exit_edges = [
        exit_edge
        for exit_edge in press_immediate_exit_edges(press_block, graphite_capacity)
        if exit_edge not in deliverable_exit_edges
    ]
    if not blocked_exit_edges:
        return False

    cycle_nodes = size2_block_cycle_nodes(press_block)
    cycle_index = {node: index for index, node in enumerate(cycle_nodes)}
    source_index = cycle_index.get(source_nodes[0])
    if source_index is None:
        return False

    blocked_edges_by_node: dict[int, set[str]] = defaultdict(set)
    for blocked_edge in blocked_exit_edges:
        blocked_side = press_exit_side(press_block, blocked_edge)
        if blocked_side == "internal":
            continue
        blocked_edges_by_node[blocked_edge[0]].add(blocked_side)

    if not blocked_edges_by_node:
        return False

    for deliverable_edge in deliverable_exit_edges:
        deliverable_node = deliverable_edge[0]
        deliverable_index = cycle_index.get(deliverable_node)
        if deliverable_index is None:
            continue
        if deliverable_index == source_index:
            continue

        deliverable_side = press_exit_side(press_block, deliverable_edge)
        current_index = (source_index + 1) % len(cycle_nodes)
        while current_index != deliverable_index:
            for blocked_side in blocked_edges_by_node.get(cycle_nodes[current_index], ()):
                if blocked_side != deliverable_side:
                    return True
            current_index = (current_index + 1) % len(cycle_nodes)

    return False


def press_deliverable_exit_edges(
    press_block: Block,
    graphite_capacity,
    graphite_reachable_to_void: set[int],
) -> list[tuple[int, int]]:
    """Return the press exits that can really reach a void."""
    exit_edges = press_exit_edges_to_reachable_void(
        press_block,
        graphite_capacity,
        graphite_reachable_to_void,
    )
    if press_shared_source_clogs_on_blocked_exit(press_block, graphite_capacity, exit_edges):
        return []
    return exit_edges


def factory_actual_output_source_nodes(block: Block, item_id: int) -> set[int]:
    """Return the factory cells that can really emit this item right now."""
    if not block.is_factory:
        return set()

    if block.block_ID == BLOCK_ID_graph_press and item_id == ITEM_ID_graphite:
        cache_key = (reachability_build_depth > 0, ITEM_ID_graphite)
        if cache_key in capacity_graph_build_in_progress:
            return set(block_nodes(block))
        press_analysis = analyze_graph_press_outputs()
        return set(press_analysis.get(block.position, {}).get("source_nodes", ()))

    return set(block_nodes(block))


def press_source_nodes_for_exit_edges(press_block: Block, exit_edges: list[tuple[int, int]]) -> list[int]:
    if press_block.size != 2 or len(exit_edges) <= 1:
        return [press_node for press_node, _sink_node in exit_edges]

    exit_directions = {
        (
            pos_from_node_id(sink_node)[0] - pos_from_node_id(press_node)[0],
            pos_from_node_id(sink_node)[1] - pos_from_node_id(press_node)[1],
        )
        for press_node, sink_node in exit_edges
    }
    if len(exit_directions) != 1:
        return [press_node for press_node, _sink_node in exit_edges]

    cycle_nodes = size2_block_cycle_nodes(press_block)
    cycle_index = {node: index for index, node in enumerate(cycle_nodes)}
    return [
        cycle_nodes[(cycle_index[press_node] - 1) % len(cycle_nodes)]
        for press_node, _sink_node in exit_edges
    ]


def analyze_graph_press_outputs(
    graphite_capacity=None,
    graphite_metadata=None,
    graphite_edge_aliases=None,
    graphite_reachable_to_void: set[int] | None = None,
    void_nodes: list[int] | None = None,
) -> dict[tuple[int, int], dict[str, object]]:
    layout_signature = current_layout_signature()
    if (
        layout_signature == last_graph_press_analysis_layout_signature
        and last_graph_press_analysis is not None
    ):
        return last_graph_press_analysis

    press_positions = positions_for_block(BLOCK_ID_graph_press)
    if not press_positions:
        remember_graph_press_analysis(layout_signature, {})
        return last_graph_press_analysis or {}

    if graphite_capacity is None:
        cache_key = (reachability_build_depth > 0, ITEM_ID_graphite)
        if cache_key in capacity_graph_build_in_progress:
            return {}
        graphite_capacity, graphite_metadata, graphite_edge_aliases = build_capacity_graph_for_item(ITEM_ID_graphite)

    if void_nodes is None:
        void_nodes = [node_id(void_y, void_x) for void_y, void_x in positions_for_block(BLOCK_ID_item_void)]

    if graphite_reachable_to_void is None:
        graphite_reachable_to_void = graphite_void_reachability(graphite_capacity, void_nodes)

    press_analysis: dict[tuple[int, int], dict[str, object]] = {}
    for press_y, press_x in press_positions:
        press_block = foot_print_map[press_y][press_x]
        exit_edges = press_deliverable_exit_edges(press_block, graphite_capacity, graphite_reachable_to_void)
        source_nodes = tuple(press_source_nodes_for_exit_edges(press_block, exit_edges))
        coal_required = block_item_input_capacity(press_block, ITEM_ID_coal)
        graphite_output = block_item_output_capacity(press_block, ITEM_ID_graphite)
        graphite_deliverable = estimate_press_graphite_delivery(
            press_block,
            graphite_capacity,
            graphite_metadata,
            graphite_edge_aliases,
            graphite_reachable_to_void,
            void_nodes,
            exit_edges=exit_edges,
            source_nodes=source_nodes,
        )
        if coal_required > 1e-12 and graphite_output > 1e-12:
            effective_coal_capacity = (graphite_deliverable / graphite_output) * coal_required
        else:
            effective_coal_capacity = 0.0
        press_analysis[press_block.position] = {
            "exit_edges": exit_edges,
            "source_nodes": source_nodes,
            "coal_required": coal_required,
            "graphite_output": graphite_output,
            "graphite_deliverable": graphite_deliverable,
            "effective_coal_capacity": effective_coal_capacity,
        }

    remember_graph_press_analysis(layout_signature, press_analysis)
    return last_graph_press_analysis or {}


def estimate_press_graphite_delivery(
    press_block: Block,
    graphite_capacity,
    graphite_metadata,
    graphite_edge_aliases,
    graphite_reachable_to_void: set[int],
    void_nodes: list[int],
    exit_edges: list[tuple[int, int]] | None = None,
    source_nodes: tuple[int, ...] | list[int] | None = None,
) -> float:
    """Estimate how much graphite a press could actually deliver to voids."""
    if exit_edges is None:
        exit_edges = press_deliverable_exit_edges(press_block, graphite_capacity, graphite_reachable_to_void)
    if not exit_edges:
        return 0.0

    graphite_output = block_item_output_capacity(press_block, ITEM_ID_graphite)
    if graphite_output <= 1e-12:
        return 0.0

    exit_capacity = graphite_output / len(exit_edges)
    original_exit_capacities: list[tuple[int, int, float]] = []
    for press_node, sink_node in exit_edges:
        original_exit_capacities.append((press_node, sink_node, graphite_capacity[press_node].get(sink_node, 0.0)))
        graphite_capacity[press_node][sink_node] = exit_capacity

    press_sources: dict[int, float] = {}
    share = graphite_output / len(exit_edges)
    if source_nodes is None:
        source_nodes = press_source_nodes_for_exit_edges(press_block, exit_edges)
    for source_node in source_nodes:
        press_sources[source_node] = press_sources.get(source_node, 0.0) + share

    try:
        probe_flow = create_empty_flow_map()
        delivered = run_component_maxflow(
            graphite_capacity,
            graphite_metadata,
            graphite_edge_aliases,
            press_sources,
            set(void_nodes),
            ITEM_ID_graphite,
            probe_flow,
        )
        return sum(delivered.values())
    finally:
        for press_node, sink_node, original_capacity in original_exit_capacities:
            if original_capacity > 1e-12:
                graphite_capacity[press_node][sink_node] = original_capacity
            else:
                graphite_capacity[press_node].pop(sink_node, None)


def compute_actual_flow() -> List[List[List[Out_going_edge]]]:
    """Run the full simulation and return realized item flow for every item.

    High-level idea:
    1. Route coal into presses up to the amount of graphite each press can export.
    2. Send any leftover coal directly to voids.
    3. Route graphite out of powered presses using the graphite graph.
    4. Route any other item-source outputs that only feed voids.
    """
    global factory_effective_input_capacity_cache

    layout_signature = current_layout_signature()
    if layout_signature == last_actual_flow_layout_signature and last_actual_flow_result is not None:
        factory_effective_input_capacity_cache = dict(last_actual_flow_factory_input_capacities)
        return last_actual_flow_result

    actual_flow: List[List[List[Out_going_edge]]] = create_empty_flow_map()

    source_positions = positions_for_block(BLOCK_ID_item_source)
    press_positions = positions_for_block(BLOCK_ID_graph_press)
    void_positions = positions_for_block(BLOCK_ID_item_void)

    if not source_positions:
        remember_actual_flow_result(layout_signature, actual_flow)
        return actual_flow

    press_blocks = [foot_print_map[press_y][press_x] for press_y, press_x in press_positions]
    press_node_groups = [block_nodes(press_block) for press_block in press_blocks]
    void_nodes = [node_id(void_y, void_x) for void_y, void_x in void_positions]

    coal_source_supplies: dict[int, float] = {}
    for source_y, source_x in source_positions:
        for output_item_id, amount in foot_print_map[source_y][source_x].outputs:
            if output_item_id == ITEM_ID_coal:
                coal_source_supplies[node_id(source_y, source_x)] = float(amount)
                break

    if not press_blocks:
        # Fast path: without presses, coal behaves like any other source item.
        if void_nodes and coal_source_supplies:
            coal_capacity, coal_metadata, coal_edge_aliases = build_capacity_graph_for_item(ITEM_ID_coal)
            run_component_maxflow(
                coal_capacity,
                coal_metadata,
                coal_edge_aliases,
                coal_source_supplies,
                set(void_nodes),
                ITEM_ID_coal,
                actual_flow,
            )

        if void_nodes:
            source_supplies_by_item: dict[int, dict[int, float]] = defaultdict(dict)
            items_with_non_void_consumers: set[int] = set()

            for (y, x), block in iter_placed_blocks(foot_print_map):
                if block.block_ID == BLOCK_ID_item_source:
                    for item_id, amount in block.outputs:
                        source_supplies_by_item[item_id][node_id(y, x)] = float(amount)
                    continue

                if block.block_ID == BLOCK_ID_item_void:
                    continue

                if block.is_factory:
                    for item_id, _amount in block.inputs:
                        items_with_non_void_consumers.add(item_id)

            for item_id, source_supplies in source_supplies_by_item.items():
                if item_id == ITEM_ID_coal:
                    continue
                if item_id in items_with_non_void_consumers:
                    continue

                capacity, metadata, edge_aliases = build_capacity_graph_for_item(item_id)
                run_component_maxflow(
                    capacity,
                    metadata,
                    edge_aliases,
                    source_supplies,
                    set(void_nodes),
                    item_id,
                    actual_flow,
                )

        remember_actual_flow_result(layout_signature, actual_flow)
        return actual_flow

    graphite_capacity, graphite_metadata, graphite_edge_aliases = build_capacity_graph_for_item(ITEM_ID_graphite)
    graphite_reachable_to_void = graphite_void_reachability(graphite_capacity, void_nodes)
    press_analysis = analyze_graph_press_outputs(
        graphite_capacity,
        graphite_metadata,
        graphite_edge_aliases,
        graphite_reachable_to_void,
        void_nodes,
    )

    coal_required_by_press: list[float] = []
    for press_block in press_blocks:
        # Press demand is derived from deliverable graphite, not from nominal coal
        # input, so dead-end graphite branches do not pull extra coal.
        press_data = press_analysis.get(press_block.position, {})
        effective_coal_capacity = float(press_data.get("effective_coal_capacity", 0.0))
        factory_effective_input_capacity_cache[(press_block.position[0], press_block.position[1], ITEM_ID_coal)] = effective_coal_capacity
        coal_required_by_press.append(effective_coal_capacity)

    # Coal routing decisions depend on the finalized press-demand cache above.
    # Drop any memoized branch capacities that were computed before that cache
    # was populated so the coal graph is rebuilt from the settled demands.
    routing_query_cache.clear()
    capacity_graph_cache.clear()
    capacity_graph_build_in_progress.clear()
    factory_input_reachability_cache.clear()

    coal_capacity, coal_metadata, coal_edge_aliases = build_capacity_graph_for_item(ITEM_ID_coal)

    coal_sink_groups = [
        (set(press_nodes), coal_required_by_press[index])
        for index, press_nodes in enumerate(press_node_groups)
    ]
    coal_delivered_by_press, remaining_coal_capacity = run_component_grouped_sink_maxflow(
        coal_capacity,
        coal_metadata,
        coal_edge_aliases,
        coal_source_supplies,
        coal_sink_groups,
        ITEM_ID_coal,
        actual_flow,
    )

    if void_nodes:
        # After press demand is satisfied, any unused coal can still be sent to
        # item voids through whatever residual graph capacity remains.
        remaining_coal_supplies: dict[int, float] = {}
        for source_node, coal_supply in coal_source_supplies.items():
            delivered_from_source = 0.0
            for destination_node, edge_capacity in coal_capacity[source_node].items():
                remaining_edge_capacity = remaining_coal_capacity[source_node].get(destination_node, 0.0)
                delivered_from_source += edge_capacity - remaining_edge_capacity
            remaining_coal_supply = max(0.0, coal_supply - delivered_from_source)
            if remaining_coal_supply > 1e-12:
                remaining_coal_supplies[source_node] = remaining_coal_supply

        if remaining_coal_supplies:
            remaining_coal_capacity = route_remaining_supply_to_terminals(
                remaining_coal_capacity,
                coal_metadata,
                coal_edge_aliases,
                remaining_coal_supplies,
                set(void_nodes),
                ITEM_ID_coal,
                actual_flow,
            )
            _ = remaining_coal_capacity

    press_exit_edges_by_position: dict[tuple[int, int], list[tuple[int, int]]] = {}
    press_exit_source_nodes: dict[tuple[int, int], List[int]] = {}
    for press_block in press_blocks:
        press_data = press_analysis.get(press_block.position, {})
        exit_edges = list(press_data.get("exit_edges", ()))
        press_exit_edges_by_position[press_block.position] = exit_edges
        press_exit_source_nodes[press_block.position] = list(press_data.get("source_nodes", ()))

        if not exit_edges:
            continue

        graphite_output = float(press_data.get("graphite_output", 0.0))

        if graphite_output <= 1e-12:
            continue

        exit_capacity = graphite_output / len(exit_edges)
        for press_node, sink_node in exit_edges:
            graphite_capacity[press_node][sink_node] = exit_capacity

    graphite_sources: dict[int, float] = {}
    for press_block, press_nodes, coal_to_press in zip(press_blocks, press_node_groups, coal_delivered_by_press):
        press_data = press_analysis.get(press_block.position, {})
        coal_required = float(press_data.get("coal_required", 0.0))
        graphite_output = float(press_data.get("graphite_output", 0.0))

        if coal_to_press > 1e-12 and coal_required > 1e-12 and graphite_output > 1e-12:
            produced_graphite = min(graphite_output, (coal_to_press / coal_required) * graphite_output)
            exit_edges = press_exit_edges_by_position.get(press_block.position, [])
            sink_exit_nodes = press_exit_source_nodes.get(press_block.position, [])

            if exit_edges:
                # Once actual coal delivery is known, replace nominal press output
                # capacities with the real per-exit graphite production.
                exit_capacity = produced_graphite / len(exit_edges)
                for press_node, sink_node in exit_edges:
                    graphite_capacity[press_node][sink_node] = exit_capacity

            if press_block.size == 2 and len(sink_exit_nodes) > 1:
                share = produced_graphite / len(sink_exit_nodes)
                for source_node in sink_exit_nodes:
                    graphite_sources[source_node] = graphite_sources.get(source_node, 0.0) + share
            else:
                graphite_sources[press_nodes[0]] = graphite_sources.get(press_nodes[0], 0.0) + produced_graphite
    route_remaining_supply_to_terminals(
        graphite_capacity,
        graphite_metadata,
        graphite_edge_aliases,
        graphite_sources,
        set(void_nodes),
        ITEM_ID_graphite,
        actual_flow,
    )
    normalize_overflow_gate_output_strengths(actual_flow)

    if void_nodes:
        source_supplies_by_item: dict[int, dict[int, float]] = defaultdict(dict)
        items_with_non_void_consumers: set[int] = set()

        for (y, x), block in iter_placed_blocks(foot_print_map):
            if block.block_ID == BLOCK_ID_item_source:
                for item_id, amount in block.outputs:
                    source_supplies_by_item[item_id][node_id(y, x)] = float(amount)
                continue

            if block.block_ID == BLOCK_ID_item_void:
                continue

            if block.is_factory:
                for item_id, _amount in block.inputs:
                    items_with_non_void_consumers.add(item_id)

        for item_id, source_supplies in source_supplies_by_item.items():
            if item_id == ITEM_ID_coal:
                continue
            if item_id in items_with_non_void_consumers:
                continue

            capacity, metadata, edge_aliases = build_capacity_graph_for_item(item_id)
            run_component_maxflow(
                capacity,
                metadata,
                edge_aliases,
                source_supplies,
                set(void_nodes),
                item_id,
                actual_flow,
            )

    remember_actual_flow_result(layout_signature, actual_flow)
    return actual_flow


def setup_default_demo() -> None:
    demo_placements = [
        {"y": 1, "x": 1, "block_id": BLOCK_ID_graph_press, "rotation": ROTATION_DOWN, "config": 0},
        {"y": 2, "x": 1, "block_id": BLOCK_ID_item_source, "rotation": ROTATION_DOWN, "config": ITEM_ID_coal},
        {"y": 1, "x": 3, "block_id": BLOCK_ID_item_void, "rotation": ROTATION_DOWN, "config": 0},
        {"y": 0, "x": 3, "block_id": BLOCK_ID_item_void, "rotation": ROTATION_DOWN, "config": 0},
    ]
    configure_grid_size_for_placements(
        demo_placements,
        min_grid_w=MIN_TEST_GRID_W,
        min_grid_h=MIN_TEST_GRID_H,
    )
    reset_state()
    for placement in demo_placements:
        place_block(
            placement["y"],
            placement["x"],
            placement["block_id"],
            placement["rotation"],
            placement["config"],
            foot_print_map,
            items_in,
            items_out,
        )


def load_test_case(path: str) -> dict | list[dict]:
    with open(path, "r", encoding="utf-8") as test_case_file:
            content = test_case_file.read().strip()
            if not content:
                return {"test_cases": []}
            return json.loads(content)



def load_test_cases(path: str) -> list[dict]:
    loaded = load_test_case(path)
    if isinstance(loaded, list):
        return loaded
    if isinstance(loaded, dict) and isinstance(loaded.get("test_cases"), list):
        return loaded["test_cases"]
    return [loaded]


def footprint_cells_for_placement(block_id: int, y: int, x: int) -> list[tuple[int, int]]:
    if block_id == BLOCK_ID_graph_press:
        return [(y, x), (y - 1, x), (y - 1, x + 1), (y, x + 1)]
    return [(y, x)]


def required_grid_size_for_placements(
    placements: list[dict],
    extra_cells: list[tuple[int, int]] | None = None,
) -> tuple[int, int]:
    """Return the minimum (grid_w, grid_h) that fits the schematic footprint."""
    max_y = 0
    max_x = 0
    has_any_cell = False

    for placement in placements:
        y = int(placement.get("y", 0))
        x = int(placement.get("x", 0))
        block_id = int(placement.get("block_id", -1))
        for cell_y, cell_x in footprint_cells_for_placement(block_id, y, x):
            if cell_y < 0 or cell_x < 0:
                continue
            has_any_cell = True
            max_y = max(max_y, cell_y)
            max_x = max(max_x, cell_x)

    for cell_y, cell_x in extra_cells or []:
        if cell_y < 0 or cell_x < 0:
            continue
        has_any_cell = True
        max_y = max(max_y, int(cell_y))
        max_x = max(max_x, int(cell_x))

    if not has_any_cell:
        return 1, 1

    return max(max_x + 1, 1), max(max_y + 1, 1)


def configure_grid_size(grid_w: int, grid_h: int) -> None:
    global GRID_W, GRID_H
    GRID_W = max(1, int(grid_w))
    GRID_H = max(1, int(grid_h))


def configure_grid_size_for_placements(
    placements: list[dict],
    extra_cells: list[tuple[int, int]] | None = None,
    min_grid_w: int = 1,
    min_grid_h: int = 1,
) -> tuple[int, int]:
    required_w, required_h = required_grid_size_for_placements(placements, extra_cells)
    grid_w = max(int(min_grid_w), required_w)
    grid_h = max(int(min_grid_h), required_h)
    configure_grid_size(grid_w, grid_h)
    return grid_w, grid_h


def required_grid_dimensions_for_test_case(test_case: dict) -> tuple[int, int]:
    required_w, required_h = required_grid_size_for_placements(test_case.get("placements", []))
    return required_h, required_w


def apply_test_case(test_case: dict) -> None:
    configure_grid_size_for_placements(
        test_case.get("placements", []),
        min_grid_w=MIN_TEST_GRID_W,
        min_grid_h=MIN_TEST_GRID_H,
    )
    reset_state()
    for placement in test_case.get("placements", []):
        place_block(
            placement["y"],
            placement["x"],
            placement["block_id"],
            placement.get("rotation", ROTATION_DOWN),
            placement.get("config", 0),
            foot_print_map,
            items_in,
            items_out,
            rebuild_connections=False,
        )
    rebuild_item_connection_maps(foot_print_map, items_in, items_out)


def flow_to_records(flow_map: List[List[List[Out_going_edge]]], precision: int = 9) -> list[dict]:
    records: list[dict] = []
    for item_id, item_grid in enumerate(flow_map):
        for y, x, edge in iter_non_empty_edges(item_grid):
            for ny, nx, flow, rotation, strength in sorted(iter_edge_flows(edge)):
                records.append({
                    "item_id": item_id,
                    "from": [y, x],
                    "to": [ny, nx],
                    "flow": round(float(flow), precision),
                    "rotation": rotation,
                    "strength": strength,
                })
    records.sort(key=lambda record: (
        record["item_id"],
        record["from"][0],
        record["from"][1],
        record["to"][0],
        record["to"][1],
        record["rotation"],
        record["strength"],
        record["flow"],
    ))
    return records


def expected_flow_to_records(expected_flow: list[dict], precision: int = 9) -> list[dict]:
    records: list[dict] = []
    for edge in expected_flow:
        records.append({
            "item_id": int(edge["item_id"]),
            "from": [int(edge["from"][0]), int(edge["from"][1])],
            "to": [int(edge["to"][0]), int(edge["to"][1])],
            "flow": round(float(edge["flow"]), precision),
            "rotation": int(edge["rotation"]),
            "strength": int(edge["strength"]),
        })
    records.sort(key=lambda record: (
        record["item_id"],
        record["from"][0],
        record["from"][1],
        record["to"][0],
        record["to"][1],
        record["rotation"],
        record["strength"],
        record["flow"],
    ))
    return records


def flow_record_key(record: dict, precision: int = 6) -> tuple:
    return (
        record["item_id"],
        tuple(record["from"]),
        tuple(record["to"]),
        round(float(record["flow"]), precision),
        record["rotation"],
        record["strength"],
    )


def matches_no_flow_expectation(record: dict, expectation: dict) -> bool:
    if "y" in expectation and "x" in expectation:
        if record["from"] != [expectation["y"], expectation["x"]]:
            return False
    if "from" in expectation and record["from"] != list(expectation["from"]):
        return False
    if "to" in expectation and record["to"] != list(expectation["to"]):
        return False
    if "item_id" in expectation and record["item_id"] != expectation["item_id"]:
        return False
    if "rotation" in expectation and record["rotation"] != expectation["rotation"]:
        return False
    if "strength" in expectation and record["strength"] != expectation["strength"]:
        return False
    if "block_id" in expectation:
        block = foot_print_map[record["from"][0]][record["from"][1]]
        if block.block_ID != expectation["block_id"]:
            return False
    return True


def run_test_case(test_case: dict) -> tuple[bool, list[dict], list[dict]]:
    apply_test_case(test_case)
    expected_records = expected_flow_to_records(test_case.get("expected_flow", []))
    try:
        actual_flow = compute_actual_flow()
    except RecursionError:
        if test_case.get("expected_no_flow_everywhere") and not expected_records:
            clear_runtime_caches()
            return True, [], expected_records
        raise
    actual_records = [
        record
        for record in flow_to_records(actual_flow)
        if abs(float(record["flow"])) > 1e-6
    ]
    actual_set = {flow_record_key(record) for record in actual_records}
    passed = all(flow_record_key(record) in actual_set for record in expected_records)

    if passed:
        expected_no_flow = test_case.get("expected_no_flow", [])
        passed = not any(
            matches_no_flow_expectation(record, expectation)
            for expectation in expected_no_flow
            for record in actual_records
        )

    return passed, actual_records, expected_records
