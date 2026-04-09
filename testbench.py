import sys
import math
from pathlib import Path

import simulation_core as sc

FLOW_EPSILON = 1e-6

DEFAULT_TEST_CASE_PATH = Path(__file__).resolve().with_name("TEST_bridge.json")
def resolve_test_case_path() -> str:
    if len(sys.argv) > 1 and sys.argv[1]:
        return sys.argv[1]
    return str(DEFAULT_TEST_CASE_PATH)


def flow_record_signature(record: dict) -> tuple:
    return (
        record["item_id"],
        tuple(record["from"]),
        tuple(record["to"]),
        record["rotation"],
        record["strength"],
    )


def matches_expected_flow(actual_record: dict, expected_record: dict) -> bool:
    return (
        flow_record_signature(actual_record) == flow_record_signature(expected_record)
        and math.isclose(
            float(actual_record["flow"]),
            float(expected_record["flow"]),
            rel_tol=0.0,
            abs_tol=FLOW_EPSILON,
        )
    )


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


def passes_mindustry_expectations(
    actual_records: list[dict],
    expected_records: list[dict],
    expected_no_flow: list[dict],
) -> bool:
    if expected_records and not all(
        any(matches_expected_flow(actual_record, expected_record) for actual_record in actual_records)
        for expected_record in expected_records
    ):
        return False

    return not any(
        matches_no_flow(record, expectation)
        for expectation in expected_no_flow
        for record in actual_records
    )


def main() -> None:
    test_case_path = resolve_test_case_path()

    def ascii_flow_with_strength(connection_map) -> str:
        lines: list[str] = []
        for item_id, item_grid in enumerate(connection_map):
            item_lines: list[str] = []
            for y, row in enumerate(item_grid):
                for x, edge in enumerate(row):
                    visible_flows = [
                        (dy, dx, flow, flow_rotation, strength)
                        for dy, dx, flow, flow_rotation, strength in sorted(sc.iter_edge_flows(edge))
                        if abs(float(flow)) > FLOW_EPSILON
                    ]
                    if not visible_flows:
                        continue
                    destinations = ", ".join(
                        f"({dy},{dx}) {sc.ROTATION_TO_ARROW.get(flow_rotation, '?')} {flow:g} [s={strength}]"
                        for dy, dx, flow, flow_rotation, strength in visible_flows
                    )
                    item_lines.append(f"  ({y},{x}) -> {destinations}")
            if item_lines:
                lines.append(f"item {item_id}:")
                lines.extend(item_lines)
        return "\n".join(lines) if lines else "(no flow)"
    def format_expected_output(expected_records: list[dict], expected_no_flow: list[dict]) -> str:
        lines: list[str] = []
        if expected_records:
            lines.append("expected_flow:")
            for record in expected_records:
                lines.append(
                    "  "
                    f"item {record['item_id']}: "
                    f"{tuple(record['from'])} -> {tuple(record['to'])} "
                    f"{sc.ROTATION_TO_ARROW.get(record['rotation'], '?')} "
                    f"{record['flow']:g} [s={record['strength']}]"
                )
        if expected_no_flow:
            lines.append("expected_no_flow:")
            for expectation in expected_no_flow:
                lines.append(f"  {expectation}")
        return "\n".join(lines) if lines else "(no expected output)"

    if not test_case_path:
        print("No test case path provided.")
        return
    test_cases = sc.load_test_cases(test_case_path)
    total_cases = len(test_cases)
    for index, test_case in enumerate(test_cases, start=1):
        passed, actual_records, expected_records = sc.run_test_case(test_case)
        actual_records = [
            record
            for record in actual_records
            if abs(float(record["flow"])) > FLOW_EPSILON
        ]

        expected_no_flow = test_case.get("expected_no_flow", [])
        passed = passes_mindustry_expectations(actual_records, expected_records, expected_no_flow)

        if passed:
            print(f"PASS {index}/{total_cases}")
            continue

        flow = sc.compute_actual_flow()
        print(f"FAIL {index}/{total_cases}")
        print("Footprint:")
        print(sc.ascii_footprint(sc.foot_print_map))
        print("Expected:")
        print(format_expected_output(expected_records, expected_no_flow))
        print("Flow:")
        print(ascii_flow_with_strength(flow))
        return

    print("PASS")


if __name__ == "__main__":
    main()
