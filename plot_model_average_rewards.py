import argparse
import json
import os
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")

import matplotlib.pyplot as plt
import numpy as np
import torch

from train_block_grid_baselines import BlockGridSchematicEnv, seed_everything
from train_block_grid_graphsage_cuda import (
    build_policy,
    load_checkpoint,
    make_env_batch,
    resolve_device,
    resolve_env_workers,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run sampled rollouts for multiple checkpoints and plot average reward."
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=[
            "model_6x6_25M.pt",
            "model_6x6_150M.pt",
            "model_6x6_250M.pt",
        ],
        help="Checkpoint paths to evaluate.",
    )
    parser.add_argument("--episodes", type=int, default=100)
    parser.add_argument("--num-envs", type=int, default=32)
    parser.add_argument(
        "--env-workers",
        type=int,
        default=-1,
        help="0 for sequential stepping, -1 for auto worker count, or a positive worker count.",
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--device", default=None)
    parser.add_argument("--shaping-reward-scale", type=float, default=1.0)
    parser.add_argument(
        "--plot-path",
        default="model_average_rewards.png",
        help="Where to save the reward plot.",
    )
    parser.add_argument(
        "--results-path",
        default="model_average_rewards.json",
        help="Where to save the raw reward summary JSON.",
    )
    return parser.parse_args()


def evaluate_checkpoint(
    checkpoint_path: Path,
    *,
    episodes: int,
    num_envs: int,
    env_workers: int,
    seed: int,
    device: torch.device,
    shaping_reward_scale: float,
) -> dict:
    checkpoint = load_checkpoint(checkpoint_path)
    seed_everything(seed)

    bootstrap_env = BlockGridSchematicEnv(seed=seed, shaping_reward_scale=shaping_reward_scale)
    policy = build_policy(
        bootstrap_env.observation_space,
        features_dim=int(checkpoint["features_dim"]),
        hidden_dim=int(checkpoint["hidden_dim"]),
        device=device,
    )
    policy.load_state_dict(checkpoint["model_state"])
    policy.eval()

    worker_count = resolve_env_workers(env_workers, min(num_envs, episodes))
    env_batch, obs = make_env_batch(
        num_envs=min(num_envs, episodes),
        seed=seed,
        shaping_reward_scale=shaping_reward_scale,
        env_workers=worker_count,
        worker_torch_threads=1,
    )

    rewards: list[float] = []
    running_returns = np.zeros(env_batch.num_envs, dtype=np.float64)
    try:
        while len(rewards) < episodes:
            obs_tensor = torch.as_tensor(obs, dtype=torch.float32, device=device)
            with torch.inference_mode():
                actions, _log_prob, _entropy, _value = policy.act(obs_tensor, deterministic=False)
            actions_np = actions.detach().cpu().numpy()
            next_obs, step_rewards, dones = env_batch.step(actions_np)
            running_returns += step_rewards.astype(np.float64)

            for env_index, done in enumerate(dones):
                if done:
                    rewards.append(float(running_returns[env_index]))
                    running_returns[env_index] = 0.0
                    if len(rewards) >= episodes:
                        break

            obs = next_obs
    finally:
        env_batch.close()

    rewards = rewards[:episodes]

    rewards_array = np.asarray(rewards, dtype=np.float64)
    return {
        "model": checkpoint_path.name,
        "checkpoint_path": str(checkpoint_path),
        "episodes": int(episodes),
        "total_timesteps": int(checkpoint.get("total_timesteps", 0)),
        "mean_reward": float(rewards_array.mean()),
        "std_reward": float(rewards_array.std(ddof=0)),
        "min_reward": float(rewards_array.min()),
        "max_reward": float(rewards_array.max()),
        "rewards": rewards,
    }


def save_plot(results: list[dict], plot_path: Path) -> None:
    labels = [result["model"].replace(".pt", "") for result in results]
    means = [result["mean_reward"] for result in results]
    stds = [result["std_reward"] for result in results]

    fig, ax = plt.subplots(figsize=(9, 5))
    x = np.arange(len(labels))
    bars = ax.bar(
        x,
        means,
        yerr=stds,
        capsize=8,
        color=["#4C78A8", "#F58518", "#54A24B"],
        edgecolor="black",
        linewidth=1.0,
    )
    ax.set_xticks(x, labels)
    ax.set_ylabel("Average Reward")
    ax.set_title("Sampled Reward Over 100 Simulations")
    ax.axhline(0.0, color="black", linewidth=0.8)

    for bar, mean in zip(bars, means):
        ax.text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height(),
            f"{mean:.3f}",
            ha="center",
            va="bottom",
        )

    fig.tight_layout()
    fig.savefig(plot_path, dpi=200)
    plt.close(fig)


def main() -> None:
    args = parse_args()
    device = resolve_device(args.device)
    model_paths = [Path(model).expanduser().resolve() for model in args.models]
    results = []

    for model_path in model_paths:
        result = evaluate_checkpoint(
            model_path,
            episodes=args.episodes,
            num_envs=args.num_envs,
            env_workers=args.env_workers,
            seed=args.seed,
            device=device,
            shaping_reward_scale=args.shaping_reward_scale,
        )
        results.append(result)
        print(
            f"{result['model']}: "
            f"mean_reward={result['mean_reward']:.6f} "
            f"std_reward={result['std_reward']:.6f} "
            f"min_reward={result['min_reward']:.6f} "
            f"max_reward={result['max_reward']:.6f}"
        )

    plot_path = Path(args.plot_path).expanduser().resolve()
    results_path = Path(args.results_path).expanduser().resolve()
    save_plot(results, plot_path)
    with results_path.open("w", encoding="utf-8") as output_file:
        json.dump({"results": results}, output_file, indent=2)
        output_file.write("\n")

    print(f"Saved plot: {plot_path}")
    print(f"Saved results: {results_path}")


if __name__ == "__main__":
    main()
