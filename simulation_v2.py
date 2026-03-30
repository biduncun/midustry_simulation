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
GRID_H = 2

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





foot_print_map:List[List[Block]] =  [[Block() for _ in range(GRID_W)] for _ in range(GRID_H)]

def place_block(x: int, y:int, block_ID: int, rotation: int, config: int):
    b = Block()
    b.block_ID = block_ID
    b.rotation = rotation
    b.config = config
    b.position = (x, y)

    if block_ID == 1: #graphite press
        b.size = 2
        b.can_be_unloaded = True
        b.inputs = [(ITEM_ID_coal, 2.0/3.0)]
        b.outputs = [(ITEM_ID_graphite, 1.0/3.0)]




class Out_going_edge:
    def __init__(self):
        self.output_destinations: dict[tuple[int, int], float, int] = {}


# 20 2D array for storing the connection and possible flow of items
connection_map_item:List[List[List[Out_going_edge]]] = [[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)]

# 11 2D array for storing the connection and possible flow of liquids
connection_map_liquid:List[List[List[Out_going_edge]]] = [[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)]

 


print(foot_print_map)






