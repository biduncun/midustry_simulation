import simulation_core as sc


def main() -> None:
    sc.setup_default_demo()
    flow = sc.compute_actual_flow()
    print("Footprint:")
    print(sc.ascii_footprint(sc.foot_print_map))
    print("Flow:")
    print(sc.ascii_flow(flow))


if __name__ == "__main__":
    main()
