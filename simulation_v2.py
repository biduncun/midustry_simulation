from collections import defaultdict, deque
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

GRID_W = 6
GRID_H = 6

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
}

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
        b.outputs = [(config, 100.0)]
    

    if block_ID == BLOCK_ID_item_void:
        b.size = 1
        b.is_factory = False
        b.can_be_unloaded = False
        b.inputs = [(1, 1000.0),(2, 1000.0),(3, 1000.0),(4, 1000.0),(5, 1000.0),(6, 1000.0),(7, 1000.0),(8, 1000.0),(9, 1000.0),(10, 1000.0),(11, 1000.0),(12, 1000.0),(13, 1000.0),(14, 1000.0),(15, 1000.0),(16, 1000.0),(17, 1000.0),(18, 1000.0),(19, 1000.0),(20, 1000.0)]
    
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
                    connection_map_in_item[item_id][y][x].add_destination(y-1, x, amount,ROTATION_DOWN, 2)
                    connection_map_in_item[item_id][y-1][x].add_destination(y-1, x+1, amount,ROTATION_RIGHT, 2)
                    connection_map_in_item[item_id][y-1][x+1].add_destination(y, x+1, amount,ROTATION_UP, 2)
                    connection_map_in_item[item_id][y][x+1].add_destination(y, x, amount,ROTATION_LEFT, 2)

                    if b.position[1] > 0: # coimg from left
                        connection_map_in_item[item_id][y][x].add_destination(y, x-1, amount, ROTATION_RIGHT, 2)
                        connection_map_in_item[item_id][y-1][x].add_destination(y-1, x-1, amount, ROTATION_RIGHT, 2)
    
                    if b.position[0] >= 2: # coming from bottom
                        connection_map_in_item[item_id][y-1][x].add_destination(y-2, x, amount, ROTATION_UP, 2)
                        connection_map_in_item[item_id][y-1][x+1].add_destination(y-2, x-1, amount, ROTATION_UP, 2)
                        
 
                    if b.position[1] < GRID_W - 2: # comming from right
                        connection_map_in_item[item_id][y][x+1].add_destination(y, x+2, amount, ROTATION_LEFT, 2)
                        connection_map_in_item[item_id][y-1][x+1].add_destination(y-1, x+2, amount, ROTATION_LEFT, 2)
 
                    if b.position[0] < GRID_H-1: # coming from top
                        connection_map_in_item[item_id][y][x].add_destination(y+1, x, amount, ROTATION_DOWN, 2)
                        connection_map_in_item[item_id][y][x+1].add_destination(y+1, x+1, amount, ROTATION_DOWN, 2)
 
            for output in b.outputs:
                item_id, amount = output

                if b.size == 2:
                    if b.position[0] > 0 and b.position[0] < GRID_H and b.position[1] >= 0 and b.position[1] < GRID_W-1:
                        y = b.position[0]
                        x = b.position[1]
                        connection_map_out_item[item_id][y][x].add_destination(y-1, x, amount,ROTATION_DOWN, 2)
                        connection_map_out_item[item_id][y-1][x].add_destination(y-1, x+1, amount,ROTATION_RIGHT, 2)
                        connection_map_out_item[item_id][y-1][x+1].add_destination(y, x+1, amount,ROTATION_UP, 2)
                        connection_map_out_item[item_id][y][x+1].add_destination(y, x, amount,ROTATION_LEFT, 2)

                        #reverse connection compare to the input:
                        if x > 0: # going out to left
                            connection_map_out_item[item_id][y][x-1].add_destination(y, x, amount,ROTATION_LEFT, 2)
                            connection_map_out_item[item_id][y-1][x-1].add_destination(y-1, x, amount, ROTATION_LEFT, 2)


                        if y >= 2: # going out to bottom
                            connection_map_out_item[item_id][y-2][x].add_destination(y-1, x, amount, ROTATION_DOWN, 2)
                            connection_map_out_item[item_id][y-2][x+1].add_destination(y-1, x+1, amount, ROTATION_DOWN, 2)

                        if x < GRID_W - 2: # going ot to right
                            connection_map_out_item[item_id][y][x+2].add_destination(y, x+1, amount, ROTATION_RIGHT, 2)
                            connection_map_out_item[item_id][y-1][x+2].add_destination(y-1, x+1, amount, ROTATION_RIGHT, 2)

                        if y < GRID_H - 1: # going out to top
                            connection_map_out_item[item_id][y+1][x].add_destination(y, x, amount, ROTATION_UP, 2)
                            connection_map_out_item[item_id][y+1][x+1].add_destination(y, x+1, amount, ROTATION_UP, 2)


    if b.block_ID == BLOCK_ID_item_source:
        for output in b.outputs:
            item_id, amount = output
            y = b.position[0]
            x = b.position[1]
            
            
            if x > 0: # going from left
                connection_map_out_item[item_id][y][x-1].add_destination(y, x, amount, ROTATION_RIGHT, 2)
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


def build_capacity_graph_for_item(item_id: int):
    capacity = defaultdict(lambda: defaultdict(float))
    metadata: dict[tuple[int, int], tuple[int, int]] = {}

    for y in range(GRID_H):
        for x in range(GRID_W):
            source = node_id(y, x)

            for (ny, nx), (edge_flow, rotation, strength) in items_out[item_id][y][x].destinations.items():
                if 0 <= ny < GRID_H and 0 <= nx < GRID_W:
                    destination = node_id(ny, nx)
                    capacity[source][destination] += float(edge_flow)
                    metadata[(source, destination)] = (rotation, strength)

            for (ny, nx), (edge_flow, rotation, strength) in items_in[item_id][y][x].destinations.items():
                if 0 <= ny < GRID_H and 0 <= nx < GRID_W:
                    source_from_neighbor = node_id(ny, nx)
                    capacity[source_from_neighbor][source] += float(edge_flow)
                    metadata[(source_from_neighbor, source)] = (rotation, strength)

    return capacity, metadata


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


def write_actual_flow(item_id: int, capacity, residual, metadata, actual_flow: List[List[List[Out_going_edge]]]):
    for u, edges in capacity.items():
        for v, edge_capacity in edges.items():
            if u >= GRID_H * GRID_W or v >= GRID_H * GRID_W:
                continue

            used_flow = edge_capacity - residual[u][v]
            if used_flow <= 1e-12:
                continue

            y, x = pos_from_node_id(u)
            ny, nx = pos_from_node_id(v)
            rotation, strength = metadata[(u, v)]
            actual_flow[item_id][y][x].add_destination(ny, nx, used_flow, rotation, strength)


def compute_actual_flow() -> List[List[List[Out_going_edge]]]:
    actual_flow: List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

    source_y, source_x = find_first_block(BLOCK_ID_item_source)
    press_y, press_x = find_first_block(BLOCK_ID_graph_press)
    void_y, void_x = find_first_block(BLOCK_ID_item_void)

    source_node = node_id(source_y, source_x)
    press_node = node_id(press_y, press_x)
    void_node = node_id(void_y, void_x)
    super_source = GRID_H * GRID_W
    super_sink = super_source + 1

    coal_supply = 0.0
    for output_item_id, amount in foot_print_map[source_y][source_x].outputs:
        if output_item_id == ITEM_ID_coal:
            coal_supply = float(amount)
            break

    coal_capacity, coal_metadata = build_capacity_graph_for_item(ITEM_ID_coal)
    coal_capacity[super_source][source_node] += coal_supply
    coal_capacity[press_node][super_sink] += 1e9
    coal_to_press, coal_residual = edmonds_karp_maxflow(coal_capacity, super_source, super_sink)
    write_actual_flow(ITEM_ID_coal, coal_capacity, coal_residual, coal_metadata, actual_flow)

    graphite_capacity, graphite_metadata = build_capacity_graph_for_item(ITEM_ID_graphite)
    graphite_capacity[super_source][press_node] += 0.5 * coal_to_press
    graphite_capacity[void_node][super_sink] += 1e9
    _, graphite_residual = edmonds_karp_maxflow(graphite_capacity, super_source, super_sink)
    write_actual_flow(ITEM_ID_graphite, graphite_capacity, graphite_residual, graphite_metadata, actual_flow)

    return actual_flow


flow: List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]










place_block(1,1, BLOCK_ID_graph_press, ROTATION_DOWN, 0, foot_print_map, items_in, items_out)

place_block(3,2, BLOCK_ID_graph_press, ROTATION_DOWN, 0, foot_print_map, items_in, items_out)

place_block(2,1, BLOCK_ID_item_source, ROTATION_DOWN, 6, foot_print_map, items_in, items_out)

place_block(1,3, BLOCK_ID_item_void, ROTATION_DOWN, 0, foot_print_map, items_in, items_out)

flow = compute_actual_flow()

print("Footprint:")
print(ascii_footprint(foot_print_map))
print("Flow:")
print(ascii_flow(flow))
