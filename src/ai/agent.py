"""
RL ajanı — PPO tabanlı.
Eğitim, kaydetme ve karar verme (inference) burada.
"""

import json
import os
import warnings
from datetime import datetime
from pathlib import Path
from loguru import logger
import numpy as np

warnings.filterwarnings("ignore", category=UserWarning, module="stable_baselines3")

from stable_baselines3 import PPO
from stable_baselines3.common.vec_env import DummyVecEnv, VecNormalize
from stable_baselines3.common.callbacks import (
    EvalCallback, CheckpointCallback, BaseCallback
)
from stable_baselines3.common.monitor import Monitor
import optuna

from .environment import TradingEnv

MODELS_DIR = Path("data/models")
MODELS_DIR.mkdir(parents=True, exist_ok=True)


TRAIN_STATUS_FILE = Path("/opt/mukan/logs/training_status.json")


class ProgressCallback(BaseCallback):
    """Her log_interval adımda ilerlemeyi loglar ve JSON dosyasına yazar."""

    def __init__(self, notify_fn=None, log_interval: int = 1_000, total_timesteps: int = 0):
        super().__init__()
        self.notify_fn       = notify_fn
        self.log_interval    = log_interval
        self.total_timesteps = total_timesteps

    def _on_step(self) -> bool:
        if self.n_calls % self.log_interval == 0:
            reward = float(np.mean(self.locals.get('rewards', [0])))
            msg = (
                f"Eğitim: {self.n_calls:,} adım | "
                f"Ödül ort: {reward:.4f}"
            )
            logger.info(msg)
            if self.notify_fn:
                self.notify_fn(msg)

            # Dashboard'un WS watcher'ı için anlık durum dosyası
            try:
                import json as _json
                TRAIN_STATUS_FILE.write_text(_json.dumps({
                    "steps":        self.n_calls,
                    "total_steps":  self.total_timesteps,
                    "last_reward":  reward,
                    "running":      True,
                }))
            except Exception:
                pass
        return True


class MukanAgent:
    def __init__(self, model_name: str = "mukan_ppo"):
        self.model_name = model_name
        self.model: PPO | None = None
        self.vec_env: VecNormalize | None = None

    def train(
        self,
        train_df,
        eval_df=None,
        total_timesteps: int = 2_000_000,
        notify_fn=None,
        continue_training: bool = False,
        meta: dict = None,
    ):
        """PPO ile eğitim. continue_training=True ise mevcut model ağırlıkları korunur."""
        MAX_ROWS = 200_000
        if len(train_df) > MAX_ROWS:
            logger.info(f"Veri {len(train_df):,} satır → son {MAX_ROWS:,} satır kullanılıyor")
            train_df = train_df.iloc[-MAX_ROWS:].reset_index(drop=True)

        env = DummyVecEnv([lambda: TradingEnv(train_df)])
        self.vec_env = VecNormalize(env, norm_obs=True, norm_reward=True)

        if continue_training:
            model_path = str(MODELS_DIR / self.model_name)
            vecnorm_path = model_path + "_vecnorm.pkl"
            if Path(model_path + ".zip").exists():
                logger.info(f"Mevcut model yükleniyor (devam eğitimi): {model_path}")
                if Path(vecnorm_path).exists():
                    self.vec_env = VecNormalize.load(vecnorm_path, env)
                    self.vec_env.training = True
                    self.vec_env.norm_reward = True
                self.model = PPO.load(model_path, env=self.vec_env)
                self.model.set_env(self.vec_env)
            else:
                logger.warning(f"Devam edilecek model bulunamadı, sıfırdan başlanıyor: {model_path}")
                continue_training = False

        if not continue_training:
            self.model = PPO(
                "MlpPolicy",
                self.vec_env,
                learning_rate=3e-4,
                n_steps=2048,
                batch_size=256,
                n_epochs=10,
                gamma=0.99,
                gae_lambda=0.95,
                clip_range=0.2,
                ent_coef=0.01,
                vf_coef=0.5,
                max_grad_norm=0.5,
                verbose=0,
            )

        callbacks = [
            ProgressCallback(notify_fn=notify_fn, total_timesteps=total_timesteps),
            CheckpointCallback(
                save_freq=100_000,
                save_path=str(MODELS_DIR / "checkpoints"),
                name_prefix=self.model_name,
            ),
        ]

        # EvalCallback için eval_df window_size (60) + buffer kadar satır gerekli
        min_eval_rows = 70
        if eval_df is not None and len(eval_df) > min_eval_rows:
            eval_env = DummyVecEnv([lambda: Monitor(TradingEnv(eval_df))])
            eval_env = VecNormalize(eval_env, norm_obs=True, norm_reward=False, training=False)
            callbacks.append(EvalCallback(
                eval_env,
                best_model_save_path=str(MODELS_DIR / "best"),
                eval_freq=max(10_000, total_timesteps // 10),
                n_eval_episodes=3,
                deterministic=True,
                verbose=0,
            ))
        else:
            if eval_df is not None:
                logger.warning(f"Eval veri çok küçük ({len(eval_df)} satır), EvalCallback atlanıyor")

        logger.info(f"Eğitim başlıyor: {total_timesteps:,} adım (devam={continue_training})")
        self.model.learn(
            total_timesteps=total_timesteps,
            callback=callbacks,
            reset_num_timesteps=not continue_training,
        )
        self.save(meta=meta)
        logger.info("Eğitim tamamlandı")

    def save(self, meta: dict = None):
        path = MODELS_DIR / self.model_name
        self.model.save(str(path))
        self.vec_env.save(str(path) + "_vecnorm.pkl")
        meta_path = path.parent / (path.name + "_meta.json")
        existing = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        existing.update(meta or {})
        existing["saved_at"] = datetime.utcnow().isoformat()
        existing["total_steps"] = existing.get("total_steps", 0) + (meta or {}).get("trained_steps", 0)
        meta_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2))
        logger.info(f"Model kaydedildi: {path}")

    def load(self, path: str = None):
        path = path or str(MODELS_DIR / self.model_name)
        vecnorm_path = path + "_vecnorm.pkl"
        if Path(vecnorm_path).exists():
            from stable_baselines3.common.vec_env import DummyVecEnv, VecNormalize
            dummy_env = DummyVecEnv([lambda: __import__('gymnasium').make("CartPole-v1")])
            self.vec_env = VecNormalize.load(vecnorm_path, dummy_env)
            self.vec_env.training = False
            self.vec_env.norm_reward = False
        self.model = PPO.load(path, env=self.vec_env)
        logger.info(f"Model yüklendi: {path}")

    def predict(self, obs: np.ndarray) -> tuple[int, float]:
        """
        Gözlemden aksiyon ve güven skoru döndürür.
        Returns: (action, confidence) — action: 0=Bekle 1=Al 2=Sat
        """
        if self.model is None:
            raise RuntimeError("Model yüklü değil — önce train() veya load() çağırın")

        action, _states = self.model.predict(obs, deterministic=True)

        # Güven skoru: policy distribution'dan
        import torch
        obs_tensor = torch.FloatTensor(obs).unsqueeze(0)
        with torch.no_grad():
            dist = self.model.policy.get_distribution(
                self.model.policy.obs_to_tensor(obs)[0]
            )
            probs = dist.distribution.probs.numpy()[0]
            confidence = float(probs[action])

        return int(action), confidence

    def optimize_hyperparams(self, train_df, n_trials: int = 50) -> dict:
        """Optuna ile en iyi hiperparametreleri bul."""
        def objective(trial):
            lr = trial.suggest_float("lr", 1e-5, 1e-3, log=True)
            batch = trial.suggest_categorical("batch_size", [64, 128, 256, 512])
            gamma = trial.suggest_float("gamma", 0.95, 0.999)
            ent = trial.suggest_float("ent_coef", 0.0, 0.1)

            env = DummyVecEnv([lambda: TradingEnv(train_df)])
            env = VecNormalize(env, norm_obs=True, norm_reward=True)
            model = PPO(
                "MlpPolicy", env,
                learning_rate=lr, batch_size=batch,
                gamma=gamma, ent_coef=ent, verbose=0,
            )
            model.learn(total_timesteps=100_000)

            obs = env.reset()
            total_reward = 0
            for _ in range(1000):
                action, _ = model.predict(obs, deterministic=True)
                obs, reward, done, _ = env.step(action)
                total_reward += reward.sum()
                if done.any():
                    break
            return total_reward

        study = optuna.create_study(direction="maximize")
        study.optimize(objective, n_trials=n_trials, n_jobs=2)
        logger.info(f"En iyi hiperparametreler: {study.best_params}")
        return study.best_params
