import simulation_core as sc


def main() -> None:
    path = "/home/bi/Documents/Spring 2026/CSE676/code_for_the_project/sample_test_case.json"
    test_case_path = path
    if not test_case_path:
        print("No test case path provided.")
        return

    test_case = sc.load_test_case(test_case_path)
    passed, actual_records, expected_records = sc.run_test_case(test_case)
    
    expected_flow = test_case.get("expected_flow", [])
    if expected_flow:
        actual_set = {
            (
                record["item_id"],
                tuple(record["from"]),
                tuple(record["to"]),
                round(float(record["flow"]), 6),
                record["rotation"],
                record["strength"],
            )
            for record in actual_records
        }
        passed = all(
            (
                record["item_id"],
                tuple(record["from"]),
                tuple(record["to"]),
                round(float(record["flow"]), 6),
                record["rotation"],
                record["strength"],
            ) in actual_set
            for record in expected_records
        )

    if passed:
        print("PASS")
        return
    else:
        flow = sc.compute_actual_flow()
        print("Footprint:")
        print(sc.ascii_footprint(sc.foot_print_map))
        print("Flow:")
        print(sc.ascii_flow(flow))

    print("FAIL")
    print("Footprint:")
    print(sc.ascii_footprint(sc.foot_print_map))
    print("Flow:")
    print(sc.ascii_flow(sc.compute_actual_flow()))


if __name__ == "__main__":
    main()
