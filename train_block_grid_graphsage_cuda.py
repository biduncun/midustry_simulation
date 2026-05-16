import argparse
import multiprocessing as mp
import os
import time
from collections import deque
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from torch.distributions import Categorical

from train_block_grid_baselines import (
    ACTION_TO_ROTATION,
    CONFIG_ACTION_COUNT,
    GRID_H,
    GRID_W,
    PLACEABLE_BLOCK_IDS,
    BlockGridGraphSAGEExtractor,
    BlockGridSchematicEnv,
    seed_everything,
)

ACTION_HEAD_SIZES = (
    GRID_W,
    GRID_H,
    len(PLACEABLE_BLOCK_IDS),
    CONFIG_ACTION_COUNT,
    len(ACTION_TO_ROTATION),
)


def resolve_device(device: str | None) -> torch.device:
    if device:
        return torch.device(device)
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def clone_state_dict_to_cpu(module: nn.Module) -> dict[str, torch.Tensor]:
    return {
        name: tensor.detach().cpu().clone()
        for name, tensor in module.state_dict().items()
    }


def move_optimizer_state_to_device(
    optimizer: torch.optim.Optimizer,
    device: torch.device,
) -> None:
    for state in optimizer.state.values():
        for key, value in state.items():
            if torch.is_tensor(value):
                state[key] = value.to(device)


def explained_variance(y_pred: np.ndarray, y_true: np.ndarray) -> float:
    assert y_pred.shape == y_true.shape
    variance = np.var(y_true)
    if variance <= 1e-12:
        return float("nan")
    return float(1.0 - np.var(y_true - y_pred) / variance)


class MultiDiscreteActorCritic(nn.Module):
    def __init__(
        self,
        observation_space,
        features_dim: int = 256,
        hidden_dim: int = 128,
        policy_dims: tuple[int, int] = (256, 128),
        value_dims: tuple[int, int] = (256, 128),
    ):
        super().__init__()
        self.backbone = BlockGridGraphSAGEExtractor(
            observation_space,
            features_dim=features_dim,
            hidden_dim=hidden_dim,
        )
        self.policy_mlp = self._build_mlp(features_dim, policy_dims)
        self.value_mlp = self._build_mlp(features_dim, value_dims)
        self.action_heads = nn.ModuleList(
            nn.Linear(policy_dims[-1], action_dim) for action_dim in ACTION_HEAD_SIZES
        )
        self.value_head = nn.Linear(value_dims[-1], 1)

    @staticmethod
    def _build_mlp(input_dim: int, hidden_dims: tuple[int, ...]) -> nn.Sequential:
        layers: list[nn.Module] = []
        current_dim = input_dim
        for hidden_dim in hidden_dims:
            layers.append(nn.Linear(current_dim, hidden_dim))
            layers.append(nn.GELU())
            current_dim = hidden_dim
        return nn.Sequential(*layers)

    def forward(self, obs: torch.Tensor) -> tuple[list[torch.Tensor], torch.Tensor]:
        features = self.backbone(obs)
        policy_features = self.policy_mlp(features)
        value_features = self.value_mlp(features)
        logits = [head(policy_features) for head in self.action_heads]
        value = self.value_head(value_features).squeeze(-1)
        return logits, value

    def act(
        self,
        obs: torch.Tensor,
        deterministic: bool = False,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        logits, value = self(obs)
        distributions = [Categorical(logits=head_logits) for head_logits in logits]
        if deterministic:
            actions = torch.stack(
                [torch.argmax(head_logits, dim=-1) for head_logits in logits],
                dim=-1,
            )
        else:
            actions = torch.stack(
                [distribution.sample() for distribution in distributions],
                dim=-1,
            )
        log_prob = torch.stack(
            [
                distribution.log_prob(actions[:, head_index])
                for head_index, distribution in enumerate(distributions)
            ],
            dim=0,
        ).sum(dim=0)
        entropy = torch.stack(
            [distribution.entropy() for distribution in distributions],
            dim=0,
        ).sum(dim=0)
        return actions, log_prob, entropy, value

    def evaluate_actions(
        self,
        obs: torch.Tensor,
        actions: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        logits, value = self(obs)
        distributions = [Categorical(logits=head_logits) for head_logits in logits]
        log_prob = torch.stack(
            [
                distribution.log_prob(actions[:, head_index])
                for head_index, distribution in enumerate(distributions)
            ],
            dim=0,
        ).sum(dim=0)
        entropy = torch.stack(
            [distribution.entropy() for distribution in distributions],
            dim=0,
        ).sum(dim=0)
        return log_prob, entropy, value


def build_policy(
    observation_space,
    *,
    features_dim: int,
    hidden_dim: int,
    device: torch.device,
) -> MultiDiscreteActorCritic:
    policy = MultiDiscreteActorCritic(
        observation_space,
        features_dim=features_dim,
        hidden_dim=hidden_dim,
    )
    return policy.to(device)


class SequentialEnvBatch:
    def __init__(
        self,
        *,
        num_envs: int,
        seed: int,
        shaping_reward_scale: float,
    ):
        self.num_envs = int(num_envs)
        self.envs: list[BlockGridSchematicEnv] = []
        initial_obs = []
        for env_index in range(self.num_envs):
            env = BlockGridSchematicEnv(
                seed=seed + env_index,
                shaping_reward_scale=shaping_reward_scale,
            )
            obs, _info = env.reset(seed=seed + env_index)
            self.envs.append(env)
            initial_obs.append(obs)
        self.initial_obs = np.stack(initial_obs, axis=0)

    def step(self, actions: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        next_obs = np.zeros_like(self.initial_obs)
        rewards = np.zeros(self.num_envs, dtype=np.float32)
        dones = np.zeros(self.num_envs, dtype=np.float32)
        for env_index, env in enumerate(self.envs):
            obs, reward, terminated, truncated, _info = env.step(
                actions[env_index].tolist()
            )
            done = bool(terminated or truncated)
            rewards[env_index] = float(reward)
            dones[env_index] = 1.0 if done else 0.0
            if done:
                obs, _reset_info = env.reset()
            next_obs[env_index] = obs
        self.initial_obs = next_obs
        return next_obs, rewards, dones

    def close(self) -> None:
        return None


def _worker_loop(
    conn,
    env_seeds: list[int],
    shaping_reward_scale: float,
    worker_torch_threads: int,
) -> None:
    if worker_torch_threads > 0:
        torch.set_num_threads(worker_torch_threads)
        try:
            torch.set_num_interop_threads(1)
        except RuntimeError:
            pass

    envs: list[BlockGridSchematicEnv] = []
    initial_obs = []
    for env_seed in env_seeds:
        env = BlockGridSchematicEnv(
            seed=env_seed,
            shaping_reward_scale=shaping_reward_scale,
        )
        obs, _info = env.reset(seed=env_seed)
        envs.append(env)
        initial_obs.append(obs)
    conn.send(np.stack(initial_obs, axis=0))

    while True:
        command, payload = conn.recv()
        if command == "step":
            actions = payload
            next_obs = []
            rewards = np.zeros(len(envs), dtype=np.float32)
            dones = np.zeros(len(envs), dtype=np.float32)
            for env_index, env in enumerate(envs):
                obs, reward, terminated, truncated, _info = env.step(
                    actions[env_index].tolist()
                )
                done = bool(terminated or truncated)
                rewards[env_index] = float(reward)
                dones[env_index] = 1.0 if done else 0.0
                if done:
                    obs, _reset_info = env.reset()
                next_obs.append(obs)
            conn.send((np.stack(next_obs, axis=0), rewards, dones))
            continue
        if command == "close":
            conn.close()
            break
        raise ValueError(f"Unsupported worker command: {command}")


class ParallelEnvBatch:
    def __init__(
        self,
        *,
        num_envs: int,
        seed: int,
        shaping_reward_scale: float,
        env_workers: int,
        worker_torch_threads: int,
    ):
        self.num_envs = int(num_envs)
        self.ctx = mp.get_context("spawn")
        worker_count = min(self.num_envs, max(1, int(env_workers)))
        self.splits = [
            split
            for split in np.array_split(np.arange(self.num_envs), worker_count)
            if len(split) > 0
        ]
        self.parents = []
        self.processes = []

        for split in self.splits:
            parent_conn, child_conn = self.ctx.Pipe()
            env_seeds = [seed + int(env_index) for env_index in split]
            process = self.ctx.Process(
                target=_worker_loop,
                args=(
                    child_conn,
                    env_seeds,
                    shaping_reward_scale,
                    worker_torch_threads,
                ),
                daemon=True,
            )
            process.start()
            child_conn.close()
            self.parents.append(parent_conn)
            self.processes.append(process)

        initial_obs_chunks = [parent.recv() for parent in self.parents]
        self.initial_obs = np.concatenate(initial_obs_chunks, axis=0)

    def step(self, actions: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        for parent, split in zip(self.parents, self.splits, strict=True):
            parent.send(("step", actions[split]))

        obs_chunks = []
        reward_chunks = []
        done_chunks = []
        for parent in self.parents:
            obs_chunk, reward_chunk, done_chunk = parent.recv()
            obs_chunks.append(obs_chunk)
            reward_chunks.append(reward_chunk)
            done_chunks.append(done_chunk)

        next_obs = np.concatenate(obs_chunks, axis=0)
        rewards = np.concatenate(reward_chunks, axis=0)
        dones = np.concatenate(done_chunks, axis=0)
        self.initial_obs = next_obs
        return next_obs, rewards, dones

    def close(self) -> None:
        for parent in self.parents:
            try:
                parent.send(("close", None))
            except (BrokenPipeError, EOFError):
                pass
        for parent in self.parents:
            try:
                parent.close()
            except OSError:
                pass
        for process in self.processes:
            process.join(timeout=1.0)
            if process.is_alive():
                process.terminate()
                process.join(timeout=1.0)


def resolve_env_workers(requested_env_workers: int, num_envs: int) -> int:
    if requested_env_workers == 0:
        return 0
    if requested_env_workers > 0:
        return min(num_envs, requested_env_workers)
    cpu_count = os.cpu_count() or 1

    print("number of cpu: ", cpu_count)
    return min(num_envs, max(1, cpu_count - 1))


def configure_torch_runtime(
    *,
    device: torch.device,
    torch_num_threads: int,
    torch_interop_threads: int,
) -> None:
    if torch_num_threads > 0:
        torch.set_num_threads(torch_num_threads)
    if torch_interop_threads > 0:
        try:
            torch.set_num_interop_threads(torch_interop_threads)
        except RuntimeError:
            pass
    if device.type == "cuda":
        torch.backends.cudnn.benchmark = True
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
        torch.set_float32_matmul_precision("high")


def make_env_batch(
    *,
    num_envs: int,
    seed: int,
    shaping_reward_scale: float,
    env_workers: int,
    worker_torch_threads: int,
) -> tuple[SequentialEnvBatch | ParallelEnvBatch, np.ndarray]:
    if env_workers <= 0:
        batch = SequentialEnvBatch(
            num_envs=num_envs,
            seed=seed,
            shaping_reward_scale=shaping_reward_scale,
        )
    else:
        batch = ParallelEnvBatch(
            num_envs=num_envs,
            seed=seed,
            shaping_reward_scale=shaping_reward_scale,
            env_workers=env_workers,
            worker_torch_threads=worker_torch_threads,
        )
    return batch, batch.initial_obs.copy()


def collect_rollout(
    env_batch: SequentialEnvBatch | ParallelEnvBatch,
    policy: MultiDiscreteActorCritic,
    current_obs: np.ndarray,
    *,
    device: torch.device,
    rollout_steps: int,
    gamma: float,
    gae_lambda: float,
    running_episode_returns: np.ndarray,
    running_episode_lengths: np.ndarray,
    episode_returns_window: deque[float],
    episode_lengths_window: deque[int],
) -> tuple[dict[str, np.ndarray], np.ndarray]:
    num_envs = env_batch.num_envs
    obs_shape = current_obs.shape[1:]
    obs_buffer = np.zeros((rollout_steps, num_envs, *obs_shape), dtype=np.float32)
    action_buffer = np.zeros(
        (rollout_steps, num_envs, len(ACTION_HEAD_SIZES)), dtype=np.int64
    )
    log_prob_buffer = np.zeros((rollout_steps, num_envs), dtype=np.float32)
    reward_buffer = np.zeros((rollout_steps, num_envs), dtype=np.float32)
    done_buffer = np.zeros((rollout_steps, num_envs), dtype=np.float32)
    value_buffer = np.zeros((rollout_steps, num_envs), dtype=np.float32)

    for step_index in range(rollout_steps):
        obs_buffer[step_index] = current_obs
        obs_tensor = torch.as_tensor(current_obs, dtype=torch.float32, device=device)
        with torch.inference_mode():
            actions, log_prob, _entropy, value = policy.act(
                obs_tensor, deterministic=False
            )

        actions_np = actions.detach().cpu().numpy()
        action_buffer[step_index] = actions_np
        log_prob_buffer[step_index] = log_prob.detach().cpu().numpy()
        value_buffer[step_index] = value.detach().cpu().numpy()

        next_obs, rewards, dones = env_batch.step(actions_np)
        reward_buffer[step_index] = rewards
        done_buffer[step_index] = dones
        for env_index in range(num_envs):
            reward = float(rewards[env_index])
            done = bool(dones[env_index])
            running_episode_returns[env_index] += float(reward)
            running_episode_lengths[env_index] += 1

            if done:
                episode_returns_window.append(float(running_episode_returns[env_index]))
                episode_lengths_window.append(int(running_episode_lengths[env_index]))
                running_episode_returns[env_index] = 0.0
                running_episode_lengths[env_index] = 0

        current_obs = next_obs

    with torch.inference_mode():
        next_value = (
            policy(torch.as_tensor(current_obs, dtype=torch.float32, device=device))[1]
            .detach()
            .cpu()
            .numpy()
        )

    advantage_buffer = np.zeros_like(reward_buffer)
    return_buffer = np.zeros_like(reward_buffer)
    next_advantage = np.zeros(num_envs, dtype=np.float32)

    for step_index in reversed(range(rollout_steps)):
        if step_index == rollout_steps - 1:
            next_values = next_value
        else:
            next_values = value_buffer[step_index + 1]

        next_non_terminal = 1.0 - done_buffer[step_index]
        delta = (
            reward_buffer[step_index]
            + (gamma * next_values * next_non_terminal)
            - value_buffer[step_index]
        )
        next_advantage = delta + (
            gamma * gae_lambda * next_non_terminal * next_advantage
        )
        advantage_buffer[step_index] = next_advantage
        return_buffer[step_index] = (
            advantage_buffer[step_index] + value_buffer[step_index]
        )

    rollout = {
        "obs": obs_buffer,
        "actions": action_buffer,
        "log_prob": log_prob_buffer,
        "rewards": reward_buffer,
        "dones": done_buffer,
        "values": value_buffer,
        "advantages": advantage_buffer,
        "returns": return_buffer,
    }
    return rollout, current_obs


def ppo_update(
    policy: MultiDiscreteActorCritic,
    optimizer: torch.optim.Optimizer,
    rollout: dict[str, np.ndarray],
    *,
    device: torch.device,
    ppo_epochs: int,
    minibatch_size: int,
    clip_range: float,
    ent_coef: float,
    vf_coef: float,
    max_grad_norm: float,
    target_kl: float | None,
) -> dict[str, float]:
    obs_tensor = torch.as_tensor(
        rollout["obs"].reshape(-1, *rollout["obs"].shape[2:]),
        dtype=torch.float32,
        device=device,
    )
    action_tensor = torch.as_tensor(
        rollout["actions"].reshape(-1, rollout["actions"].shape[-1]),
        dtype=torch.long,
        device=device,
    )
    old_log_prob_tensor = torch.as_tensor(
        rollout["log_prob"].reshape(-1),
        dtype=torch.float32,
        device=device,
    )
    value_tensor = torch.as_tensor(
        rollout["values"].reshape(-1),
        dtype=torch.float32,
        device=device,
    )
    return_tensor = torch.as_tensor(
        rollout["returns"].reshape(-1),
        dtype=torch.float32,
        device=device,
    )
    advantage_tensor = torch.as_tensor(
        rollout["advantages"].reshape(-1),
        dtype=torch.float32,
        device=device,
    )
    advantage_tensor = (advantage_tensor - advantage_tensor.mean()) / (
        advantage_tensor.std(unbiased=False) + 1e-8
    )

    batch_size = obs_tensor.shape[0]
    minibatch_size = min(batch_size, max(1, int(minibatch_size)))
    stats = {
        "approx_kl": [],
        "clip_fraction": [],
        "entropy_loss": [],
        "policy_gradient_loss": [],
        "value_loss": [],
        "loss": [],
    }

    for _epoch_index in range(ppo_epochs):
        permutation = torch.randperm(batch_size, device=device)
        for batch_start in range(0, batch_size, minibatch_size):
            batch_indices = permutation[batch_start : batch_start + minibatch_size]

            batch_obs = obs_tensor[batch_indices]
            batch_actions = action_tensor[batch_indices]
            batch_old_log_prob = old_log_prob_tensor[batch_indices]
            batch_returns = return_tensor[batch_indices]
            batch_advantages = advantage_tensor[batch_indices]
            batch_old_values = value_tensor[batch_indices]

            new_log_prob, entropy, new_value = policy.evaluate_actions(
                batch_obs, batch_actions
            )
            log_ratio = new_log_prob - batch_old_log_prob
            ratio = torch.exp(log_ratio)
            unclipped = ratio * batch_advantages
            clipped = (
                torch.clamp(ratio, 1.0 - clip_range, 1.0 + clip_range)
                * batch_advantages
            )
            policy_loss = -torch.min(unclipped, clipped).mean()

            value_prediction_clipped = batch_old_values + torch.clamp(
                new_value - batch_old_values,
                -clip_range,
                clip_range,
            )
            unclipped_value_loss = (new_value - batch_returns) ** 2
            clipped_value_loss = (value_prediction_clipped - batch_returns) ** 2
            value_loss = (
                0.5 * torch.max(unclipped_value_loss, clipped_value_loss).mean()
            )
            entropy_loss = -entropy.mean()
            loss = policy_loss + (vf_coef * value_loss) + (ent_coef * entropy_loss)

            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(policy.parameters(), max_norm=max_grad_norm)
            optimizer.step()

            with torch.no_grad():
                approx_kl = (((ratio - 1.0) - log_ratio).mean()).abs()
                clip_fraction = ((ratio - 1.0).abs() > clip_range).float().mean()

            stats["approx_kl"].append(float(approx_kl.item()))
            stats["clip_fraction"].append(float(clip_fraction.item()))
            stats["entropy_loss"].append(float(entropy_loss.item()))
            stats["policy_gradient_loss"].append(float(policy_loss.item()))
            stats["value_loss"].append(float(value_loss.item()))
            stats["loss"].append(float(loss.item()))

        if target_kl is not None and stats["approx_kl"]:
            if float(np.mean(stats["approx_kl"])) > (1.5 * target_kl):
                break

    return {name: float(np.mean(values)) for name, values in stats.items()}


def evaluate_policy(
    policy: MultiDiscreteActorCritic,
    *,
    episodes: int,
    seed: int,
    device: torch.device,
    shaping_reward_scale: float,
) -> tuple[float, float]:
    rewards = []
    policy.eval()
    for episode_index in range(episodes):
        env = BlockGridSchematicEnv(
            seed=seed + episode_index,
            shaping_reward_scale=shaping_reward_scale,
        )
        obs, _info = env.reset(seed=seed + episode_index)
        done = False
        episode_reward = 0.0
        while not done:
            obs_tensor = torch.as_tensor(
                obs, dtype=torch.float32, device=device
            ).unsqueeze(0)
            with torch.inference_mode():
                actions, _log_prob, _entropy, _value = policy.act(
                    obs_tensor, deterministic=True
                )
            obs, reward, terminated, truncated, _info = env.step(
                actions.squeeze(0).detach().cpu().numpy().tolist()
            )
            done = bool(terminated or truncated)
            episode_reward += float(reward)
        rewards.append(episode_reward)
    policy.train()
    return float(np.mean(rewards)), float(np.std(rewards))


def save_checkpoint(
    path: Path,
    policy: MultiDiscreteActorCritic,
    optimizer: torch.optim.Optimizer,
    *,
    total_timesteps: int,
    features_dim: int,
    hidden_dim: int,
) -> None:
    checkpoint = {
        "model_state": clone_state_dict_to_cpu(policy),
        "optimizer_state": optimizer.state_dict(),
        "total_timesteps": int(total_timesteps),
        "features_dim": int(features_dim),
        "hidden_dim": int(hidden_dim),
        "observation_shape": (GRID_H, GRID_W),
        "action_head_sizes": ACTION_HEAD_SIZES,
    }
    torch.save(checkpoint, path)


def load_checkpoint(path: Path) -> dict:
    return torch.load(path, map_location="cpu", weights_only=False)


def resolve_resume_checkpoint_path(
    *,
    checkpoint_path: Path,
    load_model: str,
    continue_training: bool,
) -> Path | None:
    if load_model:
        return Path(load_model).expanduser().resolve()
    if continue_training:
        return checkpoint_path if checkpoint_path.is_file() else None
    return None


def parse_args():
    parser = argparse.ArgumentParser(
        description="Train the single-player block-grid GraphSAGE policy with a custom CUDA-capable PPO loop."
    )
    parser.add_argument("--timesteps", type=int, default=5_000_000)
    parser.add_argument("--num-envs", type=int, default=64)
    parser.add_argument("--rollout-steps", type=int, default=144)
    parser.add_argument("--ppo-epochs", type=int, default=4)
    parser.add_argument("--minibatch-size", type=int, default=9216)
    parser.add_argument("--learning-rate", type=float, default=1.5e-4)
    parser.add_argument("--gamma", type=float, default=0.995)
    parser.add_argument("--gae-lambda", type=float, default=0.95)
    parser.add_argument("--clip-range", type=float, default=0.15)
    parser.add_argument("--ent-coef", type=float, default=0.003)
    parser.add_argument("--vf-coef", type=float, default=0.7)
    parser.add_argument("--max-grad-norm", type=float, default=0.5)
    parser.add_argument("--target-kl", type=float, default=0.02)
    parser.add_argument("--features-dim", type=int, default=256)
    parser.add_argument("--hidden-dim", type=int, default=128)
    parser.add_argument("--eval-episodes", type=int, default=16)
    parser.add_argument("--eval-interval", type=int, default=46_080)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--device", default=None)
    parser.add_argument("--save-dir", default=".")
    parser.add_argument("--load-model", default="")
    parser.add_argument(
        "--continue-training",
        action="store_true",
        help="Resume from the checkpoint in --save-dir when available.",
    )
    parser.add_argument("--shaping-reward-scale", type=float, default=1.0)
    parser.add_argument("--eval-shaping-reward-scale", type=float, default=1.0)
    parser.add_argument(
        "--env-workers",
        type=int,
        default=-1,
        help="Number of subprocess env workers. Use 0 for sequential stepping, -1 for auto.",
    )
    parser.add_argument("--torch-num-threads", type=int, default=0)
    parser.add_argument("--torch-interop-threads", type=int, default=0)
    parser.add_argument("--worker-torch-threads", type=int, default=1)
    return parser.parse_args()


def main():
    args = parse_args()
    seed_everything(args.seed)
    device = resolve_device(args.device)
    args.env_workers = resolve_env_workers(args.env_workers, args.num_envs)
    if device.type == "cuda" and args.env_workers > 0:
        if args.torch_num_threads <= 0:
            args.torch_num_threads = 1
        if args.torch_interop_threads <= 0:
            args.torch_interop_threads = 1
    configure_torch_runtime(
        device=device,
        torch_num_threads=args.torch_num_threads,
        torch_interop_threads=args.torch_interop_threads,
    )

    save_dir = Path(args.save_dir).resolve()
    save_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = save_dir / "ppo_block_grid_graphsage_cuda.pt"

    bootstrap_env = BlockGridSchematicEnv(
        seed=args.seed, shaping_reward_scale=args.shaping_reward_scale
    )
    observation_space = bootstrap_env.observation_space

    loaded_checkpoint = None
    resume_checkpoint_path = resolve_resume_checkpoint_path(
        checkpoint_path=checkpoint_path,
        load_model=args.load_model,
        continue_training=args.continue_training,
    )
    if resume_checkpoint_path is not None:
        if not resume_checkpoint_path.is_file():
            raise FileNotFoundError(f"Checkpoint not found: {resume_checkpoint_path}")
        loaded_checkpoint = load_checkpoint(resume_checkpoint_path)
        args.features_dim = int(
            loaded_checkpoint.get("features_dim", args.features_dim)
        )
        args.hidden_dim = int(loaded_checkpoint.get("hidden_dim", args.hidden_dim))

    policy = build_policy(
        observation_space,
        features_dim=args.features_dim,
        hidden_dim=args.hidden_dim,
        device=device,
    )
    optimizer = torch.optim.Adam(policy.parameters(), lr=args.learning_rate, eps=1e-5)
    total_timesteps = 0

    if loaded_checkpoint is not None:
        policy.load_state_dict(loaded_checkpoint["model_state"])
        optimizer.load_state_dict(loaded_checkpoint["optimizer_state"])
        move_optimizer_state_to_device(optimizer, device)
        total_timesteps = int(loaded_checkpoint.get("total_timesteps", 0))
        print(
            f"Resumed checkpoint={resume_checkpoint_path} "
            f"total_timesteps={total_timesteps}"
        )

    env_batch, current_obs = make_env_batch(
        num_envs=args.num_envs,
        seed=args.seed,
        shaping_reward_scale=args.shaping_reward_scale,
        env_workers=args.env_workers,
        worker_torch_threads=args.worker_torch_threads,
    )
    rollout_batch_size = args.num_envs * args.rollout_steps
    running_episode_returns = np.zeros(args.num_envs, dtype=np.float32)
    running_episode_lengths = np.zeros(args.num_envs, dtype=np.int32)
    episode_returns_window: deque[float] = deque(maxlen=100)
    episode_lengths_window: deque[int] = deque(maxlen=100)
    run_start = time.perf_counter()
    run_start_timesteps = total_timesteps
    update_index = 0
    last_eval_timesteps = total_timesteps

    try:
        while total_timesteps < args.timesteps:
            update_index += 1
            rollout, current_obs = collect_rollout(
                env_batch,
                policy,
                current_obs,
                device=device,
                rollout_steps=args.rollout_steps,
                gamma=args.gamma,
                gae_lambda=args.gae_lambda,
                running_episode_returns=running_episode_returns,
                running_episode_lengths=running_episode_lengths,
                episode_returns_window=episode_returns_window,
                episode_lengths_window=episode_lengths_window,
            )
            stats = ppo_update(
                policy,
                optimizer,
                rollout,
                device=device,
                ppo_epochs=args.ppo_epochs,
                minibatch_size=args.minibatch_size,
                clip_range=args.clip_range,
                ent_coef=args.ent_coef,
                vf_coef=args.vf_coef,
                max_grad_norm=args.max_grad_norm,
                target_kl=args.target_kl,
            )
            total_timesteps += rollout_batch_size
            elapsed = max(1e-6, time.perf_counter() - run_start)
            run_timesteps = total_timesteps - run_start_timesteps
            value_prediction = rollout["values"].reshape(-1)
            target_returns = rollout["returns"].reshape(-1)
            rollout_reward_mean = float(np.mean(rollout["rewards"]))
            ep_len_mean = (
                float(np.mean(episode_lengths_window))
                if episode_lengths_window
                else float("nan")
            )
            ep_rew_mean = (
                float(np.mean(episode_returns_window))
                if episode_returns_window
                else float("nan")
            )
            print(
                f"update={update_index} "
                f"fps={int(run_timesteps / elapsed)} "
                f"env_workers={args.env_workers} "
                f"total_timesteps={total_timesteps} "
                f"rollout_ep_len_mean={ep_len_mean:.2f} "
                f"rollout_ep_rew_mean={ep_rew_mean:.4f} "
                f"step_reward_mean={rollout_reward_mean:.4f} "
                f"approx_kl={stats['approx_kl']:.6f} "
                f"clip_fraction={stats['clip_fraction']:.4f} "
                f"entropy_loss={stats['entropy_loss']:.4f} "
                f"explained_variance={explained_variance(value_prediction, target_returns):.4f} "
                f"policy_gradient_loss={stats['policy_gradient_loss']:.4f} "
                f"value_loss={stats['value_loss']:.4f}"
            )

            should_eval = (total_timesteps - last_eval_timesteps) >= args.eval_interval
            if should_eval or total_timesteps >= args.timesteps:
                save_checkpoint(
                    checkpoint_path,
                    policy,
                    optimizer,
                    total_timesteps=total_timesteps,
                    features_dim=args.features_dim,
                    hidden_dim=args.hidden_dim,
                )
                mean_reward, std_reward = evaluate_policy(
                    policy,
                    episodes=args.eval_episodes,
                    seed=args.seed + 1_000_000 + update_index,
                    device=device,
                    shaping_reward_scale=args.eval_shaping_reward_scale,
                )
                print(
                    f"eval total_timesteps={total_timesteps} "
                    f"mean_reward={mean_reward:.6f} "
                    f"std_reward={std_reward:.6f} "
                    f"saved={checkpoint_path}"
                )
                last_eval_timesteps = total_timesteps
    finally:
        env_batch.close()


if __name__ == "__main__":
    main()
