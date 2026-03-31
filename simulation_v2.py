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

GRID_W = 2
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
        self.is_factory: bool = False





foot_print_map:List[List[Block]] =  [[Block() for _ in range(GRID_W)] for _ in range(GRID_H)]





class Out_going_edge:
    def __init__(self):
        # where the edge goes to, the amount of items that can be sent, and the strength of connection
        self.destinations: dict[tuple[int, int], tuple[float, int]] = {}

    def add_destination(self, x: int, y: int, flow: float, conncection_streght: int):
        self.destinations[(x, y)] = (flow, conncection_streght)




# 20 2D array for storing the connection and possible flow of items
items_in:List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

# 20 2D array for storing the connection and possible flow of items
items_out:List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

# 11 2D array for storing the connection and possible flow of liquids
liquids_in:List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

liquids_out:List[List[List[Out_going_edge]]] = [[[Out_going_edge() for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

test: List[List[List[int]]] = [[[0 for _ in range(GRID_W)] for _ in range(GRID_H)] for _ in range(21)]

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
                    connection_map_in_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0]-1, b.position[1], amount, 2)
                    connection_map_in_item[item_id][b.position[0]-1][b.position[1]].add_destination(b.position[0]-1, b.position[1]+1, amount, 2)
                    connection_map_in_item[item_id][b.position[0]-1][b.position[1]+1].add_destination(b.position[0], b.position[1]+1, amount, 2)
                    connection_map_in_item[item_id][b.position[0]][b.position[1]+1].add_destination(b.position[0], b.position[1], amount, 2)
                    
                    if b.position[1] > 0:
                        connection_map_in_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0], b.position[1]-1, amount, 2)
                        connection_map_in_item[item_id][b.position[0]-1][b.position[1]].add_destination(b.position[0]-1, b.position[1]-1, amount, 2)

                    if b.position[0] >= 2:
                        connection_map_in_item[item_id][b.position[0]-1][b.position[1]].add_destination(b.position[0]-2, b.position[1], amount, 2)
                        connection_map_in_item[item_id][b.position[0]-1][b.position[1]+1].add_destination(b.position[0]-2, b.position[1]+1, amount, 2)

                    if b.position[1] < GRID_W - 2:
                        connection_map_in_item[item_id][b.position[0]][b.position[1]+1].add_destination(b.position[0], b.position[1]+2, amount, 2)
                        connection_map_in_item[item_id][b.position[0]-1][b.position[1]+1].add_destination(b.position[0]-1, b.position[1]+2, amount, 2)

                    if b.position[0] < GRID_H-1:
                        connection_map_in_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0]+1, b.position[1], amount, 2)
                        connection_map_in_item[item_id][b.position[0]][b.position[1]+1].add_destination(b.position[0]+1, b.position[1]+1, amount, 2)                    

            for output in b.outputs:
                item_id, amount = output

                if b.size == 2:
                    if b.position[0] > 0 and b.position[0] < GRID_H and b.position[1] >= 0 and b.position[1] < GRID_W-1:
                        connection_map_out_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0]+1, b.position[1], amount, 2)
                        connection_map_out_item[item_id][b.position[0]-1][b.position[1]].add_destination(b.position[0]+1, b.position[1]+1, amount, 2)
                        connection_map_out_item[item_id][b.position[0]-1][b.position[1]+1].add_destination(b.position[0], b.position[1]+1, amount, 2)
                        connection_map_out_item[item_id][b.position[0]][b.position[1]+1].add_destination(b.position[0], b.position[1], amount, 2)

                        #reverse connection compare to the input:
                        if b.position[1] > 0:
                            connection_map_out_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0], b.position[1]-1, amount, 2)
                            connection_map_out_item[item_id][b.position[0]-1][b.position[1]].add_destination(b.position[0]-1, b.position[1]-1, amount, 2)

                        if b.position[0] >= 2:
                            connection_map_out_item[item_id][b.position[0]-1][b.position[1]].add_destination(b.position[0]-2, b.position[1], amount, 2)
                            connection_map_out_item[item_id][b.position[0]-1][b.position[1]+1].add_destination(b.position[0]-2, b.position[1]+1, amount, 2)

                        if b.position[1] < GRID_W - 2:
                            connection_map_out_item[item_id][b.position[0]][b.position[1]+2].add_destination(b.position[0], b.position[1]+1, amount, 2)
                            connection_map_out_item[item_id][b.position[0]-1][b.position[1]+2].add_destination(b.position[0]-1, b.position[1]+1, amount, 2)

                        if b.position[0] < GRID_H:
                            connection_map_out_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0]+1, b.position[1], amount, 2)
                            connection_map_out_item[item_id][b.position[0]][b.position[1]+1].add_destination(b.position[0]+1, b.position[1]+1, amount, 2)

    if b.block_ID == BLOCK_ID_item_source:
        for output in b.outputs:
            item_id, amount = output
            connection_map_out_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0]+1, b.position[1], amount, 2)
            connection_map_out_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0]-1, b.position[1], amount, 2)
            connection_map_out_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0], b.position[1]+1, amount, 2)
            connection_map_out_item[item_id][b.position[0]][b.position[1]].add_destination(b.position[0], b.position[1]-1, amount, 2)
    


    if b.block_ID == BLOCK_ID_item_void:
        for input in b.inputs:
            item_id, amount = input
            connection_map_in_item[item_id][b.position[0]+1][b.position[1]].add_destination(b.position[0], b.position[1], amount, 2)
            connection_map_in_item[item_id][b.position[0]-1][b.position[1]].add_destination(b.position[0], b.position[1], amount, 2)
            connection_map_in_item[item_id][b.position[0]][b.position[1]+1].add_destination(b.position[0], b.position[1], amount, 2)
            connection_map_in_item[item_id][b.position[0]][b.position[1]-1].add_destination(b.position[0], b.position[1], amount, 2)



print(foot_print_map)










place_block(1,0, BLOCK_ID_graph_press, ROTATION_DOWN, 0, foot_print_map, items_in, items_out)


print(foot_print_map)