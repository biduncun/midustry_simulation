import argparse
import json
import time
from pathlib import Path

import torch

import simulation_core as sc
from train_block_grid_baselines import (
    ACTION_TO_ROTATION,
    PLACEABLE_BLOCK_IDS,
    BlockGridSchematicEnv,
    SOURCE_ITEM_ID,
    seed_everything,
)
from train_block_grid_graphsage_cuda import build_policy, load_checkpoint, resolve_device

BLOCK_LABELS = {
    sc.BLOCK_ID_graph_press: "graph_press",
    sc.BLOCK_ID_conveyor: "conveyor",
    sc.BLOCK_ID_titanium_conveyor: "titanium_conveyor",
    sc.BLOCK_ID_armored_conveyor: "armored_conveyor",
    sc.BLOCK_ID_junction: "junction",
    sc.BLOCK_ID_bridge_conveyor: "bridge_conveyor",
    sc.BLOCK_ID_sorter: "sorter",
    sc.BLOCK_ID_inverted_sorter: "inverted_sorter",
    sc.BLOCK_ID_overflow_gate: "overflow_gate",
    sc.BLOCK_ID_underflow_gate: "underflow_gate",
}

ROTATION_LABELS = {
    sc.ROTATION_UP: "up",
    sc.ROTATION_DOWN: "down",
    sc.ROTATION_LEFT: "left",
    sc.ROTATION_RIGHT: "right",
}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Run sampled or deterministic inference for the single-player GraphSAGE CUDA checkpoint."
    )
    parser.add_argument("--checkpoint-path", default="")
    parser.add_argument("--read-dir", default=".")
    parser.add_argument("--num-maps", type=int, default=1)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--device", default=None)
    parser.add_argument("--slow", type=int, default=0)
    parser.add_argument(
        "--print-mode",
        choices=("final", "steps", "both"),
        default="steps",
        help="Print only the final board, every step, or both.",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=0,
        help="Override the maximum number of env steps to run. Default 0 means use the env maximum.",
    )
    parser.add_argument(
        "--deterministic",
        action="store_true",
        help="Use greedy argmax actions instead of sampling from the policy.",
    )
    parser.add_argument(
        "--write-test-json",
        action="store_true",
        help="Write the final schematic(s) to TEST_NN_OUTPUT.json-compatible test-case format.",
    )
    parser.add_argument(
        "--output-path",
        default="TEST_NN_OUTPUT.json",
        help="Path for the exported test-case JSON when --write-test-json is set.",
    )
    return parser.parse_args()


def resolve_checkpoint_path(checkpoint_path: str, read_dir: str) -> Path:
    if checkpoint_path:
        path = Path(checkpoint_path).expanduser().resolve()
    else:
        path = Path(read_dir).expanduser().resolve() / "ppo_block_grid_graphsage_cuda.pt"
    if not path.is_file():
        raise FileNotFoundError(f"Checkpoint not found: {path}")
    return path


def format_action(action: list[int]) -> str:
    x_action, y_action, block_action, config_action, rotation_action = [int(value) for value in action]
    block_id = PLACEABLE_BLOCK_IDS[block_action]
    rotation = ACTION_TO_ROTATION[rotation_action]
    block_label = BLOCK_LABELS.get(block_id, f"block_{block_id}")
    rotation_label = ROTATION_LABELS.get(rotation, str(rotation))
    return (
        f"x={x_action} y={y_action} "
        f"block={block_label} config={config_action} rotation={rotation_label}"
    )


def print_board(env: BlockGridSchematicEnv) -> None:
    print(env.render())


def build_test_case_from_env(env: BlockGridSchematicEnv) -> dict:
    placements = [
        {
            "y": int(env.source[0]),
            "x": int(env.source[1]),
            "block_id": int(sc.BLOCK_ID_item_source),
            "rotation": int(sc.ROTATION_DOWN),
            "config": int(SOURCE_ITEM_ID),
        },
        {
            "y": int(env.sink[0]),
            "x": int(env.sink[1]),
            "block_id": int(sc.BLOCK_ID_item_void),
            "rotation": int(sc.ROTATION_DOWN),
            "config": 0,
        },
    ]
    for (y, x), (block_id, rotation, config) in sorted(env.placements.items()):
        placements.append(
            {
                "y": int(y),
                "x": int(x),
                "block_id": int(block_id),
                "rotation": int(rotation),
                "config": int(config),
            }
        )
    return {"placements": placements}


def write_test_cases(path: Path, test_cases: list[dict]) -> None:
    payload: dict | list[dict]
    if len(test_cases) == 1:
        payload = test_cases[0]
    else:
        payload = {"test_cases": test_cases}
    with path.open("w", encoding="utf-8") as output_file:
        json.dump(payload, output_file, indent=2)
        output_file.write("\n")


def run_episode(
    *,
    policy,
    device: torch.device,
    env_seed: int,
    deterministic: bool,
    print_mode: str,
    slow: int,
    max_steps: int,
    map_index: int,
    num_maps: int,
) -> dict:
    env = BlockGridSchematicEnv(seed=env_seed, shaping_reward_scale=1.0)
    obs, _info = env.reset(seed=env_seed)
    done = False
    total_reward = 0.0
    step_count = 0
    step_budget = env.max_steps if max_steps <= 0 else min(max_steps, env.max_steps)
    last_info = {}

    print(
        f"Map {map_index}/{num_maps} mode={'deterministic' if deterministic else 'sampled'} "
        f"source={env.source} sink={env.sink} step_budget={step_budget}"
    )

    while not done and step_count < step_budget:
        obs_tensor = torch.as_tensor(obs, dtype=torch.float32, device=device).unsqueeze(0)
        with torch.inference_mode():
            actions, log_prob, _entropy, value = policy.act(obs_tensor, deterministic=deterministic)

        action = actions.squeeze(0).detach().cpu().numpy().tolist()
        obs, reward, terminated, truncated, info = env.step(action)
        done = bool(terminated or truncated)
        total_reward += float(reward)
        step_count += 1
        last_info = info

        if print_mode in ("steps", "both") or slow == 1:
            print(
                f"Step {step_count}/{step_budget} "
                f"action=({format_action(action)}) "
                f"reward={float(reward):.6f} "
                f"log_prob={float(log_prob.item()):.6f} "
                f"value={float(value.item()):.6f} "
                f"valid={bool(info.get('valid_placement', False))} "
                f"placed_blocks={int(info.get('placed_blocks', 0))}"
            )
            print_board(env)
            if slow == 1:
                time.sleep(0.5)

    if print_mode in ("final", "both"):
        print(
            f"Final total_reward={total_reward:.6f} "
            f"steps_played={step_count}/{step_budget} "
            f"valid_last={bool(last_info.get('valid_placement', False))} "
            f"placed_blocks={int(last_info.get('placed_blocks', 0))} "
            f"graphite_to_sink={float(last_info.get('graphite_to_sink', 0.0)):.6f} "
            f"graph_press_count={int(last_info.get('graph_press_count', 0))} "
            f"terminal_reward={float(last_info.get('terminal_reward', 0.0)):.6f}"
        )
        print_board(env)

    print()
    return build_test_case_from_env(env)


def main() -> None:
    args = parse_args()
    seed_everything(args.seed)
    checkpoint_path = resolve_checkpoint_path(args.checkpoint_path, args.read_dir)
    checkpoint = load_checkpoint(checkpoint_path)
    device = resolve_device(args.device)

    bootstrap_env = BlockGridSchematicEnv(seed=args.seed, shaping_reward_scale=1.0)
    expected_shape = bootstrap_env.observation_space.shape[:2]
    checkpoint_shape = tuple(checkpoint.get("observation_shape", ()))
    if checkpoint_shape and tuple(checkpoint_shape) != expected_shape:
        raise ValueError(
            f"Checkpoint observation shape {checkpoint_shape} does not match env shape {expected_shape}."
        )

    policy = build_policy(
        bootstrap_env.observation_space,
        features_dim=int(checkpoint["features_dim"]),
        hidden_dim=int(checkpoint["hidden_dim"]),
        device=device,
    )
    policy.load_state_dict(checkpoint["model_state"])
    policy.eval()

    print(f"Loaded checkpoint: {checkpoint_path}")
    print(f"Checkpoint timesteps: {int(checkpoint.get('total_timesteps', 0))}")
    print()

    exported_test_cases: list[dict] = []
    for map_index in range(1, args.num_maps + 1):
        env_seed = args.seed + map_index - 1
        exported_test_cases.append(
            run_episode(
                policy=policy,
                device=device,
                env_seed=env_seed,
                deterministic=args.deterministic,
                print_mode=args.print_mode,
                slow=args.slow,
                max_steps=args.max_steps,
                map_index=map_index,
                num_maps=args.num_maps,
            )
        )

    if args.write_test_json:
        output_path = Path(args.output_path).expanduser().resolve()
        write_test_cases(output_path, exported_test_cases)
        print(f"Wrote test-case JSON: {output_path}")


if __name__ == "__main__":
    main()
