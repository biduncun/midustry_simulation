from collections import defaultdict, deque
import json
from typing import List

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

#ROTATION FOR CONVEYORS:
ROTATION_DOWN = 0
ROTATION_UP = 1
ROTATION_LEFT = 2
ROTATION_RIGHT = 3

GRID_W = 8
GRID_H = 8

class Block:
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





foot_print_map:List[List[Block]] =  [[Block() for _ in range(GRID_W)] for _ in range(GRID_H)]





class Out_going_edge:
    def __init__(self):
        # where the edge goes to, the amount of items that can be sent, and the strength of connection
        self.destinations: dict[tuple[int, int], tuple[float, int ,int]] = {}

    def add_destination(self, x: int, y: int, flow: float,flow_rotation: int, conncection_streght: int):
        self.destinations[(x, y)] = (flow, flow_rotation, conncection_streght)




# 20 2D array for storing the connection and possible flow of items
items_in:List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

# 20 2D array for storing the connection and possible flow of items
items_out:List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

# 11 2D array for storing the connection and possible flow of liquids
liquids_in:List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

liquids_out:List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

test: List[List[List[int]]] = [[[0 for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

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
}


def create_empty_flow_map() -> List[List[List[Out_going_edge]]]:
    return [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]


def reset_state() -> None:
    global foot_print_map, items_in, items_out, liquids_in, liquids_out, test
    foot_print_map = [[Block() for _ in range(GRID_W)] for _ in range(GRID_H)]
    items_in = create_empty_flow_map()
    items_out = create_empty_flow_map()
    liquids_in = create_empty_flow_map()
    liquids_out = create_empty_flow_map()
    test = [[[0 for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

def place_block(y: int, x: int, block_ID: int, rotation: int, config: int, foot_print_map: List[List[Block]], items_in: List[List[List[Out_going_edge]]], items_out: List[List[List[Out_going_edge]]]):
    b = Block()
    b.block_ID = block_ID
    b.rotation = rotation
    b.config = config
    b.position = (y, x)

    if block_ID == BLOCK_ID_graph_press: #graphite press
        b.size = 2
        b.is_factory = True
        b.can_be_unloaded = True
        b.inputs = [(ITEM_ID_coal, 2.0/3.0)]
        b.outputs = [(ITEM_ID_graphite, 1.0/3.0)]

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
    

    if block_ID == BLOCK_ID_conveyor:
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False
        b.inputs = [(1, 4.0),(2, 4.0),(3, 4.0),(4, 4.0),(5, 4.0),(6, 4.0),(7, 4.0),(8, 4.0),(9, 4.0),(10, 4.0),(11, 4.0),(12, 4.0),(13, 4.0),(14, 4.0),(15, 4.0),(16, 4.0),(17, 4.0),(18, 4.0),(19, 4.0),(20, 4.0)]

    if block_ID == BLOCK_ID_overflow_gate:
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False
        b.inputs = [(1, 10000.0),(2, 10000.0),(3, 10000.0),(4, 10000.0),(5, 10000.0),(6, 10000.0),(7, 10000.0),(8, 10000.0),(9, 10000.0),(10, 10000.0),(11, 10000.0),(12, 10000.0),(13, 10000.0),(14, 10000.0),(15, 10000.0),(16, 10000.0),(17, 10000.0),(18, 10000.0),(19, 10000.0),(20, 10000.0)]
        
    foot_print_map[y][x] = b

    create_connection_map_per_block(b, items_in, items_out)




 
def create_connection_map_per_block(b: Block, connection_map_in_item: List[List[List[Out_going_edge]]], connection_map_out_item: List[List[List[Out_going_edge]]]):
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



    if b.block_ID == BLOCK_ID_conveyor:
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
            
    if b.block_ID == BLOCK_ID_overflow_gate:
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

    if b.block_ID == BLOCK_ID_underflow_gate:
        for input in b.inputs:
            item_id, amount = input


            y = b.position[0]
            x = b.position[1]

            connection_map_in_item[item_id][y][x].add_destination(y, x-1, amount, ROTATION_RIGHT, 2)
            connection_map_in_item[item_id][y][x].add_destination(y-1, x, amount, ROTATION_UP, 2)
            connection_map_in_item[item_id][y][x].add_destination(y, x+1, amount, ROTATION_LEFT, 2)
            connection_map_in_item[item_id][y][x].add_destination(y+1, x, amount, ROTATION_DOWN, 2)
        

            connection_map_out_item[item_id][y][x-1].add_destination(y, x, amount, ROTATION_LEFT, 2)
            connection_map_out_item[item_id][y-1][x].add_destination(y, x, amount, ROTATION_DOWN, 2)
            connection_map_out_item[item_id][y][x+1].add_destination(y, x, amount, ROTATION_RIGHT, 2)
            connection_map_out_item[item_id][y+1][x].add_destination(y, x, amount, ROTATION_UP, 2)
        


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
                    
            if block.size == 2:
                for dy in (0, -1):
                    for dx in (0, 1):
                        ny = y + dy
                        nx = x + dx
                        if 0 <= ny < GRID_H and 0 <= nx < GRID_W and (ny != y or nx != x):
                            footprint_ascii[ny][nx] = "##"

    rows: List[str] = []
    border = "+" + "+".join(["----"] * GRID_W) + "+"
    for row in reversed(footprint_ascii):
        rows.append(border)
        rows.append("|" + "|".join(f"{cell:^4}" for cell in row) + "|")
    rows.append(border)
    return "\n".join(rows)


def ascii_flow(connection_map: List[List[List[Out_going_edge]]]) -> str:
    lines: List[str] = []
    for item_id, item_grid in enumerate(connection_map):
        item_lines: List[str] = []
        for y, row in enumerate(item_grid):
            for x, edge in enumerate(row):
                if not edge.destinations:
                    continue
                destinations = ", ".join(
                    f"({dy},{dx}) {ROTATION_TO_ARROW.get(flow_rotation, '?')} {flow:g}"
                    for (dy, dx), (flow, flow_rotation, _strength) in sorted(edge.destinations.items())
                )
                item_lines.append(f"  ({y},{x}) -> {destinations}")
        if item_lines:
            lines.append(f"item {item_id}:")
            lines.extend(item_lines)
    return "\n".join(lines) if lines else "(no flow)"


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
    if block.block_ID != BLOCK_ID_conveyor:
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


def overflow_gate_destinations(item_id: int, gate_y: int, gate_x: int, incoming_y: int, incoming_x: int) -> list[tuple[int, int]]:
    dy = gate_y - incoming_y
    dx = gate_x - incoming_x
    straight = (gate_y + dy, gate_x + dx)
    sides = [(gate_y - dx, gate_x + dy), (gate_y + dx, gate_x - dy)]

    def is_valid_destination(target_y: int, target_x: int) -> bool:
        if not (0 <= target_y < GRID_H and 0 <= target_x < GRID_W):
            return False
        if block_covering_cell(target_y, target_x) is None:
            return False
        return (gate_y, gate_x) in items_in[item_id][target_y][target_x].destinations

    destinations: list[tuple[int, int]] = []
    if is_valid_destination(*straight):
        destinations.append(straight)
    destinations.extend(destination for destination in sides if is_valid_destination(*destination))
    return destinations


def overflow_gate_primary_input(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> tuple[int, int] | None:
    if seen is None:
        seen = set()

    gate = (gate_y, gate_x)
    if gate in seen:
        return None

    next_seen = set(seen)
    next_seen.add(gate)

    best_source: tuple[int, int] | None = None
    best_score = (-1, -1.0)

    for incoming_y, incoming_x in items_in[item_id][gate_y][gate_x].destinations:
        source_block = block_covering_cell(incoming_y, incoming_x)
        if source_block is None:
            continue

        edge = items_in[item_id][gate_y][gate_x].destinations.get((incoming_y, incoming_x))
        if edge is None:
            continue

        if source_block.block_ID == BLOCK_ID_conveyor:
            if conveyor_output_cell(source_block) != (gate_y, gate_x):
                continue
            candidate_priority = 2
            candidate_flow = float(edge[0])
        elif source_block.block_ID == BLOCK_ID_overflow_gate:
            candidate_priority = 1
            candidate_flow = float(edge[0])
            if (incoming_y, incoming_x) not in next_seen:
                source_incoming = overflow_gate_primary_input(item_id, incoming_y, incoming_x, next_seen)
                if source_incoming is None:
                    continue
                source_destinations = overflow_gate_destinations(item_id, incoming_y, incoming_x, source_incoming[0], source_incoming[1])
                if (gate_y, gate_x) not in source_destinations:
                    continue
        else:
            candidate_priority = 3
            candidate_flow = 0.0
            for output_item_id, amount in source_block.outputs:
                if output_item_id == item_id:
                    candidate_flow = float(amount)
                    break
            if candidate_flow <= 1e-12:
                continue

        candidate_score = (candidate_priority, candidate_flow)
        if candidate_score > best_score:
            best_score = candidate_score
            best_source = (incoming_y, incoming_x)

    return best_source


def overflow_gate_all_destinations(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> set[tuple[int, int]]:
    primary_input = overflow_gate_primary_input(item_id, gate_y, gate_x, seen)
    if primary_input is None:
        return set()

    return set(overflow_gate_destinations(item_id, gate_y, gate_x, primary_input[0], primary_input[1]))


def overflow_gate_ordered_destinations(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> list[tuple[int, int]]:
    primary_input = overflow_gate_primary_input(item_id, gate_y, gate_x, seen)
    if primary_input is None:
        return []

    return overflow_gate_destinations(item_id, gate_y, gate_x, primary_input[0], primary_input[1])


def overflow_gate_side_capacity_before_terminal(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> float:
    if seen is None:
        seen = set()

    gate = (gate_y, gate_x)
    if gate in seen:
        return 0.0

    next_seen = set(seen)
    next_seen.add(gate)
    destinations = overflow_gate_ordered_destinations(item_id, gate_y, gate_x, seen)
    if not destinations:
        return 0.0

    total_capacity = 0.0
    preferred_target = destinations[0]
    preferred_block = foot_print_map[preferred_target[0]][preferred_target[1]]
    if preferred_block.block_ID == BLOCK_ID_overflow_gate:
        total_capacity += overflow_gate_side_capacity_before_terminal(
            item_id,
            preferred_target[0],
            preferred_target[1],
            next_seen,
        )

    for target_y, target_x in destinations[1:]:
        edge = items_in[item_id][target_y][target_x].destinations.get((gate_y, gate_x))
        if edge is None:
            continue
        edge_flow, _rotation, _strength = edge
        total_capacity += float(edge_flow)

    return total_capacity


def overflow_gate_preferred_capacity(item_id: int, gate_y: int, gate_x: int, seen: set[tuple[int, int]] | None = None) -> float:
    if seen is None:
        seen = set()

    gate = (gate_y, gate_x)
    if gate in seen:
        return 0.0

    next_seen = set(seen)
    next_seen.add(gate)
    destinations = overflow_gate_ordered_destinations(item_id, gate_y, gate_x, seen)
    if not destinations:
        return 0.0

    preferred_target = destinations[0]
    preferred_edge = items_in[item_id][preferred_target[0]][preferred_target[1]].destinations.get((gate_y, gate_x))
    if preferred_edge is None:
        return 0.0

    edge_flow, _rotation, _strength = preferred_edge
    preferred_capacity = float(edge_flow)
    preferred_block = foot_print_map[preferred_target[0]][preferred_target[1]]
    if preferred_block.block_ID == BLOCK_ID_overflow_gate:
        downstream_capacity = overflow_gate_side_capacity_before_terminal(item_id, preferred_target[0], preferred_target[1], next_seen)
        downstream_destinations = overflow_gate_ordered_destinations(item_id, preferred_target[0], preferred_target[1], next_seen)
        if downstream_destinations:
            downstream_primary_block = foot_print_map[downstream_destinations[0][0]][downstream_destinations[0][1]]
            if downstream_primary_block.is_factory or (
                item_id == ITEM_ID_graphite and downstream_primary_block.block_ID == BLOCK_ID_item_void
            ):
                downstream_capacity += overflow_gate_preferred_capacity(item_id, preferred_target[0], preferred_target[1], next_seen)
        preferred_capacity = min(preferred_capacity, downstream_capacity)

    return preferred_capacity


def overflow_gate_incoming_capacity(item_id: int, gate_y: int, gate_x: int) -> float:
    total_incoming = 0.0

    for incoming_y, incoming_x in items_in[item_id][gate_y][gate_x].destinations:
        source_block = block_covering_cell(incoming_y, incoming_x)
        if source_block is None:
            continue

        edge = items_in[item_id][gate_y][gate_x].destinations.get((incoming_y, incoming_x))
        if edge is None:
            continue

        edge_flow, _rotation, _strength = edge
        if source_block.block_ID == BLOCK_ID_conveyor:
            if conveyor_output_cell(source_block) != (gate_y, gate_x):
                continue
            total_incoming += float(edge_flow)
            continue

        if source_block.block_ID == BLOCK_ID_overflow_gate:
            source_destinations = overflow_gate_ordered_destinations(item_id, incoming_y, incoming_x)
            if source_destinations and source_destinations[0] == (gate_y, gate_x):
                total_incoming += overflow_gate_preferred_capacity(item_id, incoming_y, incoming_x)
                total_incoming += overflow_gate_side_capacity_before_terminal(item_id, incoming_y, incoming_x)
            continue

        source_output = 0.0
        for output_item_id, amount in source_block.outputs:
            if output_item_id == item_id:
                source_output = float(amount)
                break
        if source_output <= 1e-12:
            continue
        total_incoming += source_output

    return total_incoming


def build_capacity_graph_for_item(item_id: int):
    capacity = defaultdict(lambda: defaultdict(float))
    metadata: dict[tuple[int, int], tuple[int, int]] = {}
    edge_aliases: dict[tuple[int, int], tuple[int, int]] = {}

    for y in range(GRID_H):
        for x in range(GRID_W):
            source = node_id(y, x)

            for (ny, nx), (edge_flow, rotation, strength) in items_out[item_id][y][x].destinations.items():
                if 0 <= ny < GRID_H and 0 <= nx < GRID_W:
                    source_block = block_covering_cell(y, x)
                    destination_block = block_covering_cell(ny, nx)
                    if destination_block is None:
                        continue
                    if source_block is not None and source_block.is_factory:
                        consumes_item = any(input_item_id == item_id for input_item_id, _amount in source_block.inputs)
                        if consumes_item and source_block is not destination_block:
                            continue
                    if source_block is not None and source_block.block_ID == BLOCK_ID_overflow_gate:
                        continue
                    if destination_block.block_ID == BLOCK_ID_overflow_gate:
                        primary_input = overflow_gate_primary_input(item_id, ny, nx)
                        if primary_input != (y, x):
                            continue
                    if destination_block.block_ID != BLOCK_ID_item_source and source_block is not destination_block and (y, x) not in items_in[item_id][ny][nx].destinations:
                        continue
                    destination = node_id(ny, nx)
                    capacity[source][destination] += float(edge_flow)
                    metadata[(source, destination)] = (rotation, strength)

            for (ny, nx), (edge_flow, rotation, strength) in items_in[item_id][y][x].destinations.items():
                if 0 <= ny < GRID_H and 0 <= nx < GRID_W:
                    source_block = block_covering_cell(ny, nx)
                    destination_block = block_covering_cell(y, x)
                    if source_block is not None and source_block.is_factory:
                        consumes_item = any(input_item_id == item_id for input_item_id, _amount in source_block.inputs)
                        if consumes_item and source_block is not destination_block:
                            continue
                    if source_block is not None and source_block.block_ID == BLOCK_ID_conveyor:
                        conveyor_destination = conveyor_output_cell(source_block)
                        if conveyor_destination != (y, x):
                            continue
                    if source_block is not None and source_block.block_ID == BLOCK_ID_overflow_gate:
                        continue
                    if destination_block.block_ID == BLOCK_ID_overflow_gate:
                        primary_input = overflow_gate_primary_input(item_id, y, x)
                        if primary_input != (ny, nx):
                            continue
                    source_from_neighbor = node_id(ny, nx)
                    capacity[source_from_neighbor][source] += float(edge_flow)
                    metadata[(source_from_neighbor, source)] = (rotation, strength)

    next_virtual_node = GRID_H * GRID_W
    for gate_y in range(GRID_H):
        for gate_x in range(GRID_W):
            gate_block = foot_print_map[gate_y][gate_x]
            if gate_block.block_ID != BLOCK_ID_overflow_gate:
                continue

            source = node_id(gate_y, gate_x)
            destinations = overflow_gate_ordered_destinations(item_id, gate_y, gate_x)
            if not destinations:
                continue

            preferred_target = destinations[0]
            fallback_targets = destinations[1:]
            primary_input = overflow_gate_primary_input(item_id, gate_y, gate_x)
            primary_input_block = None if primary_input is None else block_covering_cell(primary_input[0], primary_input[1])
            overflow_strength_penalty = 1 if primary_input_block is not None and primary_input_block.block_ID == BLOCK_ID_overflow_gate else 0
            downstream_prefers_factory = False
            preferred_target_block = block_covering_cell(preferred_target[0], preferred_target[1])
            if preferred_target_block is not None and preferred_target_block.block_ID == BLOCK_ID_overflow_gate:
                downstream_destinations = overflow_gate_ordered_destinations(item_id, preferred_target[0], preferred_target[1])
                if downstream_destinations:
                    downstream_primary_block = block_covering_cell(downstream_destinations[0][0], downstream_destinations[0][1])
                    downstream_prefers_factory = downstream_primary_block is not None and downstream_primary_block.is_factory

            preferred_edge = items_in[item_id][preferred_target[0]][preferred_target[1]].destinations.get((gate_y, gate_x))
            preferred_capacity = overflow_gate_preferred_capacity(item_id, gate_y, gate_x)
            incoming_capacity = overflow_gate_incoming_capacity(item_id, gate_y, gate_x)
            if preferred_edge is not None:
                _edge_flow, rotation, strength = preferred_edge

                if preferred_capacity > 1e-12:
                    if preferred_target_block is not None and preferred_target_block.block_ID == BLOCK_ID_overflow_gate:
                        target_primary_input = overflow_gate_primary_input(item_id, preferred_target[0], preferred_target[1])
                        if target_primary_input != (gate_y, gate_x):
                            preferred_capacity = 0.0
                    if preferred_capacity <= 1e-12:
                        continue
                    destination = node_id(*preferred_target)
                    capacity[source][destination] += preferred_capacity
                    metadata[(source, destination)] = (rotation, max(strength - 1 - overflow_strength_penalty, 0))

            if not fallback_targets:
                continue

            side_node = next_virtual_node
            next_virtual_node += 1
            side_capacity = 0.0

            for target_y, target_x in fallback_targets:
                destination_block = block_covering_cell(target_y, target_x)
                if destination_block is None:
                    continue
                if downstream_prefers_factory and destination_block.is_factory:
                    continue
                if destination_block.block_ID == BLOCK_ID_overflow_gate:
                    target_primary_input = overflow_gate_primary_input(item_id, target_y, target_x)
                    if target_primary_input != (gate_y, gate_x):
                        continue

                edge = items_in[item_id][target_y][target_x].destinations.get((gate_y, gate_x))
                if edge is None:
                    continue

                edge_flow, rotation, strength = edge
                destination = node_id(target_y, target_x)
                side_capacity += float(edge_flow)
                capacity[side_node][destination] += float(edge_flow)
                metadata[(side_node, destination)] = (rotation, max(strength - 1 - overflow_strength_penalty, 0))
                edge_aliases[(side_node, destination)] = (source, destination)

            side_overflow_capacity = min(side_capacity, max(0.0, incoming_capacity - preferred_capacity))
            if side_overflow_capacity > 1e-12:
                capacity[source][side_node] += side_overflow_capacity

    return capacity, metadata, edge_aliases


def capacity_components(capacity) -> List[set[int]]:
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
    for y in range(GRID_H):
        for x in range(GRID_W):
            if foot_print_map[y][x].block_ID == block_id:
                return (y, x)
    raise ValueError(f"Block {block_id} not found")


def find_all_blocks(block_id: int) -> List[tuple[int, int]]:
    blocks: List[tuple[int, int]] = []
    for y in range(GRID_H):
        for x in range(GRID_W):
            if foot_print_map[y][x].block_ID == block_id:
                blocks.append((y, x))
    if not blocks:
        raise ValueError(f"Block {block_id} not found")
    return blocks


def write_actual_flow(item_id: int, capacity, residual, metadata, edge_aliases, actual_flow: List[List[List[Out_going_edge]]]):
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
            actual_flow[item_id][y][x].add_destination(ny, nx, used_flow, rotation, strength)


def merge_flow_maps(target_flow: List[List[List[Out_going_edge]]], added_flow: List[List[List[Out_going_edge]]]) -> None:
    for item_id, item_grid in enumerate(added_flow):
        for y, row in enumerate(item_grid):
            for x, edge in enumerate(row):
                for (ny, nx), (flow, rotation, strength) in edge.destinations.items():
                    existing = target_flow[item_id][y][x].destinations.get((ny, nx))
                    if existing is not None:
                        flow += existing[0]
                    target_flow[item_id][y][x].add_destination(ny, nx, flow, rotation, strength)

def run_component_maxflow(capacity, metadata, edge_aliases, source_supplies: dict[int, float], sink_nodes: set[int], item_id: int, actual_flow: List[List[List[Out_going_edge]]]) -> dict[int, float]:
    delivered_to_sinks: dict[int, float] = defaultdict(float)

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

        for node in component_sinks:
            delivered_to_sinks[node] += component_capacity[node][super_sink] - component_residual[node][super_sink]

    return delivered_to_sinks


def compute_actual_flow() -> List[List[List[Out_going_edge]]]:
    actual_flow: List[List[List[Out_going_edge]]] = create_empty_flow_map()

    source_positions = [
        (y, x)
        for y in range(GRID_H)
        for x in range(GRID_W)
        if foot_print_map[y][x].block_ID == BLOCK_ID_item_source
    ]
    press_positions = [
        (y, x)
        for y in range(GRID_H)
        for x in range(GRID_W)
        if foot_print_map[y][x].block_ID == BLOCK_ID_graph_press
    ]
    void_positions = [
        (y, x)
        for y in range(GRID_H)
        for x in range(GRID_W)
        if foot_print_map[y][x].block_ID == BLOCK_ID_item_void
    ]

    if not source_positions:
        return actual_flow

    press_blocks = [foot_print_map[press_y][press_x] for press_y, press_x in press_positions]
    press_node_groups = [block_nodes(press_block) for press_block in press_blocks]
    void_nodes = [node_id(void_y, void_x) for void_y, void_x in void_positions]

    coal_supply = 0.0
    source_y, source_x = source_positions[0]
    for output_item_id, amount in foot_print_map[source_y][source_x].outputs:
        if output_item_id == ITEM_ID_coal:
            coal_supply = float(amount)
            break

    coal_capacity, coal_metadata, coal_edge_aliases = build_capacity_graph_for_item(ITEM_ID_coal)
    coal_to_press_by_node = run_component_maxflow(
        coal_capacity,
        coal_metadata,
        coal_edge_aliases,
        {node_id(source_y, source_x): coal_supply},
        {press_node for press_nodes in press_node_groups for press_node in press_nodes},
        ITEM_ID_coal,
        actual_flow,
    )

    graphite_capacity, graphite_metadata, graphite_edge_aliases = build_capacity_graph_for_item(ITEM_ID_graphite)
    graphite_reverse_capacity: dict[int, set[int]] = defaultdict(set)
    for source, destinations in graphite_capacity.items():
        for destination, edge_capacity in destinations.items():
            if edge_capacity > 1e-12:
                graphite_reverse_capacity[destination].add(source)

    graphite_reachable_to_void: set[int] = set(void_nodes)
    graphite_reachable_queue = deque(void_nodes)
    while graphite_reachable_queue:
        node = graphite_reachable_queue.popleft()
        for predecessor in graphite_reverse_capacity.get(node, ()):
            if predecessor in graphite_reachable_to_void:
                continue
            graphite_reachable_to_void.add(predecessor)
            graphite_reachable_queue.append(predecessor)

    total_coal_to_press = sum(coal_to_press_by_node.values())
    if void_nodes:
        remaining_coal_supply = max(0.0, coal_supply - total_coal_to_press)
        if remaining_coal_supply > 1e-12:
            remaining_coal_flow = create_empty_flow_map()
            run_component_maxflow(
                coal_capacity,
                coal_metadata,
                coal_edge_aliases,
                {node_id(source_y, source_x): remaining_coal_supply},
                set(void_nodes),
                ITEM_ID_coal,
                remaining_coal_flow,
            )
            merge_flow_maps(actual_flow, remaining_coal_flow)

    press_exit_nodes: dict[tuple[int, int], List[int]] = {}
    for press_block in press_blocks:
        press_nodes = set(block_nodes(press_block))
        exit_edges: List[tuple[int, int]] = []
        for press_node in press_nodes:
            for neighbor in graphite_capacity[press_node]:
                if neighbor not in press_nodes:
                    if neighbor not in graphite_reachable_to_void:
                        continue
                    exit_edges.append((press_node, neighbor))

        press_exit_nodes[press_block.position] = [press_node for press_node, _ in exit_edges]

        if not exit_edges:
            continue

        graphite_output = 0.0
        for output_item_id, amount in press_block.outputs:
            if output_item_id == ITEM_ID_graphite:
                graphite_output = float(amount)
                break

        if graphite_output <= 1e-12:
            continue

        exit_capacity = graphite_output / len(exit_edges)
        for press_node, sink_node in exit_edges:
            graphite_capacity[press_node][sink_node] = exit_capacity

    graphite_sources: dict[int, float] = {}
    for press_block, press_nodes in zip(press_blocks, press_node_groups):
        coal_to_press = sum(coal_to_press_by_node.get(press_node, 0.0) for press_node in press_nodes)
        coal_required = 0.0
        graphite_output = 0.0

        for input_item_id, amount in press_block.inputs:
            if input_item_id == ITEM_ID_coal:
                coal_required = float(amount)
                break

        for output_item_id, amount in press_block.outputs:
            if output_item_id == ITEM_ID_graphite:
                graphite_output = float(amount)
                break

        if coal_to_press > 1e-12 and coal_required > 1e-12 and graphite_output > 1e-12:
            produced_graphite = min(graphite_output, (coal_to_press / coal_required) * graphite_output)
            sink_exit_nodes = press_exit_nodes.get(press_block.position, [])

            if press_block.size == 2 and len(sink_exit_nodes) > 1:
                cycle_nodes = size2_block_cycle_nodes(press_block)
                cycle_index = {node: index for index, node in enumerate(cycle_nodes)}
                share = produced_graphite / len(sink_exit_nodes)
                for exit_node in sink_exit_nodes:
                    predecessor = cycle_nodes[(cycle_index[exit_node] - 1) % len(cycle_nodes)]
                    graphite_sources[predecessor] = graphite_sources.get(predecessor, 0.0) + share
            else:
                graphite_sources[press_nodes[0]] = graphite_sources.get(press_nodes[0], 0.0) + produced_graphite
    run_component_maxflow(
        graphite_capacity,
        graphite_metadata,
        graphite_edge_aliases,
        graphite_sources,
        set(void_nodes),
        ITEM_ID_graphite,
        actual_flow,
    )

    if void_nodes:
        source_supplies_by_item: dict[int, dict[int, float]] = defaultdict(dict)
        items_with_non_void_consumers: set[int] = set()

        for y in range(GRID_H):
            for x in range(GRID_W):
                block = foot_print_map[y][x]
                if block.block_ID == -1:
                    continue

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

    return actual_flow



def setup_default_demo() -> None:
    reset_state()
    place_block(1, 1, BLOCK_ID_graph_press, ROTATION_DOWN, 0, foot_print_map, items_in, items_out)
    place_block(2, 1, BLOCK_ID_item_source, ROTATION_DOWN, ITEM_ID_coal, foot_print_map, items_in, items_out)
    place_block(1, 3, BLOCK_ID_item_void, ROTATION_DOWN, 0, foot_print_map, items_in, items_out)
    place_block(0, 3, BLOCK_ID_item_void, ROTATION_DOWN, 0, foot_print_map, items_in, items_out)


def load_test_case(path: str) -> dict | list[dict]:
    with open(path, "r", encoding="utf-8") as test_case_file:
        return json.load(test_case_file)


def load_test_cases(path: str) -> list[dict]:
    loaded = load_test_case(path)
    if isinstance(loaded, list):
        return loaded
    if isinstance(loaded, dict) and isinstance(loaded.get("test_cases"), list):
        return loaded["test_cases"]
    return [loaded]


def apply_test_case(test_case: dict) -> None:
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
        )


def flow_to_records(flow_map: List[List[List[Out_going_edge]]], precision: int = 9) -> list[dict]:
    records: list[dict] = []
    for item_id, item_grid in enumerate(flow_map):
        for y, row in enumerate(item_grid):
            for x, edge in enumerate(row):
                for (ny, nx), (flow, rotation, strength) in sorted(edge.destinations.items()):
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


def run_test_case(test_case: dict) -> tuple[bool, list[dict], list[dict]]:
    apply_test_case(test_case)
    actual_flow = compute_actual_flow()
    actual_records = flow_to_records(actual_flow)
    expected_records = expected_flow_to_records(test_case.get("expected_flow", []))
    return actual_records == expected_records, actual_records, expected_records
