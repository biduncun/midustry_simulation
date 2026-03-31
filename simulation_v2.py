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
                connection_map_out_item[item_id][y][x].add_destination(y, x-1, amount, ROTATION_RIGHT, 2)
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










place_block(1,1, BLOCK_ID_graph_press, ROTATION_DOWN, 0, foot_print_map, items_in, items_out)

place_block(1,0, BLOCK_ID_item_source, ROTATION_DOWN, 6, foot_print_map, items_in, items_out)

place_block(1,3, BLOCK_ID_item_void, ROTATION_DOWN, 0, foot_print_map, items_in, items_out)

print("Footprint:")
print(ascii_footprint(foot_print_map))
print("Flow:")
print(ascii_flow(items_out))
