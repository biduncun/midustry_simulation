import argparse
import math
import os
import random
from collections import deque
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")

import gymnasium as gym
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from gymnasium import spaces
from stable_baselines3 import PPO
from stable_baselines3.common.evaluation import evaluate_policy
from stable_baselines3.common.monitor import Monitor
from stable_baselines3.common.torch_layers import BaseFeaturesExtractor
from stable_baselines3.common.vec_env import DummyVecEnv

import simulation_core as sc

GRID_W = 6
GRID_H = 6
MAX_STEPS = GRID_W * GRID_H

ACTION_TO_ROTATION = (
    sc.ROTATION_UP,
    sc.ROTATION_DOWN,
    sc.ROTATION_LEFT,
    sc.ROTATION_RIGHT,
)
PLACEABLE_BLOCK_IDS = (
    sc.BLOCK_ID_graph_press,
    sc.BLOCK_ID_conveyor,
    sc.BLOCK_ID_titanium_conveyor,
    sc.BLOCK_ID_armored_conveyor,
    sc.BLOCK_ID_junction,
    sc.BLOCK_ID_bridge_conveyor,
    sc.BLOCK_ID_sorter,
    sc.BLOCK_ID_inverted_sorter,
    sc.BLOCK_ID_overflow_gate,
    sc.BLOCK_ID_underflow_gate,
)
CONFIG_ACTION_COUNT = 21
SOURCE_ITEM_ID = sc.ITEM_ID_coal
TARGET_ITEM_ID = sc.ITEM_ID_graphite
IDLE_BLOCK_PENALTY = 1e-5
GRAPH_PRESS_REWARD = 1e-2
VALID_PLACEMENT_REWARD = 5e-4
INVALID_PLACEMENT_PENALTY = 2e-3
FIRST_GRAPH_PRESS_PLACEMENT_REWARD = 5e-2
ADDITIONAL_GRAPH_PRESS_PLACEMENT_REWARD = 1e-2
PRE_PRESS_NON_PRESS_PENALTY = 1e-3
PRESS_PRIOR_REWARD_SCALE = 3e-2
FLOW_REWARD_EXP_DENOM = 0.66666

BLOCK_OBS_CHANNEL_IDS = (
    None,
    sc.BLOCK_ID_item_source,
    sc.BLOCK_ID_item_void,
    sc.BLOCK_ID_graph_press,
    sc.BLOCK_ID_conveyor,
    sc.BLOCK_ID_titanium_conveyor,
    sc.BLOCK_ID_armored_conveyor,
    sc.BLOCK_ID_junction,
    sc.BLOCK_ID_bridge_conveyor,
    sc.BLOCK_ID_sorter,
    sc.BLOCK_ID_inverted_sorter,
    sc.BLOCK_ID_overflow_gate,
    sc.BLOCK_ID_underflow_gate,
)
BLOCK_CHANNEL_COUNT = len(BLOCK_OBS_CHANNEL_IDS)
BLOCK_ID_TO_OBS_CHANNEL_INDEX = {
    block_id: channel_index
    for channel_index, block_id in enumerate(BLOCK_OBS_CHANNEL_IDS)
    if block_id is not None
}
ROTATION_CHANNEL_COUNT = len(ACTION_TO_ROTATION)
ROTATION_TO_CHANNEL_INDEX = {
    rotation: channel_index for channel_index, rotation in enumerate(ACTION_TO_ROTATION)
}
SORTER_CONFIG_CHANNEL_COUNT = CONFIG_ACTION_COUNT
LEGality_FEATURE_CHANNELS = 5
CONNECTION_FEATURE_CHANNELS = 6
FACTORY_PATH_FEATURE_CHANNELS = 4
BLOCK_CHANNEL_OFFSET = 0
ROTATION_CHANNEL_OFFSET = BLOCK_CHANNEL_OFFSET + BLOCK_CHANNEL_COUNT
BRIDGE_RANGE_CHANNEL_INDEX = ROTATION_CHANNEL_OFFSET + ROTATION_CHANNEL_COUNT
HAS_NONZERO_CONFIG_CHANNEL_INDEX = BRIDGE_RANGE_CHANNEL_INDEX + 1
SORTER_CONFIG_CHANNEL_OFFSET = HAS_NONZERO_CONFIG_CHANNEL_INDEX + 1
LEGALITY_CHANNEL_OFFSET = SORTER_CONFIG_CHANNEL_OFFSET + SORTER_CONFIG_CHANNEL_COUNT
PRESS_PRIOR_CHANNEL_INDEX = LEGALITY_CHANNEL_OFFSET + LEGality_FEATURE_CHANNELS
STEP_FRACTION_CHANNEL_INDEX = PRESS_PRIOR_CHANNEL_INDEX + 1
CONNECTION_CHANNEL_OFFSET = STEP_FRACTION_CHANNEL_INDEX + 1
FACTORY_PATH_CHANNEL_OFFSET = CONNECTION_CHANNEL_OFFSET + CONNECTION_FEATURE_CHANNELS
OBS_CHANNELS = FACTORY_PATH_CHANNEL_OFFSET + FACTORY_PATH_FEATURE_CHANNELS
POS_ENCODING_FREQUENCIES = (1.0, 2.0, 4.0)
POSITIONAL_ENCODING_DIM = 2 + (len(POS_ENCODING_FREQUENCIES) * 4)
CONNECTION_DEGREE_SCALE = 8.0


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def build_2d_positional_encoding(height: int, width: int) -> torch.Tensor:
    positions = []
    for y in range(height):
        y_pos = y / max(1, height - 1)
        for x in range(width):
            x_pos = x / max(1, width - 1)
            features = [y_pos, x_pos]
            for coord in (y_pos, x_pos):
                for frequency in POS_ENCODING_FREQUENCIES:
                    angle = (2.0 * math.pi * frequency) * coord
                    features.append(math.sin(angle))
                    features.append(math.cos(angle))
            positions.append(features)
    return torch.tensor(positions, dtype=torch.float32)


def normalize_config(block_id: int, config_action: int) -> int:
    if block_id == sc.BLOCK_ID_bridge_conveyor:
        return int(min(config_action, 4))
    if block_id in (sc.BLOCK_ID_sorter, sc.BLOCK_ID_inverted_sorter):
        return int(config_action)
    return 0


def block_footprint_cells(block_id: int, y: int, x: int) -> tuple[tuple[int, int], ...]:
    if block_id == sc.BLOCK_ID_graph_press:
        return ((y, x), (y - 1, x), (y - 1, x + 1), (y, x + 1))
    return ((y, x),)


def in_bounds(y: int, x: int) -> bool:
    return 0 <= y < GRID_H and 0 <= x < GRID_W


def build_observation_block(
    block_id: int, rotation: int, config: int, position: tuple[int, int]
) -> sc.Block:
    block = sc.Block()
    block.block_ID = int(block_id)
    block.rotation = int(rotation)
    block.config = int(config)
    block.position = position
    block.inputs = []
    block.outputs = []
    block.size = 1
    block.is_factory = False
    block.can_be_unloaded = False

    if block_id == sc.BLOCK_ID_graph_press:
        block.size = 2
        block.is_factory = True
        block.can_be_unloaded = True
    elif block_id == sc.BLOCK_ID_item_source:
        block.outputs = [(config, 1000.0)]
    elif block_id in (
        sc.BLOCK_ID_conveyor,
        sc.BLOCK_ID_titanium_conveyor,
        sc.BLOCK_ID_armored_conveyor,
        sc.BLOCK_ID_junction,
        sc.BLOCK_ID_bridge_conveyor,
        sc.BLOCK_ID_sorter,
        sc.BLOCK_ID_inverted_sorter,
        sc.BLOCK_ID_overflow_gate,
        sc.BLOCK_ID_underflow_gate,
        sc.BLOCK_ID_item_void,
    ):
        pass

    return block


def build_valid_placement_mask(
    occupied_cells: set[tuple[int, int]],
    block_id: int,
) -> np.ndarray:
    mask = np.zeros((GRID_H, GRID_W), dtype=np.float32)
    for y in range(GRID_H):
        for x in range(GRID_W):
            footprint = block_footprint_cells(block_id, y, x)
            if any(not in_bounds(cell_y, cell_x) for cell_y, cell_x in footprint):
                continue
            if any((cell_y, cell_x) in occupied_cells for cell_y, cell_x in footprint):
                continue
            mask[y, x] = 1.0
    return mask


def build_legality_feature_maps(occupied_cells: set[tuple[int, int]]) -> np.ndarray:
    feature_maps = np.zeros(
        (GRID_H, GRID_W, LEGality_FEATURE_CHANNELS), dtype=np.float32
    )
    feature_maps[:, :, 0] = build_valid_placement_mask(
        occupied_cells, sc.BLOCK_ID_graph_press
    )
    feature_maps[:, :, 1] = build_valid_placement_mask(
        occupied_cells, sc.BLOCK_ID_conveyor
    )
    feature_maps[:, :, 2] = build_valid_placement_mask(
        occupied_cells, sc.BLOCK_ID_bridge_conveyor
    )
    feature_maps[:, :, 3] = build_valid_placement_mask(
        occupied_cells, sc.BLOCK_ID_sorter
    )
    feature_maps[:, :, 4] = build_valid_placement_mask(
        occupied_cells, sc.BLOCK_ID_overflow_gate
    )
    return feature_maps


def build_press_prior_map(
    source: tuple[int, int] | None,
    sink: tuple[int, int] | None,
    occupied_cells: set[tuple[int, int]],
) -> np.ndarray:
    prior = np.zeros((GRID_H, GRID_W), dtype=np.float32)
    if source is None or sink is None:
        return prior

    best_score = 0.0
    for y in range(GRID_H):
        for x in range(GRID_W):
            footprint = block_footprint_cells(sc.BLOCK_ID_graph_press, y, x)
            if any(not in_bounds(cell_y, cell_x) for cell_y, cell_x in footprint):
                continue
            if any((cell_y, cell_x) in occupied_cells for cell_y, cell_x in footprint):
                continue

            source_distance = min(
                abs(source[0] - cell_y) + abs(source[1] - cell_x)
                for cell_y, cell_x in footprint
            )
            sink_distance = min(
                abs(sink[0] - cell_y) + abs(sink[1] - cell_x)
                for cell_y, cell_x in footprint
            )
            score = 1.0 / (1.0 + source_distance + sink_distance)
            prior[y, x] = score
            best_score = max(best_score, score)

    if best_score > 0.0:
        prior /= best_score
    return prior


def press_footprint_nodes(y: int, x: int) -> list[int]:
    return [
        sc.node_id(cell_y, cell_x)
        for cell_y, cell_x in block_footprint_cells(sc.BLOCK_ID_graph_press, y, x)
        if in_bounds(cell_y, cell_x)
    ]


def rebuild_partial_connection_maps(
    placements: dict[tuple[int, int], tuple[int, int, int]],
    source: tuple[int, int] | None,
    sink: tuple[int, int] | None,
) -> None:
    sc.configure_grid_size(GRID_W, GRID_H)
    sc.reset_state()
    if source is None or sink is None:
        return

    sc.place_block(
        source[0],
        source[1],
        sc.BLOCK_ID_item_source,
        sc.ROTATION_DOWN,
        SOURCE_ITEM_ID,
        sc.foot_print_map,
        sc.items_in,
        sc.items_out,
        rebuild_connections=False,
    )
    sc.place_block(
        sink[0],
        sink[1],
        sc.BLOCK_ID_item_void,
        sc.ROTATION_DOWN,
        0,
        sc.foot_print_map,
        sc.items_in,
        sc.items_out,
        rebuild_connections=False,
    )

    for (y, x), (block_id, rotation, config) in sorted(placements.items()):
        sc.place_block(
            y,
            x,
            block_id,
            rotation,
            config,
            sc.foot_print_map,
            sc.items_in,
            sc.items_out,
            rebuild_connections=False,
        )

    sc.rebuild_item_connection_maps(sc.foot_print_map, sc.items_in, sc.items_out)


def project_capacity_graph(item_id: int) -> tuple[list[set[int]], list[set[int]]]:
    adjacency = [set() for _ in range(GRID_H * GRID_W)]
    reverse_adjacency = [set() for _ in range(GRID_H * GRID_W)]
    capacity, _metadata, edge_aliases = sc.build_capacity_graph_for_item(item_id)
    real_node_count = GRID_H * GRID_W

    for source_node, destinations in capacity.items():
        for destination_node, edge_flow in destinations.items():
            if float(edge_flow) <= 1e-12:
                continue
            display_source, display_destination = edge_aliases.get(
                (source_node, destination_node),
                (source_node, destination_node),
            )
            if not (
                0 <= display_source < real_node_count
                and 0 <= display_destination < real_node_count
            ):
                continue
            if display_source == display_destination:
                continue
            adjacency[display_source].add(display_destination)
            reverse_adjacency[display_destination].add(display_source)

    return adjacency, reverse_adjacency


def reachable_nodes(start_nodes: list[int], adjacency: list[set[int]]) -> set[int]:
    queue = deque(
        start_node for start_node in start_nodes if 0 <= start_node < len(adjacency)
    )
    visited = set(queue)
    while queue:
        node = queue.popleft()
        for neighbor in adjacency[node]:
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append(neighbor)
    return visited


def build_connection_feature_maps(
    placements: dict[tuple[int, int], tuple[int, int, int]],
    source: tuple[int, int] | None,
    sink: tuple[int, int] | None,
) -> np.ndarray:
    features, _factory_path_features = build_graph_feature_maps(
        placements,
        source,
        sink,
        valid_press_mask=None,
    )
    return features


def build_graph_feature_maps(
    placements: dict[tuple[int, int], tuple[int, int, int]],
    source: tuple[int, int] | None,
    sink: tuple[int, int] | None,
    valid_press_mask: np.ndarray | None,
) -> tuple[np.ndarray, np.ndarray]:
    connection_features = np.zeros(
        (GRID_H, GRID_W, CONNECTION_FEATURE_CHANNELS), dtype=np.float32
    )
    factory_path_features = np.zeros(
        (GRID_H, GRID_W, FACTORY_PATH_FEATURE_CHANNELS), dtype=np.float32
    )
    if source is None or sink is None:
        return connection_features, factory_path_features

    rebuild_partial_connection_maps(placements, source, sink)

    coal_adjacency, coal_reverse = project_capacity_graph(SOURCE_ITEM_ID)
    graphite_adjacency, graphite_reverse = project_capacity_graph(TARGET_ITEM_ID)
    source_reachable = reachable_nodes([sc.node_id(*source)], coal_adjacency)
    sink_reverse_reachable = reachable_nodes([sc.node_id(*sink)], graphite_reverse)

    for node in range(GRID_H * GRID_W):
        y, x = divmod(node, GRID_W)
        connection_features[y, x, 0] = min(
            len(coal_adjacency[node]) / CONNECTION_DEGREE_SCALE, 1.0
        )
        connection_features[y, x, 1] = min(
            len(coal_reverse[node]) / CONNECTION_DEGREE_SCALE, 1.0
        )
        connection_features[y, x, 2] = min(
            len(graphite_adjacency[node]) / CONNECTION_DEGREE_SCALE, 1.0
        )
        connection_features[y, x, 3] = min(
            len(graphite_reverse[node]) / CONNECTION_DEGREE_SCALE, 1.0
        )
        connection_features[y, x, 4] = 1.0 if node in source_reachable else 0.0
        connection_features[y, x, 5] = 1.0 if node in sink_reverse_reachable else 0.0

    placed_press_anchors = {
        (y, x)
        for (y, x), (block_id, _rotation, _config) in placements.items()
        if block_id == sc.BLOCK_ID_graph_press
    }
    press_input_targets: set[int] = set()
    press_output_sources: set[int] = set()

    for y in range(GRID_H):
        for x in range(GRID_W):
            if (y, x) not in placed_press_anchors and (
                valid_press_mask is None or valid_press_mask[y, x] <= 0.0
            ):
                continue

            footprint_nodes = press_footprint_nodes(y, x)
            if not footprint_nodes:
                continue

            input_reachable = any(node in source_reachable for node in footprint_nodes)
            output_reachable = any(
                node in sink_reverse_reachable for node in footprint_nodes
            )
            if input_reachable:
                factory_path_features[y, x, 0] = 1.0
                press_input_targets.update(footprint_nodes)
            if output_reachable:
                factory_path_features[y, x, 1] = 1.0
                press_output_sources.update(footprint_nodes)

    if press_input_targets:
        reverse_to_press = reachable_nodes(sorted(press_input_targets), coal_reverse)
        for node in source_reachable & reverse_to_press:
            y, x = divmod(node, GRID_W)
            factory_path_features[y, x, 2] = 1.0

    if press_output_sources:
        forward_from_press = reachable_nodes(
            sorted(press_output_sources), graphite_adjacency
        )
        for node in sink_reverse_reachable & forward_from_press:
            y, x = divmod(node, GRID_W)
            factory_path_features[y, x, 3] = 1.0

    return connection_features, factory_path_features


def layout_feature_signature(
    placements: dict[tuple[int, int], tuple[int, int, int]],
    source: tuple[int, int] | None,
    sink: tuple[int, int] | None,
) -> tuple[object, ...]:
    return (
        source,
        sink,
        tuple(
            (y, x, block_id, rotation, config)
            for (y, x), (block_id, rotation, config) in sorted(placements.items())
        ),
    )


def placement_shaping_reward(
    block_id: int,
    valid_placement: bool,
    existing_press_count: int,
    *,
    press_prior_value: float = 0.0,
    shaping_scale: float = 1.0,
) -> float:
    if not valid_placement:
        return -INVALID_PLACEMENT_PENALTY * shaping_scale

    reward = VALID_PLACEMENT_REWARD
    if existing_press_count <= 0 and block_id != sc.BLOCK_ID_graph_press:
        reward -= PRE_PRESS_NON_PRESS_PENALTY
    return reward * shaping_scale


def encode_block_grid(
    block_grid: list[list[sc.Block]],
    *,
    legality_feature_maps: np.ndarray | None = None,
    press_prior_map: np.ndarray | None = None,
    connection_feature_maps: np.ndarray | None = None,
    factory_path_feature_maps: np.ndarray | None = None,
    step_fraction: float = 0.0,
) -> np.ndarray:
    obs = np.zeros((GRID_H, GRID_W, OBS_CHANNELS), dtype=np.float32)
    for y in range(GRID_H):
        for x in range(GRID_W):
            block = block_grid[y][x]
            if block.block_ID < 0:
                obs[y, x, BLOCK_CHANNEL_OFFSET] = 1.0
            else:
                obs[y, x, BLOCK_ID_TO_OBS_CHANNEL_INDEX[block.block_ID]] = 1.0
                rotation_channel_index = ROTATION_TO_CHANNEL_INDEX.get(block.rotation)
                if rotation_channel_index is not None:
                    obs[y, x, ROTATION_CHANNEL_OFFSET + rotation_channel_index] = 1.0
                if block.block_ID == sc.BLOCK_ID_bridge_conveyor:
                    obs[y, x, BRIDGE_RANGE_CHANNEL_INDEX] = float(
                        np.clip(block.config / 4.0, 0.0, 1.0)
                    )
                if block.config != 0:
                    obs[y, x, HAS_NONZERO_CONFIG_CHANNEL_INDEX] = 1.0
                if (
                    block.block_ID in (sc.BLOCK_ID_sorter, sc.BLOCK_ID_inverted_sorter)
                    and 0 <= block.config < SORTER_CONFIG_CHANNEL_COUNT
                ):
                    obs[y, x, SORTER_CONFIG_CHANNEL_OFFSET + block.config] = 1.0
    if legality_feature_maps is not None:
        obs[
            :,
            :,
            LEGALITY_CHANNEL_OFFSET : LEGALITY_CHANNEL_OFFSET
            + LEGality_FEATURE_CHANNELS,
        ] = legality_feature_maps
    if press_prior_map is not None:
        obs[:, :, PRESS_PRIOR_CHANNEL_INDEX] = press_prior_map
    obs[:, :, STEP_FRACTION_CHANNEL_INDEX] = float(np.clip(step_fraction, 0.0, 1.0))
    if connection_feature_maps is not None:
        obs[
            :,
            :,
            CONNECTION_CHANNEL_OFFSET : CONNECTION_CHANNEL_OFFSET
            + CONNECTION_FEATURE_CHANNELS,
        ] = connection_feature_maps
    if factory_path_feature_maps is not None:
        obs[
            :,
            :,
            FACTORY_PATH_CHANNEL_OFFSET : FACTORY_PATH_CHANNEL_OFFSET
            + FACTORY_PATH_FEATURE_CHANNELS,
        ] = factory_path_feature_maps
    return obs


class BlockGridSchematicEnv(gym.Env):
    metadata = {"render_modes": ["ansi"]}

    def __init__(self, seed: int = 0, shaping_reward_scale: float = 1.0):
        super().__init__()
        sc.configure_grid_size(GRID_W, GRID_H)
        self.rng = random.Random(seed)
        self.max_steps = MAX_STEPS
        self.current_step = 0
        self.shaping_reward_scale = float(shaping_reward_scale)
        self.source: tuple[int, int] | None = None
        self.sink: tuple[int, int] | None = None
        self.placements: dict[tuple[int, int], tuple[int, int, int]] = {}
        self.occupied_cells: set[tuple[int, int]] = set()
        self.block_grid: list[list[sc.Block]] = self._empty_block_grid()
        self.connection_feature_maps = np.zeros(
            (GRID_H, GRID_W, CONNECTION_FEATURE_CHANNELS),
            dtype=np.float32,
        )
        self.factory_path_feature_maps = np.zeros(
            (GRID_H, GRID_W, FACTORY_PATH_FEATURE_CHANNELS),
            dtype=np.float32,
        )
        self._connection_feature_signature: tuple[object, ...] | None = None
        self.action_space = spaces.MultiDiscrete(
            np.array(
                [
                    GRID_W,
                    GRID_H,
                    len(PLACEABLE_BLOCK_IDS),
                    CONFIG_ACTION_COUNT,
                    len(ACTION_TO_ROTATION),
                ],
                dtype=np.int64,
            )
        )
        self.observation_space = spaces.Box(
            low=0.0,
            high=1.0,
            shape=(GRID_H, GRID_W, OBS_CHANNELS),
            dtype=np.float32,
        )

    def _empty_block_grid(self) -> list[list[sc.Block]]:
        return [[sc.EMPTY_BLOCK for _ in range(GRID_W)] for _ in range(GRID_H)]

    def _choose_source_and_sink(self) -> tuple[tuple[int, int], tuple[int, int]]:
        cells = [(y, x) for y in range(GRID_H) for x in range(GRID_W)]
        while True:
            source = cells[self.rng.randrange(len(cells))]
            sink_candidates = [
                cell
                for cell in cells
                if cell != source
                and 3 <= abs(cell[0] - source[0]) + abs(cell[1] - source[1]) <= 8
            ]
            if sink_candidates:
                sink = sink_candidates[self.rng.randrange(len(sink_candidates))]
                return source, sink

    def _refresh_block_grid(self) -> None:
        self.block_grid = self._empty_block_grid()

        source_block = build_observation_block(
            sc.BLOCK_ID_item_source,
            sc.ROTATION_DOWN,
            SOURCE_ITEM_ID,
            self.source,
        )
        sink_block = build_observation_block(
            sc.BLOCK_ID_item_void,
            sc.ROTATION_DOWN,
            0,
            self.sink,
        )
        self.block_grid[self.source[0]][self.source[1]] = source_block
        self.block_grid[self.sink[0]][self.sink[1]] = sink_block

        for (y, x), (block_id, rotation, config) in sorted(self.placements.items()):
            block = build_observation_block(block_id, rotation, config, (y, x))
            for cell_y, cell_x in block_footprint_cells(block_id, y, x):
                if in_bounds(cell_y, cell_x):
                    self.block_grid[cell_y][cell_x] = block

        signature = layout_feature_signature(self.placements, self.source, self.sink)
        if signature != self._connection_feature_signature:
            valid_press_mask = build_valid_placement_mask(
                self.occupied_cells, sc.BLOCK_ID_graph_press
            )
            self.connection_feature_maps, self.factory_path_feature_maps = (
                build_graph_feature_maps(
                    self.placements,
                    self.source,
                    self.sink,
                    valid_press_mask,
                )
            )
            self._connection_feature_signature = signature

    def _observation(self) -> np.ndarray:
        legality_feature_maps = build_legality_feature_maps(self.occupied_cells)
        press_prior_map = build_press_prior_map(
            self.source, self.sink, self.occupied_cells
        )
        return encode_block_grid(
            self.block_grid,
            legality_feature_maps=legality_feature_maps,
            press_prior_map=press_prior_map,
            connection_feature_maps=self.connection_feature_maps,
            factory_path_feature_maps=self.factory_path_feature_maps,
            step_fraction=self.current_step / max(1, self.max_steps),
        )

    def _is_valid_placement(self, block_id: int, y: int, x: int) -> bool:
        footprint = block_footprint_cells(block_id, y, x)
        if any(not in_bounds(cell_y, cell_x) for cell_y, cell_x in footprint):
            return False
        return not any(
            (cell_y, cell_x) in self.occupied_cells for cell_y, cell_x in footprint
        )

    def _build_layout(self) -> None:
        rebuild_partial_connection_maps(self.placements, self.source, self.sink)

    def _flow_reward(self) -> tuple[float, dict]:
        self._build_layout()
        try:
            flow = sc.compute_actual_flow()
        except RecursionError:
            sc.clear_runtime_caches()
            return 0.0, {
                "reward": 0.0,
                "graphite_to_sink": 0.0,
                "graph_press_count": 0,
                "graph_press_bonus": 0.0,
                "idle_block_count": 0,
                "idle_block_penalty": 0.0,
                "flow_reward": 0.0,
            }

        graphite_to_sink = 0.0
        flow_cells: set[tuple[int, int]] = set()

        for item_grid in flow:
            for source_y, source_x, edge in sc.iter_non_empty_edges(item_grid):
                for (
                    target_y,
                    target_x,
                    amount,
                    _rotation,
                    _strength,
                ) in sc.iter_edge_flows(edge):
                    if float(amount) <= 0.0:
                        continue
                    flow_cells.add((source_y, source_x))
                    flow_cells.add((target_y, target_x))

        for _source_y, _source_x, edge in sc.iter_non_empty_edges(flow[TARGET_ITEM_ID]):
            for target_y, target_x, amount, _rotation, _strength in sc.iter_edge_flows(
                edge
            ):
                if (target_y, target_x) == self.sink:
                    graphite_to_sink += float(amount)

        idle_block_count = 0
        graph_press_count = 0
        for (y, x), (block_id, _rotation, _config) in self.placements.items():
            if block_id == sc.BLOCK_ID_graph_press:
                graph_press_count += 1
            footprint = block_footprint_cells(block_id, y, x)
            if not any(cell in flow_cells for cell in footprint):
                idle_block_count += 1

        flow_reward = (2.0 ** (graphite_to_sink / FLOW_REWARD_EXP_DENOM)) - 1.0
        graph_press_bonus = 0.0
        idle_block_penalty = IDLE_BLOCK_PENALTY * idle_block_count
        reward = flow_reward
        return reward, {
            "reward": reward,
            "graphite_to_sink": graphite_to_sink,
            "graph_press_count": graph_press_count,
            "graph_press_bonus": graph_press_bonus,
            "idle_block_count": idle_block_count,
            "idle_block_penalty": idle_block_penalty,
            "flow_reward": flow_reward,
        }

    def reset(self, *, seed: int | None = None, options: dict | None = None):
        super().reset(seed=seed)
        if seed is not None:
            self.rng.seed(seed)
        self.source, self.sink = self._choose_source_and_sink()
        self.current_step = 0
        self.placements = {}
        self.occupied_cells = {self.source, self.sink}
        self._connection_feature_signature = None
        self._refresh_block_grid()
        return self._observation(), {}

    def step(self, action):
        x_action, y_action, block_action, config_action, rotation_action = [
            int(value) for value in action
        ]
        block_id = PLACEABLE_BLOCK_IDS[block_action]
        rotation = ACTION_TO_ROTATION[rotation_action]
        config = normalize_config(block_id, config_action)
        existing_press_count = sum(
            1
            for placed_block_id, _rotation, _config in self.placements.values()
            if placed_block_id == sc.BLOCK_ID_graph_press
        )
        press_prior_map = build_press_prior_map(
            self.source, self.sink, self.occupied_cells
        )
        press_prior_value = (
            float(press_prior_map[y_action, x_action])
            if in_bounds(y_action, x_action)
            else 0.0
        )

        valid_placement = self._is_valid_placement(block_id, y_action, x_action)
        shaping_reward = placement_shaping_reward(
            block_id,
            valid_placement,
            existing_press_count,
            press_prior_value=press_prior_value,
            shaping_scale=self.shaping_reward_scale,
        )
        if valid_placement:
            self.placements[(y_action, x_action)] = (block_id, rotation, config)
            self.occupied_cells.update(
                block_footprint_cells(block_id, y_action, x_action)
            )

        self.current_step += 1
        terminated = self.current_step >= self.max_steps
        truncated = False
        if terminated:
            terminal_reward, info = self._flow_reward()
            reward = shaping_reward + terminal_reward
            info["reward"] = reward
            info["placement_reward"] = shaping_reward
            info["terminal_reward"] = terminal_reward
        else:
            reward = shaping_reward
            info = {
                "reward": reward,
                "graphite_to_sink": 0.0,
                "graph_press_count": 0,
                "graph_press_bonus": 0.0,
                "idle_block_count": 0,
                "idle_block_penalty": 0.0,
                "flow_reward": 0.0,
                "placement_reward": shaping_reward,
                "terminal_reward": 0.0,
            }
        self._refresh_block_grid()

        info["placed_blocks"] = len(self.placements)
        info["valid_placement"] = valid_placement
        return self._observation(), reward, terminated, truncated, info

    def render(self):
        self._build_layout()
        return sc.ascii_footprint(sc.foot_print_map)


class SAGEConvSimple(nn.Module):
    def __init__(self, in_dim: int, out_dim: int):
        super().__init__()
        self.self_linear = nn.Linear(in_dim, out_dim)
        self.neigh_linear = nn.Linear(in_dim, out_dim)
        self.norm = nn.LayerNorm(out_dim)

    def forward(self, x: torch.Tensor, edge_index: torch.Tensor) -> torch.Tensor:
        residual = x
        src = edge_index[0]
        dst = edge_index[1]

        neigh_sum = torch.zeros_like(x)
        neigh_sum.index_add_(1, dst, x[:, src, :])

        deg = torch.zeros(x.shape[1], device=x.device, dtype=x.dtype)
        deg.index_add_(0, dst, torch.ones_like(dst, dtype=x.dtype))
        deg = deg.clamp(min=1.0)

        neigh_mean = neigh_sum / deg.view(1, x.shape[1], 1)
        out = self.self_linear(x) + self.neigh_linear(neigh_mean)
        out = self.norm(out)
        if residual.shape[-1] == out.shape[-1]:
            out = out + residual
        return F.gelu(out)


class BlockGridGraphSAGEExtractor(BaseFeaturesExtractor):
    def __init__(
        self, observation_space, features_dim: int = 256, hidden_dim: int = 128
    ):
        super().__init__(observation_space, features_dim)
        height, width, channels = observation_space.shape
        self.height = height
        self.width = width
        self.channels = channels
        self.num_nodes = height * width
        self.node_encoder = nn.Sequential(
            nn.Linear(channels + POSITIONAL_ENCODING_DIM, hidden_dim),
            nn.GELU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.GELU(),
        )
        self.sage1 = SAGEConvSimple(hidden_dim, hidden_dim)
        self.sage2 = SAGEConvSimple(hidden_dim, hidden_dim)
        self.sage3 = SAGEConvSimple(hidden_dim, hidden_dim)
        self.out = nn.Sequential(
            nn.Linear(hidden_dim * 2, features_dim),
            nn.GELU(),
        )
        self.register_buffer("edge_index", self._build_grid_edges())
        self.register_buffer("node_pos", self._build_node_positions())

    def _build_grid_edges(self) -> torch.Tensor:
        edges = []
        for y in range(self.height):
            for x in range(self.width):
                node = y * self.width + x
                for delta_y in (-1, 0, 1):
                    for delta_x in (-1, 0, 1):
                        next_y = y + delta_y
                        next_x = x + delta_x
                        if 0 <= next_y < self.height and 0 <= next_x < self.width:
                            edges.append((next_y * self.width + next_x, node))
        return torch.tensor(edges, dtype=torch.long).t().contiguous()

    def _build_node_positions(self) -> torch.Tensor:
        return build_2d_positional_encoding(self.height, self.width)

    def forward(self, obs: torch.Tensor) -> torch.Tensor:
        if obs.dim() == 3:
            obs = obs.unsqueeze(0)
        x = obs.float().reshape(obs.shape[0], self.num_nodes, self.channels)
        pos = self.node_pos.unsqueeze(0).expand(obs.shape[0], -1, -1)
        x = torch.cat([x, pos], dim=-1)
        x = self.node_encoder(x)
        x = self.sage1(x, self.edge_index)
        x = self.sage2(x, self.edge_index)
        x = self.sage3(x, self.edge_index)
        pooled = torch.cat([x.mean(dim=1), x.max(dim=1).values], dim=-1)
        return self.out(pooled)


class BlockGridCNNExtractor(BaseFeaturesExtractor):
    def __init__(
        self, observation_space, features_dim: int = 256, hidden_dim: int = 128
    ):
        super().__init__(observation_space, features_dim)
        in_channels = observation_space.shape[2]
        self.cnn = nn.Sequential(
            nn.Conv2d(in_channels, hidden_dim // 2, kernel_size=3, padding=1),
            nn.GELU(),
            nn.Conv2d(hidden_dim // 2, hidden_dim, kernel_size=3, padding=1),
            nn.GELU(),
            nn.Conv2d(hidden_dim, hidden_dim, kernel_size=3, padding=1),
            nn.GELU(),
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.Linear(hidden_dim, features_dim),
            nn.GELU(),
        )

    def forward(self, obs: torch.Tensor) -> torch.Tensor:
        if obs.dim() == 3:
            obs = obs.unsqueeze(0)
        if obs.shape[1] != OBS_CHANNELS:
            obs = obs.permute(0, 3, 1, 2)
        return self.cnn(obs.float())


def make_env(seed: int, shaping_reward_scale: float = 1.0):
    def _init():
        return Monitor(
            BlockGridSchematicEnv(seed=seed, shaping_reward_scale=shaping_reward_scale)
        )

    return _init


def build_policy_kwargs(extractor_class) -> dict:
    return {
        "features_extractor_class": extractor_class,
        "features_extractor_kwargs": {
            "features_dim": 256,
            "hidden_dim": 128,
        },
        "net_arch": {
            "pi": [256, 128],
            "vf": [256, 128],
        },
    }


def train_agent(
    name: str,
    extractor_class,
    total_timesteps: int,
    seed: int,
    device: str,
    eval_episodes: int,
    save_dir: Path,
):
    train_env = DummyVecEnv([make_env(seed)])
    eval_env = DummyVecEnv([make_env(seed + 10_000)])

    model = PPO(
        "MlpPolicy",
        train_env,
        policy_kwargs=build_policy_kwargs(extractor_class),
        learning_rate=3e-4,
        n_steps=512,
        batch_size=128,
        n_epochs=10,
        gamma=0.99,
        gae_lambda=0.95,
        clip_range=0.2,
        ent_coef=0.01,
        vf_coef=0.5,
        seed=seed,
        verbose=1,
        device=device,
    )
    model.learn(total_timesteps=total_timesteps)

    save_path = save_dir / f"ppo_block_grid_{name}"
    model.save(save_path)

    mean_reward, std_reward = evaluate_policy(
        model,
        eval_env,
        n_eval_episodes=eval_episodes,
        deterministic=True,
    )
    print(
        f"{name}_eval_mean_reward={mean_reward:.6f} "
        f"{name}_eval_std_reward={std_reward:.6f} "
        f"saved={save_path}.zip"
    )
    return {
        "name": name,
        "mean_reward": float(mean_reward),
        "std_reward": float(std_reward),
        "model_path": str(save_path.with_suffix(".zip")),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Train PPO baselines on a 6x6 schematic block-grid observation using CNN and GraphSAGE extractors."
    )
    parser.add_argument("--timesteps", type=int, default=20_000)
    parser.add_argument("--eval-episodes", type=int, default=10)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--which", choices=("cnn", "graphsage", "both"), default="both")
    parser.add_argument("--save-dir", default=".")
    args = parser.parse_args()

    seed_everything(args.seed)
    save_dir = Path(args.save_dir).resolve()
    save_dir.mkdir(parents=True, exist_ok=True)

    runs = []
    if args.which in ("graphsage", "both"):
        runs.append(("graphsage", BlockGridGraphSAGEExtractor))
    if args.which in ("cnn", "both"):
        runs.append(("cnn", BlockGridCNNExtractor))

    results = []
    for offset, (name, extractor_class) in enumerate(runs):
        results.append(
            train_agent(
                name=name,
                extractor_class=extractor_class,
                total_timesteps=args.timesteps,
                seed=args.seed + (offset * 1000),
                device=args.device,
                eval_episodes=args.eval_episodes,
                save_dir=save_dir,
            )
        )

    print("training_complete")
    for result in results:
        print(
            f"{result['name']}: "
            f"mean_reward={result['mean_reward']:.6f} "
            f"std_reward={result['std_reward']:.6f} "
            f"model={result['model_path']}"
        )


if __name__ == "__main__":
    main()
