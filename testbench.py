import simulation_core as sc


def main() -> None:
    path = "/home/bi/Documents/Spring 2026/CSE676/code_for_the_project/sample_test_case.json"
    test_case_path = path
    if not test_case_path:
        print("No test case path provided.")
        return

    test_cases = sc.load_test_cases(test_case_path)
    total_cases = len(test_cases)
    for index, test_case in enumerate(test_cases, start=1):
        passed, actual_records, expected_records = sc.run_test_case(test_case)

        expected_flow = test_case.get("expected_flow", [])
        expected_no_flow = test_case.get("expected_no_flow", [])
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

        if passed and expected_no_flow:
            def matches_no_flow(record: dict, expectation: dict) -> bool:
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
                    block = sc.foot_print_map[record["from"][0]][record["from"][1]]
                    if block.block_ID != expectation["block_id"]:
                        return False
                return True

            passed = not any(
                matches_no_flow(record, expectation)
                for expectation in expected_no_flow
                for record in actual_records
            )

        if passed:
            print(f"PASS {index}/{total_cases}")
            continue

        flow = sc.compute_actual_flow()
        print(f"FAIL {index}/{total_cases}")
        print("Footprint:")
        print(sc.ascii_footprint(sc.foot_print_map))
        print("Flow:")
        print(sc.ascii_flow(flow))
        return

    print("PASS")


if __name__ == "__main__":
    main()
