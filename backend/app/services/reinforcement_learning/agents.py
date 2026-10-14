"""Stable-Baselines3 training wrappers (PPO for continuous allocation, DQN for discrete templates)."""

from __future__ import annotations

import logging
import platform
import time
from collections.abc import Callable
from typing import Any

import numpy as np

log = logging.getLogger(__name__)


def rl_available() -> tuple[bool, str]:
    try:
        import gymnasium  # noqa: F401
        import stable_baselines3  # noqa: F401
        import torch  # noqa: F401
    except ImportError as e:
        return False, f"RL dependencies missing ({e.name}); install with: uv sync --extra rl"
    return True, "stable-baselines3 + torch available"


def hardware_info() -> dict[str, Any]:
    info: dict[str, Any] = {"python": platform.python_version(), "machine": platform.machine(), "processor": platform.processor()}
    try:
        import torch

        info["torch"] = torch.__version__
        info["cuda_available"] = bool(torch.cuda.is_available())
        info["device"] = "cuda" if torch.cuda.is_available() else "cpu"
        if torch.cuda.is_available():
            info["gpu"] = torch.cuda.get_device_name(0)
        info["torch_threads"] = torch.get_num_threads()
    except ImportError:
        info["torch"] = None
    return info


class CancelledError(Exception):
    pass


def train_agent(
    algo: str,
    env: Any,
    *,
    timesteps: int,
    seed: int,
    hyperparams: dict[str, Any] | None = None,
    progress: Callable[[float, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> tuple[Any, dict[str, Any]]:
    from stable_baselines3 import DQN, PPO
    from stable_baselines3.common.callbacks import BaseCallback
    from stable_baselines3.common.monitor import Monitor

    hp = dict(hyperparams or {})
    if any(isinstance(hp.get(k), dict) for k in ("ppo", "dqn")):  # per-algorithm overrides, e.g. {"ppo": {...}, "dqn": {...}}
        hp = {**{k: v for k, v in hp.items() if k not in ("ppo", "dqn")}, **dict(hp.get(algo) or {})}
    # Research paper Section 3.7: actor and critic are two-layer MLPs of 256 units (overridable via hyperparams)
    net_arch = [int(x) for x in hp.pop("net_arch", [256, 256])]
    menv = Monitor(env)
    curves: dict[str, list] = {"episode_reward": [], "episode_timestep": [], "loss": []}

    class _CB(BaseCallback):
        def __init__(self) -> None:
            super().__init__()
            self.last_report = 0.0

        def _on_step(self) -> bool:
            for info in self.locals.get("infos", []):
                ep = info.get("episode")
                if ep:
                    curves["episode_reward"].append(round(float(ep["r"]), 6))
                    curves["episode_timestep"].append(int(self.num_timesteps))
            now = time.time()
            if now - self.last_report > 1.0:
                self.last_report = now
                lv = self.model.logger.name_to_value
                loss = lv.get("train/loss") or lv.get("train/value_loss")
                if loss is not None:
                    curves["loss"].append({"t": int(self.num_timesteps), "loss": float(loss)})
                if progress:
                    progress(min(self.num_timesteps / timesteps, 1.0), f"{algo.upper()} seed {seed}: {self.num_timesteps}/{timesteps} steps")
                if should_cancel and should_cancel():
                    raise CancelledError("training cancelled by user")
            return True

    t0 = time.time()
    if algo == "ppo":
        params = {"learning_rate": 3e-4, "n_steps": 256, "batch_size": 64, "gamma": 0.99, "ent_coef": 0.01, "n_epochs": 5, "clip_range": 0.2}
        params.update({k: v for k, v in hp.items() if k in params})
        model = PPO("MlpPolicy", menv, seed=seed, verbose=0, device="cpu", policy_kwargs={"net_arch": list(net_arch)}, **params)
    elif algo == "dqn":
        params = {"learning_rate": 5e-4, "buffer_size": 20000, "batch_size": 64, "gamma": 0.99, "learning_starts": 200,
                  "exploration_fraction": 0.3, "exploration_final_eps": 0.05, "target_update_interval": 250, "train_freq": 1}
        params.update({k: v for k, v in hp.items() if k in params})
        model = DQN("MlpPolicy", menv, seed=seed, verbose=0, device="cpu", policy_kwargs={"net_arch": list(net_arch)}, **params)
    else:
        raise ValueError(f"unsupported algorithm {algo}")
    model.learn(total_timesteps=int(timesteps), callback=_CB(), progress_bar=False)
    meta = {"algo": algo, "seed": seed, "timesteps": int(timesteps), "hyperparams": params | {"net_arch": net_arch},
            "train_seconds": round(time.time() - t0, 2), "curves": curves, "episodes": len(curves["episode_reward"])}
    return model, meta


def policy_diagnostics(model: Any, obs: np.ndarray, algo: str) -> dict[str, Any]:
    """Supported diagnostics: PPO action mean/std; DQN Q-values per discrete action."""
    import torch

    with torch.no_grad():
        o = torch.as_tensor(obs[None, :], dtype=torch.float32)
        if algo == "dqn":
            q = model.q_net(o).cpu().numpy()[0]
            return {"q_values": [round(float(x), 5) for x in q]}
        dist = model.policy.get_distribution(o)
        mean = dist.distribution.mean.cpu().numpy()[0]
        std = dist.distribution.stddev.cpu().numpy()[0]
        value = model.policy.predict_values(o).cpu().numpy()[0][0]
        return {"action_mean": [round(float(x), 4) for x in mean], "action_std": [round(float(x), 4) for x in std],
                "state_value": round(float(value), 5)}
